"""Offline comparisons for ordinary FULL 2002 and fresh-home cycles 2214/2215.

The original summary cannot supply the individual samples. Only compare a
detailed observation when it was collected independently of the summary.
"""

from dataclasses import dataclass

from ..analyzers import analyze_report
from ..manifest import load_manifest
from .comparisons import compare_motion


def _uint(value):
    return type(value) is int and 0 <= value <= 0xffffffff


def _metrics(row, name, keys):
    values = row["metrics"]
    if (row["name"] not in (name, name[:32]) or type(row["pass"]) is not bool or "gate" in values
            or not all(_uint(values.get(key)) for key in keys)):
        raise ValueError(f"Incomplete or gated {name} measurement")
    return values


def _motion(row):
    values = _metrics(row, "motion_absolute_move_bounds_full",
                      ("target_x", "target_y", "target_z", "final_error_steps", "bound_violation"))
    if (row["test_id"] != 2002 or (values["target_x"], values["target_y"], values["target_z"]) != (400, 400, 0)
            or values["bound_violation"] not in (0, 1)
            or row["pass"] and (values["bound_violation"] or values["final_error_steps"] > 4)):
        raise ValueError("Unmatched 2002 target or contradictory passing result")
    return values


def check_motion(row, reference, outbound, returned, *, feed_hz, route):
    """Compare three retired XY observations. Excludes SAFE and Developer head-free legs."""
    metrics = _motion(row)
    observed = compare_motion(reference, outbound, returned, feed_hz=feed_hz, route=route)
    if (observed.final_error_steps, int(observed.bound_violation), observed.passed) != (
            metrics["final_error_steps"], metrics["bound_violation"], row["pass"]):
        raise ValueError("2002 endpoint result disagrees with the firmware")
    return observed


def _cycle(row):
    number = row["test_id"]
    channel = {2214: "print", 2215: "refuel"}[number]
    rule = load_manifest("pressure_regulator_v1").analysis_rules[str(number)]
    metrics = _metrics(row, f"pressure_target_cycle_{channel}_factory", rule["metrics"])
    if (metrics["ch"] != channel[0] or metrics["home_to"]
            or metrics["slew"] != 1 or metrics["cap_hz"] != 16000):
        raise ValueError(f"Unmatched channel, home or slew for {number}")
    if row["pass"] and (any(metrics[key] for key in ("timeout", "guard", "ready_miss"))
                        or metrics["motor_abs_max"] >= 80000 or metrics["motor_delta_max"] >= 50000):
        raise ValueError("Passing cycle contradicts execution or travel guard")
    return metrics


