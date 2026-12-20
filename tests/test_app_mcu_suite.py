import copy
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
import Machine_FreeRTOS as mcu
from Controller import Controller
from Model import Model
from test_mcu_reader_liveness import LiveSerial
from test_serial_reader import _frame, _tlv
from test_hil_safe_pilot import bench, pilot, contract
from test_timed_safe_pilot import campaign
from tools.qualification import app_mcu_report as report, app_mcu_session as session, app_mcu_suite as suite
from tools.qualification import regulator_recovery as recovery, regulator_recovery_report as recovery_report


def status(seq=0, depth=True, paused=False):
    data = b"".join(_tlv(k, seq.to_bytes(4, "little")) for k in (
        mcu.TAG_CURR_CMD, mcu.TAG_LAST_CMD, mcu.TAG_LAST_ACCEPTED_CMD, mcu.TAG_LAST_RETIRED_CMD))
    data += _tlv(mcu.TAG_TRANSPORT_PAUSED, bytes([paused])) + _tlv(mcu.TAG_PAUSE_WATERMARK_REACHED, bytes(1))
    data += _tlv(mcu.TAG_CMD_DEPTH if depth else mcu.TAG_X_POS, bytes(4))
    return _frame(bytes([mcu.CMD_STATUS]) + data)


class Board(LiveSerial):
    def __init__(self, partial_first, fault):
        super().__init__()
        self.partial_first, self.fault = partial_first, fault

    def write(self, data):
        length = super().write(data)
        opcode, seq = data[2], int.from_bytes(data[6:10], "little")
        def ack(code, extra=b""):
            return _frame(bytes([code, seq & 255]) + _tlv(mcu.ACK_TLV_SEQ32, data[6:10]) + extra)
        if opcode == mcu.HELLO:
            reply = ack(mcu.HELLO_ACK, _tlv(mcu.ACK_TLV_CAPABILITIES, mcu.REQUIRED_TRANSPORT_CAPS.to_bytes(4, "little")))
            partial, full = status(depth=False), status(paused=self.fault == "retained")
            reply += partial + full if self.partial_first else full + partial
        elif opcode == mcu.CMD_MAP["WAIT"]:
            reply = ack(mcu.CMD_QUEUE_ACK, _tlv(mcu.ACK_TLV_RESULT, bytes([mcu.ACK_RESULT_ACCEPTED]))) + status(seq)
        elif opcode == mcu.CLEAR_QUEUE:
            reply = ack(mcu.CLEAR_ACK) + status(1, depth=False)
            if self.fault != "missing_depth":
                reply += status(1)
        elif opcode == mcu.GOODBYE:
            reply = ack(mcu.BYE_ACK) + ack(mcu.BYE_DONE)
        else:
            pytest.fail(f"Unexpected wire command {opcode}")
        self.append_inbound(reply)
        return length


