"""Run the matched SAFE pilot or a scoped LC-001 pressure session."""

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import UUID

import hil_pilot_contract as contract
import lc001_bench as bench
import lc001_restore_dfu as wired
import pi_development_firmware as firmware
import pi_development_workflow as workflow
import pressure_cadence_report
import pressure_performance_log as performance
import motion_completion_report
import service_motion
from qualification import app_mcu_report, app_pressure_report, production_service
from qualification.hil import attended as pressure_trials, replay as pressure_replay
from qualification.artifacts import create_run_artifacts
from qualification.manifest import load_manifest
from qualification.report import write_qualification_artifacts


HOST = "run_pi_development.ps1"
FIRMWARE = "run_pi_development_firmware.ps1"
# From the verified LAB-84 legacy evidence, after subtracting the separate UART-only retest.
LEGACY = {"campaign": "e225d936-b3f9-40b8-9230-dc28840e62ab", "receipt_s": 422.443922851,
          "wrapper_s": 395.533151851, "summary_sha256": "4725c3525915d3c6256e522f946a938e292c65d8dfb6e5e6392e58bb65be4cbe"}
CANDIDATES = {"0d6cf2b69f127335e6826bfbcc06efcf6a654ea1": "b928bf2e71a78d3f8a27ae4642fb473229a97920d647669cd59f5693e27d0bbd",
              "6daeddb761e4931aec8d5ba5d56e7d7e616f1fa1": "aaa16f9d23b4fbf6ea693606aac3670c495a62aaf8d0bc192c8595a0219cffe9"}
RELEASE_TAG = "v1.3.1"
RELEASE_COMMIT = "7349a5492f096c2537ecc07a632016c1b625fbb9"
PROTECTED_HEAD = "14ce4a976db859ed0d96baced399c195a3490c46"
CONFIG_SHA = "51552307fc74dfa92bc9cfe3da672cd5475a2910af7cce3de033265a1ed7454f"
STEPS = ("initial-status", "sync", "validate", "lock-check", "safe-pilot", "final-status")


def invoke(script, parameters):
    # Only the fixed wrapper name enters the PowerShell program. JSON preserves
    # arrays, switches, Unicode paths and literal operator input across powershell.exe.
    program = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "$p=@{}; (ConvertFrom-Json $env:LABCRAFT_WRAPPER_PARAMS).PSObject.Properties | "
               "ForEach-Object { $p[$_.Name]=$_.Value }; "
               f"& '.\\{script}' @p; exit $LASTEXITCODE")
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", program],
                          env=dict(os.environ, LABCRAFT_WRAPPER_PARAMS=json.dumps(parameters)),
                          cwd=Path(__file__).resolve().parent, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)


def receipt(directory, pattern):
    files = list(directory.glob(pattern))
    if len(files) != 1:
        raise ValueError(f"Expected one fresh {pattern} receipt in {directory}")
    return json.loads(files[0].read_bytes())


def released_status(report):
    pi = report["pi"]
    state = pi["firmware_state"]
    if (report["action"] != "status" or report["blockers"] or pi["processes"] != []
            or pi["development_machine_data"]["selected"]["machine_uuid"] != contract.LC001_MACHINE_UUID
            or pi["production_worktree"]["head"] != PROTECTED_HEAD
            or workflow.canonical_sha256(pi["workflow_config"]["payload"]) != CONFIG_SHA
            or state["valid"] is not True or state["production_ready"] is not True or state["role"] != "released"):
        raise ValueError("Host status does not establish the matched LC-001 fixture and verified released state")
    return state["sha256"]


def verify_lock(output, release_state):
    trial, _ = json.JSONDecoder().raw_decode(output.lstrip())
    required = {(bench.PROD / name).as_posix() for name in bench.ENTRY_FILES} | {p.as_posix() for p in bench.NODES}
    for name in ("entry", "contention"):
        check = trial[name]["result"]
        ordinary, worker = check["normal"], check["worker"]
        if (check["read_only_checkout"] is not True or not required.issubset(ordinary)
                or ordinary.keys() != worker.keys() or any(v is not False for v in ordinary.values())
                or any(v is not True for v in worker.values())):
            raise ValueError("Installed app, updater, standalone DFU or device exclusion failed")
    exit_result = trial["exit"]["result"]
    if exit_result["restored"] is not True or exit_result["released_state_sha256"] != release_state:
        raise ValueError("Lock trial did not restore normal access on the original released state")
    return trial


def compare(legacy, observed):
    if observed <= 0:
        raise ValueError("Nonpositive timing interval")
    return {"legacy_s": legacy, "observed_s": observed, "reduction_pct": 100 * (1 - observed / legacy),
            "meets_25_percent": observed <= 0.75 * legacy}


def verified_comparison(initial, final, pilot, run_id, wrapper_s):
    pi = pilot["remote_roundtrip"]
    stages = pi["stages"]
    a, b = CANDIDATES.values()
    commits = list(CANDIDATES)
    release = pilot["artifact_provenance"]["released"]
    if (release["tag"], release["tag_commit"], release["sha256"]) != (RELEASE_TAG, RELEASE_COMMIT, wired.RELEASE):
        raise ValueError("Recovery release differs from the recorded legacy fixture")
    if (pilot["transaction_id"] != run_id or pi["transaction_id"] != run_id or pilot["status"] != "passed"
            or pi["status"] != "passed" or pi["final_evidence_verified"] is not True
            or pi["final_firmware_role"] != "released" or pi["postflight"]["processes"] != []
            or pilot["pre_invariant_sha256"] != pilot["post_invariant_sha256"]
            or pi["firmware_state_before"]["sha256"] != released_status(initial)
            or pi["bench_exit"]["result"].get("restored") is not True
            or pi["firmware_state_after"]["sha256"] != released_status(final)
            or pi["bench_exit"]["result"]["released_state_sha256"] != pi["firmware_state_after"]["sha256"]
            or [s["role"] for s in stages] != ["candidate-1", "candidate-2", "candidate-3", "released-restore"]
            or [s["source_commit"] for s in stages[:3]] != [commits[0], commits[1], commits[0]]
            or [s["artifact_sha256"] for s in stages] != [a, b, a, wired.RELEASE]):
        raise ValueError("The pilot receipts do not establish matched A/B/A, verified release and normal access")
    expected_stamps = ["Dec  3 2026 11:02:52", "Dec  3 2026 11:25:19", "Dec  3 2026 11:02:52", "Oct 16 2026 13:41:34"]
    for stage, predecessor, stamp in zip(stages, [wired.RELEASE, a, b, a], expected_stamps, strict=True):
        rom, safe, collected = stage["rom_identity"], stage["safe_validation"], stage["collector_evidence"]
        if (stage["status"] != "passed" or stage["live_build_stamp"] != stamp
                or (rom["policy"], rom["usb_path"], rom["serial"], rom["predecessor_sha256"])
                != (contract.LC001_WIRED_POLICY, wired.PORT, wired.SERIAL, predecessor)
                or (safe["profile"], safe["status"], safe["result_count"]) != ("SAFE", "passed", 30)
                or safe["report_sha256"] != collected["sha256"] or collected["host_handshake_complete"] is not True
                or collected["failed_host_checks"] != [] or collected["aborted"] is not False):
            raise ValueError(f"Missing matched target, live build or strict SAFE evidence for {stage['role']}")
    start = datetime.fromisoformat(initial["collected_at_utc"])
    elapsed = (datetime.fromisoformat(final["collected_at_utc"]) - start).total_seconds()
    if elapsed < wrapper_s:
        raise ValueError("Status receipt interval is shorter than the enclosed wrapper clock")
    return {"primary": compare(LEGACY["receipt_s"], elapsed), "wrapper": compare(LEGACY["wrapper_s"], wrapper_s),
            "outside_wrapper_s": elapsed - wrapper_s}


