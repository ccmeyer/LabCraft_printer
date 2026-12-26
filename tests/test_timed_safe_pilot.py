"""Exercise the full Windows command offline with isolated wrapper receipts."""

from argparse import Namespace
from datetime import datetime, timedelta, timezone
import hashlib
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
        elif name in runner.contract.APP_PRESSURE:
            field = "AttendedStartupId" if name == "attended-startup" else "AttendedSustainedId"
            assert params[field] == key and params["AttendedConfirmation"] == runner.contract.APP_PRESSURE[name]
            assert params["CandidateCommit"] == [args.app_candidate] and params["BenchMode"] and params["Execute"]
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=260000"
        elif name == "attended-2019":
            assert params["Attended2019Id"] == key and params["AttendedConfirmation"] == runner.contract.ATTENDED_2019
            assert params["CandidateCommit"] == [args.envelope_candidate] and params["BenchMode"] and params["Execute"]
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=420000"
        elif name == "attended-2002":
            assert params["Attended2002Id"] == key and params["AttendedConfirmation"] == runner.contract.ATTENDED_2002
            assert params["CandidateCommit"] == [args.motion_candidate] and params["BenchMode"] and params["Execute"]
            (directory / "roundtrip.json").write_text(json.dumps(pilot))
            output = "Firmware wrapper elapsed_ms=40000"
        elif name == "attended-2104":
            reduced = getattr(args, "reduced_home", False)
            assert params["Attended2104Id"] == key and params["AttendedConfirmation"] == runner.contract.pressure_confirmation(1, reduced)
            assert params.get("ReducedHome", False) is reduced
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


@pytest.mark.parametrize("option,suite,checks", [
    ("--production-service-candidate", runner.production_service.SUITE, runner.production_service.CASES),
    ("--app-mcu-candidate", runner.app_mcu_report.SUITE,
     (runner.app_mcu_report.RECONNECT, runner.app_mcu_report.CLEAR)),
    ("--pressure-candidate", None, ()),
    ("--motion-candidate", None, ()),
])
def test_timed_m56_admission_before_dispatch(tmp_path, monkeypatch, capsys, option, suite, checks):
    # Use the actual timed entry point and the shared image policy, including the v5 marker.
    head = "a" * 40
    candidate = b"[Perf] %u begin v=5 id=" + runner.contract.M56_STAMP.encode() + b"\0"
    release = runner.contract.INHIBITED_RELEASE_STAMP.encode() + b"\0"
    digest = hashlib.sha256(candidate).hexdigest()
    monkeypatch.setattr(runner.contract, "M56_IMAGE", digest)
    monkeypatch.setattr(runner.contract, "INHIBITED_RELEASE", hashlib.sha256(release).hexdigest())
    monkeypatch.setattr(runner.wired, "RELEASE", runner.contract.INHIBITED_RELEASE)

    def git_text(root, command, *args):
        if command == "rev-parse" and args == (runner.RELEASE_TAG + "^{commit}",):
            return runner.RELEASE_COMMIT
        return "" if command == "diff" else head

    monkeypatch.setattr(runner.firmware, "_git_text", git_text)
    monkeypatch.setattr(runner.firmware, "_git_bytes", lambda root, ref: candidate if ref.startswith(head + ":") else release)
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), "--output-root", str(tmp_path), option, head]
    code = runner.main([*args, "--dry-run"])
    output = capsys.readouterr()
    if suite is None:
        assert code == 1 and "dedicated Water96 or idle Production" in output.err
        return
    assert code == 0, output.err
    plan = json.loads(output.out)
    assert plan["suite"] == suite and plan["images"][0]["sha256"] == digest
    assert plan["sequence"] == ["candidate SAFE", *checks, "same-image SAFE witness", "release SAFE"]
    assert runner.main([*args, "--execute", "--operator", "offline", "--expires-utc",
                        (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()]) == 1
    assert "fresh attended" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell wrapper")
def test_powershell_argument_transport_offline(tmp_path):
    key = str(uuid4())
    head = runner.firmware._git_text(runner.firmware.REPO_ROOT, "rev-parse", "HEAD")
    params = dict(Action="Safe-Pilot", PiHost="offline.invalid", BenchMode=True, DryRun=True,
                  Operator="literal 'name' $(throw) &", OutputRoot=str(tmp_path / "spaces & quotes"),
                  CandidateCommit=[head], PilotMachineUuid=runner.contract.LC001_MACHINE_UUID,
                  ReleasedTag=runner.RELEASE_TAG)
    image = runner.firmware._git_bytes(runner.firmware.REPO_ROOT, f"{head}:{runner.firmware.ARTIFACT_RELATIVE_PATH}")
    result = runner.invoke(runner.FIRMWARE, dict(params, PressureFreshnessId=key))
    digest = hashlib.sha256(image).hexdigest()
    if digest == runner.contract.M56_IMAGE:
        assert result.returncode == 1 and "dedicated Water96 or idle Production" in result.stderr
        assert "Firmware wrapper elapsed_ms=" in result.stdout
        result = runner.invoke(runner.FIRMWARE, dict(params, AppMcuId=key))
        expected = ["candidate SAFE", "app reconnect and CLEAR", "same-image SAFE witness", "release SAFE"]
    elif digest in (runner.contract.INHIBITED_IMAGE, runner.contract.C01_IMAGE):
        c01 = digest == runner.contract.C01_IMAGE
        reason = runner.contract.reserved_message(digest)
        assert result.returncode == 1 and reason in result.stderr
        assert "Firmware wrapper elapsed_ms=" in result.stdout
        state = {"C01State" if c01 else "InhibitedPairState": "a"*64}
        result = runner.invoke(runner.FIRMWARE, dict(params, ProductionServiceId=key, **state))
        if (runner.contract.C01_PARENT if c01 else runner.contract.INHIBITED_PARENT) is None:
            assert result.returncode == 1 and "no approved firmware" in result.stderr
            assert not list(tmp_path.iterdir())
            return
        candidate = dict(commit=head, sha256=digest, build_stamp=runner.contract.pilot_build_stamp(image))
        expected = runner.contract.inhibited_plan(candidate, c01=c01)["sequence"]
    else:
        expected = ["candidate SAFE", "pressure freshness (UART only)", "release SAFE"]
    assert result.returncode == 0, result.stderr
    plan, end = json.JSONDecoder().raw_decode(result.stdout)
    assert plan["sequence"] == expected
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
