"""Electrical receipt recovery with synthetic files, fresh application models and fake transport."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from Controller import Controller
from DispenseResult import DispenseResult
from ExecutionResumeStore import load_execution_resume
from View import ExperimentDesignDialog
from test_execution_pass_start_cache import _prepared_execution, _preflight_and_prepare
from test_execution_recalibration import _review, _commit
from test_execution_two_stock_workflow import _reload


def _stop(em, wid, stock, count, *, sequence=42, counts=None, phase="boundary", reason="regulator"):
    intent = em.begin_execution_print_intent(
        well_id=wid, stock_id=stock.stock_id, commanded_droplets=count, printer_head_id=stock.printer_head_id)
    em.attach_execution_print_command(intent, sequence, device_session=123)
    if counts is not None:
        em.record_execution_dispense_result(
            intent, DispenseResult(123, sequence, count, *counts, phase, reason))


def _interrupted(factory, counts=(6, 6, 6, 6), phase="boundary", reason="regulator"):
    model, em, _, stock, head = _prepared_execution(factory)
    if hasattr(model, "rack_model"):
        # A same-session review must use the head that actually owns this stock.
        head = next(h for h in model.printer_head_manager.get_all_printer_heads()
                    if not h.is_calibration_chip() and h.get_stock_id() == stock.stock_id)
    _preflight_and_prepare(em, head)
    plan = em.get_execution_plan_snapshot()
    stock = next(s for s in plan.stocks if s.stock_id == stock.stock_id)
    wid = plan.wells[0].well_id
    _stop(em, wid, stock, 10, counts=counts, phase=phase, reason=reason)
    return model, em, stock, wid


def _open(factory, em):
    model = factory()
    loaded = model.experiment_model
    bundle = loaded.load_experiment(em.experiment_file_path, em.experiment_dir_path)
    assert bundle.valid, bundle.issues
    return model, loaded


def _fake_controller(model):
    trust = SimpleNamespace(is_connected=lambda: True, motors_are_enabled=lambda: True,
                            motors_are_homed=lambda: True, is_busy=lambda: False, get_motion_trust_epoch=lambda: 7)
    controller = SimpleNamespace(model=SimpleNamespace(machine_model=trust, experiment_model=model.experiment_model),
                                 machine=SimpleNamespace(array_recovery_boundary=lambda: (125, 9)),
                                 get_array_run_state=lambda: "idle",
                                 get_queue_clear_state=lambda: {"state": "idle"})
    controller.model.validate_dispense_review_rack = (
        model.validate_dispense_review_rack if hasattr(model, "rack_model") else lambda: None
    )
    controller._array_recovery_boundary = lambda: Controller._array_recovery_boundary(controller)
    return controller


@pytest.mark.parametrize("counts,phase,description", [
    (None, "boundary", "No verified"),
    ((7, 6, 6, 6), "print_unverified", "pulse 7"),
    ((6, 6, 5, 5), "between_valves", "no matching refuel"),
    ((6, 6, 6, 5), "refuel_unverified", "pulse 6"),
])
def test_partial_or_missing_evidence_stays_blocked(experiment_model_factory, counts, phase, description):
    _, source, stock, wid = _interrupted(experiment_model_factory, counts, phase)
    for _ in range(2):
        model, em = _open(experiment_model_factory, source)
        info = em.get_execution_resume_eligibility()
        assert not info.get("review_dispense")
        assert description in ExperimentDesignDialog._user_facing_eligibility_reason(info)
        assert em.progress_data[wid]["reagents"][stock.stock_id]["added_droplets"] == 0
        with pytest.raises(RuntimeError):
            model.load_authoritative_execution_runtime()
        with pytest.raises(RuntimeError):
            em.review_interrupted_dispense(lambda _: pytest.fail("unsafe review"))


@pytest.mark.parametrize("block", ["cancel", "unhomed", "fault", "changed_epoch", "changed_file"])
def test_decision_revalidates_machine_and_files(experiment_model_factory, block):
    _, source, _, _ = _interrupted(experiment_model_factory)
    model, em = _open(experiment_model_factory, source)
    ctrl = _fake_controller(model)
    paths = [Path(em.progress_file_path), Path(em.execution_resume_file_path)]
    before = [p.read_bytes() for p in paths]
    if block == "unhomed":
        ctrl.model.machine_model.motors_are_homed = lambda: False
    if block == "fault":
        ctrl.machine.array_recovery_boundary = lambda: None

    def review(intent):
        assert block not in {"unhomed", "fault"}
        assert "4 pairs will remain" in ExperimentDesignDialog._dispense_review_message(intent)
        if block == "changed_epoch":
            ctrl.model.machine_model.get_motion_trust_epoch = lambda: 8
        if block == "changed_file":
            paths[0].write_bytes(before[0] + b" ")
        return block != "cancel"

    if block == "cancel":
        assert not Controller.review_interrupted_dispense(ctrl, em, review)
    else:
        with pytest.raises(RuntimeError):
            Controller.review_interrupted_dispense(ctrl, em, review)
    assert paths[0].read_bytes() == before[0] + (b" " if block == "changed_file" else b"")
    assert paths[1].read_bytes() == before[1]


@pytest.mark.parametrize("crash", [False, True])
def test_verified_six_credit_once_across_restart(experiment_model_factory, monkeypatch, crash):
    _, source, stock, wid = _interrupted(experiment_model_factory)
    model, em = _open(experiment_model_factory, source)
    if crash:
        def fail(*args):
            raise OSError("simulated crash")
        monkeypatch.setattr(em, "_write_authoritative_transition_resume", fail)
        with pytest.raises(OSError):
            em.review_interrupted_dispense(lambda _: True)
        model, em = _open(experiment_model_factory, em)
        with pytest.raises(RuntimeError):
            model.load_authoritative_execution_runtime()
    assert em.get_execution_resume_eligibility()["review_dispense"]
    assert Controller.review_interrupted_dispense(_fake_controller(model), em, lambda _: True)
    model, em = _reload(experiment_model_factory, em)
    review, = load_execution_resume(em.execution_resume_file_path).reviews
    assert review.added == 6 and review.intent.dispense.result.reason == "regulator"
    em.record_execution_dispense_result(review.intent.intent_id, review.intent.dispense.result)
    well = model.well_plate.get_well(wid)
    assert well.get_remaining_droplets(stock.stock_id) == 4
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    _stop(em, wid, stock, 4, sequence=43, counts=(4,)*4, reason="complete")
    assert em.review_interrupted_dispense(lambda _: True)
    model, em = _reload(experiment_model_factory, em)
    assert model.well_plate.get_well(wid).get_remaining_droplets(stock.stock_id) == 0
    assert len(load_execution_resume(em.execution_resume_file_path).reviews) == 2


def test_recalibration_prices_remaining_four_at_new_volume(experiment_model_factory):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    assert em.review_interrupted_dispense(lambda _: True)
    model, em = _reload(experiment_model_factory, em)
    sid = stock.stock_id
    preview, payload = _review(em, stock, 20.0)
    assert preview["target_counts_by_well"][wid][sid] == 8
    _commit(em, stock, payload)
    model, em = _reload(experiment_model_factory, em)
    plan = em.get_execution_plan_snapshot()
    assert plan.calibration_boundaries[-1].partial_counts == ((wid, 6),)
    assert list(plan.dispense_segments(wid, sid, 8, 20.0)) == [(6, 10.0), (2, 20.0)]
    assert model.well_plate.get_well(wid).get_remaining_droplets(sid) == 2
    assert em._execution_concentration_details(plan)[wid]["total_volume_nL"] == 100
    assert plan.to_dict()["schema_version"] == 3
    frame = em._execution_key_dataframe(plan)
    assert frame.loc[wid, f"{sid}_10.0nL"] == 6 and frame.loc[wid, f"{sid}_20.0nL"] == 2


@pytest.mark.parametrize("change", ["wrong_head", "wrong_count", "wrong_seq", "rewind", "wrong_revision"])
def test_tampered_receipt_or_progress_rejected(experiment_model_factory, change):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    assert em.review_interrupted_dispense(lambda _: True)
    path = Path(em.execution_resume_file_path)
    saved = json.loads(path.read_bytes())
    review = saved["reviews"][0]
    binding = review["intent"]["dispense"]
    if change == "wrong_head":
        binding["printer_head_id"] = "other"
    elif change == "wrong_revision":
        review["plan_revision"] = 1
    elif change == "wrong_count":
        binding["result"].update(print_starts=7, print_completed=7, refuel_starts=7, refuel_completed=7)
    elif change == "wrong_seq":
        binding["result"]["sequence"] += 1
    else:
        review["intent"]["baseline_added"] = 1
    path.write_text(json.dumps(saved), encoding="utf-8")
    reopened = experiment_model_factory().experiment_model
    bundle = reopened.load_experiment(em.experiment_file_path, em.experiment_dir_path)
    assert not bundle.valid and not bundle.eligibility.can_activate_runtime


def test_no_starts_does_not_repeat_intent_identity(experiment_model_factory):
    _, em, stock, wid = _interrupted(experiment_model_factory, (0,)*4, reason="gate")
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    _stop(em, wid, stock, 10, sequence=43, counts=(6,)*4)
    assert em.review_interrupted_dispense(lambda _: True)
    first, second = load_execution_resume(em.execution_resume_file_path).reviews
    assert first.intent.intent_id != second.intent.intent_id
    assert (first.added, second.added) == (0, 6)


def test_reviewed_last_well_completes_without_replaying(experiment_model_factory):
    _, em, stock, wid = _interrupted(experiment_model_factory, (10,)*4, reason="complete")
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    last = next(w for w in em.get_execution_plan_snapshot().wells if w.well_id != wid)
    _stop(em, last.well_id, stock, 10, sequence=43, counts=(10,)*4, reason="complete")
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _open(experiment_model_factory, em)
    assert em.can_view_completed_execution()
    assert not em.get_execution_resume_eligibility()["can_resume_hardware"]


def test_same_calibration_and_matching_head_required_for_four(experiment_model_factory):
    from test_execution_two_stock_workflow import _apply

    model, em, _, stock, _ = _prepared_execution(experiment_model_factory)
    em.ensure_execution_resume_checkpoint()
    _apply(em, stock, 10.0)
    plan = em.get_execution_plan_snapshot()
    stock = next(s for s in plan.stocks if s.stock_id == stock.stock_id)
    assert stock.calibration_record_key
    wid = plan.wells[0].well_id
    _stop(em, wid, stock, 10, counts=(6,)*4)
    head = SimpleNamespace(printer_head_id=stock.printer_head_id, get_stock_id=lambda: stock.stock_id,
                           get_printing_mode=lambda: stock.printing_mode)
    assert not em.validate_authoritative_print_context(head)["ok"]
    assert em.review_interrupted_dispense(lambda _: True)
    model, em = _reload(experiment_model_factory, em)
    head.printer_head_id = "substituted"
    assert not em.validate_authoritative_print_context(head)["ok"]
    head.printer_head_id = stock.printer_head_id
    _preflight_and_prepare(em, head)
    well = model.well_plate.get_well(wid)
    assert well.get_remaining_droplets(stock.stock_id) == 4
    intent = em.begin_execution_print_intent(well_id=wid, stock_id=stock.stock_id, commanded_droplets=4,
                                             printer_head_id=head.printer_head_id)
    em.attach_execution_print_command(intent, 44, device_session=124)
    em.record_execution_dispense_result(intent, DispenseResult(124, 44, 4, 4, 4, 4, 4, "boundary", "complete"))
    well.record_stock_print(stock.stock_id, 4)
    em.create_progress_file(execution_intent_id=intent)
    em.complete_execution_print_intent(intent)
    model, em = _reload(experiment_model_factory, em)
    assert model.well_plate.get_well(wid).get_remaining_droplets(stock.stock_id) == 0
    assert len(load_execution_resume(em.execution_resume_file_path).reviews) == 1


def test_two_recalibrations_preserve_each_prefix_and_rounding(experiment_model_factory):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    _, payload = _review(em, stock, 20.0)
    _commit(em, stock, payload)
    stock = next(s for s in em.get_execution_plan_snapshot().stocks if s.stock_id == stock.stock_id)
    _stop(em, wid, stock, 2, sequence=43, counts=(1,)*4)
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    preview, payload = _review(em, stock, 12.0)
    assert preview["target_counts_by_well"][wid][stock.stock_id] == 9
    assert preview["volume_warning"]
    _commit(em, stock, payload)
    _, em = _reload(experiment_model_factory, em)
    plan = em.get_execution_plan_snapshot()
    assert list(plan.dispense_segments(wid, stock.stock_id, 9, 12)) == [(6, 10), (1, 20), (2, 12)]
    assert em._execution_concentration_details(plan)[wid]["total_volume_nL"] == pytest.approx(104)


@pytest.mark.parametrize("kind", ["fill", "two_stock"])
def test_requantize_partial_with_other_allocations(experiment_model_factory, kind):
    from test_execution_fill_workflow import _apply_fill, _configure, _stock
    from test_execution_two_stock_workflow import _apply
    from test_initial_execution_plan_integration import _configure_calibratable_two_stock_execution

    if kind == "fill":
        em = _configure(experiment_model_factory())
        _apply_fill(em, 10.0)
        stock = _stock(em, "Water")
    else:
        em = _configure_calibratable_two_stock_execution(experiment_model_factory(), base_replicates=2)
        em.ensure_execution_resume_checkpoint()
        for item in em.get_execution_plan_snapshot().stocks:
            if item.factor_name == "Signal":
                _apply(em, item, 10.0)
        stock = next(s for s in em.get_execution_plan_snapshot().stocks if s.factor_name == "Signal"
                     and any(d.stock_id == s.stock_id and d.target_dispenses >= 2
                             for w in em.get_execution_plan_snapshot().wells for d in w.dispenses))
    sid = stock.stock_id
    wid, count = next((w.well_id, d.target_dispenses) for w in em.get_execution_plan_snapshot().wells
                      for d in w.dispenses if d.stock_id == sid and d.target_dispenses >= 2)
    _stop(em, wid, stock, count, counts=(1,)*4)
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    preview, payload = _review(em, stock, 5.0)
    target = preview["target_counts_by_well"][wid][sid]
    if kind == "fill":
        assert target == 1 + 2 * (count - 1)
    _commit(em, stock, payload)
    _, em = _reload(experiment_model_factory, em)
    plan = em.get_execution_plan_snapshot()
    segments = list(plan.dispense_segments(wid, sid, target, 5.0))
    assert segments[0] == (1, 10.0)
    assert sum(n for n, v in segments) == target


@pytest.mark.parametrize("fresh", [False, True])
def test_review_in_experiment_dialog_keeps_printing_explicit(experiment_model_factory, qapp, monkeypatch, fresh):
    from test_experiment_designer_interlock import _build_dialog_stub
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2])))

    from test_authoritative_execution_load import _attach_test_rack

    def with_rack():
        return _attach_test_rack(experiment_model_factory())

    model, em, stock, wid = _interrupted(with_rack)
    if fresh:
        model, em = _open(with_rack, em)
    ctrl = _fake_controller(model)
    ctrl.review_interrupted_dispense = lambda experiment, confirm: Controller.review_interrupted_dispense(
        ctrl, experiment, confirm)
    dialog = _build_dialog_stub(False)
    dialog.model = em
    ctrl._set_array_run_state = lambda state: setattr(ctrl, "state", state)
    dialog.main_window.controller = ctrl
    dialog.main_window.activate_authoritative_execution = model.load_authoritative_execution_runtime
    dialog._set_status = lambda *a, **kw: None
    dialog._confirm_dispense_review = lambda request: False
    assert dialog._classify_editor_lifecycle()["action_text"] == "Review interrupted dispense"
    dialog._on_finish()
    assert not dialog.result()
    assert em.get_execution_resume_eligibility()["review_dispense"]
    dialog._confirm_dispense_review = lambda request: True
    heads = tuple(model.printer_head_manager.get_all_printer_heads())
    dialog._on_finish()
    assert dialog.result()
    if not fresh:
        assert ctrl.state == "resume_ready"
        assert tuple(model.printer_head_manager.get_all_printer_heads()) == heads
    assert model.well_plate.get_well(wid).get_remaining_droplets(stock.stock_id) == 4
    assert not load_execution_resume(em.execution_resume_file_path).intents
    dialog.deleteLater()


@pytest.mark.parametrize("blocked", ["motion", "clear"])
def test_review_rejects_untrusted_position_or_clear(experiment_model_factory, blocked):
    model, em, _, _ = _interrupted(experiment_model_factory)
    ctrl = _fake_controller(model)
    ctrl.configuration_safety_guard = object()
    ctrl._configuration_capture_readiness = lambda: {"ready": blocked != "motion"}
    ctrl.get_queue_clear_state = lambda: {"state": "uncertain" if blocked == "clear" else "idle"}
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(ctrl, em, lambda _: pytest.fail("not ready"))


def test_legacy_lookahead_without_results_stays_uncertain(experiment_model_factory):
    _, em, _, stock, head = _prepared_execution(experiment_model_factory)
    _preflight_and_prepare(em, head)
    for well in em.get_execution_plan_snapshot().wells:
        em.begin_execution_print_intent(well_id=well.well_id, stock_id=stock.stock_id,
                                        commanded_droplets=10, printer_head_id=head.printer_head_id)
    model, em = _open(experiment_model_factory, em)
    info = em.get_execution_resume_eligibility()
    assert len(info["ambiguous_intent_ids"]) == 2 and not info.get("review_dispense")
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()


def test_live_review_cannot_rewrite_unrelated_unsaved_progress(experiment_model_factory):
    model, em, stock, wid = _interrupted(experiment_model_factory)
    other = next(w.well_id for w in em.get_execution_plan_snapshot().wells if w.well_id != wid)
    before = Path(em.execution_resume_file_path).read_bytes()

    def change_live(_):
        model.well_plate.get_well(other).record_stock_print(stock.stock_id, 1)
        return True

    with pytest.raises(RuntimeError, match="Live well counts"):
        em.review_interrupted_dispense(change_live)
    assert Path(em.execution_resume_file_path).read_bytes() == before
    assert model.well_plate.get_well(wid).get_remaining_droplets(stock.stock_id) == 10
    assert model.well_plate.get_well(other).get_remaining_droplets(stock.stock_id) == 9
