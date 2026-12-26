"""Exercise the attended Production suite with real collector framing and simulated hardware."""
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_hil_safe_pilot import bench, pilot, contract
from test_timed_safe_pilot import campaign
from test_passive_startup import bind_startup, simulate_startup
from test_run_selftest_trace import (FakeClock, ChunkedFakeSerial, _hello_ack, _queue_ack, _bye_ack, _bye_done,
                                     _selftest_done, _selftest_result_metrics)
from tools import run_selftest as uart, hil_pilot_contract
from tools.qualification import production_service as service, app_mcu_session
from tools.qualification.manifest import load_manifest


FIRMWARE_CASES = [
    (1054, "pressure_round_robin"),
    (2210, "pressure_sensor_idle_stability_factory"),
    (2090, "tmc2208_production_mres3_config"),
    (1049, "unsupported_diagnostic"),
]


def serial_fixture(monkeypatch, fault=None, *, raw=2800, offset=0):
    clock = FakeClock(step=0.001)
    ports = []
    monkeypatch.setattr(uart, "time", SimpleNamespace(monotonic=clock.monotonic, time=lambda: clock.time() + offset + len(ports)))

    def open_port(port, baud, *, timeout, write_timeout):
        assert port == hil_pilot_contract.LC001_UART and baud == 115200 and write_timeout == 0.25
        index = len(ports)
        selector, name = FIRMWARE_CASES[index]
        run_id = int(uart.time.time() * 1000) & 0xffffffff
        ok = selector != 1049
        if index < 2:
            count = 100 if selector == 1054 else 1000
            metrics = ";".join(f"{k}_ok=1;n{i}={count};age{i}=3;gap{i}=10;raw{i}={raw};span{i}=22;rej{i}=0;flt{i}=0"
                               for i, k in enumerate(("p", "r")))
            if fault == "stale-port":
                metrics = metrics.replace("age1=3", "age1=21")
        elif selector == 2090:
            metrics = "init=1;mr=3;dd=1;gc=193;cc=855638099;tx=4;tf=" + ("1" if fault == "driver" else "0")
        else:
            metrics = "gate=" + ("wrong" if fault == "wrong-gate" else "production_selector")
        frames = [_hello_ack(uart, uart.SELFTEST_TRANSPORT_CAPS),
                  _queue_ack(uart, 2, 1, uart.ACK_RESULT_DUPLICATE if fault == "duplicate" else uart.ACK_RESULT_ACCEPTED)]
        if fault != "timeout" or ok:
            if fault == "legacy-switch-prompt" and selector == 2210:
                frames.append(_selftest_result_metrics(uart, 0, "selftest_progress", True,
                                                       "kind=progress;stage=limit_switch_window", run_id))
            if fault == "prompt":
                frames.append(_selftest_result_metrics(uart, 0, "selftest_progress", True, "stage=service_z_travel_clear", run_id))
            frames.append(_selftest_result_metrics(uart, selector, name[:32], ok, metrics, run_id))
            if fault == "injection" and not ok:
                frames.append(_selftest_result_metrics(uart, 1050, "pressure_nack_print", True, "", run_id))
            frames += [_selftest_done(uart, run_id, 1, int(ok), int(not ok)),
                       _bye_ack(uart, 3), _bye_done(uart, 3, run_id + int(fault == "bad-goodbye"))]
        fake = ChunkedFakeSerial(frames)
        ports.append(fake)
        return fake

    monkeypatch.setattr(uart, "serial", SimpleNamespace(Serial=open_port))
    return ports


def binding():
    return dict(suite=service.SUITE, image=hil_pilot_contract.PRODUCTION_SERVICE_IMAGE,
                machine_uuid=hil_pilot_contract.LC001_MACHINE_UUID)


def simulated_permit():
    return SimpleNamespace(binding=binding(), check=lambda: None, write=lambda operation: operation())


@pytest.mark.parametrize("image", [hil_pilot_contract.PRODUCTION_SERVICE_IMAGE, hil_pilot_contract.M56_IMAGE,
                                   hil_pilot_contract.M1B_PRESSURE_IMAGE,
                                   hil_pilot_contract.M45_PRESSURE_IMAGE, hil_pilot_contract.M45_EXPORT_IMAGE,
                                   hil_pilot_contract.M45_STARTUP_IMAGE, hil_pilot_contract.M45_RECOVERY_IMAGE,
                                   hil_pilot_contract.M45_RECORDER_IMAGE])
