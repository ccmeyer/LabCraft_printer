"""Replay-only comparisons. None of these functions grants a new hardware route."""

from dataclasses import dataclass, replace
from types import MappingProxyType

from ..app_mcu_report import STATUS_FIELDS
from .cases import test_valve_summary


@dataclass(frozen=True)
class ValveRow:
    test_id: int
    passed: bool
    metrics: MappingProxyType


@dataclass(frozen=True)
class ValveRun:
    run_id: int
    image_sha256: str
    rows: tuple[ValveRow, ...]

    def result(self, test_id):
        (one,) = (row for row in self.rows if row.test_id == test_id)
        return one


def compare_valves(report, *, selector, run_id, image_sha256):
    """Use the campaign binding for the selector and image omitted by run_selftest."""
    if not __debug__:
        raise ValueError("Python assertions disabled")
    if (len(image_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in image_sha256)
            or report.get("image_sha256", image_sha256) != image_sha256 or report.get("selector", selector) != selector):
        raise ValueError("Missing or conflicting valve image or selector")
    rows = report["results"]
    passed = sum(row["pass"] is True for row in rows)
    if (selector != 2499 or type(run_id) is not int or run_id <= 0 or report["run_id"] != run_id
            or report["profile"] != "FULL" or report["aborted"] is not False
            or any(type(row["pass"]) is not bool or row.get("run_id", run_id) != run_id for row in rows)
            or report["summary"] != dict(passed=passed, failed=len(rows)-passed, total=len(rows))):
        raise ValueError("Incomplete or mixed valve characterization")
    names = {2473: "valve_char_print_2psi_repeat_linearity", 2474: "valve_char_refuel_2psi_repeat_linearity",
             2475: "valve_char_channel_balance_2psi"}
    selected = [row for row in rows if row["test_id"] in names]
    if [r["test_id"] for r in selected] != list(names):
        raise ValueError("Expected exactly one ordered 2473/2474/2475 set")
    observed = []
    for row, channel in zip(selected, ("p", "r", None), strict=True):
        metrics = row["metrics"]
        # DiagnosticResultEmitter caps a result name at 32 ASCII bytes.
        name = names[row["test_id"]]
        if (row["name"] not in (name, name[:32]) or "gate" in metrics or metrics["home_to"] != 0
                or metrics["psi"] != 2000 or metrics["rep"] != 10 or metrics.get("ch") != channel):
            raise ValueError("Ineligible valve row, preserve original home or prerequisite failure")
        for key in ("pulses", "timeout", "ready", "fresh_to", "sc", "ec"):
            if type(metrics[key]) is not int or metrics[key] < 0:
                raise ValueError(f"Invalid valve metric {key}")
        observed.append(ValveRow(row["test_id"], row["pass"], MappingProxyType(dict(metrics))))
    run = ValveRun(run_id, image_sha256, tuple(observed))
    test_valve_summary(run)
    return run  # 2475 can still be a failed firmware result


@dataclass(frozen=True)
class MotionResult:
    final_error_steps: int
    bound_violation: bool
    passed: bool


def compare_motion(reference, outbound, returned, *, feed_hz, route):
    """Synthetic, consecutive retired XY positions for ordinary FULL case 2002."""
    if route != "coordinated_xy" or type(feed_hz) is not int or feed_hz != 4000:
        raise ValueError("Unmatched motion routing or speed")
    if (type(reference["Last_retired"]) is not int or not 0 <= reference["Last_retired"] <= 0xfffffffd
            or not isinstance(reference["generation"], str) or not reference["generation"]):
        raise ValueError("Invalid reference or sequence rollover")
    positions = []
    previous_rx = 0
    for offset, row in enumerate((reference, outbound, returned)):
        seq = reference["Last_retired"] + offset
        if (row["generation"] != reference["generation"]
                or type(row["rx"]) is not int or row["rx"] <= previous_rx
                or any(type(row[k]) is not int or row[k] != seq for k in STATUS_FIELDS[1:5])
                or any(type(row[k]) is not int or not -(2**31) <= row[k] < 2**31 for k in ("X", "Y"))):
            raise ValueError("Stale, incomplete or unconfirmed XY endpoint")
        positions.append((row["X"], row["Y"]))
        previous_rx = row["rx"]
    home, target, back = positions
    error = max(abs(actual - expected) for actual, expected in zip(target + back, (400, 400) + home))
    violation = any(not 0 <= coord <= 450 for coord in target + back)
    return MotionResult(error, violation, not violation and error <= 4)


@dataclass(frozen=True)
class Well:
    well_id: str
    receipt: object
    saved_result: object
    completion_credits: int
    added: int
    reviewed: bool


@dataclass(frozen=True)
class TrackedRun:
    observed: Well
    following_well_dispatches: int

    def well(self, well_id):
        if well_id != self.observed.well_id:
            raise KeyError(well_id)
        return self.observed


def compare_well(before, receipts, checkpoint, progress_wells, *, completion_credits, following_well_dispatches):
    """Compare one app-bound command with a parsed M5 or M6B checkpoint and progress.

    The caller supplies a single-intent dispatch checkpoint and decoded DispenseResult
    objects, plus counts observed independently in the app event stream.
    """
    from ExecutionResumeStore import progress_fingerprint

    if any(getattr(before, key) != getattr(checkpoint, key) for key in ("plan_id", "plan_revision", "session_id")):
        raise ValueError("Wrong experiment, revision or app session")
    (dispatched,) = before.intents
    if (not dispatched.dispense or dispatched.dispense.result or dispatched.status != "pending"
            or not receipts or any(r != receipts[0] for r in receipts)
            or any(type(n) is not int or n < 0 for n in (completion_credits, following_well_dispatches))):
        raise ValueError("Missing or conflicting tracked dispense evidence")
    result = receipts[0]
    if (result.session, result.sequence, result.requested) != (
            dispatched.dispense.session, dispatched.command_seq32, dispatched.commanded_droplets):
        raise ValueError("Wrong dispense session, sequence or count")
    candidates = [(intent, False) for intent in (*checkpoint.intents, checkpoint.last_dispense) if intent]
    candidates.extend((entry.intent, True) for entry in checkpoint.reviews if entry.plan_revision == before.plan_revision)
    ((saved, reviewed),) = [(i, reviewed) for i, reviewed in candidates if i.intent_id == dispatched.intent_id]
    if (not saved.dispense or saved.dispense.result != result
            or replace(saved, status="pending", completed_at_utc=None,
                       dispense=replace(saved.dispense, result=None)) != dispatched
            or checkpoint.progress_sha256 != progress_fingerprint(progress_wells)):
        raise ValueError("Checkpoint does not match dispatch, receipt or progress")
    completed = result.success and not reviewed
    if (reviewed and (result.phase != "boundary" or saved.status != "pending")
            or (saved.status == "completed") != completed or completion_credits != int(completed)
            or (not completed and following_well_dispatches)):
        raise ValueError("Unexpected completion credit or subsequent dispatch")
    added = progress_wells[saved.well_id]["reagents"][saved.stock_id]["added_droplets"]
    expected = saved.baseline_added + (result.print_completed if completed or reviewed else 0)
    if type(added) is not int or added != expected:
        raise ValueError(f"Expected {expected} durable droplets, observed {added}")
    return TrackedRun(Well(saved.well_id, result, saved.dispense.result, completion_credits, added, reviewed),
                      following_well_dispatches)
