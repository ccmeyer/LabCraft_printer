"""M7B recovery with real persistence, synthetic heads and no devices."""
import json
import os
from dataclasses import replace
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QMessageBox, QFileDialog

from Controller import Controller
from ExecutionRecoveryDialog import ExecutionRecoveryDialog
from test_editable_copy_isolation import _copy, open_editor
from ExecutionResumeStore import load_execution_resume, save_execution_resume
from test_authoritative_execution_load import _attach_test_rack
from test_execution_dispense_recovery import _fake_controller, _interrupted, _open
from test_execution_pass_start_cache import _prepared_execution, _preflight_and_prepare
from test_execution_recalibration import _review, _commit
from test_execution_two_stock_workflow import _files, _reload


def _rack_stop(factory):
    model, em, stock, _ = _interrupted(lambda: _attach_test_rack(factory()))
    head = next(h for h in model.printer_head_manager.get_all_printer_heads()
                if not h.is_calibration_chip() and h.get_stock_id() == stock.stock_id)
    return model, em, head


@pytest.mark.parametrize("change", ["head", "stock", "transfer", "during"])
def test_rack_checked_at_decision_boundaries(experiment_model_factory, monkeypatch, change):
    model, em, head = _rack_stop(experiment_model_factory)
    ctrl = _fake_controller(model)
    before = _files(em)
    if change == "head":
        head.printer_head_id = "another"
    elif change == "stock":
        monkeypatch.setattr(head, "get_stock_id", lambda: "wrong")
    elif change == "transfer":
        model.rack_model.expected_gripper_slot_number = 1

    def approve(_):
        assert change == "during"
        head.printer_head_id = "another"
        return True

    with pytest.raises(RuntimeError, match="head|stock|transfer"):
        Controller.review_interrupted_dispense(ctrl, em, approve)
    assert _files(em) == before


def test_uncertain_checkpoint_without_intents_never_unlocks(experiment_model_factory):
    _, em, _, _, head = _prepared_execution(experiment_model_factory)
    _preflight_and_prepare(em, head)
    doc = load_execution_resume(em.execution_resume_file_path)
    save_execution_resume(em.execution_resume_file_path, replace(doc, state="uncertain"))
    model, loaded = _open(experiment_model_factory, em)
    assert not loaded.get_execution_resume_eligibility()["can_activate_runtime"]
    with pytest.raises(RuntimeError, match="uncertain"):
        model.load_authoritative_execution_runtime()


@pytest.mark.parametrize("counts,phase,state", [
    ((6,)*4, "boundary", "review"), (None, "boundary", "uncertain"),
    ((7, 6, 6, 6), "print_unverified", "uncertain"),
    ((7, 7, 6, 6), "between_valves", "uncertain"),
    ((7, 7, 7, 6), "refuel_unverified", "uncertain"),
])
def test_recovery_summary_of_interrupted_well(experiment_model_factory, counts, phase, state):
    _, em, stock, wid = _interrupted(experiment_model_factory, counts, phase)
    original = _files(em)
    report = em.execution_recovery_report()
    assert report["completed_wells"] == 0 and report["total_wells"] == 2
    row = next(r for r in report["deliveries"] if r["well"] == wid and r["stock"] == stock.stock_id)
    assert row["state"] == state and row["outstanding"] is None and row["credited"] == 0
    assert row["after_review"] == (4 if state == "review" else None)
    assert bool(report["review_intent"]) == (state == "review")
    assert report["missing_calibration"] == ([stock.stock_id] if state == "review" else [])
    assert _files(em) == original
    assert _open(experiment_model_factory, em)[1].execution_recovery_report() == report