def test_each_case_on_wire_and_bound_evidence(tmp_path, monkeypatch, image):
    ports = serial_fixture(monkeypatch)
    pauses = []
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=service.time.monotonic, sleep=pauses.append))
    permit = simulated_permit()
    permit.binding["image"] = image
    assert service.collect(permit, "offline", tmp_path) == 0
    assert pauses == ([1.1] * 5 if image in (hil_pilot_contract.M45_PRESSURE_IMAGE,
                                             hil_pilot_contract.M45_EXPORT_IMAGE,
                                             hil_pilot_contract.M45_STARTUP_IMAGE,
                                             hil_pilot_contract.M45_RECOVERY_IMAGE,
                                             hil_pilot_contract.M45_RECORDER_IMAGE) else [])
    observed = json.loads((tmp_path / "production-service.json").read_bytes())
    assert [c["exit_code"] for c in observed["cases"]] == [0, 0, 0, 2]
    assert [r["name"] for r in service.analyze(observed["cases"])] == list(load_manifest(service.SUITE).required_host_checks)
    for port, (selector, _) in zip(ports, FIRMWARE_CASES, strict=True):
        reader = uart.FrameReader()
        frames = [frame for packet in port.writes for byte in packet if (frame := reader.feed(byte))]
        assert [f[0] for f in frames] == [uart.CMD_HELLO, uart.CMD_SELFTEST_START, uart.CMD_GOODBYE]
        fields = uart.parse_tlvs(frames[1][2:])
        assert fields[uart.TAG_PROFILE] == fields[uart.TAG_P1] == bytes(1)
        assert fields[uart.TAG_P3] == selector.to_bytes(2, "little")
    observed["cases"][1]["raw"]["run_id"] = observed["cases"][0]["raw"]["run_id"]
    with pytest.raises(ValueError, match="repeated"):
        service.analyze(observed["cases"])


def test_only_reviewed_trace_export_images_require_snapshots():
    contract = hil_pilot_contract
    assert not contract.measures_trace_export(contract.M45_PRESSURE_IMAGE)
    images = (contract.M45_EXPORT_IMAGE, contract.M45_STARTUP_IMAGE,
              contract.M45_RECOVERY_IMAGE, contract.M45_RECORDER_IMAGE, contract.HIL6E_RECORDER_IMAGE,
              contract.HIL6E_V3_IMAGE)
    assert len(set(images)) == len(images)
    for image in images:
        assert contract.measures_trace_export(image)
        invalid = image[:-1] + ("0" if image[-1] != "0" else "1")
        assert not contract.measures_trace_export(invalid)
        assert not contract.performance_image(invalid)
        assert not contract.service_image_allowed(invalid)
        assert contract.recorder_version(image) == {
            contract.HIL6E_RECORDER_IMAGE: 2, contract.HIL6E_V3_IMAGE: 3}.get(image, 1)
        with pytest.raises(ValueError):
            contract.recorder_version(invalid)
    with pytest.raises(ValueError, match="Unreviewed v2"):
        contract.check_pressure_profile(b"pressure_session_probe trace_2104=1 begin v=2 id=0", 1)
    for marker in (b"begin v=3 id=", b"[Perf] %u reject id="):
        with pytest.raises(ValueError, match="Unreviewed v3"):
            contract.check_pressure_profile(b"pressure_session_probe trace_2104=1 " + marker, 1)


def test_pressure_capture_never_starts_with_wrong_image_or_revoked_permit(tmp_path, monkeypatch):
    permit = simulated_permit()
    ports = serial_fixture(monkeypatch)
    permit.binding["image"] = "0" + hil_pilot_contract.M45_PRESSURE_IMAGE[1:]
    with pytest.raises(ValueError, match="image"):
        service.collect(permit, "offline", tmp_path)
    permit.binding["image"] = hil_pilot_contract.M45_PRESSURE_IMAGE
    def revoke():
        raise ValueError("revoked")
    monkeypatch.setattr(service, "time", SimpleNamespace(sleep=lambda _: setattr(permit, "check", revoke)))
    assert service.collect(permit, "offline", tmp_path) == 2
    assert not ports


@pytest.mark.parametrize("fault,count", [("stale-port", 1), ("duplicate", 1), ("bad-goodbye", 1),
                                         ("legacy-switch-prompt", 2),
                                         ("prompt", 1), ("driver", 3), ("wrong-gate", 4), ("injection", 4), ("timeout", 4)])
def test_stop_on_bad_evidence(tmp_path, monkeypatch, fault, count):
    ports = serial_fixture(monkeypatch, fault)
    assert service.collect(simulated_permit(), "offline", tmp_path) != 0
    assert len(ports) == count
    observed = json.loads((tmp_path / "production-service.json").read_bytes())
    assert observed["status"] == "failed" and not observed["host_checks"]
    if fault in ("prompt", "legacy-switch-prompt"):
        reader = uart.FrameReader()
        assert [f[0] for packet in ports[-1].writes for byte in packet if (f := reader.feed(byte))] == [
            uart.CMD_HELLO, uart.CMD_SELFTEST_START, uart.CMD_SELFTEST_ABORT]


