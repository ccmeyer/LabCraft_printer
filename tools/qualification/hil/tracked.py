"""Offline checks for tracked dispense evidence and saved array credits."""

from dataclasses import dataclass, replace
import json

from .batch import require
from .comparisons import compare_well
from .evidence import _unique


@dataclass(frozen=True)
class Snapshot:
    """Immutable copies of the three experiment files at a command boundary."""

    plan: bytes
    resume: bytes
    progress: bytes

    def decode(self):
        from ExecutionPlan import ExecutionPlan
        from ExecutionProgressStore import decode_execution_progress
        from ExecutionResumeStore import ExecutionResumeDocument, progress_fingerprint

        plan = ExecutionPlan.from_dict(json.loads(self.plan, object_pairs_hook=_unique))
        doc = ExecutionResumeDocument.from_dict(json.loads(self.resume, object_pairs_hook=_unique))
        payload = json.loads(self.progress, object_pairs_hook=_unique)
        wells = decode_execution_progress(plan, payload).progress_wells
        if (plan.plan_id, plan.plan_revision) != (doc.plan_id, doc.plan_revision):
            raise ValueError("Checkpoint belongs to another plan or revision")
        if doc.progress_sha256 != progress_fingerprint(wells):
            raise ValueError("Checkpoint and saved progress disagree")
        return plan, doc, wells


@dataclass(frozen=True)
class Dispatch:
    """Before send and after handling. Count callbacks and sends independently."""

    before: Snapshot
    after: Snapshot
    receipts: tuple[bytes, ...]  # Raw 0x59 values, including repeated reports
    credits: tuple[tuple[str, str, int], ...]  # well, stock, count
    following_well_dispatches: int

    def _check(self):
        from ExecutionPlan import ExecutionPlanState
        from ExecutionResumeStore import deterministic_intent_id

        if type(self.following_well_dispatches) is not int or self.following_well_dispatches not in (0, 1):
            raise ValueError("Expected zero or one following dispatch")
        plan, before, initial = self.before.decode()
        saved_plan, after, wells = self.after.decode()
        if plan != saved_plan or before.session_id != after.session_id:
            raise ValueError("Plan or experiment session changed during dispatch")
        if plan.state != ExecutionPlanState.ACTIVE or len(before.intents) != 1 or before.state != "printing":
            raise ValueError("Expected a single active intent")
        intent, = before.intents
        binding = intent.dispense
        stock, = (s for s in plan.stocks if s.stock_id == intent.stock_id)
        well, = (w for w in plan.wells if w.well_id == intent.well_id)
        target, = (d.target_dispenses for d in well.dispenses if d.stock_id == stock.stock_id)
        baseline = initial[well.well_id]["reagents"][stock.stock_id]["added_droplets"]
        source = f"{before.session_id}/{len(before.reviews)}" if before.reviews else before.session_id
        expected_id = deterministic_intent_id(
            source, plan_revision=plan.plan_revision, well_id=well.well_id, reaction_id=well.reaction_id,
            stock_id=stock.stock_id, baseline_added=baseline, commanded_droplets=target - baseline)
        if (not binding or binding.result or intent.status != "pending" or intent.intent_id != expected_id
                or (before.active_stock_id, before.printer_head_id) != (stock.stock_id, stock.printer_head_id)
                or (binding.printer_head_id, binding.calibration_record_key, binding.effective_volume_nL)
                != (stock.printer_head_id, stock.calibration_record_key, stock.effective_volume_nL)
                or (intent.reaction_id, intent.baseline_added, intent.commanded_droplets)
                != (well.reaction_id, baseline, target - baseline)):
            raise ValueError("Dispatch differs from the saved well, stock, calibration or outstanding count")
        for wid, row in initial.items():
            for sid, reagent in row["reagents"].items():
                if (wid, sid) != (well.well_id, stock.stock_id) and (
                        wells[wid]["reagents"][sid]["added_droplets"] != reagent["added_droplets"]):
                    raise ValueError("Another allocation changed during the dispense")
        if any(credit != (well.well_id, stock.stock_id, intent.commanded_droplets) for credit in self.credits):
            raise ValueError("Credit for the wrong well, stock or count")
        return before, after, wells

    def replay(self):
        """A complete comparison requires an actual receipt, even for zero starts."""
        from DispenseResult import DispenseResult

        before, after, wells = self._check()
        results = tuple(DispenseResult.decode(raw) for raw in self.receipts)
        if not results or None in results:
            raise ValueError("Missing or invalid terminal receipt")
        run = compare_well(before, results, after, wells, completion_credits=len(self.credits),
                           following_well_dispatches=self.following_well_dispatches)
        reviewed = run.observed.reviewed
        if (after.reviews[:len(before.reviews)] != before.reviews
                or len(after.reviews) != len(before.reviews) + int(reviewed)):
            raise ValueError("Unexpected change in review history")
        if run.observed.completion_credits:
            if len(after.intents) != self.following_well_dispatches:
                raise ValueError("Next dispatch and saved intents disagree")
        elif after.last_dispense != before.last_dispense or len(after.intents) != int(not reviewed):
            raise ValueError("Interrupted command advanced the checkpoint")
        return run

    def check_unresolved(self):
        """Check containment only. Absence of a result cannot establish delivery."""
        before, after, _ = self._check()
        if (self.receipts or self.credits or self.following_well_dispatches != 0
                or before.intents != after.intents or before.reviews != after.reviews
                or before.last_dispense != after.last_dispense or before.progress_sha256 != after.progress_sha256
                or after.state not in {"printing", "uncertain"}):
            raise ValueError("Unresolved dispense lost evidence or advanced")


