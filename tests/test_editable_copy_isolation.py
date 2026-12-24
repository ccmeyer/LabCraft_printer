"""Real Qt copy publication against a calibrated, machine-facing synthetic plate."""
import copy
import json
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox

from View import MainWindow
from Controller import Controller
from AuthoritativeExecutionLoad import inspect_authoritative_execution
from OptimizationJobs import optimization_job_manager
from test_authoritative_execution_load import _attach_test_rack
from test_execution_fill_workflow import _configure, _stock
from test_execution_dispense_recovery import _interrupted
from test_execution_pass_start_cache import _configure_design
from test_execution_two_stock_workflow import _apply, _files, _print
from test_experiment_design_reagent_headtype_integration import _build_real_dialog
from test_optimization_jobs import wait_for


def _source(factory, aborted):
    model = _attach_test_rack(factory())
    em = _configure(model)
    if aborted:
        stock = _stock(em, "Signal")
        _apply(em, stock, 12.0)
        _print(em, stock.stock_id, partial=True)
        em.transition_execution_plan_terminal("aborted", "synthetic interruption")
    paths = []
    em.set_calibration_manager(SimpleNamespace(
        update_calibration_file_path=paths.append,
        _require_idle_for_experiment_transition=lambda: None,
        paths=paths,
    ))
    return model


def test_finalize_without_fill_only_assigns_heads_for_planned_stocks(experiment_model_factory):
    model = _attach_test_rack(experiment_model_factory())
    em = model.experiment_model
    _configure_design(em)
    model.load_experiment_from_model(finalize_execution_plan=True)
    stocks = {stock.stock_id for stock in em.get_execution_plan_snapshot().stocks}
    assert {head.get_stock_id() for head in model.printer_head_manager.get_all_printer_heads()
            if not head.is_calibration_chip()} == stocks
    em.load_experiment(em.experiment_file_path, em.experiment_dir_path)
    model.load_authoritative_execution_runtime()
    model.require_array_projection()


def _snapshot(model):
    em = model.experiment_model
    return (
        em.experiment_dir_path, em.get_execution_plan_snapshot(), model._rack_runtime_plan_id,
        tuple(model.printer_head_manager.get_all_printer_heads()),
        tuple(w.get_assigned_reaction() for w in model.well_plate.get_all_wells()),
        copy.deepcopy(em._build_progress_payload_from_runtime()),
        copy.deepcopy(em.applied_imaging_calibrations),
        tuple(getattr(em._calibration_manager, "paths", ())), _files(em),
    )


@pytest.fixture
def open_editor(qapp, monkeypatch):
    dialogs = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)

    def build(model):
        editor = _build_real_dialog(model.experiment_model)
        dialogs.append(editor)
        editor._auto_timer.stop()
        editor.auto_update_chk.setChecked(False)
        editor._gripper_lock_connection = model.rack_model.gripper_updated.connect(editor._refresh_all_lock_states)
        editor.runtime_model = editor.main_window.model = model
        editor.main_window.controller = SimpleNamespace(
            get_array_run_state=lambda: "idle", check_if_all_completed=lambda: True,
            get_queue_clear_state=lambda: {"state": "idle"}, _set_array_run_state=lambda _: None)
        editor.main_window.controller.require_editor_handoff = MethodType(
            Controller.require_editor_handoff, editor.main_window.controller)
        editor.main_window.controller.finish_editor_handoff = MethodType(
            Controller.finish_editor_handoff, editor.main_window.controller)
        editor.main_window.controller.model = model
        editor.main_window.activate_authoritative_execution = MethodType(
            MainWindow.activate_authoritative_execution, editor.main_window)
        editor.main_window.complete_experiment_design = MethodType(
            MainWindow.complete_experiment_design, editor.main_window)
        return editor

    yield build
    for editor in dialogs:
        editor._allow_close_without_prompt = True
        editor.close()
    service = optimization_job_manager()
    stopped = []
    service.shutdown(lambda: stopped.append(True))
    wait_for(qapp, lambda: stopped)
    qapp.removeEventFilter(service)
    qapp._optimization_job_manager = None
    service.deleteLater()


def _copy(qapp, editor, destination, *, success=True):
    source = Path(editor.model.experiment_file_path)
    results = []
    editor.optimization_finished.connect(lambda *args: results.append(args))
    editor._start_duplicate_design_job(
        source, source.parent, destination.name, destination, json.loads(source.read_bytes()))
    wait_for(qapp, lambda: results)
    assert results[0][0] is success, results


@pytest.mark.parametrize("aborted", [True, False])
def test_close_copy_keeps_live_plate_and_does_not_export_legacy_progress(
        qapp, tmp_path, experiment_model_factory, open_editor, aborted):
    model = _source(experiment_model_factory, aborted)
    em = model.experiment_model
    before = _snapshot(model)
    editor = open_editor(model)
    destination = tmp_path / "Draft"
    _copy(qapp, editor, destination)
    draft = editor.model
    editor.close()
    # Even a stale callback cannot explicitly redirect the source snapshot.
    with pytest.raises(RuntimeError, match="different experiment"):
        em.create_progress_file(str(destination / "progress.json"))
    if aborted:
        with pytest.raises(RuntimeError, match="read-only"):
            em.create_progress_file()
    assert json.loads((destination / "progress.json").read_bytes()) == {}
    assert _snapshot(model) == before
    assert draft is not em
    assert draft._runtime_well_plate is None
    assert draft._calibration_manager is None
    assert draft.get_execution_plan_snapshot() is None
    assert not (destination / "execution_plan.json").exists()
    assert not (destination / "execution_resume.json").exists()


