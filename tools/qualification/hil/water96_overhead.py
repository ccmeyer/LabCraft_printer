"""Retrospective Water96 comparison. Never starts a session or changes its verdict."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re

from tools import hil_pilot_contract as contract
from tools.pi_hil_session import hil_report_sha256
from . import diagnostic_snapshots as snapshots
from .batch import require
from .evidence import _unique
from .telemetry_report import summarize
from .water96_replay import replay_water96


def _receipt(root, report, mode):
    remote = report["remote_roundtrip"]
    trial = remote["operator_array"]
    session = report["transaction_id"]
    require(report.get("array_diagnostics") == trial.get("array_diagnostics") == mode
            and remote["performance"].get("array_diagnostics") == mode,
            f"Expected explicit {mode} Water96 recording")
    # The owner records bench exit after sealing the Pi session. Check it separately below.
    require(hil_report_sha256({k: v for k, v in remote.items() if k != "bench_exit"}) == remote["report_sha256"],
            "Pi report digest mismatch")
    require(report["schema_name"] == "labcraft.pi_development_firmware_roundtrip"
            and remote["schema_name"] == "labcraft.pi_development_firmware_remote_roundtrip"
            and report["schema_version"] == remote["schema_version"] == 1
            and report["action"] == remote["action"] == "attended-array"
            and report["status"] == remote["status"] == trial["status"] == "passed"
            and session and session == report["attended_array_id"] == remote["transaction_id"]
            == remote["windows_transaction_id"]
            and report["pre_invariant_sha256"] == report["post_invariant_sha256"],
            "Incomplete or mismatched Water96 roundtrip")
    candidate, = report["pilot_candidates"]
    revision = report["local"]["head"]
    require(re.fullmatch("[0-9a-f]{40}", revision) and report["local"]["clean"] is True
            and candidate["commit"] == revision == remote["preflight"]["development_worktree"]["head"]
            == remote["postflight"]["development_worktree"]["head"] == remote["stages"][0]["source_commit"]
            and candidate["sha256"] == remote["preflight"]["development_artifact_sha256"]
            == remote["stages"][0]["artifact_sha256"] == snapshots.M56_IMAGE
            and candidate["build_stamp"] == remote["stages"][0]["live_build_stamp"] == snapshots.M56_STAMP,
            "Expected one verified M56 revision")

    final = report["postflight_pi"]["firmware_state"]
    release = remote["preflight"]["released_artifact_sha256"]
    contract.verify_peak_restoration(remote, release, final["sha256"])
    require(remote["preflight"]["released_tag"] == "v1.3.1"
            and remote["preflight"]["released_tag_commit"] == contract.INHIBITED_TAG_COMMIT
            and release == contract.INHIBITED_RELEASE and final["valid"] is True
            and final["production_ready"] is True and final["role"] == "released",
            "Incomplete released postflight")
    for stage in remote["stages"]:
        safe, collector = stage["safe_validation"], stage["collector_evidence"]
        raw = (root / stage["role"] / "safe-report.json").read_bytes()
        require(safe["profile"] == "SAFE" and safe["status"] == "passed" and safe["result_count"] == 30
                and safe["run_id"] == collector["run_id"]
                and sha256(raw).hexdigest() == safe["report_sha256"] == collector["sha256"],
                "Missing or mismatched SAFE evidence")
    contract.check_array_receipt(trial)
    return remote, trial


def _metrics(trial, host):
    mcu = host["mcu"]
    times = {step["stage"]: step["boottime_s"] for step in trial["steps"]}
    metrics = dict(operator_ms=trial["elapsed_ms"],
                   calibration_ms=1000 * (times["calibrated"] - times["held"]),
                   print_ms=1000 * (times["printed"] - times["calibrated"]),
                   imaging_attempts=host["imaging"]["attempts"],
                   imaging_pairs=mcu["comparison"]["imaging_pairs"],
                   mcu_elapsed_ms=mcu["measured"]["elapsed_ms"],
                   mcu_minimum_heap_bytes=mcu["measured"]["minimum_heap_bytes"])
    dispense = host["commands"]["by_type"]["DISPENSE"]["sent_to_completed_ms"]
    credit = host["credits"]["credit_interval_ms"]
    require(dispense["count"] == 96 and credit["count"] == 95, "Incomplete host print timing")
    for name, timing in (("dispense", dispense), ("credit_interval", credit), ("status_gap", host["status"]["gaps_ms"])):
        for key in ("median", "p95", "max"):
            metrics[f"{name}_{key}_ms"] = timing[key]
    for name, peak in mcu["maxima_us"].items():
        metrics[f"mcu_{name}_max_us"] = peak
    require(all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in metrics.values()),
            "Invalid Water96 measurement")
    return metrics


def _run(path, mode):
    path = Path(path)
    raw = path.read_bytes()
    report = json.loads(raw, object_pairs_hook=_unique)
    remote, trial = _receipt(path.parent, report, mode)
    folder = path.parent / "operator-print"
    recorded = trial["water96"]
    name = recorded["experiment"]
    require(re.fullmatch(r"Water96(?:-[0-9]+)?", name), "Invalid Water96 experiment directory")
    measured = next(row for row in trial["steps"] if row["stage"] == "calibrated")
    replay = replay_water96(folder / "water96.jsonl", path.parent / name, measured=measured)
    require(replay == recorded, "Retained Water96 replay mismatch")

    session = report["transaction_id"]
    host = summarize(folder / "telemetry.jsonl", session=session, roundtrip=remote)
    mcu = host["mcu"]
    require(host.get("array_diagnostics") == mode and host["coverage"] == mcu["coverage"] == "complete"
            and host["sha256"] == remote["performance"]["sha256"] and mcu["image"] == snapshots.M56_IMAGE,
            "Missing or mismatched Water96 telemetry")
    stages = []
    if mode == "passive":
        require("diagnostics" not in host, "Unexpected diagnostic activity in passive recording")
    else:
        stages = [dict(stage=row["stage"], overhead=row["overhead"], review=row["review"])
                  for row in snapshots.require_checkpoints(host)]

    fixture = trial["fixture_sha256"]
    require(set(fixture) == {"Locations.json", "Obstacles.json", "Plates.json", "RegulatorProfiles.json", "Settings.json"}
            and all(re.fullmatch("[0-9a-f]{64}", value) for value in fixture.values()), "Incomplete fixture")
    workload = dict(image=mcu["image"], revision=report["local"]["head"], store_id=trial["store_id"],
                    fixture_sha256=fixture, frequency_hz=replay["frequency_hz"], credits=replay["credits"],
                    paused_credits=replay["paused_credits"], droplets=replay["total_droplets"])
    return workload, dict(transaction_id=session, roundtrip_sha256=sha256(raw).hexdigest(),
                          telemetry_sha256=host["sha256"], trace_sha256=replay["trace_sha256"],
                          array_diagnostics=mode, review=mcu["review"], stages=stages, metrics=_metrics(trial, host))


def compare(baseline, checkpoints):
    """Read two original Windows receipts and their adjacent collected evidence."""
    try:
        workload, first = _run(baseline, "passive")
        other, second = _run(checkpoints, "checkpoints")
        require(first["transaction_id"] != second["transaction_id"]
                and first["trace_sha256"] != second["trace_sha256"], "Expected distinct Water96 trials")
        require(workload == other, "Water96 revision, fixture or workload mismatch")
        require(first["metrics"].keys() == second["metrics"].keys(), "Different timing coverage")
        delta = {key: value - first["metrics"][key] for key, value in second["metrics"].items()}
    except (OSError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, StopIteration, RecursionError) as exc:
        raise ValueError(f"Invalid Water96 comparison evidence: {exc}") from exc
    return dict(schema="water96-overhead-v1", physical_qualification=False, workload=workload,
                baseline=first, checkpoints=second, delta=delta,
                limitations="Checkpoints minus passive for one pair. Calibration activity and scheduling can vary. "
                            "Separate host and MCU clocks. No causal attribution or acceptance threshold.")
