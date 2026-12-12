"""Boot-bound free-space DIAG checks for the paired-X or supported-Z fixture."""
import hashlib
import json
import os
import re
import secrets
from . import driver1_y_run as driver

wire = driver.wire
NAMES = {2751: b"dual_x_driver_checkout", 2752: b"dual_x_right_arm", 2753: b"dual_x_left_arm"}
SOURCE = {"right": "X-right PE2 DIAG", "left": "X-left PE3 DIAG"}
RATE, X_TRAVEL, Y_TRAVEL = 2000, 1200, 200
WAIT, MOVE_X, DISABLE = 0x50, 0x02, 0x09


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


def check_pair(lines):
    rows = [line for line in lines if line.startswith("[DualX] pair=")]
    match = re.fullmatch(r"\[DualX\] pair=ok counts=(\d+),(\d+)/(\d+),(\d+)/(\d+),(\d+)", rows[0]) if len(rows) == 1 else None
    if not match:
        raise ValueError("Missing independent X identity/readback")
    r, l, rr, rl, lr, ll = map(int, match.groups())
    if max(r, l, rr, rl, lr, ll) > 255 or (rr, rl, lr, ll) != ((r+6) % 256, l, rr, (l+6) % 256):
        raise ValueError("X driver write counters do not isolate each node")
    return [r, l, rr, rl, lr, ll]


def check_native_checkout(lines, pair):
    rows = [s for s in lines if s.startswith("[GantryUART]")]
    if len(rows) != 2:
        raise ValueError("Missing unique native gantry checkout")
    setup = re.fullmatch(r"\[GantryUART\] ms=(\d+) transfers=(\d+) irq=(\d+) cycles=(\d+) idle=1", rows[0])
    counts = re.fullmatch(r"\[GantryUART\] Z,Y,XR,XL=(\d+),(\d+),(\d+),(\d+)/(\d+),(\d+),(\d+),(\d+)", rows[1])
    if not setup or not counts:
        raise ValueError("Invalid native UART timing or isolation record")
    ms, transfers, irq, cycles = map(int, setup.groups())
    # 84 reads and 24 writes, with one quarter-bit interrupt per frame tick.
    if not (0 < ms <= 10000 and transfers == 108 and irq == 84*1329 + 24*321 and 0 < cycles <= ms*180000):
        raise ValueError("Incomplete native UART checkout timing")
    values = list(map(int, counts.groups()))
    before, after = values[:4], values[4:]
    if (max(values) > 255 or after != [(n+6) % 256 for n in before] or
            before[2:] != pair[:2] or after[2:] != pair[4:]):
        raise ValueError("Native gantry write counters disagree with isolated configuration")
    return dict(checkout_ms=ms, transfers=transfers, interrupts=irq, handler_cycles=cycles,
                driver_order=["Z", "Y", "XR", "XL"], before=before, after=after)


def score(side, seq, lines, status, acks):
    source = SOURCE[side]
    expected_dispatch = f"[DualX] dispatch={seq} depth=1 accepted={seq+1} retired={seq-1}"
    stops = [s for s in lines if " timer-stop seq=" in s]
    match = re.fullmatch(rf"\[Driver1Y\] {source} timer-stop seq={seq} x=(\d+) y=(\d+)", stops[0]) if len(stops) == 1 else None
    fault = f"[Driver1Y] fault={source}; position invalid; reset and re-home required"
    if (not match or [s for s in lines if s.startswith("[Driver1Y] fault=")] != [fault] or
            [s for s in lines if s.startswith("[DualX] dispatch=")] != [expected_dispatch] or
            [s for s in lines if s.startswith("[DualX] inhibited ")] != ["[DualX] inhibited xr=1 xl=1 y=1"]):
        raise ValueError("Missing unique side-specific trip, queue dispatch or bridge inhibit")
    x, y = map(int, match.groups())
    if not 0 < x < X_TRAVEL or (side == "right" and y != 0) or (side == "left" and
            (not 0 < y <= Y_TRAVEL or abs(x*Y_TRAVEL - y*X_TRAVEL) > X_TRAVEL)):
        raise ValueError("Trip did not interrupt the requested moving axes")
    expected = dict(cmd_depth=0, Last_completed=seq-1, Current_command=seq+1,
                    Last_accepted=seq+1, Last_retired=seq+1, Transport_paused=1)
    if not {seq-1, seq, seq+1}.issubset(acks) or any(status.get(k) != v for k, v in expected.items()):
        raise ValueError("Queued WAIT or faulted motion lacks verified retirement")
    return dict(side=side, source=source, move_seq=seq, x_edges=x, y_edges=y, queue=status)


