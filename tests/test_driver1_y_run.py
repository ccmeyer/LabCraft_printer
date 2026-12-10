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
        self.boot = 15

    @contextmanager
    def port(self, path, *, readonly):
        assert (path, readonly) in ((run.LOG, True), (run.UART, False))
        yield 10 if readonly else 11

    def gate(self, stage, token):
        assert "driver1-" + stage in service_motion.PROMPTS
        self.gates.append(stage)
        if self.fault == "declined":
            raise ValueError("fixture declined")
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
        if self.fault == "lost link" and self.gates:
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
                self.log.append(f"[YFrame] hello={seq} boot={self.boot + int(self.fault == 'bad boot')} inputs=0")
                self.queue.extend(run.wire.build_control(run.wire.CMD_HELLO_ACK, seq8, seq))
                self.status(0, 0, 0, 0, 0, 0)
                continue
            if op == run.PAUSE:
                self.commands.append(("pause",))
                continue
            assert seq == self.seq + 1
            self.seq = seq
            args = tuple(int.from_bytes(fields[k], "little", signed=op == run.ABS_XY) for k in (1, 2, 3))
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
            elif op != run.SET_MAX_SPEED:
                path = "xy" if op == run.ABS_XY else "y"
                self.log.append(f"[Driver1Y] dispatch={path} seq={seq}")
            if len(decoded) == 2:
                self.status(seq, seq-1, seq+1, seq-1, 1, 0)
                self.log.append("[YFrame] crossing=3200 gap=800 peak=2000 margin=1000")
                if self.fault == "no trip":
                    self.log.append("[Driver1Y] fault=no DIAG at edge cap; position invalid; reset and re-home required")
                else:
                    edges = {"early": 3999, "at cap": 5000}.get(self.fault, 4999)
                    self.log.extend([f"[Driver1Y] PG15 timer-stop seq={seq} x={round(256*edges/5160)} y={edges}",
                                     "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"])
                if self.fault == "dispatched retreat":
                    self.log.append(f"[Driver1Y] dispatch=y seq={seq+1}")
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


@pytest.mark.parametrize("fault,reason", [(None, None), ("declined", "declined"),
    ("early", "Early DIAG"), ("at cap", "at or beyond"), ("no trip", "no DIAG at edge cap"),
    ("dispatched retreat", "dispatch"), ("lost link", "disconnected"), ("bad boot", "Wrong candidate boot")])
def test_frame_trial_through_native_frames(tmp_path, monkeypatch, fault, reason):
    board = SimulatedBoard(fault)
    simulate_ports(run, monkeypatch, board)
    owner = SimpleNamespace(id="test", conn=sqlite3.connect(":memory:"), closing=lambda: False)
    def execute():
        return run.run_trials(owner, tmp_path, 15, 111, 800, board.gate, lambda seconds: None)
    try:
        if fault:
            with pytest.raises((ValueError, OSError), match=reason):
                execute()
            if fault in ("bad boot", "lost link", "declined"):
                assert not [c for c in board.commands if c != ("pause",)]
        else:
            row, = execute()
            assert row["timer_stop_edges"] == {"x": 248, "y": 4999}
            assert row["edges_after_crossing"] == 1799 and row["edges_after_expected_contact"] == 999
            assert board.commands == [(run.HOME_X, 1, run.HOME), (run.HOME_Y, 2, run.HOME),
                    (0x40, 3, (0, 2000, 0)), (0x40, 4, (1, 2000, 0)),
                    (run.ABS_XY, 5, (8000, 3200, 2000)), (run.ABS_XY, 6, (7744, -1960, 2000)),
                    (run.MOVE_Y, 7, (1, 50, 2000))]
            assert board.gates == ["frame-power"]
        history = board.commands.copy()
        with pytest.raises(sqlite3.IntegrityError):
            execute()
        assert board.commands == history
    finally:
        owner.conn.close()


def test_distinct_grant_pins_image_and_release():
    from test_pi_development_firmware import firmware
    key = str(uuid4())
    image = hashlib.sha256((Path(firmware.REPO_ROOT) / firmware.ARTIFACT_RELATIVE_PATH).read_bytes()).hexdigest()
    request = dict(driver1_frame_gap_edges=1600, action="attended-driver1", attended_driver1_id=key, bench_mode=True,
                   attended_confirmation=contract.DRIVER1_CONFIRMATION, port=contract.LC001_UART,
                   machine_uuid=contract.LC001_MACHINE_UUID, pilot_target_policy=contract.LC001_WIRED_POLICY,
                   released_tag="v1.3.1", operator="test", expected_commit="a"*40,
                   windows_transaction_id=key, development_artifact_sha256=image,
                   pilot_candidates=[dict(commit="a"*40, sha256=image)])
    ns = {"__name__": "offline_worker"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, ns)
    grant = ns["session_grant"](request)
    assert grant["max_attempts"] == 1 and grant["restore_on_close"]
    for changes in (dict(driver1_frame_gap_edges=None), dict(driver1_frame_gap_edges=True),
                    dict(driver1_frame_gap_edges=1201), dict(driver1_frame_gap_edges=1802),
                    dict(development_artifact_sha256="b"*64), dict(released_tag="v1.3.4"),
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
                board.boot = next(row["metrics"]["boot"] for row in raw["results"] if row["test_id"] == 1041)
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
        "--driver1-frame-gap-edges", "800", "--attended-driver1-id", session, "--attended-confirmation", contract.DRIVER1_CONFIRMATION,
        "--pilot-machine-uuid", pilot.uuid, "--bench-mode", "--execute", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    suite = remote["driver1_y"]
    assert (code == 0) == (fault is None), suite
    assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    if fault is None:
        assert len(suite["trials"]) == 1 and suite["flash_count"] == 0
        assert board.gates == ["frame-power", "recovery"]
    elif fault == "bad boot":
        assert "frame-power" not in board.gates and not [c for c in board.commands if c != ("pause",)]


def test_new_grant_rejects_unmeasured_geometry_and_obsolete_confirmation():
    request = dict(attended_driver1_id=str(uuid4()), bench_mode=True,
                   attended_confirmation=contract.DRIVER1_CONFIRMATION)
    for gap in (None, False, "1600", 798, 1001, 1802):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=gap))
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=1600,
            attended_confirmation="I authorize the attended DRIVER1 Y and XY padded-stop trials with motor power initially off"))
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=800,
            attended_confirmation="I authorize the attended DRIVER1 home-side Y frame-stop trial with motor power initially off"))
