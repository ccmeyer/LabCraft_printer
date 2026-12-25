"""Drive the editor on a fresh model after an interrupted second head.

The previous session used a memory-only peer. The editor fixture models an
idle replacement session and an empty rack, not recovery of a physical head.
"""
import pytest
from PySide6.QtWidgets import QMessageBox

from ExecutionRecoveryDialog import ExecutionRecoveryDialog
from hil_rack import machine
from test_authoritative_execution_load import _attach_test_rack
from test_editable_copy_isolation import open_editor
from test_execution_recovery_workflow import _connect
from test_execution_two_stock_workflow import _files
from tests.fakes.fake_qt import drive_modal
from two_pass_helpers import interrupted_second_stock


@pytest.mark.parametrize("mode", ["partial", "missing", "conflict"])
def test_reopened_second_stock_review(
        qapp, experiment_model_factory, machine, fake_serial_main, tmp_path, request, open_editor, monkeypatch, mode):
    run, first, second, before, pending = interrupted_second_stock(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, mode=mode)
    original = run.experiment
    held = _files(original)
    model = _attach_test_rack(experiment_model_factory())
    editor = open_editor(model)
    ctrl = _connect(editor, model)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[2])))
    assert editor._load_selected_design(original.experiment_dir_path, original.experiment_file_path)
    assert not editor.recovery_btn.isHidden()

    detail = {"partial": "1 print and 1 refuel", "missing": "No verified terminal result",
              "conflict": "Conflicting dispense results"}[mode]

    def check_guidance(text):
        assert pending.well_id in text and second.stock_id in text
        assert text.count(detail) == 1
        assert "credits remain saved" in text
        if mode == "partial":
            assert "review" in text.lower()
        else:
            assert "Hold the plate" in text and "Printing is blocked" in text

    assert not editor.lifecycle_banner.isHidden()
    check_guidance(editor.lifecycle_banner.text())

    def inspect(dialog):
        check_guidance(dialog.guidance.text())
        table = dialog.table.model()
        assert table.rowCount() == 48
        key = "review" if mode == "partial" else "uncertain"
        dialog.filter.setCurrentIndex(dialog.filter.findData(key))
        assert dialog.filter.currentData() == key
        rows = [{field: table.index(i, j).data() for j, (_, field) in enumerate(table.columns)}
                for i in range(table.rowCount())]
        row, = [r for r in rows if r["well"] == pending.well_id and r["stock"] == second.stock_id]
        assert row["head"] == pending.dispense.printer_head_id
        assert row["outstanding"] == "—"  # Unknown until review.
        if mode == "partial":
            assert len(rows) == 1 and row["after_review"] == "1"
            assert dialog.action.text() == "Review interrupted dispense"
        else:
            assert row["after_review"] == "—" and dialog.action is None
        dialog.reject()

    drive_modal(qapp, editor.recovery_btn.click, ExecutionRecoveryDialog, inspect)
    assert not warnings and _files(original) == held
    if mode != "partial":
        assert not editor.finish_btn.isEnabled()
        return

    def decide(button, *, change_session=False):
        def choose(box):
            assert box.windowTitle() == "Review interrupted dispense"
            assert pending.well_id in box.text() and second.stock_id in box.text()
            assert pending.dispense.printer_head_id in box.text()
            assert box.defaultButton() is box.button(QMessageBox.Cancel)
            if change_session:
                ctrl.machine.array_recovery_boundary = lambda: (456, 1)
            box.button(button).click()
        drive_modal(qapp, editor.finish_btn.click, QMessageBox, choose)

    decide(QMessageBox.Cancel)
    assert not warnings and not editor._apply_requested and _files(original) == held
    decide(QMessageBox.Yes, change_session=True)
    assert len(warnings) == 1 and "Machine state changed" in warnings.pop()
    assert not editor._apply_requested and _files(original) == held
    decide(QMessageBox.Yes)
    assert not warnings and editor._apply_requested
    model.require_array_projection()
    assert "saved_execution_reload" in model.machine_model.dock_reasons
    report = model.experiment_model.execution_recovery_report()
    decision, = report["decisions"]
    assert decision["intent"]["intent_id"] == pending.intent_id and decision["credited_total"] == 1
    expected = {(sid, well): data["reagents"][sid]["added_droplets"]
                for well, data in before.decode()[2].items() for sid in (first.stock_id, second.stock_id)}
    assert expected[second.stock_id, pending.well_id] == 0
    expected[second.stock_id, pending.well_id] = 1
    assert {(r["stock"], r["well"]): r["credited"] for r in report["deliveries"]} == expected
    assert model.well_plate.get_well(pending.well_id).get_remaining_droplets(second.stock_id) == 1
    assert not report["review_intent"]
