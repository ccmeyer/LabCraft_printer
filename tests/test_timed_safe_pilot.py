"""Exercise the full Windows command offline with isolated wrapper receipts."""

from argparse import Namespace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_timed_safe_pilot as runner


def host_status(when, digest):
    return {"action": "status", "blockers": [], "collected_at_utc": when,
            "pi": {"processes": [], "production_worktree": {"head": runner.PROTECTED_HEAD},
                   "development_machine_data": {"selected": {"machine_uuid": runner.contract.LC001_MACHINE_UUID}},
                   "workflow_config": {"payload": {}}, "firmware_state": {
                       "valid": True, "production_ready": True, "role": "released", "sha256": digest}}}


def bench_trial():
    paths = [p.as_posix() for p in [*runner.bench.NODES, *(runner.bench.PROD / f for f in runner.bench.ENTRY_FILES)]]
    check = {"read_only_checkout": True, "normal": dict.fromkeys(paths, False), "worker": dict.fromkeys(paths, True)}
    return {"entry": {"result": check}, "contention": {"result": check},
            "exit": {"result": {"restored": True, "released_state_sha256": "initial"}}}


def pilot_receipt(key):
    a, b = runner.CANDIDATES
    release = runner.wired.RELEASE
    stages = []
    previous = release
    for role, commit, stamp in zip(
        ["candidate-1", "candidate-2", "candidate-3", "released-restore"], [a, b, a, None],
        ["Dec  3 2026 11:02:52", "Dec  3 2026 11:25:19", "Dec  3 2026 11:02:52", "Oct 16 2026 13:41:34"], strict=True
    ):
        digest = runner.CANDIDATES.get(commit, release)
        stages.append({"role": role, "source_commit": commit, "status": "passed", "artifact_sha256": digest,
                       "live_build_stamp": stamp, "rom_identity": {"predecessor_sha256": previous,
                           "usb_path": runner.wired.PORT, "serial": runner.wired.SERIAL, "policy": runner.contract.LC001_WIRED_POLICY},
                       "safe_validation": {"result_count": 30, "profile": "SAFE", "status": "passed", "report_sha256": role},
                       "collector_evidence": {"host_handshake_complete": True, "failed_host_checks": [],
                                              "aborted": False, "sha256": role}})
        previous = digest
    return {"transaction_id": key, "status": "passed", "pre_invariant_sha256": "same", "post_invariant_sha256": "same",
            "artifact_provenance": {"released": {"tag": runner.RELEASE_TAG, "tag_commit": runner.RELEASE_COMMIT, "sha256": release}},
            "remote_roundtrip": {"transaction_id": key, "status": "passed", "stages": stages, "final_evidence_verified": True,
                                 "final_firmware_role": "released", "postflight": {"processes": []},
                                 "bench_exit": {"result": {"restored": True, "released_state_sha256": "final"}},
                                 "firmware_state_before": {"sha256": "initial"}, "firmware_state_after": {"sha256": "final"}}}


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "CONFIG_SHA", runner.workflow.canonical_sha256({}))
    key = str(uuid4())
    args = Namespace(pi_host="offline.invalid", operator="test", run_id=key, ssh_identity_file=None,
                     expires_utc=(datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat())
    calls = []
    failures = set()
    trial = bench_trial()
    pilot = pilot_receipt(key)

    def wrapped(script, params):
        root = Path(params["OutputRoot"])
        name = root.name
        calls.append(name)
        assert script == (runner.FIRMWARE if name in ("lock-check", "safe-pilot") or name.startswith("attended-") else runner.HOST)
        actions = dict(zip(runner.STEPS, ["Status", "Sync", "Validate", "Pilot-Lock-Status", "Safe-Pilot", "Status"]))
        assert params["Action"] == (name.title() if name.startswith("attended-") else actions[name])
        directory = root / "fresh"
        directory.mkdir(parents=True)
        output = ""
        if name.endswith("status"):
            before = name == "initial-status"
            report = host_status("2026-12-03T12:00:00Z" if before else "2026-12-03T12:05:00Z", "initial" if before else "final")
            (directory / "status.json").write_text(json.dumps(report))
        elif name == "lock-check":
            assert params["BenchMode"]
            output = json.dumps(trial)
        elif name == "safe-pilot":
            app_candidate = getattr(args, "app_mcu_candidate", None)
            service = getattr(args, "production_service_candidate", None)
            candidate = service or app_candidate or getattr(args, "pressure_candidate", None)
            assert params["BenchMode"] and params["Execute"]
            if service:
                assert params["ProductionServiceId"] == key
                assert params["AttendedConfirmation"] == runner.contract.PRODUCTION_SERVICE_CONFIRMATION
                assert {"PressureFreshnessId", "TimedPilotId", "AppMcuId"}.isdisjoint(params)
            elif app_candidate:
                assert params["AppMcuId"] == key and params["AttendedConfirmation"] == runner.contract.APP_MCU_CONFIRMATION
                assert "PressureFreshnessId" not in params and "TimedPilotId" not in params
            else:
                assert params["PressureFreshnessId" if candidate else "TimedPilotId"] == key
            assert params["CandidateCommit"] == ([candidate] if candidate else list(runner.CANDIDATES))
            assert params["PilotExpiresUtc"] == args.expires_utc
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=260000\n"
        elif name in ("attended-2019", "attended-2097", "attended-xy-home"):
            arg, id_key = {"attended-2019": ("envelope_candidate", "Attended2019Id"),
                           "attended-2097": ("timing_candidate", "Attended2097Id"),
                           "attended-xy-home": ("home_candidate", "AttendedXyHomeId")}[name]
            assert params[id_key] == key
            assert params["AttendedConfirmation"] == args.attended_confirmation
            assert args.attended_confirmation == runner.contract.SIX_GRANTS[name]
            assert params["CandidateCommit"] == [getattr(args, arg)] and params["BenchMode"] and params["Execute"]
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=420000"
        elif name == "attended-2002":
            assert params["Attended2002Id"] == key and params["AttendedConfirmation"] == runner.contract.ATTENDED_2002
            assert params["CandidateCommit"] == [args.motion_candidate] and params["BenchMode"] and params["Execute"]
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=40000"
        elif name == "attended-2104":
            assert params["Attended2104Id"] == key and params["AttendedConfirmation"] == args.attended_confirmation
            assert args.attended_confirmation == runner.contract.SIX_PRESSURE
            assert params["CandidateCommit"] == [args.open_air_candidate] and params["BenchMode"] and params["Execute"]
            assert "PressureFreshnessId" not in params and "TimedPilotId" not in params
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=260000\n"
        return subprocess.CompletedProcess([], int(name in failures), output, "")

    def execute():
        return runner.execute(args, tmp_path, started=time.monotonic(), started_utc=datetime.now(timezone.utc).isoformat(), run=wrapped)

    return Namespace(run=execute, result=lambda: json.loads((tmp_path / key / "timing.json").read_bytes()),
                     args=args, calls=calls, failures=failures, trial=trial, pilot=pilot)


def test_times_every_phase_and_refuses_second_command(campaign):
    assert campaign.run() == 0
    data = campaign.result()
    assert campaign.calls == list(runner.STEPS) == [p["name"] for p in data["phases"]]
    assert all(p["duration_ms"] >= 0 and p["exit_code"] == 0 for p in data["phases"])
    assert sum(p["duration_ms"] for p in data["phases"]) <= data["total_command_ms"]
    assert data["comparison"]["primary"] == runner.compare(422.443922851, 300)
    assert data["comparison"]["outside_wrapper_s"] == 40
    assert data["comparison"]["primary"]["meets_25_percent"]
    assert not runner.compare(422.443922851, 325.114377)["meets_25_percent"]
    with pytest.raises(FileExistsError):
        campaign.run()
    assert campaign.calls == list(runner.STEPS)


@pytest.mark.parametrize("failed", runner.STEPS)
def test_wrapper_error_stops_sequence_and_preserves_primary_failure(campaign, failed):
    campaign.failures.update([failed, "final-status"])
    assert campaign.run() == 2
    steps = list(runner.STEPS[:runner.STEPS.index(failed) + 1])
    if failed not in ("initial-status", "final-status"):
        steps.append("final-status")
    assert campaign.calls == steps
    result = campaign.result()
    assert failed in result["error"] and "comparison" not in result


def test_expiry_prevents_any_host_action(campaign):
    campaign.args.expires_utc = datetime.now(timezone.utc).isoformat()
    with pytest.raises(ValueError, match="reserve"):
        campaign.run()
    assert not campaign.calls


def test_writable_app_prevents_pilot(campaign):
    campaign.trial["entry"]["result"]["normal"][(runner.bench.PROD / runner.bench.ENTRY_FILES[0]).as_posix()] = True
    assert campaign.run() == 2
    assert campaign.calls[-1] == "final-status" and "safe-pilot" not in campaign.calls


@pytest.mark.parametrize("change", ["port", "build", "order", "coverage", "handshake", "state"])
def test_invalid_hardware_evidence_never_counts_as_benchmark(campaign, change):
    remote = campaign.pilot["remote_roundtrip"]
    second = remote["stages"][1]
    if change == "port":
        second["rom_identity"]["usb_path"] = "3-2"
    elif change == "build":
        second["live_build_stamp"] = remote["stages"][0]["live_build_stamp"]
    elif change == "order":
        remote["stages"].reverse()
    elif change == "coverage":
        second["safe_validation"]["result_count"] -= 1
    elif change == "handshake":
        second["collector_evidence"]["host_handshake_complete"] = False
    else:
        remote["firmware_state_after"]["sha256"] = "different"
    assert campaign.run() == 2 and "comparison" not in campaign.result()


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell wrapper")
def test_powershell_argument_transport_offline(tmp_path):
    key = str(uuid4())
    head = runner.firmware._git_text(runner.firmware.REPO_ROOT, "rev-parse", "HEAD")
    result = runner.invoke(runner.FIRMWARE, dict(Action="Safe-Pilot", PiHost="offline.invalid", BenchMode=True, DryRun=True,
                           Operator="literal 'name' $(throw) &", OutputRoot=str(tmp_path / "spaces & quotes"),
                           CandidateCommit=[head], PilotMachineUuid=runner.contract.LC001_MACHINE_UUID,
                           ReleasedTag=runner.RELEASE_TAG, PressureFreshnessId=key))
    assert result.returncode == 0, result.stderr
    plan, end = json.JSONDecoder().raw_decode(result.stdout)
    assert plan["sequence"] == ["candidate SAFE", "pressure freshness (UART only)", "release SAFE"]
    assert plan["machine_uuid"] == runner.contract.LC001_MACHINE_UUID and [r["commit"] for r in plan["candidates"]] == [head]
    assert "Firmware wrapper elapsed_ms=" in result.stdout[end:]


def test_pressure_session_requires_release_and_separate_pressure_receipt(campaign):
    remote = campaign.pilot["remote_roundtrip"]
    campaign.args.pressure_candidate = remote["stages"][0]["source_commit"]
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    remote["pressure_freshness"] = {"status": "passed", "flash_count": 0,
        "pressure_validation": {"report_sha256": "probe"}, "collector_evidence": {"sha256": "probe"}}
    manifest = runner.load_manifest("pressure_freshness_v1")
    rows = []
    for test_id in manifest.expected_test_ids:
        rules = manifest.analysis_rules.get(str(test_id), {}).get("metrics", {})
        metrics = {key: rule.get("equals", rule.get("min")) for key, rule in rules.items()}
        rows.append({"test_id": test_id, "name": str(test_id), "metrics": metrics, "pass": True})
    remote["pressure_freshness"]["pressure_report"] = {
        "profile": "SAFE", "aborted": False, "summary": {"total": 7, "passed": 7, "failed": 0},
        "results": rows, "host_checks": [{"name": name, "pass": True} for name in manifest.required_host_checks],
    }
    assert campaign.run() == 0
    assert Path(campaign.result()["qualification_report"]).is_file()
    assert campaign.result()["pressure_freshness"] == {"report_sha256": "probe"} and "comparison" not in campaign.result()


@pytest.mark.parametrize("option,action,selector", [
    ("envelope", "attended-2019", 2019),
    ("timing", "attended-2097", 2097),
    ("home", "attended-xy-home", 2097),
    ("open-air", "attended-2104", 2149),
])
def test_six_driver_preview_is_local_and_image_specific(option, action, selector, tmp_path, monkeypatch, capsys):
    # Keep real HEAD and release lookup. Only the candidate image is simulated.
    head = runner.firmware._git_text(runner.firmware.REPO_ROOT, "rev-parse", "HEAD")
    sha = runner.contract.six_image(action)
    def images(commits, tag, revision, **options):
        assert commits == [head] and revision == head and tag == runner.RELEASE_TAG and options["single_candidate"]
        return [dict(commit=head, sha256=sha)]
    monkeypatch.setattr(runner.firmware, "local_pilot_images", images)
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("preview tried to execute"))
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), "--output-root", str(tmp_path),
            f"--{option}-candidate", head, "--dry-run"]
    assert runner.main(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["action"], plan["selector"], plan["recovery_reserve_s"]) == (action, selector, 600)
    assert plan["sequence"][-1] == "release SAFE"
    sha = runner.contract.PREVIOUS_TIMING_IMAGE if selector == 2097 else runner.contract.PREVIOUS_SIX_IMAGE
    assert runner.main(args) == 1
    assert "Wrong image" in capsys.readouterr().err


