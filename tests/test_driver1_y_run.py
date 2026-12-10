"""Exercise the Pi recipe through encoded native frames, without device files."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
import json
from pathlib import Path
import select
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tools import hil_pilot_contract as contract, service_motion
from tools.qualification import driver1_y_run as run
from test_hil_safe_pilot import bench, pilot


def tlv(tag, value, size=4):
    return bytes((tag, size)) + value.to_bytes(size, "little")


class SimulatedBoard:
    def __init__(self, fault):
        self.fault = fault
        self.queue = bytearray()
        self.pos = [0, 0]
        self.log = []
        self.gates = []
        self.commands = []
        self.seq = 0

    @contextmanager
    def port(self, path, *, readonly):
        assert (path, readonly) in ((run.LOG, True), (run.UART, False))
        yield 10 if readonly else 11

    def gate(self, stage, token):
        assert "driver1-" + stage in service_motion.PROMPTS
        self.gates.append(stage)
        if stage.endswith("-reset"):
            self.log[:] = ["PE8_BIAS pull=0 line=0 exti=rising", "[YFixture] inputs=0"]
            self.pos, self.seq = [0, 0], 0
            self.queue.clear()
        if stage.endswith("-switch"):
            states = [1, 0, 2, 0] if stage.startswith("xy") else [2, 0]
            if self.fault == "wrong switch":
                states[0] = 4
            self.log.extend(f"[YFixture] inputs={v}" for v in states)
        if stage == "mark" and self.fault == "wrong mark":
            raise ValueError("Mark declined")
        if stage == "y-power" and self.fault == "lost link":
            self.pos[1] = 42
        return {"stage": stage, "run_id": token}

    def status(self, current, completed, accepted, retired, depth, paused):
        payload = bytes([run.STATUS]) + b"".join(tlv(k, v) for k, v in (
            (0x50, depth), (0x51, completed), (0x52, current), (0x53, accepted), (0x54, retired)))
        self.queue.extend(run.wire.frame_payload(payload + tlv(0x57, paused, 1)))
        self.queue.extend(run.wire.frame_payload(bytes([run.STATUS]) + tlv(0x20, self.pos[0]) + tlv(0x21, self.pos[1])))

    def flush(self, *_):
        self.queue.clear()
        self.status(self.seq, self.seq, self.seq, self.seq, 0, 0)

    def read(self, descriptor, _size):
        assert descriptor == 11
        if self.fault == "lost link" and self.gates[-1] == "y-power":
            return b""
        data = bytes(self.queue)
        self.queue.clear()
        return data

    def write(self, descriptor, data):
        assert descriptor == 11
        reader = run.wire.FrameReader()
        batch = [frame for b in data if (frame := reader.feed(b))]
        decoded = []
        for frame in batch:
            op, seq8 = frame[:2]
            fields = run.wire.parse_tlvs(frame[2:])
            seq = int.from_bytes(fields[run.wire.TAG_SEQ32], "little")
            assert seq8 == (seq & 255)
            if op == run.wire.CMD_HELLO:
                self.queue.extend(run.wire.build_control(run.wire.CMD_HELLO_ACK, seq8, seq))
                self.status(0, 0, 0, 0, 0, 0)
                continue
            if op == run.PAUSE:
                self.commands.append(("pause",))
                continue
            assert seq == self.seq + 1
            self.seq = seq
            args = tuple(int.from_bytes(fields[k], "little") for k in (1, 2, 3))
            decoded.append((op, seq, args))
            self.queue.extend(run.wire.build_control(run.wire.CMD_QUEUE_ACK, seq8, seq,
                              tlv(run.wire.TAG_ACK_RESULT, run.wire.ACK_RESULT_ACCEPTED, 1)))
        if decoded:
            self.commands.extend(decoded)
            op, seq, args = decoded[0]
            if seq == 1:
                self.log.append("[Driver1Y] setup=ready uart=ok op=0 SGTHRS=20 TCOOLTHRS=1000")
            if op in (run.HOME_X, run.HOME_Y):
                axis = (run.HOME_X, run.HOME_Y).index(op)
                if axis == 0:
                    self.log.append("[Driver1Y] shared2208=transmitted")
                self.log.append(f"[YFixture] homed axis={axis} start=0 fine={(-15000, -54000)[axis]} end=250")
                self.pos[axis] = 250
            else:
                path = "xy" if op == run.ABS_XY else "y"
                self.log.append(f"[Driver1Y] dispatch={path} seq={seq}")
            if len(decoded) == 2:
                self.status(seq, seq-1, seq+1, seq-1, 1, 0)
                if self.fault == "no trip":
                    self.status(seq+1, seq+1, seq+1, seq+1, 0, 0)
                else:
                    self.log.extend([f"[Driver1Y] PG15 timer-stop seq={seq} x={40 if path == 'xy' else 0} y=800",
                                     "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"])
                    self.status(seq+1, seq-1, seq+1, seq+1, 0, 1)
            else:
                if op == run.ABS_XY:
                    self.pos[:] = args[:2]
                self.status(seq, seq, seq, seq, 0, 0)
        return len(data)

def simulate_ports(module, monkeypatch, board):
    @contextmanager
    def record(trial):
        trial.lines = board.log
        yield
        (trial.folder / "boot.log").write_text("\n".join(board.log))
    monkeypatch.setattr(module.Trial, "record_log", record)
    monkeypatch.setattr(module, "os", SimpleNamespace(read=board.read, write=board.write))
    monkeypatch.setattr(module, "port", board.port)
    monkeypatch.setattr(select, "select", lambda *args: ([11] if board.queue else [], [], []))
    monkeypatch.setitem(sys.modules, "termios", SimpleNamespace(tcflush=board.flush, TCIFLUSH=0))


@pytest.mark.parametrize("fault", [None, "wrong switch", "wrong mark", "no trip", "lost link"])
def test_two_pulls_through_native_frames(tmp_path, monkeypatch, fault):
    board = SimulatedBoard(fault)
    simulate_ports(run, monkeypatch, board)
    owner = SimpleNamespace(id="test", conn=sqlite3.connect(":memory:"), closing=lambda: False)
    def execute():
        return run.run_trials(owner, tmp_path, 15, lambda _, prior, trial: (prior+1, 100+prior),
                              board.gate, lambda seconds: None)
    y = (run.MOVE_Y, 1, (1, 1200, 2000))
    retreat = (run.MOVE_Y, 2, (0, 50, 2000))
    try:
        if fault:
            with pytest.raises((ValueError, OSError)):
                execute()
            if fault == "wrong switch":
                assert not board.commands and "y-power" not in board.gates
            if fault in ("lost link", "no trip"):
                assert board.commands == ([y, retreat] if fault == "no trip" else []) + [("pause",)]
                assert "xy-reset" not in board.gates
            if fault == "wrong mark":
                assert not any(c[0:2] == (run.ABS_XY, 4) for c in board.commands)
        else:
            rows = execute()
            assert [r["boot"] for r in rows] == [16, 17]
            assert rows[1]["mark"] == (15000, 54000)
            assert [r["timer_stop_edges"] for r in rows] == [dict(x=0, y=800), dict(x=40, y=800)]
            assert board.commands == [y, retreat, (run.HOME_X, 1, run.HOME), (run.HOME_Y, 2, run.HOME),
                (run.ABS_XY, 3, (15000, 54000, 2000)), (run.ABS_XY, 4, (15064, 55200, 2000)),
                (run.MOVE_Y, 5, (0, 50, 2000))]
            assert board.gates == ["y-reset", "y-switch", "y-power", "y-off", "xy-reset", "xy-switch",
                                   "xy-power", "return", "mark", "xy-off"]
        history = board.commands.copy()
        with pytest.raises(sqlite3.IntegrityError):
            execute()
        assert board.commands == history
    finally:
        owner.conn.close()


def test_witness_requires_fresh_pin_reset_and_bounded_homing():
    counts = dict(fault_count=0, watchdog_count=0)
    line = "[YFixture] boot=7 csr=04000003 prior=0 prior_csr=00000000"
    raw = dict(run_id=44, startup_reset_report=dict(boot_count=7, reset_seq32=44, reset_cause=2, recovery_boot=0, **counts))
    assert run.check_reset(raw, 6, 7, {42}, [line], counts) == "pin"
    for changed in (dict(reset_cause=4), dict(boot_count=8), dict(reset_seq32=43), dict(recovery_boot=1)):
        with pytest.raises(ValueError):
            run.check_reset(dict(raw, startup_reset_report=dict(raw["startup_reset_report"], **changed)), 6, 7, {42}, [line], counts)
    with pytest.raises(ValueError):
        run.check_reset(raw, 6, 7, {44}, [line], counts)
    # Reproduce LC-001's 4 -> 6 boot counter and intentional recovery reset.
    raw["startup_reset_report"].update(boot_count=6, reset_cause=3, recovery_boot=1)
    chained = "[YFixture] boot=6 csr=14000003 prior=5 prior_csr=04000003"
    assert run.check_reset(raw, 4, 6, {42}, [chained], counts) == "pin_then_startup_recovery"
    for lines in ([], [chained]*2, [chained.replace("prior=5", "prior=4")],
                  *([chained.replace("04000003", flags)] for flags in ("06000003", "0c000003", "24000003", "14000003"))):
        with pytest.raises(ValueError):
            run.check_reset(raw, 4, 6, {42}, lines, counts)
    with pytest.raises(ValueError):
        run.check_reset(raw, 3, 6, {42}, [chained], counts)
    with pytest.raises(ValueError):
        run.check_reset(raw, 4, 6, {42}, [chained], dict(counts, watchdog_count=1))
    for fine in (0, 900, -65002, -34001):
        with pytest.raises(ValueError):
            run.marked_position([f"[YFixture] homed axis=1 start=0 fine={fine} end=250"], 1)


def test_distinct_grant_pins_image_and_release():
    from test_pi_development_firmware import firmware
    key = str(uuid4())
    image = hashlib.sha256((Path(firmware.REPO_ROOT) / firmware.ARTIFACT_RELATIVE_PATH).read_bytes()).hexdigest()
    request = dict(action="attended-driver1", attended_driver1_id=key, bench_mode=True,
                   attended_confirmation=contract.DRIVER1_CONFIRMATION, port=contract.LC001_UART,
                   machine_uuid=contract.LC001_MACHINE_UUID, pilot_target_policy=contract.LC001_WIRED_POLICY,
                   released_tag="v1.3.1", operator="test", expected_commit="a"*40,
                   windows_transaction_id=key, development_artifact_sha256=image,
                   pilot_candidates=[dict(commit="a"*40, sha256=image)])
    ns = {"__name__": "offline_worker"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, ns)
    grant = ns["session_grant"](request)
    assert grant["max_attempts"] == 1 and grant["restore_on_close"]
    for changes in (dict(development_artifact_sha256="b"*64), dict(released_tag="v1.3.4"),
                    dict(attended_confirmation=contract.SOCKET6_DIAG_CONFIRMATION),
                    dict(attended_socket6_id=key), dict(timed_pilot_id=key)):
        with pytest.raises(ValueError):
            ns["session_grant"](dict(request, **changes))


@pytest.mark.parametrize("fault", [None, "bad boot", "no trip"])
def test_windows_to_pi_driver1_roundtrip(pilot, bench, monkeypatch, fault):
    from test_pi_development_firmware import firmware
    board = SimulatedBoard(fault)
    uart = str(pilot.port)
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    monkeypatch.setattr(firmware.pilot_contract, "DRIVER1_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "DRIVER1_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "LC001_UART", uart)
    pin = pilot.worker["pin_runner"]
    def prepare(*args, **kwargs):
        root = pin(*args, **kwargs)
        monkeypatch.syspath_prepend(str(root / "tools"))
        for name in ("qualification", "qualification.driver1_y_run", "qualification.driver1_y_report"):
            monkeypatch.setitem(sys.modules, name, None)
            del sys.modules[name]
        module = importlib.import_module("qualification.driver1_y_run")
        simulate_ports(module, monkeypatch, board)
        return root
    monkeypatch.setitem(pilot.worker, "pin_runner", prepare)
    real_run = pilot.worker["run"]
    def collect(command, **kwargs):
        result = real_run(command, **kwargs)
        if "bash" in command:
            path = Path(command[command.index("--report")+1])
            if path.parent.name == "candidate-1":
                raw = json.loads(path.read_bytes())
                raw["startup_reset_report"] = dict(fault_count=0, watchdog_count=0)
                path.write_text(json.dumps(raw))
        if "--out" in command:
            path = Path(command[command.index("--out")+1])
            raw = json.loads(path.read_bytes())
            xy = path.parent.name == "driver1-xy-witness"
            crash = next(row for row in raw["results"] if row["test_id"] == 1041)
            crash["metrics"]["boot"] += 3 if xy else 2
            boot = crash["metrics"]["boot"]
            board.log.append(f"[YFixture] boot={boot} csr=04000003 prior=0 prior_csr=00000000" if xy else
                             f"[YFixture] boot={boot} csr=14000003 prior={boot-1} prior_csr=04000003")
            raw["run_id"] += int(xy)
            for item in raw["host_checks"]:
                item["details"]["run_id"] = raw["run_id"]
            raw["startup_reset_report"] = dict(boot_count=boot, recovery_boot=0 if xy else 1,
                reset_cause=4 if fault == "bad boot" else 2 if xy else 3, reset_seq32=raw["run_id"],
                watchdog_count=0, fault_count=0)
            path.write_text(json.dumps(raw))
        if "bash" in command and Path(command[command.index("--report")+1]).parent.name == "released-restore":
            assert board.gates[-1] == "recovery"
        return result
    monkeypatch.setitem(pilot.worker, "run", collect)
    def operator(db, session, token, stage):
        if stage == "recovery":
            board.gates.append(stage)
            return {"stage": stage}
        return board.gate(stage.removeprefix("driver1-"), token)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    monkeypatch.setattr(service_motion, "wait_for_operator", operator)
    session = str(uuid4())
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, report = pilot.attempt("--action", "attended-driver1", "--candidate-commit", pilot.commit,
        "--attended-driver1-id", session, "--attended-confirmation", contract.DRIVER1_CONFIRMATION,
        "--pilot-machine-uuid", pilot.uuid, "--bench-mode", "--execute", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    suite = remote["driver1_y"]
    assert (code == 0) == (fault is None), suite
    assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    if fault is None:
        assert len(suite["trials"]) == len(suite["witnesses"]) == 2 and suite["flash_count"] == 0
    else:
        assert "xy-reset" not in board.gates
        if fault == "bad boot":
            assert not board.commands
