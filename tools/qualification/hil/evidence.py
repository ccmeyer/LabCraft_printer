"""Read one saved simulation or attended pressure campaign without modifying it."""

from dataclasses import asdict
import hashlib
import json
import traceback

from ... import hil_pilot_contract as contract, pressure_performance_log
from .. import app_pressure_report as reference
from ..app_mcu_report import evidence_bytes
from .replay import observations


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
    if (any(d["status"] != "passed" for d in (timing, outer, remote, probe, app))
            or any(d["action"] != plan.action for d in (outer, remote, bound))
            or not (timing["run_id"] == outer["transaction_id"] == remote["transaction_id"] == app["session"])
            or not (timing[key + "_candidate"] == stages[0]["source_commit"] == bound["commit"])
            or not (contract.M45_RECORDER_IMAGE == stages[0]["artifact_sha256"] == bound["image"])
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
    return app["events"], ids, checks, timing["performance"]


def replay(case, folder):
    report = dict(analyzer="hil-3.1", case=case.name, revision=case.revision,
                  check_revision=case.check_revision, status="failed",
                  authority="offline only", inputs={}, reference="unchecked", review=[])
    try:
        if not __debug__:
            raise ValueError("Python assertions disabled, remove -O or PYTHONOPTIMIZE")
        plan = case.plan()
        report["plan_sha256"] = _sha(evidence_bytes(plan.preview()))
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
        else:
            events, ids, original, expected = _archive(folder, plan, report)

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
        pairs = reference.PAIRS if plan.action == reference.SUSTAINED else 0
        log_data = pressure_performance_log.verify(log, ids, app_pairs=pairs)
        if (log_data["sha256"] != expected["sha256"] or log_data["sha256"] != report["inputs"][log.name]
                or (original is not None and log_data["sessions"] != expected["sessions"])):
            raise ValueError("Recorder differs from saved evidence")
        run, peaks, review = observations(plan, events, checks, log_data["sessions"][1],
                                         synthetic=report["source"] == "synthetic")
        report.update(observed=asdict(run), peaks_us=peaks, review=review, check=case.check.__name__)
        try:
            outcome = case.check(run)
            if outcome is not None:
                raise ValueError("Checks must assert and return None")
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            report["error"] = f"{report['check']} line {frame.lineno} {frame.line} {exc}".strip()
            return report
        report["status"] = "review" if review else "passed"
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, AssertionError) as exc:
        report["error"] = f"{type(exc).__name__} {exc}".strip()
    return report
