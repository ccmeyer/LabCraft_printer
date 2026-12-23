"""The reviewed Water path exercised with in-memory pins and no device or network access."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_hil_safe_pilot import firmware
from test_pi_water import ready
from test_timed_safe_pilot import runner, host_status, bench_trial
from tools import hil_pilot_contract as policy
from tools.qualification.hil import d04_launcher, d04_monitored, d04_qualification


PARENT, HEAD = "b" * 40, "a" * 40


@pytest.fixture
def approved(monkeypatch):
    for module in {policy, firmware.pilot_contract, runner.contract}:
        monkeypatch.setattr(module, "D04_PARENT", PARENT)
    env = {"__name__": "offline"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, env)
    env["D04_PARENT"] = PARENT
    digest, stamp = policy.EXIT_REVIEW_BUILD
    candidate = dict(commit=HEAD, sha256=digest, build_stamp=stamp)
    plan = policy.qualification_plan(candidate, app_scope="d04")
    assert plan["admitted"] and not d04_qualification.preview(candidate)["admitted"]
    status = ready()
    status["local"].update(head=HEAD, clean=True, head_reachable_from_upstream=True)
    pi = status["pi"]
    pi["development_worktree"].update(head=HEAD, detached=True, clean=True, registered=True)
    state = plan["prior"]["state"]
    pi["firmware_state"].update(valid=True, role="released", production_ready=True, sha256=state)
    pi["development_machine_data"]["selected"].update(machine_uuid=policy.LC001_MACHINE_UUID,
        source_machine_data_root="/home/labcraft/.local/share/LabCraft/LabCraft Printer/machine-data")
    key = str(uuid4())
    expires = (datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat()
    request = dict(action="attended-d04", bench_mode=True, operator="Offline fixture", attended_d04_id=key,
        windows_transaction_id=key, retest_of_transaction_id=None, pilot_expires_utc=expires,
        attended_confirmation=policy.APP_CONFIRMATIONS["d04"], pilot_candidates=[candidate],
        d04=dict(plan=plan, released_state=state, status=d04_launcher.status_binding(status)),
        expected_commit=HEAD, production_repo="unused", development_repo=policy.PRINT_CHECKOUT,
        port=policy.LC001_UART, shared_python=policy.PRINT_PYTHON, workflow_config=policy.PRINT_BINDING,
        workflow_config_canonical_sha256=runner.workflow.canonical_sha256(pi["workflow_config"]["payload"]),
        remote_session_root="unused", expected_production_head="unused", expected_production_branch="unused",
        development_artifact_sha256=digest, artifact_relative_path=firmware.ARTIFACT_RELATIVE_PATH,
        released_tag="v1.3.1", released_tag_commit=policy.INHIBITED_TAG_COMMIT,
        released_artifact_sha256=policy.INHIBITED_RELEASE, firmware_state_path="unused",
        pilot_target_policy=policy.LC001_WIRED_POLICY, machine_uuid=policy.LC001_MACHINE_UUID,
        bench_sha256=policy.D04_HELPER_SHA256)
    return request, env


def test_embedded_water_owner(approved, tmp_path):
    """Use the actual Pi grant, recovery binding and journal. Stop at launcher construction."""
    request, pi = approved
    actions = []

    def check_launcher(req, owner):
        expected = [policy.INHIBITED_TAG_COMMIT, policy.INHIBITED_RELEASE]
        assert owner.release == expected
        launcher = d04_launcher.Pilot(owner, req, tmp_path, pytest.fail)
        assert not launcher.started and launcher.owner is owner
        for wrong in (req["d04"]["plan"]["release"], ["0" * 40, expected[1]], [expected[0], "0" * 64]):
            owner.release = wrong
            with pytest.raises(ValueError):
                d04_launcher.Pilot(owner, req, tmp_path, pytest.fail)
        owner.release = expected
        return dict(stages=[], status="failed")  # Deliberate stop before devices.

    pi.update(hil_control_root=lambda: tmp_path, pi_boot_id=lambda: "offline", hil_clock=time.monotonic,
              watch_attendance=lambda *a, **kw: {}, bench_control=lambda req, action: actions.append(action),
              execute_firmware=check_launcher)
    assert pi["firmware_session"](request)["stages"] == []
    assert actions == ["enter", "leave"]
    receipt = pi["hil_lookup"](tmp_path, request["windows_transaction_id"])
    assert receipt["state"] == "closed" and receipt["requests"] == []
    with pytest.raises(RuntimeError, match="already claimed"):
        pi["firmware_session"](request)
    assert actions == ["enter", "leave"]


def test_both_ends(approved, monkeypatch):
    request, env = approved
    via_pi = env["session_grant"]
    assert via_pi(request) == policy.candidate_grant(request, 1)
    d04_monitored.authority(request)
    assert policy.requires_windows_heartbeat(request)
    assert env["pressure_profile"](request["action"], request["development_artifact_sha256"]) == dict(
        cp2102_capture=True, recorder_version=5, candidate_waits_for_idle_status=True)
    assert policy.fixture_grant(request["action"], request) == request["windows_transaction_id"]
    for path, value in [
        ("d04.status.local.clean", False), ("d04.status.extra", True), ("d04.status.pi.development_worktree.detached", False),
        ("d04.status.pi.development_machine_data.selected.machine_uuid", "other"),
        ("d04.status.pi.workflow_config.payload.machine_id", "other"),
        ("d04.status.pi.firmware_state.sha256", "changed"), ("d04.status", None),
        ("d04.plan.items", []), ("d04.plan.pairs", 41), ("d04.released_state", "e" * 64),
        ("released_tag", policy.INHIBITED_TAG_COMMIT), ("released_tag_commit", "v1.3.1"),
        ("released_artifact_sha256", "e" * 64), ("d04.plan.release", [policy.INHIBITED_TAG_COMMIT, policy.INHIBITED_RELEASE]),
        ("action", "attended-d03"), ("attended_confirmation", policy.APP_CONFIRMATIONS["d03"]),
        ("attended_d04_id", str(uuid4())), ("d03", {}), ("c01", {}), ("fixture_override", True),
        ("operator", "simulated"), ("operator", ""), ("bench_sha256", "c" * 64),
        ("development_artifact_sha256", "d" * 64), ("pilot_candidates", request["pilot_candidates"] * 2),
    ]:
        modified = json.loads(json.dumps(request))
        target = modified
        *steps, field = path.split(".")
        for step in steps:
            target = target[step]
        target[field] = value
        for check in (via_pi, firmware.pilot_contract.check_inhibited_request, d04_monitored.authority):
            with pytest.raises(ValueError):
                check(modified)
    for pin in ("D03_PARENT", "C01_PARENT", "C02_PARENT", "INHIBITED_PARENT"):
        with monkeypatch.context() as patch:
            patch.setattr(policy, pin, HEAD)
            with pytest.raises(ValueError):
                d04_monitored.authority(request)
    monkeypatch.setattr(d04_qualification, "recipe", lambda: {})
    with pytest.raises(ValueError, match="recipe"):
        d04_monitored.authority(request)


@pytest.mark.parametrize("fault", [None, "extra", "wrong-pin", "wrong-helper", "tag", "wrong-parent"])
def test_exclusive_pin(approved, fault):
    request, env = approved
    policy_path = "tools/hil_pilot_contract.py"
    base = b"\nD04_PARENT = None\n"
    pinned = base.replace(b"None", f'"{PARENT}"'.encode())
    def source(repo, key):
        if key == PARENT + ":" + policy_path:
            return base
        if key == HEAD + ":" + policy_path:
            return base if fault == "wrong-pin" else pinned
        if key == PARENT + ":tools/lc001_bench.py":
            return b"other" if fault == "wrong-helper" else Path(key.split(":")[1]).read_bytes().replace(b"\r\n", b"\n")
        assert key == PARENT + ":" + firmware.ARTIFACT_RELATIVE_PATH
        return firmware._git_bytes(firmware.REPO_ROOT, policy.D04_PRIOR["commit"] + ":" + firmware.ARTIFACT_RELATIVE_PATH)
    def git(repo, *args):
        if args[0] == "rev-list":
            if args[-1] == HEAD:
                return HEAD + " " + ("c"*40 if fault == "wrong-parent" else PARENT)
            return PARENT + " " + "d"*40
        if args[0] == "diff" and args[-1] == HEAD:
            return policy_path + ("\nextra" if fault == "extra" else "")
        if args[0] == "diff" and args[-1] == PARENT:
            return firmware.ARTIFACT_RELATIVE_PATH
        if args[0] == "merge-base":
            return args[1]
        return "release" if args[0] == "tag" and fault == "tag" else ""
    for review in (policy.water_lock_review, env["water_lock_review"]):
        args = None, HEAD, request["development_artifact_sha256"], git, source
        if fault:
            with pytest.raises(ValueError):
                review(*args)
        else:
            assert review(*args)["stage"] == PARENT


@pytest.mark.parametrize("case", ["pass", "review", "uart", "prior", "reader", "wrong-grant"])
def test_single_campaign(approved, case, tmp_path, monkeypatch):
    """Run both supervisors and embedded grant code. Device and replay boundaries have separate tests."""
    from tools.qualification.hil import d04_evidence
    grant, worker = approved
    fixture = ready()
    pi = fixture["pi"]
    selected = pi["development_machine_data"]["selected"]
    selected.update(grant["d04"]["status"]["pi"]["development_machine_data"]["selected"])
    state = policy.D04_PRIOR["state"]
    pi["firmware_state"].update(valid=True, role="released", production_ready=True, sha256=state)
    fw = runner.firmware
    key = grant["windows_transaction_id"]
    action = grant["action"]
    adapter = "CP2102 /dev/ttyUSB0 55"
    calls, checks = [], []
    trial = bench_trial()
    trial["entry"]["result"]["boot_id"] = "boot"
    trial["exit"]["result"]["released_state_sha256"] = state
    trial.update(water_uart=dict(result=dict(node=[1, 2, 3], boot_id="boot", idle=case != "uart",
                                            port=policy.LC001_UART, reservation="lease")),
                 water_prior="changed" if case == "prior" else policy.D04_PRIOR["report"],
                 inhibited_observer=dict(commit=HEAD, adapter=adapter, water_stage=dict(stage=PARENT)))
    monkeypatch.setattr(runner.contract, "water_lock_review", lambda *args: dict(stage=PARENT))
    monkeypatch.setattr(runner, "CONFIG_SHA", runner.workflow.canonical_sha256({}))
    monkeypatch.setattr(fw.workflow, "collect_local_state", lambda repo: fixture["local"])
    monkeypatch.setattr(fw.workflow, "collect_remote_state", lambda **kw: pi)
    monkeypatch.setattr(fw, "collect_local_artifact_provenance", lambda *a, **kw: dict(
        development=dict(sha256=policy.C01_IMAGE),
        released=dict(sha256=policy.INHIBITED_RELEASE, tag_commit=policy.INHIBITED_TAG_COMMIT)))
    monkeypatch.setattr(fw, "local_pilot_images", lambda *a, **kw: grant["pilot_candidates"])
    git = fw._git_bytes
    monkeypatch.setattr(fw, "_git_bytes", lambda repo, spec: git(repo, spec.replace(HEAD + ":", policy.D04_PRIOR["commit"] + ":")))
    monkeypatch.setattr(fw.pilot_contract, "campaign_startup", lambda *a, **kw: {})
    monkeypatch.setattr(runner.contract, "campaign_startup", lambda *a, **kw: {})

    def send(*, request, attendance_trace, **kw):
        assert kw["pi_host"] == "offline.invalid" and attendance_trace == {}
        assert worker["session_grant"](request) == policy.candidate_grant(request, 1)
        d04_monitored.authority(request)
        calls.append("grant")
        return dict(transaction_id=key, windows_transaction_id=key, action=action,
            status="failed" if case == "review" else "passed", final_firmware_role="released",
            attended_d04=dict(service="receipt", pi_boot="boot", uart=[dict(node=[1, 2, 3])]),
            stages=[dict(safe_validation=dict(result_count=30)) for _ in range(2)])

    def verify(remote, plan, session, operator, final, *, confirmation, image, grant_sha256):
        assert session == key and operator == grant["operator"] and confirmation == grant["attended_confirmation"]
        assert final == state and plan == grant["d04"]["plan"] and image and grant_sha256
        checks.append(grant_sha256)
        return dict(reader="different" if case == "reader" else adapter,
                    review=["timing"] if case == "review" else [], status="review" if case == "review" else "passed")

    monkeypatch.setattr(d04_evidence, "replay", verify)
    monkeypatch.setattr(fw, "run_remote_roundtrip", send)
    monkeypatch.setattr(fw.shutil, "which", lambda name: name)

    def run(script, params):
        folder = Path(params["OutputRoot"])
        calls.append(folder.name)
        out, code = "", 0
        if folder.name.endswith("status"):
            target = folder / "status"
            target.mkdir(parents=True)
            (target / "status.json").write_text(json.dumps(host_status("today", state)))
        if folder.name == "lock-check":
            out = json.dumps(trial)
        if folder.name == action:
            assert params["CandidateCommit"] == [HEAD] and params["AppState"] == state
            assert params["AttendedD04Id"] == key and params["Execute"] and params["BenchMode"]
            code = fw.main(["--pi-host", "offline.invalid", "--action", action, "--operator", params["Operator"],
                "--released-tag", params["ReleasedTag"], "--pilot-machine-uuid", params["PilotMachineUuid"],
                "--attended-d04-id", key, "--app-state", state, "--candidate-commit", HEAD,
                "--attended-confirmation", params["AttendedConfirmation"], "--pilot-expires-utc", params["PilotExpiresUtc"],
                "--output-root", str(folder), "--bench-mode", "--execute"])
            out = "Firmware wrapper elapsed_ms=1234"
        return subprocess.CompletedProcess([], code, out, "")

    args = SimpleNamespace(run_id=key, pi_host="offline.invalid", operator=grant["operator"], ssh_identity_file=None,
        expires_utc=grant["pilot_expires_utc"], d04_candidate=HEAD, inhibited_plan=grant["d04"]["plan"],
        candidate_image=policy.C01_IMAGE, attended_confirmation=grant["attended_confirmation"])
    if case == "wrong-grant":
        args.attended_confirmation = policy.APP_CONFIRMATIONS["d03"]
        with pytest.raises(ValueError, match="fresh grant"):
            runner.execute(args, tmp_path, started=time.monotonic(), started_utc="now", run=run)
        assert not calls
        return
    rc = runner.execute(args, tmp_path, started=time.monotonic(), started_utc="now", run=run)
    result = json.loads((tmp_path / key / "timing.json").read_bytes())
    assert rc == (0 if case == "pass" else 2), result.get("error")
    assert calls == ["initial-status", "sync", "validate", "lock-check",
                     *([] if case in ("prior", "uart") else [action, "grant"]), "final-status"]
    assert len(checks) == (0 if case in ("prior", "uart") else 2) and len(set(checks)) <= 1
    assert result["status"] == {"pass": "passed", "review": "review"}.get(case, "failed")
    with pytest.raises(FileExistsError):
        runner.execute(args, tmp_path, started=time.monotonic(), started_utc="now", run=run)
