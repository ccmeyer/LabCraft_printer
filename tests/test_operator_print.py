from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_hil_safe_pilot import bench, contract, control, firmware, pilot
from tools import operator_print as printing, service_motion
from tools import run_development_app as launcher


@pytest.fixture
def print_candidate(pilot, bench, monkeypatch):
    monkeypatch.setattr(firmware, "_git_text", lambda *args: pilot.commit)
    for key, value in {
        "PRINT_IMAGE": hashlib.sha256(pilot.candidate).hexdigest(),
        "INHIBITED_RELEASE": hashlib.sha256(pilot.release).hexdigest(),
        "INHIBITED_TAG_COMMIT": pilot.provenance(None, head=pilot.commit, released_tag=pilot.tag)["released"]["tag_commit"],
    }.items():
        monkeypatch.setattr(contract, key, value)
        monkeypatch.setitem(pilot.worker, key, value)
    return ["--action", "attended-print", "--candidate-commit", pilot.commit, "--workflow-config", contract.PRINT_BINDING,
            "--attended-print-id", str(uuid4()), "--pilot-machine-uuid", pilot.uuid, "--bench-mode"]


def pickup_args(print_candidate, action="attended-pickup"):
    return [arg.replace("attended-print", action) for arg in print_candidate]


@pytest.mark.parametrize("action", ["attended-pickup", "attended-calibration", "attended-array"])
def test_pickup_preview_and_separate_grant_before_ssh(pilot, print_candidate, monkeypatch, capsys, action):
    monkeypatch.setattr(firmware.workflow, "collect_remote_state", lambda **kw: pytest.fail("unexpected SSH"))
    args = ["--pi-host", "offline.invalid", "--output-root", str(pilot.root), "--released-tag", pilot.tag,
            *pickup_args(print_candidate, action)]
    capsys.readouterr()
    assert firmware.main([*args, "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["action"] == action
    sequence = " ".join(plan["sequence"])
    assert ("on_imager_timeout" in plan) == (action == "attended-array")
    assert ("on_preprint_failure" in plan) == (action == "attended-array")
    if action != "attended-array":
        assert "array_diagnostics" not in plan
        assert firmware.main([*args, "--dry-run", "--array-diagnostics", "passive"]) == 1
        assert "require an attended array" in capsys.readouterr().err
    if action == "attended-array":
        assert plan["array_diagnostics"] == "checkpoints"
        assert firmware.main([*args, "--dry-run", "--array-diagnostics", "passive"]) == 0
        assert json.loads(capsys.readouterr().out) == dict(plan, array_diagnostics="passive")
        assert "one Start" in sequence and "fresh idle" in sequence
        assert all(text in sequence for text in ("200 uL", "calibration", "one 96-well array", "Pause", "Resume", "park"))
        interruption = " ".join(plan["on_imager_timeout"])
        assert all(text in interruption for text in ("without retrying", "regulators off", "grip", "seating", "hold"))
        preprint = " ".join(plan["on_preprint_failure"])
        assert all(text in preprint for text in ("no eligible fresh measurement", "array preflight rejected",
                                                 "same session", "Unload", "Home Position", "hold", "no dispatch",
                                                 "refused Start", "never retry"))
    elif action == "attended-calibration":
        assert all(text in sequence for text in ("200 uL", "calibration", "park", "no array"))
    else:
        assert "without dispensing" in sequence
    assert plan["release_sha256"] == contract.INHIBITED_RELEASE
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    grant = contract.ATTENDED_FIXTURES[action][1]
    execution = ["--execute", "--pilot-expires-utc", expiry, "--attended-confirmation", grant]
    for mismatched in ([*args, "--attended-print-id", str(uuid4())],
                       ["--attended-print-id" if a == f"--{action}-id" else a for a in args]):
        assert firmware.main([*mismatched, "--dry-run"]) == 1
        assert firmware.main([*mismatched, *execution]) == 1
    for wrong in {"", *(contract.ATTENDED_FIXTURES[k][1] for k in contract.WATER96_ACTIONS)} - {grant}:
        assert firmware.main([*args, "--execute", "--pilot-expires-utc", expiry, "--attended-confirmation", wrong]) == 1


@pytest.mark.parametrize("fault", [None, "commit", "fixture", "candidate", "release"])
def test_water96_preview_and_execution_refuse_mismatches_before_ssh(
    pilot, print_candidate, monkeypatch, capsys, fault,
):
    def no_ssh(**kwargs):
        pytest.fail("Print binding must be checked before Pi access")
    monkeypatch.setattr(firmware.workflow, "collect_remote_state", no_ssh)
    args = ["--pi-host", "offline.invalid", "--output-root", str(pilot.root), "--released-tag", pilot.tag,
            *print_candidate]
    if fault == "commit":
        args[args.index("--candidate-commit") + 1] = "f" * 40
    elif fault == "fixture":
        args[args.index("--workflow-config") + 1] = firmware.workflow.DEFAULT_WORKFLOW_CONFIG
    elif fault == "candidate":
        monkeypatch.setattr(contract, "PRINT_IMAGE", "a" * 64)
    elif fault == "release":
        monkeypatch.setattr(contract, "INHIBITED_RELEASE", "a" * 64)
    capsys.readouterr()
    result = firmware.main([*args, "--dry-run"])
    if not fault:
        plan = json.loads(capsys.readouterr().out)
        assert result == 0 and plan["candidates"][0]["sha256"] == contract.PRINT_IMAGE
        assert plan["release"] == "v1.3.1" and plan["release_sha256"] == contract.INHIBITED_RELEASE
        return
    assert result == 1
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    assert firmware.main([*args, "--execute", "--pilot-expires-utc", expiry,
                          "--attended-confirmation", contract.ATTENDED_PRINT]) == 1


def saved_calibration():
    return dict(stock_id="water-stock", calibration_id="measured", measured_nl=10.0, effective_nl=10.0,
                drops_per_well=9, plan_sha256="a" * 64)


def array_result():
    files = ("experiment_design.json", "execution_plan.json", "execution_calibrations.json", "progress.json")
    experiment = dict(experiment="Water96", plan_id="Water96", planned_wells=96, calibration_records=["measured"],
                      sha256={name: hashlib.sha256(name.encode()).hexdigest() for name in files})
    replay = dict(experiment, status="passed", check="water96-array-v1", measured_nL=10.0, head="Water",
                  droplets={f"{r}{c}": 9 for r in "ABCDEFGHIJKLMNOP" for c in range(1, 7)}, total_droplets=864,
                  credits=96, pauses=1, resumes=1, paused_credits=48, trace_sha256="c" * 64,
                  sha256={**experiment["sha256"], "execution_resume.json": "e" * 64})
    return dict(status="passed", experiment=experiment, water96=replay, trace_path="/evidence/water96.jsonl")


def pickup_events(calibration=False, array=False):
    assignment = dict(plan_id="Water96", head_id="Water", slot=1, volume_ul=200.0 if calibration else 20.0)
    writes = dict.fromkeys(contract.PICKUP_HOME, 1)
    settled = []
    capture = dict(triggers=0, droplets=0, finished=False)
    stages = contract.ARRAY_STEPS if array else contract.CALIBRATION_STEPS if calibration else contract.PICKUP_STEPS
    for stage in stages:
        fields = assignment.copy() if stage in stages[1:-1] else {}
        if stage == "held":
            writes.update(ABSOLUTE_X=2, OPEN_GRIPPER=1, CLOSE_GRIPPER=1)
            settled.append("load")
        if stage == "calibrated":
            writes.update(START_READ_CAMERA=1, STOP_READ_CAMERA=1, SET_IMAGE_DROPLETS=1,
                          REGULATE_PRESSURE_P=1, DEREGULATE_PRESSURE_P=1,
                          REGULATE_PRESSURE_R=1, DEREGULATE_PRESSURE_R=1,
                          ENABLE_PRINT_PROFILE=1, DISABLE_PRINT_PROFILE=1)
            capture.update(triggers=5, droplets=4, finished=True)
            fields.update(saved_calibration(), image_sha256=hashlib.sha256(b"imager frame").hexdigest(), simulated=False)
        if stage == "printed":
            writes.update(DISPENSE=96, ABSOLUTE_XY=96, PAUSE=1, RESUME=1, CLOSE_GRIPPER=2,
                          REGULATE_PRESSURE_P=2, DEREGULATE_PRESSURE_P=2,
                          REGULATE_PRESSURE_R=2, DEREGULATE_PRESSURE_R=2,
                          ENABLE_PRINT_PROFILE=2, DISABLE_PRINT_PROFILE=2)
            fields.update(credits=96, pauses=1, resumes=1, paused_credits=48, total_droplets=864, trace_sha256="c" * 64)
        if stage == "returned":
            writes.update(ABSOLUTE_X=4, OPEN_GRIPPER=2, CLOSE_GRIPPER=writes["CLOSE_GRIPPER"] + 1)
            settled.append("unload")
        if stage == "parked":
            writes["ABSOLUTE_X"] += 1
            fields.update(target_xyz=dict(X=100, Y=200, Z=300), reported_xyz=dict(X=100, Y=200, Z=300))
        if stage == "complete":
            writes["GOODBYE"] = 1
        guard = dict(failure=None, writes=writes.copy(), settled=settled.copy())
        if calibration:
            guard["calibration"] = capture.copy()
        yield stage, guard, fields


NO_MEASUREMENT = "Water96 pickup stopped: no eligible fresh measurement"
PREFLIGHT = "Water96 pickup stopped: array preflight rejected"


def interrupted_events(*, legacy=False, reason=contract.IMAGER_TIMEOUT):
    preflight = reason in (PREFLIGHT, contract.START_REFUSED)
    for stage, guard, fields in pickup_events(True, True):
        yield stage, guard, fields
        if stage == "held":
            assignment = fields
        if stage == ("calibrated" if preflight else "held"):
            break
    fields = assignment
    writes = guard["writes"].copy()
    pairs = (("REGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_P"),
             ("REGULATE_PRESSURE_R", "DEREGULATE_PRESSURE_R"))
    if not preflight:
        pairs = (("START_READ_CAMERA", "STOP_READ_CAMERA"),
                 ("ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE"), *pairs)
    guard = dict(guard, failure=reason)
    if not preflight:
        writes.update(SET_IMAGE_DROPLETS=26, ABSOLUTE_XY=5, CLOSE_GRIPPER=2)
        guard["calibration"] = dict(triggers=89, droplets=85, finished=False)
    for start, _ in pairs:
        writes[start] = writes.get(start, 0) + 1
    if reason != contract.IMAGER_TIMEOUT:
        guard.update(apply_attempted=preflight, start_attempted=False)
    if reason == NO_MEASUREMENT:
        guard["sweep_rejection"] = dict(run_id="new-run", invalid=[dict(pressure_psi=0.6, invalid_reason="no drop")])
    if not legacy:
        guard["recovery"] = "available"
        guard["camera_stopped"] = preflight
    failure = dict(reason=reason)
    if reason != contract.IMAGER_TIMEOUT:
        failure["reason_code"] = "pressure_mismatch" if preflight else "invalid_measurement"
    if reason == contract.START_REFUSED:
        guard.update(start_attempted=True, start_refusal=dict(blocker="machine_busy", command_number=149))
        failure["reason_code"] = "start_refused"
    yield "failed", dict(guard, writes=writes.copy()), failure
    if legacy:
        return
    guard["camera_stopped"] = True
    for _, stop in pairs:
        writes[stop] = writes.get(stop, 0) + 1
    for stage in ("cleanup_verified", "return_requested"):
        yield stage, dict(guard, recovery="unload", writes=writes.copy()), fields.copy()
    writes.update(OPEN_GRIPPER=2, CLOSE_GRIPPER=3, ABSOLUTE_XY=7)
    guard.update(settled=["load", "unload"])
    yield "returned", dict(guard, recovery="park", writes=writes.copy()), fields.copy()
    writes["ABSOLUTE_XY"] += 1
    yield "parked", dict(guard, recovery="done", writes=writes.copy()), dict(
        fields, target_xyz=dict(X=100, Y=200, Z=300), reported_xyz=dict(X=100, Y=200, Z=300))


@pytest.mark.parametrize("fault", [None, "reason", "extra-trigger", "regulator", "rehome", "early-motion",
                                    "dispense", "missing-grip-check", "changed-head", "park", "wrong-phase",
                                    "camera-running", "camera-unknown", "start", "apply", "conflicting-code", "rejected"])
def test_interrupted_array_proves_only_cleanup_return_and_park(fault):
    steps = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in interrupted_events()]
    if fault == "reason":
        steps[4]["reason"] = "position unknown"
    if fault in ("start", "apply"):
        steps[4]["guard"][fault + "_attempted"] = True
    if fault == "conflicting-code":
        steps[4]["reason_code"] = "invalid_measurement"
    if fault == "rejected":
        steps[4]["guard"]["sweep_rejection"] = {}
    if fault == "extra-trigger":
        steps[-1]["guard"]["calibration"] = dict(triggers=90, droplets=86, finished=False)
    if fault == "regulator":
        del steps[5]["guard"]["writes"]["DEREGULATE_PRESSURE_R"]
    if fault == "camera-running":
        steps[5]["guard"]["camera_stopped"] = False
    if fault == "camera-unknown":
        del steps[-2]["guard"]["camera_stopped"]
    if fault == "rehome":
        steps[5]["guard"]["writes"]["HOME_Z"] += 1
    if fault == "early-motion":
        steps[6]["guard"]["writes"]["ABSOLUTE_XY"] += 1
    if fault == "dispense":
        steps[4]["guard"]["writes"]["DISPENSE"] = 1
    if fault == "missing-grip-check":
        del steps[6]
    if fault == "changed-head":
        steps[-2]["head_id"] = "Other"
    if fault == "park":
        steps[-1]["reported_xyz"]["X"] += 1
    if fault == "wrong-phase":
        steps[-1]["guard"]["recovery"] = "park"
    if fault:
        with pytest.raises(ValueError):
            contract.check_pickup(steps, calibration=True, printing=True, complete=False)
    else:
        for count in range(1, len(steps) + 1):
            contract.check_pickup(steps[:count], calibration=True, printing=True, complete=False)
    with pytest.raises(ValueError):
        contract.check_array_receipt(dict(array_result(), steps=steps))


@pytest.mark.parametrize("reason,code", [(NO_MEASUREMENT, "invalid_measurement"), (PREFLIGHT, "pressure_mismatch"),
                                         (PREFLIGHT, "pulse_width_mismatch")])
def test_failed_preprint_step_only_allows_its_own_shutdown(reason, code):
    steps = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in interrupted_events(reason=reason)]
    steps[-5]["reason_code"] = code
    for count in range(1, len(steps) + 1):
        contract.check_pickup(steps[:count], calibration=True, printing=True, complete=False)
    with pytest.raises(ValueError):
        contract.check_array_receipt(dict(array_result(), steps=steps))
    with pytest.raises(ValueError):
        contract.check_pickup(steps, calibration=True, complete=False)
    if reason == NO_MEASUREMENT:
        for row in steps[-5:]:
            row["guard"]["calibration"]["droplets"] = 0
        with pytest.raises(ValueError, match="sweep counters"):
            contract.check_pickup(steps, calibration=True, printing=True, complete=False)


