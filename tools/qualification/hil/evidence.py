"""Read one saved simulation or attended pressure campaign without modifying it."""

import hashlib
import json

from ... import hil_pilot_contract as contract, pressure_performance_log
from .. import app_pressure_report as reference
from ..app_mcu_report import evidence_bytes
from .replay import ANALYZER, assess


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("Duplicate JSON key in evidence")
    return result


def _load(path, report):
    raw = path.read_bytes()
    report["inputs"][path.name] = _sha(raw)
    return json.loads(raw, object_pairs_hook=_unique)


def _archive(folder, plan, report):
    if not plan.action:
        raise ValueError("This plan is simulation only")
    (path,) = folder.glob(f"{plan.action}/*/roundtrip.json")
    outer = _load(path, report)
    timing = _load(folder / "timing.json", report)
    remote = outer["remote_roundtrip"]
    key = plan.action.replace("-", "_")
    probe = remote[key]
    app = probe["app_report"]
    bound = app["binding"]
    witness = probe["qualification_raw"]
    stages = remote["stages"]
    report.update(source="archived", original=app["status"], transaction=app["session"],
                  candidate=bound["commit"], image=bound["image"])
    from ...lc001_restore_dfu import RELEASE
    version, build, startup = contract.app_recording_evidence(
        remote, plan.action, bound["image"], RELEASE, timing.get("final_released_state_sha256"))
    if version in (2, 3, 4) or "hil" in bound or "hil" in timing or "hil_pressure" in outer:
        # Historical campaigns have neither field. New ones must agree on the
        # original case and check identity even when replaying a revised check.
        identity = bound["hil"]
        if (evidence_bytes(identity) != evidence_bytes(outer["hil_pressure"])
                or type(identity["schema"]) is not int or identity["schema"] != 1 or identity["case"] != plan.name
                or type(identity["check_revision"]) is not int or type(identity["revision"]) is not int
                or identity["revision"] != report["revision"] or identity["plan_sha256"] != report["plan_sha256"]):
            raise ValueError("Archived pressure plan or assessment binding differs")
        if version in (2, 3, 4):
            if evidence_bytes(startup["passive_startup"]) != evidence_bytes(timing.get("passive_startup")):
                raise ValueError("Archived candidate startup evidence differs")
        if timing["status"] == "failed" and "hil" not in timing:
            # A recorder refusal happens before the runner can publish either
            # summary. Still bind the receipts and recheck the raw inputs.
            if ("performance" in timing or not isinstance(timing.get("error"), str)
                    or not timing["error"].strip() or identity["check"] != report["check"]
                    or identity["check_revision"] != report["check_revision"]):
                raise ValueError("Incomplete failed pressure assessment")
            report["original_assessment"] = dict(identity=identity, status="failed", error=timing["error"])
            if "pressure_rejection" in timing:
                report["original_assessment"]["pressure_rejection"] = timing["pressure_rejection"]
        else:
            if "hil" not in timing or "performance" not in timing or "pressure_rejection" in timing:
                raise ValueError("Incomplete archived pressure assessment")
            result = timing["hil"]
            if (evidence_bytes(identity) != evidence_bytes(result["identity"])
                    or identity["check"] != result["check"] or bool(result["review"]) != (result["status"] == "review")
                    or result["app_sha256"] != probe["app_report_sha256"]
                    or result["recorder_sha256"] != timing["performance"]["sha256"]
                    or result["status"] != timing["status"] or result["status"] not in ("passed", "review")):
                raise ValueError("Archived pressure plan or assessment binding differs")
            if version in (2, 3, 4):
                session = timing["performance"]["sessions"][1]
                if (result["peak_windows"] != session["peak_windows"]
                        or result["critical_max_us"] != session["critical_max_us"]):
                    raise ValueError("Inconsistent archived peak or cost evidence")
            report["original_assessment"] = dict(identity=identity, analyzer=result["analyzer"],
                                                 status=result["status"], review=result["review"])
    elif timing["status"] != "passed":
        raise ValueError("Incomplete archived pressure campaign")
    if (any(d["status"] != "passed" for d in (outer, remote, probe, app))
            or any(d["action"] != plan.action for d in (outer, remote, bound))
            or not (timing["run_id"] == outer["transaction_id"] == remote["transaction_id"] == app["session"])
            or not (timing[key + "_candidate"] == stages[0]["source_commit"] == bound["commit"])
            or stages[0]["artifact_sha256"] != bound["image"]
            or bound["machine_uuid"] != contract.LC001_MACHINE_UUID
            or bound["safe_run"] != probe["prior_run_id"]
            or not (bound["suite"] == app["suite"] == reference.SUITE)
            or _sha(evidence_bytes(app)) != probe["app_report_sha256"]
            or probe["cleanup_unverified"] is not False or probe["flash_count"] != 0
            or contract.safe_boot_count(witness) != probe["mcu_boot_count"]
            or witness["summary"] != {"passed": 30, "failed": 0, "total": 30}
            or [s["role"] for s in stages] != ["candidate-1", "released-restore"]
            or any(s["safe_validation"]["result_count"] != 30 for s in stages)
            or remote["final_evidence_verified"] is not True or remote["final_firmware_role"] != "released"
            or remote["bench_exit"]["result"]["restored"] is not True or remote["postflight"]["processes"]
            or remote["firmware_state_after"]["sha256"] != timing["final_released_state_sha256"]
            or outer["pre_invariant_sha256"] != outer["post_invariant_sha256"]):
        raise ValueError("Unverified archived pressure session, image, witness or restoration")
    checks = app["host_checks"]
    if checks != timing[key] or witness["host_checks"][-len(checks):] != checks:
        raise ValueError("Conflicting archived host checks")
    ids = [probe["prior_run_id"], app["events"][0]["seq"], witness["run_id"]]
    return app["events"], ids, checks, timing.get("performance"), version, build, timing.get("hil")


