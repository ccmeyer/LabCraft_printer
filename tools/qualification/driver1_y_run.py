"""Fixed two-pull LC-001 recipe. Live entry is owned by the attended Pi supervisor."""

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
    import run_selftest as wire
else:
    from tools import run_selftest as wire
from . import driver1_y_report


LOG = "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
UART = "/dev/ttyAMA0"
Y_EDGES, X_EDGES, RATE = 1200, 64, 2000
HOME_CAP = 65000
MOVE_Y, HOME_X, HOME_Y, ABS_XY = 0x03, 0x05, 0x06, 0x0e
STATUS, PAUSE = 0x02, 0xf0
HOME = (3000, 1000, 1000)
FIELDS = {0x50: "cmd_depth", 0x51: "Last_completed", 0x52: "Current_command",
          0x53: "Last_accepted", 0x54: "Last_retired", 0x57: "Transport_paused"}


def check_reset(raw, prior_boot, boot, used_runs, lines, prior_reset):
    reset = raw.get("startup_reset_report") or {}
    if (reset.get("boot_count") != boot or raw.get("reset_report") is not None
            or reset.get("reset_seq32") != raw["run_id"] or raw["run_id"] in used_runs):
        raise ValueError("Expected a fresh SAFE run on the witnessed MCU boot")
    for key in ("fault_count", "watchdog_count"):
        if type(prior_reset.get(key)) is not int or reset.get(key) != prior_reset[key]:
            raise ValueError("Fault or watchdog history changed across the reset")
    records = [line for line in lines if line.startswith("[YFixture] boot=")]
    pattern = r"\[YFixture\] boot=(\d+) csr=([a-f0-9]{8}) prior=(\d+) prior_csr=([a-f0-9]{8})"
    row = re.fullmatch(pattern, records[0]) if len(records) == 1 else None
    if not row or int(row[1]) != boot:
        raise ValueError("Missing unique live reset origin")
    # STM32F446 RCC_CSR bits 31..25 describe reset sources. A software
    # reset can also set PINRSTF, so exclude all other reset source bits.
    mask, pin, soft = 0xfe000000, 0x04000000, 0x10000000
    flags, predecessor, first_flags = int(row[2], 16) & mask, int(row[3]), int(row[4], 16)
    if (boot == prior_boot+1 and flags == pin and predecessor == first_flags == 0
            and reset.get("reset_cause") == 2 and reset.get("recovery_boot") == 0):
        return "pin"
    if (boot == prior_boot+2 and predecessor == prior_boot+1 and first_flags & mask == pin
            and flags in (soft, soft | pin) and reset.get("reset_cause") == 3 and reset.get("recovery_boot") == 1):
        return "pin_then_startup_recovery"
    raise ValueError("Reset sequence does not originate at the expected physical pin reset")


def marked_position(lines, axis):
    pattern = re.compile(rf"\[YFixture\] homed axis={axis} start=(-?\d+) fine=(-?\d+) end=(-?\d+)")
    rows = [row for line in lines if (row := pattern.fullmatch(line))]
    if len(rows) != 1:
        raise ValueError("Missing or repeated successful home measurement")
    start, fine, end = map(int, rows[0].groups())
    mark = start - fine  # Fine limit becomes zero; final backoff is already in that frame.
    if start != 0 or end != 250 or not end <= mark <= HOME_CAP or mark % 2:
        raise ValueError("Homing did not establish a bounded, reachable start mark")
    return mark, end


