"""Reconcile a single durable electrical result. Never issue a command here."""

from dataclasses import replace

from DispenseResult import MAX_ARRAY_PAIRS
from ExecutionPlan import ExecutionPlanState
from ExecutionProgressStore import copy_execution_progress_payload, decode_execution_progress
from ExecutionResumeStore import (
    ReviewedDispense, deterministic_intent_id, progress_fingerprint, utc_now_text,
)


def _validate_binding(document, intent, revision, index):
    source = document.session_id if not index else f"{document.session_id}/{index}"
    expected = deterministic_intent_id(
        source, plan_revision=revision, well_id=intent.well_id, reaction_id=intent.reaction_id,
        stock_id=intent.stock_id, baseline_added=intent.baseline_added,
        commanded_droplets=intent.commanded_droplets,
    )
    if intent.intent_id != expected or intent.commanded_droplets > MAX_ARRAY_PAIRS:
        raise ValueError("Dispense identity differs from the queued request")


def validate_reviews(plan, history, progress, document):
    """Validate each receipt against its own immutable revision, even after a head change."""
    revisions = {item.plan_revision: item for item in history}
    credited = {}
    previous = 0
    for index, entry in enumerate(document.reviews):
        intent = entry.intent
        revision = revisions.get(entry.plan_revision)
        if (revision is None or not previous <= entry.plan_revision <= plan.plan_revision
                or revision.state is not ExecutionPlanState.ACTIVE):
            raise ValueError("Invalid reviewed plan revision")
        previous = entry.plan_revision
        _validate_binding(document, intent, previous, index)
        sid, wid = intent.stock_id, intent.well_id
        stock = next((s for s in revision.stocks if s.stock_id == sid), None)
        well = next((w for w in revision.wells if w.well_id == wid), None)
        binding = intent.dispense
        if (not stock or not well or well.reaction_id != intent.reaction_id
                or (stock.printer_head_id, stock.calibration_record_key, stock.effective_volume_nL)
                != (binding.printer_head_id, binding.calibration_record_key, binding.effective_volume_nL)
                or not any(d.stock_id == sid and d.target_dispenses == (
                    intent.baseline_added + intent.commanded_droplets) for d in well.dispenses)
                or intent.baseline_added != credited.get((wid, sid), 0)
                or progress[wid]["reagents"][sid]["added_droplets"] < entry.added):
            raise ValueError("Reviewed dispense disagrees with the plan or progress")
        credited[wid, sid] = entry.added
    for change in plan.calibration_boundaries:
        for wid, count in change.partial_counts:
            latest = next((e for e in reversed(document.reviews) if e.plan_revision < change.revision
                           and e.intent.stock_id == change.stock_id and e.intent.well_id == wid), None)
            if not latest or latest.added != count:
                raise ValueError("Partial calibration boundary lacks a reviewed receipt")


def review_candidate(bundle):
    """Only offer a decision for an intact paired boundary with a proven baseline."""
    doc = bundle.resume
    if (not bundle.valid or bundle.migration_manifest or not doc
            or bundle.plan.state is not ExecutionPlanState.ACTIVE
            or bundle.eligibility.status != "blocked_ambiguous_intent" or len(doc.intents) != 1):
        return None
    intent, = doc.intents
    binding = intent.dispense
    if (not binding or not binding.result or binding.result.phase != "boundary"
            or doc.printer_head_id != binding.printer_head_id or doc.active_stock_id != intent.stock_id):
        return None
    row = bundle.progress_wells[intent.well_id]["reagents"][intent.stock_id]
    before = intent.baseline_added
    after = before + binding.result.print_completed
    credited = next((e.added for e in reversed(doc.reviews) if e.intent.stock_id == intent.stock_id
                     and e.intent.well_id == intent.well_id), 0)
    if (before != credited or row["target_droplets"] != before + intent.commanded_droplets
            or row["added_droplets"] not in (before, after)):
        return None
    # A crash after progress replacement must allow review again, never an increment.
    baseline = copy_execution_progress_payload(
        bundle.plan, bundle.progress_payload, well_id=intent.well_id,
        stock_id=intent.stock_id, added_droplets=before,
    )
    if progress_fingerprint(decode_execution_progress(bundle.plan, baseline).progress_wells) != doc.progress_sha256:
        return None
    try:
        _validate_binding(doc, intent, doc.plan_revision, len(doc.reviews))
    except ValueError:
        return None
    return intent


def reconcile_review(bundle, approved):
    intent = review_candidate(bundle)
    if intent is None or intent != approved:
        raise RuntimeError("The interrupted dispense changed. Reload and review it again.")
    doc = bundle.resume
    timestamp = utc_now_text()
    entry = ReviewedDispense(doc.plan_revision, timestamp, intent)
    payload = copy_execution_progress_payload(
        bundle.plan, bundle.progress_payload, well_id=intent.well_id,
        stock_id=intent.stock_id, added_droplets=entry.added,
    )
    wells = decode_execution_progress(bundle.plan, payload).progress_wells
    updated = replace(doc, intents=(), state="clean", active_stock_id=None, printer_head_id=None,
                      reviews=(*doc.reviews, entry), progress_sha256=progress_fingerprint(wells),
                      updated_at_utc=timestamp)
    validate_reviews(bundle.plan, bundle.history, wells, updated)
    return payload, updated