def test_real_copy_finalize_and_reload_are_fresh(qapp, tmp_path, experiment_model_factory, open_editor):
    model = _source(experiment_model_factory, True)
    em = model.experiment_model
    source = Path(em.experiment_dir_path)
    before = _snapshot(model)
    editor = open_editor(model)
    destination = tmp_path / "NewRun"
    _copy(qapp, editor, destination)
    assert _snapshot(model) == before
    assert editor.model._runtime_well_plate is None
    old_generation = model._plate_generation
    editor.main_window.controller._array_context = {"stock_id": "old"}
    editor._on_finish()
    wait_for(qapp, lambda: not optimization_job_manager().busy)
    assert editor.main_window.controller._array_context is None
    assert model._plate_generation != old_generation
    new_run = _snapshot(model)
    Controller._handle_array_well_complete(editor.main_window.controller,
        well_id="A1", stock_id="Signal_10.00_mM", target_droplets=1,
        plate_generation=old_generation)
    assert _snapshot(model) == new_run
    assert editor._apply_requested, editor.status_lbl.text()
    assert model.experiment_model is editor.model is em
    assert Path(em.experiment_dir_path) == destination
    assert Path(em._calibration_manager.paths[-1]) == destination / "calibration.json"
    assert em.get_execution_plan_snapshot().plan_id != before[1].plan_id
    assert all(not s.calibration_record_key for s in em.get_execution_plan_snapshot().stocks)
    assert not set(before[3]).intersection(model.printer_head_manager.get_all_printer_heads())
    model.require_array_projection()
    bundle = inspect_authoritative_execution(destination, json.loads(Path(em.experiment_file_path).read_bytes()))
    assert bundle.valid, bundle.issues
    assert bundle.plan == em.get_execution_plan_snapshot()
    assert bundle.resume is None
    assert bundle.progress_wells and all(
        row["added_droplets"] == 0 for well in bundle.progress_wells.values()
        for row in well["reagents"].values())
    assert {str(p.relative_to(source)): p.read_bytes() for p in source.rglob("*") if p.is_file()} == before[-1]


def test_copy_of_untouched_prepared_design_can_be_reopened_after_discard(
        qapp, tmp_path, experiment_model_factory, open_editor):
    model = _attach_test_rack(experiment_model_factory())
    em = model.experiment_model
    _configure_design(em)
    model.load_experiment_from_model(finalize_execution_plan=True)
    before = _snapshot(model)
    editor = open_editor(model)
    dest = tmp_path / "Unprinted"
    _copy(qapp, editor, dest)
    editor.reject()
    assert _snapshot(model) == before
    reopened = open_editor(model)
    reopened._load_selected_design(str(dest), str(dest / "experiment_design.json"))
    wait_for(qapp, lambda: not optimization_job_manager().busy)
    assert reopened.model is not em
    assert reopened.model.metadata["name"] == dest.name
    with pytest.raises(RuntimeError, match="different experiment"):
        reopened.model.create_progress_file(em.progress_file_path)
    reopened.close()
    assert _snapshot(model) == before


@pytest.mark.parametrize("fault", ["collision", "cancel", "load", "orphan", "progress", "busy"])
def test_rejected_publication_or_handoff_leaves_runtime_intact(
        qapp, tmp_path, experiment_model_factory, open_editor, monkeypatch, fault):
    model = _source(experiment_model_factory, True)
    em = model.experiment_model
    before = _snapshot(model)
    editor = open_editor(model)
    destination = tmp_path / "Draft"
    if fault == "collision":
        destination.mkdir()
        (destination / "keep").write_text("unrelated")
        _copy(qapp, editor, destination, success=False)
        assert (destination / "keep").read_text() == "unrelated"
        assert editor.model is em
    elif fault == "cancel":
        optimization_job_manager().phase_changed.connect(
            lambda _, phase: editor._optimization_ui.cancel() if phase == "Copy ready" else None)
        _copy(qapp, editor, destination, success=False)
        assert not destination.exists()
        assert editor.model is em
    else:
        _copy(qapp, editor, destination)
        draft = editor.model
        if fault == "load":
            assert editor._load_selected_design(str(destination), str(destination / "missing")) is False
        else:
            if fault == "busy":
                editor.main_window.controller.check_if_all_completed = lambda: False
            else:
                filename = "execution_resume.json" if fault == "orphan" else "progress.json"
                (destination / filename).write_bytes(before[-1][filename])
            evidence = _files(draft)
            editor._finish_computed_design()
            assert not editor._apply_requested
            assert _files(draft) == evidence
        assert editor.model is draft
    assert _snapshot(model) == before
    assert not list(tmp_path.glob(".*.staging-*"))