def _app_identity(scope):
    # Direct script invocation starts with tools/ on sys.path. The monitored
    # plan needs the same repository package as postflight replay, even in preview.
    if str(firmware.REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(firmware.REPO_ROOT))
    return pressure_trials.monitored(contract.APP_CASES[scope]).identity()


def _qualification_app(args):
    selected = [(case, getattr(args, case + "_candidate", None)) for case in contract.APP_SCOPES
                if getattr(args, case + "_candidate", None) is not None]
    if len(selected) > 1 or (selected and not selected[0][1]):
        raise ValueError("Choose one standalone app qualification")
    return selected[0] if selected else (None, None)


def execute(args, parent, *, started, started_utc, run=invoke):
    if getattr(args, "d04_candidate", None) is not None and contract.D04_PARENT is None:
        raise ValueError("D04 is preview-only")
    contract.pilot_seconds_left(args.expires_utc)
    common = {"PiHost": args.pi_host, "Operator": args.operator}
    if args.ssh_identity_file:
        common["SshIdentityFile"] = str(args.ssh_identity_file.resolve(strict=True))
    root = parent / args.run_id
    root.mkdir(parents=True, exist_ok=False)  # Atomic claim. A disconnect must never restart the campaign.
    envelope = getattr(args, "envelope_candidate", None)
    motion = envelope or getattr(args, "motion_candidate", None)
    open_air = getattr(args, "open_air_candidate", None)
    app_mcu = getattr(args, "app_mcu_candidate", None)
    c01 = getattr(args, "c01_candidate", None)
    c02 = getattr(args, "c02_candidate", None)
    inhibited = getattr(args, "inhibited_pair_candidate", None)
    app_scope, qualified_app = _qualification_app(args)
    if sum(bool(v) for v in (c01, c02, inhibited, qualified_app)) > 1:
        raise ValueError("Qualification grants are exclusive")
    pair = c01 or c02 or inhibited or qualified_app
    service = c01 or inhibited or getattr(args, "production_service_candidate", None)
    if (c02 or qualified_app) and (service or app_mcu or motion or envelope or open_air or getattr(args, "app_candidate", None)
                or getattr(args, "pressure_candidate", None) or getattr(args, "app_action", None)
                or getattr(args, "capture_performance", False)):
        raise ValueError(f"{app_scope.upper() if app_scope else 'C02'} cannot share a fixture or observer")
    confirmation = (contract.APP_CONFIRMATIONS[app_scope] if app_scope else contract.C02_CONFIRMATION if c02 else
                    contract.C01_CONFIRMATION if c01 else contract.INHIBITED_CONFIRMATION)
    if pair and (not args.inhibited_plan["admitted"] or args.attended_confirmation != confirmation
                 or args.inhibited_plan != contract.qualification_plan(args.inhibited_plan["candidate"],
                                                                      c01=bool(c01), c02=bool(c02), app_scope=app_scope)
                 or pair != args.inhibited_plan["candidate"]["commit"]):
        raise ValueError("Missing approved qualification plan and fresh grant")
    idle = app_mcu or service
    app_action = getattr(args, "app_action", None)
    candidate = getattr(args, "app_candidate", None) or motion or idle or open_air or getattr(args, "pressure_candidate", None)
    measurement = ("production_service" if service else "app_mcu" if app_mcu else "attended_2019" if envelope else "attended_2002" if motion
                   else "attended_2104" if open_air else "pressure_freshness")
    pilot_step = "attended-2019" if envelope else "attended-2002" if motion else "attended-2104" if open_air else "safe-pilot"
    if app_scope:
        candidate, measurement, pilot_step = qualified_app, "attended_" + app_scope, "attended-" + app_scope
        if app_scope == "d04":
            sys.path.insert(0, str(firmware.REPO_ROOT))
            from tools.qualification.hil.d04_qualification import check_recipe
            check_recipe()
        elif _app_identity(app_scope) != args.inhibited_plan["items"][0]["hil"]:
            raise ValueError("Unexpected app recipe or assertion revision")
    if c02:
        candidate, measurement, pilot_step = c02, "attended_c02", "attended-c02"
    if app_action:
        if not getattr(args, "capture_performance", False) or not args.app_candidate:
            raise ValueError("An app pressure campaign requires the recorder and an exact candidate")
        trial = pressure_trials.select(app_action)
        measurement = app_action.replace("-", "_")
        pilot_step = app_action
    record = {"run_id": args.run_id, "status": "running", "phases": [],
              "started_at_utc": started_utc, "expires_utc": args.expires_utc}
    record.update({(measurement + "_candidate" if idle or app_action or c02 or app_scope else "motion_candidate" if motion else "open_air_candidate" if open_air else "pressure_candidate"): candidate} if candidate else {"legacy": LEGACY})
    path = root / "timing.json"

    def step(name, script, action, **extra):
        begin = time.monotonic()
        phase = {"name": name, "offset_ms": (begin - started) * 1000}
        record["phases"].append(phase)
        workflow._atomic_json(path, record)
        print(f"{name} — {root / name}", flush=True)
        try:
            response = run(script, dict(common, Action=action, OutputRoot=str(root / name), **extra))
            (root / (name + ".log")).write_text(response.stdout + response.stderr, encoding="utf-8")
            phase["exit_code"] = response.returncode
            # A sealed Water item with review flags returns 2. Continue only to
            # verify the original receipt and retain that non-passing verdict.
            if response.returncode and not (name == "attended-d04" and response.returncode == 2):
                raise ValueError(f"{name} exited {response.returncode}; see {name}.log")
            return response.stdout
        finally:
            phase["duration_ms"] = (time.monotonic() - begin) * 1000
            workflow._atomic_json(path, record)

    print(f"Timed {pilot_step} run {args.run_id}. Evidence: {path}", flush=True)
    try:
        step("initial-status", HOST, "Status")
        initial = receipt(root / "initial-status", "*/status.json")
        initial_state = released_status(initial)
        if app_scope and initial_state != contract.app_prior(app_scope)["state"]:
            raise ValueError("Expected the verified predecessor restoration")
        if c02 and initial_state != contract.C02_PRIOR["state"]:
            raise ValueError("Expected the verified release following C01")
        try:
            step("sync", HOST, "Sync")
            step("validate", HOST, "Validate")
            contract.pilot_seconds_left(args.expires_utc)
            lock = step("lock-check", FIRMWARE, "Pilot-Lock-Status", BenchMode=True)
            trial_record = verify_lock(lock, initial_state)
            if app_scope == "d04":
                review = contract.water_lock_review(firmware.REPO_ROOT, pair, args.candidate_image,
                                                    firmware._git_text, firmware._git_bytes)
                uart = trial_record["water_uart"]["result"]
                contract.check_water_trial(trial_record, review, uart["reservation"])
            if pair:
                record["inhibited_observer"] = firmware.debug_adapter.verify_debug_probe(trial_record, pair)
            contract.pilot_seconds_left(args.expires_utc)
            scope = (dict(PressureFreshnessId=args.run_id, CandidateCommit=[candidate]) if candidate else
                     dict(TimedPilotId=args.run_id, CandidateCommit=list(CANDIDATES)))
            if app_mcu:
                scope = dict(AppMcuId=args.run_id, CandidateCommit=[candidate], AttendedConfirmation=args.attended_confirmation)
            if service:
                scope = dict(ProductionServiceId=args.run_id, CandidateCommit=[candidate], AttendedConfirmation=args.attended_confirmation)
            if app_scope:
                scope = {"Attended" + app_scope.upper() + "Id": args.run_id, "AppState": initial_state,
                         "CandidateCommit": [candidate], "AttendedConfirmation": args.attended_confirmation}
            elif c02:
                scope = dict(AttendedC02Id=args.run_id, C02State=initial_state,
                             CandidateCommit=[candidate], AttendedConfirmation=args.attended_confirmation)
            elif pair:
                scope["C01State" if c01 else "InhibitedPairState"] = initial_state
            if open_air:
                scope = dict(Attended2104Id=args.run_id, CandidateCommit=[candidate],
                             AttendedConfirmation=args.attended_confirmation)
                if getattr(args, "reduced_home", False):
                    scope["ReducedHome"] = True
                if getattr(args, "staged_home", None):
                    scope["StagedHome"] = args.staged_home
                if getattr(args, "pressure_trains", 1) > 1:
                    scope["PressureTrains"] = str(args.pressure_trains)
            if motion:
                scope = dict({"Attended2019Id" if envelope else "Attended2002Id": args.run_id}, CandidateCommit=[candidate],
                             AttendedConfirmation=args.attended_confirmation)
            if app_action:
                field = "AttendedStartupId" if app_action == app_pressure_report.STARTUP else "AttendedSustainedId"
                scope = {field: args.run_id, "CandidateCommit": [candidate], "AttendedConfirmation": args.attended_confirmation}
            observer = nullcontext()
            if (service or open_air or app_action) and getattr(args, "capture_performance", False):
                observer = performance.capture(root, args.pi_host, args.ssh_identity_file,
                                               int(contract.pilot_seconds_left(args.expires_utc)))
            with observer as log:
                if (app_action or getattr(args, "capture_performance", False)) and not log:
                    raise ValueError("Recorder did not start for the pressure campaign")
                contract.pilot_seconds_left(args.expires_utc)
                output = step(pilot_step, FIRMWARE, pilot_step.title(), BenchMode=True, Execute=True,
                              PilotExpiresUtc=args.expires_utc, ReleasedTag=RELEASE_TAG,
                              PilotMachineUuid=contract.LC001_MACHINE_UUID, **scope)
        finally:
            # Always collect the independent read-only postflight after attempted setup/firmware.
            # Preserve the earlier error even if postflight also fails.
            prior_failure = sys.exc_info()[0] is not None
            try:
                step("final-status", HOST, "Status")
                final = receipt(root / "final-status", "*/status.json")
                record["final_released_state_sha256"] = released_status(final)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                record["final_status_error"] = str(exc)
                if not prior_failure:
                    raise
        durations = re.findall(r"^Firmware wrapper elapsed_ms=(\d+)\s*$", output, re.MULTILINE)
        if len(durations) != 1:
            raise ValueError("Missing unique firmware wrapper clock")
        pilot = receipt(root / pilot_step, "*/roundtrip.json")
        if candidate:
            remote = pilot["remote_roundtrip"]
            probe = remote[measurement]
            stages = remote["stages"]
            if app_scope == "d04":
                sys.path.insert(0, str(firmware.REPO_ROOT / "FreeRTOS-interface"))
                from tools.qualification.hil.d04_evidence import replay as replay_water
                item = replay_water(
                    remote, args.inhibited_plan, args.run_id, args.operator.strip(), record["final_released_state_sha256"],
                    image=firmware._git_bytes(firmware.REPO_ROOT, f"{candidate}:{firmware.ARTIFACT_RELATIVE_PATH}"),
                    confirmation=args.attended_confirmation, grant_sha256=pilot["inhibited_grant_sha256"])
                code = 2 if item["review"] else 0
                phase, = [p for p in record["phases"] if p["name"] == pilot_step]
                if (pilot["transaction_id"] != args.run_id or pilot["action"] != pilot_step
                        or phase["exit_code"] != code or pilot["status"] != remote["status"]
                        or pilot["pre_invariant_sha256"] != pilot["post_invariant_sha256"]
                        or item["reader"] != record["inhibited_observer"] or item != pilot["water_replay"]
                        or probe["uart"][0]["node"] != uart["node"] or probe["pi_boot"] != uart["boot_id"]
                        or any(s["safe_validation"]["result_count"] != 30 for s in stages)):
                    raise ValueError("Water replay differs from preflight or firmware report")
                record.update(contract.campaign_startup(remote, pilot_step, args.candidate_image))
                record[measurement] = item
                record["status"] = item["status"]
                print(json.dumps({k: item[k] for k in ("status", "review")}, indent=2))
                return code
            if (pilot["transaction_id"] != args.run_id or remote["transaction_id"] != args.run_id
                    or pilot["status"] != "passed" or remote["status"] != "passed"
                    or not remote["final_evidence_verified"] or remote["final_firmware_role"] != "released"
                    or remote["firmware_state_before"]["sha256"] != initial_state
                    or remote["firmware_state_after"]["sha256"] != record["final_released_state_sha256"]
                    or remote["bench_exit"]["result"]["restored"] is not True
                    or [s["role"] for s in stages] != ["candidate-1", "released-restore"]
                    or stages[0]["source_commit"] != candidate or stages[1]["artifact_sha256"] != wired.RELEASE
                    or any(s["safe_validation"]["result_count"] != 30 for s in stages)
                    or probe["status"] != "passed" or probe["flash_count"] != 0
                    or (not idle and not c02 and not app_scope and not app_action and probe["motion_validation" if motion else "pressure_validation"]["report_sha256"] != probe["collector_evidence"]["sha256"])):
                raise ValueError("Missing candidate qualification or verified release/host restoration")
            if not app_action and contract.peak_recorder(stages[0]["artifact_sha256"]) is not None:
                contract.verify_peak_restoration(remote, wired.RELEASE, record["final_released_state_sha256"])
            if getattr(args, "candidate_image", None) and stages[0]["artifact_sha256"] != args.candidate_image:
                raise ValueError("Returned image differs from local preflight")
            if app_action:
                version, build, startup = contract.app_recording_evidence(
                    remote, app_action, stages[0]["artifact_sha256"], wired.RELEASE, record["final_released_state_sha256"])
                record.update(startup)
            else:
                record.update(contract.campaign_startup(remote, pilot_step, stages[0]["artifact_sha256"],
                                                        production_service=bool(service)))
            if pair:
                # Import the same offline validators from the local worktree.
                sys.path.insert(0, str(firmware.REPO_ROOT))
                from tools.qualification.hil.inhibited_evidence import replay
                if (pilot["inhibited_grant_sha256"] != probe["parent"]["grant"]
                        or pilot["pre_invariant_sha256"] != pilot["post_invariant_sha256"]):
                    raise ValueError("Qualification grant or protected preflight changed")
                record[measurement] = replay(remote, args.inhibited_plan, args.run_id,
                                             args.operator.strip(), record["final_released_state_sha256"])
                if any(item["reader"] != record["inhibited_observer"] for item in record[measurement]):
                    raise ValueError("Captured CP2102 differs from lock trial")
                record["status"] = "passed"
                print(json.dumps(record[measurement], indent=2))
                return 0
            if app_action:
                report = probe["app_report"]
                bound = report["binding"]
                trial.require_binding(bound)
                if app_mcu_report.evidence_bytes(pilot["hil_pressure"]) != app_mcu_report.evidence_bytes(trial.identity()):
                    raise ValueError("Windows pressure plan differs from the original grant")
                checks = trial.confirm(report["events"])
                witness = probe["qualification_raw"]
                contract.app_pressure_preview(app_action, stages[0]["artifact_sha256"])
                if (bound["action"] != app_action or bound["commit"] != candidate
                        or bound["image"] != stages[0]["artifact_sha256"]
                        or bound["machine_uuid"] != contract.LC001_MACHINE_UUID
                        or bound["safe_run"] != probe["prior_run_id"]
                        or pilot["action"] != app_action or remote["action"] != app_action
                        or probe["cleanup_unverified"] is not False
                        or report["session"] != args.run_id or report["status"] != "passed"
                        or report["suite"] != app_pressure_report.SUITE or bound["suite"] != report["suite"]
                        or report["host_checks"] != checks or witness["host_checks"][-len(checks):] != checks
                        or hashlib.sha256(app_mcu_report.evidence_bytes(report)).hexdigest() != probe["app_report_sha256"]
                        or contract.safe_boot_count(witness) != probe["mcu_boot_count"]
                        or witness["summary"] != {"passed": 30, "failed": 0, "total": 30}
                        or not log or remote["postflight"]["processes"] or pilot["pre_invariant_sha256"] != pilot["post_invariant_sha256"]):
                    raise ValueError("Unverified app pressure evidence or session continuity")
                record[measurement] = checks
            elif idle:
                analyzer = production_service if service else app_mcu_report
                report_key = "service_report" if service else "app_report"
                observed = probe[report_key]
                rows = analyzer.analyze(observed["cases" if service else "events"])
                required = load_manifest(analyzer.SUITE).required_host_checks
                if service:
                    witness = probe["qualification_raw"]
                    ids = [r["details"]["run_id"] for r in rows] + [probe["prior_run_id"], witness["run_id"]]
                    if (len(set(ids)) != len(ids) or not contract.service_image_allowed(stages[0]["artifact_sha256"])
                            or observed["binding"]["suite"] != analyzer.SUITE
                            or observed["binding"]["machine_uuid"] != contract.LC001_MACHINE_UUID
                            or contract.safe_boot_count(witness) != probe["mcu_boot_count"]):
                        raise ValueError("Production service image, target, boot or run identities differ")
                if (hashlib.sha256(app_mcu_report.evidence_bytes(observed)).hexdigest() != probe[report_key + "_sha256"]
                        or observed["session"] != args.run_id or observed["binding"]["commit"] != candidate
                        or observed["binding"]["image"] != stages[0]["artifact_sha256"]
                        or observed["suite"] != analyzer.SUITE or observed["status"] != "passed"
                        or tuple(r["name"] for r in rows) != required
                        or rows != observed["host_checks"] or not all(r["pass"] for r in rows)
                        or rows != [r for r in probe["qualification_raw"]["host_checks"]
                                    if r["name"] in required]):
                    raise ValueError("Windows could not corroborate the idle qualification trace")
                record[measurement] = rows
            else:
                record[measurement] = probe["motion_validation" if motion else "pressure_validation"]
            if app_action:
                ids = [probe["prior_run_id"], report["events"][0]["seq"], witness["run_id"]]
                record["performance"] = performance.verify_app(log, ids, app_action, recorder_version=version,
                                                                recorder_build=build)
                # The observer has closed and final released status has been
                # verified. A second hardware run is never part of assessment.
                result = pressure_replay.assess(trial.case, trial.plan, report["events"], checks,
                                                record["performance"], synthetic=False)
                record["hil"] = dict(result, identity=trial.identity(), app_sha256=probe["app_report_sha256"],
                                     recorder_sha256=record["performance"]["sha256"])
                if result["status"] == "failed":
                    raise ValueError(result["error"])
                if result["status"] == "review":
                    record["status"] = "review"
                    print(json.dumps({"status": "review", "review": result["review"]}, indent=2))
                    return 2
            elif motion:
                checked = (service_motion if envelope else motion_completion_report).analyze(probe["motion_report"])
                if envelope:
                    for name, stage, run in (("motion_fixture", "fixture", probe["prior_run_id"]),
                                             ("motion_handoff", "recovery", 0)):
                        gate = remote[name]
                        if not service_motion.validates_receipt(gate, stage, args.run_id, run):
                            raise ValueError("Missing live motion fixture or recovery confirmation")
                    if (probe["motion_payload_sha256"] != service_motion.report_digest(probe["motion_report"])
                            or checked["session"] != args.run_id or
                            not remote["motion_fixture"]["answered"] <= checked["clearance"]["opened"] <=
                            checked["clearance"]["answered"] <= remote["motion_handoff"]["opened"]):
                        raise ValueError("Out-of-order motion confirmations")
                if (dict(checked, report_sha256=probe["collector_evidence"]["sha256"]) != record[measurement]
                        or checked["build_stamp"] != stages[0]["live_build_stamp"]
                        or checked["boot"] != probe["mcu_boot_count"]):
                    raise ValueError("Windows could not corroborate motion completion evidence")
            elif open_air:
                record["pressure_traces"] = replay_pressure_trains(
                    probe, getattr(args, "pressure_trains", 1), stages[0]["live_build_stamp"], root,
                    reduced_home=getattr(args, "reduced_home", False), staged_home=getattr(args, "staged_home", None))
                record["pressure_trace"] = record["pressure_traces"][0]
            else:
                artifacts = create_run_artifacts("LC-001", output_root=root / "qualification")
                if idle:
                    trace_path = artifacts.run_dir / ("production-service.json" if service else "app-mcu.json")
                    trace_path.write_bytes(app_mcu_report.evidence_bytes(observed))
                    record["service_trace" if service else "app_trace"] = str(trace_path)
                qualification = write_qualification_artifacts(
                    probe["qualification_raw"] if idle else probe["pressure_report"],
                    load_manifest(analyzer.SUITE if idle else "pressure_freshness_v1"),
                    {"machine_id": "LC-001", "machine_uuid": contract.LC001_MACHINE_UUID},
                    artifacts, fixture_id="lc001_inhibited",
                )
                record["qualification_report"] = str(artifacts.report_path)
                if qualification["overall_status"] != "pass":
                    raise ValueError("The qualification manifest rejected the measurements")
            if (service or open_air) and contract.performance_image(stages[0]["artifact_sha256"]):
                if not log:
                    raise ValueError("Missing Pressure performance capture")
                runs = [probe["prior_run_id"]]
                if service:
                    runs.extend(row["details"]["run_id"] for row in rows)
                    runs.append(witness["run_id"])
                else:
                    for train in [probe, *probe.get("additional_trains", [])]:
                        runs.extend([train["probe_run_id"], train["pressure_report"]["run_id"]])
                version = contract.stage_recorder_version(stages[0])
                record["performance"] = performance.verify(
                    log, runs, open_air=bool(open_air), recorder_version=version,
                    export_points=contract.measures_trace_export(stages[0]["artifact_sha256"]))
                if version in (2, 3):
                    sessions = record["performance"]["sessions"]
                    from qualification.hil.peaks import screen_campaign
                    trials = [probe, *probe.get("additional_trains", [])] if open_air else []
                    record["screening"] = screen_campaign(sessions, [t["pressure_report"] for t in trials])
                    if record["screening"]["review"]:
                        record["status"] = "review"
                        print(json.dumps(record["screening"], indent=2))
                        return 2
        else:
            record["comparison"] = verified_comparison(initial, final, pilot, args.run_id, int(durations[0]) / 1000)
        record["status"] = "passed"
        print(json.dumps(record[measurement if candidate else "comparison"], indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, KeyboardInterrupt) as exc:
        record.update(status="failed", error=str(exc) or type(exc).__name__)
        if pair and record.get("final_released_state_sha256"):
            try:
                failed = receipt(root / pilot_step, "*/roundtrip.json")
                stopped = failed["remote_roundtrip"]
                if (failed["transaction_id"] == stopped["transaction_id"] == args.run_id
                        and failed["status"] == stopped["status"] == "failed"
                        and stopped["stages"] == [] and not stopped.get("firmware_state_transitions")
                        and stopped["bench_exit"]["result"]["restored"] is True
                        and stopped["unchanged_release_sha256"] == initial_state == record["final_released_state_sha256"]
                        == stopped["bench_exit"]["result"]["released_state_sha256"]
                        and failed["pre_invariant_sha256"] == failed["post_invariant_sha256"]):
                    record["error"] = stopped["failure"] + " Released firmware and access verified unchanged."
            except (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError):
                pass  # Never replace the original failure without an unchanged-state proof.
        if isinstance(exc, performance.RejectedSamples):
            record["pressure_rejection"] = exc.evidence
        if open_air and getattr(args, "reduced_home", False):
            try:
                original = receipt(root / pilot_step, "*/roundtrip.json")
                record["pressure_failure"] = save_pressure_failure(original, args.run_id, candidate, root)
            except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError) as error:
                # Decoding is best-effort. Never hide the original failure or retry the operation.
                record["pressure_failure_error"] = str(error)
        print(f"Timed run failed: {record['error']}. Inspect the original receipt before further work.", file=sys.stderr)
        return 2
    finally:
        record["total_command_ms"] = (time.monotonic() - started) * 1000
        workflow._atomic_json(path, record)