@pytest.mark.parametrize("reason", [contract.IMAGER_TIMEOUT, NO_MEASUREMENT, PREFLIGHT])
def test_preprint_failure_requires_its_actual_preceding_step(reason):
    steps = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events(reason=reason)]
    failed = next(i for i, row in enumerate(steps) if row["stage"] == "failed")
    prefix = steps[:failed + 1]
    contract.check_pickup(prefix, calibration=True, printing=True, complete=False)
    # Same number of rows and identical failure evidence, different boundary.
    prefix[-2]["stage"] = "held" if reason == PREFLIGHT else "calibrated"
    with pytest.raises(ValueError, match="recovery boundary"):
        contract.check_pickup(prefix, calibration=True, printing=True, complete=False)


@pytest.mark.parametrize("reason", [contract.IMAGER_TIMEOUT, NO_MEASUREMENT, PREFLIGHT])
def test_cleanup_failure_cannot_be_followed_by_a_verified_return(reason):
    steps = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events(reason=reason)]
    request = next(i for i, row in enumerate(steps) if row["stage"] == "return_requested")
    steps.insert(request, dict(stage="cleanup_failed", reason="Lost grip", guard=steps[request]["guard"]))
    with pytest.raises(ValueError, match="pickup decision"):
        contract.check_pickup(steps, calibration=True, printing=True, complete=False)


def test_original_timeout_without_return_permission_is_terminal():
    original = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events(legacy=True)]
    resumed = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events()]
    contract.check_pickup(original, calibration=True, printing=True, complete=False)
    with pytest.raises(ValueError, match="authorization"):
        contract.check_pickup(original + resumed[len(original):], calibration=True, printing=True, complete=False)
    original[-1]["reason_code"] = None
    with pytest.raises(ValueError, match="recovery boundary"):
        contract.check_pickup(original, calibration=True, printing=True, complete=False)


@pytest.mark.parametrize("fault", ["absent", "no run", "changed run", "empty", "duplicate", "bad pressure", "no reason", "mixed"])
def test_invalid_sweep_requires_consistent_rejection(fault):
    steps = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events(reason=NO_MEASUREMENT)]
    guard = steps[-5]["guard"]
    proof = guard["sweep_rejection"]
    rows = proof["invalid"]
    if fault == "absent":
        del guard["sweep_rejection"]
    elif fault == "no run":
        del proof["run_id"]
    elif fault == "changed run":
        steps[-1]["guard"]["sweep_rejection"] = dict(proof, run_id="other")
    elif fault == "empty":
        rows.clear()
    elif fault == "duplicate":
        rows.append(dict(rows[0]))
    elif fault == "bad pressure":
        rows[0]["pressure_psi"] = True
    elif fault == "no reason":
        rows[0]["invalid_reason"] = ""
    elif fault == "mixed":
        rows[0]["valid"] = True
    with pytest.raises(ValueError, match="sweep|rejection"):
        contract.check_pickup(steps, calibration=True, printing=True, complete=False)


@pytest.mark.parametrize("reason", [NO_MEASUREMENT, PREFLIGHT])
@pytest.mark.parametrize("fault", ["start", "apply", "missing-proof", "swapped", "wrong-code", "camera", "changed-counts",
                                   "dispense", "profile", "extra-enable", "no-shutdown", "no-phase"])
