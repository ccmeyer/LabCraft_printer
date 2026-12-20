"""Exercise the two LC-001 app workloads with a Qt UART fake. Never open hardware."""
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import subprocess
import time
import io
from contextlib import closing, nullcontext, redirect_stdout
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from test_app_mcu_suite import Controller, Model, mcu, suite
from tests.fakes.pressure_board import PressureBoard
from tests.fakes.pressure_log import perf_data
from test_pressure_performance_log import log
from tools.qualification import app_pressure as pressure, app_pressure_report as report
from test_hil_safe_pilot import bench, pilot, contract
from test_timed_safe_pilot import campaign
from tools.qualification import app_mcu_report, app_mcu_session
from tools.qualification.hil import cases, evidence


def exercise(tmp_path, action, board=None, permit=None):
    board = board or PressureBoard()
    model = Model(profile=suite.UART_PROFILE, config_root=tmp_path / "config", experiments_root=tmp_path / "experiments",
                  calibration_memory_root=tmp_path / "memory")
    trace = suite.Trace()
    permit = permit or SimpleNamespace(binding={"action": action}, check=lambda: None, write=lambda fn: fn())
    machine = pressure.PressureMachine(model, trace, permit.write, action=action,
                                       serial_factory=lambda *a, **k: board, black_box_log_dir=tmp_path)
    controller = Controller(machine, model, profile=suite.UART_PROFILE)
    pressure.run_pressure(machine, controller, trace, permit)
    return trace.events


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
def test_app_workload(qapp, tmp_path, action):
    events = exercise(tmp_path, action)
    checks = report.analyze(events, action)
    assert checks[-1]["name"] == "stop"
    tx = [e["command"] for e in events if e["kind"] == "tx"]
    assert (["DISPENSE", 200, 20, 0] in tx) == (action == report.SUSTAINED)
    assert (["REFUEL_VACUUM_ENTER", 764, 20000, 5000] in tx) == (action == report.STARTUP)
    for field, value in (("seq", 33), ("command", ["DISPENSE", 201, 20, 0])):
        bad = copy.deepcopy(events)
        next(e for e in bad if e["kind"] == "tx")[field] = value
        with pytest.raises(ValueError):
            report.analyze(bad, action)
    with pytest.raises(ValueError):
        report.analyze(events[:-1], action)
    with pytest.raises(ValueError):
        report.analyze(events, report.STARTUP if action == report.SUSTAINED else report.SUSTAINED)