def _interrupted(folder, plan, report):
    """Describe a failed simulation. Never run acceptance checks on a partial trace."""
    report["check"] = "interrupted-pressure-v1"
    if (folder / "simulation.json").exists() or (folder / "timing.json").exists():
        raise ValueError("Mixed incomplete and complete evidence")
    saved = _load(folder / "incomplete.json", report)
    if (saved["source"] != "synthetic" or saved["case"] != plan.name
            or saved.get("plan_sha256") != report["plan_sha256"]
            or saved["operation"] not in {"initial", *(s.expected.name for s in plan.stages)}
            or not isinstance(saved["primary_failure"], str) or not saved["primary_failure"]):
        raise ValueError("Unverified interrupted simulation")
    diagnostic = dict(operation=saved["operation"], primary_failure=saved["primary_failure"],
                      cleanup="unverified")
    report.update(source="synthetic", error=saved["primary_failure"], diagnostic=diagnostic)
    if "cleanup_failure" in saved:
        if not isinstance(saved["cleanup_failure"], str) or not saved["cleanup_failure"]:
            raise ValueError("Invalid cleanup failure")
        diagnostic.update(cleanup="failed", cleanup_failure=saved["cleanup_failure"])
        return report
    controls = [e for e in saved["events"] if e["kind"] != "status"]
    kinds = ["tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
    tail = controls[-3:]
    if ([e["kind"] for e in tail] == kinds
            and not any(e["kind"] in kinds or e["case"] == "close" for e in controls[:-3])
            and 0 <= tail[0]["seq"] <= 0xffffffff
            and all(e["case"] == "close" and type(e["seq"]) is int and e["seq"] == tail[0]["seq"]
                    for e in tail)
            and type(tail[1]["rx"]) is int and type(tail[2]["rx"]) is int and 0 < tail[1]["rx"] < tail[2]["rx"]):
        diagnostic["cleanup"] = "shutdown_acknowledged"
    return report


def replay(case, folder):
    report = dict(analyzer=ANALYZER, case=case.name, revision=case.revision,
                  check_revision=case.check_revision, status="failed",
                  authority="offline only", inputs={}, reference="unchecked", review=[])
    try:
        if not __debug__:
            raise ValueError("Python assertions disabled, remove -O or PYTHONOPTIMIZE")
        if not callable(case.check):
            raise ValueError("Missing independent pressure check")
        report["check"] = case.check.__name__
        plan = case.plan()
        report["plan_sha256"] = _sha(evidence_bytes(plan.preview()))
        if (folder / "incomplete.json").exists():
            return _interrupted(folder, plan, report)
        if (folder / "simulation.json").exists():
            report["source"] = "synthetic"
            if (folder / "timing.json").exists():
                raise ValueError("Mixed simulation and archived evidence")
            saved = _load(folder / "simulation.json", report)
            if (saved["source"] != "synthetic" or saved["case"] != case.name or saved["revision"] != case.revision
                    or saved["plan_sha256"] != report["plan_sha256"]):
                raise ValueError("Wrong simulation case or revision")
            events, ids, original = saved["events"], saved["ids"], None
            expected = {"sha256": saved["log_sha256"]}
            version = saved.get("recorder_version", 1)
            build = archived = None
            if version == 4:
                from .attended import select
                build = (saved["image"], saved["build_stamp"])
                if (build != contract.SHUTDOWN_REVIEW_BUILD or select(plan.action).plan != plan
                        or ids != [11, events[0]["seq"], 12]):
                    raise ValueError("Wrong v4 simulation build, plan or sessions")
                if plan.action == reference.STARTUP and ("pulses_sha256" in saved or (folder / "pulses.json").exists()):
                    raise ValueError("Unexpected pulse trace for startup")
                report.update(image=build[0], build_stamp=build[1])
            elif "image" in saved or "build_stamp" in saved:
                raise ValueError("Unexpected simulation recorder identity")
        else:
            events, ids, original, expected, version, build, archived = _archive(folder, plan, report)

        log = folder / "pressure-performance.log"
        report["inputs"][log.name] = _sha(log.read_bytes())
        if plan.action:
            report["reference"] = "failed"
            checks = reference.analyze(events, plan.action)
            report["reference"] = "passed"
        else:
            checks = reference._analyze_steps(events, None, tuple(s.expected for s in plan.stages))
            report["reference"] = "no attended equivalent"
        report["checks"] = checks
        if original is not None and original != checks:
            raise ValueError("Recalculated stages disagree with archived checks")
        original_result = report.get("original_assessment", {})
        try:
            if plan.action:
                log_data = pressure_performance_log.verify_app(log, ids, plan.action, recorder_version=version,
                                                                recorder_build=build)
            else:
                log_data = pressure_performance_log.verify(log, ids, app_pairs=0, recorder_version=version)
        except pressure_performance_log.RejectedSamples as exc:
            if exc.evidence["sha256"] != report["inputs"][log.name]:
                raise ValueError("Recorder changed during replay") from exc
            if expected is not None and expected["sha256"] != exc.evidence["sha256"]:
                raise ValueError("Recorder differs from saved evidence") from exc
            if version in (3, 4) and report["source"] == "archived" and "pressure_rejection" not in original_result:
                raise ValueError(f"Missing archived v{version} rejection evidence") from exc
            if "pressure_rejection" in original_result:
                if evidence_bytes(original_result["pressure_rejection"]) != evidence_bytes(exc.evidence):
                    raise ValueError("Recorder differs from archived rejection") from exc
            report["pressure_rejection"] = exc.evidence
            report["recorder_digest_bound"] = expected is not None or "pressure_rejection" in original_result
            raise
        if original_result.get("status") == "failed":
            raise ValueError("Original pressure failure cannot be cleared by replay: " + original_result["error"])
        synthetic = report["source"] == "synthetic"
        if synthetic and (version in (2, 3) or (version == 4 and plan.action == reference.SUSTAINED)):
            from .peaks import compare_trace
            trace = _load(folder / "pulses.json", report)
            if plan.action != reference.SUSTAINED or report["inputs"]["pulses.json"] != saved["pulses_sha256"]:
                raise ValueError("Unbound synthetic peak reference")
            compare_trace(log_data["sessions"][1], trace)
            report["trace_comparison"] = "matched synthetic pulses"
        if (log_data["sha256"] != expected["sha256"] or log_data["sha256"] != report["inputs"][log.name]
                or (original is not None and log_data["sessions"] != expected["sessions"])):
            raise ValueError("Recorder differs from saved evidence")
        result = assess(case, plan, events, checks, log_data, synthetic=synthetic,
                        legacy_fixture=synthetic and version in (2, 3))
        if archived is not None and version == 4:
            if (evidence_bytes(archived["recorder"]) != evidence_bytes(result["recorder"])
                    or expected["capture_bytes"] != log_data["capture_bytes"]):
                raise ValueError("Archived v4 recorder summary differs")
        report.update(result)
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, AssertionError) as exc:
        report["error"] = f"{type(exc).__name__} {exc}".strip()
    return report