def test_restart_export_and_calibration_lineage(experiment_model_factory, tmp_path, monkeypatch, qapp):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    before = em.execution_recovery_report()
    def interrupt(_):
        raise OSError("interrupted checkpoint write")
    monkeypatch.setattr(em, "_write_authoritative_transition_resume", interrupt)
    with pytest.raises(OSError, match="interrupted checkpoint"):
        em.review_interrupted_dispense(lambda _: True)
    _, em = _open(experiment_model_factory, em)
    interrupted = em.execution_recovery_report()
    pending = next(r for r in interrupted["deliveries"] if r["state"] == "review")
    assert pending["saved"] == 6 and pending["credited"] == 0 and pending["after_review"] == 4
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    _, change = _review(em, stock, 20., suspect=(wid,), replacement=True)
    _commit(em, stock, change)
    _, em = _reload(experiment_model_factory, em)
    report = em.execution_recovery_report()
    assert report["plan_id"] == before["plan_id"]
    assert report["history"][:len(before["history"])] == before["history"]
    decision, = report["decisions"]
    assert decision["plan_revision"] == before["revision"]
    assert decision["intent"]["intent_id"] == before["review_intent"]
    assert decision["credited_total"] == 6 and decision["reviewed_at_utc"]
    assert not report["missing_calibration"]
    row, = [r for r in report["deliveries"] if r["suspect"]]
    assert row["well"] == wid and row["head"] == "replacement" and row["outstanding"] == 2
    assert row["volume_nL"] == 20 and row["credited_segments"] == [{"count": 6, "volume_nL": 10}]
    dialog = ExecutionRecoveryDialog(None, report, "", None, lambda: None)
    dialog.filter.setCurrentIndex(dialog.filter.findData("suspect"))
    table = dialog.table.model()
    assert table.rowCount() == 1
    assert table.data(table.index(0, 9)) == "6 × 10"
    assert table.data(table.index(0, 11)) == "20.0"
    assert "Head serviced" in dialog.history.toPlainText()
    dialog.deleteLater()
    boundary, = report["calibration_boundaries"]
    assert boundary["previous_head_id"] == stock.printer_head_id and boundary["reason"] == "Head serviced"
    destination = tmp_path / "report.json"
    em.export_execution_recovery(destination, report)
    assert json.loads(destination.read_bytes()) == report


def test_terminal_export_never_changes_original(experiment_model_factory, tmp_path, monkeypatch):
    _, em, _, _ = _interrupted(experiment_model_factory)
    em.transition_execution_plan_terminal("aborted", "hard stop")
    original = _files(em)
    report = em.execution_recovery_report()
    assert report["state"] == "aborted" and not report["review_intent"]
    assert any(r["state"] == "uncertain" for r in report["deliveries"])
    assert report["pending"][0]["dispense"]["result"]["print_completed"] == 6
    destination = tmp_path / "export.json"
    em.export_execution_recovery(destination, report)
    with pytest.raises(FileExistsError):
        em.export_execution_recovery(destination, report)
    with pytest.raises(ValueError):
        em.export_execution_recovery(Path(em.experiment_dir_path) / "report.json", report)
    assert json.loads(destination.read_bytes()) == report
    def fail(*args):
        raise OSError("simulated full disk")
    monkeypatch.setattr(os, "rename" if os.name == "nt" else "link", fail)
    with pytest.raises(OSError, match="full disk"):
        em.export_execution_recovery(tmp_path / "fail.json", report)
    assert not (tmp_path / "fail.json").exists() and not list(tmp_path.glob(".recovery-*"))
    assert _files(em) == original
    model, loaded = _open(experiment_model_factory, em)
    assert loaded.execution_recovery_report() == report
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    assert _files(em) == original


def _connect(editor, model):
    ctrl = editor.main_window.controller
    fake = _fake_controller(model)
    model.machine_model = fake.model.machine_model
    model.machine_model.dock_reasons = set()
    model.machine_model.mark_evap_plate_dock_check_required = model.machine_model.dock_reasons.add
    ctrl.machine = fake.machine
    for name in ("dispense_review_blocker", "_array_recovery_boundary", "review_interrupted_dispense"):
        setattr(ctrl, name, MethodType(getattr(Controller, name), ctrl))
    return ctrl