def test_unrequested_position_stops_before_pressure(qapp, tmp_path):
    board = PressureBoard("drift")
    with pytest.raises(ValueError, match="position"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent[-1] == mcu.GOODBYE
    assert mcu.CMD_MAP["ABSOLUTE_PRESSURE_P"] not in board.sent


def test_timeout_requests_shutdown_without_replay(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    clock = SimpleNamespace(offset=0, sleep=time.sleep)
    clock.monotonic = lambda: time.monotonic() + clock.offset
    original = pressure.issue

    def delayed(controller, name):
        result = original(controller, name)
        if name == "dispense":
            clock.offset = 31
        return result

    monkeypatch.setattr(pressure, "time", clock)
    monkeypatch.setattr(pressure, "issue", delayed)
    with pytest.raises(TimeoutError, match="dispense"):
        exercise(tmp_path, report.SUSTAINED, board)
    assert board.sent.count(mcu.CMD_MAP["DISPENSE"]) == 1
    assert board.sent[-2:] == [mcu.CMD_MAP["DISPENSE"], mcu.GOODBYE]


def test_unexpected_target_never_reaches_uart(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    original = Controller.set_absolute_print_pressure
    monkeypatch.setattr(Controller, "set_absolute_print_pressure", lambda self, value: original(self, 1.5))
    with pytest.raises(ValueError, match="Unexpected pressure frame"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent[-1] == mcu.GOODBYE
    assert mcu.CMD_MAP["ABSOLUTE_PRESSURE_P"] not in board.sent


def test_reject_incomplete_or_mixed_evidence(qapp, tmp_path):
    events = exercise(tmp_path, report.SUSTAINED)
    with pytest.raises(ValueError, match="handshake"):
        report.analyze([events[0], *events], report.SUSTAINED)
    with pytest.raises(ValueError, match="progress"):
        report.analyze([e for e in events if e.get("drop_total") != 75], report.SUSTAINED)
    initial = [e for e in events if e["case"] == "initial" and "Pressure_P" in e]
    for e in initial:
        e["Pressure_P"] = report.PRINT
    with pytest.raises(ValueError, match="initial idle"):
        report.analyze(events, report.SUSTAINED)
    initial[0]["Regulator_motion"]["session"] = 0
    with pytest.raises(ValueError, match="wrong session"):
        report.analyze(events, report.SUSTAINED)


@pytest.mark.parametrize("key,change", [("starts=200", "starts=199"), ("phase n=399", "phase n=398"),
                                        ("50000,50000", "49999,50000"), ("25000,25000", "24999,25000"), ("flags=0", "flags=16"),
                                        ("rejects=0", "rejects=1"), ("generation=2", "generation=3")])
def test_refuse_bad_performance(tmp_path, key, change):
    path = tmp_path / "perf"
    path.write_bytes(perf_data([1, 2, 3], 200).replace(key, change).encode())
    with pytest.raises(ValueError):
        log.verify(path, [1, 2, 3], app_pairs=200)


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
def test_replay_on_windows(campaign, tmp_path, qapp, monkeypatch, action):
    events = exercise(tmp_path, action)
    checks = report.analyze(events, action)
    remote = campaign.pilot["remote_roundtrip"]
    candidate = remote["stages"][0]
    candidate["artifact_sha256"] = contract.M45_RECORDER_IMAGE
    remote["stages"] = [candidate, remote["stages"][-1]]
    campaign.pilot["action"] = remote["action"] = action
    args = campaign.args
    args.app_action, args.app_candidate = action, candidate["source_commit"]
    args.attended_confirmation = contract.APP_PRESSURE[action]
    args.capture_performance = True
    observed = dict(status="passed", suite=report.SUITE, session=args.run_id, events=events, host_checks=checks,
                    binding=dict(action=action, commit=args.app_candidate, image=contract.M45_RECORDER_IMAGE,
                                 machine_uuid=contract.LC001_MACHINE_UUID, safe_run=11, suite=report.SUITE))
    witness = dict(run_id=12, summary=dict(passed=30, failed=0, total=30), host_checks=checks,
                   results=[{"test_id": 1041, "name": "crash_record_retained_safe", "pass": True,
                             "metrics": {"boot": 99}}])
    remote[action.replace("-", "_")] = dict(status="passed", flash_count=0, cleanup_unverified=False,
        app_report=observed, mcu_boot_count=99,
        qualification_raw=witness, prior_run_id=11,
        app_report_sha256=hashlib.sha256(app_mcu_report.evidence_bytes(observed)).hexdigest())
    pairs = 0 if action == report.STARTUP else 200
    path = tmp_path / "perf"
    path.write_bytes(perf_data([11, events[0]["seq"], 12], pairs).encode())
    monkeypatch.setattr(log, "capture", lambda *a: nullcontext(path))
    assert campaign.run() == 0, campaign.result()
    assert campaign.result()["performance"]["sessions"][1]["starts"] == [pairs, pairs]

    folder = tmp_path / args.run_id
    (folder / "pressure-performance.log").write_bytes(path.read_bytes())
    case = cases.CASES[action.removeprefix("attended-")]
    result = evidence.replay(case, folder)
    assert result["source"] == "archived" and result["status"] in ("passed", "review"), result.get("error")
    assert all(reason.startswith("host_") for reason in result["review"])
    assert result["checks"] == checks and result["original"] == "passed"
    record = folder / action / "fresh" / "roundtrip.json"
    raw = json.loads(record.read_bytes())
    raw["remote_roundtrip"]["stages"][0]["artifact_sha256"] = "other"
    record.write_text(json.dumps(raw))
    assert evidence.replay(case, folder)["status"] == "failed"


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
@pytest.mark.parametrize("fault", [None, "revoke", "retest-reboot", "bad_trace"])
def test_app_bench_restoration(pilot, bench, qapp, tmp_path, monkeypatch, action, fault):
    key = str(uuid4())
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    monkeypatch.setitem(pilot.worker, "M45_RECORDER_IMAGE", digest)
    monkeypatch.setattr(contract, "M45_RECORDER_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "time", SimpleNamespace(**{**vars(time), "sleep": lambda _: None}))
    monkeypatch.setattr(app_mcu_session.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    run = pilot.worker["run"]
    pilot.fault = fault
    root = pilot.root / "control"

    def dispatch(command, **kw):
        if "tools.qualification.app_mcu_session" not in command:
            return run(command, **kw)
        assert kw["owned_group"] and "LABCRAFT_DFU_PERMIT" not in kw["env"]
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            permit = app_mcu_session.Permit(db, key, kw["env"]["LABCRAFT_APP_MCU_PERMIT"])
            assert permit.binding["action"] == action
            if fault == "revoke":
                app_mcu_session.hil.hil_request_close(root, key)
                with pytest.raises(ValueError):
                    permit.write(lambda: pytest.fail("write after revoke"))
                return subprocess.CompletedProcess(command, 2, "", "revoked")
            with redirect_stdout(io.StringIO()):
                events = exercise(tmp_path, action, permit=permit)
            observed = dict(status="passed", suite=report.SUITE, session=key, binding=permit.binding,
                            events=events, host_checks=report.analyze(events, action))
            if fault == "bad_trace":
                observed["events"] = []
            path = Path(permit.binding["folder"]) / (action + ".json")
            path.write_bytes(app_mcu_report.evidence_bytes(observed))
            return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setitem(pilot.worker, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, receipt = pilot.attempt("--action", action, "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--" + action + "-id", key, "--attended-confirmation", contract.APP_PRESSURE[action])
    assert "remote_roundtrip" in receipt, receipt.get("failure")
    remote = receipt["remote_roundtrip"]
    probe = remote[action.replace("-", "_")]
    assert (code == 0) == (fault is None), probe.get("error")
    assert probe["status"] == ("passed" if fault is None else "failed")
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
    assert contract.requires_windows_heartbeat(pilot.last_request)
    for changes in (dict(development_artifact_sha256="0" * 64), dict(pressure_trains=2),
                    dict(attended_confirmation=contract.ATTENDED_2104), dict(app_mcu_id=key)):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **changes))


@pytest.mark.parametrize("after", [0, 1])
def test_offline_permit_denied_or_lost(qapp, tmp_path, after):
    board = PressureBoard()

    def check():
        if len(board.sent) >= after:
            raise PermissionError("lost permit")

    def write(fn):
        check()
        fn()

    permit = SimpleNamespace(binding={"action": report.STARTUP}, check=check, write=write)
    with pytest.raises(PermissionError, match="lost permit"):
        exercise(tmp_path, report.STARTUP, board, permit)
    assert board.sent == [mcu.HELLO][:after]


def test_offline_missing_ack_blocks_retry(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    original = board.write

    def write(data):
        if data[2] == mcu.CMD_MAP["HOME_PR_BOTH"]:
            board.sent.append(data[2])
            return len(data)  # No response or status after a valid handshake.
        return original(data)

    monkeypatch.setattr(board, "write", write)
    with pytest.raises(ValueError, match="Unsolicited"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent == [mcu.HELLO, mcu.CMD_MAP["HOME_PR_BOTH"], mcu.GOODBYE]
    assert not board.is_open


def test_offline_stall_gets_one_shutdown(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    original = board.status
    monkeypatch.setattr(board, "status", lambda half: b"" if board.seq else original(half))
    with pytest.raises(TimeoutError, match="stalled"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent == [mcu.HELLO, mcu.CMD_MAP["HOME_PR_BOTH"], mcu.GOODBYE]
    assert not board.is_open
