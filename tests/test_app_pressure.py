"""Exercise the two LC-001 app workloads with a Qt UART fake. Never open hardware."""
import copy
from dataclasses import replace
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
from tests.fakes.pressure_log import peak_fixture, perf_data
from test_pressure_performance_log import log
from tools.qualification import app_pressure as pressure, app_pressure_report as report
from test_hil_safe_pilot import bench, pilot, contract, firmware
from test_timed_safe_pilot import campaign
from test_passive_startup import bind_startup, simulate_startup
from tools.qualification import app_mcu_report, app_mcu_session
from tools.qualification.hil import attended, cases, evidence


def binding(action):
    return dict(action=action, suite=report.SUITE, hil=attended.select(action).identity())


def exercise(tmp_path, action, board=None, permit=None):
    board = board or PressureBoard()
    model = Model(profile=suite.UART_PROFILE, config_root=tmp_path / "config", experiments_root=tmp_path / "experiments",
                  calibration_memory_root=tmp_path / "memory")
    trace = suite.Trace()
    permit = permit or SimpleNamespace(binding=binding(action), check=lambda: None, write=lambda fn: fn())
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


@pytest.mark.parametrize("action,fault", [
    (report.STARTUP, None), (report.SUSTAINED, None), (report.STARTUP, "binding"), (report.STARTUP, "no_log"),
    (report.SUSTAINED, "review"), (report.SUSTAINED, "minimum"), (report.SUSTAINED, "checks"),
    (report.STARTUP, "v4"), (report.SUSTAINED, "v4"),
    (report.SUSTAINED, "v4_stamp"), (report.SUSTAINED, "v4_rejection"),
    (report.STARTUP, "v4_restore"), (report.SUSTAINED, "v4_old_log"),
    (report.STARTUP, "v2"), (report.SUSTAINED, "v2"), (report.STARTUP, "v2_old_log"),
    (report.SUSTAINED, "v2_rejection"), (report.SUSTAINED, "v3_rejection"),
    (report.SUSTAINED, "v3"), (report.STARTUP, "v3"), (report.SUSTAINED, "v3_stamp"),
    (report.SUSTAINED, "v3_old_log"), (report.SUSTAINED, "v3_preflight"),
    (report.SUSTAINED, "v2_status"), (report.SUSTAINED, "v2_stamp"), (report.SUSTAINED, "v2_preflight"), (report.SUSTAINED, "legacy_new_log"),
])
def test_replay_on_windows(campaign, tmp_path, qapp, monkeypatch, action, fault):
    events = exercise(tmp_path, action)
    checks = report.analyze(events, action)
    remote = campaign.pilot["remote_roundtrip"]
    candidate = remote["stages"][0]
    peaks = (fault or "").startswith(("v2", "v3", "v4"))
    v4 = (fault or "").startswith("v4")
    v3 = (fault or "").startswith("v3")
    image = contract.HIL6E_RECORDER_IMAGE if peaks else contract.M45_RECORDER_IMAGE
    if v3:
        image = contract.HIL6E_V3_IMAGE
    if v4:
        image, stamp = contract.SHUTDOWN_REVIEW_BUILD
        # Exercise postflight with a fake wrapper. Neither the CLI nor the real
        # Pi admits this image. No grant or new image is installed by this test.
        from test_timed_safe_pilot import runner
        with pytest.raises(ValueError, match="reviewed recorder"):
            runner.contract.app_pressure_preview(action, image)
        monkeypatch.setattr(runner.contract, "app_pressure_preview", lambda action, image: None)
    candidate["artifact_sha256"] = image
    if peaks:
        bind_startup(candidate, 11)
    if peaks and fault != "v2_stamp":
        candidate["live_build_stamp"] = (contract.HIL6E_V3_STAMP if v3 and fault != "v3_stamp" else
                                          contract.HIL6E_RECORDER_STAMP)
    if v4 and fault != "v4_stamp":
        candidate["live_build_stamp"] = stamp
    if fault == "v4_restore":
        remote["bench_exit"]["result"]["released_state_sha256"] = "unverified"
    campaign.args.candidate_image = {"v2_preflight": contract.M45_RECORDER_IMAGE,
                                     "v3_preflight": contract.HIL6E_RECORDER_IMAGE}.get(fault, image)
    remote["stages"] = [candidate, remote["stages"][-1]]
    campaign.pilot["action"] = remote["action"] = action
    campaign.pilot["hil_pressure"] = attended.select(action).identity()
    args = campaign.args
    args.app_action, args.app_candidate = action, candidate["source_commit"]
    args.attended_confirmation = contract.APP_PRESSURE[action]
    args.capture_performance = True
    observed = dict(status="passed", suite=report.SUITE, session=args.run_id, events=events, host_checks=checks,
                    binding=dict(action=action, commit=args.app_candidate, image=image,
                                 machine_uuid=contract.LC001_MACHINE_UUID, safe_run=11, suite=report.SUITE,
                                 hil=attended.select(action).identity()))
    if fault == "binding":
        observed["binding"]["hil"]["plan_sha256"] = "0" * 64
    if fault == "checks":
        from test_timed_safe_pilot import runner
        catalog = runner.pressure_trials.cases

        def test_sustained(run):
            assert campaign.calls[-1] == "final-status"
            assert run.perf.adjacent.min_us > 25000, "stricter analysis"

        monkeypatch.setattr(catalog, "test_sustained", test_sustained)
        monkeypatch.setitem(catalog.CASES, "sustained", replace(catalog.CASES["sustained"], check=test_sustained))
    witness = dict(run_id=12, summary=dict(passed=30, failed=0, total=30), host_checks=checks,
                   results=[{"test_id": 1041, "name": "crash_record_retained_safe", "pass": True,
                             "metrics": {"boot": 99}}])
    remote[action.replace("-", "_")] = dict(status="passed", flash_count=0, cleanup_unverified=False,
        app_report=observed, mcu_boot_count=99,
        qualification_raw=witness, prior_run_id=11,
        app_report_sha256=hashlib.sha256(app_mcu_report.evidence_bytes(observed)).hexdigest())
    pairs = 0 if action == report.STARTUP else 200
    path = tmp_path / "perf"
    ids = [11, events[0]["seq"], 12]
    if (peaks and fault != "v2_old_log") or fault == "legacy_new_log":
        sent = [sum(e["kind"] == "status" and key in e for e in events) for key in ("cmd_depth", "P")]
        if fault == "v2_status":
            sent[0] += 1
        log_data = peak_fixture(ids, startup=not pairs, sent=sent)[0]
        if v3 and fault != "v3_old_log":
            log_data = log_data.replace("begin v=2", "begin v=3")
        if v4:
            from tests.fakes.pressure_shutdown import app_windows
            log_data = log_data.replace("begin v=2", "begin v=3")
            if fault != "v4_old_log":
                log_data = app_windows(log_data.encode()).decode()
        if fault in ("v3_rejection", "v4_rejection"):
            from test_pressure_rejection_log import RECORD, capture
            row = RECORD.replace("id=23 ", f"id={ids[1]} ")
            if v4:
                row = row.replace("timer_us=4294967295", f"timer_us={2**32 - 6000001 + 1510000}")
            log_data = capture(row, raw=log_data).decode()
            if v4:
                # Both rejected reads count as sample critical sections.
                entry, app, closing = log_data.split("critical sample n=3200", 2)
                log_data = entry + "critical sample n=3200" + app + "critical sample n=3202" + closing
        if fault == "v2_rejection":
            log_data = log_data.replace("port=0 rejects=0 starts=200", "port=0 rejects=1 starts=200")
    else:
        log_data = perf_data(ids, pairs)
    if fault == "minimum":
        log_data = log_data.replace("25000,25000,25000", "24999,25000,25000")
    if fault == "review":
        log_data = log_data.replace("25000,25000,25000", "25000,25000,75001")
    path.write_bytes(log_data.encode())
    monkeypatch.setattr(log, "capture", lambda *a: nullcontext(None if fault == "no_log" else path))
    code = campaign.run()
    timing = campaign.result()
    if fault == "no_log":
        assert code == 2 and "Recorder did not start" in timing["error"]
        assert campaign.calls[-1] == "final-status" and action not in campaign.calls
        return
    assert campaign.calls[-1] == "final-status" and campaign.calls.count(action) == 1
    if fault in ("v2_rejection", "v3_rejection", "v4_rejection"):
        assert code == 2 and timing["status"] == "failed"
        assert "hil" not in timing and "performance" not in timing
        assert timing["error"] == "Rejected or missing pressure samples"
        folder = tmp_path / args.run_id
        recorder = folder / "pressure-performance.log"
        recorder.write_bytes(path.read_bytes())
        case = cases.CASES["sustained"]
        result = evidence.replay(case, folder)
        assert result["status"] == "failed" and result["reference"] == "passed"
        assert result["original_assessment"]["status"] == "failed"
        assert result["original_assessment"]["error"] == timing["error"]
        assert result["pressure_rejection"] == timing["pressure_rejection"]
        assert result["recorder_digest_bound"] is True and "Rejected" in result["error"]
        session, = result["pressure_rejection"]["sessions"]
        assert session["generation"] == 2 and session["rejects"] == [2 if v3 or v4 else 1, 0]
        if v3 or v4:
            first = session["first_rejection"]
            assert first["reason"] == "spike" and first["starts"] == [28, 27] and first["elapsed_ms"] == 1510
            recorder.write_bytes(path.read_bytes().replace(b"2240,1700", b"2241,1700"))
            assert "differs from archived rejection" in evidence.replay(case, folder)["error"]
            recorder.write_bytes(path.read_bytes())
            timing.pop("pressure_rejection")
            (folder / "timing.json").write_text(json.dumps(timing))
            assert f"Missing archived v{4 if v4 else 3} rejection" in evidence.replay(case, folder)["error"]
            return
        assert session["first_rejection"] is None
        recorder.write_bytes(path.read_bytes().replace(b"rejects=1", b"rejects=2"))
        assert "differs from archived rejection" in evidence.replay(case, folder)["error"]
        # Original .3d had a failed timed report and no saved recorder digest.
        timing.pop("pressure_rejection")
        (folder / "timing.json").write_text(json.dumps(timing))
        recorder.write_bytes(path.read_bytes())
        result = evidence.replay(case, folder)
        assert result["status"] == "failed" and result["recorder_digest_bound"] is False
        assert result["error"].endswith(timing["error"]) and result["checks"] == checks
        recorder.write_bytes(path.read_bytes().replace(b"rejects=1", b"rejects=0"))
        assert "cannot be cleared" in evidence.replay(case, folder)["error"]
        recorder.write_bytes(path.read_bytes())
        tampered = dict(timing, status="passed")
        (folder / "timing.json").write_text(json.dumps(tampered))
        assert "Incomplete archived" in evidence.replay(case, folder)["error"]
        timing["passive_startup"]["wait_us"] += 1
        (folder / "timing.json").write_text(json.dumps(timing))
        assert "startup evidence" in evidence.replay(case, folder)["error"]
        return
    if fault in ("v2_old_log", "legacy_new_log", "v2_stamp", "v2_preflight", "v2_status",
                 "v3_old_log", "v3_stamp", "v3_preflight", "v4_old_log", "v4_stamp", "v4_restore"):
        assert code == 2 and timing["status"] == "failed"
        reason = {"v2_stamp": "live v2", "v2_preflight": "preflight", "v2_status": "status totals",
                  "v3_stamp": "live v3", "v3_preflight": "preflight",
                  "v4_stamp": "live v4", "v4_restore": "restoration"}
        assert reason.get(fault, "invalid pressure") in timing["error"]
        return
    if fault in ("minimum", "binding", "checks"):
        assert code == 2 and timing["status"] == "failed"
        reason = {"minimum": "24999 us", "binding": "grant", "checks": "stricter analysis"}[fault]
        assert reason in timing["error"]
        return
    if fault == "review":
        assert timing["status"] == "review" and "75001" in timing["hil"]["review"][0]
    assert timing["status"] in ("passed", "review"), timing.get("error")
    assert code == (2 if timing["status"] == "review" else 0)
    assert timing["hil"]["identity"] == observed["binding"]["hil"]
    assert timing["hil"]["status"] == timing["status"]
    assert campaign.result()["performance"]["sessions"][1]["starts"] == [pairs, pairs]

    folder = tmp_path / args.run_id
    (folder / "pressure-performance.log").write_bytes(path.read_bytes())
    case = cases.CASES[action.removeprefix("attended-")]
    result = evidence.replay(case, folder)
    assert result["source"] == "archived" and result["status"] in ("passed", "review"), result.get("error")
    if peaks:
        if v4:
            assert result["recorder"] == timing["hil"]["recorder"]
            assert [r["visits"] for r in result["recorder"]["generations"]] == [12] * 3
            tampered = copy.deepcopy(timing)
            tampered["hil"]["recorder"]["generations"][-1]["visits"] = 11
            (folder / "timing.json").write_text(json.dumps(tampered))
            assert "recorder summary" in evidence.replay(case, folder)["error"]
            (folder / "timing.json").write_text(json.dumps(timing))
        assert timing["passive_startup"] == candidate["passive_startup"]["details"]
        tampered = copy.deepcopy(timing)
        tampered["passive_startup"]["wait_us"] += 1
        (folder / "timing.json").write_text(json.dumps(tampered))
        assert "startup evidence" in evidence.replay(case, folder)["error"]
        (folder / "timing.json").write_text(json.dumps(timing))
        assert result["peak_windows"] == timing["hil"]["peak_windows"]
        if pairs:
            assert result["status"] == "review" and result["peak_windows"]["adjacent"]["over"] == 1
        else:
            assert result["peak_windows"] == {}
        tampered = copy.deepcopy(timing)
        tampered["hil"]["peak_windows"] = {"invalid": True}
        (folder / "timing.json").write_text(json.dumps(tampered))
        assert evidence.replay(case, folder)["status"] == "failed"
        (folder / "timing.json").write_text(json.dumps(timing))
    else:
        assert all(reason.startswith("host_") or "75001" in reason for reason in result["review"])
    assert result["checks"] == checks and result["original"] == "passed"
    assert result["original_assessment"]["status"] == result["status"] == timing["status"]
    assert json.loads(json.dumps(result["observed"])) == timing["hil"]["observed"]
    record = folder / action / "fresh" / "roundtrip.json"
    bad = copy.deepcopy(timing)
    bad["hil"]["identity"]["plan_sha256"] = "1" * 64
    (folder / "timing.json").write_text(json.dumps(bad))
    assert evidence.replay(case, folder)["status"] == "failed"
    (folder / "timing.json").write_text(json.dumps(timing))
    raw = json.loads(record.read_bytes())
    if peaks:
        substituted = copy.deepcopy(raw)
        substituted["remote_roundtrip"]["stages"][-1]["artifact_sha256"] = image
        record.write_text(json.dumps(substituted))
        assert "restoration" in evidence.replay(case, folder)["error"]
    raw["remote_roundtrip"]["stages"][0]["artifact_sha256"] = "other"
    record.write_text(json.dumps(raw))
    assert evidence.replay(case, folder)["status"] == "failed"


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
@pytest.mark.parametrize("fault", [None, "revoke", "retest-reboot", "bad_trace", "plan_mismatch", "v2", "missing-startup"])
def test_app_bench_restoration(pilot, bench, qapp, tmp_path, monkeypatch, action, fault):
    key = str(uuid4())
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    v2 = fault in ("v2", "missing-startup")
    pin = "HIL6E_RECORDER_IMAGE" if v2 else "M45_RECORDER_IMAGE"
    monkeypatch.setitem(pilot.worker, pin, digest)
    monkeypatch.setattr(contract, pin, digest)
    monkeypatch.setenv("LABCRAFT_PASSIVE_STARTUP", "1")
    if fault == "v2":
        fault = None
    monkeypatch.setitem(pilot.worker, "time", SimpleNamespace(**{**vars(time), "sleep": lambda _: None}))
    monkeypatch.setattr(app_mcu_session.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    run = pilot.worker["run"]
    pilot.fault = fault
    root = pilot.root / "control"

    def dispatch(command, **kw):
        if "tools.qualification.app_mcu_session" not in command:
            result = run(command, **kw)
            simulate_startup(command, kw, v2, fault)
            return result
        assert "LABCRAFT_PASSIVE_STARTUP" not in kw["env"]
        assert fault != "missing-startup", "app launch after missing first SAFE evidence"
        assert kw["owned_group"] and "LABCRAFT_DFU_PERMIT" not in kw["env"]
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            permit = app_mcu_session.Permit(db, key, kw["env"]["LABCRAFT_APP_MCU_PERMIT"])
            assert permit.binding["action"] == action
            assert permit.binding["hil"] == attended.select(action).identity()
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

    if fault == "plan_mismatch":
        def change_plan(request, **kwargs):
            altered = dict(request, hil_pressure=dict(request["hil_pressure"], revision=99))
            return pilot.dispatch(request=altered, **kwargs)
        monkeypatch.setattr(firmware, "run_remote_roundtrip", change_plan)
    monkeypatch.setitem(pilot.worker, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, receipt = pilot.attempt("--action", action, "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--" + action + "-id", key, "--attended-confirmation", contract.APP_PRESSURE[action])
    assert "remote_roundtrip" in receipt, receipt.get("failure")
    remote = receipt["remote_roundtrip"]
    if fault == "plan_mismatch":
        assert code != 0 and not pilot.dispatched
        assert "Windows and Pi pressure plans differ" in json.dumps(remote)
        return
    if fault == "missing-startup":
        assert code != 0 and action.replace("-", "_") not in remote
        assert pilot.dispatched == [pilot.corrected, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][0]["status"] == "failed"
        return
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

    permit = SimpleNamespace(binding=binding(report.STARTUP), check=check, write=write)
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


@pytest.mark.parametrize("change", ["absent", "cross-case", "hash", "check", "version"])
def test_changed_grant_cannot_open_uart(qapp, tmp_path, change):
    approved = binding(report.STARTUP)
    if change == "absent":
        del approved["hil"]
    elif change == "cross-case":
        approved["hil"] = binding(report.SUSTAINED)["hil"]
    else:
        key = {"hash": "plan_sha256", "check": "check_revision", "version": "schema"}[change]
        approved["hil"][key] = True
    permit = SimpleNamespace(binding=approved, check=lambda: None, write=lambda fn: fn())
    board = PressureBoard()
    with pytest.raises(ValueError, match="grant"):
        exercise(tmp_path, report.STARTUP, board, permit)
    assert not board.sent and not board.reset_input_buffer_calls


def test_recipe_drift_rejected_before_open(qapp, tmp_path, monkeypatch):
    permit = SimpleNamespace(binding=binding(report.SUSTAINED), check=lambda: None, write=lambda fn: fn())
    case = cases.CASES["sustained"]
    monkeypatch.setitem(cases.CASES, "sustained", replace(case, recipe=cases.startup))
    board = PressureBoard()
    with pytest.raises(ValueError, match="independent"):
        exercise(tmp_path, report.SUSTAINED, board, permit)
    assert not board.sent and not board.reset_input_buffer_calls


def test_missing_recorder_blocks_campaign_before_preflight(campaign):
    campaign.args.app_action = report.STARTUP
    campaign.args.app_candidate = "a" * 40
    with pytest.raises(ValueError, match="recorder"):
        campaign.run()
    assert campaign.calls == []


@pytest.mark.parametrize("action,stage_count,command_count", [(report.STARTUP, 11, 15), (report.SUSTAINED, 6, 10)])
def test_bench_preview_is_the_admitted_plan(action, stage_count, command_count):
    trial = attended.select(action)
    preview = trial.preview()
    assert preview["commands"] == command_count and len(preview["stages"]) == stage_count
    assert preview["plan_sha256"] == trial.identity()["plan_sha256"]
    assert trial.steps == report.steps(action)
    assert preview["stage_budget_s"] == sum(step.timeout for step in trial.steps)


def test_simulation_recipe_has_no_attended_route(monkeypatch):
    with pytest.raises(ValueError, match="No attended"):
        attended.select("cycle")
    monkeypatch.setitem(cases.CASES, "startup", cases.CASES["cycle"])
    with pytest.raises(ValueError, match="Wrong pressure"):
        attended.select(report.STARTUP)


@pytest.mark.parametrize("action,stage,previous", [
    (report.STARTUP, "vacuum", "restart"), (report.SUSTAINED, "dispense", "widths"),
])
def test_status_between_arm_and_first_tx_stays_with_previous_stage(qapp, tmp_path, monkeypatch,
                                                                  action, stage, previous):
    board = PressureBoard()
    original = pressure.issue
    observed = []

    def delayed(controller, name):
        if name == stage:
            trace = controller.machine.trace
            start = len(trace.events)
            board.append_inbound(board.status(False))
            deadline = time.monotonic() + 1
            while not trace.events[start:] and time.monotonic() < deadline:
                qapp.processEvents()
                time.sleep(0.001)
            observed.extend(trace.events[start:])
        return original(controller, name)

    monkeypatch.setattr(pressure, "issue", delayed)
    events = exercise(tmp_path, action, board)
    assert observed and all(e["kind"] == "status" and e["case"] == previous for e in observed)
    assert next(e for e in events if e["case"] == stage)["kind"] == "tx"
    assert attended.select(action).confirm(events) == report.analyze(events, action)


def test_bad_progress_blocks_next_stage_and_requests_shutdown(qapp, tmp_path):
    board = PressureBoard("zero_remaining")
    with pytest.raises(ValueError, match="75/0"):
        exercise(tmp_path, report.SUSTAINED, board)
    assert board.sent.count(mcu.CMD_MAP["DISPENSE"]) == 1
    assert board.sent[-2:] == [mcu.CMD_MAP["DISPENSE"], mcu.GOODBYE]
    assert not board.is_open


def test_offline_stall_gets_one_shutdown(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    original = board.status
    monkeypatch.setattr(board, "status", lambda half: b"" if board.seq else original(half))
    with pytest.raises(TimeoutError, match="stalled"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent == [mcu.HELLO, mcu.CMD_MAP["HOME_PR_BOTH"], mcu.GOODBYE]
    assert not board.is_open
