"""Mid-run changes are confined to stopped, fully accounted well boundaries."""
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from CalibrationClasses.RecalibrationReview import RecalibrationDialog
from ExecutionPlan import ExecutionPlan, canonical_sha256
from DispenseResult import DispenseResult
from ExecutionResumeStore import load_execution_resume
from ExecutionProgressStore import copy_execution_progress_payload, decode_execution_progress
from ExecutionRecalibration import RecalibrationApproval, measurement_signature
from test_calibration_application_recovery import _dialog
from test_execution_fill_workflow import _configure, _stock, _apply_fill
from test_execution_pass_start_cache import _preflight_and_prepare
from test_execution_two_stock_workflow import _apply, _files, _print, _reload
from test_initial_execution_plan_integration import _configure_calibratable_two_stock_execution


def _finish_next(em, stock):
    for well in em._runtime_well_plate.get_all_wells():
        rxn = well.get_assigned_reaction()
        item = rxn.get_all_reagents().get(stock.stock_id) if rxn else None
        if item and item.target_droplets and not item.added_droplets:
            intent = em.begin_execution_print_intent(
                well_id=well.well_id, stock_id=stock.stock_id, commanded_droplets=item.target_droplets,
                printer_head_id=stock.printer_head_id)
            item.added_droplets = item.target_droplets
            item.completed = True
            em.create_progress_file(execution_intent_id=intent)
            em.complete_execution_print_intent(intent)
            return well.well_id
    pytest.fail("no remaining allocation")


def _started(factory, fill=False):
    em = _configure(factory())
    if fill:
        _apply_fill(em, 10.0)
    else:
        _apply(em, _stock(em, "Signal"), 10.0)
    stock = _stock(em, "Water" if fill else "Signal")
    return em, stock, _finish_next(em, stock)


def test_interrupted_well_freezes_the_current_calibration_and_blocks_recalibration(experiment_model_factory):
    em, stock, first = _started(experiment_model_factory)
    assert stock.calibration_record_key
    well_id = next(w.well_id for w in em.get_execution_plan_snapshot().wells
                   if w.well_id != first and any(d.stock_id == stock.stock_id and d.target_dispenses
                                                for d in w.dispenses))
    intent = em.begin_execution_print_intent(
        well_id=well_id, stock_id=stock.stock_id, commanded_droplets=1,
        printer_head_id=stock.printer_head_id)
    em.attach_execution_print_command(intent, 7, device_session=123)
    em.record_execution_dispense_result(
        intent, DispenseResult(123, 7, 1, 1, 1, 0, 0, "between_valves", "regulator"))
    pending, = load_execution_resume(em.execution_resume_file_path).intents
    assert pending.dispense.calibration_record_key == stock.calibration_record_key
    assert pending.dispense.effective_volume_nL == stock.effective_volume_nL
    assert not pending.can_credit
    assert not em.get_calibration_application_eligibility(
        stock_id=stock.stock_id, allow_recalibration=True)["ok"]


def _review(em, stock, volume, *, replacement=False, suspect=()):
    sid = stock.stock_id
    fill = stock.units == "--"
    preview = (em.preview_fill_requantized(volume) if fill else
               em.preview_requantized_for_option((stock.factor_name, stock.option_name), volume,
                                                calibrated_stock_id=sid, printing_mode="droplet"))
    assert preview["ok"], preview
    head = SimpleNamespace(printer_head_id="replacement" if replacement else stock.printer_head_id,
                           get_stock_id=lambda: sid, get_printing_mode=lambda: "droplet")
    payload = dict(stock_id=sid, printer_head=head, measured_volume_nL=volume,
                   run_id=f"measurement-{volume}", pressure_psi=0.9, pw_us=1350,
                   applied_printing_mode="droplet", execution_context=preview["execution_context"])
    payload["midrun_approval"] = RecalibrationApproval(
        sid, head.printer_head_id, measurement_signature(payload),
        canonical_sha256(preview["target_counts_by_well"]), "Head serviced", suspect,
        replacement, lambda: True)
    return preview, payload


def _commit(em, stock, payload):
    volume = payload["measured_volume_nL"]
    if stock.units == "--":
        return em.apply_fill_droplet_volume(volume, applied_calibration=payload)
    return em.apply_droplet_volume_for_option(
        stock.factor_name, stock.option_name, volume, applied_calibration=payload)


