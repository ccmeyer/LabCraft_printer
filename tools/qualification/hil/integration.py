"""Check M7B and M8 exports against one interrupted, tracked dispense offline."""

from hashlib import sha256

from ..app_mcu_report import evidence_bytes
from .tracked import Dispatch


def _expect(actual, **expected):
    """Compare selected JSON fields, including null versus absent and bool versus int."""
    for key, value in expected.items():
        if (not isinstance(actual, dict) or key not in actual
                or evidence_bytes(actual[key]) != evidence_bytes(value)):
            raise ValueError(f"Export disagrees with captured evidence for {key}")


def _interruption(dispatch):
    if dispatch.receipts:
        observed = dispatch.replay().observed
        if observed.completion_credits:
            raise ValueError("Expected an interrupted dispense")
        return observed.receipt, observed.reviewed
    dispatch.check_unresolved()
    return None, False


def check_recovery(dispatch: Dispatch, report):
    """Check the first interrupted allocation before or after review, at the original revision."""
    from ExecutionPlan import canonical_sha256

    receipt, reviewed = _interruption(dispatch)
    plan, before, _ = dispatch.before.decode()
    _, saved, _ = dispatch.after.decode()
    intent, = before.intents
    if intent.baseline_added or before.reviews or before.last_dispense:
        raise ValueError("Expected the first tracked allocation")
    candidate = not reviewed and receipt is not None and receipt.phase == "boundary"
    count = receipt.print_completed if reviewed else 0
    remaining = intent.commanded_droplets - count
    status = "blocked_ambiguous_intent"
    if reviewed:
        status = "ready_to_resume" if count else "ready_to_start"
    _expect(report, format="labcraft.recovery-report.v1", plan_id=plan.plan_id,
            revision=plan.plan_revision, design_sha256=plan.design_sha256, state=plan.state.value,
            session=before.session_id, checkpoint=saved.state, progress_sha256=saved.progress_sha256,
            status=status, review_intent=intent.intent_id if candidate else None,
            pending=[i.to_dict() for i in saved.intents], last_completed_command=None,
            decisions=[dict(r.to_dict(), decision="accept_verified_pairs", credited_total=r.added)
                       for r in saved.reviews],
            calibration_boundaries=[b.to_dict() for b in plan.calibration_boundaries])
    history = report.get("history")
    if not isinstance(history, list) or not history:
        raise ValueError("Missing plan history")
    _expect(history[-1], revision=plan.plan_revision, plan_sha256=canonical_sha256(plan.to_dict()))
    row, = (r for r in report["deliveries"] if (r["well"], r["stock"]) == (intent.well_id, intent.stock_id))
    state = "review" if candidate else "uncertain"
    if reviewed:
        state = "remaining" if remaining else "complete"
    volume = intent.dispense.effective_volume_nL
    suspect = any(b.stock_id == intent.stock_id and intent.well_id in b.suspect_wells
                  for b in plan.calibration_boundaries)
    _expect(row, reaction=intent.reaction_id, head=intent.dispense.printer_head_id, suspect=suspect,
            calibration=intent.dispense.calibration_record_key, volume_nL=volume,
            target=intent.commanded_droplets, saved=count, credited=count, state=state,
            outstanding=remaining if reviewed else None,
            after_review=intent.commanded_droplets - receipt.print_completed if candidate else None,
            credited_segments=[{"count": count, "volume_nL": volume}] if count else [])


def _ref(value):
    # Match the support archive's pseudonyms without reading labels from the archive.
    return sha256(str(value).encode("utf-8")).hexdigest()[:16] if value else None


def check_incident(dispatch: Dispatch, manifest, bodies, *, session, generation, snapshot_id):
    """Check a pre-review MCU timeout using identities recorded outside the support ZIP."""
    receipt, reviewed = _interruption(dispatch)
    if reviewed or not all((session, generation, snapshot_id)):
        raise ValueError("Expected the original loss and a pending command")
    plan, before, _ = dispatch.before.decode()
    intent, = before.intents
    _expect(manifest, schema_version="reset_debug_bundle_v2", bundle_kind="connection_loss",
            session_id=session, reset=None, reset_observation=None)
    _expect(manifest["capture"], primary_missing=False, connection_unknown=False)
    _expect(manifest["connection_loss"], snapshot_id=snapshot_id, reason="mcu_unresponsive")
    _expect(manifest["connection"], generation=generation)
    entries = manifest["black_box_snapshots"]
    # A second primary or a repeated snapshot ID makes the association ambiguous.
    primary, = (e for e in entries if e["role"] == "primary_trigger" or e["snapshot_id"] == snapshot_id)
    _expect(primary, role="primary_trigger", included=True, snapshot_id=snapshot_id,
            reason="mcu_unresponsive", generation=generation)
    body = bodies.get(snapshot_id)
    _expect(body, snapshot_id=snapshot_id, session_id=session, reason="mcu_unresponsive", last_reset_report=None)
    incident = body["incident"]
    _expect(incident, kind="mcu_unresponsive", reset_observation=None, boot_counter_advanced=False)
    _expect(incident["connection"], generation=generation, end_reason="mcu_unresponsive")
    _expect(incident["regulator"], session=intent.dispense.session)
    _expect(incident["gaps"], receipt_missing=receipt is None, execution_missing=False,
            calibration_reference_missing=False)
    _expect(incident["execution"], pending=True, plan=_ref(plan.plan_id), revision=plan.plan_revision,
            intent_ref=_ref(intent.intent_id), well_ref=_ref(intent.well_id), stock_ref=_ref(intent.stock_id),
            head_ref=_ref(intent.dispense.printer_head_id),
            calibration_ref=_ref(intent.dispense.calibration_record_key),
            command_number=intent.command_seq32, requested=intent.commanded_droplets, receipt_save_failed=False,
            receipt=receipt.to_dict() if receipt else None)
