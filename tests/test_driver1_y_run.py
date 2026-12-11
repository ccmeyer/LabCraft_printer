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
        self.search = False
        self.threshold = 0
        self.free = False
        self.measure = 0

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
                self.search = seq >> 16 in (0x5a75, 0x5853)
                prefix = "[XFixture]" if seq >> 16 == 0x5853 else "[YFrame]"
                self.log.append(f"{prefix} hello={seq} boot={self.boot + int(self.fault == 'bad boot')} inputs=0")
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
            if self.search:
                self.search_commands(decoded)
                return len(data)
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

    def search_commands(self, decoded):
        op, seq, args = decoded[0]
        if op == run.wire.CMD_SELFTEST_START:
            release = self.threshold != 0 and not self.free
            mode = args[2] & 0xf000
            self.free = mode in (0xa000, 0xc000)
            self.rate = 7589 if mode in (0xb000, 0xc000) else 2000
            number, self.threshold = divmod(args[2] & 0xfff, 64)
            self.measure = seq + 6 + int(release)
            self.log.append(f"[YSearch] trial={number+1} seq={seq} threshold={self.threshold} "
                            f"free={int(self.free)} release={int(release)} rate={self.rate}")
        elif op in (run.HOME_X, run.HOME_Y):
            axis = int(op == run.HOME_Y)
            self.log.append(f"[YFixture] homed axis={axis} start={self.pos[axis]} fine=-500 end=250")
            self.pos[axis] = 250
        elif op == run.MOVE_Y:
            assert args == (1, 2400, 1000)
            self.pos[1] += 2400
            self.log.append("[YFixture] inputs=0")
        elif op == run.ABS_XY:
            if seq == self.measure:
                self.log.append(f"[YSearch] armed seq={seq} SGTHRS={self.threshold} TCOOLTHRS=1000")
            self.log.append(f"[Driver1Y] dispatch=xy seq={seq}")
            if len(decoded) == 2:
                assert args == (7744, -1960, self.rate) and decoded[-1][2] == (1, 50, 2000)
                hit = self.threshold != 30
                self.status(seq, seq-1, seq+1, seq-1, 1, 0)
                if self.fault != "missing speed":
                    self.log.append(f"[YSearch] speed seq={seq} TSTEP={round(1500000/self.rate)} stealth=1")
                raw = 3180
                after = (-20 if self.rate == 2000 else 20) if hit else 128
                y = raw + 708 + after
                self.log.extend(["[YFixture] inputs=2",
                    f"[YTiming] seq={seq} raw={raw} confirmed={raw+round(self.rate*0.015)} hz={self.rate} "
                    f"switch_us={round((708+after)*1e6/self.rate)} "
                    f"contact_us={round(after*1e6/self.rate) if after >= 0 else 0xffffffff}"])
                source = "PG15" if hit else "guard"
                fault = "PG15 DIAG" if hit else "no DIAG at edge cap"
                self.log.append(f"[Driver1Y] {source} timer-stop seq={seq} x={round(256*y/5160)} y={y}")
                self.log.append(f"[Driver1Y] fault={fault}; position invalid; reset and re-home required")
                self.status(seq+1, seq-1, seq+1, seq+1, 0, 1)
                return
            if self.free and seq == self.measure:
                assert args == (7744, 2840, self.rate)
                if self.fault == "free false stop":
                    self.log.extend([f"[Driver1Y] PG15 timer-stop seq={seq} x=22 y=450",
                        "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"])
                    self.status(seq, seq-1, seq, seq, 0, 1)
                    return
                self.log.extend([f"[YSearch] speed seq={seq} TSTEP={round(1500000/self.rate)} stealth=1",
                                 f"[YClear] seq={seq} hz={self.rate}"])
            if self.free and self.fault == "false at 40" and self.threshold == 40 and seq == self.measure+5:
                self.log.extend([f"[Driver1Y] PG15 timer-stop seq={seq} x=0 y=2900",
                    "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"])
                self.status(seq, seq-1, seq, seq, 0, 1)
                return
            self.pos = list(args[:2])
        self.status(seq, seq, seq, seq, 0, 0)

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
    image = contract.DRIVER1_IMAGE  # The earlier Y profile retains its own pinned candidate.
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


@pytest.mark.parametrize("fault,search", [(None, False), ("bad boot", False), ("no trip", False),
                                          (None, True), ("missing speed", True), ("bad boot", True),
                                          ("free false stop", True), ("false at 40", True),
                                          (None, "x"), ("free trip at 24", "x"), ("contact miss at 24", "x"), ("late fast at 24", "x"), ("fast miss at 24", "x"),
                                          ("miss below 24", "x"), ("mismatched speed", "x"), ("unwitnessed", "x"), ("spread", "x"),
                                          ("wrong source", "x"), ("missing speed", "x"), ("alias", "x")])