@pytest.mark.parametrize("reload", [False, True])
def test_editor_recovery_with_disconnect_and_confirmation(
        experiment_model_factory, open_editor, monkeypatch, tmp_path, reload):
    model, em, head = _rack_stop(experiment_model_factory)
    sid = head.get_stock_id()
    before = _files(em)
    editor = open_editor(_attach_test_rack(experiment_model_factory()) if reload else model)
    if reload:
        assert editor._load_selected_design(em.experiment_dir_path, em.experiment_file_path)
        model = editor.runtime_model
    ctrl = _connect(editor, model)
    machine = model.machine_model
    assert not editor.recovery_btn.isHidden()
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(str(args[2])))
    result = tmp_path / "review.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: (str(result), ""))
    dialogs = []

    def inspect(dialog):
        dialogs.append(dialog.guidance.text())
        assert "6 print" in dialogs[-1] and "6 refuel" in dialogs[-1]
        assert "regulator" in dialog.history.toPlainText()
        data = dialog.table.model()
        assert data.rowCount() >= 2
        dialog.filter.setCurrentIndex(dialog.filter.findData("review"))
        assert data.rowCount() == 1 and data.data(data.index(0, 7)) == "4"
        assert data.data(data.index(0, 1)) == sid
        if len(dialogs) <= 4:
            assert dialog.action is None
            return QDialog.Rejected
        if len(dialogs) == 5:
            dialog.export_button.click()
        assert dialog.action.text() == "Review interrupted dispense"
        return QDialog.Accepted

    monkeypatch.setattr(ExecutionRecoveryDialog, "exec", inspect)
    machine.is_connected = lambda: False
    editor.recovery_btn.click()
    machine.is_connected = lambda: True
    ctrl.machine.regulator_motion_fault = {"reason": "home_failed"}
    ctrl.machine.array_recovery_boundary = lambda: None
    editor.recovery_btn.click()
    ctrl.machine.regulator_motion_fault = None
    ctrl.get_queue_clear_state = lambda: {"state": "uncertain"}
    editor.recovery_btn.click()
    ctrl.get_queue_clear_state = lambda: {"state": "idle"}
    machine.motors_are_homed = lambda: False
    editor.recovery_btn.click()
    assert all(word in text for word, text in zip(
        ("Reconnect", "Rehome Regulators", "uncertain", "home the motors"), dialogs, strict=True))
    machine.motors_are_homed = lambda: True
    ctrl.machine.array_recovery_boundary = lambda: (456, 10)
    answers = iter([QMessageBox.Cancel, QMessageBox.Yes])
    def decide(box):
        assert box.defaultButton() is box.button(QMessageBox.Cancel)
        assert "4 pairs will remain" in box.text()
        return next(answers)
    monkeypatch.setattr(QMessageBox, "exec", decide)
    editor.recovery_btn.click()
    assert result.exists() and json.loads(result.read_bytes())["review_intent"]
    assert not editor._apply_requested and _files(em) == before
    editor.recovery_btn.click()
    assert not messages and editor._apply_requested
    model.require_array_projection()
    report = model.experiment_model.execution_recovery_report()
    decision, = report["decisions"]
    assert decision["intent"]["stock_id"] == sid and decision["credited_total"] == 6
    assert model.well_plate.get_well(decision["intent"]["well_id"]).get_remaining_droplets(sid) == 4


def test_aborted_editor_is_history_only_and_copy_is_empty(
        qapp, experiment_model_factory, open_editor, monkeypatch, tmp_path):
    model, em, _ = _rack_stop(experiment_model_factory)
    em.transition_execution_plan_terminal("aborted", "interrupted")
    source = _files(em)
    editor = open_editor(model)
    observed = []

    def inspect(dialog):
        observed.append(dialog.guidance.text())
        assert dialog.action is None
        return QDialog.Rejected

    monkeypatch.setattr(ExecutionRecoveryDialog, "exec", inspect)
    editor.recovery_btn.click()
    assert "cannot be resumed" in observed[0]
    assert not editor.finish_btn.isEnabled()
    _copy(qapp, editor, tmp_path / "Draft")
    assert editor.recovery_btn.isHidden()
    assert editor.model.get_execution_plan_snapshot() is None
    assert not editor.model.progress_data and _files(em) == source


def test_report_rejects_replaced_files_and_stale_export(experiment_model_factory, tmp_path):
    _, em, _, _ = _interrupted(experiment_model_factory)
    report = em.execution_recovery_report()
    assert em.review_interrupted_dispense(lambda _: True)
    dest = tmp_path / "old.json"
    with pytest.raises(RuntimeError, match="changed"):
        em.export_execution_recovery(dest, report)
    assert not dest.exists()
    Path(em.progress_file_path).write_text("{}")
    with pytest.raises(RuntimeError, match="changed"):
        em.execution_recovery_report()


def test_recovered_targets_cannot_be_dispatched_twice(experiment_model_factory):
    model, em, stock, wid = _interrupted(experiment_model_factory, (10,)*4)
    assert em.review_interrupted_dispense(lambda _: True)
    model, em = _reload(experiment_model_factory, em)
    before = _files(em)
    report = em.execution_recovery_report()
    assert report["completed_wells"] == 1
    assert wid not in [w.well_id for w in Controller._get_array_remaining_wells(
        _fake_array(model), stock.stock_id)]
    with pytest.raises(RuntimeError, match="outstanding"):
        em.begin_execution_print_intent(well_id=wid, stock_id=stock.stock_id,
                                        commanded_droplets=1, printer_head_id=stock.printer_head_id)
    assert _files(em) == before


def _fake_array(model):
    return SimpleNamespace(model=model, _array_print_serpentine=False)


