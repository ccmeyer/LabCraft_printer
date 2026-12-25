"""Decide what saved evidence permits. Never write a checkpoint or send a command here."""

from dataclasses import replace

from DispenseResult import MAX_ARRAY_PAIRS
from ExecutionPlan import ExecutionPlanState, canonical_sha256
from ExecutionProgressStore import copy_execution_progress_payload, decode_execution_progress
from ExecutionResumeStore import (
    ReviewedDispense, add_pending_intent, deterministic_intent_id, progress_fingerprint, utc_now_text,
)


def checkpoint_blocks_dispense(bundle, *, sending=None):
    """Only the original attached command may send before its first observation.

    After a restart, an absent receipt could just as well be a lost receipt.
    """
    doc = bundle and bundle.resume
    if not doc:
        return False
    for item in doc.intents:
        binding = item.dispense
        if binding and item.status == "pending":
            if (doc.state == "uncertain" or binding.observations or binding.result
                    or sending != (item.intent_id, binding.session, item.command_seq32)):
                return True
    return False


def resume_eligibility(bundle):
    """Present the loader's decision and any reviewable evidence to the UI."""
    if bundle is None:
        return None
    eligibility = bundle.eligibility
    candidate = review_candidate(bundle)
    evidence = []
    if eligibility.status in {"blocked_ambiguous_intent", "blocked_uncertain_checkpoint"}:
        for intent in bundle.resume.intents:
            if eligibility.status == "blocked_uncertain_checkpoint" and not (
                intent.status == "pending" and intent.dispense
            ):
                continue
            result = intent.dispense and intent.dispense.result
            if intent.dispense and intent.dispense.observations:
                detail = intent.dispense.observation_summary()
            else:
                detail = result.summary() if result else "No verified terminal result. Delivery is uncertain."
            evidence.append(f"{intent.well_id} / {intent.stock_id} — {detail}")
    return {
        "status": eligibility.status,
        **({"dispense_evidence": " ".join(evidence)} if evidence else {}),
        **({"review_dispense": True} if candidate else {}),
        "can_activate_runtime": eligibility.can_activate_runtime,
        "can_start_hardware": eligibility.can_start_hardware,
        "can_resume_hardware": eligibility.can_resume_hardware,
        "reason": eligibility.reason,
        "repairable_intent_ids": list(eligibility.repairable_intent_ids),
        "ambiguous_intent_ids": list(eligibility.ambiguous_intent_ids),
    }


def saved_dispense_guidance(eligibility, *, verification_pending=False):
    """Explain a saved delivery refusal using the loader's existing decision."""
    evidence = eligibility.get("dispense_evidence")
    if not evidence:
        return ""
    if verification_pending:
        guidance = (
            "Printing is blocked while delivery verification is pending. Keep this app and "
            "experiment open. Complete normal recovery or disconnect and reconnect to the same controller."
        )
    elif eligibility.get("review_dispense"):
        guidance = (
            "Printing is blocked pending review. Complete machine recovery and homing, return the head "
            "to the rack, then open Recovery and History in Experiment Design. The interrupted count "
            "is credited only after approval."
        )
    else:
        guidance = (
            "Printing is blocked to prevent duplicate dispensing. Hold the plate and preserve the "
            "original experiment folder. Open Recovery and History in Experiment Design to inspect the evidence."
        )
    return f"{evidence} Earlier credits remain saved. {guidance}"


def require_runtime_activation(eligibility):
    """Check before rebuilding live state and again before saving a checkpoint."""
    if not eligibility.can_activate_runtime or eligibility.status.startswith("blocked_"):
        raise RuntimeError(eligibility.reason)


def validate_review_progress(saved, live):
    """Approval must never replace a change in a different well or stock."""
    for wid, well in saved.items():
        for sid, row in well["reagents"].items():
            current = live[wid]["reagents"][sid]
            if (current["target_droplets"] != row["target_droplets"]
                    or current["added_droplets"] != row["added_droplets"]):
                raise RuntimeError("Live well counts differ from saved progress. Reload before review.")