def save_pressure_failure(original, run_id, candidate, root):
    """Extract the failed train from the original receipt, separate from passing traces."""
    remote = original["remote_roundtrip"]
    stage = remote["stages"][0]
    if (original["transaction_id"] != run_id or remote["transaction_id"] != run_id
            or stage["source_commit"] != candidate or stage["artifact_sha256"] != contract.REDUCED_HOME_IMAGE):
        raise ValueError("Failure receipt does not match this session and candidate")
    first = remote["attended_2104"]
    trains = [first, *first.get("additional_trains", [])]
    trial = trains[-1]
    if len(trains) > 2 or trial["status"] != "failed" or any(t["status"] != "passed" for t in trains[:-1]):
        raise ValueError("No failed train in the expected order")
    evidence = pressure_cadence_report.failure_evidence(trial["pressure_report"])
    if (evidence["build_stamp"] != stage["live_build_stamp"]
            or evidence["recorded_channel"] != ("refuel", "print")[len(trains) - 1]):
        raise ValueError("Wrong channel or build in failure evidence")
    evidence.update(session=run_id, candidate=candidate, ordinal=len(trains),
                    collector_sha256=trial["collector_evidence"]["sha256"])
    path = root / "failed-pressure-2104.json"
    data = pressure_cadence_report.trace_bytes(evidence)
    with path.open("xb") as output:
        output.write(data)
    return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), status="failed",
                trace_status=evidence["trace_status"], guard=evidence.get("guard"))