class Trial(driver.Trial):
    selector = None
    native_gantry = False
    fixture = "XFixture"
    hello_prefix = 0x58510000
    selectors = NAMES

    def handshake(self):
        self.hello_id = self.hello_prefix | secrets.randbits(16)
        self.send(wire.build_control(wire.CMD_HELLO, self.hello_id & 255, self.hello_id))
        prefix = f"[{self.fixture}] hello="
        self.boot_line = f"{prefix}{self.hello_id} boot={self.generation} inputs=0"
        self.wait(lambda: self.connected and self.idle(0) and self.pos == (0, 0) and
                  any(s.startswith(prefix) for s in self.lines), 4)
        if [s for s in self.lines if s.startswith(prefix)] != [self.boot_line]:
            raise ValueError("Unexpected boot, home input or DIAG line")

    def frame(self, frame):
        op = frame[0]
        if op in (wire.CMD_SELFTEST_RESULT, wire.CMD_SELFTEST_DONE):
            row = wire.parse_tlvs(frame[2:])
            if self.selector is None or frame[1] != self.seq % 256 or wire._tlv_u32(row, wire.TAG_RUN_ID) != self.seq:
                raise ValueError("Unbound X diagnostic reply")
            if op == wire.CMD_SELFTEST_RESULT:
                expected = {wire.TAG_TEST_ID: self.selector.to_bytes(2, "little"), wire.TAG_NAME: self.selectors[self.selector],
                            wire.TAG_PASS: b"\1", wire.TAG_METRICS: b"z_holding=1" if self.selector == 2755 else b"drivers_disabled=1"}
                if self.result_seen:
                    raise ValueError("Repeated X diagnostic result")
                self.result_seen = True
            else:
                expected = {wire.TAG_TOTAL: b"\1\0", wire.TAG_PASSED: b"\1\0", wire.TAG_FAILED: b"\0\0",
                            wire.TAG_ABORTED: b"\0"}
                if not self.result_seen or self.done_seen:
                    raise ValueError("Unexpected X diagnostic completion")
                self.done_seen = True
            if any(row.get(k) != v for k, v in expected.items()):
                raise ValueError("Driver configuration or arm proof failed")
            with (self.folder / "diagnostics.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(dict(selector=self.selector, seq=self.seq, frame_hex=bytes(frame).hex())) + "\n")
            return
        if op == wire.CMD_QUEUE_ACK and self.selector is not None and self.seq in self.acks:
            # Native SELFTEST_START acknowledges both queue admission and execution.
            tags = wire.parse_tlvs(frame[2:])
            if (self.execution_ack or wire._tlv_u32(tags, wire.TAG_SEQ32) != self.seq or frame[1] != self.seq % 256
                    or wire._tlv_u8(tags, wire.TAG_ACK_RESULT) != wire.ACK_RESULT_ACCEPTED):
                raise ValueError("Unexpected duplicate diagnostic acknowledgment")
            self.execution_ack = True
            return
        super().frame(frame)

    def diagnostic(self, selector):
        self.selector = selector
        self.execution_ack = self.result_seen = self.done_seen = False
        self.status_timeout = 10  # Native diagnostics pause periodic status during register transactions.
        try:
            self.send(self.packet(wire.CMD_SELFTEST_START, (1, 0, selector)))
            self.wait(lambda: self.done_seen and self.seq in self.acks and self.idle(self.seq), 10)
        finally:
            self.selector = None
            self.status_timeout = 1.5

    def proof(self, side):
        self.fresh_idle((0, 0))
        self.diagnostic(2751)
        self.wait(lambda: "[Driver1Y] shared2208=transmitted" in self.lines, 2)
        counts = check_pair(self.lines)
        checkout = check_native_checkout(self.lines, counts) if self.native_gantry else None
        xy = side == "left"
        if xy:
            for axis, op in enumerate((driver.HOME_X, driver.HOME_Y)):
                self.setup_move(op, driver.HOME)
                self.wait(lambda: any(s.startswith(f"[YFixture] homed axis={axis} ") for s in self.lines), 2)
                driver.require_home(self.lines, axis)
            self.fresh_idle((250, 250))
            self.setup_move(DISABLE, (0, 0, 0))
        for axis in range(2 if xy else 1):
            self.setup_move(driver.SET_MAX_SPEED, (axis, RATE, 0))
        self.diagnostic(2753 if xy else 2752)
        marker = f"[DualX] armed={side} right={0 if xy else 255} left={255 if xy else 0}"
        self.wait(lambda: marker in self.lines, 2)
        self.fresh_idle((250, 250) if xy else (0, 0))
        start = len(self.lines)
        initial_frame = len(self.frames)
        seq = self.seq + 2
        lead = self.packet(WAIT, (250, 0, 0))
        primary = self.packet(driver.ABS_XY, (250+X_TRAVEL, 250+Y_TRAVEL, RATE)) if xy else self.packet(MOVE_X, (1, X_TRAVEL, RATE))
        self.send(lead + primary + self.packet(WAIT, (20, 0, 0)))
        def terminal():
            s = self.status
            if s and s["Last_completed"] >= seq:
                raise ValueError("Move completed without the requested DIAG trip")
            return s and s["Transport_paused"] and s["Last_retired"] == seq+1
        self.wait(terminal, 5)
        self.wait(lambda: any(s.startswith("[Driver1Y] fault=") for s in self.lines[start:]), 2)
        for row in self.frames[initial_frame:]:
            if (row["generation"] != self.generation or row["Last_completed"] >= seq or
                    (row["Current_command"] == seq+1 and not row["Transport_paused"])):
                raise ValueError("Unexpected execution or changed boot during the X proof")
        result = score(side, seq, self.lines[start:], self.status, self.acks)
        if self.native_gantry:
            motion = [s for s in self.lines[start:] if s.startswith("[GantryUART]")]
            if motion != ["[GantryUART] motion transfers=0 irq=0 idle=1"]:
                raise ValueError("Missing proof of idle gantry UART during motion")
            result["native_uart"] = dict(checkout, motion_transfers=0, motion_interrupts=0)
        return dict(result, write_counters=counts, armed=marker, boot=self.generation, hello=self.hello_id)


class ZTrial(Trial):
    fixture = "ZFixture"
    hello_prefix = 0x5a510000
    selectors = {2754: b"z_driver_checkout", 2755: b"z_diag_arm"}
    z_position = None
    move_z, travel, tail, rate = 0x04, 800, 50, 2000

    def frame(self, frame):
        if frame[0] == driver.STATUS:
            z = wire.parse_tlvs(frame[1:]).get(0x22)
            if z is not None and len(z) == 4:
                self.z_position = int.from_bytes(z, "little", signed=True)
        super().frame(frame)

    def configuration(self, selector, name, writes):
        start = len(self.lines)
        self.diagnostic(selector)
        prefix = f"[ZProof] config={name} ok=1 ifcnt="
        self.wait(lambda: any(s.startswith(prefix) for s in self.lines[start:]), 2)
        rows = [s for s in self.lines[start:] if s.startswith("[ZProof] config=")]
        match = re.fullmatch(re.escape(prefix) + r"(\d+),(\d+)", rows[0]) if len(rows) == 1 else None
        if not match or int(match[1]) > 255 or int(match[2]) != (int(match[1]) + writes) % 256:
            raise ValueError("Z register writes lack matching live IFCNT evidence")
        return [int(match[1]), int(match[2])]

    def proof(self, side):
        self.fresh_idle((0, 0))
        self.wait(lambda: self.z_position == 0, 2)
        control = self.configuration(2754, "control", 6)
        positions = []
        for direction, target in ((1, self.travel), (0, 0)):
            self.z_position = None
            self.setup_move(self.move_z, (direction, self.travel, self.rate))
            self.wait(lambda: self.z_position == target, 2)
            positions.append(self.z_position)
        sensitive = self.configuration(2755, "sensitive", 2)
        if control[1] != sensitive[0]:
            raise ValueError("Z driver reset or changed between control and arm")
        start, first_frame = len(self.lines), len(self.frames)
        seq = self.seq + 2
        self.send(self.packet(WAIT, (250, 0, 0)) +
                  self.packet(self.move_z, (1, self.travel, self.rate)) +
                  self.packet(self.move_z, (0, self.tail, self.rate)))
        def stopped():
            if self.status and self.status["Last_completed"] >= seq:
                raise ValueError("Z proof move finished without a DIAG stop")
            return self.status and self.status["Transport_paused"] and self.status["Last_retired"] == seq+1
        self.wait(stopped, 5)
        self.wait(lambda: any(s.startswith("[Driver1Y] fault=") for s in self.lines[start:]), 2)
        rows = [s for s in self.lines[start:] if s.startswith(("[ZProof]", "[Driver1Y] fault="))]
        stop = re.fullmatch(rf"\[ZProof\] stop seq={seq} edges=(\d+) holding=1", rows[1]) if len(rows) == 3 else None
        if (not stop or not 0 < int(stop[1]) < self.travel or
                rows[0] != f"[ZProof] dispatch={seq} depth=1 accepted={seq+1} retired={seq-1}" or
                rows[2] != "[Driver1Y] fault=Z PE1 DIAG; position invalid; reset and re-home required"):
            raise ValueError("Missing moving Z DIAG, holding enable or queued follower evidence")
        expected = dict(cmd_depth=0, Last_completed=seq-1, Current_command=seq+1, Last_accepted=seq+1,
                        Last_retired=seq+1, Transport_paused=1)
        if (not {seq-1, seq, seq+1}.issubset(self.acks) or any(self.status[k] != v for k, v in expected.items()) or
                any(r["generation"] != self.generation or r["Last_completed"] >= seq or
                    (r["Current_command"] == seq+1 and not r["Transport_paused"]) for r in self.frames[first_frame:])):
            raise ValueError("Faulted Z move or its queued follower may have executed to completion")
        return dict(source="Z PE1 DIAG", z_edges=int(stop[1]), holding_enable=True, control_positions=positions,
                    control_ifcnt=control, arm_ifcnt=sensitive, queue=self.status, boot=self.generation, hello=self.hello_id)


def run_trials(owner, folder, boot, safe_run, gate, continuity, witness=None, *, z_proof=False, native_gantry=False):
    with owner.conn:
        owner.conn.execute("CREATE TABLE IF NOT EXISTS driver1_trials(session TEXT PRIMARY KEY)")
        owner.conn.execute("INSERT INTO driver1_trials VALUES(?)", (owner.id,))

    def check():
        if owner.closing():
            raise ValueError("Dual-X session closed or in recovery reserve")

    def write(operation):
        with owner.conn:
            owner.conn.execute("BEGIN IMMEDIATE")
            check()
            operation()

    results = []
    for side in (("z",) if z_proof else ("right", "left")):
        continuity(450 if side == "left" else 210)
        leg = folder / side
        leg.mkdir(exist_ok=False)
        with driver.port(driver.LOG, readonly=True) as debug:
            trial_class = ZTrial if z_proof else Trial
            trial = trial_class(leg, debug, boot, check, write)
            trial.native_gantry = native_gantry
            trial.awaiting_reset = side == "left"
            with trial.record_log():
                if trial.awaiting_reset:
                    gate("x-reset", safe_run)
                    boot, safe_run = witness(boot, trial)
                    trial.generation = boot
                    trial.awaiting_reset = False
                with driver.port(driver.UART, readonly=False) as command:
                    trial.command = command
                    try:
                        trial.handshake()
                        power_gate = "z-power" if z_proof else f"x-{side}-power"
                        if native_gantry and side == "right":
                            power_gate = "native-x-power"
                        gate(power_gate, safe_run)
                        continuity(210)
                        result = trial.proof(side)
                    except BaseException:
                        if trial.connected:
                            try:
                                os.write(command, wire.build_control(driver.PAUSE, 0, 0))
                            except OSError:
                                pass
                        raise
        result["safe_run"] = safe_run
        result["sha256"] = {name: hashlib.sha256((leg / name).read_bytes()).hexdigest()
                            for name in ("boot.log", "status.jsonl", "commands.jsonl", "diagnostics.jsonl")}
        (leg / "result.json").write_text(json.dumps(result), encoding="utf-8")
        results.append(result)
    return results