def inspect_full(report):
    """Screen legacy aggregate rows only. Preserve failures anywhere in the source."""
    run, rows = report["run_id"], report["results"]
    if (not _uint(run) or not run or report["profile"] != "FULL" or report["aborted"] is not False
            or not rows or any(type(r["pass"]) is not bool or r.get("run_id", run) != run
                               or not _uint(r.get("run_id", run)) or not _uint(r["test_id"]) for r in rows)):
        raise ValueError("Expected a complete single-run FULL report")
    passed = sum(r["pass"] for r in rows)
    expected = dict(total=len(rows), passed=passed, failed=len(rows) - passed)
    if report["summary"] != expected or not all(_uint(x) for x in report["summary"].values()):
        raise ValueError("Incomplete FULL result counts")
    ids = [r["test_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate FULL row")
    findings = {}
    review = []
    failures = [f"Original failure {r['test_id']}" for r in rows if not r["pass"]]
    failures += [f"Host check {c['name']}" for c in report.get("host_checks", []) if c["pass"] is not True]
    if 2002 in ids:
        if tuple(ids) != load_manifest("factory_acceptance_v3").expected_test_ids:
            raise ValueError("Expected the ordinary FULL factory inventory for 2002")
        if not rows[ids.index(2001)]["pass"]:
            raise ValueError("The home prerequisite failed, so no 2002 endpoint was measured")
        findings[2002] = _motion(rows[ids.index(2002)])
    if {2214, 2215}.intersection(ids):
        manifest = load_manifest("pressure_regulator_v1")
        if tuple(ids) != manifest.expected_test_ids:
            raise ValueError("Expected the full fresh-home pressure suite")
        for number in (2214, 2215):
            findings[number] = _cycle(rows[ids.index(number)])
        checks = analyze_report(report, manifest, {})
        for item in checks["metric_evaluations"]:
            if item["test_id"] in (2214, 2215) and item["status"] != "pass":
                destination = failures if item["status"] == "fail" else review
                destination.append(f"{item['test_id']} {item['message']}")
    if not findings:
        raise ValueError("No comparable motion or pressure result")
    return dict(run_id=run, source_counts=expected, summary_only=findings, failures=failures, review=review)


@dataclass(frozen=True)
class Transition:
    ordinal: int
    target: int
    start_raw: int
    final_raw: int
    extreme_raw: int  # Peak on an upward transition, trough on a downward one
    settle_ms: int
    motor_abs_max: int
    motor_delta_max: int
    position: int
    accepted: bool


def pressure_cycle_targets(baseline):
    """Expand the factory sequence into adjacent targets. No machine access."""
    if type(baseline) is not int or not 1638 <= baseline <= 4259:
        raise ValueError("Expected a baseline in the 0 to 3 psi comparison range")
    current = baseline
    # 1, 2 and 3 psi in the fixture's native sensor counts.
    goals = (3386,) + (2512, 3386, 4259, 3386) * 3 + (baseline,)
    for goal in goals:
        while abs(current - goal) > 874:
            current += 874 if current < goal else -874
            yield current
        current = goal
        yield goal


def check_cycle(row, steps, *, baseline, channel, home_ok):
    """Recompute one complete, normally executed cycle from per-transition witnesses."""
    metrics = _cycle(row)
    if home_ok is not True or channel != metrics["ch"] or row["pass"] is not True:
        raise ValueError("Only a successful same-channel fresh-home run can enter this comparison")
    steps = tuple(steps)
    targets = tuple(pressure_cycle_targets(baseline))
    first = targets.index(3386) + 1
    if len(steps) != len(targets):
        raise ValueError("Missing or extra pressure transition")
    expected = dict(ch=channel, slew=1, cap_hz=16000, home_to=0, ready_miss=0, timeout=0, guard=0,
                    max_jump=0, settle_max_ms=0, err_max=0, motor_abs_max=0, motor_delta_max=0,
                    over=0, under=0)
    previous = baseline
    for i, (step, target) in enumerate(zip(steps, targets, strict=True)):
        if (not _uint(step.ordinal) or step.ordinal != i or not _uint(step.target) or step.target != target
                or step.accepted is not True or type(step.position) is not int
                or not all(_uint(n) for n in (step.settle_ms, step.motor_abs_max, step.motor_delta_max))
                or not all(_uint(n) and n <= 16383 for n in (step.start_raw, step.final_raw, step.extreme_raw))
                or step.motor_abs_max >= 80000 or step.motor_delta_max >= 50000 or abs(step.position) >= 80000):
            raise ValueError(f"Invalid, incomplete or guarded transition {i}")
        expected["max_jump"] = max(expected["max_jump"], abs(target - previous))
        previous = target
        for key, value in (("settle_max_ms", step.settle_ms), ("err_max", abs(step.final_raw - target)),
                           ("motor_abs_max", step.motor_abs_max), ("motor_delta_max", step.motor_delta_max)):
            expected[key] = max(expected[key], value)
        # Restore updates execution, settling, error and travel only.
        if i < first + 12:
            if step.start_raw <= target:
                expected["over"] = max(expected["over"], step.extreme_raw - target)
            else:
                expected["under"] = max(expected["under"], target - step.extreme_raw)
    for key, offset in (("low_dn_span", 0), ("high_up_span", 2)):
        positions = [steps[first + offset + 4 * i].position for i in range(3)]
        expected[key] = max(positions) - min(positions)
    for key, value in expected.items():
        if metrics[key] != value:
            raise ValueError(f"{key} expected {value}, recorded {metrics[key]}")
    return expected