def replay_pressure_trains(first, count, stamp, root, *, reduced_home=False, staged_home=None):
    contract.pressure_confirmation(count, reduced_home, staged_home)
    trials = [first, *first.get("additional_trains", [])]
    if len(trials) != count:
        raise ValueError("Incomplete pressure train inventory")
    seen = {first.get("prior_run_id")}
    records = []
    for ordinal, trial in enumerate(trials, 1):
        raw = trial["pressure_report"]
        checked = pressure_cadence_report.analyze(raw)
        if checked.get("staged_limit", {}).get("channel") != staged_home:
            raise ValueError("Staged limit channel differs from the grant")
        if ("automatic_home" in checked) != reduced_home:
            raise ValueError("Pressure replay differs from the attended home grant")
        if (trial["status"] != "passed" or trial["flash_count"] != 0 or raw["run_id"] in seen
                or dict(checked, report_sha256=trial["collector_evidence"]["sha256"]) != trial["pressure_validation"]
                or checked["build_stamp"] != stamp or checked["boot"] != first["mcu_boot_count"]
                or trial["mcu_boot_count"] != checked["boot"] or type(checked["home_ms"]) is not int or checked["home_ms"] < 0):
            raise ValueError("Windows could not corroborate the Pi pressure timing report")
        if count > 1:
            if (trial.get("ordinal") != ordinal or trial["firmware_state_sha256"] != first["firmware_state_sha256"]
                    or trial["prior_run_id"] != first["prior_run_id"]):
                raise ValueError("Pressure series lost its original SAFE witness or train order")
        if count > 1 or reduced_home:
            pressure_cadence_report.verify_train(raw, ordinal)
        seen.add(raw["run_id"])
        trace = pressure_cadence_report.decode_export(raw)
        data = pressure_cadence_report.trace_bytes(trace)
        digest = hashlib.sha256(data).hexdigest()
        if digest != trial["pressure_trace"]["sha256"]:
            raise ValueError("Decoded Windows trace differs from the Pi artifact")
        filename = pressure_cadence_report.TRACE_FILE
        path = root / (filename if ordinal == 1 else f"train-{ordinal:02d}-{filename}")
        with path.open("xb") as output:
            output.write(data)
        records.append(dict(path=str(path), sha256=digest, run_id=trace["run_id"], channel=trace["recorded_channel"],
                            samples=len(trace["samples"]), events=len(trace["events"]), chunks=trace["chunks"],
                            timing=checked))
    return records


