import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QInputDialog, QPlainTextEdit

import ApplicationComposition
import View
from ExperimentAuditReader import ExperimentAuditReader
from View import AUDIT_TIMELINE_ROW_ROLE, AuditTimelineTableModel, AuditTimelineWindow, MainWindow
from tests.fakes.fake_qt import workflow_context
from tools.sil.session import SimulationSession, SimulationSessionConfigV1
from tools.virtual_workflows.page_drivers import MainWindowDriver


def _event(event_type, summary, *, level="info", elapsed_s=0.0, details=None, context=None):
    return {
        "schema_version": 1,
        "event_id": f"id-{event_type}",
        "timestamp_utc": "2026-05-25T12:34:56Z",
        "elapsed_s": elapsed_s,
        "event_type": event_type,
        "level": level,
        "summary": summary,
        "details": details or {},
        "context": context or {},
    }


def _write_jsonl(path, events):
    path.write_text(
        "".join(json.dumps(event) + "\n" for event in events),
        encoding="utf-8",
    )


def _model_for_experiment_dir(path):
    return SimpleNamespace(experiment_model=SimpleNamespace(experiment_dir_path=str(path)))


def test_audit_timeline_table_model_exposes_stable_headers_and_data(tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    _write_jsonl(
        audit_path,
        [
            _event(
                "experiment_loaded",
                "Loaded experiment",
                elapsed_s=1.25,
                details={"reaction_count": 3, "stock_solution": "stock-a"},
                context={"experiment_dir_path": str(tmp_path)},
            )
        ],
    )
    rows = ExperimentAuditReader(audit_path=audit_path).read_rows()

    model = AuditTimelineTableModel(rows=rows)

    assert model.rowCount() == 1
    assert model.columnCount() == 7
    assert [
        model.headerData(col, Qt.Horizontal, Qt.DisplayRole)
        for col in range(model.columnCount())
    ] == ["Time", "Elapsed", "Level", "Stock Solution", "Type", "Summary", "Line"]
    assert model.data(model.index(0, model.column_index("time_display")), Qt.DisplayRole) == "2026-05-25 12:34:56 UTC"
    assert model.data(model.index(0, model.column_index("elapsed_display")), Qt.DisplayRole) == "00:00:01.250"
    assert model.data(model.index(0, model.column_index("level")), Qt.DisplayRole) == "info"
    assert model.data(model.index(0, model.column_index("stock_solution")), Qt.DisplayRole) == "stock-a"
    assert model.data(model.index(0, model.column_index("event_type")), Qt.DisplayRole) == "experiment_loaded"
    assert model.data(model.index(0, model.column_index("summary")), Qt.DisplayRole) == "Loaded experiment"
    assert model.data(model.index(0, model.column_index("line_number")), Qt.DisplayRole) == "1"
    assert model.data(model.index(0, 0), AUDIT_TIMELINE_ROW_ROLE) is rows[0]


def test_audit_timeline_window_renders_valid_rows_and_details(qapp, tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    _write_jsonl(
        audit_path,
        [
            _event(
                "print_array_started",
                "Started stock 1 print array",
                elapsed_s=2.0,
                details={"stock_id": "stock-1"},
                context={"operator": "tester"},
            )
        ],
    )

    window = AuditTimelineWindow(model=_model_for_experiment_dir(tmp_path))

    assert window.table_model.rowCount() == 1
    assert "1 event" in window.status_label.text()
    assert window.table_model.row_at(0).stock_solution == "stock-1"
    assert "stock-1" in window.details_text.toPlainText()
    assert "tester" in window.details_text.toPlainText()


def test_audit_timeline_window_handles_missing_and_empty_audit_files(qapp, tmp_path):
    window = AuditTimelineWindow(model=_model_for_experiment_dir(tmp_path))

    assert window.table_model.rowCount() == 0
    assert window.details_text.toPlainText() == ""
    assert "No audit events found" in window.status_label.text()

    (tmp_path / "experiment_audit.jsonl").write_text("", encoding="utf-8")
    window.refresh()

    assert window.table_model.rowCount() == 0
    assert "No audit events found" in window.status_label.text()


def test_audit_timeline_window_shows_malformed_line_diagnostics(qapp, tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    audit_path.write_text(
        json.dumps(_event("experiment_loaded", "Loaded")) + "\n"
        "{bad json\n",
        encoding="utf-8",
    )

    window = AuditTimelineWindow(model=_model_for_experiment_dir(tmp_path))

    assert window.table_model.rowCount() == 2
    malformed_row = window.table_model.row_at(1)
    assert malformed_row.event_type == "audit_parse_error"
    assert malformed_row.level == "warning"
    assert malformed_row.is_valid is False
    assert "bad json" in malformed_row.detail_json


def test_audit_timeline_window_selection_updates_details(qapp, tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    _write_jsonl(
        audit_path,
        [
            _event("experiment_loaded", "Loaded", details={"marker": "first"}),
            _event("print_array_completed", "Completed", elapsed_s=5.0, details={"marker": "second"}),
        ],
    )
    window = AuditTimelineWindow(model=_model_for_experiment_dir(tmp_path))

    window.table.selectRow(1)
    window._on_selection_changed()

    details = window.details_text.toPlainText()
    assert "second" in details
    assert "first" not in details


def test_audit_timeline_table_summary_tooltip_uses_compact_preview(tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    _write_jsonl(
        audit_path,
        [
            _event(
                "calibration_process_completed",
                "Completed calibration",
                details={
                    "stock_solution": "stock-a",
                    "process_name": "PressureSweepCharacterizationProcess",
                    "result_summary": {
                        "volume_nL": 12.3,
                        "cv_pct": 2.5,
                        "latest_compact": {"large": "x" * 1000},
                    },
                },
            )
        ],
    )
    rows = ExperimentAuditReader(audit_path=audit_path).read_rows()
    model = AuditTimelineTableModel(rows=rows)

    tooltip = model.data(model.index(0, model.column_index("summary")), Qt.ToolTipRole)

    assert len(tooltip.splitlines()) <= 10
    assert "Ejection volume nL: 12.3" in tooltip
    assert "x" * 100 not in tooltip


def test_audit_timeline_window_refresh_reloads_appended_events_without_mutating_file(qapp, tmp_path):
    audit_path = tmp_path / "experiment_audit.jsonl"
    first = _event("experiment_loaded", "Loaded")
    second = _event("calibration_session_started", "Calibration started", elapsed_s=3.0)
    _write_jsonl(audit_path, [first])
    window = AuditTimelineWindow(model=_model_for_experiment_dir(tmp_path))
    assert window.table_model.rowCount() == 1

    before = audit_path.read_text(encoding="utf-8")
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(second) + "\n")
    expected_after_append = audit_path.read_text(encoding="utf-8")

    window.refresh()

    assert window.table_model.rowCount() == 2
    assert audit_path.read_text(encoding="utf-8") == expected_after_append
    assert expected_after_append.startswith(before)


def test_main_window_show_experiment_audit_creates_reuses_and_shows_window(monkeypatch):
    instances = []

    class FakeAuditTimelineWindow:
        def __init__(self, parent, model=None):
            self.parent = parent
            self.model = model
            self.refresh = Mock()
            self.show = Mock()
            self.raise_ = Mock()
            self.activateWindow = Mock()
            instances.append(self)

    monkeypatch.setattr(View, "AuditTimelineWindow", FakeAuditTimelineWindow)

    main_window = MainWindow.__new__(MainWindow)
    main_window.model = object()

    MainWindow.show_experiment_audit(main_window)
    MainWindow.show_experiment_audit(main_window)

    assert len(instances) == 1
    assert instances[0].parent is main_window
    assert instances[0].show.call_count == 2
    assert instances[0].raise_.call_count == 2
    assert instances[0].activateWindow.call_count == 2
    instances[0].refresh.assert_called_once_with()


def test_ctrl_shift_a_shortcut_opens_audit_timeline():
    shortcuts = {}

    class RecorderShortcutManager:
        def add_shortcut(self, key, _name, callback):
            shortcuts[key] = callback

    main_window = MainWindow.__new__(MainWindow)
    main_window.shortcut_manager = RecorderShortcutManager()
    main_window.controller = SimpleNamespace()
    main_window.model = SimpleNamespace(
        machine_model=SimpleNamespace(
            step_size=1,
            increase_step_size=Mock(),
            decrease_step_size=Mock(),
        )
    )
    main_window.well_plate_widget = SimpleNamespace(start_print_array=Mock())
    main_window.show_experiment_audit = Mock()

    MainWindow.setup_shortcuts(main_window)
    shortcuts["Ctrl+Shift+A"]()

    main_window.show_experiment_audit.assert_called_once_with()


def test_simulated_main_window_audit_workflow(qapp, tmp_path, monkeypatch):
    def refuse_hardware(*args, **kwargs):
        pytest.fail("Production machine factory invoked by the simulated audit workflow")

    monkeypatch.setattr(ApplicationComposition, "_production_machine_factory", refuse_hardware)
    session = SimulationSession.create(
        SimulationSessionConfigV1(
            qt_ownership="borrowed",
            root_policy="retained",
            session_root=tmp_path / "simulation",
            artifact_retention="retain",
            source_identity="pytest-audit-timeline",
        )
    )
    native_dialogs = Qt.ApplicationAttribute.AA_DontUseNativeDialogs
    previous_dialog_setting = qapp.testAttribute(native_dialogs)

    def click_with_dialog(button, dialog_type, interact):
        handled = False
        errors = []

        def handle_dialog():
            nonlocal handled
            dialog = qapp.activeModalWidget()
            try:
                assert isinstance(dialog, dialog_type)
                interact(dialog)
                assert not dialog.isVisible()
                handled = True
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.close()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(handle_dialog)
        timer.start(0)
        try:
            driver.click(button)
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        assert handled, f"{button.text()} did not open {dialog_type.__name__}"

    try:
        qapp.setAttribute(native_dialogs, True)
        main_window = session.launch()
        assert main_window.runtime_context.is_simulation
        assert not main_window.runtime_context.hardware_access_allowed
        driver = MainWindowDriver(workflow_context(qapp, main_window))
        model = session.components.model
        experiment = model.experiment_model
        experiment.metadata["name"] = "audit-workflow"
        experiment.initialize_experiment()
        audit_path = Path(experiment.experiment_audit_file_path)
        assert audit_path.is_relative_to(tmp_path / "simulation" / "experiments")
        assert model.record_experiment_audit_event("experiment_loaded", "Loaded experiment")
        assert model.record_experiment_audit_event("calibration_session_started", "Calibration started")
        original_audit = audit_path.read_bytes()

        driver.click(main_window.audit_timeline_button)
        timeline = main_window.audit_timeline_window
        assert timeline.isVisible()
        assert timeline.table_model.rowCount() == 2

        note = "Verify audit history.\nThis line is saved in the note details."

        def enter_note(dialog):
            field = dialog.findChild(QPlainTextEdit)
            field.setPlainText(note)
            buttons = dialog.findChild(QDialogButtonBox)
            driver.click(buttons.button(QDialogButtonBox.StandardButton.Ok))

        click_with_dialog(timeline.add_note_button, QInputDialog, enter_note)
        assert "Verify audit history." in timeline.details_text.toPlainText()
        audit_with_note = audit_path.read_bytes()
        assert audit_with_note.startswith(original_audit)
        appended_record, = audit_with_note[len(original_audit):].splitlines()
        assert json.loads(appended_record)["details"]["note"] == note

        def visible_events():
            table_model = timeline.table_model
            return [table_model.row_at(index).event_type for index in range(table_model.rowCount())]

        expected_events = ["experiment_loaded", "calibration_session_started", "operator_note_added"]
        driver.click(timeline.refresh_button)
        assert visible_events() == expected_events

        export_path = tmp_path / "audit.md"

        def select_export(dialog, destination):
            assert dialog.windowTitle() == "Export Audit Markdown"
            dialog.setDirectory(str(destination.parent))
            dialog.selectFile(destination.name)
            buttons = dialog.findChild(QDialogButtonBox)
            driver.click(buttons.button(QDialogButtonBox.StandardButton.Save))

        click_with_dialog(
            timeline.export_markdown_button, QFileDialog,
            lambda dialog: select_export(dialog, export_path),
        )
        markdown = export_path.read_text(encoding="utf-8")
        assert all(event in markdown for event in expected_events)
        assert markdown.count("| operator_note_added |") == 1
        assert "This line is saved in the note details." in markdown
        assert audit_path.read_bytes() == audit_with_note

        def cancel_export(dialog):
            buttons = dialog.findChild(QDialogButtonBox)
            driver.click(buttons.button(QDialogButtonBox.StandardButton.Cancel))

        click_with_dialog(timeline.export_markdown_button, QFileDialog, cancel_export)
        assert not (audit_path.parent / "experiment_audit_timeline.md").exists()
        assert audit_path.read_bytes() == audit_with_note

        blocked_path = tmp_path / "blocked.md"

        def block_export_at_write(dialog):
            # After Qt accepts the destination, place a directory at that path.
            dialog.accepted.connect(lambda: blocked_path.mkdir())
            select_export(dialog, blocked_path)

        click_with_dialog(timeline.export_markdown_button, QFileDialog, block_export_at_write)
        assert blocked_path.is_dir()
        assert "Could not export audit" in timeline.status_label.text()
        assert blocked_path.name in timeline.status_label.text()
        assert audit_path.read_bytes() == audit_with_note

        timeline.close()
        assert not timeline.isVisible()
        driver.click(main_window.audit_timeline_button)
        assert main_window.audit_timeline_window is timeline
        assert timeline.isVisible()
        assert visible_events() == expected_events
    finally:
        qapp.setAttribute(native_dialogs, previous_dialog_setting)
        assert session.close()