class RetainedBoard(LiveSerial):
    def __init__(self, fault):
        super().__init__()
        self.fault = fault
        self.repeat = b""
        self.receipt = 0

    def status(self, state, attempt=0):
        data = b"".join(_tlv(k, bytes(4)) for k in (
            mcu.TAG_CURR_CMD, mcu.TAG_LAST_CMD, mcu.TAG_LAST_ACCEPTED_CMD,
            mcu.TAG_LAST_RETIRED_CMD, mcu.TAG_PAUSE_AFTER_CMD, mcu.TAG_CMD_DEPTH))
        data += _tlv(mcu.TAG_TRANSPORT_PAUSED, bytes([state != 0])) + _tlv(mcu.TAG_PAUSE_WATERMARK_REACHED, bytes(1))
        motion = mcu.REGULATOR_STATUS_V1.pack(
            1, state, int(self.fault == "refuel"), 10, 9, 0xFA, int(self.fault == "new"),
            77, 1, 0, self.session, self.receipt, attempt)
        return _frame(bytes([mcu.CMD_STATUS]) + data + _tlv(mcu.TAG_REGULATOR_MOTION, motion))

    def write(self, data):
        length = super().write(data)
        opcode, seq = data[2], int.from_bytes(data[6:10], "little")
        def ack(code, extra=b""):
            return _frame(bytes([code, seq & 255]) + _tlv(mcu.ACK_TLV_SEQ32, data[6:10]) + extra)
        if opcode == mcu.HELLO:
            self.session = int.from_bytes(data[18:22], "little")
            caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION
            reply = ack(mcu.HELLO_ACK, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little")))
            self.repeat = self.status(1)
        elif opcode == mcu.CLEAR_QUEUE:
            reply = ack(mcu.CLEAR_ACK)
            self.receipt = seq
            self.repeat = self.status(2)
        elif opcode == mcu.RECOVER_REGULATORS:
            assert data == mcu.build_frame(opcode, seq, p1=77, p2=self.session, p3=self.receipt)
            reply = self.status(3, seq)
            self.repeat = self.status(0, seq)
        elif opcode == mcu.GOODBYE:
            reply = ack(mcu.BYE_ACK) + ack(mcu.BYE_DONE)
            self.repeat = b""
        else:
            pytest.fail("Unexpected recovery command")
        self.append_inbound(reply + self.repeat)
        return length


def answer_prompts(monkeypatch, deny=None):
    gates = recovery.gates
    original = gates.open_gate
    def answer(db, session_id, run, stage, seconds):
        original(db, session_id, run, stage, seconds)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE stage=?", (stage,)).fetchone()
        gates.answer_gate(db, session_id, run, stage, nonce, stage != deny)
    monkeypatch.setattr(gates, "open_gate", answer)


def exercise_recovery(tmp_path, monkeypatch, permit, board, deny=None):
    from PySide6.QtCore import QTimer
    answer_prompts(monkeypatch, deny)
    profile = suite.UART_PROFILE
    model = Model(profile=profile, config_root=tmp_path / "config", experiments_root=tmp_path / "experiments",
                  calibration_memory_root=tmp_path / "memory")
    trace = suite.Trace()
    machine = recovery.RecoveryMachine(model, trace, permit.write, serial_factory=lambda *a, **k: board,
                                       black_box_log_dir=tmp_path)
    controller = Controller(machine, model, profile=profile)
    timer = QTimer()
    timer.timeout.connect(lambda: board.append_inbound(board.repeat))
    timer.start(35)
    try:
        recovery.run_recovery(machine, controller, trace, permit, timeout=2)
    finally:
        timer.stop()
    return trace.events


@pytest.mark.parametrize("fault,allowed", [
    (None, 4), ("refuel", 1), ("new", 1), ("regulator-clear", 1), ("regulator-home", 2), ("expired", 2),
])
def test_retained_limit_recovery_uses_live_operator_decisions_and_only_four_frames(
        qapp, tmp_path, monkeypatch, fault, allowed):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(id,state,close_requested,boot,expires)")
        db.execute("INSERT INTO sessions VALUES('s','open',0,'b',1000)")
        db.commit()
        monkeypatch.setattr(recovery.gates.hil, "hil_boot_id", lambda: "b")
        monkeypatch.setattr(recovery.gates.hil, "hil_clock", lambda: 1)
        permit = SimpleNamespace(db=db, session="s", binding={"safe_run": 88},
                                 check=lambda: None, write=lambda op: op())
        board = RetainedBoard(fault)
        if fault == "expired":
            def expire_on_home(op):
                if len(board.writes) == 2:
                    monkeypatch.setattr(recovery.gates.hil, "hil_clock", lambda: 122)
                op()
            permit.write = expire_on_home
        if fault:
            with pytest.raises(ValueError, match="retained print limit|confirmation|App rejected REHOME"):
                exercise_recovery(tmp_path, monkeypatch, permit, board, fault)
        else:
            events = exercise_recovery(tmp_path, monkeypatch, permit, board)
            recovery_report.verify_gates(db, "s", 88, events)
            assert recovery_report.analyze(events)[0]["pass"]
            with pytest.raises(ValueError):
                recovery_report.analyze([e for e in events if e["kind"] != "CLEAR_ACK"])
            with pytest.raises(ValueError):
                recovery_report.verify_gates(db, "s", 89, events)
        assert [frame[2] for frame in board.writes] == [
            mcu.HELLO, mcu.CLEAR_QUEUE, mcu.RECOVER_REGULATORS, mcu.GOODBYE][:allowed]
        assert not board.is_open


def exercise(tmp_path, partial_first=True, fault=None):
    profile = suite.UART_PROFILE
    model = Model(profile=profile, config_root=tmp_path / "config", experiments_root=tmp_path / "experiments",
                  calibration_memory_root=tmp_path / "memory")
    opened = []
    def serial_factory(*args, **kwargs):
        port = Board(partial_first, fault if opened else None)
        opened.append(port)
        return port
    trace = suite.Trace()
    machine = suite.ObservedMachine(model, trace, lambda f: f(), serial_factory=serial_factory, black_box_log_dir=tmp_path)
    controller = Controller(machine, model, profile=profile)
    suite.run_cases(machine, controller, trace, lambda: None, timeout=2)
    return trace.events


@pytest.mark.parametrize("partial_first", [True, False])
def test_two_cases_use_real_qt_reader_controller_and_one_uart(qapp, tmp_path, partial_first):
    events = exercise(tmp_path, partial_first)
    first, second = report.analyze(events)
    assert first["pass"] and second["pass"]
    assert first["details"]["partial_before_healthy"] is partial_first
    assert second["details"]["partial_after_ack"] is True
    # Replay the two original false passes against the independent evidence checks.
    early = copy.deepcopy(events)
    wait = next(e for e in early if e["kind"] == "tx_WAIT")
    early.remove(wait)
    early.insert(next(i for i,e in enumerate(early) if e["kind"] == "queue_wait") + 1, wait)
    assert not report.analyze(early)[0]["pass"]
    partial = next(e for e in events if e["case"] == report.CLEAR and e["kind"] == "status" and "cmd_depth" not in e)
    confirmation = next(e for e in events if e["kind"] == "clear_status_confirmed")
    confirmation["rx"] = partial["rx"]
    assert not report.analyze(events)[1]["pass"]


@pytest.mark.parametrize("fault", ["missing_depth", "retained"])
def test_refuses_unconfirmed_clear_and_retained_fault(qapp, tmp_path, fault):
    with pytest.raises((TimeoutError, ValueError)):
        exercise(tmp_path, fault=fault)


@pytest.mark.parametrize("phase,frame", [
    (report.RECONNECT, mcu.build_frame(mcu.CMD_MAP["WAIT"], 1, p1=11, p2=0, p3=0)),
    (report.RECONNECT, mcu.build_frame(mcu.CMD_MAP["HOME_XY"], 1)),
    (report.RECONNECT, mcu.build_frame(mcu.CLEAR_QUEUE, 1)),
    (report.CLEAR, mcu.build_frame(mcu.CLEAR_QUEUE, 1)[:-1]),
])
def test_unauthorized_wire_bytes_are_rejected_before_serial_write(qapp, tmp_path, phase, frame):
    trace = suite.Trace()
    trace.case = phase
    writes = []
    machine = suite.ObservedMachine(None, trace, writes.append, black_box_log_dir=tmp_path)
    with pytest.raises(ValueError, match="Unexpected UART write"):
        machine._write_frame(frame)
    assert not writes and trace.error


def test_session_one_use_close_expiry_owner_and_no_write_after_revoke(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE sessions(id,state,close_requested,boot,expires)")
    db.execute("INSERT INTO sessions VALUES('s','open',0,'b',1000)")
    owner = SimpleNamespace(conn=db, id="s")
    monkeypatch.setattr(session.os, "getppid", session.os.getpid)
    monkeypatch.setattr(session.hil, "hil_boot_id", lambda: "b")
    monkeypatch.setattr(session.hil, "hil_clock", lambda: 1)
    token = session.issue(owner, {"commit": "a"})
    permit = session.Permit(db, "s", token)
    with pytest.raises(ValueError):
        session.Permit(db, "s", token)
    writes = []
    permit.write(lambda: writes.append(1))
    with db:
        db.execute("UPDATE sessions SET close_requested=1")
    with pytest.raises(ValueError):
        permit.write(lambda: writes.append(2))
    with db:
        db.execute("UPDATE sessions SET close_requested=0")
    monkeypatch.setattr(session.hil, "hil_clock", lambda: 400)
    with pytest.raises(ValueError):
        permit.write(lambda: writes.append(3))
    monkeypatch.setattr(session.hil, "hil_clock", lambda: 1)
    monkeypatch.setattr(session.os, "getppid", lambda: -1)
    with pytest.raises(ValueError):
        permit.write(lambda: writes.append(4))
    assert writes == [1]


@pytest.mark.parametrize("regulators", [False, True])
@pytest.mark.parametrize("fault", [None, "revoke", "bad_trace", "retest-reboot"])
def test_bench_case_failure_or_success_always_restores(pilot, bench, qapp, tmp_path, monkeypatch, fault, regulators):
    key = str(uuid4())
    if regulators:
        digest = hashlib.sha256(pilot.corrected).hexdigest()
        monkeypatch.setitem(pilot.worker, "M45_RECOVERY_IMAGE", digest)
        monkeypatch.setattr(contract, "M45_RECOVERY_IMAGE", digest)
        import time
        monkeypatch.setitem(pilot.worker, "time", SimpleNamespace(**{**vars(time), "sleep": lambda _: None}))
    else:
        trace = exercise(tmp_path)
    monkeypatch.setattr(session.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    pilot.fault = fault
    root = pilot.root / "control"
    run = pilot.worker["run"]

    def dispatch(command, **kw):
        if "tools.qualification.app_mcu_session" not in command:
            return run(command, **kw)
        assert kw["owned_group"] and "LABCRAFT_DFU_PERMIT" not in kw["env"]
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            permit = session.Permit(db, key, kw["env"]["LABCRAFT_APP_MCU_PERMIT"])
            if fault == "revoke":
                session.hil.hil_request_close(root, key)
                with pytest.raises(ValueError):
                    permit.write(lambda: pytest.fail("dispatched after revocation"))
                return subprocess.CompletedProcess(command, 2, "", "revoked")
            analyzer = recovery_report if regulators else report
            # The real child has a captured stdout separate from the Pi owner.
            with redirect_stdout(io.StringIO()):
                events = exercise_recovery(tmp_path, monkeypatch, permit, RetainedBoard(None)) if regulators else trace
            observed = {"status": "passed", "suite": analyzer.SUITE, "session": key, "binding": permit.binding,
                        "events": events, "host_checks": analyzer.analyze(events)}
            if fault == "bad_trace":
                observed["events"] = []
            filename = "attended-regulators.json" if regulators else "app-mcu.json"
            (Path(permit.binding["folder"]) / filename).write_bytes(report.evidence_bytes(observed))
            return subprocess.CompletedProcess(command, 0, "", "")
    monkeypatch.setitem(pilot.worker, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    action, selector, phrase, probe = (
        ("attended-regulators", "--attended-regulators-id", contract.ATTENDED_REGULATORS, "attended_regulators")
        if regulators else ("safe-pilot", "--app-mcu-id", contract.APP_MCU_CONFIRMATION, "app_mcu"))
    code, _, receipt = pilot.attempt("--action", action, "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        selector, key, "--attended-confirmation", phrase)
    assert "remote_roundtrip" in receipt, receipt.get("failure")
    remote = receipt["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote.get(probe, remote).get("error", remote.get("failure"))
    assert remote[probe]["status"] == ("passed" if fault is None else "failed")
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    assert [stage["safe_validation"]["result_count"] for stage in remote["stages"]] == [30, 30]
    if regulators:
        assert contract.requires_windows_heartbeat(pilot.last_request)
        with pytest.raises(ValueError, match="reviewed Pressure image"):
            pilot.worker["session_grant"](dict(pilot.last_request, development_artifact_sha256="0" * 64))
    for changes in ({"app_mcu_id": str(uuid4())}, {"pressure_freshness_id": key},
                    {"attended_confirmation": contract.ATTENDED_2104}, {"port": "wrong"}, {"bench_mode": False}):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **changes))
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)


@pytest.mark.parametrize("loss", ["eof", "timeout", "late-readable"])
def test_heartbeat_loss_during_candidate_blocks_app_and_restores_release(pilot, bench, monkeypatch, loss):
    key = str(uuid4())
    closed = threading.Event()
    worker = pilot.worker
    monkeypatch.setitem(worker, "LC001_UART", str(pilot.port))
    original_run = worker["run"]
    request_close = worker["hil_request_close"]
    def record_close(root, session_id):
        receipt = request_close(root, session_id)
        closed.set()
        return receipt

    sender, receiver = socket.socketpair()
    with sender, receiver:
        # Windows sockets use recv in place of the Pi pipe's os.read.
        monkeypatch.setitem(worker, "os", SimpleNamespace(**dict(vars(os), read=lambda fd, n: receiver.recv(n))))
        if loss == "late-readable":
            # The second readable wake-up reaches the monitor past its deadline.
            native_select = worker["select"].select
            calls = []
            def delayed_select(*args):
                result = native_select(*args)
                if calls and result[0]:
                    closed.wait(3.1)
                calls.append(True)
                return result
            monkeypatch.setitem(worker, "select", SimpleNamespace(select=delayed_select))
        monkeypatch.setitem(worker, "hil_request_close", record_close)
        monkeypatch.setitem(worker, "detached_firmware_session",
                            lambda request: worker["firmware_session"](request, attendance_fd=receiver.fileno()))
        def dispatch(command, **options):
            assert "tools.qualification.app_mcu_session" not in command
            out = original_run(command, **options)
            if "bash" in command and Path(command[command.index("--report") + 1]).parent.name == "candidate-1":
                if loss == "eof":
                    sender.shutdown(socket.SHUT_WR)
                elif loss == "late-readable":
                    sender.sendall(b".....")
                assert closed.wait(6), "Attendance loss did not close the session"
            return out
        monkeypatch.setitem(worker, "run", dispatch)
        sender.sendall(b".")
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
        code, _, receipt = pilot.attempt("--action", "safe-pilot", "--bench-mode", "--execute",
            "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
            "--app-mcu-id", key, "--attended-confirmation", contract.APP_MCU_CONFIRMATION)

    remote = receipt["remote_roundtrip"]
    assert code != 0 and remote["attendance"]["reason"] == ("eof" if loss == "eof" else "timeout")
    if loss == "late-readable":
        assert remote["attendance"]["heartbeat_bytes"] == 1
        assert remote["attendance"]["gaps"][-1]["bytes_read"] == 5
    assert remote["app_mcu"]["error"] == "Session is closing before same-image retest"
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert [(stage["role"], stage["safe_validation"]["result_count"]) for stage in remote["stages"]] == [
        ("candidate-1", 30), ("released-restore", 30)]
    assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
    assert remote["bench_exit"]["result"]["restored"] and bench[0][-1] == "leave"
    journal = session.hil.hil_lookup(pilot.root / "control", key)
    assert journal["state"] == "closed" and journal["close_requested"]
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    assert pilot.dispatched == [pilot.corrected, pilot.release]


def test_windows_qualification_replays_trace_and_emits_standard_report(campaign, qapp, tmp_path):
    remote = campaign.pilot["remote_roundtrip"]
    candidate = remote["stages"][0]
    campaign.args.app_mcu_candidate = candidate["source_commit"]
    campaign.args.attended_confirmation = contract.APP_MCU_CONFIRMATION
    remote["stages"] = [candidate, remote["stages"][-1]]
    events = exercise(tmp_path)
    checks = report.analyze(events)
    from tools.qualification.manifest import load_manifest
    rows = [{"test_id": n, "name": str(n), "pass": True, "metrics": {}}
            for n in load_manifest(report.SUITE).expected_test_ids]
    remote["app_mcu"] = {"status": "passed", "flash_count": 0,
        "qualification_raw": {"profile": "SAFE", "aborted": False, "results": rows, "host_checks": checks,
                              "summary": dict(total=len(rows), passed=len(rows), failed=0)},
        "app_report": {"status": "passed", "suite": report.SUITE, "session": campaign.args.run_id,
                       "binding": {"commit": candidate["source_commit"], "image": candidate["artifact_sha256"]},
                       "events": events, "host_checks": checks}}
    probe = remote["app_mcu"]
    probe["app_report_sha256"] = hashlib.sha256(report.evidence_bytes(probe["app_report"])).hexdigest()
    assert campaign.run() == 0
    assert Path(campaign.result()["qualification_report"]).is_file()
    assert Path(campaign.result()["app_trace"]).read_bytes() == report.evidence_bytes(probe["app_report"])


@pytest.mark.parametrize("mode", ["idle", "recovery", "attended-startup", "attended-sustained"])
def test_collector_bootstraps_bound_development_store_before_uart(qapp, tmp_path, monkeypatch, mode):
    from test_app_pressure import PressureBoard
    from tools.qualification import app_pressure_report
    regulators = mode == "recovery"
    pressure = mode in contract.APP_PRESSURE
    import serial
    from PySide6.QtCore import QTimer
    from tools import hil_pilot_contract as pinned
    from test_machine_data_transactions import _active_context
    from test_firmware_state import state_payload
    from MachineDataDevelopment import prepare_development_store

    repo = Path(session.__file__).resolve().parents[2]
    base, context = _active_context(tmp_path / "source-fixture")
    machine_uuid, machine_id = context.paths.machine_uuid, context.identity.machine_id
    context.close()
    commit, key = "a" * 40, str(uuid4())
    store = prepare_development_store(base.root, tmp_path / "app-data", repo_root=repo,
                                      operator="offline", app_commit=commit)
    state_path = tmp_path / "firmware-state.json"
    state_path.write_text(json.dumps(state_payload(tmp_path, machine_id=machine_id, source_commit=commit,
                                                  flash_transaction_id=key)))
    folder = tmp_path / "trace"
    folder.mkdir()
    bound = dict(checkout=str(repo), commit=commit, folder=str(folder), data_root=str(store.root),
                 store_id=store.store_id, machine_uuid=machine_uuid, state_path=str(state_path),
                 machine_id=machine_id, state_sha256=hashlib.sha256(state_path.read_bytes()).hexdigest(),
                 image="b" * 64, release="f" * 64)
    permit = SimpleNamespace(binding=bound, check=lambda: None, write=lambda op: op())
    original = subprocess.check_output
    def git(command, **kwargs):
        if command == ["git", "rev-parse", "HEAD"]:
            return commit
        if command in (["git", "branch", "--show-current"], ["git", "status", "--porcelain"]):
            return b""
        return original(command, **kwargs)
    monkeypatch.setattr(subprocess, "check_output", git)
    opened = []
    class LocalPort(PressureBoard if pressure else RetainedBoard if regulators else Board):
        def __init__(self, port, baud, **kwargs):
            assert port == suite.PORT and baud == 115200 and kwargs["exclusive"]
            opened.append(self)
            if regulators or pressure:
                super().__init__(None)
            else:
                super().__init__(True, None)
    monkeypatch.setattr(serial, "Serial", LocalPort)
    with closing(sqlite3.connect(":memory:")) as db:
        timer = QTimer()
        if pressure:
            bound.update(suite=app_pressure_report.SUITE, action=mode, safe_run=88)
            with pytest.raises(ValueError, match="reviewed recorder image"):
                session.collect(permit, key, folder)
            assert not opened
            monkeypatch.setattr(pinned, "LC001_MACHINE_UUID", machine_uuid)
            monkeypatch.setattr(pinned, "M45_RECORDER_IMAGE", bound["image"])
            from tools.qualification.hil import attended
            with pytest.raises(ValueError, match="grant"):
                session.collect(permit, key, folder)
            assert not opened
            bound["hil"] = attended.select(mode).identity()
        if regulators:
            bound.update(suite=recovery_report.SUITE, safe_run=88)
            with pytest.raises(ValueError, match="Wrong regulator recovery"):
                session.collect(permit, key, folder)
            assert not opened
            monkeypatch.setattr(pinned, "LC001_MACHINE_UUID", machine_uuid)
            monkeypatch.setattr(pinned, "M45_RECOVERY_IMAGE", bound["image"])
            monkeypatch.setattr(recovery.gates.hil, "hil_boot_id", lambda: "b")
            monkeypatch.setattr(recovery.gates.hil, "hil_clock", lambda: 1)
            db.execute("CREATE TABLE sessions(id,state,close_requested,boot,expires)")
            db.execute("INSERT INTO sessions VALUES(?,'open',0,'b',1000)", (key,))
            db.commit()
            permit.db, permit.session = db, key
            answer_prompts(monkeypatch)
            timer.timeout.connect(lambda: opened and opened[-1].append_inbound(opened[-1].repeat))
            timer.start(35)
        try:
            code = session.collect(permit, key, folder)
        finally:
            timer.stop()
    filename = mode + ".json" if pressure else "attended-regulators.json" if regulators else "app-mcu.json"
    observed = json.loads((folder / filename).read_bytes())
    assert code == 0, observed.get("error")
    analyzer = recovery_report if regulators else report
    assert len(opened) == (1 if regulators or pressure else 2)
    assert observed["host_checks"] == (app_pressure_report.analyze(observed["events"], mode) if pressure
                                      else analyzer.analyze(observed["events"]))
    assert [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()] == observed["events"]
    folder = tmp_path / "stale"
    folder.mkdir()
    bound.update(folder=str(folder), state_sha256="0" * 64)
    assert session.collect(permit, key, folder) == 2
    assert len(opened) == (1 if regulators or pressure else 2)