def prove_switches(lines, xy):
    values = [int(m[1]) for line in lines if (m := re.fullmatch(r"\[YFixture\] inputs=(\d+)", line))]
    if values != ([0, 1, 0, 2, 0] if xy else [0, 2, 0]):
        raise ValueError("Mechanical switch sequence or independent PG15 level differed")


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
                if line.startswith("PE8_BIAS ") and any(s.startswith("PE8_BIAS ") for s in self.lines):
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
            if self.connected and self.last_status is not None and time.monotonic() - self.last_status > 1.5:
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

    def handshake(self):
        self.hello_id = secrets.randbelow(0x7ffffffe) + 1
        self.send(wire.build_control(wire.CMD_HELLO, self.hello_id & 255, self.hello_id))
        self.wait(lambda: self.connected and self.idle(0) and self.pos == (0, 0), 4)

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
        if not inputs or inputs[-1] != "[YFixture] inputs=0":
            raise ValueError("A home switch or DIAG is active at the move boundary")

    def idle(self, seq):
        s = self.status
        return s and s["cmd_depth"] == s["Transport_paused"] == 0 and all(
            s[k] == seq for k in ("Current_command", "Last_accepted", "Last_completed", "Last_retired"))

    def packet(self, op, args):
        self.seq += 1
        payload = b"".join(bytes((tag, 4)) + n.to_bytes(4, "little", signed=False)
                           for tag, n in zip((wire.TAG_P1, wire.TAG_P2, wire.TAG_P3), args))
        return wire.build_control(op, self.seq & 255, self.seq, payload)

    def setup_move(self, op, args):
        self.send(self.packet(op, args))
        def finished():
            if self.status and self.status["Transport_paused"]:
                raise ValueError("Native setup move faulted")
            return self.seq in self.acks and self.idle(self.seq)
        self.wait(finished, 75)

    def contact(self, mark):
        xy = mark is not None
        if not self.idle(self.seq):
            raise ValueError("Motion queue not idle before pair")
        baseline = len(self.frames) - 1
        move = self.seq + 1
        primary = self.packet(ABS_XY, (mark[0]+X_EDGES, mark[1]+Y_EDGES, RATE)) if xy else self.packet(MOVE_Y, (1, Y_EDGES, RATE))
        # A failed detection can only be followed by a short retreat toward home.
        self.send(primary + self.packet(MOVE_Y, (0, 50, RATE)))
        def stopped():
            if self.status and self.status["Last_completed"] >= move:
                raise ValueError("Contact command finished without the required trip")
            return self.status and self.status["Transport_paused"] and self.status["Last_retired"] == self.seq
        self.wait(stopped, 4)
        self.wait(lambda: any(s.startswith("[Driver1Y] fault=") for s in self.lines), 2)
        if not {move, move+1}.issubset(self.acks):
            raise ValueError("Missing accepted acknowledgments for the pair")
        observed = driver1_y_report.check_debug(self.lines, move=move, x_edges=X_EDGES if xy else 0, y_edges=Y_EDGES)
        driver1_y_report.check_queue(self.frames[baseline:], move)
        return dict(move_seq=move, accepted_successor=move+1, x_edges=X_EDGES if xy else 0, y_edges=Y_EDGES,
                    timer_stop_edges=observed)


def run_trials(owner, folder, initial_boot, witness, gate, continuity):
    """Called once under bench custody after the pinned candidate passed SAFE."""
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
    results = []
    boot = initial_boot
    for label in ("y", "xy"):
        xy = label == "xy"
        leg = folder / label
        leg.mkdir(exist_ok=False)
        continuity(400)
        with port(LOG, readonly=True) as log_fd:
            trial = Trial(leg, log_fd, boot+1, check, write)
            with trial.record_log():
                gate(label+"-reset", boot)
                trial.wait(lambda: any(s.startswith("PE8_BIAS ") for s in trial.lines), 3)
                boot, run_id = witness(label, boot, trial)
                trial.generation = boot
                gate(label+"-switch", run_id)
                trial.wait(lambda: sum(s.startswith("[YFixture] inputs=") for s in trial.lines) >=
                           (5 if xy else 3), 2)
                prove_switches(trial.lines, xy)
                with port(UART, readonly=False) as command:
                    trial.command = command
                    trial.handshake()
                    gate(label+"-power", run_id)
                    continuity(210 if xy else 60)
                    try:
                        trial.fresh_idle((0, 0))
                        mark = None
                        if xy:
                            trial.setup_move(HOME_X, HOME)
                            trial.setup_move(HOME_Y, HOME)
                            trial.wait(lambda: sum(s.startswith("[YFixture] homed ") for s in trial.lines) == 2, 2)
                            x, home_x = marked_position(trial.lines, 0)
                            y, home_y = marked_position(trial.lines, 1)
                            mark = (x, y)
                            trial.wait(lambda: trial.pos == (home_x, home_y), 2)
                            gate("return", run_id)
                            continuity(120)
                            trial.fresh_idle((home_x, home_y))
                            trial.setup_move(ABS_XY, (x, y, RATE))
                            trial.wait(lambda: trial.pos == mark, 2)
                            gate("mark", run_id)
                            trial.fresh_idle(mark)
                        result = trial.contact(mark)
                    except BaseException:
                        # PAUSE alone cannot rearm a fault. Independent cutoff
                        # is required on loss of UART or an unresponsive board.
                        if trial.connected:
                            try:
                                os.write(command, wire.build_control(PAUSE, 0, 0))
                            except OSError:
                                pass
                        raise
                confirmation = gate(label+"-off", run_id)
                trial.read_debug()
                result.update(boot=boot, run_id=run_id, mark=mark, observation=confirmation)
            driver1_y_report.check_debug(trial.lines, move=result["move_seq"], x_edges=result["x_edges"],
                                         y_edges=result["y_edges"])
            result["sha256"] = {name: hashlib.sha256((leg / name).read_bytes()).hexdigest()
                                for name in ("boot.log", "status.jsonl", "commands.jsonl")}
            (leg / "result.json").write_text(json.dumps(result), encoding="utf-8")
            results.append(result)
    return results