def test_uncertain_preprint_history_forbids_return(reason, fault):
    steps = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in interrupted_events(reason=reason)]
    failed, cleanup = steps[-5:-3]
    guard = failed["guard"]
    if fault == "start":
        guard["start_attempted"] = True
    elif fault == "apply":
        steps[-1]["guard"]["apply_attempted"] = reason != PREFLIGHT
    elif fault == "missing-proof":
        del guard["start_attempted"]
    elif fault == "swapped":
        other = PREFLIGHT if reason == NO_MEASUREMENT else NO_MEASUREMENT
        failed["reason"] = other
        for row in steps[-5:]:
            row["guard"]["failure"] = other
    elif fault == "wrong-code":
        failed["reason_code"] = "unknown"
    elif fault == "camera":
        guard["camera_stopped"] = reason != PREFLIGHT
    elif fault == "changed-counts":
        guard["calibration"] = dict(guard["calibration"], triggers=100)
    elif fault == "dispense":
        guard["writes"]["DISPENSE"] = 1
    elif fault == "profile":
        cleanup["guard"]["writes"]["DISABLE_PRINT_PROFILE"] += 1
    elif fault == "extra-enable":
        guard["writes"]["REGULATE_PRESSURE_P"] += 1
    elif fault == "no-shutdown":
        del cleanup["guard"]["writes"]["DEREGULATE_PRESSURE_R"]
    elif fault == "no-phase":
        del guard["recovery"]
    with pytest.raises(ValueError):
        contract.check_pickup(steps, calibration=True, printing=True, complete=False)