def main(argv=None):
    started = time.monotonic()
    started_utc = datetime.now(timezone.utc).isoformat()
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Pressure recorder format is fixed by the candidate SHA-256. Review cp2102_capture, "
        "candidate_waits_for_idle_status and "
        "recorder_version in the dry run. For v2 through v5, preserve the complete numbered shutdown log."))
    parser.add_argument("--pi-host", required=True)
    parser.add_argument("--ssh-identity-file", type=Path)
    parser.add_argument("--run-id", required=True)
    candidates = parser.add_mutually_exclusive_group()
    candidates.add_argument("--startup-candidate", help="One app startup and dry vacuum transition")
    candidates.add_argument("--sustained-candidate", help="One app dispense of 200 open-air pairs")
    candidates.add_argument("--c01-candidate", help="One motor-inhibited C01 suite at the reviewed Pressure v5 bench HEAD")
    candidates.add_argument("--c03-candidate", help="One monitored v5 startup and dry vacuum at the reviewed HEAD")
    candidates.add_argument("--d12-candidate", help="One combined dry D01/D02 app on the reviewed Pressure v5 image")
    candidates.add_argument("--d04-candidate", help="Single Water round trip with D05 resource observations")
    candidates.add_argument("--d03-candidate", help="One dry 60 s Pull Back and direct Restore/Close on Pressure v5")
    candidates.add_argument("--c04-candidate", help="One monitored v5 200-pair command after reviewed C03")
    candidates.add_argument("--c02-candidate", help="One attended open-air C02 at the reviewed Pressure v5 bench HEAD")
    candidates.add_argument("--inhibited-pair-candidate", help="Two motor-inhibited suites on the reviewed Pressure v3 bench HEAD only.")
    candidates.add_argument("--production-service-candidate", help="Exact HEAD for inhibited service checks, including M56 Production (F01)")
    candidates.add_argument("--app-mcu-candidate", help="Exact HEAD for inhibited app reconnect, WAIT and Clear, including M56 Production (F02)")
    candidates.add_argument("--pressure-candidate", help="Exact reviewed HEAD for the count-only sensor diagnostic")
    candidates.add_argument("--envelope-candidate", help="Exact Production candidate for attended 2019")
    candidates.add_argument("--motion-candidate", help="Exact reviewed HEAD for attended head-free 2002")
    candidates.add_argument("--open-air-candidate", help="Exact reviewed HEAD for attended FULL 2104")
    parser.add_argument("--pressure-trains", type=int, default=1, help="1-10 trains under a count-specific 2104 grant")
    parser.add_argument("--staged-home", choices=("refuel", "print"), help="One reviewed 70000-position limit trial")
    parser.add_argument("--reduced-home", action="store_true", help="PressureHome only, refuel or refuel then print")
    parser.add_argument("--attended-confirmation")
    parser.add_argument("--operator")
    parser.add_argument("--expires-utc")
    parser.add_argument("--output-root", type=Path, default=firmware.DEFAULT_OUTPUT_ROOT.parent / "timed-pilots")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        water = args.d04_candidate is not None
        if water and contract.D04_PARENT is None and not args.dry_run:
            raise ValueError("D04 is preview-only")
        parent = args.output_root.resolve()
        if (str(UUID(args.run_id)) != args.run_id or not args.output_root.is_absolute()
                or ".." in args.output_root.parts or parent in (Path(parent.anchor), Path.home())
                or any((d / ".git").exists() for d in (parent, *parent.parents))):
            raise ValueError("Use a canonical run UUID and a dedicated absolute evidence root outside Git")
        if args.execute and (not (args.operator or "").strip() or not args.expires_utc):
            raise ValueError("An attended operator and a current session deadline are required")
        if args.envelope_candidate and args.execute and args.attended_confirmation != contract.ATTENDED_2019:
            raise ValueError("A fresh attended Production motion grant is required")
        if args.motion_candidate and args.execute and args.attended_confirmation != contract.ATTENDED_2002:
            raise ValueError("A fresh attended head-free motion grant is required")
        phrase = contract.pressure_confirmation(args.pressure_trains, args.reduced_home, args.staged_home)
        if (args.staged_home or args.reduced_home or args.pressure_trains != 1) and not args.open_air_candidate:
            raise ValueError("Pressure train repetitions require --open-air-candidate")
        if args.open_air_candidate and args.execute and args.attended_confirmation != phrase:
            raise ValueError("A fresh attended open-air fixture confirmation is required")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:-]*", args.pi_host):
            raise ValueError("Expected a Pi hostname or address")
        head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
        if args.app_mcu_candidate and args.execute and args.attended_confirmation != contract.APP_MCU_CONFIRMATION:
            raise ValueError("A fresh attended app-to-MCU fixture confirmation is required")
        if args.production_service_candidate and args.execute and args.attended_confirmation != contract.PRODUCTION_SERVICE_CONFIRMATION:
            raise ValueError("A fresh attended passive Production fixture confirmation is required")
        # Capture the explicit idle suite before other qualification plans reuse the service runner.
        production_action = ("production-service" if args.production_service_candidate else
                             "app-mcu" if args.app_mcu_candidate else None)
        c01 = args.c01_candidate is not None
        c02 = args.c02_candidate is not None
        app_scope, qualified_app = _qualification_app(args)
        if args.inhibited_pair_candidate is not None or c01 or c02 or app_scope or water:
            if (args.c01_candidate or args.c02_candidate or args.inhibited_pair_candidate or qualified_app or args.d04_candidate) != head:
                raise ValueError("Qualification requires exact HEAD")
            data = firmware._git_bytes(firmware.REPO_ROOT, f"{head}:{firmware.ARTIFACT_RELATIVE_PATH}")
            image = dict(commit=head, sha256=hashlib.sha256(data).hexdigest(),
                         build_stamp=contract.pilot_build_stamp(data))
            if (c01 or c02 or app_scope or water) and firmware._git_text(firmware.REPO_ROOT, "status", "--porcelain=v1", "--untracked-files=all"):
                raise ValueError("Review the clean committed qualification image only")
            if water:
                if str(firmware.REPO_ROOT) not in sys.path:
                    sys.path.insert(0, str(firmware.REPO_ROOT))
                from tools.qualification.hil import d04_qualification
                d04_qualification.check_recipe()
                args.inhibited_plan = (d04_qualification.preview(image) if contract.D04_PARENT is None
                                       else contract.qualification_plan(image, app_scope=app_scope))
            else:
                args.inhibited_plan = contract.qualification_plan(image, c01=c01, c02=c02, app_scope=app_scope)
            if app_scope and not water and _app_identity(app_scope) != args.inhibited_plan["items"][0]["hil"]:
                raise ValueError("Changed pressure app or assertion revision")
            if args.inhibited_plan["reviewed_image"]:
                release = firmware._git_bytes(firmware.REPO_ROOT, f"{RELEASE_TAG}:{firmware.ARTIFACT_RELATIVE_PATH}")
                if (firmware._git_text(firmware.REPO_ROOT, "rev-parse", RELEASE_TAG + "^{commit}") != contract.INHIBITED_TAG_COMMIT
                        or hashlib.sha256(release).hexdigest() != contract.INHIBITED_RELEASE):
                    raise ValueError("Unexpected inhibited release")
                if args.inhibited_plan["admitted"]:
                    contract.check_inhibited_source(firmware.REPO_ROOT, head, firmware._git_text, firmware._git_bytes,
                                                    c01=c01, c02=c02, app_scope=app_scope)
                elif water:
                    args.inhibited_plan["stage_review"] = contract.water_stage_review(
                        firmware.REPO_ROOT, head, firmware._git_text, firmware._git_bytes)
                else:
                    contract.check_inhibited_stage(firmware.REPO_ROOT, head, firmware._git_text, image=image["sha256"])
            if args.dry_run:
                preview = args.inhibited_plan
                print(json.dumps(dict(run_id=args.run_id, **preview), indent=2))
                return 0
            confirmation = (contract.APP_CONFIRMATIONS[app_scope] if app_scope else contract.C02_CONFIRMATION if c02 else
                            contract.C01_CONFIRMATION if c01 else contract.INHIBITED_CONFIRMATION)
            if not args.inhibited_plan["admitted"] or args.attended_confirmation != confirmation:
                raise ValueError("No approved qualification image and fresh grant")
            if not c02 and not app_scope:
                args.production_service_candidate = head
        args.app_candidate = args.startup_candidate or args.sustained_candidate
        args.app_action = (app_pressure_report.STARTUP if args.startup_candidate else
                           app_pressure_report.SUSTAINED if args.sustained_candidate else None)
        if args.app_action and args.execute and args.attended_confirmation != contract.APP_PRESSURE[args.app_action]:
            raise ValueError("A separate attended grant is required for this app pressure case")
        candidate = qualified_app or args.c02_candidate or args.app_candidate or args.envelope_candidate or args.production_service_candidate or args.motion_candidate or args.app_mcu_candidate or args.open_air_candidate or args.pressure_candidate
        images = (firmware.local_pilot_images([candidate], RELEASE_TAG, head, single_candidate=True,
                                              production_action=production_action,
                                              production_service=bool(args.production_service_candidate),
                                              inhibited_pair=bool(args.inhibited_pair_candidate), c01=c01, c02=c02, app_scope=app_scope,
                                              pressure_trains=args.pressure_trains if args.open_air_candidate else None,
                                              reduced_home=args.reduced_home, staged_home=args.staged_home)
                  if candidate else firmware.local_pilot_images(list(CANDIDATES), RELEASE_TAG, head))
        tag_commit = firmware._git_text(firmware.REPO_ROOT, "rev-parse", RELEASE_TAG + "^{commit}")
        release = firmware._git_bytes(firmware.REPO_ROOT, f"{RELEASE_TAG}:{firmware.ARTIFACT_RELATIVE_PATH}")
        if tag_commit != RELEASE_COMMIT or hashlib.sha256(release).hexdigest() != wired.RELEASE:
            raise ValueError("The local release differs from the matched legacy fixture")
        if not candidate and {i["commit"]: i["sha256"] for i in images} != CANDIDATES:
            raise ValueError("Candidate images differ from the recorded comparison")
        args.candidate_image = images[0]["sha256"] if candidate else None
        action = "attended-" + app_scope if app_scope else "attended-c02" if c02 else args.app_action or ("attended-2104" if args.open_air_candidate else "safe-pilot")
        profile = contract.pressure_profile(action, args.candidate_image,
                                            production_service=bool(args.production_service_candidate))
        # The inhibited owner manages the reader. No competing Windows reader.
        args.capture_performance = profile["cp2102_capture"] and not (args.inhibited_pair_candidate or c01 or c02 or app_scope)
        if args.app_action:
            sequence = contract.app_pressure_preview(args.app_action, images[0]["sha256"])
            if args.dry_run:
                print(json.dumps(dict(run_id=args.run_id, action=args.app_action, images=images, release=RELEASE_TAG,
                                      **profile, sequence=sequence, recovery_reserve_s=contract.PILOT_RECOVERY_RESERVE_S,
                                      hil_pressure=pressure_trials.select(args.app_action).preview()), indent=2))
                return 0
        if args.dry_run:
            if args.production_service_candidate:
                print(json.dumps({"run_id": args.run_id, "suite": production_service.SUITE, "images": images,
                    **profile,
                    "release": RELEASE_TAG, "sequence": ["candidate SAFE", *production_service.CASES,
                    "same-image SAFE witness", "release SAFE"], "recovery_reserve_s": contract.PILOT_RECOVERY_RESERVE_S}, indent=2))
                return 0
            if args.envelope_candidate:
                print(json.dumps(dict(run_id=args.run_id, action="attended-2019", images=images, selector=2019,
                    sequence=["candidate SAFE", "confirm fixture", "SAFE probe", "2012 + 2013", "confirm long Z",
                              "2015 + 2016", "confirm standstill and inhibited power", "release SAFE"],
                    recovery_reserve_s=contract.PILOT_RECOVERY_RESERVE_S), indent=2))
                return 0
            if args.motion_candidate:
                print(json.dumps({"run_id": args.run_id, "action": "attended-2002", "images": images, "release": RELEASE_TAG,
                    "selector": 2002, "sequence": ["candidate SAFE", "SAFE motion probe", "home Z/X/Y",
                    "XY 400/100/200 with one rejected return post", "release SAFE"], "recovery_reserve_s": contract.PILOT_RECOVERY_RESERVE_S}, indent=2))
                return 0
            if args.app_mcu_candidate:
                print(json.dumps({"run_id": args.run_id, "suite": app_mcu_report.SUITE, "images": images,
                    "sequence": ["candidate SAFE", app_mcu_report.RECONNECT, app_mcu_report.CLEAR,
                                 "same-image SAFE witness", "release SAFE"], "recovery_reserve_s": contract.PILOT_RECOVERY_RESERVE_S}, indent=2))
                return 0
            if args.open_air_candidate:
                print(json.dumps({"run_id": args.run_id, "action": "attended-2104", "images": images, "release": RELEASE_TAG,
                    "selector": 2149, "train_count": args.pressure_trains, **profile,
                    "staged_home": args.staged_home,
                    "reduced_home_channels": (["refuel", "print"][:args.pressure_trains] if args.reduced_home else []),
                    "sequence": ["candidate SAFE", *(["SAFE selector probe",
                    ("home both, " + contract.staged_description(args.staged_home)
                     if args.staged_home else "home both regulators and run open-air 2104"), "verify idle, export and check samples and events"] * args.pressure_trains),
                    "release SAFE"], "recovery_reserve_s": contract.PILOT_RECOVERY_RESERVE_S}, indent=2))
                return 0
            print(json.dumps({"run_id": args.run_id, "phases": STEPS, "images": images, "release": RELEASE_TAG,
                              **({"selector": 1049, "sequence": ["candidate SAFE", "count-only pressure diagnostic", "release SAFE"]}
                                 if args.pressure_candidate else {"legacy": LEGACY, "primary_limit_s": 0.75 * LEGACY["receipt_s"]})}, indent=2))
            return 0
        return execute(args, parent, started=started, started_utc=started_utc)
    except (ValueError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
