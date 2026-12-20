"""Offline checks for a single tracked array dispatch, before any recalibration."""

from dataclasses import dataclass
import json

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