def test_windows_to_pi_driver1_roundtrip(pilot, bench, monkeypatch, fault, search):
    from test_pi_development_firmware import firmware
    x_search = search == "x"
    if x_search:
        from test_x_threshold_search import XBoard
    board = XBoard(fault) if x_search else SimulatedBoard(fault)
    uart = str(pilot.port)
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    image_key = "X_SEARCH_IMAGE" if x_search else "DRIVER1_IMAGE"
    monkeypatch.setattr(firmware.pilot_contract, image_key, digest)
    monkeypatch.setitem(pilot.worker, image_key, digest)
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
        *(["--x-threshold-search"] if x_search else
          ["--driver1-threshold-search", "--driver1-frame-gap-edges", "708"] if search else ["--driver1-frame-gap-edges", "800"]),
        "--attended-driver1-id", session, "--attended-confirmation",
        contract.X_SEARCH_CONFIRMATION if x_search else contract.DRIVER1_SEARCH_CONFIRMATION if search else contract.DRIVER1_CONFIRMATION,
        "--pilot-machine-uuid", pilot.uuid, "--bench-mode", "--execute", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    suite = remote["x_threshold_search" if x_search else "driver1_y"]
    x_qualified = {None: 20, "free trip at 24": 16, "miss below 24": 24,
                   "contact miss at 24": 25, "late fast at 24": 25, "fast miss at 24": 25}
    assert (code == 0) == (fault in x_qualified if x_search else fault in (None, "false at 40")), suite
    assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    if x_search:
        report = suite["search"]
        assert board.gates[0] == "x-search-power" and board.gates[-1] == "recovery"
        if fault in x_qualified:
            candidate = x_qualified[fault]
            assert report["status"] == "qualified" and report["candidate"] == candidate
            if fault == "free trip at 24":
                rejected, = [row for row in report["trials"] if row["result"] == "early"]
                assert (rejected["source"], rejected["leg"], rejected["stopped_x"]) == ("X-right PE2 DIAG", 3, 695)
            assert report["protection_end_edges"] - report["gap_edges"] == report["allowance_edges"] == 320
            assert report["cutoff_edges_by_rate"] == {"2000": 2000, "7589": 2500}
            if fault in ("late fast at 24", "fast miss at 24"):
                fast_contact = report["trials"][3]
                assert fast_contact["matched_free_trial"] == 3
                assert fast_contact["cutoff_edges"] == 2500
                if fault == "late fast at 24":
                    assert (fast_contact["result"], fast_contact["edges_after_crossing"]) == ("late", 2140)
                else:
                    assert (fast_contact["result"], fast_contact["source"]) == ("miss", "guard")
                assert (report["trials"][4]["threshold"], report["trials"][4]["fixture"]) == (25, "free")
            assert board.gates == ["x-search-power", "x-search-reference", "recovery"]
            assert len(report["trials"]) <= 20
            for rate in (2000,7589):
                counts = report["counts"][str(candidate)][str(rate)]
                assert counts["free"]["clear"] >= 2 and counts["contact"]["hit"] == 5
            for row in report["trials"]:
                if row["fixture"] == "contact":
                    control = report["trials"][row["matched_free_trial"]-1]
                    assert control["result"] == "clear" and control["rate"] == row["rate"]
                    assert control["threshold"] == row["threshold"]
        else:
            assert report["status"] != "qualified" and report["candidate"] is None
            if fault == "mismatched speed":
                assert "speeds disagree" in report["error"]
    elif search and fault != "bad boot":
        assert board.gates == ["search-power", "recovery"]
        report = suite["search"]
        assert report["contact_tolerance_edges"] == 20
        if fault == "free false stop":
            assert report["status"] == "no_qualified_setting" and report["pending"] is None
            assert report["counts"]["30"]["2000"]["free"] == {"early": 1}
            assert board.commands[-1] == ("pause",)
        elif fault == "missing speed":
            assert report["status"] == "interrupted" and report["pending"]["number"] == 2
        else:
            candidate = 35 if fault == "false at 40" else 40
            assert report["status"] == "qualified" and report["candidate"] == candidate
            assert len(suite["trials"]) <= 20 and suite["flash_count"] == 0
            if fault == "false at 40":
                assert next(row for row in suite["trials"] if row["threshold"] == 40)["leg"] == 5
            for rate in (2000, 7589):
                counts = report["counts"][str(candidate)][str(rate)]
                assert counts == {"free": {"clear": 2}, "contact": {"hit": 5}}
                hits = [row for row in suite["trials"] if row["threshold"] == candidate
                        and row["rate"] == rate and row["fixture"] == "contact"]
                assert all(row["within_contact_tolerance"] for row in hits)
                assert {row["edges_after_expected_contact"] for row in hits} == {-20 if rate == 2000 else 20}
                assert all(row["tstep"] == round(1500000/rate) for row in suite["trials"]
                           if row["threshold"] == candidate and row["rate"] == rate)
    elif fault is None:
        assert len(suite["trials"]) == 1 and suite["flash_count"] == 0
        assert board.gates == ["frame-power", "recovery"]
    elif fault == "bad boot":
        assert not {"frame-power", "search-power"}.intersection(board.gates)
        assert not [c for c in board.commands if c != ("pause",)]


def test_new_grant_rejects_unmeasured_geometry_and_obsolete_confirmation():
    request = dict(attended_driver1_id=str(uuid4()), bench_mode=True,
                   attended_confirmation=contract.DRIVER1_CONFIRMATION)
    search = dict(request, driver1_frame_gap_edges=708, driver1_threshold_search=True,
                  attended_confirmation=contract.DRIVER1_SEARCH_CONFIRMATION)
    assert contract.fixture_grant("attended-driver1", search) == request["attended_driver1_id"]
    for changes in (dict(driver1_frame_gap_edges=800), dict(driver1_frame_gap_edges=708.0),
                    dict(driver1_frame_gap_edges=1600), dict(driver1_threshold_search=False),
                    dict(attended_confirmation=contract.DRIVER1_CONFIRMATION)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(search, **changes))
    for gap in (None, False, "1600", 708, 798, 1001, 1802):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=gap))
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=1600,
            attended_confirmation="I authorize the attended DRIVER1 Y and XY padded-stop trials with motor power initially off"))
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-driver1", dict(request, driver1_frame_gap_edges=800,
            attended_confirmation="I authorize the attended DRIVER1 home-side Y frame-stop trial with motor power initially off"))