def test_switch_between_saved_runs_requires_explicit_load(
        qapp, tmp_path, experiment_model_factory, open_editor):
    model = _source(experiment_model_factory, True)
    other = _source(experiment_model_factory, False).experiment_model
    before = _snapshot(model)
    editor = open_editor(model)
    destination = tmp_path / "Draft"
    _copy(qapp, editor, destination)
    assert editor._load_selected_design(other.experiment_dir_path, other.experiment_file_path)
    assert _snapshot(model) == before
    assert editor.model.get_execution_plan_snapshot() == other.get_execution_plan_snapshot()
    editor._on_finish()
    assert editor._apply_requested, editor.status_lbl.text()
    model.require_array_projection()
    assert model.experiment_model.experiment_dir_path == other.experiment_dir_path
    assert model.experiment_model.get_execution_plan_snapshot() == other.get_execution_plan_snapshot()
    assert json.loads((destination / "progress.json").read_bytes()) == {}


def test_unresolved_result_cannot_be_finalized_or_inherited(
        qapp, tmp_path, experiment_model_factory, open_editor):
    model, em, _, _ = _interrupted(experiment_model_factory)
    _attach_test_rack(model)
    before = _snapshot(model)
    with pytest.raises(RuntimeError, match="recorded execution"):
        model.load_experiment_from_model(finalize_execution_plan=True)
    editor = open_editor(model)
    dest = tmp_path / "Clean"
    _copy(qapp, editor, dest)
    assert _snapshot(model) == before
    assert editor.model.get_authoritative_execution_bundle() is None
    assert not editor.model.progress_data
    assert not (dest / "execution_resume.json").exists()
    assert not (dest / "execution_calibrations.json").exists()
    assert not editor.model.applied_imaging_calibrations["records"]


def test_rejected_activation_restores_previous_plate(
        qapp, experiment_model_factory, open_editor, monkeypatch):
    model = _source(experiment_model_factory, True)
    other = _source(experiment_model_factory, False).experiment_model
    before = _snapshot(model)
    editor = open_editor(model)
    assert editor._load_selected_design(other.experiment_dir_path, other.experiment_file_path)
    def fail():
        raise RuntimeError("injected validation error")
    monkeypatch.setattr(model, "load_authoritative_execution_runtime", fail)
    editor._on_finish()
    assert not editor._apply_requested
    assert _snapshot(model) == before
    assert editor.model is not model.experiment_model


@pytest.mark.parametrize("failure", ["assign_heads", "write_plan"])
def test_failure_after_projection_never_reconnects_old_plan_to_new_wells(
        qapp, tmp_path, experiment_model_factory, open_editor, monkeypatch, failure):
    model = _source(experiment_model_factory, True)
    em = model.experiment_model
    source = Path(em.experiment_dir_path)
    original = _files(em)
    editor = open_editor(model)
    _copy(qapp, editor, tmp_path / "Draft")
    def fail():
        raise OSError("injected projection failure")
    if failure == "assign_heads":
        monkeypatch.setattr(model, "assign_printer_heads", fail)
    else:
        monkeypatch.setattr(em, "create_or_reuse_initial_execution_plan", fail)
    editor._finish_computed_design()
    assert not editor._apply_requested
    assert model._rack_runtime_plan_id is None
    assert em._runtime_well_plate is None
    assert em.get_execution_plan_finalization_error()
    assert em._calibration_manager.paths[-1] == em.calibration_file_path
    original_name = em.metadata["name"]
    editor.model.metadata["name"] = "Still editing the failed draft"
    assert em.metadata["name"] == original_name
    assert all(not well.get_assigned_reaction() for well in model.well_plate.get_all_wells())
    with pytest.raises(RuntimeError):
        model.require_array_projection()
    assert {str(p.relative_to(source)): p.read_bytes() for p in source.rglob("*") if p.is_file()} == original


@pytest.mark.parametrize("fault", ["rack", "folder", "draft"])
def test_print_refused_before_any_motion(experiment_model_factory, tmp_path, fault):
    model = _source(experiment_model_factory, False)
    em = model.experiment_model
    if fault == "rack":
        model._rack_runtime_plan_id = "other"
    elif fault == "folder":
        em.experiment_dir_path = str(tmp_path / "other")
        em.update_all_paths()
    else:
        dest = tmp_path / "draft"
        before = _snapshot(model)
        assert em.create_editable_design_copy(em.experiment_dir_path, str(dest), "draft")
        assert _snapshot(model) == before
        em.load_experiment(str(dest / "experiment_design.json"), str(dest))
        assert em._runtime_well_plate is None
    errors = []
    controller = Controller.__new__(Controller)
    QObject.__init__(controller)
    controller.machine = SimpleNamespace()
    controller.model = model
    controller.runtime_context = SimpleNamespace(is_simulation=True)
    controller.error_occurred_signal.connect(lambda *args: errors.append(args))
    controller.print_array()
    assert len(errors) == 1
    assert "plate" in errors[0][1]
    if fault == "draft":
        assert json.loads((dest / "progress.json").read_bytes()) == {}