@pytest.mark.parametrize("fault,v2", [
    (None, False), ("revoke", False), ("wrong-gate", False), ("retest-reboot", False),
    (None, True), ("missing-startup", True), ("wrong-startup-run", True),
])
def test_complete_session_restores_even_on_failure(pilot, bench, monkeypatch, fault, v2):
    key = str(uuid4())
    serial_fixture(monkeypatch, fault)
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    monkeypatch.setattr(hil_pilot_contract, "PRODUCTION_SERVICE_IMAGE", digest)
    monkeypatch.setattr(contract, "PRODUCTION_SERVICE_IMAGE", digest)
    monkeypatch.setattr(hil_pilot_contract, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setitem(pilot.worker, "PRODUCTION_SERVICE_IMAGE", digest)
    if v2:
        monkeypatch.setitem(pilot.worker, "HIL6E_RECORDER_IMAGE", digest)
        monkeypatch.setattr(contract, "HIL6E_RECORDER_IMAGE", digest)
    monkeypatch.setenv("LABCRAFT_PASSIVE_STARTUP", "1")  # Cannot leak into witness or recovery.
    monkeypatch.setattr(app_mcu_session.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    pilot.fault = fault
    root = pilot.root / "control"
    run = pilot.worker["run"]

    def dispatch(command, **kw):
        if "tools.qualification.production_service" not in command:
            result = run(command, **kw)
            simulate_startup(command, kw, v2, fault)
            return result
        assert kw["owned_group"] and "LABCRAFT_DFU_PERMIT" not in kw["env"]
        assert "LABCRAFT_PASSIVE_STARTUP" not in kw["env"]
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            token = kw["env"]["LABCRAFT_SERVICE_PERMIT"]
            permit = app_mcu_session.Permit(db, key, token)
            with pytest.raises(ValueError, match="spent"):
                app_mcu_session.Permit(db, key, token)
            with pytest.raises(ValueError, match="different suite"):
                app_mcu_session.collect(permit, key, kw["cwd"])
            if fault == "revoke":
                app_mcu_session.hil.hil_request_close(root, key)
            # The real child has captured stdout, separate from the owner's JSON channel.
            with redirect_stdout(io.StringIO()) as output:
                code = service.collect(permit, key, kw["cwd"])
            return subprocess.CompletedProcess(command, code, output.getvalue(), "")

    monkeypatch.setitem(pilot.worker, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, receipt = pilot.attempt("--action", "safe-pilot", "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--production-service-id", key, "--attended-confirmation", contract.PRODUCTION_SERVICE_CONFIRMATION)
    remote = receipt["remote_roundtrip"]
    if v2 and fault:
        assert code != 0 and remote["stages"][0]["status"] == "failed"
        assert "production_service" not in remote and not pilot.uart_retests
        assert pilot.dispatched == [pilot.corrected, pilot.release]
        assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
        return
    check = remote["production_service"]
    assert (code == 0) == (fault is None), check
    assert (check["status"] == "passed") == (fault is None)
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    if fault is None:
        assert check["flash_count"] == 0
    elif fault == "wrong-gate":
        assert "explicit Production selector rejection" in check["error"]
    elif fault == "revoke":
        assert "expired, closed or lost its owner" in check["error"]
    else:
        assert "MCU boot changed" in check["error"]
    for changes in ({"development_artifact_sha256": "b"*64}, {"app_mcu_id": key},
                    {"attended_confirmation": contract.APP_MCU_CONFIRMATION}):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **changes))
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)


