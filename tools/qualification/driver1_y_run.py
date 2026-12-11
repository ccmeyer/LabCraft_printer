"""Boot-bound DRIVER1 frame-stop and threshold trials under the attended Pi supervisor."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
from threading import Event, Thread

if __package__ == "qualification":  # Pi supervisor's pinned module directory
    from hil_pilot_contract import validate_driver1_gap
    import run_selftest as wire
    import y_threshold_search
else:
    from tools.hil_pilot_contract import validate_driver1_gap
    from tools import run_selftest as wire
    from tools import y_threshold_search
from . import driver1_y_report


LOG = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
UART = "/dev/ttyAMA0"
START = (8000, 3200)
END_X, RATE = 7744, 2000
SET_MAX_SPEED = 0x40
HOME_CAP = 65000
MOVE_Y, HOME_X, HOME_Y, ABS_XY = 0x03, 0x05, 0x06, 0x0e
STATUS, PAUSE = 0x02, 0xf0
HOME = (3000, 1000, 1000)
FIELDS = {0x50: "cmd_depth", 0x51: "Last_completed", 0x52: "Current_command",
          0x53: "Last_accepted", 0x54: "Last_retired", 0x57: "Transport_paused"}


def require_home(lines, axis):
    rows = [line for line in lines if line.startswith(f"[YFixture] homed axis={axis} ")]
    match = re.fullmatch(rf"\[YFixture\] homed axis={axis} start=0 fine=(-?\d+) end=250", rows[0]) if len(rows) == 1 else None
    if not match or not -HOME_CAP <= int(match[1]) <= 0:
        raise ValueError("Missing bounded successful home")


@contextmanager
def port(path, *, readonly):
    import fcntl
    import termios
    import tty
    fd = os.open(path, os.O_NOCTTY | os.O_NONBLOCK | (os.O_RDONLY if readonly else os.O_RDWR))
    exclusive = False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.ioctl(fd, termios.TIOCEXCL)
        exclusive = True
        tty.setraw(fd, termios.TCSANOW)
        attrs = termios.tcgetattr(fd)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIFLUSH)
        yield fd
    finally:
        try:
            if exclusive:
                fcntl.ioctl(fd, termios.TIOCNXCL)
        finally:
            os.close(fd)


class Trial:
    def __init__(self, folder, debug, generation, check, write):
        self.folder, self.debug = folder, debug
        self.generation, self.check, self.write = generation, check, write
        self.lines, self.frames, self.acks = [], [], {}
        self.partial = b""
        self.rx = self.seq = 0
        self.pos = None
        self.status = None
        self.command = self.hello_id = None
        self.connected = False
        self.reader = wire.FrameReader()
        self.log_error = None
        self.last_status = None
        self.awaiting_reset = False
        self.status_timeout = 1.5

    def drain_log(self):
        while True:
            try:
                data = os.read(self.debug, 8192)
            except BlockingIOError:
                return
            if not data:
                raise OSError("MCU log adapter disconnected")
            with (self.folder / "boot.log").open("ab") as out:
                out.write(data)
            chunks = (self.partial + data).split(b"\n")
            self.partial = chunks.pop()
            if len(self.partial) > 4096:
                raise ValueError("Unframed MCU log data")
            for raw in chunks:
                line = raw.rstrip(b"\r").decode("ascii", errors="replace")
                reboot = next((p for p in ("PE8_BIAS ", "[YFixture] boot=") if line.startswith(p)), None)
                if reboot and (not self.awaiting_reset or any(s.startswith(reboot) for s in self.lines)):
                    raise ValueError("Unexpected MCU reboot")
                self.lines.append(line)

    @contextmanager
    def record_log(self):
        stopped = Event()
        def record():
            try:
                while not stopped.wait(0.01):
                    self.drain_log()
            except Exception as exc:
                self.log_error = exc
        worker = Thread(target=record, daemon=True)
        worker.start()
        try:
            yield
        finally:
            stopped.set()
            worker.join()
            self.read_debug()
            self.drain_log()

    def read_debug(self):
        if self.log_error is not None:
            raise ValueError("Lost the boot-bound MCU log") from self.log_error

    def frame(self, frame):
        self.rx += 1
        code = frame[0]
        if code == wire.CMD_RESET_REPORT:
            raise ValueError("Unexpected reset report on the native command link")
        if code == STATUS:
            tlvs = wire.parse_tlvs(frame[1:])
            if 0x20 in tlvs and 0x21 in tlvs and all(len(tlvs[k]) == 4 for k in (0x20, 0x21)):
                self.pos = tuple(int.from_bytes(tlvs[k], "little", signed=True) for k in (0x20, 0x21))
            if 0x50 not in tlvs:
                return
            row = dict(rx=self.rx, generation=self.generation)
            for tag, name in FIELDS.items():
                if len(tlvs.get(tag, b"")) != (1 if tag == 0x57 else 4):
                    raise ValueError("Incomplete MCU queue frame")
                row[name] = int.from_bytes(tlvs[tag], "little")
            self.status = row
            self.last_status = time.monotonic()
            self.frames.append(row)
            with (self.folder / "status.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(row) + "\n")
        elif code in (wire.CMD_QUEUE_ACK, wire.CMD_HELLO_ACK):
            tlvs = wire.parse_tlvs(frame[2:])
            seq = wire._tlv_u32(tlvs, wire.TAG_SEQ32)
            if code == wire.CMD_HELLO_ACK:
                if self.connected or seq != self.hello_id or frame[1] != (seq & 255):
                    raise ValueError("Unexpected HELLO acknowledgment")
                self.connected = True
                self.status = self.pos = None
                self.frames.clear()
            else:
                if (seq is None or not 1 <= seq <= self.seq or frame[1] != (seq & 255) or seq in self.acks or
                        wire._tlv_u8(tlvs, wire.TAG_ACK_RESULT) != wire.ACK_RESULT_ACCEPTED):
                    raise ValueError("Missing, repeated or rejected queue admission")
                self.acks[seq] = self.rx

    def wait(self, predicate, seconds):
        import select
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check()
            self.read_debug()
            if self.connected and self.last_status is not None and time.monotonic() - self.last_status > self.status_timeout:
                raise TimeoutError("Lost MCU queue status")
            if self.command is not None:
                readable, _, _ = select.select([self.command], [], [], 0.025)
                if readable:
                    data = os.read(self.command, 8192)
                    if not data:
                        raise OSError("Command UART disconnected")
                    for byte in data:
                        frame = self.reader.feed(byte)
                        if frame is not None:
                            self.frame(frame)
            else:
                time.sleep(0.02)
            if predicate():
                return
        raise TimeoutError("Timed out waiting for a native DRIVER1 witness")

    def send(self, data):
        self.check()
        self.read_debug()
        def transmit():
            with (self.folder / "commands.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(at=time.monotonic(), boot=self.generation, tx_hex=data.hex())) + "\n")
            if os.write(self.command, data) != len(data):
                raise OSError("Partial UART write; never replay a move")
        self.write(transmit)

    def handshake(self, search=False):
        self.hello_id = (0x5a750000 | secrets.randbits(16)) if search else (0x59000000 | secrets.randbits(24))
        self.send(wire.build_control(wire.CMD_HELLO, self.hello_id & 255, self.hello_id))
        self.wait(lambda: self.connected and self.idle(0) and self.pos == (0, 0), 4)

        self.boot_line = f"[YFrame] hello={self.hello_id} boot={self.generation} inputs=0"
        def matching_boot():
            witnesses = [s for s in self.lines if s.startswith("[YFrame] hello=")]
            if witnesses and witnesses != [self.boot_line]:
                raise ValueError("Wrong candidate boot, handshake or initial switch state")
            return bool(witnesses)
        self.wait(matching_boot, 2)

    def fresh_idle(self, position):
        # The operator may have been inspecting stationary axes for a minute.
        # Require a new queue and position frame before authorizing another write.
        import termios
        termios.tcflush(self.command, termios.TCIFLUSH)
        self.reader = wire.FrameReader()
        self.status = self.pos = None
        self.last_status = time.monotonic()
        self.wait(lambda: self.idle(self.seq) and self.pos == position, 2)
        inputs = [line for line in self.lines if line.startswith("[YFixture] inputs=")]
        if self.boot_line not in self.lines or (inputs and inputs[-1] != "[YFixture] inputs=0"):
            raise ValueError("A home switch or DIAG is active at the move boundary")

    def idle(self, seq):
        s = self.status
        return s and s["cmd_depth"] == s["Transport_paused"] == 0 and all(
            s[k] == seq for k in ("Current_command", "Last_accepted", "Last_completed", "Last_retired"))

    def packet(self, op, args):
        self.seq += 1
        payload = b"".join(bytes((tag, 4)) + n.to_bytes(4, "little", signed=op == ABS_XY)
                           for tag, n in zip((wire.TAG_P1, wire.TAG_P2, wire.TAG_P3), args))
        return wire.build_control(op, self.seq & 255, self.seq, payload)

    def setup_move(self, op, args, *, recovering=False):
        self.send(self.packet(op, args))
        def finished():
            if self.status and self.status["Transport_paused"] and not recovering:
                raise ValueError("Native setup move faulted")
            return self.seq in self.acks and self.idle(self.seq)
        self.wait(finished, 75)

    def contact(self, gap, *, search_lines=None, threshold=None, rate=RATE):
        if (search_lines is None and self.seq != 5) or not self.idle(self.seq) or self.pos != START:
            raise ValueError("Contact requires fresh homing and the qualified start")
        baseline = len(self.frames) - 1
        move = self.seq + 1
        # The matched search diagonals have a fixed 5,160-edge Y displacement.
        # The measured gap sets the MCU cutoff independently of that endpoint.
        end_y = -1960 if search_lines is not None else -(gap + driver1_y_report.MISSED_TRIP_MARGIN
                                                          + driver1_y_report.ENDPOINT_RESERVE)
        primary = self.packet(ABS_XY, (END_X, end_y, rate))
        self.send(primary + self.packet(MOVE_Y, (1, 50, RATE)))  # away from home
        def stopped():
            if self.status and self.status["Last_completed"] >= move:
                raise ValueError("Contact command finished without the required trip")
            return self.status and self.status["Transport_paused"] and self.status["Last_retired"] == self.seq
        self.wait(stopped, 4)
        start = search_lines if search_lines is not None else 0
        self.wait(lambda: any(s.startswith("[Driver1Y] fault=") for s in self.lines[start:]), 2)
        if not {move, move+1}.issubset(self.acks):
            raise ValueError("Missing accepted acknowledgments for the pair")
        driver1_y_report.check_queue(self.frames[baseline:], move, boot=self.generation)
        if search_lines is not None:
            return driver1_y_report.score_search_contact(self.lines[start:], move, gap, threshold, rate,
                                                        tolerance=driver1_y_report.CONTACT_TOLERANCE_EDGES)
        return driver1_y_report.check_frame(self.lines, self.boot_line, move, gap)


def run_trials(owner, folder, boot, safe_run, gap, gate, continuity, *, search=False):
    """One attempt under the candidate SAFE boot. Reconnect never replays motion."""
    validate_driver1_gap(gap, search)
    with owner.conn:
        owner.conn.execute("CREATE TABLE IF NOT EXISTS driver1_trials(session TEXT PRIMARY KEY)")
        owner.conn.execute("INSERT INTO driver1_trials VALUES(?)", (owner.id,))

    def check():
        if owner.closing():
            raise ValueError("DRIVER1 work closed or recovery reserve reached")

    def write(operation):
        with owner.conn:
            owner.conn.execute("BEGIN IMMEDIATE")
            check()
            operation()

    leg = folder / "xy"
    leg.mkdir(exist_ok=False)
    continuity(335)
    with port(LOG, readonly=True) as debug, port(UART, readonly=False) as command:
        trial = Trial(leg, debug, boot, check, write)
        trial.command = command
        with trial.record_log():
            try:
                trial.handshake(search)
                gate("search-power" if search else "frame-power", safe_run)
                continuity(210)
                trial.fresh_idle((0, 0))
                if search:
                    return run_search(trial, gap, boot, safe_run, continuity)
                for axis, op in enumerate((HOME_X, HOME_Y)):
                    trial.setup_move(op, HOME)
                    trial.wait(lambda: any(s.startswith(f"[YFixture] homed axis={axis} ") for s in trial.lines), 2)
                    require_home(trial.lines, axis)
                trial.fresh_idle((250, 250))
                for axis in (0, 1):
                    trial.setup_move(SET_MAX_SPEED, (axis, RATE, 0))
                trial.setup_move(ABS_XY, (*START, RATE))
                trial.fresh_idle(START)
                result = trial.contact(gap)
            except BaseException:
                if trial.connected:
                    try:
                        os.write(command, wire.build_control(PAUSE, 0, 0))
                    except OSError:
                        pass
                raise
        # Read through terminal motion/queue evidence before scoring.
        driver1_y_report.check_frame(trial.lines, trial.boot_line, 6, gap)
    result.update(boot=boot, safe_run=safe_run, hello=trial.hello_id)
    result["sha256"] = {name: hashlib.sha256((leg / name).read_bytes()).hexdigest()
                         for name in ("boot.log", "commands.jsonl", "status.jsonl")}
    (leg / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return [result]


def run_search(trial, gap, boot, safe_run, continuity):
    search = y_threshold_search.FrameSearch()
    journal = trial.folder / "search.jsonl"
    release = recovering = False
    error = None
    try:
        while pull := search.next:
            continuity(210)
            start = len(trial.lines)
            free = pull.fixture == "free"
            rate = search.rate
            selector = pull.selector + (0x1000 if free else 0) + (0x2000 if rate == search.HOP else 0)
            trial.setup_move(wire.CMD_SELFTEST_START, (1, 0, selector), recovering=recovering)
            marker = (f"[YSearch] trial={pull.number} seq={trial.seq} threshold={pull.threshold} "
                      f"free={int(free)} release={int(release)} rate={rate}")
            trial.wait(lambda: marker in trial.lines[start:], 2)
            if release:
                trial.setup_move(MOVE_Y, (1, 2400, 1000))
            for axis, op in ((1, HOME_Y), (0, HOME_X)):
                trial.setup_move(op, HOME)
                prefix = f"[YFixture] homed axis={axis} "
                trial.wait(lambda: any(s.startswith(prefix) for s in trial.lines[start:]), 2)
                homes = [s for s in trial.lines[start:] if s.startswith(prefix)]
                row = re.fullmatch(rf"{re.escape(prefix)}start=(-?\d+) fine=(-?\d+) end=250", homes[0])
                if len(homes) != 1 or not row or not 0 <= int(row[1])-int(row[2]) <= HOME_CAP:
                    raise ValueError("Invalid fresh home witness")
            trial.fresh_idle((250, 250))
            for axis in (0, 1):
                trial.setup_move(SET_MAX_SPEED, (axis, rate, 0))
            position = (8000, 8000) if free else START
            trial.setup_move(ABS_XY, (*position, RATE))
            trial.fresh_idle(position)
            first = len(trial.lines)
            if free:
                result = free_control(trial, pull.threshold, rate, first)
            else:
                result = trial.contact(gap, search_lines=first, threshold=pull.threshold, rate=rate)
            search.record_result(pull, result["result"], result["diag"], rate=rate,
                                 **{k: v for k, v in result.items() if k not in ("result", "diag")})
            with journal.open("a", encoding="utf-8") as out:
                out.write(json.dumps(search.history[-1]) + "\n")
            release = not free
            recovering = release or result["diag"]
        if search.status != "qualified":
            raise ValueError(f"Threshold search ended: {search.status}")
    except Exception as exc:
        error = str(exc)
        raise
    finally:
        counts = {}
        for row in search.history:
            group = counts.setdefault(row["threshold"], {}).setdefault(row["rate"], {}).setdefault(row["fixture"], {})
            outcome = row["result"]
            group[outcome] = group.get(outcome, 0) + 1
        summary = dict(boot=boot, safe_run=safe_run, hello=trial.hello_id, gap_edges=gap,
                       contact_tolerance_edges=driver1_y_report.CONTACT_TOLERANCE_EDGES,
                       status=search.status if search.next is None else "interrupted",
                       candidate=search.candidate, counts=counts, trials=search.history, error=error,
                       rejected=search.rejected, pending=dict(vars(search.next), rate=search.rate) if search.next else None)
        (trial.folder / "search.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return search.history


def free_control(trial, threshold, rate, first):
    start = trial.seq + 1
    armed = f"[YSearch] armed seq={start} SGTHRS={threshold} TCOOLTHRS=1000"
    origin = (8000, 8000)
    legs = [(END_X, 2840, rate), (*START, RATE), (8000, 3920, 40000), (*START, 40000),
            (8000, 8000, 40000), (*START, 40000)]
    dispatches = []
    tstep = measured = None
    for index, (x, y, feed) in enumerate(legs):
        if index == 2:
            trial.setup_move(SET_MAX_SPEED, (1, 40000, 0))
        seq = trial.seq + 1
        dispatches.append(f"[Driver1Y] dispatch=xy seq={seq}")
        trial.send(trial.packet(ABS_XY, (x, y, feed)))
        trial.wait(lambda: seq in trial.acks and trial.status and (trial.idle(seq) or trial.status["Transport_paused"]), 10)
        if trial.status["Transport_paused"]:
            fault = "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"
            trial.wait(lambda: fault in trial.lines[first:], 2)
            records = trial.lines[first:]
            stops = [re.fullmatch(rf"\[Driver1Y\] PG15 timer-stop seq={seq} x=(\d+) y=(\d+)", s)
                     for s in records if "timer-stop" in s]
            if (len(stops) != 1 or not stops[0] or records.count(armed) != 1 or
                    [s for s in records if "[Driver1Y] dispatch=" in s] != dispatches or
                    not (trial.status["cmd_depth"] == 0 and trial.status["Last_completed"] == seq-1 and
                         seq == trial.status["Current_command"] == trial.status["Last_accepted"] == trial.status["Last_retired"])):
                raise ValueError("Unverified free-space stop")
            dx, dy = abs(x-origin[0]), abs(y-origin[1])
            sx, sy = map(int, stops[0].groups())
            if sx > dx or sy > dy or abs(sx*dy-sy*dx) > max(dx,dy):
                raise ValueError("Free-space stop counts disagree with the active leg")
            return dict(result="early", diag=True, move_seq=seq, leg=index+1, stopped_x=sx, stopped_y=sy)
        trial.fresh_idle((x, y))
        if index == 0:
            prefix = f"[YClear] seq={seq} hz="
            trial.wait(lambda: any(s.startswith(prefix) for s in trial.lines[first:]), 2)
            records = trial.lines[first:]
            speeds = [s for s in records if s.startswith("[YSearch] speed")]
            clear = [s for s in records if s.startswith(prefix)]
            if len(clear) != 1 or len(speeds) != 1:
                raise ValueError("Missing matched diagonal speed evidence")
            tstep = driver1_y_report.search_speed(speeds[0], seq, rate)
            measured = int(clear[0][len(prefix):])
            if not rate*95//100 <= measured <= rate*105//100:
                raise ValueError("Matched diagonal did not reach the requested speed")
        origin = (x, y)
    records = trial.lines[first:]
    if records.count(armed) != 1 or [s for s in records if "[Driver1Y] dispatch=" in s] != dispatches:
        raise ValueError("Unexpected free-space dispatch or threshold evidence")
    return dict(result="clear", diag=False, first_seq=start, last_seq=trial.seq, tstep=tstep, measured_y_hz=measured, legs=len(legs))
