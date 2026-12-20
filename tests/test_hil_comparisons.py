"""Synthetic replay of firmware rows, XY endpoints and tracked-array checkpoints."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from DispenseResult import DispenseResult
import ExecutionResumeStore as store
from tools.qualification.hil import cases
from tools.qualification.hil.comparisons import compare_valves, compare_motion, compare_well


def valves(ok=True):
    common = dict(psi=2000, rep=10, home_to=0, timeout=0, fresh_to=0, ready=0)
    metrics = [dict(common, ch="p", pulses=10, sc=23, ec=40),
               dict(common, ch="r", pulses=10, sc=14, ec=30, timeout=int(not ok)),
               dict(common, pulses=20, sc=37, ec=70, timeout=int(not ok))]
    names = ("valve_char_print_2psi_repeat_linearity", "valve_char_refuel_2psi_repeat_linearity",
             "valve_char_channel_balance_2psi")
    rows = [{"test_id": 2473+i, "name": name, "metrics": metrics[i], "pass": i == 0 or ok}
            for i, name in enumerate(names)]
    return dict(profile="FULL", run_id=55, aborted=False, results=rows,
                summary=dict(passed=3 if ok else 1, failed=0 if ok else 2, total=3))


@pytest.mark.parametrize("ok", [True, False])
def test_valve_agreement_preserves_original_verdict(ok):
    record = valves(ok)
    run = compare_valves(record, selector=2499, run_id=55, image_sha256="a"*64)
    assert run.result(2475).passed is ok
    with pytest.raises(TypeError):
        run.result(2473).metrics["timeout"] = 5
    record["results"][2]["metrics"]["sc"] += 1
    with pytest.raises(AssertionError):
        compare_valves(record, selector=2499, run_id=55, image_sha256="a"*64)


@pytest.mark.parametrize("issue", ["home", "missing", "duplicate", "mixed", "safe", "gate", "aborted"])
def test_ineligible_valve_rows(issue):
    record = valves()
    rows = record["results"]
    if issue == "home":
        for r in rows:
            r["pass"] = False
            r["metrics"].update(home_to=1, gate="home_reference")
        record["summary"].update(failed=3, passed=0)
    elif issue == "missing":
        rows.pop()
    elif issue == "duplicate":
        rows[0] = rows[1]
    elif issue == "mixed":
        rows[0]["run_id"] = 66
    elif issue == "safe":
        record["profile"] = "SAFE"
    elif issue == "aborted":
        record["aborted"] = True
    else:
        rows[-1]["metrics"]["gate"] = "no_refuel_port"
    before = deepcopy(record)
    with pytest.raises(ValueError):
        compare_valves(record, selector=2499, run_id=55, image_sha256="a"*64)
    assert record == before


def xy(seq, x, y):
    return dict(X=x, Y=y, generation="same", rx=seq+1, Current_command=seq,
                Last_accepted=seq, Last_retired=seq, Last_completed=seq)


@pytest.mark.parametrize("target,back,error,bounds", [
    ((396, 404), (12, 0), 4, False), ((395, 400), (8, 0), 5, False),
    ((400, 400), (13, 0), 5, False), ((400, 400), (8, -1), 1, True),
    ((451, 400), (8, 0), 51, True), ((400, 400), (451, 0), 443, True),
])
def test_motion_endpoints(target, back, error, bounds):
    result = compare_motion(xy(1, 8, 0), xy(2, *target), xy(3, *back), feed_hz=4000, route="coordinated_xy")
    assert (result.final_error_steps, result.bound_violation) == (error, bounds)
    assert result.passed == (error <= 4 and not bounds)


@pytest.mark.parametrize("change", [{"generation": "old"}, {"rx": 3}, {"Last_retired": 2}, {}])
def test_motion_needs_matched_route_speed_and_retirement(change):
    with pytest.raises(ValueError):
        compare_motion(xy(1, 8, 0), xy(2, 400, 400), dict(xy(3, 8, 0), **change),
                       feed_hz=4000 if change else 30000, route="coordinated_xy")


GOOD = DispenseResult(123, 42, 10, 10, 10, 10, 10, "boundary", "complete")
PART = DispenseResult(123, 42, 10, 6, 6, 5, 5, "between_valves", "cancelled")
UNCERTAIN = DispenseResult(123, 42, 10, 6, 6, 6, 5, "refuel_unverified", "cancelled")
PAIRED = DispenseResult(123, 42, 10, 6, 6, 6, 6, "boundary", "cancelled")


def progress(added):
    return {"A1": {"reagents": {"stock": {"added_droplets": added}}}}


def checkpoint(result):
    now = store.utc_now_text()
    intent = store.ExecutionPrintIntent(str(uuid4()), "A1", "reaction", "stock", 2, 10, "pending", 42, now,
                                        None, store.DispenseBinding(123, "head", "cal", 1.5))
    wells = progress(2)
    doc = store.ExecutionResumeDocument(str(uuid4()), 1, str(uuid4()), "printing", "stock", "head",
                                        store.progress_fingerprint(wells), (intent,), now, now)
    before = doc
    doc = store.record_dispense_result(doc, intent.intent_id, result)
    if result.success:
        wells = progress(12)
        doc = store.complete_intent(doc, intent.intent_id, progress_wells=wells)
    return before, store.ExecutionResumeDocument.from_dict(doc.to_dict()), wells


@pytest.mark.parametrize("result", [GOOD, PART, UNCERTAIN, PAIRED])
def test_duplicate_receipts_against_durable_app_progress(result):
    before, doc, wells = checkpoint(result)
    assert store.record_dispense_result(doc, before.intents[0].intent_id, result) is doc
    run = compare_well(before, [result, result], doc, wells, completion_credits=int(result.success),
                       following_well_dispatches=int(result.success))
    if result == PART:
        cases.test_interrupted_well(run)
    if result == UNCERTAIN:
        with pytest.raises(AssertionError):
            cases.test_interrupted_well(run)
    assert run.well("A1").added == (12 if result.success else 2)


@pytest.mark.parametrize("receipts", [[], [PART, GOOD], [replace(PART, session=122)],
                                     [replace(PART, sequence=41)], [UNCERTAIN]])
def test_missing_conflicting_or_old_receipts(receipts):
    before, doc, wells = checkpoint(PART)
    with pytest.raises(ValueError):
        compare_well(before, receipts, doc, wells, completion_credits=0, following_well_dispatches=0)


@pytest.mark.parametrize("credits,next_well,added", [(1, 0, 2), (0, 1, 2), (0, 0, 8)])
def test_partial_does_not_advance(credits, next_well, added):
    before, doc, _ = checkpoint(PART)
    wells = progress(added)
    with pytest.raises(ValueError):
        compare_well(before, [PART], replace(doc, progress_sha256=store.progress_fingerprint(wells)), wells,
                     completion_credits=credits, following_well_dispatches=next_well)


def test_m6b_reviewed_history_preserves_original_outcome():
    before, doc, _ = checkpoint(PAIRED)
    wells = progress(8)
    digest = store.progress_fingerprint(wells)
    # M6A has no schema 3 parser. Run this same test with M6B's real parser when present.
    if hasattr(store, "ReviewedDispense"):
        entry = store.ReviewedDispense(1, store.utc_now_text(), doc.intents[0])
        saved = replace(doc, state="clean", intents=(), reviews=(entry,), progress_sha256=digest)
        saved = store.ExecutionResumeDocument.from_dict(saved.to_dict())
    else:
        saved = SimpleNamespace(plan_id=doc.plan_id, plan_revision=doc.plan_revision, session_id=doc.session_id,
                                intents=(), last_dispense=None, progress_sha256=digest,
                                reviews=(SimpleNamespace(intent=doc.intents[0], plan_revision=1),))
    run = compare_well(before, [PAIRED], saved, wells, completion_credits=0, following_well_dispatches=0)
    assert run.observed.reviewed and run.observed.added == 8 and not run.observed.receipt.success


@pytest.mark.parametrize("change", [{"plan_revision": 2}, {"session_id": str(uuid4())}, {"plan_id": str(uuid4())}])
def test_reject_wrong_checkpoint_binding(change):
    before, doc, wells = checkpoint(GOOD)
    with pytest.raises(ValueError, match="Wrong experiment"):
        compare_well(before, [GOOD], replace(doc, **change), wells, completion_credits=1,
                     following_well_dispatches=0)