@pytest.mark.parametrize("fill", [False, True])
def test_repeated_changes_preserve_each_pass_and_exports(experiment_model_factory, fill):
    em, stock, first = _started(experiment_model_factory, fill)
    sid = stock.stock_id
    original = em.get_execution_plan_snapshot()
    assert original.to_dict()["schema_version"] == 1
    assert ExecutionPlan.from_dict(original.to_dict()) == original
    frozen = {first: em._execution_concentration_details(original)[first]}
    for volume, replacement in [(13.0, True), (17.0, False)]:
        preview, payload = _review(em, stock, volume, replacement=replacement, suspect=(first,))
        _commit(em, stock, payload)
        plan = em.get_execution_plan_snapshot()
        assert plan.to_dict()["schema_version"] == 2
        assert plan.calibration_boundaries[-1].previous_record_id == stock.calibration_record_key
        assert plan.calibration_boundaries[-1].suspect_wells == (first,)
        assert plan.calibration_boundaries[-1].printer_head_id == "replacement"
        assert {w.well_id: {d.stock_id: d.target_dispenses for d in w.dispenses}
                for w in plan.wells} == preview["target_counts_by_well"]
        assert em._calibration_volume_warning_for_execution_plan(plan) == preview["volume_warning"]
        model, em = _reload(experiment_model_factory, em)
        assert em.get_execution_plan_snapshot() == plan
        stock = _stock(em, stock.factor_name)
        assert em.validate_authoritative_print_context(payload["printer_head"])["ok"]
        details = em._execution_concentration_details(plan)
        for wid, row in frozen.items():
            assert details[wid] == row
        if replacement:
            second = _finish_next(em, stock)
            frozen[second] = details[second]
    assert len(plan.calibration_boundaries) == 2
    history = model.get_well_stock_calibration_history(sid)
    assert history[first] == {"volume_nL": 10.0, "suspect": True}
    assert history[second] == {"volume_nL": 13.0, "suspect": False}
    table = pd.read_csv(em.key_file_path, index_col=0)
    assert table.loc[first, f"{sid}_10.0nL"] > 0 and table.loc[second, f"{sid}_13.0nL"] > 0
    assert table[f"{sid}_17.0nL"].sum() > 0
    assert em.progress_to_key().equals(table)
    history = pd.read_csv(em._boundary_export_path())
    assert list(history["previous_volume_nL"]) == [10.0, 13.0]
    assert list(history["suspect_wells"]) == [first, first]


def test_plate_marks_suspect_delivery_after_reload(experiment_model_factory, qapp):
    from PySide6.QtWidgets import QLabel
    from View import WellPlateWidget

    em, stock, first = _started(experiment_model_factory)
    _, payload = _review(em, stock, 11.5, suspect=(first,))
    _commit(em, stock, payload)
    model, loaded = _reload(experiment_model_factory, em)
    well = loaded._runtime_well_plate.get_well(first)
    label = QLabel()
    widget = SimpleNamespace(model=model, well_labels=[[label]])
    WellPlateWidget._update_well_label(widget, well, {
        "stock_id": stock.stock_id, "max_concentration": 5, "color": "blue", "enable_tooltips": True,
        "calibration_history": model.get_well_stock_calibration_history(stock.stock_id),
    })
    assert "orange" in label.styleSheet()
    assert "Delivery uncertain" in label.toolTip()
    assert "10 nL per ejection" in label.toolTip()
    label.deleteLater()


@pytest.mark.parametrize("companion_started", [False, True])
def test_two_stock_recalibration_preserves_completed_well_and_committed_companion(
        experiment_model_factory, companion_started):
    em = _configure_calibratable_two_stock_execution(experiment_model_factory(), base_replicates=3)
    em.ensure_execution_resume_checkpoint()
    first, second = [s for s in em.get_execution_plan_snapshot().stocks if s.factor_name == "Signal"]
    _apply(em, first, 10.0)
    _apply(em, second, 10.0)
    plan = em.get_execution_plan_snapshot()
    first, second = [s for s in plan.stocks if s.factor_name == "Signal"]
    wid = _finish_next(em, first)
    if companion_started:
        _finish_next(em, second)
    before = em._execution_concentration_details(plan)
    preview, payload = _review(em, first, 12.0)
    _commit(em, first, payload)
    _, em = _reload(experiment_model_factory, em)
    current = em.get_execution_plan_snapshot()
    assert em._execution_concentration_details(current)[wid] == before[wid]
    for old, new in zip(plan.wells, current.wells):
        counts = {d.stock_id: d.target_dispenses for d in new.dispenses}
        assert counts == preview["target_counts_by_well"][new.well_id]
        if companion_started or new.well_id == wid:
            assert counts.get(second.stock_id) == {d.stock_id: d.target_dispenses for d in old.dispenses}.get(second.stock_id)