@pytest.mark.parametrize("version,tamper", [
    (1, None), (1, "gate"), (2, None), (2, "gate"), (2, "missing"), (2, "run"),
    (3, None), (3, "missing"), (3, "old-log"), (3, "stamp"), (3, "slow"),
])
def test_windows_replays_service_evidence(campaign, tmp_path, monkeypatch, tamper, version):
    serial_fixture(monkeypatch)
    remote = campaign.pilot["remote_roundtrip"]
    candidate, release = remote["stages"][0], remote["stages"][-1]
    remote["stages"] = [candidate, release]
    candidate["artifact_sha256"] = contract.PRODUCTION_SERVICE_IMAGE
    campaign.args.production_service_candidate = candidate["source_commit"]
    campaign.args.attended_confirmation = contract.PRODUCTION_SERVICE_CONFIRMATION
    permit = simulated_permit()
    permit.binding["commit"] = candidate["source_commit"]
    if version >= 2:
        image, stamp = ((contract.HIL6E_V3_IMAGE, contract.HIL6E_V3_STAMP) if version == 3 else
                        (contract.HIL6E_RECORDER_IMAGE, contract.HIL6E_RECORDER_STAMP))
        candidate.update(artifact_sha256=image, live_build_stamp=stamp)
        bind_startup(candidate, 4)
        permit.binding["image"] = image
    assert service.collect(permit, campaign.args.run_id, tmp_path) == 0
    observed = json.loads((tmp_path / "production-service.json").read_bytes())
    rows = [dict(test_id=n, name=str(n), metrics={}, **{"pass": True}) for n in load_manifest(service.SUITE).expected_test_ids]
    next(r for r in rows if r["test_id"] == 1041).update(name="crash_record_retained_safe", metrics={"boot": 5})
    remote["production_service"] = dict(status="passed", flash_count=0, prior_run_id=4, mcu_boot_count=5,
        service_report=observed, service_report_sha256=hashlib.sha256(service.evidence_bytes(observed)).hexdigest(),
        qualification_raw=dict(profile="SAFE", run_id=5, aborted=False, results=rows,
                               host_checks=observed["host_checks"], summary=dict(total=30, passed=30, failed=0)))
    if version >= 2:
        from contextlib import nullcontext
        from test_timed_safe_pilot import runner
        from tests.fakes.pressure_log import diagnostic_log
        ids = [4, *(r["details"]["run_id"] for r in observed["host_checks"]), 5]
        path = tmp_path / "passive.log"
        raw = diagnostic_log(ids, passive=True)
        if version == 3 and tamper != "old-log":
            raw = raw.replace("begin v=2", "begin v=3")
        if tamper == "slow":
            raw = raw.replace("scan_us=210", "scan_us=5001", 1)
        path.write_bytes(raw.encode())
        campaign.args.capture_performance = True
        monkeypatch.setattr(runner.performance, "capture", lambda *a: nullcontext(path))
    if tamper:
        if tamper == "stamp":
            candidate["live_build_stamp"] = contract.HIL6E_RECORDER_STAMP
        elif tamper == "missing":
            del candidate["passive_startup"]
        elif tamper == "run":
            candidate["safe_validation"]["run_id"] = 77
        elif tamper == "gate":
            observed["cases"][-1]["raw"]["results"][0]["metrics"]["gate"] = "different"
    assert (campaign.run() == 0) == (not tamper), campaign.result().get("error")
    if tamper == "slow":
        assert campaign.result()["status"] == "review" and "5001" in campaign.result()["screening"]["review"][0]
    if tamper == "stamp":
        assert "live v3" in campaign.result()["error"]
    if version >= 2 and not tamper:
        assert [s["recorder_version"] for s in campaign.result()["performance"]["sessions"]] == [version] * 6
        assert campaign.result()["screening"] == {"review": []}
        assert campaign.result()["passive_startup"] == candidate["passive_startup"]["details"]
    if not tamper:
        assert Path(campaign.result()["service_trace"]).read_bytes() == service.evidence_bytes(observed)
        assert Path(campaign.result()["qualification_report"]).is_file()


def test_receive_gap_boundary_and_timeout(pilot, monkeypatch):
    worker = pilot.worker
    current = [0.0]
    times = iter([1.5, 3.25, 6.25])
    chunks = iter([b".", b".."])
    readiness = iter([[1], [1], []])
    closes = []
    def select_pipe(readers, writers, errors, timeout):
        assert timeout == 3
        current[0] = next(times)
        return next(readiness), [], []
    monkeypatch.setitem(worker, "time", SimpleNamespace(monotonic=lambda: current[0]))
    monkeypatch.setitem(worker, "select", SimpleNamespace(select=select_pipe))
    monkeypatch.setitem(worker, "os", SimpleNamespace(read=lambda *_: next(chunks)))
    monkeypatch.setitem(worker, "threading", SimpleNamespace(Thread=lambda target, daemon: SimpleNamespace(start=target)))
    monkeypatch.setitem(worker, "hil_request_close", lambda *args: closes.append(args))
    evidence = worker["watch_attendance"]("root", "session", 1, lambda: "candidate-1")
    assert evidence["status"] == "lost" and evidence["reason"] == "timeout"
    assert evidence["heartbeat_bytes"] == 3 and evidence["max_gap_s"] == 1.75
    assert [(r["gap_s"], r["phase"], r["bytes_read"], r["outcome"]) for r in evidence["gaps"]] == [
        (1.75, "candidate-1", 2, "heartbeat"), (3, "candidate-1", 0, "timeout")]
    assert closes == [("root", "session")]