def test_old_pressure_images_are_for_release_recovery_only():
    c = runner.contract
    assert c.six_pressure_recovery_image(c.SIX_DRIVER_IMAGE)
    assert not c.six_pressure_recovery_image(None)
    assert not c.six_pressure_recovery_image(c.TIMING_IMAGE)
    for digest in (c.PRE_SPACING_SIX_IMAGE, c.PREVIOUS_SIX_IMAGE):
        assert c.six_pressure_recovery_image(digest)
        with pytest.raises(ValueError):
            c.verify_six_fixture("attended-2104", digest, c.SIX_PRESSURE)
        with pytest.raises(ValueError):
            c.verify_six_fixture("safe-pilot", digest, None)


@pytest.mark.parametrize("action,extras", [
    ("attended-driver1", {}), ("attended-socket6", {}),
    ("safe-pilot", {"socket6_id": str(uuid4())}),
    ("safe-pilot", {"native_gantry": True}),
    ("attended-2019", {"dual_x_proof": True}),
])
def test_retired_requests_cannot_fall_back_to_a_permitted_action(action, extras):
    request = dict(action=action, bench_mode=True, **extras)
    if action == "attended-2019":
        request.update(attended_2019_id=str(uuid4()), attended_confirmation=runner.contract.SIX_MOTION)
    with pytest.raises(ValueError, match="Retired"):
        runner.contract.fixture_grant(action, request)