@pytest.mark.parametrize("failure", ["missing", "stale", "queue", "head", "settings", "reason", "write"])
def test_stale_or_failed_review_keeps_all_files(experiment_model_factory, monkeypatch, failure):
    em, stock, _ = _started(experiment_model_factory)
    _, payload = _review(em, stock, 14.0, replacement=True)
    approval = payload["midrun_approval"]
    if failure == "missing":
        del payload["midrun_approval"]
    elif failure == "stale":
        _finish_next(em, stock)
    elif failure == "queue":
        checks = iter([True, False])
        payload["midrun_approval"] = replace(approval, check_live=lambda: next(checks))
    elif failure == "head":
        payload["midrun_approval"] = replace(approval, replacement_confirmed=False)
    elif failure == "settings":
        payload["pressure_psi"] = 1.1
    elif failure == "reason":
        payload["midrun_approval"] = replace(approval, reason=" ")
    else:
        original = em._write_execution_plan_exports
        def fail(*args):
            original(*args)
            raise OSError("injected after export")
        monkeypatch.setattr(em, "_write_execution_plan_exports", fail)
    before, plan = _files(em), em.get_execution_plan_snapshot()
    with pytest.raises(RuntimeError):
        _commit(em, stock, payload)
    assert em.get_execution_plan_snapshot() == plan
    assert _files(em) == before
    if failure == "write":
        monkeypatch.setattr(em, "_write_execution_plan_exports", original)
        _commit(em, stock, payload)
        assert len(em.get_execution_plan_snapshot().calibration_boundaries) == 1


@pytest.mark.parametrize("outcome", [
    "accept", "fill", "cancel", "busy", "changed", "disconnected", "swap", "clearing", "running",
])
def test_dialog_reviews_real_checkpoint(experiment_model_factory, monkeypatch, qapp, tmp_path, outcome):
    fill = outcome == "fill"
    em, stock, first = _started(experiment_model_factory, fill)
    before = _files(em)
    with _dialog(em, monkeypatch, qapp, tmp_path, fill=fill) as dialog:
        assert dialog.bridge_apply_btn.isEnabled(), dialog.bridge_status_label.text()
        dialog._get_loaded_printer_head().get_stock_id = lambda: stock.stock_id
        controller = dialog.controller
        controller.get_array_run_state = lambda: "running" if outcome == "running" else "resume_ready"
        controller.get_queue_clear_state = lambda: {"state": "pending" if outcome == "clearing" else "idle"}
        controller.check_if_all_completed = lambda: outcome != "busy"
        machine = dialog.model.machine_model
        machine.is_connected = lambda: outcome != "disconnected"
        machine.is_busy = lambda: False
        machine.get_target_print_pressure = lambda: 0.8
        machine.get_print_pulse_width = lambda: 1400
        seen = []
        def confirm(review):
            seen.append(review.completed)
            if outcome == "cancel":
                review.reject()
                return review.result()
            review.accept()
            assert review.error.text() and not review.result()
            review.reason.setText("Refilled")
            review.ack.setChecked(True)
            review.dry.setChecked(True)
            review.suspect.setText("Z99")
            review.accept()
            assert "completed" in review.error.text() and not review.result()
            review.suspect.clear()
            review.accept()
            if outcome == "changed":
                machine.get_print_pulse_width = lambda: 1500
            if outcome == "swap":
                dialog._get_loaded_printer_head().printer_head_id = "changed"
            return review.result()
        monkeypatch.setattr(RecalibrationDialog, "exec", confirm)
        dialog._apply_previewed_droplet_volume()
        blocked = outcome in ("busy", "disconnected", "clearing", "running")
        assert seen == ([] if blocked else [(first,)]), dialog.bridge_status_label.text()
        if outcome in ("accept", "fill"):
            expected = 11.0 if fill else 25.0
            assert _stock(em, stock.factor_name).effective_volume_nL == expected, dialog.bridge_status_label.text()
            assert em.get_execution_plan_snapshot().calibration_boundaries[-1].suspect_wells == (first,)
        else:
            assert before == _files(em)
            assert dialog._selected_summary_row()[1]


@pytest.mark.parametrize("state", ["partial", "pending", "complete"])
def test_measurement_requires_reconciled_boundary(experiment_model_factory, state):
    model = experiment_model_factory()
    em = _configure(model)
    _apply(em, _stock(em, "Signal"), 10.0)
    stock = _stock(em, "Signal")
    _finish_next(em, stock)
    eligible = model.get_calibration_process_start_eligibility(result_producing=True, stock_id=stock.stock_id)
    assert eligible["application_eligibility_code"] == "recalibration_review"
    assert not eligible["diagnostic_only"]
    _, payload = _review(em, stock, 15.0)
    if state == "pending":
        wid = next(wid for wid, w in em.return_progress_data().items()
                   if not w["reagents"][stock.stock_id]["added_droplets"])
        em.begin_execution_print_intent(well_id=wid, stock_id=stock.stock_id,
            commanded_droplets=1, printer_head_id=stock.printer_head_id)
    else:
        _print(em, stock.stock_id, partial=state == "partial")
    before = _files(em)
    eligibility = em.get_calibration_application_eligibility(stock_id=stock.stock_id, allow_recalibration=True)
    assert not eligibility["ok"]
    with pytest.raises(RuntimeError):
        _commit(em, stock, payload)
    assert before == _files(em)