def test_checkpoint_repair_does_not_adopt_unrelated_progress(experiment_model_factory):
    from ExecutionProgressStore import copy_execution_progress_payload

    _, em, stock, wid = _interrupted(experiment_model_factory, (10,)*4, reason="complete")
    plan = em.get_execution_plan_snapshot()
    sid = stock.stock_id
    payload = copy_execution_progress_payload(plan, em.get_authoritative_execution_bundle().progress_payload,
                                              well_id=wid, stock_id=sid, added_droplets=10)
    path = Path(em.progress_file_path)
    path.write_text(json.dumps(payload))
    _, repair = _open(experiment_model_factory, em)
    assert repair.get_execution_resume_eligibility()["status"] == "repairable_checkpoint"
    other = next(w.well_id for w in plan.wells if w.well_id != wid)
    altered = copy_execution_progress_payload(plan, payload, well_id=other, stock_id=sid, added_droplets=1)
    path.write_text(json.dumps(altered))
    model, changed = _open(experiment_model_factory, em)
    before = _files(em)
    assert changed.get_execution_resume_eligibility()["status"] == "blocked_checkpoint_progress"
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    assert _files(em) == before


def test_saved_resume_button_uses_normal_load_and_skips_completed_well(
        experiment_model_factory, qapp, open_editor, monkeypatch):
    model, em, stock, wid = _interrupted(experiment_model_factory, (10,)*4)
    assert em.review_interrupted_dispense(lambda _: True)
    loaded = _attach_test_rack(experiment_model_factory())
    editor = open_editor(loaded)
    _connect(editor, loaded)
    assert editor._load_selected_design(em.experiment_dir_path, em.experiment_file_path)
    before = _files(em)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[2])))
    seen = []

    def interact():
        dialog = qapp.activeModalWidget()
        if not isinstance(dialog, ExecutionRecoveryDialog) or dialog.action is None:
            if dialog is not None:
                dialog.reject()
            return
        seen.append((dialog.action.text(), dialog.history.toPlainText()))
        if len(seen) == 1:
            dialog.reject()
        else:
            dialog.action.click()

    for _ in range(2):
        QTimer.singleShot(0, interact)
        editor.recovery_btn.click()
        if len(seen) == 1:
            assert not editor._apply_requested and _files(em) == before
    assert len(seen) == 2 and not warnings
    assert seen[0][0] == "Load Experiment" and "Accepted 10 of 10 pairs" in seen[0][1]
    assert editor._apply_requested and editor.model is loaded.experiment_model
    loaded.require_array_projection()
    remaining = Controller._get_array_remaining_wells(_fake_array(loaded), stock.stock_id)
    assert len(remaining) == 1 and remaining[0].well_id != wid
    report = editor.model.execution_recovery_report()
    assert report["completed_wells"] == 1 and report["decisions"][0]["intent"]["well_id"] == wid


def test_machine_state_change_in_report_blocks_review(experiment_model_factory, open_editor, monkeypatch):
    model, em, _ = _rack_stop(experiment_model_factory)
    editor = open_editor(model)
    ctrl = _connect(editor, model)
    before = _files(em)
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(str(args[2])))
    def disconnect(dialog):
        assert dialog.action is not None
        ctrl.model.machine_model.is_connected = lambda: False
        return QDialog.Accepted
    monkeypatch.setattr(ExecutionRecoveryDialog, "exec", disconnect)
    editor._confirm_dispense_review = lambda _: pytest.fail("Cannot approve while disconnected")
    editor.recovery_btn.click()
    assert "state changed" in messages[0]
    assert not editor._apply_requested and _files(em) == before


def test_no_recovery_capability_still_allows_inspection(experiment_model_factory, open_editor):
    model, em, _ = _rack_stop(experiment_model_factory)
    editor = open_editor(model)
    ctrl = _connect(editor, model)
    del ctrl.machine.array_recovery_boundary
    original = _files(em)
    guidance, action = editor._recovery_options(em.execution_recovery_report())
    assert "compatible controller" in guidance and action is None
    with pytest.raises(RuntimeError):
        ctrl.review_interrupted_dispense(em, lambda _: pytest.fail("unverified recovery"))
    assert _files(em) == original


def test_uncertain_lookahead_targets_have_no_suggested_reprint(experiment_model_factory):
    _, em, _, stock, head = _prepared_execution(experiment_model_factory)
    _preflight_and_prepare(em, head)
    for well in em.get_execution_plan_snapshot().wells:
        em.begin_execution_print_intent(well_id=well.well_id, stock_id=stock.stock_id,
                                        commanded_droplets=10, printer_head_id=head.printer_head_id)
    report = em.execution_recovery_report()
    assert len(report["pending"]) == 2 and report["review_intent"] is None
    affected = [r for r in report["deliveries"] if r["state"] == "uncertain"]
    assert len(affected) == 2 and all(r["outstanding"] is None for r in affected)
    assert all(r["after_review"] is None for r in affected)