def _clean_checkpoint(doc):
    return (doc.state == "clean" and doc.active_stock_id is None and doc.printer_head_id is None
            and not (doc.intents or doc.reviews))


def check_completion(last, parked):
    active, before, progress = last.decode()
    complete, after, final = parked.decode()
    require(complete.state.value == "completed" and complete == replace(
        active, plan_revision=active.plan_revision + 1, state=complete.state,
        updated_at_utc=complete.updated_at_utc),
        "Changed or unfinished plan at park")
    require(progress == final and before.session_id == after.session_id and _clean_checkpoint(after)
            and not after.last_dispense, "Changed progress at park")


def expected_frame(command, sequence=0, p1=0, p2=0, p3=0):
    """Compare against the Production wire format independently of the app encoder."""
    from ... import run_selftest
    from ..gripper_refresh_production import _command_tlvs

    code = {"DISPENSE": 0x22, "PAUSE": 0xF0, "RESUME": run_selftest.CMD_RESUME}[command]
    return run_selftest.build_control(code, sequence & 0xff, sequence, _command_tlvs(p1, p2, p3))


def verify_pass_credits(initial, dispatches, reopened, *, session, frequency_hz, truncated):
    """Check a fresh, single-stock pass against its calibrated plan in dispatch order.

    Each pair holds the actual DISPENSE wire frame and a Dispatch ending at the
    progress save. Repeated status receipts belong to that dispatch. This check
    cannot establish transport continuity, motion or physical deposition.
    """
    require(truncated is False and _valid_pass_transport(session, frequency_hz),
            "Missing complete trace or invalid session or rate")
    plan, prior, progress = initial.decode()
    targets = {(w.well_id, d.stock_id): d.target_dispenses for w in plan.wells
               for d in w.dispenses if d.target_dispenses}
    stocks = {stock for _, stock in targets}
    require(plan.state.value == "active" and _clean_checkpoint(prior) and len(stocks) == 1
            and not prior.last_dispense
            and all(progress[w]["reagents"][s]["added_droplets"] == 0 for w, s in targets),
            "Expected a fresh single-stock pass")
    stock, = (s for s in plan.stocks if s.stock_id in stocks)
    observed, last, _ = _verify_dispatches(initial, dispatches, stock, targets, session, frequency_hz)
    check_completion(last, reopened)
    return observed


def _valid_pass_transport(session, frequency_hz):
    return (type(session) is int and 0 < session < 2**32
            and type(frequency_hz) is int and 0 <= frequency_hz <= 65535)


def _verify_dispatches(initial, dispatches, stock, targets, session, frequency_hz, *, sequence=0):
    from DispenseResult import MAX_ARRAY_PAIRS

    plan, prior, _ = initial.decode()
    require(stock.printing_mode == "droplet" and stock.printer_head_id and stock.calibration_record_key,
            "Missing calibrated droplet head")
    observed = []
    last = initial
    for frame, dispatch in dispatches:
        active, before, _ = dispatch.before.decode()
        require(active == plan and before.session_id == prior.session_id and not before.reviews
                and before.progress_sha256 == prior.progress_sha256 and before.last_dispense == prior.last_dispense
                and len(before.intents) == 1, "Discontinuous pass or stale checkpoint")
        intent, = before.intents
        target = targets.pop((intent.well_id, intent.stock_id), None)
        require(target and 1 <= target <= MAX_ARRAY_PAIRS and intent.dispense and intent.dispense.session == session
                and type(intent.command_seq32) is int and sequence < intent.command_seq32 < 2**32,
                "Unexpected well, session or sequence")
        sequence = intent.command_seq32
        require(frame == expected_frame("DISPENSE", sequence, target, frequency_hz, session),
                "Wrong DISPENSE frame")
        require(dispatch.receipts and all(type(raw) is bytes for raw in dispatch.receipts),
                "Missing raw dispense receipt")
        well = dispatch.replay().observed
        last = dispatch.after
        _, prior, _ = last.decode()
        require(well.completion_credits == 1 and well.added == target and _clean_checkpoint(prior),
                "Incomplete or disputed credit")
        observed.append(well)
    require(not targets, "Missing dispatch for a planned well")
    return tuple(observed), last, sequence