def test_history_cannot_be_reopened_or_silently_reassigned(experiment_model_factory):
    em, stock, first = _started(experiment_model_factory)
    _, payload = _review(em, stock, 10.04)
    _commit(em, stock, payload)
    plan = em.get_execution_plan_snapshot()
    columns = em.progress_to_key().columns
    assert {f"{stock.stock_id}_10.0nL", f"{stock.stock_id}_10.04nL"} <= set(columns)
    for field, bad in [("suspect_wells", ["Z99"]), ("printer_head_id", "another"),
                       ("completed_wells", []), ("previous_volume_nL", 17.0)]:
        raw = plan.to_dict()
        raw["calibration_boundaries"][0][field] = bad
        with pytest.raises(ValueError):
            ExecutionPlan.from_dict(raw)
    progress = json.loads(Path(em.progress_file_path).read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="cannot reopen"):
        copy_execution_progress_payload(plan, progress, well_id=first, stock_id=stock.stock_id,
                                        added_droplets=0)
    entries = progress["added_droplets"][stock.stock_id]
    entries[next(i for i, n in enumerate(entries) if n)] = 0
    with pytest.raises(ValueError, match="cannot reopen"):
        decode_execution_progress(plan, progress)
    _apply_fill(em, 12.0)
    _, loaded = _reload(experiment_model_factory, em)
    current = loaded.get_execution_plan_snapshot()
    assert current.calibration_boundaries == plan.calibration_boundaries
    assert loaded._execution_well_volumes(current)[first][stock.stock_id] == 10.0


def test_paused_nominal_pass_rebinds_only_after_confirmation(experiment_model_factory):
    em = _configure(experiment_model_factory())
    stock = _stock(em, "Signal")
    head = SimpleNamespace(printer_head_id="original", get_stock_id=lambda: stock.stock_id,
                           get_printing_mode=lambda: stock.printing_mode)
    _preflight_and_prepare(em, head)
    stock = _stock(em, "Signal")
    first = _finish_next(em, stock)
    other = next(w.well_id for w in em.get_execution_plan_snapshot().wells if w.well_id != first)
    canceled = em.begin_execution_print_intent(
        well_id=other, stock_id=stock.stock_id, commanded_droplets=1, printer_head_id=head.printer_head_id)
    em.discard_execution_print_intents([canceled])
    assert em._calibration_execution_context()["resume"]["state"] == "paused"
    _, payload = _review(em, stock, 18.0, replacement=True)
    _commit(em, stock, payload)
    _, loaded = _reload(experiment_model_factory, em)
    event, = loaded.get_execution_plan_snapshot().calibration_boundaries
    assert event.previous_record_id is None
    assert event.previous_volume_nL == 10.0 and event.completed_wells == (first,)
    assert not loaded.validate_authoritative_print_context(head)["ok"]
    _preflight_and_prepare(loaded, payload["printer_head"])
    assert _finish_next(loaded, _stock(loaded, "Signal")) != first


def test_printed_fill_and_earlier_pass_use_their_actual_budget(experiment_model_factory):
    em, stock, first = _started(experiment_model_factory)
    _apply_fill(em, 10.0)
    fill = _stock(em, "Water")
    _print(em, fill.stock_id)
    before = em.get_execution_plan_snapshot()
    preview, payload = _review(em, stock, 11.0)
    result = _commit(em, stock, payload)
    assert result["volume_warning"] and result["volume_warning"] == preview["volume_warning"]
    plan = em.get_execution_plan_snapshot()
    table = pd.read_csv(em.concentration_key_file_path, index_col=0)
    for old, current in zip(before.wells, plan.wells):
        wid = old.well_id
        counts = {d.stock_id: d.target_dispenses for d in old.dispenses}
        assert preview["target_counts_by_well"][wid] == counts
        signal = counts[stock.stock_id] * (10 if wid == first else 11)
        printed = signal + counts[fill.stock_id] * 10 + 10
        assert current.expected_printed_volume_nL == printed
        assert (printed > 100) == (wid != first)
        assert table.loc[wid, "Signal_mM"] == pytest.approx(signal * 10 / (900 + printed))