def prepare_print_intent(document, *, live_progress, saved_progress, well_id, stock_id,
                         commanded_droplets, printer_head_id):
    """Build a request only for work left after verified credits. The caller persists it."""
    if any(i.dispense and i.status == "pending" for i in document.intents):
        raise RuntimeError("Review the pending dispense before issuing another command.")
    progress_well = live_progress.get(well_id)
    if not isinstance(progress_well, dict):
        raise RuntimeError(f"Unknown authoritative well {well_id!r}.")
    details = (progress_well.get("reagents") or {}).get(stock_id)
    if not isinstance(details, dict):
        raise RuntimeError(f"Stock {stock_id!r} is not assigned to well {well_id!r}.")
    baseline = int(details.get("added_droplets", 0) or 0)
    saved = saved_progress[well_id]["reagents"][stock_id]
    if (document.state == "uncertain" or type(commanded_droplets) is not int
            or baseline != saved["added_droplets"]
            or not 0 < commanded_droplets <= saved["target_droplets"] - baseline):
        raise RuntimeError("Request exceeds or differs from the verified outstanding work.")
    reaction_id = str(progress_well.get("reaction_id"))
    return add_pending_intent(
        document,
        well_id=well_id,
        reaction_id=reaction_id,
        stock_id=stock_id,
        baseline_added=baseline,
        commanded_droplets=int(commanded_droplets),
        printer_head_id=printer_head_id,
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
    if (not binding or binding.observations or not binding.result or binding.result.phase != "boundary"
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


def recovery_report(bundle):
    """Describe saved evidence only. Never turn an uncertain count into a print request."""
    if not bundle.valid:
        raise RuntimeError("Saved execution data did not validate. Keep the folder intact for review.")
    plan, doc = bundle.plan, bundle.resume
    status = bundle.eligibility.status
    candidate = review_candidate(bundle)
    pending = [i for i in doc.intents if i.status == "pending"] if doc else []
    unresolved = {}
    for intent in pending:
        if intent.intent_id not in bundle.eligibility.repairable_intent_ids:
            unresolved.setdefault((intent.well_id, intent.stock_id), []).append(intent)
    suspect = {(wid, event.stock_id) for event in plan.calibration_boundaries
               for wid in event.suspect_wells}
    stocks = {s.stock_id: s for s in plan.stocks}
    rows = []
    complete_wells = 0
    untrusted = status.startswith("blocked") and status != "blocked_ambiguous_intent"
    for well in plan.wells:
        complete = True
        for dispense in well.dispenses:
            wid, sid = well.well_id, dispense.stock_id
            stock = stocks[sid]
            saved = bundle.progress_wells[wid]["reagents"][sid]["added_droplets"]
            target = dispense.target_dispenses
            waiting = unresolved.get((wid, sid), [])
            # Progress may have been replaced just before a crash, while the
            # receipt still awaits an explicit decision. Do not count it twice.
            credited = min([saved, *(i.baseline_added for i in waiting)])
            state = "complete" if credited == target else "remaining"
            after_review = None
            if candidate and candidate in waiting:
                state = "review"
                after_review = target - candidate.baseline_added - candidate.dispense.result.print_completed
            elif waiting or untrusted:
                state = "uncertain"
            if state != "complete":
                complete = False
            # A disputed first allocation has zero credit even when the
            # checkpoint as a whole is on hold. Delivery remains unknown.
            no_credit = any(i.baseline_added == 0 and i.dispense and i.dispense.conflicting
                            for i in waiting)
            rows.append({
                "well": wid, "reaction": well.reaction_id, "stock": sid,
                "head": stock.printer_head_id, "calibration": stock.calibration_record_key,
                "volume_nL": stock.effective_volume_nL, "target": target, "saved": saved,
                "credited": None if untrusted and not no_credit else credited,
                "outstanding": target - credited if state in ("complete", "remaining") else None,
                "after_review": after_review, "state": state, "suspect": (wid, sid) in suspect,
                "credited_segments": [] if untrusted else [
                    {"count": n, "volume_nL": volume}
                    for n, volume in plan.dispense_segments(wid, sid, credited, stock.effective_volume_nL)
                ],
            })
        complete_wells += int(complete)
    printed = {r["stock"] for r in rows if r["credited"]}
    outstanding = {r["stock"] for r in rows if r["outstanding"]}
    if candidate:
        if candidate.dispense.result.print_completed:
            printed.add(candidate.stock_id)
        if candidate.dispense.result.print_completed < candidate.commanded_droplets:
            outstanding.add(candidate.stock_id)
    return {
        "format": "labcraft.recovery-report.v1",
        "notice": "Saved counts and timer completions cannot establish liquid delivery. "
                  "This report cannot authorize dispensing.",
        "plan_id": plan.plan_id, "revision": plan.plan_revision, "state": plan.state.value,
        "design_sha256": plan.design_sha256, "plate": plan.plate.name,
        "history": [{"revision": p.plan_revision, "state": p.state.value,
                     "updated_at_utc": p.updated_at_utc, "plan_sha256": canonical_sha256(p.to_dict())}
                    for p in bundle.history],
        "checkpoint": doc.state if doc else None, "session": doc.session_id if doc else None,
        "progress_sha256": progress_fingerprint(bundle.progress_wells),
        "status": status, "reason": bundle.eligibility.reason,
        "review_intent": candidate.intent_id if candidate else None,
        "completed_wells": complete_wells, "total_wells": len(plan.wells), "deliveries": rows,
        "pending": [i.to_dict() for i in pending],
        "last_completed_command": doc.last_dispense.to_dict() if doc and doc.last_dispense else None,
        "missing_calibration": sorted(sid for sid in printed & outstanding
                                      if not stocks[sid].calibration_record_key),
        "decisions": [{"decision": "accept_verified_pairs", **entry.to_dict(),
                       "credited_total": entry.added} for entry in doc.reviews] if doc else [],
        "calibration_boundaries": [event.to_dict() for event in plan.calibration_boundaries],
    }