def _recover_stranded_array(pilot, bench, monkeypatch, receipt, result, expiry, fault):
    """Exercise the real receipt, journal, shell admission and fake wired readback together."""
    original = result["remote_roundtrip"]
    # Other same-session recovery options never extend post-exit admission.
    if fault == "array-stranded":
        invalid = [dict(stage=s, guard=g, **fields) for s, g, fields in interrupted_events(reason=NO_MEASUREMENT)][:5]
        contract.check_pickup(invalid, calibration=True, printing=True, complete=False)
        with pytest.raises(ValueError, match="Missing failed pre-print"):
            contract.check_stranded_array(dict(original, operator_array=dict(original["operator_array"], steps=invalid)))
    session = original["transaction_id"]
    root = pilot.root / "control"
    stopped = control.hil_lookup(root, session)
    # OfflinePrinter remaps the Windows paths to the temporary Pi at the SSH boundary.
    # Use the grant over those remapped paths for the simulated Windows copy.
    parent = receipt.with_name("offline-parent.json")
    parent.write_text(json.dumps(dict(result, motion_grant_sha256=stopped["request_digest"])))
    if fault.startswith("array-stranded-start"):
        # Pin only the temporary owner's receipts and captures in this test.
        for key, value in {"LEGACY_PRINT_IMAGE": contract.PRINT_IMAGE, "PRINT_IMAGE": "f" * 64}.items():
            monkeypatch.setattr(contract, key, value)
            monkeypatch.setitem(pilot.worker, key, value)
        monkeypatch.setattr(firmware, "ARCHIVED_START_RECEIPT", firmware.file_sha256(parent))
        remote_folder = Path(original["report_path"]).parent / "operator-print"
        local_folder = parent.parent / "operator-print"
        local_folder.mkdir(exist_ok=True)
        for folder in (remote_folder, local_folder):
            (folder / "water96.partial").write_bytes(b"")
            (folder / "telemetry.partial").write_bytes(b"offline capture")
        for key, value in {"ARCHIVED_START_SESSION": session, "ARCHIVED_START_REPORT": original["report_sha256"],
                           "ARCHIVED_START_TELEMETRY": firmware.file_sha256(local_folder / "telemetry.partial")}.items():
            monkeypatch.setattr(firmware.hil, key, value)
            monkeypatch.setitem(pilot.worker, key, value)
        with pytest.raises(ValueError, match="Unrecognized Water96 recovery"):
            contract.check_pickup(original["operator_array"]["steps"], complete=False, calibration=True, printing=True)
    before = receipt.read_bytes()
    original_commit = original["stages"][0]["source_commit"]
    windows_commit = "d" * 40
    assert original_commit == pilot.commit and original_commit != windows_commit

    def windows_git(_repo, *args):
        if args == ("rev-parse", "HEAD"):
            return windows_commit
        assert args == ("merge-base", original_commit, windows_commit)
        return original_commit

    local_state = firmware.workflow.collect_local_state

    def windows_provenance(repo, *, head, released_tag):
        assert head == windows_commit
        provenance = pilot.provenance(repo, head=original_commit, released_tag=released_tag)
        return {**provenance, "development": {**provenance["development"], "commit": windows_commit}}

    monkeypatch.setattr(firmware, "_git_text", windows_git)
    monkeypatch.setattr(firmware.workflow, "collect_local_state",
                        lambda repo: {**local_state(repo), "head": windows_commit})
    monkeypatch.setattr(firmware, "collect_local_artifact_provenance", windows_provenance)

    def blob(repo, ref):
        commit, name = ref.split(":", 1)
        if name == pilot.artifact:
            assert commit == original_commit
            return pilot.candidate
        assert (commit, name) in ((original_commit, "tools/lc001_bench.py"),
                                  ("HEAD", "tools/lc001_restore_dfu.py"))
        return (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode()
    monkeypatch.setattr(firmware, "_git_bytes", blob)
    args = ["--action", "restore-released", "--bench-mode", "--recovery-of", str(parent),
            "--workflow-config", contract.PRINT_BINDING]
    local = ["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args]
    execute = ["--pilot-expires-utc", expiry, "--execute", "--attended-confirmation", contract.ARRAY_RECOVERY]
    with monkeypatch.context() as patch:
        patch.setattr(firmware.workflow, "collect_remote_state", lambda **kw: pytest.fail("Unexpected SSH"))
        assert firmware.main([*local, "--dry-run"]) == 0
        assert firmware.main([*local, *execute]) == 1
        assert firmware.main([*local, *execute, "--rack-inspection", "inhibited"]) == 1
        changed = json.loads(parent.read_bytes())
        changed["remote_roundtrip"]["operator_array"]["steps"][-1]["guard"]["writes"]["DISPENSE"] = 1
        other = parent.with_name("modified.json")
        other.write_text(json.dumps(changed))
        assert firmware.main([*local, "--dry-run", "--recovery-of", str(other)]) == 1
        if fault.startswith("array-stranded-start"):
            other.write_bytes(parent.read_bytes() + b" ")
            assert firmware.main([*local, "--dry-run", "--recovery-of", str(other)]) == 1
            (local_folder / "telemetry.partial").write_bytes(b"changed")
            assert firmware.main([*local, "--dry-run"]) == 1
            (local_folder / "telemetry.partial").write_bytes(b"offline capture")
            if fault == "array-stranded-start-trace":
                (remote_folder / "water96.partial").write_bytes(b"dispense")
    if fault == "array-stranded-pending":
        (pilot.root / "store/machines" / pilot.uuid / "metadata/rack-transfer.pending").touch()
    elif fault == "array-stranded-state":
        Path(original["stages"][0]["log_path"]).write_bytes(b"changed")
    elif fault == "array-stranded-disk":
        Path(original["report_path"]).write_bytes(b"changed")
    custody = pilot.worker["bench_control"]

    def bench_control(request, action):
        response = custody(request, action)
        if action == "leave":
            response["result"]["released_state_sha256"] = firmware.file_sha256(pilot.state)
        return response

    def inventory(**kwargs):
        state = pilot.inventory(**kwargs)
        state["firmware_state"]["state_revision"] = json.loads(pilot.state.read_bytes())["state_revision"]
        if fault == "array-stranded-wrong-checkout":
            state["development_worktree"]["head"] = windows_commit
        if fault == "array-stranded-postflight" and state["firmware_state"]["role"] == "released":
            state["firmware_state"]["sha256"] = "0" * 64
        return state

    monkeypatch.setitem(pilot.worker, "bench_control", bench_control)
    monkeypatch.setattr(firmware.workflow, "collect_remote_state", inventory)
    declaration = control.hil_rack_inspection(session, stopped["request_digest"], original["report_sha256"],
                                               str(uuid4()))["confirmation"]
    if fault == "array-stranded-wrong-checkout":
        with monkeypatch.context() as patch:
            patch.setattr(firmware, "run_remote_roundtrip",
                          lambda **kw: pytest.fail("Wrong Pi checkout reached release owner"))
            code, _, refused = pilot.attempt(*args, *execute, "--rack-inspection", declaration)
        assert code != 0 and "not clean/detached" in refused["failure"]
        assert refused["pinned_runner_commit"] == original_commit
        assert refused["preflight_pi"]["development_worktree"]["head"] == windows_commit
        assert control.hil_lookup(root, session) == stopped and receipt.read_bytes() == before
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        with pytest.raises(control.HilMachineBusy, match="clearance"):
            control.hil_require_idle(root)
        return
    if fault == "array-stranded-start-trace":
        code, _, refused = pilot.attempt(*args, *execute, "--rack-inspection", declaration)
        assert code != 0 and "changed Water96 Start evidence" in refused["failure"]
    elif fault == "array-stranded-disk":
        # The in-process SSH fake propagates owner admission errors directly.
        with pytest.raises(RuntimeError, match="Changed interrupted array receipt"):
            pilot.attempt(*args, *execute, "--rack-inspection", declaration)
    else:
        code, _, recovered = pilot.attempt(*args, *execute, "--rack-inspection", declaration)
    prior = control.hil_lookup(root, session)
    assert receipt.read_bytes() == before and prior["report"] == original
    if fault == "array-stranded-postflight":
        assert code != 0 and recovered["status"] == "failed" and "recovery receipt" in recovered["failure"]
        assert pilot.dispatched == [pilot.candidate, pilot.release] and prior["state"] == "reconciled"
        return
    if fault not in ("array-stranded", "array-stranded-start"):
        if fault not in ("array-stranded-disk", "array-stranded-start-trace"):
            reason = "Unverified rack clearance" if fault == "array-stranded-pending" else "candidate state or evidence changed"
            assert code != 0 and reason in recovered["remote_roundtrip"]["failure"]
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        assert prior["state"] == "recovery-required"
        with pytest.raises(control.HilMachineBusy, match="clearance"):
            control.hil_require_idle(root)
        return
    assert code == 0, recovered.get("remote_roundtrip", {}).get("failure", recovered.get("failure", recovered))
    assert recovered["local"]["head"] == windows_commit
    assert recovered["pinned_runner_commit"] == pilot.last_request["expected_commit"] == original_commit
    assert recovered["preflight_pi"]["development_worktree"]["head"] == original_commit
    restored = recovered["remote_roundtrip"]
    for field, value in (("valid", False), ("production_ready", False), ("role", "development"), ("state_revision", 0)):
        changed = dict(recovered["postflight_pi"]["firmware_state"], **{field: value})
        assert not firmware.inspected_release_verified(pilot.last_request, original, restored, {"firmware_state": changed})
    assert not firmware.inspected_release_verified(pilot.last_request, original, dict(restored, bench_exit={}),
                                                   recovered["postflight_pi"])
    assert restored["rack_inspection"]["session"] == session
    assert restored["stages"][0]["safe_validation"]["result_count"] == 30
    assert restored["final_firmware_role"] == "released" and restored["final_evidence_verified"]
    assert prior["state"] == "reconciled" and prior["report"]["status"] == "failed"
    assert bench[0][-1] == "leave" and pilot.dispatched == [pilot.candidate, pilot.release]
    control.hil_require_idle(root)
    pilot.dispatch(request=pilot.last_request)
    assert pilot.dispatched == [pilot.candidate, pilot.release]


@pytest.mark.parametrize("fault", [None, "store", "geometry", "fixture", "app", "recovery",
                                   "pickup", "pickup-refused", "pickup-crash", "pickup-revoked", "pickup-expired",
                                   "pickup-recovery", "pickup-pending", "calibration", "calibration-recovery",
                                   "calibration-no-park", "calibration-no-measurement",
                                   "array", "array-passive", "array-recovery", "array-incomplete", "array-bad-replay",
                                   "array-interrupted", "array-no-measurement", "array-preflight", "array-start-refused",
                                   "array-uncertain",
                                   "array-secondary", "array-stranded", "array-stranded-pending",
                                   "array-stranded-state", "array-stranded-disk", "array-stranded-postflight",
                                   "array-stranded-wrong-checkout", "array-stranded-start", "array-stranded-start-trace"])
def test_print_session_owns_candidate_app_and_release(pilot, bench, print_candidate, monkeypatch, capsys, fault):
    session = print_candidate[print_candidate.index("--attended-print-id") + 1]
    array = (fault or "").startswith("array")
    recoverable = {"array-interrupted": contract.IMAGER_TIMEOUT, "array-no-measurement": NO_MEASUREMENT,
                   "array-preflight": PREFLIGHT, "array-start-refused": contract.START_REFUSED}
    stranded = (fault or "").startswith("array-stranded")
    calibration = array or (fault or "").startswith("calibration")
    pickup = calibration or (fault or "").startswith("pickup")
    action = "attended-" + (fault.split("-")[0] if pickup else "print")
    fixture = action.removeprefix("attended-") + "-fixture"
    if pickup:
        print_candidate = pickup_args(print_candidate, action)
        if fault == "pickup-pending":
            (pilot.root / "store/machines" / pilot.uuid / "metadata/rack-transfer.pending").touch()
    for key, value in {
        "PRINT_BINDING": str(pilot.config), "PRINT_CHECKOUT": str(pilot.dev),
        "PRINT_PYTHON": sys.executable, "LC001_UART": str(pilot.port),
    }.items():
        monkeypatch.setitem(pilot.worker, key, value)
    if fault != "store":
        monkeypatch.setattr(printing, "PRINT_STORE", pilot.payload["development_store_id"])
    def geometry(root):
        if fault == "geometry":
            raise ValueError("geometry changed")
        return {}
    monkeypatch.setattr(printing, "geometry", geometry)
    monkeypatch.setattr(printing, "desktop_environment", lambda: {})
    monkeypatch.setattr(service_motion.hil, "hil_clock", control.hil_clock)
    monkeypatch.setattr(service_motion.hil, "hil_boot_id", control.hil_boot_id)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    gates = []
    def gate(db, session, run, stage):
        gates.append(stage)
        service_motion.open_gate(db, session, run, stage, 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?", (session, stage)).fetchone()
        decline = "print-recovery" if (fault or "").endswith("recovery") else "print-fixture" if fault == "fixture" else None
        service_motion.answer_gate(db, session, run, stage, nonce, stage != decline)
        return service_motion.gate_receipt(db, session, stage)
    monkeypatch.setattr(service_motion, "wait_for_operator", gate)
    def app(owner, request, config, state, folder):
        assert state.role == "development" and state.payload["flash_transaction_id"] == owner.id == session
        assert gates == [fixture] and folder.is_dir() and pilot.dispatched == [pilot.candidate]
        with pytest.raises(control.HilMachineBusy), control.hil_machine_lock(pilot.root / "control", shared=True):
            pytest.fail("second writer entered")
        if fault == "app":
            (folder / "app.log").write_text("Rack Load blocked (slot 1). Partial printer update.\n")
            raise ValueError("app crashed")
        mode = request.get("array_diagnostics")
        if fault in ("array", "array-passive"):
            rows = [
                dict(kind="start", version=1, seq=0, t_ns=100, session=session, array_diagnostics=mode),
                dict(kind="stage", stage="held", seq=1, t_ns=101),
                dict(kind="end", dropped=0, seq=2, t_ns=102),
            ]
            (folder / "telemetry.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        if fault == "calibration":
            (folder / "telemetry.jsonl").write_bytes(b'{"kind":"start"')
        if pickup:
            child = os.getpid()
            printing.register(owner.conn, session, "token", child, pilot.config, request["action"], mode)
            with monkeypatch.context() as patch:
                patch.setattr(os, "getppid", lambda: child)
                with pytest.raises(control.HilMachineBusy):
                    printing.claim(owner.conn, session, "token", child, child, pilot.config, "attended-print")
                if calibration:
                    with pytest.raises(control.HilMachineBusy):
                        printing.claim(owner.conn, session, "token", child, child, pilot.config, "attended-pickup")
                if array:
                    with pytest.raises(control.HilMachineBusy):
                        printing.claim(owner.conn, session, "token", child, child, pilot.config, "attended-calibration")
                    changed = "passive" if mode == "checkpoints" else "checkpoints"
                    with pytest.raises(control.HilMachineBusy):
                        printing.claim(owner.conn, session, "token", child, child, pilot.config, action, changed)
                printing.claim(owner.conn, session, "token", child, child, pilot.config, action, mode)
                events = pickup_events(calibration, array)
                if (fault or "").startswith("array-stranded-start"):
                    events = list(events)[:5]
                    reason = ("Unexpected dialog Print Array Unavailable. Complete fault recovery and homing, "
                              "then wait for an idle machine and a confirmed empty queue.")
                    guard = dict(events[-1][1], failure="Water96 pickup stopped: " + reason)
                    loaded = dict(state="not_started", completed_well_count=0, target_well_count=96,
                                  remaining_droplets=960, target_droplets=960)
                    observed = dict(array_state="idle", command_depth=0, watermark_uncertain=False, loaded_array=loaded)
                    events.append(("failed", guard, dict(reason=reason, observed=observed)))
                elif fault in recoverable or fault == "array-secondary" or stranded:
                    events = interrupted_events(legacy=stranded, reason=recoverable.get(fault, contract.IMAGER_TIMEOUT))
                for stage, guard, fields in events:
                    if stage == "returned" and fault in ("pickup-expired", "pickup-revoked"):
                        if fault == "pickup-expired":
                            patch.setattr(control, "hil_clock", lambda: owner.expires - owner.reserve)
                        else:
                            control.hil_request_close(pilot.root / "control", session)
                        with pytest.raises(control.HilMachineBusy, match="expired"):
                            printing.record_pickup(owner.conn, session, stage, guard, **fields)
                        printing.record_pickup(owner.conn, session, "failed", guard, reason=fault)
                        raise ValueError(fault)
                    if stage == "calibrated" and fault == "calibration-no-measurement":
                        fields["simulated"] = True
                    if stage == "printed" and fault == "array-incomplete":
                        fields["credits"] = 95
                    if stage == "failed" and fault == "array-interrupted":
                        fields["imager"] = dict(attempts=[dict(
                            request_id="req-42", generation=6, attempt_index=2, reason="edge_timeout",
                            ack_seen_ns=None, ack_consumed_ns=None, calibration_phase="pressure_sweep_characterization")])
                    printing.record_pickup(owner.conn, session, stage, guard, calibration=calibration, printing=array, **fields)
                    if stage == "calibrated" and fault == "array-uncertain":
                        reason = "Transport lost during first well"
                        guard.update(start_attempted=True, failure=reason)
                        guard["writes"].update(DISPENSE=1, ABSOLUTE_XY=1, REGULATE_PRESSURE_P=2,
                                               REGULATE_PRESSURE_R=2, ENABLE_PRINT_PROFILE=2, CLOSE_GRIPPER=2)
                        printing.record_pickup(owner.conn, session, "failed", guard, reason=reason)
                        with pytest.raises(ValueError, match="Unrecognized Water96 recovery"):
                            printing.record_pickup(owner.conn, session, "cleanup_verified", guard,
                                                   calibration=True, printing=True)
                        raise ValueError(reason)
                    if stage == "failed" and stranded:
                        control.hil_request_close(pilot.root / "control", session)
                        raise ValueError("App session revoked or time reserved for recovery")
                    if stage == "cleanup_verified" and fault == "array-secondary":
                        printing.record_pickup(owner.conn, session, "cleanup_failed", guard, reason="Grip uncertain")
                        raise ValueError("Grip uncertain")
                    if stage == "parked" and fault in recoverable:
                        control._require_rack_clear(owner.conn)
                        raise ValueError(recoverable[fault])
                    if stage in ("printed", "returned") and calibration:
                        with pytest.raises(control.HilMachineBusy, match="clearance"):
                            control._require_rack_clear(owner.conn)
                        if fault == "calibration-no-park":
                            raise ValueError("Park failed")
                    if stage == "pickup_requested":
                        with pytest.raises(control.HilMachineBusy, match="clearance"):
                            control._require_rack_clear(owner.conn)
                        if fault == "pickup-refused":
                            printing.record_pickup(owner.conn, session, "refused", guard, reason="Partial frame")
                            raise ValueError("Refused before motion")
                    if stage == "held" and fault == "pickup-crash":
                        raise ValueError("app crashed after pickup")
        if array:
            result = array_result()
            if fault == "array-bad-replay":
                result["water96"]["trace_sha256"] = "d" * 64
            return result
        return {"status": "passed", "experiment": "Water96"} if calibration else {"status": "passed"}
    monkeypatch.setattr(printing, "launch", app)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    key, grant = contract.ATTENDED_FIXTURES[action]
    if fault == "array-passive":
        print_candidate += ["--array-diagnostics", "passive"]
    code, receipt, result = pilot.attempt(*print_candidate, "--attended-confirmation", grant,
        "--execute", "--pilot-expires-utc", expiry)
    remote = result["remote_roundtrip"]
    assert (code == 0) == (fault in (None, "pickup", "calibration", "array", "array-passive")), remote.get("failure", result)
    if fault in ("array", "array-passive"):
        mode = "passive" if fault == "array-passive" else "checkpoints"
        assert result["array_diagnostics"] == remote["operator_array"]["array_diagnostics"] == mode
        assert remote["performance"]["array_diagnostics"] == mode
        assert remote["performance"]["coverage"] == "complete"
        assert remote["operator_array"]["mcu_boot_count"] > 0
        assert remote["performance"]["mcu"]["issues"] == ["missing_export"]
        grant = pilot.worker["session_grant"]
        assert grant(pilot.last_request)["request"]["array_diagnostics"] == mode
        previous = dict(pilot.last_request)
        del previous["array_diagnostics"]
        with pytest.raises(ValueError, match="diagnostic mode"):
            grant(previous)
        with pytest.raises(ValueError, match="diagnostic mode"):
            grant(previous, replay_array=True)
        with pytest.raises(ValueError, match="diagnostic mode"):
            grant(dict(previous, array_diagnostics="reset"))
        monkeypatch.setitem(pilot.worker, "LEGACY_PRINT_IMAGE", previous["development_artifact_sha256"])
        assert grant(previous, replay_array=True)["request"] == previous
        with pytest.raises(ValueError, match="diagnostic mode"):
            grant(previous)
    if fault in ("app", "calibration"):
        assert remote["performance"]["coverage"] == "unavailable"
    if fault == "pickup-pending":
        assert "rack clearance" in remote["failure"] and not gates and not pilot.dispatched
        return
    if fault in {"geometry", "store"}:
        assert ("geometry changed" if fault == "geometry" else "print store differs") in remote["failure"]
        assert not pilot.dispatched and not gates
        return
    if pickup:
        assert "operator_print" not in remote
        trial = remote[action.replace("attended-", "operator_")]
        with pytest.raises(ValueError, match="grant"):
            pilot.worker["session_grant"]({**pilot.last_request, "attended_confirmation": contract.ATTENDED_PRINT})
        with pytest.raises(ValueError, match="session grant"):
            pilot.worker["session_grant"]({**pilot.last_request, key: str(uuid4())})
        if stranded or fault in ("pickup-crash", "pickup-expired", "pickup-revoked", "calibration-no-park",
                                  "calibration-no-measurement", "array-incomplete", "array-secondary", "array-uncertain"):
            assert gates == [fixture] and "leave" not in bench[0] and pilot.dispatched == [pilot.candidate]
            expected = {"pickup-crash": "held", "calibration-no-park": "returned", "array-secondary": "cleanup_failed",
                        "calibration-no-measurement": "held", "array-incomplete": "calibrated"}.get(fault, "failed")
            assert trial["steps"][-1]["stage"] == expected and "rack" in remote["failure"].lower()
            assert control.hil_lookup(pilot.root / "control", session)["state"] == "recovery-required"
            with pytest.raises(control.HilMachineBusy, match="clearance"):
                control.hil_require_idle(pilot.root / "control")
            if fault == "array-uncertain":
                assert trial["status"] == "failed" and "water96" not in trial
                assert trial["steps"][-1]["guard"]["writes"]["DISPENSE"] == 1
                assert "credits" not in trial["steps"][-1]
                diagnostic = trial["diagnostic"]
                assert diagnostic["primary_failure"] == "Transport lost during first well"
                assert diagnostic["operation"] == "array" and diagnostic["last_proven_step"] == "calibrated"
                assert diagnostic["rack_hold"] == "unresolved" and diagnostic["cleanup"] == "unverified"
            if fault == "array-secondary":
                diagnostic = trial["diagnostic"]
                assert diagnostic["primary_failure"] == contract.IMAGER_TIMEOUT
                assert diagnostic["rack_hold"] == "unresolved" and diagnostic["cleanup"] == "failed"
                assert diagnostic["cleanup_failure"] == "Grip uncertain"
            if stranded:
                _recover_stranded_array(pilot, bench, monkeypatch, receipt, result, expiry, fault)
            return
        if fault in recoverable:
            assert trial["status"] == remote["status"] == "failed"
            assert trial["error"] == recoverable[fault] and "water96" not in trial
            calibrated = fault in ("array-preflight", "array-start-refused")
            expected = contract.PREFLIGHT_STEPS if calibrated else contract.INTERRUPTED_STEPS
            assert [row["stage"] for row in trial["steps"]] == expected
            diagnostic = trial["diagnostic"]
            assert diagnostic["primary_failure"] == recoverable[fault]
            assert diagnostic["operation"] == ("array" if calibrated else "calibration")
            if fault == "array-start-refused":
                assert diagnostic["start_blocker"] == "machine_busy"
                assert "Start Array blocked by machine_busy" in capsys.readouterr().out
            assert diagnostic["last_proven_step"] == diagnostic["cleanup"] == "parked"
            assert diagnostic["rack_hold"] == "cleared"
            if fault == "array-interrupted":
                assert diagnostic["last_imager_attempt"] == trial["steps"][4]["imager"]["attempts"][-1]
                output = capsys.readouterr().out
                assert "req-42" in output and "edge_timeout" in output and "pressure_sweep_characterization" in output
        elif fault == "pickup-refused":
            assert trial["steps"][-1]["reason"] == "Partial frame" and trial["status"] == "failed"
        elif fault == "array-bad-replay":
            assert "replay differs" in trial["error"] and trial["status"] == "failed"
        elif array:
            contract.check_array_receipt(trial)
        else:
            contract.check_pickup(trial["steps"], calibration=calibration)
    assert gates == [fixture, "print-recovery"]
    if fault == "app":
        assert remote["operator_print"]["error"] == "app crashed"
        assert "Partial printer update" in remote["operator_print"]["observation"]["last_rack_refusal"]
        output = capsys.readouterr().out
        assert "Load Water96" in output and "Partial printer update" in output
        assert "app crashed" in output and "Final firmware role: released" in output
    if (fault or "").endswith("recovery"):
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        assert control.hil_lookup(pilot.root / "control", session)["state"] == "recovery-required"
    else:
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][-1]["safe_validation"]["result_count"] == 30
    if fault is None:
        for change in (dict(expected_commit="f" * 40), dict(development_artifact_sha256="a" * 64),
                       dict(released_artifact_sha256="a" * 64), dict(released_tag_commit="f" * 40),
                       dict(attended_confirmation=""), dict(workflow_config="unbound")):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"]({**pilot.last_request, **change})
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    if (fault or "").endswith("recovery"):
        monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
        def blob(repo, ref):
            name = ref.split(":", 1)[1]
            return pilot.candidate if name == pilot.artifact else (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode()
        monkeypatch.setattr(firmware, "_git_bytes", blob)
        args = ["--action", "restore-released", "--bench-mode", "--recovery-of", str(receipt),
                "--pilot-expires-utc", expiry, "--execute"]
        assert firmware.main(["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args,
                              "--attended-confirmation", contract.RECOVER_2019]) == 1
        assert pilot.dispatched == [pilot.candidate]
        if calibration:
            assert firmware.main(["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args,
                                  "--attended-confirmation", contract.PICKUP_RECOVERY]) == 1
        if array:
            assert firmware.main(["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args,
                                  "--attended-confirmation", contract.CALIBRATION_RECOVERY]) == 1
        clearance = {"attended-print": contract.PRINT_RECOVERY, "attended-pickup": contract.PICKUP_RECOVERY,
                     "attended-calibration": contract.CALIBRATION_RECOVERY, "attended-array": contract.ARRAY_RECOVERY}[action]
        code, _, restored = pilot.attempt(*args, "--attended-confirmation", clearance)
        assert code == 0, restored.get("remote_roundtrip", {}).get("failure", restored)
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert restored["remote_roundtrip"]["final_evidence_verified"]


@pytest.mark.parametrize("change", ["early", "late", "DISPENSE", "DISPENSE_PRINT", "OPEN_GRIPPER", "START_READ_CAMERA",
                                    "ABSOLUTE_PRESSURE_P", "REGULATE_PRESSURE_R", "PAUSE", "RESUME", "profile",
                                    "version", "pause-before", "pause-early", "pause-after", "checkpoint", "trace",
                                    "file", "head", "well", "count", "no-travel", "return-no-travel",
                                    "return-no-open", "return-no-close"])
def test_array_rejects_unexpected_commands_and_unmatched_replay(change):
    result = array_result()
    result["steps"] = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in pickup_events(True, True)]
    contract.check_array_receipt(result)
    with pytest.raises(ValueError, match="pickup"):
        contract.check_pickup(result["steps"], calibration=True)
    stages = {row["stage"]: row for row in result["steps"]}
    replay = result["water96"]
    if change == "early":
        stages["calibrated"]["guard"]["writes"]["DISPENSE"] = 1
    elif change == "late":
        stages["returned"]["guard"]["writes"]["DISPENSE"] += 1
    elif change == "profile":
        stages["printed"]["guard"]["writes"]["DISABLE_PRINT_PROFILE"] -= 1
    elif change == "count":
        stages["printed"]["total_droplets"] = 865
    elif change == "version":
        replay["check"] = "water96-credits-v1"
    elif change.startswith("pause-"):
        credits = {"pause-before": 0, "pause-early": 47, "pause-after": 96}[change]
        stages["printed"]["paused_credits"] = replay["paused_credits"] = credits
    elif change == "checkpoint":
        replay["paused_credits"] += 1
    elif change == "trace":
        replay["trace_sha256"] = "f" * 64
    elif change == "file":
        replay["sha256"]["execution_plan.json"] = "f" * 64
    elif change == "head":
        replay["head"] = "swapped"
    elif change == "well":
        replay["droplets"]["A1"] -= 1
    elif change == "no-travel":
        for stage in ("printed", "returned", "parked", "complete"):
            del stages[stage]["guard"]["writes"]["ABSOLUTE_XY"]
    elif change.startswith("return-no-"):
        key = {"return-no-travel": "ABSOLUTE_X", "return-no-open": "OPEN_GRIPPER",
               "return-no-close": "CLOSE_GRIPPER"}[change]
        delta = stages["returned"]["guard"]["writes"][key] - stages["printed"]["guard"]["writes"][key]
        for stage in ("returned", "parked", "complete"):
            stages[stage]["guard"]["writes"][key] -= delta
    else:
        for stage in ("printed", "returned", "parked", "complete"):
            writes = stages[stage]["guard"]["writes"]
            writes[change] = writes.get(change, 0) + 1
    with pytest.raises(ValueError, match="Water96|command|withdrawal"):
        contract.check_array_receipt(result)


@pytest.mark.parametrize("change", ["volume", "trigger", "extra-drop", "unfinished", "image", "early-trigger", "wrong-park",
                                     "missing-stop", "profile", "pressure", "late-pressure", "invalid-counter",
                                     "late-camera", "open-at-imager", "relative-xy", "park-gripper", "no-park",
                                     "rehome", "dispense", "after-park"])
def test_calibration_rejects_changed_or_unconfirmed_evidence(change):
    steps = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in pickup_events(True)]
    with pytest.raises(ValueError, match="pickup"):
        contract.check_pickup(steps)
    rows = {row["stage"]: row for row in steps}
    measured = rows["calibrated"]
    capture = measured["guard"]["calibration"]
    writes = rows["parked"]["guard"]["writes"]
    if change == "volume":
        rows["prepared"]["volume_ul"] = 20
    elif change == "trigger":
        capture["triggers"] = 0
    elif change == "extra-drop":
        capture["droplets"] = capture["triggers"] + 1
    elif change == "unfinished":
        capture["finished"] = False
    elif change == "image":
        del measured["image_sha256"]
    elif change == "early-trigger":
        rows["held"]["guard"]["calibration"]["triggers"] = 1
    elif change in ("missing-stop", "profile", "pressure"):
        key = {"missing-stop": "START_READ_CAMERA", "profile": "ENABLE_PRINT_PROFILE", "pressure": "REGULATE_PRESSURE_P"}[change]
        for stage in ("calibrated", "returned", "parked", "complete"):
            rows[stage]["guard"]["writes"][key] += 1
    elif change == "invalid-counter":
        rows["parked"]["guard"]["calibration"]["finished"] = 1
    elif change == "late-camera":
        rows["returned"]["guard"]["writes"]["SET_IMAGE_DROPLETS"] += 1
    elif change == "late-pressure":
        for stage in ("returned", "parked", "complete"):
            rows[stage]["guard"]["writes"]["ABSOLUTE_PRESSURE_R"] = 1
    elif change in ("open-at-imager", "relative-xy"):
        key = "OPEN_GRIPPER" if change == "open-at-imager" else "RELATIVE_XY"
        for stage in ("calibrated", "returned", "parked", "complete"):
            counts = rows[stage]["guard"]["writes"]
            counts[key] = counts.get(key, 0) + 1
    elif change == "park-gripper":
        writes["CLOSE_GRIPPER"] += 1
    elif change == "no-park":
        writes["ABSOLUTE_X"] -= 1
    elif change == "wrong-park":
        rows["parked"]["reported_xyz"]["Y"] += 2
    elif change == "rehome":
        writes["HOME_Z"] += 1
    elif change == "dispense":
        measured["guard"]["writes"]["DISPENSE"] = 1
    else:
        rows["complete"]["guard"]["writes"]["ABSOLUTE_X"] += 1
    with pytest.raises(ValueError):
        contract.check_pickup(steps, calibration=True)


@pytest.mark.parametrize("change", ["wrong-head", "missing-held", "early-unload", "short-write", "no-goodbye",
                                     "DISPENSE", "DISPENSE_PRINT", "DISPENSE_REFUEL"])
def test_pickup_only_requires_return_and_guarded_writes(change):
    steps = [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in pickup_events()]
    guard = steps[-1]["guard"]
    if change == "wrong-head":
        steps[-2]["head_id"] = "replaced"
    elif change == "missing-held":
        steps.pop(3)
    elif change == "early-unload":
        steps[3]["guard"]["settled"].append("unload")
    elif change == "short-write":
        guard["failure"] = "partial"
    elif change == "no-goodbye":
        del guard["writes"]["GOODBYE"]
    else:
        guard["writes"][change] = 1
    with pytest.raises(ValueError, match="[Pp]ickup"):
        contract.check_pickup(steps)


@pytest.mark.parametrize("fault", ["pid", "parent", "auth", "token", "closed", "expires", "boot", "revoked", None])
def test_one_app_pid_and_live_session_required(tmp_path, monkeypatch, fault):
    session = str(uuid4())
    auth = tmp_path / "auth.json"
    auth.write_bytes(b"bound authorization")
    monkeypatch.setattr(control, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(control, "hil_clock", lambda: 100)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(id TEXT,state TEXT,close_requested INT,boot TEXT,expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (session, "closing" if fault == "closed" else "open",
                   fault == "revoked", "previous" if fault == "boot" else "boot", 700 if fault == "expires" else 800))
        printing.register(db, session, "private", 15, auth)
        if fault == "auth":
            auth.write_bytes(b"replaced")
        args = (db, session, "copied" if fault == "token" else "private", 99 if fault == "pid" else 15,
                1 if fault == "parent" else os.getpid(), auth)
        if fault is None:
            printing.claim(*args)
        with pytest.raises(control.HilMachineBusy):
            printing.claim(*args)
        assert db.execute("SELECT claimed FROM operator_print_apps").fetchone() == (int(fault is None),)


def test_regular_login_cannot_use_print_environment_to_open_the_app(monkeypatch):
    import App
    monkeypatch.setenv(printing.SESSION_ENV, str(uuid4()))
    monkeypatch.setattr(App, "run_application", lambda: pytest.fail("unauthorized window"))
    assert App.main() == App.EXIT_RECOVERY_REQUIRED


@pytest.mark.parametrize("fault", [None, "writer", "collision"])
def test_telemetry_quit_runs_once(tmp_path, monkeypatch, qapp, capsys, fault):
    from PySide6.QtCore import QObject, Signal
    from tools.qualification.hil import water96_design

    class App(QObject):
        aboutToQuit = Signal()

    def stop():
        return False

    app = App()
    machine = SimpleNamespace(reader=None)
    components = SimpleNamespace(machine=machine, controller=SimpleNamespace(machine=machine), view=None)
    monkeypatch.setattr(water96_design, "install_water96", lambda view: None)
    stop.trace_path = tmp_path / "water96.jsonl"
    stop.telemetry_session = str(uuid4())
    printing.watch_app_session(app, components, stop)
    final = tmp_path / "telemetry.jsonl"
    partial = final.with_suffix(".partial")
    recorder = machine._telemetry_capture
    if fault == "collision":
        final.write_bytes(b"existing evidence")
    assert recorder.record("sample", {"value": float("nan") if fault == "writer" else 1})
    drain = recorder.close
    closes = 0

    def close():
        nonlocal closes
        closes += 1
        if closes == 1:
            app.aboutToQuit.emit()
        return drain()

    monkeypatch.setattr(recorder, "close", close)
    app.aboutToQuit.emit()
    app.aboutToQuit.emit()
    assert stop.trace_path.is_file()
    if fault == "writer":
        assert recorder.error and partial.is_file() and not final.exists()
    elif fault == "collision":
        assert final.read_bytes() == b"existing evidence" and partial.is_file()
    else:
        rows = [json.loads(line) for line in final.read_bytes().splitlines()]
        assert [r["kind"] for r in rows] == ["start", "sample", "end"]
        assert rows[-1]["dropped"] == 0 and not partial.exists()
    assert capsys.readouterr().out.count("Water96 telemetry incomplete") == (1 if fault else 0)
    assert closes == 1


@pytest.mark.parametrize("fault", [None, "stale", "incomplete", "changed", "close-error", "pickup", "pickup-final-fault",
                                   "pickup-close", "pickup-owner", "pickup-boot", "pickup-state", "pickup-missing", "pickup-busy",
                                   "calibration", "calibration-image", "calibration-plan", "calibration-close",
                                   "array-interruption"])
def test_launch_through_development_bootstrap_consumes_registered_child(tmp_path, monkeypatch, qapp, fault, capsys):
    from PySide6.QtCore import QObject, QTimer, Signal
    from tools import firmware_state
    from tools.qualification.hil import pass_capture, water96_design, water96_replay
    from tools.virtual_workflows import array_status
    from test_machine_data_development import _prepare
    _, root, store = _prepare(tmp_path)
    (root / "development_runtime/experiments").mkdir(parents=True)
    folder = tmp_path / "session-files"
    folder.mkdir()
    session, commit = str(uuid4()), "b" * 40
    payload = dict(machine_id="LC-001", flash_transaction_id=session, role="development", source_commit=commit,
                   artifact_sha256=contract.PRINT_IMAGE, safe_evidence_sha256="e" * 64)
    path = tmp_path / "firmware.json"
    path.write_text(json.dumps(payload))
    state = firmware_state.FirmwareState(path, printing.digest(path), payload)
    monkeypatch.setattr(printing, "CHECKOUT", launcher.REPO_ROOT)
    monkeypatch.setattr(printing, "PRINT_STORE", store.store_id)
    monkeypatch.setattr(printing, "geometry", lambda root: {"Locations.json": "fixture"})
    monkeypatch.setattr(printing, "desktop_environment", lambda: {"QT_QPA_PLATFORM": "offscreen"})
    experiment = dict(planned_wells=96, experiment="Water96", plan_id="p", sha256={"progress.json": "first"})
    monkeypatch.setattr(printing, "completed_experiment", lambda *args: experiment)
    monkeypatch.setattr(printing, "stop_group", lambda child: observed.append("group exited"))
    trace = folder / "water96.jsonl"
    if fault == "pickup":
        (folder / "telemetry.jsonl").write_bytes(b"preexisting")
    if fault == "calibration-close":
        from tools.qualification.hil import telemetry_capture
        attach_recorder = telemetry_capture.attach_telemetry

        def late_failure(*args, **kwargs):
            recorder = attach_recorder(*args, **kwargs)
            drain = recorder.close

            def close():
                drain()
                raise OSError("late close failure")

            recorder.close = close
            return recorder

        monkeypatch.setattr(telemetry_capture, "attach_telemetry", late_failure)
    if fault == "stale":
        trace.write_bytes(b"existing")

    class App(QObject):
        aboutToQuit = Signal()

    def attach(controller, path):
        assert controller is components.controller and path.parent == folder
        observed.append("attached")

        def close():
            # An end row can be readable even when the last flush or close failed.
            path.write_bytes(b'{"kind":"end"}\n')
            observed.append("closed")

        return SimpleNamespace(close=close, error="OSError" if fault == "close-error" else None)

    def replay(path, directory):
        assert observed == ["admitted", "installed", "attached", "sampled", "closed", "group exited"]
        assert path == trace and path.is_file() and directory == root / "development_runtime/experiments/Water96"
        if fault == "incomplete":
            raise ValueError("incomplete trace")
        return dict(experiment, status="passed", credits=96,
                    sha256={"progress.json": "later"} if fault == "changed" else experiment["sha256"])

    def install(view):
        assert view is components.view
        observed.append("installed")
        return SimpleNamespace(text=lambda: "Load Water96")

    def snapshot(context):
        assert context is components
        observed.append("sampled")
        return {"connected": True}

    components = SimpleNamespace(controller=object(), view=object())
    interruption = fault == "array-interruption"
    calibration_run = interruption or (fault or "").startswith("calibration")
    pickup = calibration_run or (fault or "").startswith("pickup")
    revoke = fault == "calibration-close" or ((fault or "").startswith("pickup") and fault not in ("pickup", "pickup-final-fault"))
    if pickup:
        def start(app, context, setup, must_stop, record, *, calibration, printing=False):
            assert calibration == calibration_run
            assert printing == interruption
            assert observed == ["admitted", "restricted", "installed"] + (["attached"] if interruption else [])
            assert context is components and setup.text() == "Load Water96" and not must_stop()
            for stage, guard, fields in (interrupted_events() if interruption else pickup_events(calibration)):
                components.machine.pickup_evidence = lambda: guard
                record(stage, **fields)
                if revoke and stage == ("held" if calibration else "pickup_requested"):
                    return
                if stage == "calibrated":
                    directory = root / "development_runtime/experiments/Calibration"
                    directory.mkdir()
                    (directory / "execution_plan.json").touch()
                    (folder / "droplet.png").write_bytes(b"changed" if fault == "calibration-image" else b"imager frame")
            if fault == "pickup-final-fault":
                guard["failure"] = "shutdown fault"
            observed.append("returned")

        def restrict(stop, *, calibration, printing=False):
            assert calibration == calibration_run and printing == interruption
            components.machine.dispatch_stopped = stop
            observed.append("restricted")

        def verify(directory, plan_id, head_id, volume_ul):
            assert observed[-1] == "group exited" and directory.name == "Calibration"
            assert (plan_id, head_id, volume_ul) == ("Water96", "Water", 200.0)
            return dict(saved_calibration(), drops_per_well=11) if fault == "calibration-plan" else saved_calibration()

        attempts = [dict(request_id="req", generation=9, attempt_index=1, reason="acknowledged",
                         trigger_high_ns=100, ack_seen_ns=110, ack_consumed_ns=111)]
        if interruption:
            attempts.append(dict(request_id="next", generation=10, attempt_index=1, reason="edge_timeout",
                                 trigger_high_ns=200, ack_seen_ns=None, ack_consumed_ns=None))
        components.machine = SimpleNamespace(restrict_to_pickup=restrict,
                                             pickup_imager_diagnostic=lambda: {"attempts": attempts})
        monkeypatch.setitem(sys.modules, "tools.qualification.hil.water96_pickup", SimpleNamespace(install_pickup=start))
        monkeypatch.setitem(sys.modules, "tools.qualification.hil.water96_calibration", SimpleNamespace(verify_saved=verify))
    monkeypatch.setattr(water96_design, "install_water96", install)
    monkeypatch.setattr(array_status, "snapshot", snapshot)
    monkeypatch.setattr(pass_capture, "attach_capture", attach)
    monkeypatch.setattr(water96_replay, "replay_water96", replay)
    monkeypatch.setattr(control, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(control, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(control, "hil_clock", lambda: 100.0)
    monkeypatch.setitem(sys.modules, "pwd", SimpleNamespace(getpwnam=lambda _: SimpleNamespace(pw_uid=1000)))
    monkeypatch.setitem(sys.modules, "grp", SimpleNamespace(getgrnam=lambda _: SimpleNamespace(gr_gid=1001)))
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getegid", lambda: 1001, raising=False)
    monkeypatch.setattr(printing.ctypes, "CDLL", lambda *a, **kw: SimpleNamespace(prctl=lambda *args: 0))
    monkeypatch.setattr(printing, "signal", SimpleNamespace(SIGUSR1=10, signal=lambda *args: None))
    monkeypatch.setattr(printing.subprocess, "check_output", lambda args, **kw: commit if "rev-parse" in args else b"")
    parent, child_pid = os.getpid(), 347
    observed = []
    class Child:
        pid = child_pid
        returncode = None
        def __init__(self, command, **kwargs):
            self.command = command
            self.env = kwargs["env"]
            assert kwargs["start_new_session"] and "--no-new-privs" in command
            class Pipe(io.BytesIO):
                def close(self):
                    pass
            self.stdin = Pipe()
        def poll(self):
            self.stdin.seek(0)
            with monkeypatch.context() as child:
                child.setattr(sys, "stdin", SimpleNamespace(buffer=self.stdin))
                child.setattr(os, "environ", self.env)
                child.setattr(os, "getpid", lambda: child_pid)
                child.setattr(os, "getppid", lambda: parent)
                def enter_app(python, args, env):
                    assert args[-1] == str(launcher.UI_ROOT / "App.py")
                    assert env["LABCRAFT_MACHINE_DATA_ROOT"] == str(root)
                    child.setattr(os, "environ", env)
                    admitted = printing.admit_app(launcher.REPO_ROOT)
                    assert admitted() is False
                    observed.append("admitted")
                    app = App()
                    printing.watch_app_session(app, components, admitted)
                    timer = app.findChild(QTimer)
                    assert timer.isActive()
                    timer.timeout.emit()
                    timer.timeout.emit()  # No second sample in a single event turn.
                    if revoke:
                        # A gripper prompt could resume before the owner polls and signals this child.
                        stopped = components.machine.dispatch_stopped
                        assert not stopped()
                        if fault in ("pickup-close", "calibration-close"):
                            if calibration_run:
                                from concurrent.futures import ThreadPoolExecutor
                                with ThreadPoolExecutor(max_workers=1) as camera:
                                    assert not camera.submit(stopped).result()
                                    assert control.hil_request_close(tmp_path, session)["close_requested"]
                                    assert camera.submit(stopped).result()
                            else:
                                assert control.hil_request_close(tmp_path, session)["close_requested"]
                        elif fault == "pickup-busy":
                            db.execute("BEGIN EXCLUSIVE")
                        else:
                            with db:
                                db.execute({
                                    "pickup-owner": "UPDATE operator_print_apps SET owner=1",
                                    "pickup-boot": "UPDATE sessions SET boot='other'",
                                    "pickup-state": "UPDATE sessions SET state='closing'",
                                    "pickup-missing": "DELETE FROM operator_pickup_v1",
                                }[fault])
                        assert stopped()
                        db.rollback()
                        assert stopped() and admitted()
                    app.aboutToQuit.emit()
                    assert not timer.isActive()
                    if interruption:
                        rows = [json.loads(line) for line in (folder / "telemetry.jsonl").read_bytes().splitlines()]
                        assert rows[0]["session"] == session and rows[-1]["kind"] == "end"
                        assert [s["stage"] for s in rows if s["kind"] == "stage"] == contract.INTERRUPTED_STEPS
                        assert sum(s["kind"] == "sample" for s in rows) == 1
                    if fault == "pickup":
                        assert (folder / "telemetry.jsonl").read_bytes() == b"preexisting"
                    raise SystemExit(0)
                child.setattr(os, "execve", enter_app)
                with pytest.raises(SystemExit) as exit:
                    launcher.main(self.command[self.command.index("--enable-hardware"):])
                self.returncode = exit.value.code
            return self.returncode
    monkeypatch.setattr(printing.subprocess, "Popen", Child)
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        db.execute("CREATE TABLE sessions(id TEXT,state TEXT,close_requested INT,boot TEXT,expires REAL,binding TEXT,report,can_close)")
        db.execute("CREATE TABLE requests(id,kind,state,started,completed,session)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', 0, 'boot', 2000, 'bound',NULL,1)", (session,))
        owner = SimpleNamespace(id=session, conn=db, release=["c" * 40, "d" * 64], closing=lambda: False)
        req = dict(action="attended-print", development_repo=str(launcher.REPO_ROOT), expected_commit=commit, operator="operator",
                   shared_python=sys.executable, attended_confirmation=contract.ATTENDED_PRINT)
        config = dict(development_store_id=store.store_id, development_machine_data_root=str(root))
        if pickup:
            req.update(action="attended-pickup", attended_confirmation=contract.ATTENDED_PICKUP)
            if calibration_run:
                req.update(action="attended-calibration", attended_confirmation=contract.ATTENDED_CALIBRATION)
                if interruption:
                    req.update(action="attended-array", attended_confirmation=contract.ATTENDED_ARRAY,
                               array_diagnostics="checkpoints")
                    with pytest.raises(ValueError, match="unacknowledged imager trigger"):
                        printing.launch(owner, req, config, state, folder)
                    stopped = printing.pickup_steps(db, session)
                    assert [r["stage"] for r in stopped] == contract.INTERRUPTED_STEPS
                    assert stopped[4]["imager"]["attempts"] == attempts
                    assert sum("imager" in row for row in stopped) == 1
                    diagnostic = printing.failure_report(db, session, req["action"], dict(steps=stopped))
                    assert diagnostic["imager_source"] == "failure" and diagnostic["last_imager_attempt"] == attempts[-1]
                    assert diagnostic["primary_failure"] == contract.IMAGER_TIMEOUT
                    assert trace.with_suffix(".partial").is_file() and not trace.exists()
                    assert observed[-2:] == ["closed", "group exited"]
                    control._require_rack_clear(db)
                    return
                if fault in ("calibration-plan", "calibration-image"):
                    with pytest.raises(ValueError, match="calibration"):
                        printing.launch(owner, req, config, state, folder)
                    return
            if revoke:
                with pytest.raises(ValueError, match="[Pp]ickup"):
                    printing.launch(owner, req, config, state, folder)
                if fault == "calibration-close":
                    assert not (folder / "telemetry.jsonl").exists()
                    performance = printing.performance_report(folder, session)
                    assert performance["coverage"] == "partial" and "unverified_close" in performance["issues"]
                    line, = [s for s in capsys.readouterr().out.splitlines() if s.startswith("Water96 status ")]
                    sample = json.loads(line[len("Water96 status "):])
                    assert sample["pickup_step"] == "held" and sample["last_imager_attempt"] == attempts[-1]
                    closed = printing.pickup_steps(db, session)[-1]
                    assert closed["stage"] == "failed" and closed["imager"]["attempts"] == attempts
                with pytest.raises(control.HilMachineBusy, match="clearance"):
                    control._require_rack_clear(db)
                return
            if fault == "pickup-final-fault":
                with pytest.raises(ValueError, match="shutdown fault"):
                    printing.launch(owner, req, config, state, folder)
                assert printing.pickup_steps(db, session)[-1]["guard"]["failure"] == "shutdown fault"
                return
            result = printing.launch(owner, req, config, state, folder)
            assert result["status"] == "passed" and "water96" not in result and not trace.exists()
            assert observed == ["admitted", "restricted", "installed", "returned", "sampled", "group exited"]
            contract.check_pickup(result["steps"], calibration=calibration_run)
            if calibration_run:
                assert result["experiment"] == "Calibration"
                assert result["steps"][4]["imager"]["attempts"] == attempts
            return
        if fault:
            reasons = {"stale": "fresh session trace", "incomplete": "incomplete trace",
                       "close-error": "trace did not close", "changed": "differs"}
            with pytest.raises(ValueError, match=reasons[fault]):
                printing.launch(owner, req, config, state, folder)
            if fault == "stale":
                assert not observed and trace.read_bytes() == b"existing"
            if fault == "close-error":
                assert not trace.exists() and (folder / "water96.partial").is_file()
            return
        result = printing.launch(owner, req, config, state, folder)
    assert result["pid"] == child_pid and result["trace_path"] == str(trace)
    assert result["water96"]["credits"] == 96


@pytest.mark.parametrize("action", contract.WATER96_ACTIONS)
def test_operator_status_reads_only_matching_open_session(tmp_path, monkeypatch, capsys, action):
    """Exercise the actual SSH payload against an offline journal and an incomplete log."""
    import subprocess

    session = str(uuid4())
    digest = "b" * 64
    root = tmp_path / "hil-control"
    root.mkdir()
    db_path = root / "sessions.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE sessions(id, state, report, binding, boot, expires, close_requested)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', NULL, ?, 'boot', 8000, 0)", (session, digest))
        db.execute("CREATE TABLE requests(id, kind, state, started, completed, session)")
    folder = tmp_path / "firmware-sessions" / session / "operator-print"
    folder.mkdir(parents=True)
    log = folder / "app.log"
    log.write_bytes(b"Unrelated app output\n" * 6000 + b'Water96 status {"connected":true}\n'
                    b'Rack Load blocked (slot 1). Busy.\nWater96 status {"truncated":')
    original = tmp_path / "roundtrip.json"
    receipt = dict(schema_name=firmware.SCHEMA_NAME, pi_target=["labcraft", "offline.invalid"],
                   transaction_id=session, action=action, motion_grant_sha256=digest)
    original.write_text(json.dumps(receipt))
    before = db_path.read_bytes(), log.read_bytes(), original.read_bytes()
    run = subprocess.run

    def ssh(args, *, input, **options):
        assert args[0] == "ssh" and args[-1] == session
        source = input.replace("root = hil_control_root()", f"root = Path({str(root)!r})")
        return run([sys.executable, "-B", "-S", "-", session], input=source, **options)

    monkeypatch.setattr(firmware.subprocess, "run", ssh)
    capsys.readouterr()
    command = ["--pi-host", "offline.invalid", "--status-of", str(original)]
    assert firmware.main(command) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["report"] is None and status["state"] == "open"
    assert status["observation"] == dict(app={"connected": True}, last_rack_refusal="Rack Load blocked (slot 1). Busy.")
    assert before == (db_path.read_bytes(), log.read_bytes(), original.read_bytes())
    log.write_bytes(b'Water96 status {"connected":true,"last_rack_refusal":"Busy."}\n')
    assert firmware.main(command) == 0
    assert json.loads(capsys.readouterr().out)["observation"]["last_rack_refusal"] == "Busy."
    original.write_text(json.dumps(dict(receipt, motion_grant_sha256="a" * 64)))
    assert firmware.main(command) == 1
    assert "Busy" not in capsys.readouterr().out


def test_expiry_disables_operator_input_and_uses_normal_mcu_shutdown(qapp, monkeypatch):
    from PySide6.QtCore import QTimer
    events = []
    components = SimpleNamespace(view=SimpleNamespace(setEnabled=lambda enabled: events.append(enabled)),
                                 machine=SimpleNamespace(disconnect_board=lambda: events.append("GOODBYE")))
    monkeypatch.setattr(QTimer, "singleShot", lambda ms, fn: events.append(ms))
    printing.watch_app_session(qapp, components, lambda: True)
    assert events == [False, 6000, "GOODBYE"]


@pytest.mark.parametrize("fault", [None, "old", "active", "missing-calibration", "wrong-plan"])
def test_new_calibrated_completed_experiment_required(tmp_path, monkeypatch, fault):
    import ExecutionCalibrationStore as store
    import ExecutionPlan as plans
    directory = tmp_path / "familiar-array"
    directory.mkdir()
    for name in ("execution_plan.json", "execution_calibrations.json", "experiment_design.json", "progress.json"):
        (directory / name).write_bytes(b"observed")
    state = plans.ExecutionPlanState.ACTIVE if fault == "active" else plans.ExecutionPlanState.COMPLETED
    monkeypatch.setattr(plans, "load_execution_plan", lambda path: SimpleNamespace(
        plan_id="current", state=state, wells=["A1", "A2"]))
    monkeypatch.setattr(store, "load_execution_calibrations", lambda path: SimpleNamespace(
        plan_id="old" if fault == "wrong-plan" else "current", records={} if fault == "missing-calibration" else {"head-1": {}}))
    if fault:
        with pytest.raises(ValueError):
            printing.completed_experiment(tmp_path, {directory} if fault == "old" else set())
    else:
        report = printing.completed_experiment(tmp_path, set())
        assert (report["planned_wells"], report["calibration_records"]) == (2, ["head-1"])
