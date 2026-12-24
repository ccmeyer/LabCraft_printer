from __future__ import annotations
from contextlib import contextmanager
from OptimizationJobs import (
    OptimizationRequest, OptimizationOutcome, optimization_job_manager, input_fingerprint,
)
from FixedStock import format_fixed_stock_text, parse_fixed_stock_text
from ExecutionRecoveryDialog import ExecutionRecoveryDialog

# Import your model & dataclasses
from Model import (
    AdditionalConditionSpec,
    DesignSizeLimitError,
    FactorSpec,
    OptionSpec,
    ExperimentModel,
    Well,
    PRINTING_MODE_DROPLET,
    PRINTING_MODE_STREAM,
    normalize_printing_mode,
    infer_printing_mode_from_volume,
    printing_mode_default_ejection_volume_nl,
    printing_mode_allowed_range_nl,
)

from PySide6 import QtCore, QtWidgets, QtGui, QtCharts
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QHBoxLayout, QVBoxLayout, QWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QLabel, QGridLayout, QGroupBox, QPushButton, QComboBox, QSpinBox, QSizePolicy,
    QSpacerItem, QFileDialog, QInputDialog, QMessageBox, QAbstractItemView, QDialog,QLineEdit,QDoubleSpinBox,
    QTabWidget, QCheckBox, QScrollArea, QFormLayout, QFrame
)
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QLabel, QPushButton, QHBoxLayout, QWidget, QGraphicsEllipseItem, QGraphicsScene, QGraphicsView, QGraphicsRectItem
from PySide6.QtGui import QShortcut, QKeySequence, QPixmap, QColor, QPen, QBrush, QImage, QPainter, QIcon
from PySide6.QtCore import Qt, QTimer, QThread, Signal, Slot, QSignalBlocker
from shiboken6 import isValid
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import json
import hashlib
import os
import sys
import random
import time
import shutil
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime
from pathlib import Path
import cv2
import copy
from utilities import ShortcutManager, apply_pressure_plot_style
from ExperimentAuditReader import ExperimentAuditReader, build_audit_markdown
from ConfigurationHistoryReader import ConfigurationHistoryReader
import CalibrationClasses
from typing import Mapping, Sequence, Optional, Any, List, Dict, Tuple, Set
from hardware.profile import CURRENT_PROFILE, LEGACY_PROFILE, HardwareProfile
from ApplicationComposition import PRODUCTION_RUNTIME_CONTEXT, SIMULATION_RUNTIME_CONTEXT

MassCalibrationDialog = None


PROMPTABLE_MANUAL_REFUEL_CHECK_CODES = {
    "missing_refuel_check",
    "required_refuel_check",
    "deferred_refuel_check",
    "failed_refuel_check",
    "unclear_refuel_check",
    "bypassed_refuel_check",
    "stale_refuel_check",
    "settings_unavailable",
    "print_pulse_width_mismatch",
    "refuel_pulse_width_mismatch",
    "print_pressure_mismatch",
    "refuel_pressure_mismatch",
}

_VOLUME_INPUT_ERROR_STYLE = "border:1px solid #8a0303;"
_VOLUME_INPUT_ISSUE_KEY = ("__metadata__", "volumes")


class EditableCopyNameDialog(QInputDialog):
    MINIMUM_DIALOG_WIDTH = 640
    MINIMUM_NAME_FIELD_WIDTH = 480

    def _enforce_minimum_width_constraints(self):
        self.setMinimumWidth(self.MINIMUM_DIALOG_WIDTH)
        name_field = self.findChild(QLineEdit)
        if name_field is not None:
            name_field.setMinimumWidth(self.MINIMUM_NAME_FIELD_WIDTH)

    def _enforce_minimum_widths(self):
        self._enforce_minimum_width_constraints()
        self.resize(
            max(self.MINIMUM_DIALOG_WIDTH, self.width(), self.sizeHint().width()),
            max(self.height(), self.sizeHint().height()),
        )

    def event(self, event):
        handled = super().event(event)
        if event.type() == QtCore.QEvent.Type.LayoutRequest:
            self._enforce_minimum_width_constraints()
        return handled

    def showEvent(self, event):
        super().showEvent(event)
        self._enforce_minimum_widths()
        QTimer.singleShot(0, self._enforce_minimum_widths)


def is_release_candidate_version(version):
    return "-rc" in str(version or "").lower()


def _format_volume_nl(value: float) -> str:
    return f"{float(value):.6g}"


def _user_facing_stock_solution_text(value: Any) -> str:
    """Translate optimizer terminology at the UI boundary."""

    text = str(value or "")
    replacements = (
        ("Stock plan impossible", "Stock solutions unavailable"),
        ("stock plans", "sets of stock solutions"),
        ("Stock plans", "Sets of stock solutions"),
        ("two-stock plan", "two stock solutions"),
        ("Two-stock plan", "Two stock solutions"),
        ("single-stock plan", "single stock solution"),
        ("Single-stock plan", "Single stock solution"),
        ("stock plan", "set of stock solutions"),
        ("Stock plan", "Set of stock solutions"),
    )
    for technical, familiar in replacements:
        text = text.replace(technical, familiar)
    return text


def _printed_final_volume_issue(
    printed_volume_nL: float,
    final_volume_nL: float,
) -> dict | None:
    try:
        printed = float(printed_volume_nL)
        final = float(final_volume_nL)
    except Exception:
        return None
    if printed <= final + 1e-9:
        return None
    return {
        "field": "printed_final_volume",
        "severity": "error",
        "code": "printed_exceeds_final_volume",
        "message": (
            f"Printed Volume ({_format_volume_nl(printed)} nL) cannot exceed "
            f"Final Reaction Volume ({_format_volume_nl(final)} nL). "
            "Lower Printed Volume or increase Final Reaction Volume."
        ),
        "printed_volume_nL": printed,
        "final_reaction_volume_nL": final,
    }


def _apply_volume_issue_style(
    printed_widget: QDoubleSpinBox | None,
    final_widget: QDoubleSpinBox | None,
    issues: Sequence[Mapping[str, Any]],
):
    issue_list = list(issues or [])
    tooltip = "\n".join(
        str(issue.get("message") or "").strip()
        for issue in issue_list
        if str(issue.get("message") or "").strip()
    )
    for widget in (printed_widget, final_widget):
        if widget is None:
            continue
        widget.setStyleSheet(_VOLUME_INPUT_ERROR_STYLE if issue_list else "")
        widget.setToolTip(tooltip if issue_list else "")


def _get_mass_calibration_dialog_class():
    global MassCalibrationDialog
    if MassCalibrationDialog is None:
        from legacy.mass_calibration import MassCalibrationDialog as _MassCalibrationDialog

        MassCalibrationDialog = _MassCalibrationDialog
    return MassCalibrationDialog


class OptionsDialog(QtWidgets.QDialog):
    def __init__(self, title, message, options):
        super().__init__()

        self.setWindowTitle(title)
        self.layout = QtWidgets.QVBoxLayout(self)

        self.message_label = QtWidgets.QLabel(message)
        self.layout.addWidget(self.message_label)

        self.buttons_layout = QtWidgets.QGridLayout()
        self.layout.addLayout(self.buttons_layout)

        self.buttons = []
        for i, option in enumerate(options):
            button = QtWidgets.QPushButton(option)
            button.clicked.connect(lambda _, option=option: self.button_clicked(option))
            self.buttons_layout.addWidget(button, i // 5, i % 5)  # Change 5 to the number of buttons per row
            self.buttons.append(button)

        self.quit_button = QtWidgets.QPushButton("Quit")
        self.quit_button.clicked.connect(self.reject)
        self.layout.addWidget(self.quit_button)

        self.clicked_option = None

    def button_clicked(self, option):
        self.clicked_option = option
        self.accept()

    def exec(self):
        super().exec()
        return self.clicked_option

class RefreshingComboBox(QComboBox):
    aboutToShowPopup = Signal()

    def showPopup(self):
        self.aboutToShowPopup.emit()
        super().showPopup()


AUDIT_TIMELINE_ROW_ROLE = int(Qt.UserRole) + 100


class AuditTimelineTableModel(QtCore.QAbstractTableModel):
    COLUMNS = (
        ("time_display", "Time", Qt.AlignLeft | Qt.AlignVCenter),
        ("elapsed_display", "Elapsed", Qt.AlignRight | Qt.AlignVCenter),
        ("level", "Level", Qt.AlignCenter),
        ("stock_solution", "Stock Solution", Qt.AlignLeft | Qt.AlignVCenter),
        ("event_type", "Type", Qt.AlignLeft | Qt.AlignVCenter),
        ("summary", "Summary", Qt.AlignLeft | Qt.AlignVCenter),
        ("line_number", "Line", Qt.AlignRight | Qt.AlignVCenter),
    )

    def __init__(self, parent=None, rows=None):
        super().__init__(parent)
        self._rows = list(rows or [])

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows or [])
        self.endResetModel()

    def row_at(self, row_index):
        if 0 <= row_index < len(self._rows):
            return self._rows[row_index]
        return None

    def column_index(self, key):
        for idx, (column_key, _label, _alignment) in enumerate(self.COLUMNS):
            if column_key == key:
                return idx
        raise KeyError(key)

    def rowCount(self, parent=QtCore.QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        if parent.isValid():
            return 0
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal and 0 <= section < len(self.COLUMNS):
            return self.COLUMNS[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.row_at(index.row())
        if row is None:
            return None
        column_key, _label, alignment = self.COLUMNS[index.column()]

        if role in (Qt.DisplayRole, Qt.EditRole):
            value = getattr(row, column_key, "")
            return "" if value is None else str(value)
        if role == Qt.TextAlignmentRole:
            return int(alignment)
        if role == AUDIT_TIMELINE_ROW_ROLE:
            return row
        if role == Qt.ToolTipRole:
            if column_key == "summary":
                return getattr(row, "tooltip_text", "")
            return None
        if role == Qt.ForegroundRole:
            level = str(getattr(row, "level", "") or "").lower()
            if level == "error":
                return QBrush(QColor("#b91c1c"))
            if level == "warning":
                return QBrush(QColor("#b45309"))
            if getattr(row, "is_valid", True) is False:
                return QBrush(QColor("#6b7280"))
        return None


class AuditTimelineWindow(QtWidgets.QDialog):
    def __init__(self, parent=None, model=None, reader_factory=None):
        super().__init__(parent)
        self.model = model if model is not None else getattr(parent, "model", None)
        self.reader_factory = reader_factory

        self.setWindowTitle("Experiment Audit Timeline")
        self.resize(1000, 650)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        toolbar = QtWidgets.QHBoxLayout()
        toolbar.setSpacing(8)
        self.refresh_button = QtWidgets.QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.add_note_button = QtWidgets.QPushButton("Add Note")
        self.add_note_button.clicked.connect(self.add_operator_note)
        self.export_markdown_button = QtWidgets.QPushButton("Export Markdown")
        self.export_markdown_button.clicked.connect(self.export_markdown)
        self.status_label = QtWidgets.QLabel("")
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        toolbar.addWidget(self.refresh_button)
        toolbar.addWidget(self.add_note_button)
        toolbar.addWidget(self.export_markdown_button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.status_label)
        layout.addLayout(toolbar)

        splitter = QtWidgets.QSplitter(Qt.Vertical)

        self.table = QtWidgets.QTableView()
        self.table_model = AuditTimelineTableModel(self)
        self.table.setModel(self.table_model)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(
            self.table_model.column_index("summary"),
            QHeaderView.Stretch,
        )

        self.details_text = QtWidgets.QPlainTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        details_font = QtGui.QFont("Consolas")
        details_font.setStyleHint(QtGui.QFont.Monospace)
        self.details_text.setFont(details_font)

        splitter.addWidget(self.table)
        splitter.addWidget(self.details_text)
        splitter.setSizes([430, 220])
        layout.addWidget(splitter, 1)

        selection_model = self.table.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(self._on_selection_changed)

        self.refresh()

    def _make_reader(self):
        if self.reader_factory is not None:
            return self.reader_factory()
        return ExperimentAuditReader(model=self.model)

    def refresh(self, select_row=0):
        try:
            rows = self._make_reader().read_rows()
        except Exception as exc:
            rows = []
            self.status_label.setText(f"Could not read audit: {exc}")
        else:
            self.status_label.setText(self._format_status(rows))

        self.table_model.set_rows(rows)
        if rows:
            row_index = len(rows) - 1 if select_row == "last" else int(select_row or 0)
            row_index = max(0, min(row_index, len(rows) - 1))
            self.table.selectRow(row_index)
            self._set_details(rows[row_index])
        else:
            self.details_text.setPlainText("")

    def _format_status(self, rows):
        count = len(rows or [])
        if count == 0:
            return "No audit events found"
        warnings = sum(1 for row in rows if str(getattr(row, "level", "")).lower() == "warning")
        errors = sum(1 for row in rows if str(getattr(row, "level", "")).lower() == "error")
        parts = [f"{count} event" if count == 1 else f"{count} events"]
        if warnings:
            parts.append(f"{warnings} warning" if warnings == 1 else f"{warnings} warnings")
        if errors:
            parts.append(f"{errors} error" if errors == 1 else f"{errors} errors")
        return " | ".join(parts)

    def _selected_row(self):
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return None
        selected = selection_model.selectedRows()
        if not selected:
            return None
        return self.table_model.row_at(selected[0].row())

    def _set_details(self, row):
        self.details_text.setPlainText(str(getattr(row, "detail_json", "") or ""))

    def _on_selection_changed(self, *_args):
        row = self._selected_row()
        if row is None:
            self.details_text.setPlainText("")
            return
        self._set_details(row)

    @staticmethod
    def _operator_note_summary(note_text):
        lines = str(note_text or "").splitlines()
        first_line = lines[0].strip() if lines else ""
        if len(first_line) > 80:
            first_line = first_line[:77] + "..."
        return f"Operator note added: {first_line}"

    def add_operator_note(self):
        note_text, ok = QtWidgets.QInputDialog.getMultiLineText(
            self,
            "Add Operator Note",
            "Note:",
        )
        if not ok:
            return

        note_text = str(note_text or "").strip()
        if not note_text:
            self.status_label.setText("Operator note was empty")
            return

        try:
            recorder = getattr(self.model, "record_experiment_audit_event", None)
            if not callable(recorder):
                self.status_label.setText("Could not add operator note")
                return
            event = recorder(
                "operator_note_added",
                self._operator_note_summary(note_text),
                details={"note": note_text},
                level="info",
                context={"source": "audit_timeline_window"},
            )
        except Exception as exc:
            self.status_label.setText(f"Could not add operator note: {exc}")
            return

        if event is None:
            self.status_label.setText("Could not add operator note")
            return

        self.refresh(select_row="last")

    def _default_markdown_export_path(self):
        exp = getattr(self.model, "experiment_model", None)
        exp_dir = getattr(exp, "experiment_dir_path", None)
        if exp_dir:
            return os.path.join(os.fspath(exp_dir), "experiment_audit_timeline.md")
        return "experiment_audit_timeline.md"

    def export_markdown(self):
        default_path = self._default_markdown_export_path()
        selected = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Audit Markdown",
            default_path,
            "Markdown files (*.md);;Text files (*.txt);;All files (*)",
        )
        file_path = selected[0] if isinstance(selected, tuple) else selected
        if not file_path:
            return

        try:
            reader = self._make_reader()
            rows = reader.read_rows()
            markdown = build_audit_markdown(rows, audit_path=reader.get_audit_path())
            Path(file_path).write_text(markdown, encoding="utf-8")
        except Exception as exc:
            self.status_label.setText(f"Could not export audit: {exc}")
            return

        self.status_label.setText(f"Exported audit markdown to {file_path}")


class ConfigurationChangePreviewDialog(QtWidgets.QDialog):
    """Modal, assessment-driven preview for guarded coordinate changes."""

    def __init__(self, assessment, parent=None):
        super().__init__(parent)
        self.assessment = copy.deepcopy(dict(assessment))
        self.outcome = "cancelled"
        self.setWindowTitle("Review Configuration Change")
        self.resize(860, 680)
        layout = QtWidgets.QVBoxLayout(self)

        result = self.assessment.get("result", "reject")
        workflow = self.assessment.get("workflow")
        target = ", ".join(self.assessment.get("target_keys", []))
        heading_text = (
            f"{result.replace('_', ' ').title()}: {target}\n"
            f"Policy {self.assessment.get('policy_id')} "
            f"({str(self.assessment.get('policy_sha256', ''))[:12]})\n"
            f"Proposal {str(self.assessment.get('proposal_sha256', ''))[:12]}"
        )
        restore_evidence = self.assessment.get("preconditions", {}).get("restore")
        if workflow == "configuration_restore" and isinstance(restore_evidence, dict):
            manifest = restore_evidence.get("backup_manifest", {})
            heading_text += (
                f"\nVerified backup transaction {restore_evidence.get('transaction_id')}"
                f"\nManifest {str(manifest.get('raw_sha256', ''))[:12]}"
            )
        heading = QtWidgets.QLabel(heading_text)
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.table = QtWidgets.QTableWidget(0, 8, self)
        self.table.setHorizontalHeaderLabels(
            ["Target", "Old X/Y/Z", "Proposed X/Y/Z", "Delta X", "Delta Y", "Delta Z", "Largest", "Rule"]
        )
        rows = self.assessment.get("changes", [])
        self.table.setRowCount(len(rows))
        rules = self.assessment.get("threshold_results", [])
        for row_index, change in enumerate(rows):
            before = change.get("before")
            proposed = change.get("proposed")
            signed = change.get("signed_delta") or {}
            absolute = change.get("absolute_delta") or {}
            numeric = [value for value in absolute.values() if isinstance(value, int)]
            rule = next(
                (item.get("rule", "") for item in rules if item.get("target_key") == change.get("target_key")),
                "",
            )
            values = (
                change.get("target_key", ""),
                "new" if before is None else f"{before.get('X')}/{before.get('Y')}/{before.get('Z')}",
                (
                    "removed by exact backup"
                    if proposed is None
                    else f"{proposed.get('X')}/{proposed.get('Y')}/{proposed.get('Z')}"
                ),
                signed.get("X"), signed.get("Y"), signed.get("Z"),
                max(numeric) if numeric else ("removed" if proposed is None else "new"),
                rule,
            )
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, QtWidgets.QTableWidgetItem(str(value)))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

        checks = QtWidgets.QPlainTextEdit(self)
        checks.setReadOnly(True)
        checks.setMaximumHeight(150)
        checks.setPlainText(
            "\n".join(
                f"{'PASS' if item.get('passed') else 'REJECT'} — {item.get('code')}: {item.get('message')}"
                for item in self.assessment.get("hard_checks", [])
            )
        )
        layout.addWidget(checks)

        authorization_consequence = self.assessment.get("authorization_consequence")
        if authorization_consequence == "verified_by_controlled_calibration":
            notice_text = (
                "This completed calibration contains fresh controlled machine-position "
                "evidence. Saving records the coordinates and verifies the affected "
                "rack or plate target in the same audited transaction."
            )
        elif workflow == "configuration_restore":
            notice_text = (
                "This restores the exact bytes from the verified backup shown above. "
                "Any changed target remains motion-blocked until a separate exact-value "
                "physical or service-record verification is audited."
            )
        elif authorization_consequence == "verified_by_controlled_position_capture":
            notice_text = (
                "This location was captured from fresh, reconciled machine telemetry. "
                "Saving records the coordinate and verifies the exact location in the "
                "same audited transaction."
            )
        else:
            notice_text = (
                "Saving does not verify this target. The changed value remains motion-blocked "
                "until a separate exact-value physical or service-record verification is audited."
            )
        notice = QtWidgets.QLabel(notice_text)
        notice.setWordWrap(True)
        layout.addWidget(notice)

        form = QtWidgets.QFormLayout()
        self.operator_edit = QtWidgets.QLineEdit(self)
        self.reason_edit = QtWidgets.QLineEdit(self)
        acknowledgement_text = self.assessment.get("required_acknowledgement")
        if not acknowledgement_text:
            acknowledgement_text = "I reviewed every displayed coordinate and delta."
        self.acknowledge = QtWidgets.QCheckBox(str(acknowledgement_text), self)
        form.addRow("Operator:", self.operator_edit)
        form.addRow("Reason:", self.reason_edit)
        form.addRow("", self.acknowledge)
        layout.addLayout(form)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = QtWidgets.QPushButton("Cancel", self)
        if result == "reject":
            action_text = "Record Rejection and Close"
        elif authorization_consequence == "verified_by_controlled_calibration":
            action_text = "Save Verified Calibration"
        elif workflow == "configuration_restore":
            action_text = "Restore Exact Backup and Revoke Changed Targets"
        elif authorization_consequence == "verified_by_controlled_position_capture":
            action_text = "Save Verified Location"
        else:
            action_text = "Save and Revoke"
        self.action_button = QtWidgets.QPushButton(action_text, self)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.action_button)
        layout.addLayout(buttons)
        self.cancel_button.clicked.connect(self.reject)
        self.action_button.clicked.connect(self._finish)

    def _finish(self):
        operator = self.operator_edit.text().strip()
        reason = self.reason_edit.text().strip()
        if not operator or not reason:
            QMessageBox.warning(self, "Information Required", "Operator and reason are required for the audit event.")
            return
        if self.assessment.get("result") != "reject":
            if not self.acknowledge.isChecked():
                QMessageBox.warning(self, "Review Required", "Acknowledge the displayed coordinate deltas.")
                return
            self.outcome = "accepted"
        else:
            self.outcome = "rejected"
        self.accept()

    def review_result(self):
        self.exec()
        return self.result_payload()

    def result_payload(self):
        return {
            "outcome": self.outcome,
            "operator": self.operator_edit.text().strip(),
            "reason": self.reason_edit.text().strip(),
            "confirmation": {
                "proposal_sha256": self.assessment.get("proposal_sha256"),
                "acknowledged": self.acknowledge.isChecked(),
                "acknowledgement_version": self.assessment.get(
                    "confirmation_version"
                ),
            },
        }


class ControlledCalibrationPromotionDialog(QtWidgets.QDialog):
    """Review immutable calibration evidence before a non-mutating promotion."""

    def __init__(self, candidate, parent=None):
        super().__init__(parent)
        self.candidate = copy.deepcopy(dict(candidate))
        self.setWindowTitle("Verify Controlled Calibration Evidence")
        self.resize(760, 620)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(
            QtWidgets.QLabel(
                "This target is backed by a completed controlled calibration. "
                "Promoting it records a new verification event and does not change "
                "configuration coordinates.",
                self,
            )
        )

        details = QtWidgets.QPlainTextEdit(self)
        details.setReadOnly(True)
        capture_rows = []
        for index, capture in enumerate(self.candidate.get("captures", []), 1):
            capture_rows.append(
                {
                    "point": capture.get("target_key") or f"legacy point {index}",
                    "captured_position": capture.get("captured_position"),
                    "expected_position": capture.get("expected_position"),
                    "ready": capture.get("ready"),
                    "reason_codes": capture.get("reason_codes"),
                }
            )
        details.setPlainText(
            json.dumps(
                {
                    "target": self.candidate.get("target_key"),
                    "workflow": self.candidate.get("workflow"),
                    "source_event": self.candidate.get("source_event_path"),
                    "source_time": self.candidate.get("source_created_at_utc"),
                    "history_integrity": self.candidate.get("integrity"),
                    "proposal_sha256": self.candidate.get("proposal_sha256"),
                    "captures": capture_rows,
                    "deltas": self.candidate.get("deltas", []),
                },
                indent=2,
                sort_keys=True,
            )
        )
        layout.addWidget(details)

        form = QtWidgets.QFormLayout()
        self.operator_edit = QtWidgets.QLineEdit(self)
        self.reason_edit = QtWidgets.QLineEdit(self)
        self.acknowledge = QtWidgets.QCheckBox(
            "I reviewed the point captures, deltas, source event, and verified history integrity.",
            self,
        )
        form.addRow("Operator:", self.operator_edit)
        form.addRow("Reason:", self.reason_edit)
        form.addRow("", self.acknowledge)
        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Cancel, parent=self
        )
        self.promote_button = buttons.addButton(
            "Verify From Calibration Evidence",
            QtWidgets.QDialogButtonBox.AcceptRole,
        )
        buttons.rejected.connect(self.reject)
        self.promote_button.clicked.connect(self._accept_if_complete)
        layout.addWidget(buttons)

    def _accept_if_complete(self):
        if not self.operator_edit.text().strip() or not self.reason_edit.text().strip():
            QMessageBox.warning(
                self, "Operator and Reason Required", "Enter an operator name and reason."
            )
            return
        if not self.acknowledge.isChecked():
            QMessageBox.warning(
                self,
                "Review Required",
                "Acknowledge the displayed controlled-calibration evidence.",
            )
            return
        self.accept()

    def review_result(self):
        return {
            "operator": self.operator_edit.text().strip(),
            "reason": self.reason_edit.text().strip(),
        }


class LocationVerificationDialog(QtWidgets.QDialog):
    """Acknowledge one current saved location without transcribing JSON."""

    def __init__(self, snapshot, parent=None):
        super().__init__(parent)
        self.snapshot = copy.deepcopy(dict(snapshot))
        self.setWindowTitle("Verify Saved Location")
        self.resize(560, 320)
        layout = QtWidgets.QVBoxLayout(self)

        target_key = str(self.snapshot.get("target_key") or "")
        value = dict(self.snapshot.get("value") or {})
        machine_id = str(self.snapshot.get("machine_id") or "")
        introduction = QtWidgets.QLabel(
            "Physically confirm the displayed saved position. Verification records "
            "an audit event and allows future movement to this exact value; it does "
            "not move the machine.",
            self,
        )
        introduction.setWordWrap(True)
        layout.addWidget(introduction)

        details = QtWidgets.QPlainTextEdit(self)
        details.setReadOnly(True)
        details.setMaximumHeight(125)
        details.setPlainText(
            f"Machine: {machine_id}\n"
            f"Target: {target_key}\n"
            f"X: {value.get('X')}\nY: {value.get('Y')}\nZ: {value.get('Z')}"
        )
        layout.addWidget(details)

        form = QtWidgets.QFormLayout()
        self.operator_edit = QtWidgets.QLineEdit(self)
        self.operator_edit.setText(str(self.snapshot.get("operator_default") or ""))
        self.acknowledge = QtWidgets.QCheckBox(
            f"I physically verified {target_key} at the exact X/Y/Z values displayed above.",
            self,
        )
        form.addRow("Operator:", self.operator_edit)
        form.addRow("", self.acknowledge)
        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Cancel, parent=self
        )
        self.verify_button = buttons.addButton(
            "Verify Location", QtWidgets.QDialogButtonBox.AcceptRole
        )
        buttons.rejected.connect(self.reject)
        self.verify_button.clicked.connect(self._accept_if_complete)
        layout.addWidget(buttons)

    def _accept_if_complete(self):
        if not self.operator_edit.text().strip():
            QMessageBox.warning(
                self, "Operator Required", "Enter the operator performing verification."
            )
            return
        if not self.acknowledge.isChecked():
            QMessageBox.warning(
                self,
                "Verification Required",
                "Acknowledge that the displayed saved location was physically verified.",
            )
            return
        self.accept()

    def review_result(self):
        return {
            "operator": self.operator_edit.text().strip(),
            "acknowledged": self.acknowledge.isChecked(),
            "acknowledgement_version": self.snapshot.get(
                "acknowledgement_version"
            ),
        }


class ConfigurationHistoryWindow(QtWidgets.QDialog):
    """Read-only configuration audit with explicit verify/restore actions."""

    def __init__(self, parent=None, controller=None):
        super().__init__(parent)
        self.controller = controller if controller is not None else getattr(parent, "controller", None)
        self.rows = []
        self.setWindowTitle("Configuration History")
        self.resize(1050, 650)
        layout = QtWidgets.QVBoxLayout(self)
        toolbar = QtWidgets.QHBoxLayout()
        self.refresh_button = QtWidgets.QPushButton("Refresh")
        self.export_button = QtWidgets.QPushButton("Export Markdown")
        self.import_button = QtWidgets.QPushButton("Import Governed File...")
        self.verify_button = QtWidgets.QPushButton("Verify Current Target...")
        self.restore_button = QtWidgets.QPushButton("Restore Selected Backup...")
        self.status_label = QtWidgets.QLabel("")
        toolbar.addWidget(self.refresh_button)
        toolbar.addWidget(self.export_button)
        toolbar.addWidget(self.import_button)
        toolbar.addWidget(self.verify_button)
        toolbar.addWidget(self.restore_button)
        toolbar.addStretch()
        toolbar.addWidget(self.status_label)
        layout.addLayout(toolbar)

        self.table = QtWidgets.QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ["#", "Time", "Operator", "Type", "Outcome", "Workflow", "Summary"]
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.details = QtWidgets.QPlainTextEdit(self)
        self.details.setReadOnly(True)
        splitter = QtWidgets.QSplitter(Qt.Vertical, self)
        splitter.addWidget(self.table)
        splitter.addWidget(self.details)
        layout.addWidget(splitter)

        self.refresh_button.clicked.connect(self.refresh)
        self.export_button.clicked.connect(self.export_markdown)
        self.import_button.clicked.connect(self.import_governed_file)
        self.verify_button.clicked.connect(lambda: self.verify_current_target())
        self.restore_button.clicked.connect(self.restore_selected)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.refresh()

    def _reader(self):
        service = getattr(self.controller, "configuration_transactions", None)
        return ConfigurationHistoryReader(service)

    def refresh(self):
        try:
            self.rows = self._reader().read_rows()
        except Exception as exc:
            self.rows = []
            self.table.setRowCount(0)
            self.details.setPlainText(str(exc))
            self.status_label.setText("Integrity check failed")
            self.import_button.setEnabled(False)
            self.verify_button.setEnabled(False)
            self.restore_button.setEnabled(False)
            return
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            values = (
                row.sequence,
                row.created_at_utc,
                row.operator,
                row.event_type,
                row.outcome,
                row.workflow,
                row.summary,
            )
            for column, value in enumerate(values):
                self.table.setItem(index, column, QtWidgets.QTableWidgetItem(str(value)))
        self.status_label.setText(f"Integrity verified: {len(self.rows)} event(s)")
        self.import_button.setEnabled(True)
        self.verify_button.setEnabled(True)
        self.restore_button.setEnabled(bool(self.rows))
        if self.rows:
            self.table.selectRow(len(self.rows) - 1)
        else:
            self.details.setPlainText("No post-activation configuration events.")

    def _selected_row(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return None
        index = selected[0].row()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def _show_selected(self):
        row = self._selected_row()
        if row is None:
            return
        self.details.setPlainText(
            json.dumps(row.payload, indent=2, sort_keys=True, ensure_ascii=False)
        )
        self.restore_button.setEnabled(row.payload.get("backup_manifest") is not None)

    def export_markdown(self):
        selected = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Configuration History",
            "configuration-history.md",
            "Markdown files (*.md);;All files (*)",
        )
        path = selected[0] if isinstance(selected, tuple) else selected
        if not path:
            return
        try:
            self._reader().export_markdown(path)
        except Exception as exc:
            self.status_label.setText(f"Export failed: {exc}")
            return
        self.status_label.setText(f"Exported to {path}")

    def verify_current_target(self, target_key=None):
        try:
            reader = self._reader()
            values = reader.current_target_values()
            state = self.controller.configuration_transactions.refresh(allow_pending=False)
            promotion_getter = getattr(
                self.controller, "controlled_calibration_promotion_candidates", None
            )
            promotion_candidates = (
                promotion_getter() if callable(promotion_getter) else {}
            )
            if promotion_candidates is False:
                return
            targets = [
                key for key in sorted(values)
                if state.authorization[key]["state"] == "revoked_pending_verification"
            ]
        except Exception as exc:
            self.status_label.setText(f"Could not load targets: {exc}")
            return
        if not targets:
            self.status_label.setText("No current target requires verification")
            return
        if target_key is None:
            target, ok = QtWidgets.QInputDialog.getItem(
                self, "Verify Configuration Target", "Target:", targets, 0, False
            )
            if not ok:
                return
        else:
            target = str(target_key)
            if target not in targets:
                self.status_label.setText(
                    f"Target {target} does not currently require verification"
                )
                return
        snapshot_getter = getattr(
            self.controller, "configuration_target_verification_snapshot", None
        )
        if not callable(snapshot_getter):
            self.status_label.setText("Target verification is unavailable")
            return
        snapshot = snapshot_getter(target)
        if not snapshot:
            return
        candidate = dict((promotion_candidates or {}).get(target) or {})
        route = snapshot.get("verification_route")

        if route in {"plate_calibration", "rack_calibration"}:
            parent = self.parent()
            is_plate = route == "plate_calibration"
            calibration_label = (
                "Run Plate Calibration" if is_plate else "Run Rack Calibration"
            )
            options = []
            if candidate:
                options.append("Review Existing Calibration")
            options.extend([calibration_label, "Cancel"])
            message = (
                "Plate positions must be verified by completing Plate Calibration."
                if is_plate
                else "Rack positions must be verified by completing Rack Calibration."
            )
            if candidate:
                message += (
                    " Eligible immutable evidence from an earlier completed calibration "
                    "can also be reviewed without motion."
                )
            chooser = getattr(parent, "popup_choice", None)
            choice = (
                chooser(
                    "Calibration Verification Required",
                    message,
                    options,
                    default="Cancel",
                )
                if callable(chooser)
                else "Cancel"
            )
            if choice == "Review Existing Calibration":
                dialog = ControlledCalibrationPromotionDialog(candidate, self)
                if dialog.exec() != QDialog.Accepted:
                    return
                review = dialog.review_result()
                promote = getattr(
                    self.controller, "promote_controlled_calibration", None
                )
                if not callable(promote):
                    self.status_label.setText(
                        "Controlled calibration promotion is unavailable"
                    )
                    return
                result = promote(
                    target,
                    candidate["source_event_id"],
                    operator=review["operator"],
                    reason=review["reason"],
                )
                if result:
                    self.refresh()
                return
            if choice != calibration_label:
                return
            if is_plate and not snapshot.get("calibration_launch_allowed"):
                active_name = snapshot.get("active_plate_name") or "none"
                self.status_label.setText(
                    f"Load or select {target.split(':', 1)[-1]} before calibration; "
                    f"the active plate is {active_name}."
                )
                return
            self.hide()
            if is_plate:
                launcher = getattr(
                    getattr(parent, "well_plate_widget", None),
                    "open_calibration_dialog",
                    None,
                )
            else:
                launcher = getattr(
                    getattr(parent, "rack_box", None),
                    "open_rack_calibration_dialog",
                    None,
                )
            if callable(launcher):
                QtCore.QTimer.singleShot(0, launcher)
            else:
                self.status_label.setText("Calibration launcher is unavailable")
            return

        dialog = LocationVerificationDialog(snapshot, self)
        if dialog.exec() != QDialog.Accepted:
            return
        review = dialog.review_result()
        verify = getattr(
            self.controller, "verify_current_configuration_target", None
        )
        if not callable(verify):
            self.status_label.setText("Location verification is unavailable")
            return
        result = verify(
            snapshot,
            operator=review["operator"],
            acknowledged=review["acknowledged"],
            acknowledgement_version=review["acknowledgement_version"],
        )
        if result:
            self.refresh()

    def import_governed_file(self):
        supported = ["Locations.json", "Plates.json", "RegulatorProfiles.json"]
        filename, ok = QtWidgets.QInputDialog.getItem(
            self,
            "Import Governed Configuration",
            "Document to replace:",
            supported,
            0,
            False,
        )
        if not ok:
            return
        selected = QtWidgets.QFileDialog.getOpenFileName(
            self,
            f"Select reviewed {filename}",
            "",
            "JSON files (*.json);;All files (*)",
        )
        source_path = selected[0] if isinstance(selected, tuple) else selected
        if not source_path:
            return
        parent = self.parent()
        prepare = getattr(self.controller, "prepare_configuration_import", None)
        reviewer = getattr(parent, "review_guarded_configuration_proposal", None)
        if callable(prepare) and callable(reviewer) and getattr(self.controller, "configuration_safety_guard", None) is not None:
            proposal = prepare({filename: source_path})
            if proposal is False:
                return
            if proposal is not None:
                if reviewer(proposal, title="Import Governed Configuration"):
                    self.refresh()
                return
        identity_getter = getattr(parent, "request_configuration_identity", None)
        if not callable(identity_getter):
            return
        identity = identity_getter(
            "Import Governed Configuration",
            f"Replace {filename} with the reviewed file:\n{source_path}",
        )
        if identity is None:
            return
        result = self.controller.import_configuration_files(
            {filename: source_path},
            operator=identity[0],
            reason=identity[1],
        )
        if result:
            self.refresh()

    def restore_selected(self):
        row = self._selected_row()
        if row is None or row.payload.get("backup_manifest") is None:
            return
        parent = self.parent()
        machine_id, ok = QtWidgets.QInputDialog.getText(
            self, "Confirm Physical Machine", "Enter the exact machine ID:"
        )
        if not ok:
            return
        prepare = getattr(self.controller, "prepare_configuration_restore", None)
        reviewer = getattr(parent, "review_guarded_configuration_proposal", None)
        if callable(prepare) and callable(reviewer) and getattr(self.controller, "configuration_safety_guard", None) is not None:
            proposal = prepare(
                row.transaction_id,
                machine_id_confirmation=machine_id.strip(),
            )
            if proposal is False:
                return
            if proposal is not None:
                if reviewer(proposal, title="Restore Configuration Backup"):
                    self.refresh()
                return
        identity_getter = getattr(parent, "request_configuration_identity", None)
        if not callable(identity_getter):
            return
        identity = identity_getter(
            "Restore Configuration Backup",
            f"Restore the exact pre-change files from transaction {row.transaction_id}?",
        )
        if identity is None:
            return
        result = self.controller.restore_configuration_transaction(
            row.transaction_id,
            operator=identity[0],
            reason=identity[1],
            machine_id_confirmation=machine_id.strip(),
        )
        if result:
            self.refresh()

# class ShortcutManager:
#     """Manage application shortcuts and their descriptions."""
#     def __init__(self, parent):
#         self.parent = parent
#         self.shortcuts = []

#     def add_shortcut(self, key_sequence, description, callback):
#         """Add a shortcut to the application and store its description."""
#         shortcut = QShortcut(QKeySequence(key_sequence), self.parent, activated=callback)
#         self.shortcuts.append((key_sequence, description))
#         return shortcut

#     def get_shortcuts(self):
#         """Return a list of shortcuts and their descriptions."""
#         return self.shortcuts


class XyMotionRecoveryDialog(QtWidgets.QDialog):
    """Non-modal, state-driven recovery guide for a terminal gantry failure."""

    def __init__(self, main_window, controller):
        super().__init__(main_window)
        self.main_window = main_window
        self.controller = controller
        self._state = "idle"
        self._previous_state = None
        self._report = {}

        self.setWindowTitle("Gantry Motion Stopped")
        self.setModal(False)
        self.setWindowModality(QtCore.Qt.NonModal)
        self.setMinimumWidth(560)

        layout = QtWidgets.QVBoxLayout(self)
        self.summary_label = QtWidgets.QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(self.summary_label)

        self.detail_label = QtWidgets.QLabel()
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.detail_label)

        self.instruction_label = QtWidgets.QLabel()
        self.instruction_label.setWordWrap(True)
        layout.addWidget(self.instruction_label)

        self.feedback_label = QtWidgets.QLabel()
        self.feedback_label.setWordWrap(True)
        self.feedback_label.setStyleSheet("color: #8B0000; font-weight: 600;")
        self.feedback_label.hide()
        layout.addWidget(self.feedback_label)

        button_row = QtWidgets.QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QtWidgets.QPushButton("Close (Recovery Remains Required)")
        self.close_button.clicked.connect(self.hide)
        button_row.addWidget(self.close_button)
        self.primary_button = QtWidgets.QPushButton()
        self.primary_button.clicked.connect(self._run_primary_action)
        button_row.addWidget(self.primary_button)
        layout.addLayout(button_row)

    def update_report(self, report):
        self._report = dict(report or {})
        summary = self._report.get("summary") or (
            "Gantry motion stopped before reaching its commanded endpoint."
        )
        self.summary_label.setText(str(summary))

        failed_seq32 = self._report.get("failed_command_number")
        failed_command_type = self._report.get("failed_command_type")
        failed_axis = self._report.get("failed_axis")
        if failed_seq32 is None:
            command_detail = (
                "A retained gantry motion-failure latch was detected after reconnecting."
            )
        else:
            type_text = str(failed_command_type or "gantry motion")
            axis_text = f" ({failed_axis} axis)" if failed_axis else ""
            command_detail = (
                f"Failed command: {type_text}{axis_text}, sequence {failed_seq32}."
            )
        log_path = self._report.get("black_box_log_path")
        log_error = self._report.get("black_box_log_error")
        if log_path:
            log_detail = f"Black-box log: {log_path}"
        elif log_error:
            log_detail = f"Black-box log save failed: {log_error}"
        else:
            log_detail = "Black-box log: not available"
        self.detail_label.setText(
            f"{command_detail}\n\nThe MCU did not reset, and canceled commands will not resume.\n\n{log_detail}"
        )

    def set_recovery_state(self, state):
        state = str(state or "idle")
        previous_state = self._state
        self._previous_state = previous_state
        self._state = state
        self.feedback_label.hide()

        if state == "clear_required":
            self.instruction_label.setText(
                "Keep clear of the gantry. Inspect the X/Y/Z travel and limit switches, release any "
                "unexpectedly asserted switch, then confirm the inspection below."
            )
            self.primary_button.setText("I Checked the Machine — Clear Queue")
            self.primary_button.setEnabled(True)
            if previous_state == "clear_pending":
                self._show_feedback(
                    "Clear Queue was not confirmed by a settled, unpaused MCU. Check the connection "
                    "and machine, then try again."
                )
        elif state == "clear_pending":
            self.instruction_label.setText(
                "The Clear request was sent. Waiting for the MCU to confirm an empty, settled, "
                "unpaused command queue."
            )
            self.primary_button.setText("Clearing Queue…")
            self.primary_button.setEnabled(False)
        elif state == "home_required":
            self.instruction_label.setText(
                "Clear Queue was confirmed. Make sure the motion envelope is clear, then run the "
                "required full-machine Home."
            )
            self.primary_button.setText("Home Machine")
            self.primary_button.setEnabled(True)
        elif state == "home_in_progress":
            self.instruction_label.setText(
                "Full-machine homing is in progress. Keep clear of the motion envelope."
            )
            self.primary_button.setText("Homing…")
            self.primary_button.setEnabled(False)
        else:
            self.primary_button.setEnabled(False)
            self.hide()

    def _show_feedback(self, message):
        self.feedback_label.setText(str(message or "Recovery action could not be started."))
        self.feedback_label.show()

    def _run_primary_action(self):
        if self._state == "clear_required":
            self.primary_button.setEnabled(False)
            self.primary_button.setText("Sending Clear Request…")
            request_clear = getattr(self.controller, "clear_xy_motion_recovery", None)
            if not callable(request_clear) or request_clear() is False:
                self.primary_button.setText("I Checked the Machine — Clear Queue")
                self.primary_button.setEnabled(True)
                self._show_feedback(
                    "The Clear request could not be sent. Verify the MCU connection and try again."
                )
        elif self._state == "home_required":
            self.primary_button.setEnabled(False)
            self.primary_button.setText("Starting Home…")
            request_home = getattr(self.controller, "home_machine", None)
            if not callable(request_home) or request_home() is False:
                self.primary_button.setText("Home Machine")
                self.primary_button.setEnabled(True)
                self._show_feedback(
                    "The full Home could not be queued. Verify the connection and recovery state, "
                    "then try again."
                )

class PauseActionDialog(QMessageBox):
    RESUME = "resume"
    KEEP_PAUSED = "keep_paused"
    REQUEST_CLEAR = "request_clear"
    REQUEST_SAFE_STOP = "request_safe_stop"

    def __init__(self, parent=None, *, array_active=False, array_action_state=None):
        super().__init__(parent)
        self.array_action_state = dict(array_action_state or {})
        self.array_active = bool(
            self.array_action_state.get("array_active", array_active)
        )
        self.setIcon(QMessageBox.Warning)
        self.resume_button = None
        self.safe_stop_button = None

        if self.array_active:
            self.setWindowTitle("Print Array Paused Immediately")
            safe_stop_action = self.array_action_state.get("safe_stop_action") or "finish"
            if safe_stop_action == "retry":
                safe_stop_text = "Retry Safe Stop"
                safe_stop_explanation = (
                    "The watermark state is uncertain. Retry Safe Stop reconciles the same frozen "
                    "well boundary; full-array resume is unavailable because a latent watermark may exist."
                )
            elif safe_stop_action == "finalize":
                safe_stop_text = "Resume Safe-Stop Finalization"
                safe_stop_explanation = (
                    "Well work and lookahead clearing are complete. Resume Safe-Stop Finalization "
                    "continues only the existing park and finalization sequence."
                )
            elif safe_stop_action == "continue":
                safe_stop_text = "Continue Safe Stop"
                safe_stop_explanation = (
                    "Continue Safe Stop reconciles the frozen well boundary and resumes only as "
                    "needed to finish that safe-stop sequence."
                )
            else:
                safe_stop_text = "Finish Current Well and Stop"
                safe_stop_explanation = (
                    "Finish Current Well and Stop arms the current well boundary while paused, "
                    "briefly resumes only through that boundary, clears lookahead, parks, and leaves "
                    "the experiment resumable."
                )
            can_resume_entire_array = bool(
                self.array_action_state.get("can_resume_entire_array", True)
            )
            resume_explanation = (
                " Resume Entire Array continues the existing full queue."
                if can_resume_entire_array
                else ""
            )
            self.setText(
                "The command queue is paused immediately, and the current well may be incomplete.\n\n"
                f"{safe_stop_explanation}{resume_explanation} Keep Paused makes no further command "
                "change. Clearing the queue permanently aborts this experiment and it cannot be resumed."
            )
            self.safe_stop_button = self.addButton(
                safe_stop_text,
                QMessageBox.ActionRole,
            )
            if can_resume_entire_array:
                self.resume_button = self.addButton(
                    "Resume Entire Array",
                    QMessageBox.ActionRole,
                )
            clear_text = "Abort Array and Clear Queue…"
        else:
            self.setWindowTitle("Machine Paused")
            self.setText(
                "Machine commands are paused. Resume Commands continues queued work. "
                "Keep Paused makes no further command change. Clearing the command queue cancels "
                "queued commands and they cannot be resumed."
            )
            clear_text = "Clear Command Queue…"
            self.resume_button = self.addButton(
                "Resume Commands",
                QMessageBox.ActionRole,
            )

        self.keep_paused_button = self.addButton("Keep Paused", QMessageBox.RejectRole)
        self.clear_queue_button = self.addButton(clear_text, QMessageBox.DestructiveRole)
        self.setDefaultButton(self.keep_paused_button)
        self.setEscapeButton(self.keep_paused_button)

    def action_for_button(self, button):
        if button is self.safe_stop_button:
            return self.REQUEST_SAFE_STOP
        if button is self.resume_button:
            return self.RESUME
        if button is self.clear_queue_button:
            return self.REQUEST_CLEAR
        return self.KEEP_PAUSED

    def exec_action(self):
        self.exec()
        return self.action_for_button(self.clickedButton())


class ClearQueueConfirmationDialog(QMessageBox):
    def __init__(self, parent=None, *, array_active=False):
        super().__init__(parent)
        self.array_active = bool(array_active)
        self.setIcon(QMessageBox.Critical)

        if self.array_active:
            self.setWindowTitle("Abort Print Array?")
            self.setText(
                "Clearing the command queue will permanently abort this print-array experiment. "
                "The current well may be incomplete or uncertain, and this experiment cannot be resumed.\n\n"
                "Abort the array and clear the queue?"
            )
            confirm_text = "Abort Array and Clear Queue"
        else:
            self.setWindowTitle("Clear Command Queue?")
            self.setText(
                "Clearing the command queue cancels all queued commands. They cannot be resumed.\n\n"
                "Clear the command queue?"
            )
            confirm_text = "Clear Command Queue"

        self.keep_paused_button = self.addButton("Keep Paused", QMessageBox.RejectRole)
        self.confirm_button = self.addButton(confirm_text, QMessageBox.DestructiveRole)
        self.setDefaultButton(self.keep_paused_button)
        self.setEscapeButton(self.keep_paused_button)

    def confirmed_for_button(self, button):
        return button is self.confirm_button

    def exec_confirmed(self):
        self.exec()
        return self.confirmed_for_button(self.clickedButton())


def _verification_pending(controller):
    check = getattr(controller, "dispense_verification_pending", None)
    return callable(check) and check() is True


def _delivery_guidance(controller, experiment, eligibility):
    """Describe the selected plate. A separate editor draft owns no live proof."""
    if (experiment is getattr(getattr(controller, "model", None), "experiment_model", None)
            and _verification_pending(controller)):
        return ("Waiting for delivery verification. Keep this app and experiment open. "
                "Complete normal recovery or disconnect and reconnect to the same controller. "
                "Clear alone cannot verify the count.")
    if eligibility.get("review_dispense"):
        return ("Delivery review available. Check the plate and head, then open Recovery and History "
                "in Experiment Design. No count is credited until you approve.")
    if eligibility.get("status") in ("blocked_uncertain_checkpoint", "blocked_ambiguous_intent"):
        return ("Delivery unresolved. Printing is blocked. Hold the plate and preserve the original "
                "experiment folder. Do not repeat the dispense or guess a count.")
    return ""


def _confirm_losing_verification(parent, *, exiting=False):
    prompt = QMessageBox(parent)
    prompt.setWindowTitle("Delivery verification pending")
    prompt.setIcon(QMessageBox.Warning)
    prompt.setText("Leaving this experiment now can permanently prevent review of the interrupted dispense.")
    prompt.setInformativeText(
        "Cancel to keep this app and experiment open. You can still disconnect and reconnect "
        "to the same controller. If you continue, keep the plate on hold and preserve the "
        "original folder. No droplets will be credited.")
    leave = prompt.addButton("Disconnect and exit" if exiting else "Leave experiment",
                             QMessageBox.DestructiveRole)
    cancel = prompt.addButton(QMessageBox.Cancel)
    prompt.setDefaultButton(cancel)
    prompt.setEscapeButton(cancel)
    prompt.exec()
    return prompt.clickedButton() is leave


class MainWindow(QMainWindow):
    CLOSE_DISCONNECT_TIMEOUT_MS = 5000

    def __init__(
        self,
        model,
        controller,
        profile: HardwareProfile = CURRENT_PROFILE,
        *,
        runtime_context=None,
    ):
        super().__init__()
        self.model = model
        self.controller = controller
        self.profile = profile
        self.runtime_context = runtime_context or PRODUCTION_RUNTIME_CONTEXT
        self.shortcut_manager = ShortcutManager(self)
        self.setup_shortcuts()
        self.script_dir = os.path.dirname(os.path.abspath(__file__))
        self.color_dict_path = os.path.join(self.script_dir, 'Presets','Colors.json')
        self.color_dict = self.load_colors(self.color_dict_path)
        self._startup_focus_initialized = False
        self.audit_timeline_window = None
        self.configuration_history_window = None
        self._plate_reader_analysis_window = None
        self._app_update_close_requested = False
        self._xy_motion_recovery_dialog = None
        self._xy_motion_recovery_report = {}
        self._xy_motion_recovery_state = "idle"
        self._pause_action_flow_active = False
        self._pause_action_dialog = None

        base_title = "Droplet Printer Interface v1.0.3"
        if self.runtime_context.is_development:
            mode = (
                "DEVELOPMENT - HARDWARE ENABLED"
                if self.runtime_context.hardware_access_allowed
                else "DEVELOPMENT - NO HARDWARE"
            )
            self.setWindowTitle(f"[{mode}] {base_title}")
        elif self.runtime_context.is_simulation:
            self.setWindowTitle(f"[SIMULATION - NO HARDWARE] {base_title}")
        else:
            self.setWindowTitle(base_title)
        self.init_ui()
        if self.runtime_context.identity_text:
            self._add_simulation_banner()
        if not self.runtime_context.hardware_access_allowed:
            self._apply_simulation_ui_safety()
        self._init_xy_motion_recovery_ui()
        self._init_regulator_recovery_ui()
        self._init_delivery_recovery_ui()
        self.disconnected = False
        self._close_disconnect_pending = False
        self._close_after_disconnect = False
        self._close_disconnect_dialog = None
        self._close_disconnect_timer = None
        self._close_disconnect_timeout_prompt = False
        self._close_disconnect_signal_hooked = False

        self.controller.error_occurred_signal.connect(self.popup_message)
        verification_required = getattr(
            self.controller, "configuration_verification_required", None
        )
        if verification_required is not None:
            verification_required.connect(
                self.show_configuration_verification_required
            )
        xy_recovery_requested = getattr(self.controller, "xy_motion_recovery_requested", None)
        if xy_recovery_requested is not None:
            xy_recovery_requested.connect(self.show_xy_motion_recovery)
        xy_recovery_state_changed = getattr(
            self.controller,
            "xy_motion_recovery_state_changed",
            None,
        )
        if xy_recovery_state_changed is not None:
            xy_recovery_state_changed.connect(self._on_xy_motion_recovery_state_changed)
        self.controller.machine.disconnect_complete_signal.connect(self.disconnect_successful)
        self._ensure_close_disconnect_signal_hook()
        self.controller.update_volumes_in_view_signal.connect(self.rack_box.update_all_slots)
        self.controller.machine.require_gripper_confirmation.connect(self.on_require_gripper_confirmation)

        recovery_getter = getattr(self.controller, "get_xy_motion_recovery_state", None)
        if callable(recovery_getter):
            self._on_xy_motion_recovery_state_changed(recovery_getter())

    def _init_delivery_recovery_ui(self):
        signal = getattr(self.controller, "dispense_recovery_changed", None)
        if signal is None:
            return
        bar = QtWidgets.QToolBar("Interrupted dispense", self)
        bar.setObjectName("deliveryRecoveryBanner")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setContextMenuPolicy(Qt.NoContextMenu)
        bar.toggleViewAction().setEnabled(False)
        label = QLabel(bar)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        label.setStyleSheet("background: #583812; color: white; padding: 6px 12px; font-weight: bold;")
        bar.addWidget(label)
        self.addToolBar(Qt.BottomToolBarArea, bar)
        self.delivery_recovery_bar, self.delivery_recovery_label = bar, label
        # Finish reader bookkeeping and any synchronous disconnect cleanup
        # before inspecting the current owner. Never open a modal on RX.
        signal.connect(self._refresh_delivery_recovery, Qt.QueuedConnection)
        self._refresh_delivery_recovery()

    @Slot()
    def _refresh_delivery_recovery(self):
        experiment = self.model.experiment_model
        info = experiment.get_execution_resume_eligibility() or {}
        text = _delivery_guidance(self.controller, experiment, info)
        self.delivery_recovery_label.setText(text)
        self.delivery_recovery_bar.setVisible(bool(text))

    def _init_regulator_recovery_ui(self):
        signal = getattr(self.controller, "regulator_recovery_changed", None)
        if signal is None:
            return
        bar = QtWidgets.QToolBar("Regulator recovery", self)
        bar.setObjectName("regulatorRecoveryBanner")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        bar.toggleViewAction().setEnabled(False)
        bar.setStyleSheet(
            "QToolBar {background: #7a2018; padding: 5px;}"
            "QLabel {color: white; font-weight: 600; padding: 4px 12px;}"
        )
        self.regulator_recovery_label = QtWidgets.QLabel(bar)
        self.regulator_recovery_label.setWordWrap(True)
        self.regulator_recovery_label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.regulator_recovery_button = QtWidgets.QPushButton(bar)
        self.regulator_recovery_button.clicked.connect(self._confirm_regulator_recovery)
        bar.addWidget(self.regulator_recovery_label)
        bar.addWidget(self.regulator_recovery_button)
        self.addToolBar(QtCore.Qt.TopToolBarArea, bar)
        self.regulator_recovery_bar = bar
        bar.hide()
        signal.connect(self._show_regulator_recovery)
        current = self.controller.regulator_recovery_snapshot()
        if current:
            self._show_regulator_recovery(current["state"])

    @Slot(str)
    def _show_regulator_recovery(self, state):
        if state == "idle":
            self.regulator_recovery_bar.hide()
            self.statusBar().showMessage(
                "Regulators homed. Printing remains stopped. Home the machine and review the interrupted well.", 20000
            )
            return
        report = self.controller.regulator_recovery_snapshot()
        if not report:
            return
        instructions = {
            "clear_required": "Inspect the regulator before clearing the stopped queue.",
            "clear_pending": "Waiting for the printer to confirm an empty queue.",
            "home_required": "Queue cleared. Check both pressure readings and syringes before homing.",
            "home_pending": "Waiting for the printer to begin homing. Keep clear.",
            "homing": "Homing the regulators. Keep clear.",
            "unavailable": "Recovery unverified. Reconnect with compatible firmware.",
        }
        self.regulator_recovery_label.setText(
            f"{report['regulator'].capitalize()} regulator stopped during {report['phase']}. "
            f"{report['failure_reason'].capitalize()}. {instructions[state]}"
        )
        self.regulator_recovery_button.setText("Clear Queue" if state == "clear_required" else "Rehome Regulators")
        self.regulator_recovery_button.setVisible(state in ("clear_required", "home_required"))
        self.regulator_recovery_bar.show()

    def _confirm_regulator_recovery(self):
        snapshot = self.controller.regulator_recovery_snapshot()
        state = snapshot.get("state")
        if state not in ("clear_required", "home_required"):
            return
        prompt = (
            "Discard all pending commands? This will keep the printer stopped. "
            "Any interrupted well still needs review."
            if state == "clear_required" else
            "Check fresh pressure readings and home both regulator syringes now? "
            "Check that they are free to move, venting is safe and everyone is clear. "
            "Both readings must settle near ambient. Pressure control and printing will remain stopped."
        )
        answer = QtWidgets.QMessageBox.question(
            self, "Regulator recovery", prompt,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        )
        if answer == QtWidgets.QMessageBox.Yes and not self.controller.confirm_regulator_recovery(snapshot):
            self.popup_message("Recovery unconfirmed", "Check the connection and the current recovery instructions.")

    def _init_xy_motion_recovery_ui(self):
        toolbar = QtWidgets.QToolBar("Gantry Motion Recovery", self)
        toolbar.setObjectName("xyMotionRecoveryBanner")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setAllowedAreas(QtCore.Qt.TopToolBarArea)
        toolbar.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        toolbar.toggleViewAction().setEnabled(False)
        toolbar.setStyleSheet(
            "QToolBar { background-color: #8B0000; border: 1px solid #FFCC00; padding: 5px; }"
            "QLabel { color: white; font-weight: 700; font-size: 14px; padding: 4px 12px; }"
        )

        self.xy_motion_recovery_banner_label = QtWidgets.QLabel("Motion Recovery Required", toolbar)
        toolbar.addWidget(self.xy_motion_recovery_banner_label)
        spacer = QtWidgets.QWidget(toolbar)
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        toolbar.addWidget(spacer)
        self.xy_motion_recovery_open_button = QtWidgets.QPushButton("Open Recovery", toolbar)
        self.xy_motion_recovery_open_button.clicked.connect(self.show_xy_motion_recovery)
        toolbar.addWidget(self.xy_motion_recovery_open_button)
        self.addToolBar(QtCore.Qt.TopToolBarArea, toolbar)
        toolbar.hide()
        self.xy_motion_recovery_banner = toolbar

    def _xy_recovery_banner_text(self, state):
        return {
            "clear_required": "Motion Recovery Required — inspect the machine and Clear Queue",
            "clear_pending": "Motion Recovery — waiting for Clear Queue confirmation",
            "home_required": "Motion Recovery Required — Home Machine",
            "home_in_progress": "Motion Recovery — full-machine homing in progress",
        }.get(str(state or "idle"), "Motion Recovery Required")

    @Slot(object)
    def show_xy_motion_recovery(self, report=None):
        if isinstance(report, dict):
            self._xy_motion_recovery_report = dict(report)
        if self._xy_motion_recovery_state == "idle":
            recovery_getter = getattr(self.controller, "get_xy_motion_recovery_state", None)
            if callable(recovery_getter):
                self._xy_motion_recovery_state = str(recovery_getter() or "idle")
        if self._xy_motion_recovery_state == "idle":
            return
        if self._xy_motion_recovery_dialog is None:
            self._xy_motion_recovery_dialog = XyMotionRecoveryDialog(self, self.controller)
        dialog = self._xy_motion_recovery_dialog
        dialog.update_report(self._xy_motion_recovery_report)
        dialog.set_recovery_state(self._xy_motion_recovery_state)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    @Slot(str)
    def _on_xy_motion_recovery_state_changed(self, state):
        state = str(state or "idle")
        self._xy_motion_recovery_state = state
        active = state != "idle"
        banner = getattr(self, "xy_motion_recovery_banner", None)
        if banner is not None:
            self.xy_motion_recovery_banner_label.setText(self._xy_recovery_banner_text(state))
            banner.setVisible(active)
        dialog = getattr(self, "_xy_motion_recovery_dialog", None)
        if dialog is not None:
            dialog.set_recovery_state(state)

    def _add_simulation_banner(self):
        toolbar = QtWidgets.QToolBar(self.runtime_context.identity_text, self)
        toolbar.setObjectName("simulationIdentityBanner")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setAllowedAreas(QtCore.Qt.TopToolBarArea)
        toolbar.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        toolbar.toggleViewAction().setEnabled(False)

        label = QtWidgets.QLabel(self.runtime_context.identity_text, toolbar)
        label.setObjectName("simulationIdentityLabel")
        label.setAlignment(QtCore.Qt.AlignCenter)
        label.setStyleSheet(
            "QLabel {"
            " background-color: #8B0000;"
            " color: #FFFFFF;"
            " font-weight: 700;"
            " font-size: 16px;"
            " padding: 8px 20px;"
            " border: 2px solid #FFCC00;"
            "}"
        )
        toolbar.addWidget(label)
        self.addToolBar(QtCore.Qt.TopToolBarArea, toolbar)
        self.simulation_identity_banner = toolbar
        self.simulation_identity_label = label

    @staticmethod
    def _disable_simulation_control(control):
        if control is None:
            return
        control.setEnabled(False)
        control.setToolTip(
            "Unavailable in simulation: this action can access physical hardware "
            "or modify the installed application."
        )

    def _apply_simulation_ui_safety(self):
        controls = (
            getattr(getattr(self, "pressure_box", None), "refuel_camera_button", None),
            getattr(getattr(self, "pressure_box", None), "calibrate_pressure_button", None),
            getattr(self, "start_guided_optics_calibration_button", None),
            getattr(self, "open_manual_optics_calibration_button", None),
        )
        for control in controls:
            self._disable_simulation_control(control)

    def load_colors(self, file_path):
        with open(file_path, 'r') as file:
            return json.load(file)

    def init_ui(self):
        """Initialize the main user interface."""
        self.central_widget = QWidget()
        self.central_widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setCentralWidget(self.central_widget)
        self.setWindowIcon(self.make_window_icon())

        self.layout = QHBoxLayout(self.central_widget)

        # Create the left panel with the motor positions
        left_panel = QtWidgets.QWidget()
        left_panel.setFixedWidth(450)
        left_panel.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        left_layout = QtWidgets.QVBoxLayout(left_panel)
        
        # Add ConnectionWidget
        self.connection_widget = ConnectionWidget(self,self.model, self.controller)
        left_layout.addWidget(self.connection_widget)

        self.coordinates_box = MotorPositionWidget(self,self.model, self.controller)
        self.coordinates_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        left_layout.addWidget(self.coordinates_box)

        self.pressure_box = PressurePlotBox(self, self.model, self.controller)
        self.pressure_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        left_layout.addWidget(self.pressure_box)

        self.layout.addWidget(left_panel)

        mid_panel = QtWidgets.QWidget()
        mid_panel.setFixedWidth(1000)
        mid_panel.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        mid_layout = QtWidgets.QVBoxLayout(mid_panel)

        self.tab_widget = QtWidgets.QTabWidget()
        self.tab_widget.setFocusPolicy(QtCore.Qt.NoFocus)

        self.well_plate_widget = WellPlateWidget(self,self.model, self.controller)
        self.well_plate_widget.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.tab_widget.addTab(self.well_plate_widget, "Well Plate")

        self.movement_box = MovementBox(self, self.model, self.controller)
        self.movement_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        self.tab_widget.addTab(self.movement_box, "Movement")

        self.speed_profiles_tab = SpeedProfilesTab(self, self.model, self.controller, self.color_dict)
        self.speed_profiles_tab.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.tab_widget.addTab(self.speed_profiles_tab, "Firmware")

        self.sequences_tab = PreprogrammedSequencesTab(self, self.model, self.controller, self.color_dict)
        self.sequences_tab.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.tab_widget.addTab(self.sequences_tab, "Sequences")

        self.calibrations_tab = self._create_calibrations_tab()
        self.calibrations_tab.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.tab_widget.addTab(self.calibrations_tab, "Calibrations")

        mid_layout.addWidget(self.tab_widget)

        self.rack_box = RackBox(self,self.model,self.controller)
        self.rack_box.setFixedHeight(250)
        self.rack_box.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        mid_layout.addWidget(self.rack_box)

        self.layout.addWidget(mid_panel)

        # Add other widgets to the right panel as needed
        right_panel = QtWidgets.QWidget()
        right_panel.setFixedWidth(450)
        right_panel.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        right_layout = QtWidgets.QVBoxLayout(right_panel)

        self.board_status_box = BoardStatusBox(self, self.model, self.controller)
        self.board_status_box.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.board_status_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)

        right_layout.addWidget(self.board_status_box)

        self._add_right_panel_action_buttons(right_layout)

        self.experiment_task_list = ExperimentTaskListWidget(self, self.model, self.controller)
        self.experiment_task_list.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.experiment_task_list.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        right_layout.addWidget(self.experiment_task_list)

        # Add the command queue table to the right panel
        self.command_queue_widget = CommandQueueWidget(self,self.controller.machine)
        right_layout.addWidget(self.command_queue_widget)

        self.layout.addWidget(right_panel)

        # Set the size of the main window to be 90% of the screen size
        screen_geometry = QApplication.primaryScreen().geometry()
        width = int(screen_geometry.width() * 0.9)
        height = int(screen_geometry.height() * 0.9)
        self.resize(width, height)

    def _add_right_panel_action_buttons(self, right_layout):
        """Add right-panel actions in a readable two-by-two grid."""
        action_grid = QtWidgets.QGridLayout()
        action_grid.setObjectName("rightPanelActionGrid")
        action_grid.setContentsMargins(0, 0, 0, 0)
        action_grid.setHorizontalSpacing(6)
        action_grid.setVerticalSpacing(4)
        action_grid.setColumnStretch(0, 1)
        action_grid.setColumnStretch(1, 1)

        self.audit_timeline_button = QtWidgets.QPushButton("Audit Timeline")
        self.audit_timeline_button.clicked.connect(self.show_experiment_audit)
        action_grid.addWidget(self.audit_timeline_button, 0, 0)

        self.configuration_history_button = QtWidgets.QPushButton("Configuration History")
        self.configuration_history_button.clicked.connect(self.show_configuration_history)
        action_grid.addWidget(self.configuration_history_button, 0, 1)

        self.plate_reader_analysis_button = QtWidgets.QPushButton(
            "Analyze Plate Reader Data"
        )
        self.plate_reader_analysis_button.setObjectName("plateReaderAnalysisButton")
        self.plate_reader_analysis_button.setToolTip("Associate plate-reader data with the concentration key and run analysis")
        self.plate_reader_analysis_button.clicked.connect(self.show_plate_reader_analysis)
        action_grid.addWidget(self.plate_reader_analysis_button, 1, 0)

        self.keyboard_shortcuts_button = QtWidgets.QPushButton("Shortcuts")
        self.keyboard_shortcuts_button.setToolTip("Show keyboard shortcuts")
        self.keyboard_shortcuts_button.clicked.connect(self.show_keyboard_shortcuts)
        action_grid.addWidget(self.keyboard_shortcuts_button, 1, 1)

        right_layout.addLayout(action_grid)
        return action_grid

    def showEvent(self, event):
        super().showEvent(event)
        if not self._startup_focus_initialized:
            self._startup_focus_initialized = True
            QTimer.singleShot(0, lambda: self.central_widget.setFocus(QtCore.Qt.OtherFocusReason))
        

    def setup_shortcuts(self):
        """Set up keyboard shortcuts using the shortcut manager."""
        self.shortcut_manager.add_shortcut('Left', 'Move left', lambda: self.controller.set_relative_Y(-self.model.machine_model.step_size,manual=True))
        self.shortcut_manager.add_shortcut('Right', 'Move right', lambda: self.controller.set_relative_Y(self.model.machine_model.step_size,manual=True))
        self.shortcut_manager.add_shortcut('Up', 'Move forward', lambda: self.controller.set_relative_X(self.model.machine_model.step_size, manual=True))
        self.shortcut_manager.add_shortcut('Down', 'Move backward', lambda: self.controller.set_relative_X(-self.model.machine_model.step_size, manual=True))
        self.shortcut_manager.add_shortcut('k', 'Move up', lambda: self.controller.set_relative_Z(-self.model.machine_model.step_size,manual=True))
        self.shortcut_manager.add_shortcut('m', 'Move down', lambda: self.controller.set_relative_Z(self.model.machine_model.step_size,manual=True))
        self.shortcut_manager.add_shortcut('Ctrl+Up', 'Increase step size', self.model.machine_model.increase_step_size)
        self.shortcut_manager.add_shortcut('Ctrl+Down', 'Decrease step size', self.model.machine_model.decrease_step_size)

        self.shortcut_manager.add_shortcut('1','Large refuel pressure decrease', lambda: self.controller.set_relative_refuel_pressure(-1,manual=True))
        self.shortcut_manager.add_shortcut('2','Small refuel pressure decrease', lambda: self.controller.set_relative_refuel_pressure(-0.1,manual=True))
        self.shortcut_manager.add_shortcut('3','Small refuel pressure increase', lambda: self.controller.set_relative_refuel_pressure(0.1,manual=True))
        self.shortcut_manager.add_shortcut('4','Large refuel pressure increase', lambda: self.controller.set_relative_refuel_pressure(1,manual=True))
        
        self.shortcut_manager.add_shortcut('5','Set refuel pressure to 0.', lambda: self.controller.set_absolute_refuel_pressure(0.3,manual=True))
        self.shortcut_manager.add_shortcut('6','Large print pressure decrease', lambda: self.controller.set_relative_print_pressure(-1,manual=True))
        self.shortcut_manager.add_shortcut('7','Small print pressure decrease', lambda: self.controller.set_relative_print_pressure(-0.1,manual=True))
        self.shortcut_manager.add_shortcut('8','Small print pressure increase', lambda: self.controller.set_relative_print_pressure(0.1,manual=True))
        self.shortcut_manager.add_shortcut('9','Large print pressure increase', lambda: self.controller.set_relative_print_pressure(1,manual=True))
        self.shortcut_manager.add_shortcut('0','Set print pressure to 0.6', lambda: self.controller.set_absolute_print_pressure(0.6,manual=True))

        self.shortcut_manager.add_shortcut('Shift+s','Save new location', lambda: self.add_new_location())
        self.shortcut_manager.add_shortcut('Shift+d','Modify location', lambda: self.modify_location())
        self.shortcut_manager.add_shortcut('l','Move to location', lambda: self.move_to_location(manual=True))
    
        self.shortcut_manager.add_shortcut('g','Close gripper', lambda: self.controller.close_gripper())
        self.shortcut_manager.add_shortcut('Shift+g','Open gripper', lambda: self.controller.open_gripper())

        self.shortcut_manager.add_shortcut('Shift+p','Print Array', lambda: self.well_plate_widget.start_print_array())
        self.shortcut_manager.add_shortcut('Shift+r','Reset Single Array', lambda: self.reset_single_array())
        self.shortcut_manager.add_shortcut('Shift+e','Reset All Arrays', lambda: self.reset_all_arrays())

        self.shortcut_manager.add_shortcut('z','Refuel only 20', lambda: self.controller.refuel_only(20))  
        self.shortcut_manager.add_shortcut('x','Refuel only 5', lambda: self.controller.refuel_only(5))  
        self.shortcut_manager.add_shortcut('c','Print only 5', lambda: self.controller.print_only(5))
        self.shortcut_manager.add_shortcut('v','Print only 20', lambda: self.controller.print_only(20))
        
        self.shortcut_manager.add_shortcut('w','Print 1 droplet', lambda: self.controller.print_droplets(1))
        self.shortcut_manager.add_shortcut('e','Print 5 droplets', lambda: self.controller.print_droplets(5))
        self.shortcut_manager.add_shortcut('r','Print 10 droplets', lambda: self.controller.print_droplets(10))
        self.shortcut_manager.add_shortcut('t','Print 20 droplets', lambda: self.controller.print_droplets(20))
        # self.shortcut_manager.add_shortcut('Shift+s','Reset Print Syringe', lambda: self.controller.reset_print_syringe())
        self.shortcut_manager.add_shortcut('Shift+i','See calibrations', lambda: self.show_calibrations())
        self.shortcut_manager.add_shortcut('Ctrl+Shift+A','Audit Timeline', lambda: self.show_experiment_audit())
        self.shortcut_manager.add_shortcut('Esc', 'Pause Action', lambda: self.pause_machine())
        self.shortcut_manager.add_shortcut('Shift+1','LED On', lambda: self.controller.LED_on())
        self.shortcut_manager.add_shortcut('Shift+2','LED Off', lambda: self.controller.LED_off())
        self.shortcut_manager.add_shortcut('Shift+3','Start Refuel Camera', lambda: self.controller.start_refuel_camera())
        self.shortcut_manager.add_shortcut('Shift+4','Stop Refuel Camera', lambda: self.controller.stop_refuel_camera())
        self.shortcut_manager.add_shortcut('Shift+5','Reset Print Syringe', lambda: self.controller.reset_print_syringe())
        self.shortcut_manager.add_shortcut('Shift+6','Reset Refuel Syringe', lambda: self.controller.reset_refuel_syringe())
        self.shortcut_manager.add_shortcut('Shift+7','Home Regulators', lambda: self.controller.home_regulators())

    def make_transparent_icon(self):
        transparent_image = QtGui.QImage(1, 1, QtGui.QImage.Format_ARGB32)
        transparent_image.fill(QtCore.Qt.transparent)
        transparent_pixmap = QtGui.QPixmap.fromImage(transparent_image)
        transparent_icon = QtGui.QIcon(transparent_pixmap)
        return transparent_icon

    def make_window_icon(self):
        icon_path = os.path.join(self.script_dir, 'Presets', 'LabCraft_icon.png')
        if os.path.exists(icon_path):
            return QtGui.QIcon(icon_path)
        return self.make_transparent_icon()

    def show_well_plate_tab(self):
        """Switch the center tab widget to the Well Plate tab."""
        if not hasattr(self, "tab_widget") or not hasattr(self, "well_plate_widget"):
            return
        idx = self.tab_widget.indexOf(self.well_plate_widget)
        if idx != -1:
            self.tab_widget.setCurrentIndex(idx)

    def _create_calibrations_tab(self):
        tab = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        optics_group = QtWidgets.QGroupBox("Droplet Imager Optics Calibration")
        optics_layout = QtWidgets.QVBoxLayout(optics_group)
        optics_layout.setContentsMargins(12, 12, 12, 12)
        optics_layout.setSpacing(8)

        self.optics_calibration_factor_label = QtWidgets.QLabel()
        self.optics_calibration_factor_label.setWordWrap(True)
        self.optics_calibration_config_label = QtWidgets.QLabel()
        self.optics_calibration_config_label.setWordWrap(True)
        self.optics_calibration_config_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        button_row = QtWidgets.QHBoxLayout()
        self.start_guided_optics_calibration_button = QtWidgets.QPushButton("Start Guided Optics Calibration")
        self.start_guided_optics_calibration_button.clicked.connect(self._start_guided_optics_calibration)
        self.open_manual_optics_calibration_button = QtWidgets.QPushButton("Open Manual Optics Calibration")
        self.open_manual_optics_calibration_button.clicked.connect(self._open_manual_optics_calibration)
        self.refresh_optics_calibration_button = QtWidgets.QPushButton("Refresh")
        self.refresh_optics_calibration_button.clicked.connect(self._refresh_optics_calibration_display)
        button_row.addWidget(self.start_guided_optics_calibration_button)
        button_row.addWidget(self.open_manual_optics_calibration_button)
        button_row.addWidget(self.refresh_optics_calibration_button)
        button_row.addStretch(1)

        optics_layout.addWidget(self.optics_calibration_factor_label)
        optics_layout.addWidget(self.optics_calibration_config_label)
        optics_layout.addLayout(button_row)
        layout.addWidget(optics_group)
        layout.addStretch(1)
        self._refresh_optics_calibration_display()
        return tab

    def _refresh_optics_calibration_display(self):
        cam = getattr(self.model, "droplet_camera_model", None)
        value = 1.5696
        source = "default"
        step_source = "preset"
        config_path = "not configured"
        if cam is not None:
            getter = getattr(cam, "get_um_per_pixel", None)
            source_getter = getattr(cam, "get_um_per_pixel_source", None)
            step_source_getter = getattr(cam, "get_step_conversion_source", None)
            path_getter = getattr(cam, "optics_config_path", None)
            try:
                if callable(getter):
                    value = float(getter())
            except Exception:
                value = 1.5696
            try:
                if callable(source_getter):
                    source = str(source_getter())
            except Exception:
                source = "default"
            try:
                if callable(step_source_getter):
                    step_source = str(step_source_getter())
            except Exception:
                step_source = "preset"
            try:
                if callable(path_getter):
                    config_path = str(path_getter())
            except Exception:
                pass

        if hasattr(self, "optics_calibration_factor_label"):
            self.optics_calibration_factor_label.setText(
                f"Current micrometer/pixel factor: {value:.6f} um/pixel ({source}).\n"
                f"Current motion conversion: {step_source}."
            )
        if hasattr(self, "optics_calibration_config_label"):
            self.optics_calibration_config_label.setText(f"Config: {config_path}")

    def _open_manual_optics_calibration(self):
        launcher = getattr(getattr(self, "pressure_box", None), "open_manual_optics_calibration", None)
        if callable(launcher):
            launcher()
        else:
            self.popup_message(
                "Optics Calibration Unavailable",
                "The droplet imager launcher is not available yet.",
            )
        self._refresh_optics_calibration_display()

    def _start_guided_optics_calibration(self):
        launcher = getattr(getattr(self, "pressure_box", None), "start_guided_optics_calibration", None)
        if callable(launcher):
            launcher()
        else:
            self.popup_message(
                "Optics Calibration Unavailable",
                "The guided droplet imager optics calibration wizard is not available yet.",
            )
        self._refresh_optics_calibration_display()

    def popup_message(self, title, message):
        """Display a popup message with a title and message."""
        #print(f"Popup message: {title} - {message}")
        if title == "Board Reset Detected":
            self._popup_board_reset_message(title, message)
            return
        if title == "Machine Connection Lost":
            self._popup_machine_connection_lost_message(title, message)
            return
        if title == "Command Transport Paused":
            self._popup_transport_fault_message(title, message)
            return
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle(title)
        msg.setText(message)
        transparent_icon = self.make_transparent_icon()
        msg.setWindowIcon(transparent_icon)
        if title in {"Print regulator stopped", "Refuel regulator stopped", "Pressure regulator stopped"}:
            # Finish fault handling and queue cancellation before processing more status frames.
            msg.setAttribute(QtCore.Qt.WA_DeleteOnClose)
            msg.open()
            return
        msg.exec()

    def show_configuration_verification_required(self, payload):
        """Explain a saved-target denial and offer the correct audited action."""

        if not isinstance(payload, dict):
            return
        target_key = str(payload.get("target_key") or "saved target")
        route = str(payload.get("verification_route") or "")
        message = str(payload.get("message") or "This saved target is not verified.")
        message += (
            "\n\nNo motion was queued. After successful verification, request the "
            "move again."
        )
        if route == "plate_calibration":
            action = "Run Plate Calibration..."
            message += "\n\nComplete Plate Calibration to verify this plate target."
        elif route == "rack_calibration":
            action = "Run Rack Calibration..."
            message += "\n\nComplete Rack Calibration to verify this rack target."
        else:
            action = "Verify Location..."
            message += "\n\nReview and physically confirm the saved XYZ position."
        choice = self.popup_choice(
            "Saved Position Requires Verification",
            f"Target: {target_key}\n\n{message}",
            [action, "Cancel"],
            default="Cancel",
        )
        if choice != action:
            return
        if route == "plate_calibration":
            launcher = getattr(
                getattr(self, "well_plate_widget", None),
                "open_calibration_dialog",
                None,
            )
        elif route == "rack_calibration":
            launcher = getattr(
                getattr(self, "rack_box", None),
                "open_rack_calibration_dialog",
                None,
            )
        else:
            QtCore.QTimer.singleShot(
                0,
                lambda key=target_key: self.review_configuration_target(key),
            )
            return
        if callable(launcher):
            QtCore.QTimer.singleShot(0, launcher)
        else:
            self.popup_message(
                "Calibration Unavailable",
                "The requested calibration launcher is unavailable.",
            )

    def _popup_board_reset_message(self, title, message):
        self._popup_debug_bundle_message(title, message, self.controller.export_last_reset_debug_bundle)

    def _popup_machine_connection_lost_message(self, title, message):
        self._popup_debug_bundle_message(title, message, self.controller.export_last_connection_loss_debug_bundle)

    def _popup_transport_fault_message(self, title, message):
        self._popup_debug_bundle_message(title, message, self.controller.export_last_transport_fault_debug_bundle)

    def _popup_debug_bundle_message(self, title, message, export_callback):
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle(title)
        msg.setText(message)
        transparent_icon = self.make_transparent_icon()
        msg.setWindowIcon(transparent_icon)
        export_button = msg.addButton("Export Debug Bundle", QtWidgets.QMessageBox.ActionRole)
        ok_button = msg.addButton(QtWidgets.QMessageBox.Ok)
        try:
            msg.setDefaultButton(ok_button)
        except Exception:
            pass
        msg.exec()
        if msg.clickedButton() is not export_button:
            return
        try:
            result = export_callback()
        except Exception as exc:
            detail = str(exc) or exc.__class__.__name__
            self.popup_message("Debug Bundle Export Failed", f"Could not export debug bundle:\n{detail}")
            return
        archive_path = ""
        if isinstance(result, dict):
            archive_path = str(result.get("archive_path") or "")
        self.popup_message(
            "Debug Bundle Exported",
            f"Debug bundle written to:\n{archive_path or 'unknown location'}",
        )

    def popup_options(self, title, message, options):
        dialog = OptionsDialog(title, message, options)
        clicked_option = dialog.exec()
        return clicked_option

    def popup_choice(self, title, message, options, *, default=None):
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle(title)
        msg.setText(message)
        transparent_icon = self.make_transparent_icon()
        msg.setWindowIcon(transparent_icon)
        buttons = {}
        for option in options:
            role = QtWidgets.QMessageBox.RejectRole if option == "Cancel" else QtWidgets.QMessageBox.ActionRole
            buttons[option] = msg.addButton(option, role)
        default_option = default if default in buttons else (options[0] if options else None)
        if default_option is not None:
            msg.setDefaultButton(buttons[default_option])
        msg.exec()
        clicked = msg.clickedButton()
        for option, button in buttons.items():
            if clicked == button:
                return option
        return default_option
    
    def popup_yes_no(self,title, message, parent=None):
        msg = QtWidgets.QMessageBox(parent or self)
        msg.setWindowTitle(title)
        msg.setText(message)
        msg.setStandardButtons(QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        transparent_icon = self.make_transparent_icon()
        msg.setWindowIcon(transparent_icon)
        result = msg.exec()
        return QtWidgets.QMessageBox.StandardButton(result)

    @staticmethod
    def _is_yes_response(response) -> bool:
        if isinstance(response, QtWidgets.QMessageBox.StandardButton):
            return response == QtWidgets.QMessageBox.Yes
        if isinstance(response, int):
            return response == int(QtWidgets.QMessageBox.Yes)
        if isinstance(response, str):
            normalized = response.replace("&", "").strip().lower()
            return normalized in {"yes", "y"}
        return False

    @staticmethod
    def _is_no_response(response) -> bool:
        if isinstance(response, QtWidgets.QMessageBox.StandardButton):
            return response == QtWidgets.QMessageBox.No
        if isinstance(response, int):
            return response == int(QtWidgets.QMessageBox.No)
        if isinstance(response, str):
            normalized = response.replace("&", "").strip().lower()
            return normalized in {"no", "n"}
        return False

    def _get_close_disconnect_timeout_ms(self):
        return getattr(self, "close_disconnect_timeout_ms", self.CLOSE_DISCONNECT_TIMEOUT_MS)

    def _ensure_close_disconnect_signal_hook(self):
        if getattr(self, "_close_disconnect_signal_hooked", False):
            return
        signal = getattr(getattr(self.controller, "machine", None), "disconnect_complete_signal", None)
        if signal is None:
            return
        signal.connect(self._handle_close_disconnect_complete)
        self._close_disconnect_signal_hooked = True

    def _get_close_disconnect_timer(self):
        timer = getattr(self, "_close_disconnect_timer", None)
        if timer is None:
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._handle_close_disconnect_timeout)
            self._close_disconnect_timer = timer
        return timer

    def _show_close_disconnect_dialog(self, timed_out: bool = False):
        dialog = getattr(self, "_close_disconnect_dialog", None)
        if dialog is None:
            dialog = QtWidgets.QMessageBox(self)
            dialog.setWindowIcon(self.make_transparent_icon())
            dialog.buttonClicked.connect(self._handle_close_disconnect_dialog_clicked)
            self._close_disconnect_dialog = dialog

        dialog.setWindowTitle("Closing Application")
        dialog.setIcon(QtWidgets.QMessageBox.Information)
        dialog.setWindowModality(QtCore.Qt.ApplicationModal)

        if timed_out:
            dialog.setText("Still disconnecting from the MCU.")
            dialog.setInformativeText(
                "The application is still waiting for the MCU to finish disconnecting. "
                "You can keep waiting or cancel closing and return to the application."
            )
            dialog.setStandardButtons(QtWidgets.QMessageBox.Retry | QtWidgets.QMessageBox.Cancel)

            keep_waiting_button = dialog.button(QtWidgets.QMessageBox.Retry)
            if keep_waiting_button is not None:
                keep_waiting_button.setText("Keep Waiting")

            cancel_button = dialog.button(QtWidgets.QMessageBox.Cancel)
            if cancel_button is not None:
                cancel_button.setText("Cancel Close")
        else:
            dialog.setText("Disconnecting from the MCU and closing the application...")
            dialog.setInformativeText(
                "The application will close automatically when the MCU confirms that "
                "disconnect is complete."
            )
            dialog.setStandardButtons(QtWidgets.QMessageBox.NoButton)

        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _dismiss_close_disconnect_dialog(self):
        dialog = getattr(self, "_close_disconnect_dialog", None)
        if dialog is None:
            return

        try:
            dialog.hide()
            dialog.close()
        except Exception:
            pass

        try:
            dialog.deleteLater()
        except Exception:
            pass

        self._close_disconnect_dialog = None

    def _cancel_pending_close_disconnect(self):
        self._close_disconnect_pending = False
        self._close_disconnect_timeout_prompt = False
        self._close_after_disconnect = False

        timer = getattr(self, "_close_disconnect_timer", None)
        if timer is not None:
            timer.stop()

        self._dismiss_close_disconnect_dialog()

    def _cancel_app_update_request(self):
        self._app_update_close_requested = False
        cancel_update = getattr(self.controller, "cancel_app_update_process", None)
        if callable(cancel_update):
            cancel_update()

    def _begin_close_disconnect(self):
        self._ensure_close_disconnect_signal_hook()
        self.disconnected = False
        self._close_disconnect_pending = True
        self._close_after_disconnect = False
        self._close_disconnect_timeout_prompt = False
        self._show_close_disconnect_dialog(timed_out=False)
        self._get_close_disconnect_timer().start(self._get_close_disconnect_timeout_ms())
        self.controller.disconnect_machine()

    @Slot()
    def _handle_close_disconnect_timeout(self):
        if not getattr(self, "_close_disconnect_pending", False):
            return

        self._close_disconnect_timeout_prompt = True
        self._show_close_disconnect_dialog(timed_out=True)

    @Slot(QtWidgets.QAbstractButton)
    def _handle_close_disconnect_dialog_clicked(self, button):
        if not getattr(self, "_close_disconnect_pending", False):
            return

        dialog = getattr(self, "_close_disconnect_dialog", None)
        if dialog is None:
            return

        standard_button = dialog.standardButton(button)
        if standard_button == QtWidgets.QMessageBox.Retry:
            self._close_disconnect_timeout_prompt = False
            self._show_close_disconnect_dialog(timed_out=False)
            self._get_close_disconnect_timer().start(self._get_close_disconnect_timeout_ms())
            return

        if standard_button == QtWidgets.QMessageBox.Cancel:
            self._cancel_pending_close_disconnect()
            if getattr(self, "_app_update_close_requested", False):
                self._cancel_app_update_request()
                self.popup_message(
                    "Update Cancelled",
                    "Application update was cancelled. The app will remain open.",
                )

    @Slot()
    def _handle_close_disconnect_complete(self):
        if not getattr(self, "_close_disconnect_pending", False):
            return

        self._close_disconnect_pending = False
        self._close_disconnect_timeout_prompt = False
        self._close_after_disconnect = True

        timer = getattr(self, "_close_disconnect_timer", None)
        if timer is not None:
            timer.stop()

        self._dismiss_close_disconnect_dialog()
        self.close()
    
    def popup_input(self,title, message):
        text, ok = QtWidgets.QInputDialog.getText(self, title, message)
        if ok:
            return text
        else:
            return None

    def request_configuration_identity(self, title, summary):
        """Collect the operator attestation used by a configuration event."""

        operator = self.popup_input(title, "Operator name:")
        if operator is None or not operator.strip():
            return None
        reason = self.popup_input(title, "Reason for this configuration change:")
        if reason is None or not reason.strip():
            return None
        response = self.popup_yes_no(
            title,
            f"{summary}\n\nSave this change and record it in Configuration History?",
        )
        if not self._is_yes_response(response):
            return None
        return operator.strip(), reason.strip()

    def review_guarded_configuration_proposal(self, proposal, *, title):
        """Review, audit, and if authorized commit one frozen guarded proposal."""

        if not proposal:
            return False
        assessment = proposal["assessment"]
        dialog = ConfigurationChangePreviewDialog(assessment, self)
        reviewed = dialog.review_result()
        service = getattr(self.controller, "configuration_transactions", None)
        actor = reviewed["operator"] or getattr(service, "os_account", "application operator")
        reason = reviewed["reason"] or f"Operator closed {title} preview"
        if reviewed["outcome"] != "accepted":
            event_type = "rejected" if reviewed["outcome"] == "rejected" else "cancelled"
            recorded = self.controller.record_configuration_attempt(
                event_type=event_type,
                operator=actor,
                reason=reason,
                workflow=assessment["workflow"],
                details={
                    "stage": "guard_preview",
                    "guard_assessment": assessment,
                },
            )
            if recorded is False:
                self.popup_message("Configuration Audit Failed", "The cancellation or rejection could not be audited.")
            discard = getattr(self.controller, "discard_configuration_capture_evidence", None)
            if callable(discard):
                discard(assessment["workflow"])
            return False
        return self.controller.commit_guarded_configuration_proposal(
            proposal,
            operator=reviewed["operator"],
            reason=reviewed["reason"],
            confirmation=reviewed["confirmation"],
        )

    def request_app_update(self):
        """Launch the standalone updater, then close through the normal path."""
        check_result = None
        check_getter = getattr(self.controller, "get_last_app_update_check_result", None)
        if callable(check_getter):
            check_result = check_getter()
            if check_result is None:
                self.popup_message("Check for Updates", "Check for updates before starting an app update.")
                return False
            if getattr(check_result, "status", "") != "update_available":
                self.popup_message("No Update Available", getattr(check_result, "message", "No app update is available."))
                return False

        update_source = str(getattr(check_result, "update_source", "") or "")
        target_release_version = str(getattr(check_result, "target_release_version", "") or "")
        release_candidate = update_source != "offline" and is_release_candidate_version(target_release_version)
        if update_source == "offline":
            source_text = "from the offline update bundle"
        elif release_candidate:
            source_text = "from the selected release candidate"
        else:
            source_text = "from the remote repository"

        candidate_text = ""
        if release_candidate:
            candidate_text = " This is a release candidate intended for support-guided testing."
        response = self.popup_yes_no(
            "Update App",
            f"The app will close, update the application code {source_text}, and reopen. "
            f"A LabCraft updater window will show progress. Firmware will not be updated.{candidate_text} Continue?",
        )
        if not self._is_yes_response(response):
            return False

        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Application update cannot start right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Update App", message)
            return False

        launcher = getattr(self.controller, "launch_app_updater", None)
        if not callable(launcher):
            self.popup_message(
                "Cannot Update App",
                "The controller does not support application updates.",
            )
            return False

        ok, message = launcher(wait_pid=os.getpid())
        if not ok:
            self.popup_message("Cannot Update App", str(message or "Updater could not be started."))
            return False

        self._app_update_close_requested = True
        self.close()
        return True

    def request_app_update_check(self, release_channel="stable"):
        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Cannot check for updates right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Check for Updates", message)
            return False

        starter = getattr(self.controller, "start_app_update_check", None)
        if not callable(starter):
            self.popup_message(
                "Cannot Check for Updates",
                "The controller does not support application update checks.",
            )
            return False

        ok, message = starter(release_channel=release_channel)
        if not ok:
            self.popup_message("Cannot Check for Updates", str(message or "Update check could not be started."))
            return False
        return True

    def request_offline_app_update(self, manifest_path=None):
        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Cannot install an offline bundle right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Install Offline Bundle", message)
            return False

        selected_manifest = manifest_path
        if selected_manifest is None:
            selected_manifest, _selected_filter = QFileDialog.getOpenFileName(
                self,
                "Select Offline Update Manifest",
                "",
                "LabCraft update manifests (*.json);;JSON files (*.json);;All files (*)",
            )
            if not selected_manifest:
                return False

        starter = getattr(self.controller, "start_offline_app_update_check", None)
        if not callable(starter):
            self.popup_message(
                "Cannot Install Offline Bundle",
                "The controller does not support offline application update checks.",
            )
            return False

        ok, message = starter(Path(selected_manifest))
        if not ok:
            self.popup_message("Cannot Install Offline Bundle", str(message or "Offline update check could not be started."))
            return False
        return True

    def request_app_rollback_check(self):
        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Cannot check rollback right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Check Rollback", message)
            return False

        starter = getattr(self.controller, "start_app_rollback_check", None)
        if not callable(starter):
            self.popup_message(
                "Cannot Check Rollback",
                "The controller does not support application rollback checks.",
            )
            return False

        ok, message = starter()
        if not ok:
            self.popup_message("Cannot Check Rollback", str(message or "Rollback check could not be started."))
            return False
        return True

    def request_offline_app_rollback(self, manifest_path=None):
        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Cannot check an offline rollback bundle right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Check Offline Rollback", message)
            return False

        selected_manifest = manifest_path
        if selected_manifest is None:
            selected_manifest, _selected_filter = QFileDialog.getOpenFileName(
                self,
                "Select Offline Rollback Manifest",
                "",
                "LabCraft update manifests (*.json);;JSON files (*.json);;All files (*)",
            )
            if not selected_manifest:
                return False

        starter = getattr(self.controller, "start_offline_app_rollback_check", None)
        if not callable(starter):
            self.popup_message(
                "Cannot Check Offline Rollback",
                "The controller does not support offline application rollback checks.",
            )
            return False

        ok, message = starter(Path(selected_manifest))
        if not ok:
            self.popup_message("Cannot Check Offline Rollback", str(message or "Offline rollback check could not be started."))
            return False
        return True

    def request_app_rollback(self):
        """Launch the standalone rollback updater, then close through the normal path."""
        check_getter = getattr(self.controller, "get_last_app_rollback_check_result", None)
        if not callable(check_getter):
            self.popup_message("Cannot Restore App", "The controller does not support application rollback checks.")
            return False

        check_result = check_getter()
        if check_result is None:
            self.popup_message("Check Rollback", "Check rollback before restoring a previous app version.")
            return False
        if getattr(check_result, "status", "") != "rollback_available":
            self.popup_message("No Rollback Available", getattr(check_result, "message", "No app rollback is available."))
            return False
        if bool(getattr(check_result, "legacy_support_required", False)):
            self.popup_message(
                "LabCraft Support Required",
                getattr(
                    check_result,
                    "message",
                    "This legacy rollback requires the reviewed support workflow.",
                ),
            )
            return False

        update_source = str(getattr(check_result, "update_source", "") or "")
        if update_source == "offline":
            source_text = "from the offline rollback bundle"
        else:
            source_text = "from the configured release rollback target"

        before_release = str(getattr(check_result, "before_release_version", "") or "unknown")
        after_release = str(
            getattr(check_result, "after_release_version", "")
            or getattr(check_result, "target_release_version", "")
            or "unknown"
        )
        response = self.popup_yes_no(
            "Restore Previous App Version",
            f"The app will close, restore application code {source_text}, and reopen.\n\n"
            f"Rollback path: {before_release} -> {after_release}\n\n"
            "A LabCraft rollback window will show progress. Firmware will not be updated. "
            "Use this only with LabCraft support guidance. Continue?",
        )
        if not self._is_yes_response(response):
            return False

        blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
        blockers = blockers_getter() if callable(blockers_getter) else []
        if blockers:
            message = "Application rollback cannot start right now:\n\n" + "\n".join(
                f"- {blocker}" for blocker in blockers
            )
            self.popup_message("Cannot Restore App", message)
            return False

        launcher = getattr(self.controller, "launch_app_rollback", None)
        if not callable(launcher):
            self.popup_message(
                "Cannot Restore App",
                "The controller does not support application rollback.",
            )
            return False

        ok, message = launcher(wait_pid=os.getpid())
        if not ok:
            self.popup_message("Cannot Restore App", str(message or "Rollback updater could not be started."))
            return False

        self._app_update_close_requested = True
        self.close()
        return True

    def _latest_app_update_result_path(self):
        machine_data_paths = getattr(self.controller, "machine_data_paths", None)
        if machine_data_paths is not None:
            return machine_data_paths.latest_update_ui_result_path
        repo_root = getattr(self.controller, "_repo_root", None)
        if repo_root is None:
            repo_root = Path(self.script_dir).parent
        return Path(repo_root) / "local" / "update_logs" / "latest_update_result.json"

    def show_pending_app_update_result_after_startup(self, delay_ms=500):
        QTimer.singleShot(delay_ms, self.show_pending_app_update_result)

    def show_pending_app_update_result(self):
        path = self._latest_app_update_result_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except Exception:
            try:
                path.unlink()
            except OSError:
                pass
            return False

        operation = str(payload.get("operation") or "")
        title = "Application Rollback Result" if operation == "rollback" else "Application Update Result"
        message = self._format_app_update_result_message(payload)
        self.popup_message(title, message)

        try:
            path.unlink()
        except OSError:
            pass

        return True

    @staticmethod
    def _format_app_update_result_message(payload):
        status = str(payload.get("status") or "")
        message = str(payload.get("message") or "Application update finished.")
        before_sha = str(payload.get("before_sha") or "")
        after_sha = str(payload.get("after_sha") or "")
        log_path = str(payload.get("log_path") or "")
        update_source = str(payload.get("update_source") or "")
        offline_manifest_path = str(payload.get("offline_manifest_path") or "")
        target_release_version = str(payload.get("target_release_version") or "")
        target_release_tag = str(payload.get("target_release_tag") or "")
        release_summary = str(payload.get("release_summary") or "")
        rollback_version = str(payload.get("rollback_version") or "")
        operation = str(payload.get("operation") or "")
        before_release_version = str(payload.get("before_release_version") or "")
        after_release_version = str(payload.get("after_release_version") or "")
        commits = [str(commit) for commit in (payload.get("commits") or []) if str(commit).strip()]

        lines = [message]
        if operation == "rollback":
            lines.append("Operation: Rollback")
        elif operation and operation != "update":
            lines.append(f"Operation: {operation}")
        if status:
            lines.append(f"Status: {status}")
        if before_release_version or after_release_version:
            lines.append(f"Before release: {before_release_version or 'unknown'}")
            lines.append(f"After release: {after_release_version or 'unknown'}")
        if target_release_version:
            lines.append(f"Release: {target_release_version}")
        if target_release_tag:
            lines.append(f"Tag: {target_release_tag}")
        if release_summary:
            lines.append(f"Summary: {release_summary}")
        if rollback_version:
            lines.append(f"Rollback: {rollback_version}")
        if update_source == "offline":
            lines.append("Source: Offline bundle")
            if offline_manifest_path:
                lines.append(f"Manifest: {offline_manifest_path}")
        if before_sha or after_sha:
            lines.append(f"Before: {before_sha or 'unknown'}")
            lines.append(f"After: {after_sha or 'unknown'}")
        if log_path:
            lines.append(f"Log: {log_path}")
        if commits:
            lines.append("")
            lines.append("Rollback commits:" if operation == "rollback" else "Updates installed:")
            lines.extend(f"- {commit}" for commit in commits[:10])
            if len(commits) > 10:
                lines.append(f"- ...and {len(commits) - 10} more")
        return "\n".join(lines)

    def show_calibrations(self):
        """Print all printer head calibrations to terminal."""
        for printer_head in self.model.printer_head_manager.get_all_printer_heads():
            #print(f'Printer Head {printer_head.get_stock_id()}')
            print(printer_head.get_prediction_data())

    def show_experiment_audit(self):
        """Open the read-only experiment audit timeline window."""
        window = getattr(self, "audit_timeline_window", None)
        if window is None:
            window = AuditTimelineWindow(self, model=self.model)
            self.audit_timeline_window = window
        else:
            window.model = self.model
            window.refresh()
        window.show()
        window.raise_()
        window.activateWindow()

    def show_configuration_history(self):
        """Open the integrity-checked machine configuration history."""

        if getattr(self.controller, "configuration_transactions", None) is None:
            self.popup_message(
                "Configuration History Unavailable",
                "This runtime does not have an authorized external machine-data store.",
            )
            return
        window = getattr(self, "configuration_history_window", None)
        if window is None:
            window = ConfigurationHistoryWindow(self, controller=self.controller)
            self.configuration_history_window = window
        else:
            window.refresh()
        window.show()
        window.raise_()
        window.activateWindow()

    def review_configuration_target(self, target_key):
        """Open the existing audited verification flow for one exact target."""

        self.show_configuration_history()
        window = getattr(self, "configuration_history_window", None)
        if window is None:
            return False
        window.verify_current_target(target_key=str(target_key))
        return True

    def show_plate_reader_analysis(self):
        """Open the plate-reader analysis runner window."""
        window = getattr(self, "_plate_reader_analysis_window", None)
        if window is not None:
            try:
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                self._plate_reader_analysis_window = None

        from PlateReaderAnalysisWindow import PlateReaderAnalysisWindow

        window = PlateReaderAnalysisWindow(self, model=self.model, controller=self.controller)
        self._plate_reader_analysis_window = window
        window.destroyed.connect(lambda *_args: setattr(self, "_plate_reader_analysis_window", None))
        window.show()
        window.raise_()
        window.activateWindow()

    def show_keyboard_shortcuts(self):
        """Open a modal dialog listing the current keyboard shortcuts."""
        dialog = KeyboardShortcutsDialog(self, self.shortcut_manager)
        dialog.exec()
        
    def reset_single_array(self):
        """Reset a single array."""
        experiment_model = getattr(getattr(self, "model", None), "experiment_model", None)
        can_reset = getattr(experiment_model, "can_reset_array_progress", None)
        if callable(can_reset) and not can_reset():
            self.popup_message(
                "Cannot reset recorded experiment",
                "Recorded dispense counts represent physical history and cannot be reset in place. "
                "Use Create Editable Copy to make a new editable experiment.",
            )
            return
        active_printer_head = self.model.rack_model.get_gripper_printer_head()
        if active_printer_head == None:
            self.popup_message('Cannot reset:','Only resets the array for the loaded printer head')
            return
        else:
            response = self.popup_yes_no('Reset Array','Are you sure you want to reset the current array?')
            if self._is_yes_response(response):
                self.controller.reset_single_array()

    def reset_all_arrays(self):
        """Reset all arrays."""
        experiment_model = getattr(getattr(self, "model", None), "experiment_model", None)
        can_reset = getattr(experiment_model, "can_reset_array_progress", None)
        if callable(can_reset) and not can_reset():
            self.popup_message(
                "Cannot reset recorded experiment",
                "Recorded dispense counts represent physical history and cannot be reset in place. "
                "Use Create Editable Copy to make a new editable experiment.",
            )
            return
        response = self.popup_yes_no('Reset All Arrays','Are you sure you want to reset all arrays?')
        if self._is_yes_response(response):
            self.controller.reset_all_arrays()
    
    def _machine_is_connected(self):
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        is_connected = getattr(machine_model, "is_connected", None)
        if callable(is_connected):
            try:
                return bool(is_connected())
            except Exception:
                return False
        return bool(getattr(machine_model, "machine_connected", False))

    def _active_print_array_is_running(self):
        state_getter = getattr(getattr(self, "controller", None), "get_array_run_state", None)
        if not callable(state_getter):
            return False
        try:
            return str(state_getter() or "idle") in {"running", "stop_requested"}
        except Exception:
            return False

    def _focus_active_pause_dialog(self):
        dialog = getattr(self, "_pause_action_dialog", None)
        if dialog is None:
            return
        for method_name in ("show", "raise_", "activateWindow"):
            method = getattr(dialog, method_name, None)
            if callable(method):
                method()

    def pause_machine(self):
        """Pause commands and present explicit, fail-safe follow-up actions."""
        if getattr(self, "_pause_action_flow_active", False):
            self._focus_active_pause_dialog()
            return

        if not self._machine_is_connected():
            self.popup_message(
                "Pause Unavailable",
                "The machine is not connected, so there are no machine commands to pause.",
            )
            return

        self._pause_action_flow_active = True
        try:
            machine_model = getattr(self.model, "machine_model", None)
            if not bool(getattr(machine_model, "paused", False)):
                if self.controller.pause_commands() is False:
                    self.popup_message(
                        "Pause Unavailable",
                        "The app could not confirm that Pause was sent. The machine may still be "
                        "running. Check the connection and try Pause again before continuing.",
                    )
                    return

            array_active = self._active_print_array_is_running()
            action_state_getter = getattr(
                self.controller,
                "get_array_pause_action_state",
                None,
            )
            if callable(action_state_getter):
                try:
                    array_action_state = dict(action_state_getter() or {})
                except Exception:
                    array_action_state = {}
            else:
                array_action_state = {}
            action_dialog = PauseActionDialog(
                self,
                array_active=array_active,
                array_action_state=array_action_state,
            )
            self._pause_action_dialog = action_dialog
            action = action_dialog.exec_action()

            if action == PauseActionDialog.REQUEST_SAFE_STOP:
                request_safe_stop = getattr(
                    self.controller,
                    "request_paused_array_soft_stop",
                    None,
                )
                if not callable(request_safe_stop) or request_safe_stop() is False:
                    self.popup_message(
                        "Safe Stop Unavailable",
                        "The finish-current-well safe stop could not be started. The machine remains paused.",
                    )
                return
            if action == PauseActionDialog.RESUME:
                self.controller.resume_commands()
                return
            if action != PauseActionDialog.REQUEST_CLEAR:
                return

            # Use the stronger warning if the array was active when paused or is
            # still active when the destructive action is requested.
            array_active = array_active or self._active_print_array_is_running()
            confirmation_dialog = ClearQueueConfirmationDialog(
                self,
                array_active=array_active,
            )
            self._pause_action_dialog = confirmation_dialog
            if confirmation_dialog.exec_confirmed():
                self.controller.clear_command_queue(confirmed=True)
        finally:
            self._pause_action_dialog = None
            self._pause_action_flow_active = False

    def add_new_location(self):
        """Save the current location information."""
        name = self.popup_input("Save Location","Enter the name of the location")
        if name is None or not name.strip():
            return
        prepare = getattr(self.controller, "prepare_named_location_change", None)
        if callable(prepare) and getattr(self.controller, "configuration_safety_guard", None) is not None:
            proposal = prepare(name.strip(), require_existing=False)
            if proposal and self.review_guarded_configuration_proposal(proposal, title="Save Location"):
                self.popup_message(
                    "Location Saved",
                    "The location was saved, audited, and verified from the fresh live machine position.",
                )
            return
        try:
            x, y, z = self.model.machine_model.get_current_position()
        except Exception as exc:
            self.popup_message("Location Not Saved", f"Current position is invalid: {exc}")
            return
        identity = self.request_configuration_identity(
            "Save Location",
            f"Location: {name.strip()}\nCurrent position: X={x}, Y={y}, Z={z}",
        )
        if identity is None:
            service = getattr(self.controller, "configuration_transactions", None)
            actor = getattr(service, "os_account", "application operator")
            self.controller.record_configuration_attempt(
                event_type="cancelled",
                operator=actor,
                reason="Operator cancelled named-location save",
                workflow="named_location_add",
                details={"location_name": name.strip(), "stage": "confirmation"},
            )
            return
        operator, reason = identity
        result = self.controller.commit_named_location(
            name.strip(), operator=operator, reason=reason, require_existing=False
        )
        if result:
            self.popup_message(
                "Location Saved",
                "The location was saved and audited. Movement to the new value is "
                "blocked until its exact coordinates are verified.",
            )

    def modify_location(self):
        """Modify a saved location."""
        name = self.popup_options("Modify Location","Select a location to modify",self.model.location_model.get_location_names())
        if name is None:
            return
        prepare = getattr(self.controller, "prepare_named_location_change", None)
        if callable(prepare) and getattr(self.controller, "configuration_safety_guard", None) is not None:
            proposal = prepare(name, require_existing=True)
            if proposal and self.review_guarded_configuration_proposal(proposal, title="Modify Location"):
                self.popup_message(
                    "Location Saved",
                    "The location was saved, audited, and verified from the fresh live machine position.",
                )
            return
        try:
            x, y, z = self.model.machine_model.get_current_position()
        except Exception as exc:
            self.popup_message("Location Not Saved", f"Current position is invalid: {exc}")
            return
        identity = self.request_configuration_identity(
            "Modify Location",
            f"Location: {name}\nCurrent position: X={x}, Y={y}, Z={z}",
        )
        if identity is None:
            service = getattr(self.controller, "configuration_transactions", None)
            actor = getattr(service, "os_account", "application operator")
            self.controller.record_configuration_attempt(
                event_type="cancelled",
                operator=actor,
                reason="Operator cancelled named-location update",
                workflow="named_location_modify",
                details={"location_name": name, "stage": "confirmation"},
            )
            return
        operator, reason = identity
        result = self.controller.commit_named_location(
            name, operator=operator, reason=reason, require_existing=True
        )
        if result:
            self.popup_message(
                "Location Saved",
                "The location was saved and audited. Movement to the changed value is "
                "blocked until its exact coordinates are verified.",
            )

    def move_to_location(self,location=False,direct=True,safe_y=False,manual=False):
        """Move the machine to a saved location."""
        if len(self.model.location_model.get_location_names()) == 0:
            self.popup_message("No Locations","There are no saved locations")
            return
        if self.model.machine_model.motors_enabled == False or self.model.machine_model.motors_homed == False:
            self.popup_message("Motors Not Enabled","Please enable and home the motors before moving to a location")
            return
        if not location:
            name = self.popup_options("Move to Location","Select a location to move to",self.model.location_model.get_location_names())
        else:
            name = location
        if name is not None:
            self.controller.move_to_location(name,direct=direct,safe_y=safe_y,manual=manual)

    def disconnect_successful(self):
        self.disconnected = True

    def complete_experiment_design(
        self,
        *,
        load_progress: bool = False,
        requested_name: str | None = None,
    ):
        """Handle completion of experiment design."""
        print("[MainWindow] Experiment design completed.")
        experiment_model = self.model.experiment_model
        if (
            not load_progress
            and requested_name is not None
            and experiment_model.execution_plan_file_path
            and os.path.isfile(experiment_model.execution_plan_file_path)
        ):
            return self.model.commit_prepared_experiment_design_from_editor(
                requested_name=requested_name,
            )
        plate_name = self.model.experiment_model.metadata.get("plate_name")
        return self.model.load_experiment_from_model(
            plate_name=plate_name,
            load_progress=load_progress,
            finalize_execution_plan=not load_progress,
        )

    def start_new_experiment_session(self):
        """Safely detach the current experiment and initialize a fresh design."""
        return self.controller.start_new_experiment_session()

    def activate_authoritative_execution(self):
        """Explicitly project a validated saved execution into the runtime."""
        eligibility = self.model.load_authoritative_execution_runtime() or {}
        status = str(eligibility.get("status") or "")
        if status == "ready_to_resume":
            self.controller._set_array_run_state("resume_ready")
        else:
            self.controller._set_array_run_state("idle")
        return eligibility

    def view_completed_execution(self):
        """Populate a completed execution for inspection without activating it."""
        state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = state_getter() if callable(state_getter) else "idle"
        queue_checker = getattr(self.controller, "check_if_all_completed", None)
        queue_empty = bool(queue_checker()) if callable(queue_checker) else True
        if array_state != "idle" or not queue_empty:
            raise RuntimeError(
                "A completed experiment can be viewed only while the array runner "
                "is idle and the command queue is empty."
            )
        return self.model.load_completed_execution_view()

    def view_read_only_experiment(self):
        """Populate a validated older experiment without activating hardware."""
        state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = state_getter() if callable(state_getter) else "idle"
        queue_checker = getattr(self.controller, "check_if_all_completed", None)
        queue_empty = bool(queue_checker()) if callable(queue_checker) else True
        if array_state != "idle" or not queue_empty:
            raise RuntimeError(
                "A read-only experiment can be viewed only while the array runner "
                "is idle and the command queue is empty."
            )
        return self.model.load_read_only_experiment_view()
    
    def closeEvent(self, event):
        """Handle the window close event."""
        manager = optimization_job_manager()
        if manager.busy:
            event.ignore()
            if not getattr(self, "_optimization_close_pending", False):
                self._optimization_close_pending = True
                def resume_close():
                    self._optimization_close_pending = False
                    self.close()
                manager.settled.connect(resume_close, Qt.SingleShotConnection)
            manager.cancel()
            return
        if getattr(self, "_close_after_disconnect", False):
            self._close_after_disconnect = False
            event.accept()
            return

        if getattr(self, "_close_disconnect_pending", False):
            event.ignore()
            self._show_close_disconnect_dialog(
                timed_out=getattr(self, "_close_disconnect_timeout_prompt", False)
            )
            return

        pressure_box = getattr(self, "pressure_box", None)
        calibration_idle = getattr(pressure_box, "calibration_session_is_idle", None)
        if callable(calibration_idle) and not calibration_idle():
            focus_dialog = getattr(pressure_box, "_focus_active_calibration_dialog", None)
            if callable(focus_dialog):
                focus_dialog()
            self.popup_message(
                "Calibration Still Active",
                "Close the calibration, optics, or camera window before closing the application.",
            )
            event.ignore()
            return

        update_close_requested = getattr(self, "_app_update_close_requested", False)
        pending = _verification_pending(self.controller)
        if pending and not _confirm_losing_verification(self, exiting=True):
            if update_close_requested:
                self._cancel_app_update_request()
            event.ignore()
            return
        if self.model.machine_model.is_connected():
            if update_close_requested or pending:
                self._begin_close_disconnect()
                event.ignore()
                return

            response = self.popup_yes_no('Close Application','Disconnect from the machine and close the application?')
            if not self._is_yes_response(response):
                event.ignore()
                return

            self._begin_close_disconnect()
            event.ignore()
            return
        # if self.model.machine_model.is_balance_connected():
        #     self.controller.disconnect_balance()
        #     print('Disconnected balance')

        event.accept()
    @Slot(str)
    def on_require_gripper_confirmation(self, action: str):
        # action is "OPEN" or "CLOSE"
        verb = "open" if action.upper() == "OPEN" else "close"

        m = QMessageBox(self)
        m.setWindowTitle("Gripper confirmation required")
        m.setIcon(QMessageBox.Warning)
        m.setText(
            f"The gripper may stick after being idle.\n\n"
            f"Please manually {verb} the gripper now.\n\n"
            f"When done, click Continue to proceed."
        )
        machine = self.controller.machine
        transfer = getattr(machine, "_rack_transfer", None)
        prompt = transfer.prompt if transfer else None
        m.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel if prompt else QMessageBox.Ok)
        m.setDefaultButton(QMessageBox.Cancel if prompt else QMessageBox.Ok)
        m.setModal(True)
        answer = m.exec()
        if prompt:
            transfer.confirm(prompt, answer == QMessageBox.Ok)
            return

        # Tell the Machine it can proceed
        self.controller.machine.confirm_gripper_ready()

class ConnectionWidget(QGroupBox):
    connect_machine_requested = QtCore.Signal(str)
    connect_balance_requested = QtCore.Signal(str)

    def __init__(self, main_window, model, controller):
        super().__init__("CONNECTION")
        self.main_window = main_window
        self.color_dict = getattr(
            self.main_window, "color_dict",
            {"dark_blue": "#1b3a57", "light_blue": "#3b82f6", "mid_gray": "#6e6e6e"}
        )
        self.model = model
        self.controller = controller
        self.simulation_mode = bool(
            getattr(
                getattr(self.main_window, "runtime_context", None),
                "is_simulation",
                False,
            )
        )

        # Decide mode from profile (adjust attribute name to your actual profile)
        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True

        # Defaults
        self.machine_default = self.model.get_default_machine_port()
        self.balance_default = self.model.get_default_balance_port()
        self._simulation_target = None
        self._simulation_connect_callback = None
        self._simulation_disconnect_callback = None
        self._machine_connect_pending = False
        self._machine_disconnect_pending = False

        # # Fixed on-board port (e.g., "/dev/ttyACM0" on the Pi)
        # self.fixed_port = self.model.get_default_machine_port()  # must return a string

        self.init_ui()

        # Model → View
        self.model.machine_model.machine_state_updated.connect(
            self.update_machine_connect_button
        )
        machine_paused = getattr(self.model.machine_model, "machine_paused", None)
        if machine_paused is not None:
            machine_paused.connect(self._refresh_pause_machine_button)
        self.controller.machine.disconnect_complete_signal.connect(
            self._handle_machine_disconnect_complete
        )

        if self.legacy_mode and not self.simulation_mode:
            self.model.machine_model.ports_updated.connect(self.on_ports_updated)
            self.model.machine_model.balance_state_updated.connect(self.update_balance_connect_button)

            # Periodic refresh only in legacy mode
            self._port_timer = QtCore.QTimer(self)
            self._port_timer.timeout.connect(self.controller.update_available_ports)
            self._port_timer.start(1500)

            # Initial populate
            self.controller.update_available_ports()

        # Optional: if your model can change the default port at runtime,
        # hook a signal for that (only if it exists).
        if hasattr(self.model.machine_model, "default_port_changed"):
            self.model.machine_model.default_port_changed.connect(self.set_port)

        # Signals: View → Controller
        self.connect_machine_requested.connect(self.controller.connect_machine)
        if self.legacy_mode:
            self.connect_balance_requested.connect(self.controller.connect_balance)
        # Initialize current state
        self.update_machine_connect_button(self.model.machine_model.machine_connected)
        if self.legacy_mode:
            self.update_balance_connect_button(self.model.machine_model.balance_connected)

    # def init_ui(self):
    #     layout = QGridLayout()
    #     self.setLayout(layout)

    #     # Header row
    #     layout.addWidget(QLabel("Device"), 0, 0)
    #     layout.addWidget(QLabel("Port"),   0, 1)
    #     layout.addWidget(QLabel("Connect"),0, 2)

    #     # Machine row
    #     self.machine_label = QLabel("Machine")
    #     self.port_label = QLabel(self.fixed_port or "Auto")
    #     self.port_label.setToolTip("Fixed on-board serial port")
    #     self.port_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

    #     self.machine_connect_button = QPushButton()
    #     self.machine_connect_button.setCheckable(True)
    #     self.machine_connect_button.setFocusPolicy(QtCore.Qt.NoFocus)
    #     self.machine_connect_button.clicked.connect(self.request_machine_connect_change)

    #     layout.addWidget(self.machine_label,          1, 0)
    #     layout.addWidget(self.port_label,             1, 1)
    #     layout.addWidget(self.machine_connect_button, 1, 2)

    def init_ui(self):
        layout = QGridLayout()
        self.setLayout(layout)

        layout.addWidget(QLabel("Device"), 0, 0)
        layout.addWidget(QLabel("Port"),   0, 1)
        layout.addWidget(QLabel("Connect"),0, 2)

        self.pause_machine_button = QPushButton("Pause")
        self.pause_machine_button.setObjectName("pauseMachineButton")
        self.pause_machine_button.setFocusPolicy(QtCore.Qt.NoFocus)
        pause_button_size_policy = self.pause_machine_button.sizePolicy()
        pause_button_size_policy.setVerticalPolicy(QSizePolicy.Expanding)
        self.pause_machine_button.setSizePolicy(pause_button_size_policy)
        self.pause_machine_button.clicked.connect(self.main_window.pause_machine)
        connection_row_count = 3 if self.legacy_mode else 2
        layout.addWidget(
            self.pause_machine_button,
            0,
            3,
            connection_row_count,
            1,
        )

        if not self.legacy_mode:
            # ----- CURRENT MODE (unchanged behavior) -----
            fixed_port = self.machine_default
            self.machine_label = QLabel("Machine")
            self.port_label = QLabel(fixed_port or "Auto")
            self.port_label.setToolTip("Fixed on-board serial port")
            self.port_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

            self.machine_connect_button = QPushButton()
            self.machine_connect_button.setCheckable(True)
            self.machine_connect_button.setFocusPolicy(QtCore.Qt.NoFocus)
            self.machine_connect_button.clicked.connect(self.request_machine_connect_change)

            layout.addWidget(self.machine_label,          1, 0)
            layout.addWidget(self.port_label,             1, 1)
            layout.addWidget(self.machine_connect_button, 1, 2)
            return
        
        # ----- LEGACY MODE (dropdowns) -----
        self.machine_label = QLabel("Machine")
        self.machine_port_combo = RefreshingComboBox()
        self.machine_port_combo.aboutToShowPopup.connect(self.controller.update_available_ports)

        self.machine_connect_button = QPushButton()
        self.machine_connect_button.setCheckable(True)
        self.machine_connect_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.machine_connect_button.clicked.connect(self.request_machine_connect_change)

        layout.addWidget(self.machine_label,          1, 0)
        layout.addWidget(self.machine_port_combo,     1, 1)
        layout.addWidget(self.machine_connect_button, 1, 2)

        self.balance_label = QLabel("Balance")
        self.balance_port_combo = RefreshingComboBox()
        self.balance_port_combo.aboutToShowPopup.connect(self.controller.update_available_ports)

        self.balance_connect_button = QPushButton()
        self.balance_connect_button.setCheckable(True)
        self.balance_connect_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.balance_connect_button.clicked.connect(self.request_balance_connect_change)

        layout.addWidget(self.balance_label,          2, 0)
        layout.addWidget(self.balance_port_combo,     2, 1)
        layout.addWidget(self.balance_connect_button, 2, 2)

        # Pre-populate with defaults even before scan results
        self._set_combo_items(self.machine_port_combo, [], self.machine_default)
        self._set_combo_items(self.balance_port_combo, [], self.balance_default)

    def _set_combo_items(self, combo, ports: list[str], preferred: str):
        combo.blockSignals(True)
        current = combo.currentText().strip()

        combo.clear()
        # if preferred and preferred not in ports:
        #     combo.addItem(preferred)  # keep default visible even if not currently present
        # for p in ports:
        #     if p != preferred:
        #         combo.addItem(p)
        for p in ports:
            combo.addItem(p)

        # choose selection: current -> preferred -> first
        target = current or preferred
        if target:
            idx = combo.findText(target)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    @QtCore.Slot(list)
    def on_ports_updated(self, ports: list[str]):
        self._set_combo_items(self.machine_port_combo, ports, self.machine_default)
        if self.legacy_mode:
            self._set_combo_items(self.balance_port_combo, ports, self.balance_default)


    def set_port(self, port: str):
        """Update the displayed fixed port (and internal copy)."""
        self.fixed_port = port or "Auto"
        self.port_label.setText(self.fixed_port)

    def request_machine_connect_change(self):
        """Toggle connect/disconnect."""
        if self._machine_connect_pending or self._machine_disconnect_pending:
            return
        if self.simulation_mode:
            if self.model.machine_model.machine_connected:
                if not callable(self._simulation_disconnect_callback):
                    return
                self._set_machine_disconnect_pending(True)
                result = self._simulation_disconnect_callback()
                if result is False:
                    self._set_machine_disconnect_pending(False)
            else:
                if not callable(self._simulation_connect_callback):
                    return
                self._machine_connect_pending = True
                self.update_machine_connect_button(False)
                result = self._simulation_connect_callback()
                if result is False:
                    self._machine_connect_pending = False
                    self.update_machine_connect_button(False)
            return
        if self.model.machine_model.machine_connected:
            self._set_machine_disconnect_pending(True)
            self.controller.disconnect_machine()
        else:
            self.connect_machine()

    @QtCore.Slot()
    def _handle_machine_disconnect_complete(self):
        self._machine_connect_pending = False
        self._set_machine_disconnect_pending(False)

    def _set_machine_disconnect_pending(self, pending: bool):
        self._machine_disconnect_pending = pending
        self.update_machine_connect_button(self.model.machine_model.machine_connected)

    # def connect_machine(self):
    #     """Emit the fixed port to controller; no dropdown involved."""
    #     port = self.fixed_port or self.model.get_default_machine_port()
    #     self.connect_machine_requested.emit(port)

    def connect_machine(self):
        if self.simulation_mode:
            if callable(self._simulation_connect_callback):
                return self._simulation_connect_callback()
            return False
        if not self.legacy_mode:
            port = self.machine_default or self.model.get_default_machine_port()
        else:
            port = self.machine_port_combo.currentText().strip()

        if not port:
            self.controller.error_occurred_signal.emit("Please select a machine (MCU) port.")
            return

        # Optional: persist selection if your model supports it
        if hasattr(self.model, "set_default_machine_port"):
            self.model.set_default_machine_port(port)

        self.connect_machine_requested.emit(port)

    def bind_simulation_connection(
        self,
        target,
        *,
        connect_callback,
        disconnect_callback,
    ):
        """Bind the normal connection surface to the contained simulator."""

        if getattr(self.main_window, "runtime_context", None) is not SIMULATION_RUNTIME_CONTEXT:
            raise RuntimeError("Simulation connection binding requires canonical simulation runtime.")
        target = str(target or "")
        if target != "SIMULATED":
            raise ValueError("The simulation connection target must be exactly 'SIMULATED'.")
        if not callable(connect_callback) or not callable(disconnect_callback):
            raise TypeError("Simulation connection callbacks must be callable.")
        self._simulation_target = target
        self._simulation_connect_callback = connect_callback
        self._simulation_disconnect_callback = disconnect_callback
        if self.legacy_mode:
            self.machine_port_combo.blockSignals(True)
            self.machine_port_combo.clear()
            self.machine_port_combo.addItem(target)
            self.machine_port_combo.setCurrentIndex(0)
            self.machine_port_combo.setEnabled(False)
            self.machine_port_combo.blockSignals(False)
            for widget_name in (
                "balance_label",
                "balance_port_combo",
                "balance_connect_button",
            ):
                widget = getattr(self, widget_name, None)
                if widget is not None:
                    widget.setEnabled(False)
                    widget.setToolTip("Physical balance connections are disabled in simulation.")
        else:
            self.port_label.setText(target)
            self.port_label.setToolTip("Contained simulator target; no serial hardware is opened.")
        self.update_machine_connect_button(self.model.machine_model.machine_connected)

    @QtCore.Slot()
    def _refresh_pause_machine_button(self, *_args):
        machine_model = self.model.machine_model
        machine_connected = bool(getattr(machine_model, "machine_connected", False))
        unavailable = (
            not machine_connected
            or self._machine_connect_pending
            or self._machine_disconnect_pending
        )
        if self.simulation_mode:
            simulation_bound = bool(
                self._simulation_target == "SIMULATED"
                and callable(self._simulation_connect_callback)
                and callable(self._simulation_disconnect_callback)
            )
            unavailable = unavailable or not simulation_bound

        if unavailable:
            color = self.color_dict.get(
                "mid_gray",
                self.color_dict.get("dark_gray", "#6e6e6e"),
            )
            self.pause_machine_button.setText("Pause")
            self.pause_machine_button.setEnabled(False)
            self.pause_machine_button.setStyleSheet(
                f"background-color: {color}; color: white;"
            )
            self.pause_machine_button.setToolTip(
                "Connect the machine before pausing commands."
            )
            return

        if bool(getattr(machine_model, "paused", False)):
            color = self.color_dict.get("orange", "#f4743b")
            self.pause_machine_button.setText("Paused\nActions…")
            self.pause_machine_button.setToolTip(
                "Machine commands are paused. Reopen the resume, keep paused, or clear choices."
            )
        else:
            color = self.color_dict.get("dark_red", "#8a0303")
            self.pause_machine_button.setText("Pause")
            self.pause_machine_button.setToolTip(
                "Immediately pause machine commands and open explicit pause actions."
            )
        self.pause_machine_button.setEnabled(True)
        self.pause_machine_button.setStyleSheet(
            f"background-color: {color}; color: white;"
        )

    # def update_machine_connect_button(self, machine_connected: bool):
    #     """Set button text/color based on connection state."""
    #     if machine_connected:
    #         self.machine_connect_button.setText("Disconnect")
    #         self.machine_connect_button.setChecked(True)
    #         self.machine_connect_button.setStyleSheet(
    #             f"background-color: {self.color_dict['dark_blue']}; color: white;"
    #         )
    #     else:
    #         self.machine_connect_button.setText("Connect")
    #         self.machine_connect_button.setChecked(False)
    #         self.machine_connect_button.setStyleSheet(
    #             f"background-color: {self.color_dict['light_blue']}; color: white;"
    #         )
    def update_machine_connect_button(self, machine_connected: bool):
        if self.simulation_mode:
            if machine_connected:
                self._machine_connect_pending = False
            bound = bool(
                self._simulation_target == "SIMULATED"
                and callable(self._simulation_connect_callback)
                and callable(self._simulation_disconnect_callback)
            )
            if not bound:
                self.machine_connect_button.setText("Simulator initializing...")
                self.machine_connect_button.setChecked(False)
                self.machine_connect_button.setEnabled(False)
                self.machine_connect_button.setToolTip(
                    "Waiting for the contained simulator session to bind."
                )
            elif self._machine_disconnect_pending:
                self.machine_connect_button.setText("Disconnecting...")
                self.machine_connect_button.setChecked(True)
                self.machine_connect_button.setEnabled(False)
            elif self._machine_connect_pending and not machine_connected:
                self.machine_connect_button.setText("Connecting...")
                self.machine_connect_button.setChecked(True)
                self.machine_connect_button.setEnabled(False)
            elif machine_connected:
                self.machine_connect_button.setText("Disconnect")
                self.machine_connect_button.setChecked(True)
                self.machine_connect_button.setEnabled(True)
                self.machine_connect_button.setStyleSheet(
                    f"background-color: {self.color_dict['dark_blue']}; color: white;"
                )
                self.machine_connect_button.setToolTip(
                    "Disconnect the contained SIMULATED machine."
                )
            else:
                self.machine_connect_button.setText("Connect")
                self.machine_connect_button.setChecked(False)
                self.machine_connect_button.setEnabled(True)
                self.machine_connect_button.setStyleSheet(
                    f"background-color: {self.color_dict['light_blue']}; color: white;"
                )
                self.machine_connect_button.setToolTip(
                    "Connect to the contained SIMULATED machine; no hardware is opened."
                )
            if self.legacy_mode:
                self.machine_port_combo.setEnabled(False)
            self._refresh_pause_machine_button()
            return
        if not machine_connected and self._machine_disconnect_pending:
            self._machine_disconnect_pending = False

        if self._machine_disconnect_pending:
            disconnecting_color = self.color_dict.get(
                "mid_gray",
                self.color_dict.get("dark_gray", "#6e6e6e"),
            )
            self.machine_connect_button.setText("Disconnecting...")
            self.machine_connect_button.setChecked(True)
            self.machine_connect_button.setEnabled(False)
            self.machine_connect_button.setStyleSheet(
                f"background-color: {disconnecting_color}; color: white;"
            )
            if self.legacy_mode:
                self.machine_port_combo.setEnabled(False)
            self._refresh_pause_machine_button()
            return

        self.machine_connect_button.setEnabled(True)
        if machine_connected:
            self.machine_connect_button.setText("Disconnect")
            self.machine_connect_button.setChecked(True)
            self.machine_connect_button.setStyleSheet(
                f"background-color: {self.color_dict['dark_blue']}; color: white;"
            )
            if self.legacy_mode:
                self.machine_port_combo.setEnabled(False)
        else:
            self.machine_connect_button.setText("Connect")
            self.machine_connect_button.setChecked(False)
            self.machine_connect_button.setStyleSheet(
                f"background-color: {self.color_dict['light_blue']}; color: white;"
            )
            if self.legacy_mode:
                self.machine_port_combo.setEnabled(True)
        self._refresh_pause_machine_button()

    # --------- Balance connect/disconnect ----------
    def request_balance_connect_change(self):
        if self.model.machine_model.balance_connected:
            self.controller.disconnect_balance()
        else:
            self.connect_balance()

    def connect_balance(self):
        port = self.balance_port_combo.currentText().strip()
        if not port:
            self.controller.error_occurred_signal.emit("Please select a balance port.")
            return

        if hasattr(self.model, "set_default_balance_port"):
            self.model.set_default_balance_port(port)

        self.connect_balance_requested.emit(port)

    def update_balance_connect_button(self, balance_connected: bool):
        if not self.legacy_mode:
            return
        if self.simulation_mode:
            self.balance_connect_button.setText("Unavailable")
            self.balance_connect_button.setChecked(False)
            self.balance_connect_button.setEnabled(False)
            self.balance_connect_button.setToolTip(
                "Physical balance connections are disabled in simulation."
            )
            self.balance_port_combo.setEnabled(False)
            return

        if balance_connected:
            self.balance_connect_button.setText("Disconnect")
            self.balance_connect_button.setChecked(True)
            self.balance_connect_button.setStyleSheet(
                f"background-color: {self.color_dict['dark_blue']}; color: white;"
            )
            self.balance_port_combo.setEnabled(False)
        else:
            self.balance_connect_button.setText("Connect")
            self.balance_connect_button.setChecked(False)
            self.balance_connect_button.setStyleSheet(
                f"background-color: {self.color_dict['light_blue']}; color: white;"
            )
            self.balance_port_combo.setEnabled(True)

class CustomSpinBox(QtWidgets.QDoubleSpinBox):
    valueChangedByStep = QtCore.Signal(int)
    def __init__(self,possible_steps, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.values = possible_steps
        self.setDecimals(0)

    def stepBy(self, steps):
        current_index = self.values.index(self.value())
        new_index = max(0, min(current_index + steps, len(self.values) - 1))
        self.setValue(self.values[new_index])
        self.valueChangedByStep.emit(steps)

class MotorPositionWidget(QGroupBox):
    home_requested = QtCore.Signal()  # Signal to request homing
    toggle_motor_requested = QtCore.Signal()  # Signal to toggle motor state

    def __init__(self, main_window, model, controller):
        super().__init__('POSITIONS')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller
        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True

        self.init_ui()

        # Connect the model's state_updated signal to the update_labels method
        self.model.machine_state_updated.connect(self.update_labels)
        self.model.machine_model.step_size_changed.connect(self.update_step_size)
        self.model.machine_model.motor_state_changed.connect(self.update_motor_button)
        self.model.machine_model.machine_state_updated.connect(self.update_motor_button_state)
        self.model.machine_model.motor_state_changed.connect(self.refresh_location_buttons)
        self.model.machine_model.machine_state_updated.connect(self.refresh_location_buttons)
        self.model.machine_model.home_status_signal.connect(self.refresh_location_buttons)
        self.model.location_model.locations_updated.connect(self.refresh_location_buttons)

        # Connect the signals to the controller's slots
        self.home_requested.connect(self.controller.home_machine)  # Connect the signal to the controller's slot
        self.toggle_motor_requested.connect(self.controller.toggle_motors)


    def init_ui(self):
        """Initialize the user interface."""
        main_layout = QHBoxLayout()  # Main horizontal layout
        main_layout.setContentsMargins(0, 11, 0, 11)
        main_layout.setSpacing(2)

        # Create a grid layout for motor positions
        grid_layout = QGridLayout()
        grid_layout.setHorizontalSpacing(2)

        # Add column headers
        motor_label = QLabel('Motor')
        current_label = QLabel('Current')
        target_label = QLabel('Target')
        motor_label.setAlignment(Qt.AlignCenter)
        current_label.setAlignment(Qt.AlignCenter)
        target_label.setAlignment(Qt.AlignCenter)

        widest_position_text = "130000"
        numeric_width = max(
            current_label.fontMetrics().horizontalAdvance(widest_position_text),
            target_label.fontMetrics().horizontalAdvance(widest_position_text),
        )
        current_column_width = max(current_label.sizeHint().width(), numeric_width)
        target_column_width = max(target_label.sizeHint().width(), numeric_width)
        current_label.setFixedWidth(current_column_width)
        target_label.setFixedWidth(target_column_width)
        current_label.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)
        target_label.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)

        grid_layout.addWidget(motor_label, 0, 0)
        grid_layout.addWidget(current_label, 0, 1)
        grid_layout.addWidget(target_label, 0, 2)

        # Labels to display motor positions
        self.labels = {
            'X': {'current': QLabel('0'), 'target': QLabel('0')},
            'Y': {'current': QLabel('0'), 'target': QLabel('0')},
            'Z': {'current': QLabel('0'), 'target': QLabel('0')},
            'P': {'current': QLabel('0'), 'target': QLabel('0')},
        }
        if not self.legacy_mode:
            self.labels['R'] = {'current': QLabel('0'), 'target': QLabel('0')}

        row = 1
        for motor, positions in self.labels.items():
            motor_label = QLabel(motor)
            motor_label.setAlignment(Qt.AlignCenter)
            motor_label.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
            grid_layout.addWidget(motor_label, row, 0)
            grid_layout.addWidget(positions['current'], row, 1)
            grid_layout.addWidget(positions['target'], row, 2)
            positions['current'].setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            positions['current'].setFixedWidth(current_column_width)
            positions['current'].setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)
            positions['target'].setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            positions['target'].setFixedWidth(target_column_width)
            positions['target'].setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)
            row += 1

        # Create a vertical layout for buttons and spin box
        button_layout = QVBoxLayout()

        fixed_width = 100  # Desired fixed width for the buttons
        fixed_height = 30  # Desired fixed height for the buttons

        # Add Toggle Motors button
        self.toggle_motor_button = QtWidgets.QPushButton("Enable Motors")
        self.toggle_motor_button.setFocusPolicy(QtCore.Qt.NoFocus)
        # self.toggle_motor_button.setCheckable(True)
        self.toggle_motor_button.clicked.connect(self.request_toggle_motors)
        self.toggle_motor_button.setFixedWidth(fixed_width)  # Set fixed width
        self.toggle_motor_button.setFixedHeight(fixed_height)  # Set a fixed height
        button_layout.addWidget(self.toggle_motor_button, alignment=Qt.AlignRight)

        # Add motor homing button
        self.home_button = QtWidgets.QPushButton("Home Motors")
        self.home_button.clicked.connect(self.request_homing)
        self.home_button.setStyleSheet(f"background-color: {self.color_dict['green']}; color: white;")
        self.home_button.setFixedWidth(fixed_width)  # Set fixed width
        self.home_button.setFixedHeight(fixed_height)  # Set a fixed height
        button_layout.addWidget(self.home_button, alignment=Qt.AlignRight)

        # Add Step Size label and spin box
        self.step_size_label = QtWidgets.QLabel("Step Size:")
        self.step_size_label.setFixedHeight(fixed_height)  # Set a fixed height
        self.step_size_label.setFixedWidth(fixed_width)  # Set fixed width
        button_layout.addWidget(self.step_size_label, alignment=Qt.AlignRight)
        self.step_size_input = CustomSpinBox(self.model.machine_model.possible_steps)
        self.step_size_input.setRange(min(self.model.machine_model.possible_steps), max(self.model.machine_model.possible_steps))
        self.step_size_input.setValue(self.model.machine_model.step_size)
        self.step_size_input.setFocusPolicy(QtCore.Qt.NoFocus)
        self.step_size_input.setFixedWidth(fixed_width)  # Set fixed width
        self.step_size_input.setFixedHeight(fixed_height)  # Set a fixed height
        self.step_size_input.valueChangedByStep.connect(self.change_step_size)
        button_layout.addWidget(self.step_size_input, alignment=Qt.AlignRight)

        # Add buttons for the standard saved locations
        location_button_layout = QVBoxLayout()
        move_to_label = QtWidgets.QLabel("Move to")
        move_to_label.setAlignment(Qt.AlignCenter)
        move_to_label.setFixedWidth(fixed_width)
        move_to_label.setFixedHeight(fixed_height)
        location_button_layout.addWidget(move_to_label, alignment=Qt.AlignRight)

        self.location_buttons = {}
        standard_locations = (
            ("home", "Home Position"),
            ("loading", "Loading"),
            ("camera", "Camera"),
        )
        for location_name, button_text in standard_locations:
            button = QtWidgets.QPushButton(button_text)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            button.setFixedWidth(fixed_width)
            button.setFixedHeight(fixed_height)
            button.clicked.connect(
                lambda _checked=False, name=location_name: self.request_move_to_location(name)
            )
            location_button_layout.addWidget(button, alignment=Qt.AlignRight)
            self.location_buttons[location_name] = button

        # Add grid and button layouts to the main horizontal layout
        main_layout.addLayout(grid_layout)
        main_layout.addLayout(button_layout)
        main_layout.addLayout(location_button_layout)

        self.setLayout(main_layout)
        
        self.update_motor_button(self.model.machine_model.motors_enabled)
        self.update_motor_button_state(self.model.machine_model.is_connected())
        self.refresh_location_buttons()


    def update_labels(self):
        """Update the labels with the current motor positions."""
        self._update_position_label('X', 'current', self.model.machine_model.current_x)
        self._update_position_label('X', 'target', self.model.machine_model.target_x)
        self._update_position_label('Y', 'current', self.model.machine_model.current_y)
        self._update_position_label('Y', 'target', self.model.machine_model.target_y)
        self._update_position_label('Z', 'current', self.model.machine_model.current_z)
        self._update_position_label('Z', 'target', self.model.machine_model.target_z)
        self._update_position_label('P', 'current', self.model.machine_model.current_p)
        self._update_position_label('P', 'target', self.model.machine_model.target_p)
        if not self.legacy_mode:
            self._update_position_label('R', 'current', self.model.machine_model.current_r)
            self._update_position_label('R', 'target', self.model.machine_model.target_r)

    def _update_position_label(self, motor, position_type, value):
        """Update a position cell without allowing its width to affect the grid."""
        text = str(value)
        label = self.labels[motor][position_type]
        label.setText(text)
        label.setToolTip(text)

    def update_step_size(self, new_step_size):
        """Update the spin box with the new step size."""
        self.step_size_input.setValue(new_step_size)

    def change_step_size(self, steps):
        """Update the model's step size when the spin box value changes."""
        new_step_size = int(self.step_size_input.value())
        self.model.machine_model.set_step_size(new_step_size)

    def request_homing(self):
        """Emit a signal to request the machine to home."""
        self.home_requested.emit()

    def request_toggle_motors(self):
        """Emit a signal to request toggling the motors."""
        self.toggle_motor_requested.emit()

    def request_move_to_location(self, location_name):
        """Request a guarded manual move to a standard saved location."""
        self.main_window.move_to_location(location=location_name, manual=True)

    def refresh_location_buttons(self, *_args):
        """Refresh standard-location availability from current machine state."""
        machine_model = self.model.machine_model
        connected = machine_model.is_connected()
        motors_enabled = machine_model.motors_are_enabled()
        motors_homed = machine_model.motors_are_homed()
        location_names = set(self.model.location_model.get_location_names())

        if not connected:
            readiness_tooltip = "Connect to the machine before moving to a saved location."
        elif not motors_enabled:
            readiness_tooltip = "Enable the motors before moving to a saved location."
        elif not motors_homed:
            readiness_tooltip = "Home the motors before moving to a saved location."
        else:
            readiness_tooltip = None

        for location_name, button in self.location_buttons.items():
            location_exists = location_name in location_names
            button.setEnabled(readiness_tooltip is None and location_exists)
            if readiness_tooltip is not None:
                button.setToolTip(readiness_tooltip)
            elif not location_exists:
                button.setToolTip(f"Saved location '{location_name}' is not configured.")
            else:
                button.setToolTip(f"Move to the saved {location_name} location.")

    def update_motor_button_state(self,machine_connected):
        self.toggle_motor_button.setEnabled(machine_connected)
        if not machine_connected:
            self.home_button.setEnabled(False)

    def update_motor_button(self, motors_enabled):
        """Update the motor button text and color based on the motor state."""
        if motors_enabled:
            self.toggle_motor_button.setText("Disable Motors")
            self.toggle_motor_button.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
            self.home_button.setEnabled(True)
        else:
            self.toggle_motor_button.setText("Enable Motors")
            self.toggle_motor_button.setStyleSheet(f"background-color: {self.color_dict['light_blue']}; color: white;")
            self.home_button.setEnabled(False)


class OpticsCalibrationApproachWizardDialog(QtWidgets.QDialog):
    """Guided, guarded setup for loading a micrometer into the droplet imager."""

    APPROACH_CLEARANCE_STEPS = 1000

    def __init__(self, main_window, model, controller):
        super().__init__(main_window if isinstance(main_window, QtWidgets.QWidget) else None)
        self.main_window = main_window
        self.model = model
        self.controller = controller
        self.machine_model = getattr(model, "machine_model", None)
        self.location_model = getattr(model, "location_model", None)
        self.home_location = self._read_location("home")
        self.camera_location = self._read_location("camera")
        self.approach_z = self._clamp_z(int(self.camera_location["Z"]) - self.APPROACH_CLEARANCE_STEPS)
        self._motion_active = False
        self._cleanup_recommended = False
        self._home_signal_connected = False
        self._starting_home = False
        self._step_size_signal_connected = False
        self.step_name = "ready"

        self.setWindowTitle("Guided Optics Calibration Setup")
        self.resize(560, 420)
        self._build_ui()
        self._connect_step_size_signal()
        self._setup_shortcuts()
        self._refresh_step_size_label()
        self._refresh_buttons()

    @staticmethod
    def coerce_location(raw, name):
        if not isinstance(raw, dict):
            raise ValueError(f"Location '{name}' is missing.")
        out = {}
        for axis in ("X", "Y", "Z"):
            if axis not in raw:
                raise ValueError(f"Location '{name}' is missing {axis}.")
            try:
                out[axis] = int(raw[axis])
            except (TypeError, ValueError):
                raise ValueError(f"Location '{name}' has non-numeric {axis}.")
        return out

    @classmethod
    def validate_locations(cls, model):
        location_model = getattr(model, "location_model", None)
        getter = getattr(location_model, "get_location_dict", None)
        if not callable(getter):
            raise ValueError("Location model is not available.")
        home = cls.coerce_location(getter("home"), "home")
        camera = cls.coerce_location(getter("camera"), "camera")
        return home, camera

    def _read_location(self, name):
        getter = getattr(self.location_model, "get_location_dict", None)
        raw = getter(name) if callable(getter) else None
        return self.coerce_location(raw, name)

    def _clamp_z(self, z):
        return int(max(0, min(130000, int(z))))

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.step_label = QtWidgets.QLabel("Ready to begin guided optics calibration.")
        self.step_label.setWordWrap(True)
        self.status_label = QtWidgets.QLabel(
            "This wizard will home the machine, open the gripper, guide micrometer loading, move to camera X/Y at home Z, then stop at the guarded approach height."
        )
        self.status_label.setWordWrap(True)
        self.approach_label = QtWidgets.QLabel(
            f"Guarded approach height: Z={self.approach_z} (camera Z {int(self.camera_location['Z'])} - {self.APPROACH_CLEARANCE_STEPS})."
        )
        self.approach_label.setWordWrap(True)
        layout.addWidget(self.step_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.approach_label)

        self.manual_group = QtWidgets.QGroupBox("Manual Alignment")
        manual_layout = QtWidgets.QGridLayout(self.manual_group)
        manual_layout.setHorizontalSpacing(6)
        manual_layout.setVerticalSpacing(6)
        self.step_size_label = QtWidgets.QLabel("Step: -")
        manual_layout.addWidget(self.step_size_label, 0, 0, 1, 3)
        self.x_minus_btn = QtWidgets.QPushButton("X-")
        self.x_plus_btn = QtWidgets.QPushButton("X+")
        self.y_minus_btn = QtWidgets.QPushButton("Y-")
        self.y_plus_btn = QtWidgets.QPushButton("Y+")
        self.z_up_btn = QtWidgets.QPushButton("Z Up")
        self.z_down_btn = QtWidgets.QPushButton("Z Down")
        self.step_down_btn = QtWidgets.QPushButton("Step -")
        self.step_up_btn = QtWidgets.QPushButton("Step +")
        self.x_minus_btn.clicked.connect(lambda: self.manual_jog("X", -1))
        self.x_plus_btn.clicked.connect(lambda: self.manual_jog("X", 1))
        self.y_minus_btn.clicked.connect(lambda: self.manual_jog("Y", -1))
        self.y_plus_btn.clicked.connect(lambda: self.manual_jog("Y", 1))
        self.z_up_btn.clicked.connect(lambda: self.manual_jog("Z", -1))
        self.z_down_btn.clicked.connect(lambda: self.manual_jog("Z", 1))
        self.step_down_btn.clicked.connect(self.decrease_step_size)
        self.step_up_btn.clicked.connect(self.increase_step_size)
        manual_layout.addWidget(self.x_minus_btn, 1, 0)
        manual_layout.addWidget(self.x_plus_btn, 1, 1)
        manual_layout.addWidget(self.y_minus_btn, 2, 0)
        manual_layout.addWidget(self.y_plus_btn, 2, 1)
        manual_layout.addWidget(self.z_up_btn, 3, 0)
        manual_layout.addWidget(self.z_down_btn, 3, 1)
        manual_layout.addWidget(self.step_down_btn, 4, 0)
        manual_layout.addWidget(self.step_up_btn, 4, 1)
        self.manual_group.hide()
        layout.addWidget(self.manual_group)

        button_row = QtWidgets.QHBoxLayout()
        self.primary_button = QtWidgets.QPushButton("Begin")
        self.primary_button.clicked.connect(self.advance_step)
        self.pause_button = QtWidgets.QPushButton("Pause Machine")
        self.pause_button.clicked.connect(self.pause_machine)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        button_row.addWidget(self.primary_button)
        button_row.addWidget(self.pause_button)
        button_row.addStretch(1)
        button_row.addWidget(self.cancel_button)
        layout.addLayout(button_row)

    def _setup_shortcuts(self):
        self._wizard_shortcuts = [
            QShortcut(QKeySequence("Left"), self, activated=lambda: self.manual_jog("X", -1)),
            QShortcut(QKeySequence("Right"), self, activated=lambda: self.manual_jog("X", 1)),
            QShortcut(QKeySequence("Up"), self, activated=lambda: self.manual_jog("Y", 1)),
            QShortcut(QKeySequence("Down"), self, activated=lambda: self.manual_jog("Y", -1)),
            QShortcut(QKeySequence("K"), self, activated=lambda: self.manual_jog("Z", -1)),
            QShortcut(QKeySequence("M"), self, activated=lambda: self.manual_jog("Z", 1)),
            QShortcut(QKeySequence("Ctrl+Up"), self, activated=self.increase_step_size),
            QShortcut(QKeySequence("Ctrl+Down"), self, activated=self.decrease_step_size),
        ]

    def _connect_step_size_signal(self):
        signal = getattr(self.machine_model, "step_size_changed", None)
        if signal is None:
            return
        try:
            signal.connect(self._refresh_step_size_label)
            self._step_size_signal_connected = True
        except Exception:
            self._step_size_signal_connected = False

    def _disconnect_step_size_signal(self):
        if not self._step_size_signal_connected:
            return
        signal = getattr(self.machine_model, "step_size_changed", None)
        try:
            signal.disconnect(self._refresh_step_size_label)
        except Exception:
            pass
        self._step_size_signal_connected = False

    def _connect_home_signal(self):
        signal = getattr(self.machine_model, "home_status_signal", None)
        if signal is None:
            return False
        try:
            signal.connect(self._on_home_complete)
            self._home_signal_connected = True
            self.controller.machine_workflow_interrupted_signal.connect(self._on_home_interrupted)
            return True
        except Exception:
            self._disconnect_home_signal()
            return False

    def _disconnect_home_signal(self):
        if not self._home_signal_connected:
            return
        signal = getattr(self.machine_model, "home_status_signal", None)
        try:
            signal.disconnect(self._on_home_complete)
            self.controller.machine_workflow_interrupted_signal.disconnect(self._on_home_interrupted)
        except Exception:
            pass
        self._home_signal_connected = False

    def _is_yes_response(self, response):
        checker = getattr(self.main_window, "_is_yes_response", None)
        if callable(checker):
            return bool(checker(response))
        return MainWindow._is_yes_response(response)

    def _popup_yes_no(self, title, message):
        popup = getattr(self.main_window, "popup_yes_no", None)
        if callable(popup):
            return popup(title, message)
        return QtWidgets.QMessageBox.question(self, title, message)

    def _popup_message(self, title, message):
        popup = getattr(self.main_window, "popup_message", None)
        if callable(popup):
            popup(title, message)
        else:
            QtWidgets.QMessageBox.information(self, title, message)

    def _commands_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        try:
            return bool(checker()) if callable(checker) else True
        except Exception:
            return False

    def _current_z(self):
        expected = getattr(self.controller, "expected_position", None)
        if isinstance(expected, dict) and "Z" in expected:
            try:
                return int(expected["Z"])
            except Exception:
                pass
        getter = getattr(self.machine_model, "get_current_position_dict", None)
        try:
            pos = getter() if callable(getter) else {}
            return int(pos.get("Z"))
        except Exception:
            pass
        return int(getattr(self.machine_model, "current_z", self.home_location["Z"]))

    def _step_size(self):
        try:
            return int(getattr(self.machine_model, "step_size"))
        except Exception:
            return 500

    def _refresh_step_size_label(self, *_args):
        if hasattr(self, "step_size_label"):
            self.step_size_label.setText(f"Step: {self._step_size()} steps")

    def _set_status(self, step_text, status_text=None, color=None):
        self.step_label.setText(str(step_text))
        if status_text is not None:
            self.status_label.setText(str(status_text))
        self.status_label.setStyleSheet("" if not color else f"color:{color};")

    def _set_motion_active(self, active):
        self._motion_active = bool(active)
        self._refresh_buttons()

    def _refresh_buttons(self):
        active = bool(self._motion_active)
        manual = self.step_name == "manual_alignment"
        self.primary_button.setEnabled((not active) and self.step_name not in {"failed"})
        self.cancel_button.setEnabled(not active)
        self.pause_button.setEnabled(active)
        self.manual_group.setVisible(manual)
        for widget in (
            self.x_minus_btn,
            self.x_plus_btn,
            self.y_minus_btn,
            self.y_plus_btn,
            self.z_up_btn,
            self.z_down_btn,
            self.step_down_btn,
            self.step_up_btn,
        ):
            widget.setEnabled((not active) and manual)

    def advance_step(self):
        if self._motion_active:
            return
        if self.step_name == "ready":
            self.begin()
        elif self.step_name == "waiting_micrometer":
            self.confirm_micrometer_inserted()
        elif self.step_name == "waiting_waste_holder":
            self.confirm_waste_holder_removed()
        elif self.step_name == "waiting_entry_alignment":
            self.confirm_entry_alignment()
        elif self.step_name == "manual_alignment":
            self.continue_manual_alignment()

    def begin(self):
        if getattr(self.controller, "rack_recovery_required", lambda: False)() is True:
            self._set_status("Rack recovery required.", "Complete Review Rack and Home before calibration.", "red")
            return
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the current commands to finish before starting.", "red")
            return
        response = self._popup_yes_no(
            "Begin Guided Optics Calibration",
            "This wizard will home the machine, open the gripper, and move near the imager. Confirm that the area is clear and the micrometer slide is ready.",
        )
        if not self._is_yes_response(response):
            self.reject()
            return
        self.step_name = "homing"
        self.primary_button.setText("Homing...")
        self._set_status("Homing machine.", "Waiting for the home-complete signal.")
        self._set_motion_active(True)
        if not self._connect_home_signal():
            self.fail_step("Home status signal is unavailable.")
            return
        self._starting_home = True
        try:
            result = self.controller.home_machine()
        finally:
            self._starting_home = False
        if result is False:
            self._disconnect_home_signal()
            self.fail_step("Failed to queue homing.")

    def _on_home_interrupted(self, report):
        if not self._home_signal_connected:
            return
        # Our own Home invalidates the previous workflow before queuing motion.
        if self._starting_home and report.get("reason") == "homing_started":
            return
        self._disconnect_home_signal()
        self.fail_step("Homing was interrupted. Check the machine before restarting setup.")

    def _on_home_complete(self, *_args):
        # The model also announces loss of Home at start and on faults.
        if not self._home_signal_connected or not self.machine_model.motors_are_homed():
            return
        self._disconnect_home_signal()
        self._set_motion_active(False)
        self.queue_open_gripper()

    def queue_open_gripper(self):
        self.step_name = "opening_gripper"
        self.primary_button.setText("Opening Gripper...")
        self._set_status("Opening gripper.", "Waiting for the gripper to open.")
        self._set_motion_active(True)
        opener = getattr(self.controller, "open_gripper", None)
        result = opener(handler=self._after_gripper_opened) if callable(opener) else False
        if result is False:
            self.fail_step("Failed to queue gripper open.")

    def _after_gripper_opened(self):
        self._cleanup_recommended = True
        self.step_name = "waiting_micrometer"
        self.primary_button.setText("Micrometer Inserted - Close Gripper")
        self._set_motion_active(False)
        self._set_status(
            "Insert micrometer slide.",
            "Insert the micrometer adapter into the gripper, then continue to close the gripper.",
        )

    def confirm_micrometer_inserted(self):
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the gripper-open command to finish before closing.", "red")
            return
        self.step_name = "closing_gripper"
        self.primary_button.setText("Closing Gripper...")
        self._set_status("Closing gripper.", "Waiting for the micrometer slide to be held.")
        self._set_motion_active(True)
        closer = getattr(self.controller, "close_gripper", None)
        result = closer(handler=self._after_gripper_closed) if callable(closer) else False
        if result is False:
            self.fail_step("Failed to queue gripper close.")

    def _after_gripper_closed(self):
        self.step_name = "waiting_waste_holder"
        self.primary_button.setText("Waste Holder Removed")
        self._set_motion_active(False)
        self._set_status(
            "Remove waste tube holder.",
            "Remove the waste tube holder from the imager area, then continue.",
        )

    def confirm_waste_holder_removed(self):
        response = self._popup_yes_no(
            "Waste Tube Holder Removed",
            "Confirm the waste tube holder has been removed from the droplet imager area.",
        )
        if not self._is_yes_response(response):
            self._set_status(
                "Remove waste tube holder.",
                "The wizard will not move to the imager until this is confirmed.",
                "red",
            )
            return
        self.queue_camera_xy()

    def queue_camera_xy(self):
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the current command to finish before moving to camera X/Y.", "red")
            return
        self.step_name = "moving_camera_xy"
        self.primary_button.setText("Moving To Camera X/Y...")
        self._set_status(
            "Moving to camera X/Y at home Z.",
            f"Target X={self.camera_location['X']}, Y={self.camera_location['Y']}; Z stays at home height.",
        )
        self._set_motion_active(True)
        mover = getattr(self.controller, "set_absolute_XY", None)
        result = (
            mover(
                int(self.camera_location["X"]),
                int(self.camera_location["Y"]),
                manual=True,
                handler=self._after_camera_xy,
            )
            if callable(mover)
            else False
        )
        if result is False:
            self.fail_step("Failed to queue camera X/Y move.")

    def _after_camera_xy(self):
        self.step_name = "waiting_entry_alignment"
        self.primary_button.setText("Confirm Entry Alignment")
        self._set_motion_active(False)
        self._set_status(
            "Confirm micrometer entry alignment.",
            "If the micrometer is lined up with the imager entry, continue. Otherwise choose No in the next prompt to jog manually.",
        )

    def confirm_entry_alignment(self):
        response = self._popup_yes_no(
            "Micrometer Entry Alignment",
            "Is the micrometer lined up with the imager entry position?",
        )
        if self._is_yes_response(response):
            self.queue_guarded_approach()
        else:
            self.enter_manual_alignment()

    def enter_manual_alignment(self):
        self.step_name = "manual_alignment"
        self.primary_button.setText("Continue To Guarded Height")
        self._set_status(
            "Manual alignment.",
            "Jog the machine until the micrometer is lined up. Z jogging is blocked below the guarded approach height.",
        )
        self._refresh_buttons()

    def manual_jog(self, axis, direction):
        if self.step_name != "manual_alignment" or self._motion_active:
            return False
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the current jog to complete before sending another.", "red")
            return False
        axis = str(axis).upper()
        delta = int(direction) * self._step_size()
        if axis == "Z":
            target_z = self._current_z() + delta
            if target_z > self.approach_z:
                self._set_status(
                    "Z jog blocked.",
                    f"Guardrail blocked Z={target_z}; guarded approach limit is Z={self.approach_z}.",
                    "red",
                )
                return False
        method = getattr(self.controller, f"set_relative_{axis}", None)
        if not callable(method):
            self._set_status("Jog unavailable.", f"Controller does not support relative {axis} jogs.", "red")
            return False
        result = method(delta, manual=True)
        if result is False:
            self._set_status("Jog blocked.", f"The controller rejected the {axis} jog.", "red")
            return False
        self._set_status("Manual alignment.", f"Queued {axis} jog of {delta} steps.")
        return True

    def increase_step_size(self):
        method = getattr(self.machine_model, "increase_step_size", None)
        if callable(method):
            method()
        self._refresh_step_size_label()

    def decrease_step_size(self):
        method = getattr(self.machine_model, "decrease_step_size", None)
        if callable(method):
            method()
        self._refresh_step_size_label()

    def continue_manual_alignment(self):
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the current jog to complete before continuing.", "red")
            return
        self.queue_guarded_approach()

    def queue_guarded_approach(self):
        if not self._commands_idle():
            self._set_status("Commands still running.", "Wait for the current command to finish before descending.", "red")
            return
        self.step_name = "guarded_approach"
        self.primary_button.setText("Moving To Guarded Height...")
        self._set_status(
            "Moving to guarded approach height.",
            f"Descending only to Z={self.approach_z}, never to final camera Z={int(self.camera_location['Z'])}.",
        )
        self._set_motion_active(True)
        if self._current_z() == self.approach_z:
            self._after_guarded_approach()
            return
        mover = getattr(self.controller, "set_absolute_Z", None)
        result = mover(self.approach_z, manual=True, handler=self._after_guarded_approach) if callable(mover) else False
        if result is False:
            self.fail_step("Failed to queue guarded Z approach.")

    def _after_guarded_approach(self):
        self.step_name = "approach_complete"
        self._cleanup_recommended = True
        self._set_motion_active(False)
        self.accept()

    def pause_machine(self):
        method = getattr(self.controller, "pause_machine", None)
        if callable(method):
            method()

    def fail_step(self, message):
        self.step_name = "failed"
        self.primary_button.setText("Failed")
        self._set_motion_active(False)
        self._set_status("Guided optics setup failed.", str(message), "red")

    def should_prompt_cleanup(self):
        return bool(self._cleanup_recommended)

    def _cleanup_signal_connections(self):
        self._disconnect_home_signal()
        self._disconnect_step_size_signal()

    def done(self, result):
        self._cleanup_signal_connections()
        super().done(result)

    def reject(self):
        if self._motion_active:
            self._set_status("Motion in progress.", "Pause the machine if needed. Cancel is available between steps.", "red")
            return
        super().reject()

    def closeEvent(self, event):
        self._cleanup_signal_connections()
        super().closeEvent(event)


class PressurePlotBox(QtWidgets.QGroupBox):
    """
    A widget to display the pressure readings and target
    """
    toggle_regulation_requested = QtCore.Signal()
    # update_target_pressure_input = QtCore.Signal(float)
    # update_pulse_width_input = QtCore.Signal(int)
    popup_message_signal = QtCore.Signal(str,str)
    PRINT_PROFILE_PRESSURE_TOLERANCE = 0.005
    PRESSURE_RENDER_INTERVAL_MS = 100

    def __init__(self, main_window, model,controller):
        super().__init__('PRESSURE')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller
        self._pressure_spinbox_focus_targets = {}
        self._pressure_spinboxes = []
        self._active_spinbox_highlight = None
        self._calibration_launch_token_counter = 0
        self._print_profile_apply_pending = False
        self._print_profile_apply_token = None
        self._droplet_imager_dialog = None
        self._droplet_imager_dialog_state = "inactive"
        self._droplet_imager_profile_lease = None
        self._droplet_imager_result_dialog = None
        self._droplet_imager_launch_pending = False
        self._droplet_imager_launch_token = None
        self._refuel_camera_dialog = None
        self._refuel_camera_launch_pending = False
        self._refuel_camera_launch_token = None
        self._manual_refuel_check_dialog = None
        self._manual_refuel_check_launch_pending = False
        self._manual_refuel_check_launch_token = None
        self._manual_refuel_check_after_imager_pending = False
        self._manual_refuel_check_after_imager_token = None
        self._calibration_profile_leases = {}
        self._simulation_calibration_generate_callback = None
        self._simulation_calibration_availability_callback = None
        self._simulation_manual_refuel_outcome_callback = None
        self._simulation_manual_refuel_deferred_callback = None
        self._simulation_manual_refuel_availability_callback = None
        self._pressure_render_timer = QTimer(self)
        self._pressure_render_timer.setSingleShot(True)
        self._pressure_render_timer.setInterval(self.PRESSURE_RENDER_INTERVAL_MS)
        self._pressure_render_timer.timeout.connect(lambda: self.update_pressure())
        self._pressure_render_suspended = False

        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True


        self.init_ui()
        self.model.machine_model.machine_state_updated.connect(self.update_regulation_button_state)
        self.model.machine_model.regulation_state_changed.connect(self.update_regulation_button)
        self.model.machine_model.printing_parameters_updated.connect(self.update_printing_controls)
        self.model.machine_model.machine_state_updated.connect(
            lambda *_args: self._refresh_droplet_imager_button_state()
        )
        for signal_name in ("motor_state_changed", "home_status_signal"):
            signal = getattr(self.model.machine_model, signal_name, None)
            if signal is not None:
                signal.connect(lambda *_args: self._refresh_droplet_imager_button_state())
        experiment_loaded_signal = getattr(self.model, "experiment_loaded", None)
        if experiment_loaded_signal is not None:
            experiment_loaded_signal.connect(self._refresh_droplet_imager_button_state)
        transport_fault_signal = getattr(self.controller, "transport_fault_ui_signal", None)
        if transport_fault_signal is not None:
            transport_fault_signal.connect(self.handle_transport_fault_ui)
        workflow_interrupted_signal = getattr(
            self.controller,
            "machine_workflow_interrupted_signal",
            None,
        )
        if workflow_interrupted_signal is not None:
            workflow_interrupted_signal.connect(
                self.handle_machine_workflow_interrupted
            )
        self.toggle_regulation_requested.connect(self.controller.toggle_regulation)
        # self.update_target_pressure_input.connect(self.controller.set_absolute_pressure)
        # self.update_pulse_width_input.connect(self.controller.set_pulse_width)

        self.update_regulation_button_state(self.model.machine_model.is_connected())
        self.popup_message_signal.connect(self.main_window.popup_message)
        self.update_printing_controls()
        self._refresh_droplet_imager_button_state()

    @staticmethod
    def _spinbox_is_being_edited(spinbox):
        """Return True while a spinbox has keyboard focus for an in-progress edit."""
        line_edit = spinbox.lineEdit() if hasattr(spinbox, "lineEdit") else None
        return spinbox.hasFocus() or (line_edit is not None and line_edit.hasFocus())

    @staticmethod
    def _finish_spinbox_edit(spinbox):
        """End active editing so global keyboard shortcuts become active again."""
        spinbox.clearFocus()

    def _configure_editable_spinbox(self, spinbox, handler):
        """Configure a pressure control spinbox for guarded edits."""
        spinbox.setKeyboardTracking(False)
        spinbox.setFocusPolicy(QtCore.Qt.StrongFocus)
        spinbox.editingFinished.connect(handler)
        spinbox.installEventFilter(self)
        self._pressure_spinbox_focus_targets[spinbox] = spinbox
        self._pressure_spinboxes.append(spinbox)

        line_edit = spinbox.lineEdit() if hasattr(spinbox, "lineEdit") else None
        if line_edit is not None:
            line_edit.installEventFilter(self)
            self._pressure_spinbox_focus_targets[line_edit] = spinbox

    def _refresh_spinbox_edit_highlight(self):
        """Show a thin focus frame only around the actively edited spinbox."""
        active_spinbox = next(
            (spinbox for spinbox in self._pressure_spinboxes if self._spinbox_is_being_edited(spinbox)),
            None,
        )

        if active_spinbox is None:
            self._active_spinbox_highlight = None
            self.edit_focus_frame.hide()
            return

        self._active_spinbox_highlight = active_spinbox
        self.edit_focus_frame.setWidget(active_spinbox)
        self.edit_focus_frame.show()
        self.edit_focus_frame.raise_()

    def eventFilter(self, watched, event):
        spinbox = self._pressure_spinbox_focus_targets.get(watched)
        if spinbox is not None and event.type() in (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut):
            QTimer.singleShot(0, self._refresh_spinbox_edit_highlight)
        return super().eventFilter(watched, event)

    @staticmethod
    def _format_print_profile_tooltip(profile):
        try:
            print_pressure = float(profile["print_pressure"])
            refuel_pressure = float(profile["refuel_pressure"])
            print_pw = int(profile["print_pulse_width"])
            refuel_pw = int(profile["refuel_pulse_width"])
        except (KeyError, TypeError, ValueError):
            return "Invalid print profile"
        return (
            f"Print pressure: {print_pressure:.2f} psi\n"
            f"Refuel pressure: {refuel_pressure:.2f} psi\n"
            f"Print PW: {print_pw} us\n"
            f"Refuel PW: {refuel_pw} us"
        )

    def _init_print_profile_row(self, row):
        self.print_profile_label = QtWidgets.QLabel("Print Profile")
        self.print_profile_combo = QtWidgets.QComboBox()
        self.print_profile_combo.setFocusPolicy(QtCore.Qt.NoFocus)
        self.print_profile_apply_button = QtWidgets.QPushButton("Loaded")
        self.print_profile_apply_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.print_profile_apply_button.clicked.connect(self.handle_print_profile_apply)

        profiles = list(getattr(self.model, "print_profiles", []) or [])
        for profile in profiles:
            profile_data = dict(profile)
            self.print_profile_combo.addItem(str(profile_data.get("name", profile_data.get("id", "Profile"))), profile_data)
            index = self.print_profile_combo.count() - 1
            self.print_profile_combo.setItemData(
                index,
                self._format_print_profile_tooltip(profile_data),
                QtCore.Qt.ToolTipRole,
            )
        try:
            self.print_profile_combo.view().setMouseTracking(True)
        except Exception:
            pass
        self.print_profile_combo.currentIndexChanged.connect(self.handle_print_profile_selection_change)

        self.layout.addWidget(self.print_profile_label, row, 0)
        self.layout.addWidget(self.print_profile_combo, row, 1, 1, 2)
        self.layout.addWidget(self.print_profile_apply_button, row, 3)

        if not profiles:
            self.print_profile_combo.setEnabled(False)
            self._set_print_profile_button("No Profiles", enabled=False, color="#777777")
        else:
            self._refresh_print_profile_combo_tooltip()
            self.update_print_profile_button_state()

    def _get_selected_print_profile(self):
        combo = getattr(self, "print_profile_combo", None)
        if combo is None or combo.count() == 0:
            return None
        profile = combo.currentData()
        return dict(profile) if isinstance(profile, dict) else None

    def _refresh_print_profile_combo_tooltip(self):
        combo = getattr(self, "print_profile_combo", None)
        if combo is None:
            return
        tooltip = combo.itemData(combo.currentIndex(), QtCore.Qt.ToolTipRole)
        combo.setToolTip(str(tooltip or ""))

    def _current_print_profile_values(self):
        machine_model = self.model.machine_model
        print_pressure = (
            self.target_print_pressure_spinbox.value()
            if hasattr(self, "target_print_pressure_spinbox")
            else machine_model.get_target_print_pressure()
        )
        refuel_pressure = (
            self.target_refuel_pressure_spinbox.value()
            if hasattr(self, "target_refuel_pressure_spinbox")
            else machine_model.get_target_refuel_pressure()
        )
        print_pulse_width = (
            self.print_pulse_width_spinbox.value()
            if hasattr(self, "print_pulse_width_spinbox")
            else getattr(
                machine_model,
                "get_print_pulse_width",
                lambda: getattr(machine_model, "print_pulse_width", 0),
            )()
        )
        refuel_pulse_width = (
            self.refuel_pulse_width_spinbox.value()
            if hasattr(self, "refuel_pulse_width_spinbox")
            else getattr(
                machine_model,
                "get_refuel_pulse_width",
                lambda: getattr(machine_model, "refuel_pulse_width", 0),
            )()
        )
        return {
            "print_pressure": float(print_pressure),
            "refuel_pressure": float(refuel_pressure),
            "print_pulse_width": int(print_pulse_width),
            "refuel_pulse_width": int(refuel_pulse_width),
        }

    def _selected_print_profile_is_loaded(self, profile):
        if profile is None:
            return False
        try:
            current = self._current_print_profile_values()
            return (
                abs(current["print_pressure"] - float(profile["print_pressure"]))
                <= self.PRINT_PROFILE_PRESSURE_TOLERANCE
                and abs(current["refuel_pressure"] - float(profile["refuel_pressure"]))
                <= self.PRINT_PROFILE_PRESSURE_TOLERANCE
                and current["print_pulse_width"] == int(profile["print_pulse_width"])
                and current["refuel_pulse_width"] == int(profile["refuel_pulse_width"])
            )
        except (KeyError, TypeError, ValueError):
            return False

    def _machine_is_connected(self):
        machine_model = getattr(self.model, "machine_model", None)
        is_connected = getattr(machine_model, "is_connected", None)
        if callable(is_connected):
            try:
                return bool(is_connected())
            except Exception:
                return False
        return bool(getattr(machine_model, "machine_connected", False))

    def _motors_are_enabled_for_droplet_imager(self):
        machine_model = getattr(self.model, "machine_model", None)
        getter = getattr(machine_model, "motors_are_enabled", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(getattr(machine_model, "motors_enabled", True))

    def _motors_are_homed_for_droplet_imager(self):
        machine_model = getattr(self.model, "machine_model", None)
        getter = getattr(machine_model, "motors_are_homed", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(getattr(machine_model, "motors_homed", True))

    def _xy_motion_recovery_state(self):
        getter = getattr(self.controller, "get_xy_motion_recovery_state", None)
        if not callable(getter):
            return "idle"
        try:
            return str(getter() or "idle")
        except Exception:
            return "idle"

    def _droplet_imager_machine_blocker(self):
        if not self._machine_is_connected():
            return (
                "Machine Not Connected",
                "Connect to the machine before starting printer-head calibration.",
            )
        recovery_state = self._xy_motion_recovery_state()
        if recovery_state in {"clear_required", "clear_pending"}:
            return (
                "Motion Recovery Required",
                "Gantry motion stopped. Use Clear Queue, wait for confirmation, then run a full Home.",
            )
        if recovery_state in {"home_required", "home_in_progress"}:
            return (
                "Homing Required",
                "A full Home must complete before printer-head calibration can continue.",
            )
        if not self._motors_are_enabled_for_droplet_imager():
            return (
                "Motors Not Enabled",
                "Enable the motors before starting printer-head calibration.",
            )
        if not self._motors_are_homed_for_droplet_imager():
            return (
                "Homing Required",
                "Home the machine before starting printer-head calibration.",
            )
        return None

    def _set_print_profile_button(self, text, *, enabled, color):
        button = getattr(self, "print_profile_apply_button", None)
        if button is None:
            return
        button.setText(text)
        button.setEnabled(enabled)
        button.setProperty("profile_state", text.lower())
        button.setStyleSheet(f"background-color: {color}; color: white;")

    def update_print_profile_button_state(self):
        if self.legacy_mode or not hasattr(self, "print_profile_apply_button"):
            return
        profile = self._get_selected_print_profile()
        if profile is None:
            self._set_print_profile_button("No Profiles", enabled=False, color="#777777")
            return

        if self._selected_print_profile_is_loaded(profile):
            self._set_print_profile_apply_pending(False)
            self._set_print_profile_button("Loaded", enabled=False, color="#777777")
        elif not self._machine_is_connected():
            self._set_print_profile_apply_pending(False)
            self._set_print_profile_button("Apply", enabled=False, color="#777777")
        elif self._print_profile_apply_pending:
            self._set_print_profile_button("Applying...", enabled=False, color=self.color_dict["light_blue"])
        else:
            self._set_print_profile_button("Apply", enabled=True, color=self.color_dict["light_blue"])

    def handle_print_profile_selection_change(self, _index=None):
        self._set_print_profile_apply_pending(False)
        self._refresh_print_profile_combo_tooltip()
        self.update_print_profile_button_state()

    def handle_print_profile_apply(self):
        profile = self._get_selected_print_profile()
        if profile is None:
            return
        if not self._machine_is_connected():
            self._set_print_profile_apply_pending(False)
            self.update_print_profile_button_state()
            return
        apply_token = self._set_print_profile_apply_pending(True)
        self.update_print_profile_button_state()
        result = self.controller.apply_print_profile(
            profile,
            callback=lambda *args, **kwargs: self._handle_print_profile_apply_complete(
                apply_token,
                *args,
                **kwargs,
            ),
        )
        if result is False:
            self._set_print_profile_apply_pending(False)
            self.update_print_profile_button_state()

    def _handle_print_profile_apply_complete(self, apply_token=None, *args, **kwargs):
        QTimer.singleShot(
            0,
            lambda: self._finish_print_profile_apply(apply_token),
        )

    def _finish_print_profile_apply(self, apply_token=None):
        if (
            apply_token is not None
            and apply_token != getattr(self, "_print_profile_apply_token", None)
        ):
            return
        self._set_print_profile_apply_pending(False)
        self.update_print_profile_button_state()

    def _mark_print_profile_settings_changed(self):
        if self.legacy_mode or not hasattr(self, "print_profile_apply_button"):
            return
        self._set_print_profile_apply_pending(False)
        self.update_print_profile_button_state()

    def init_ui(self):
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.layout = QtWidgets.QGridLayout(self)
        self.edit_focus_frame = QtWidgets.QFocusFrame(self)
        self.edit_focus_frame.setFocusPolicy(QtCore.Qt.NoFocus)
        self.edit_focus_frame.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.edit_focus_frame.setStyleSheet(
            "QFocusFrame {"
            f" border: 1px solid {self.color_dict.get('light_blue', '#3b82f6')};"
            " border-radius: 2px;"
            " background: transparent;"
            "}"
        )
        self.edit_focus_frame.hide()

        row_offset = 0
        if not self.legacy_mode:
            self._init_print_profile_row(0)
            row_offset = 1

        self.current_print_pressure_label = QtWidgets.QLabel("Print Pressure:")  # Create a new QLabel for the current pressure label
        self.current_print_pressure_value = QtWidgets.QLabel()  # Create a new QLabel for the current pressure value
        self.target_print_pressure_label = QtWidgets.QLabel("Target Print:")  # Create a new QLabel for the target pressure label
        self.target_print_pressure_spinbox = QtWidgets.QDoubleSpinBox()  # Create a new QDoubleSpinBox for the target pressure value
        self.target_print_pressure_spinbox.setDecimals(2)  # Set the number of decimal places to 3
        self.target_print_pressure_spinbox.setSingleStep(0.1)  # Set the step size to 0.001
        self.target_print_pressure_spinbox.setRange(0, 5)  # Set the range of the spinbox to 0-10
        self._configure_editable_spinbox(
            self.target_print_pressure_spinbox,
            self.handle_target_print_pressure_change,
        )

        self.layout.addWidget(self.current_print_pressure_label, row_offset + 0, 0)  # Add the QLabel to the layout at position (0, 0)
        self.layout.addWidget(self.current_print_pressure_value, row_offset + 0, 1)  # Add the QLabel to the layout at position (0, 1)
        self.layout.addWidget(self.target_print_pressure_label, row_offset + 0, 2)  # Add the QLabel to the layout at position (1, 0)
        self.layout.addWidget(self.target_print_pressure_spinbox, row_offset + 0, 3)  # Add the QDoubleSpinBox to the layout at position (1, 1)
        self.print_frequency_label = QtWidgets.QLabel("Print Frequency (Hz):")
        self.print_frequency_spinbox = QtWidgets.QSpinBox()
        self.print_frequency_spinbox.setRange(1, 100)
        self.print_frequency_spinbox.setSingleStep(1)
        self._configure_editable_spinbox(
            self.print_frequency_spinbox,
            self.handle_print_frequency_change,
        )

        if not self.legacy_mode:
            self.current_refuel_pressure_label = QtWidgets.QLabel("Refuel Pressure:")  # Create a new QLabel for the current pressure label
            self.current_refuel_pressure_value = QtWidgets.QLabel()  # Create a new QLabel for the current pressure value
            self.target_refuel_pressure_label = QtWidgets.QLabel("Target Refuel:")  # Create a new QLabel for the target pressure label
            self.target_refuel_pressure_spinbox = QtWidgets.QDoubleSpinBox()  # Create a new QDoubleSpinBox for the target pressure value
            self.target_refuel_pressure_spinbox.setDecimals(2)  # Set the number of decimal places to 3
            self.target_refuel_pressure_spinbox.setSingleStep(0.1)  # Set the step size to 0.001
            self.target_refuel_pressure_spinbox.setRange(0, 5)  # Set the range of the spinbox to 0-10
            self._configure_editable_spinbox(
                self.target_refuel_pressure_spinbox,
                self.handle_target_refuel_pressure_change,
            )

            self.layout.addWidget(self.current_refuel_pressure_label, row_offset + 1, 0)  # Add the QLabel to the layout at position (0, 0)
            self.layout.addWidget(self.current_refuel_pressure_value, row_offset + 1, 1)  # Add the QLabel to the layout at position (0, 1)
            self.layout.addWidget(self.target_refuel_pressure_label, row_offset + 1, 2)  # Add the QLabel to the layout at position (1, 0)
            self.layout.addWidget(self.target_refuel_pressure_spinbox, row_offset + 1, 3)  # Add the QDoubleSpinBox to the layout at position (1, 1)


        self.pressure_regulation_button = QtWidgets.QPushButton("Regulate Pressure")
        self.pressure_regulation_button.setFocusPolicy(QtCore.Qt.NoFocus)
        # self.pressure_regulation_button.setCheckable(True)
        self.pressure_regulation_button.clicked.connect(self.request_toggle_regulation)
        self.layout.addWidget(self.pressure_regulation_button, row_offset + 2, 0, 1, 4)  # Add the button to the layout at position (2, 0) and make it span 2 columns
        self.update_regulation_button(self.model.machine_model.regulating_print_pressure)

        self.chart = QtCharts.QChart()
        self.chart.setTheme(QtCharts.QChart.ChartThemeDark)
        self.chart.setBackgroundBrush(QtGui.QBrush(self.color_dict['darker_gray']))  # Set the background color to grey
        self.chart_view = QtCharts.QChartView(self.chart)
        
        self.print_series = QtCharts.QLineSeries()
        self.chart.addSeries(self.print_series)

        if not self.legacy_mode:
            self.refuel_series = QtCharts.QLineSeries()
            self.chart.addSeries(self.refuel_series)

        self.target_print_pressure_series = QtCharts.QLineSeries()  # Create a new line series for the target pressure
        self.chart.addSeries(self.target_print_pressure_series)

        if not self.legacy_mode:
                self.target_refuel_pressure_series = QtCharts.QLineSeries()  # Create a new line series for the target pressure
                self.chart.addSeries(self.target_refuel_pressure_series)

        self.axisX = QtCharts.QValueAxis()
        self.axisX.setTickCount(3)
        self.axisX.setRange(0, len(self.model.machine_model.get_print_pressure_readings()))
        self.axisY = QtCharts.QValueAxis()
        self.axisY.setTitleText("Pressure (psi)")

        self.chart.addAxis(self.axisX, QtCore.Qt.AlignBottom)
        self.chart.addAxis(self.axisY, QtCore.Qt.AlignLeft)

        self.print_series.attachAxis(self.axisX)
        self.print_series.attachAxis(self.axisY)

        if not self.legacy_mode:
            self.refuel_series.attachAxis(self.axisX)
            self.refuel_series.attachAxis(self.axisY)

        self.target_print_pressure_series.attachAxis(self.axisX)
        self.target_print_pressure_series.attachAxis(self.axisY)

        if not self.legacy_mode:
            self.target_refuel_pressure_series.attachAxis(self.axisX)
            self.target_refuel_pressure_series.attachAxis(self.axisY)

        self.pressure_plot_style = apply_pressure_plot_style(
            self.chart,
            (self.axisX, self.axisY),
            colors=self.color_dict,
            print_series=self.print_series,
            refuel_series=(self.refuel_series if not self.legacy_mode else None),
            target_print_series=self.target_print_pressure_series,
            target_refuel_series=(
                self.target_refuel_pressure_series if not self.legacy_mode else None
            ),
        )
        self.chart_view.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.chart_view.setFocusPolicy(QtCore.Qt.NoFocus)
        self.layout.addWidget(self.chart_view, row_offset + 3, 0,1,4)

        self.calibrate_pressure_button = QtWidgets.QPushButton("Calibrate Printer head")
        self.calibrate_pressure_button.clicked.connect(self.calibrate_pressure)
        self.layout.addWidget(self.calibrate_pressure_button, row_offset + 4, 0, 1, 2)

        if not self.legacy_mode:
            self.refuel_camera_button = QtWidgets.QPushButton("Refuel Camera")
            self.refuel_camera_button.clicked.connect(self.refuel_camera)
            self.layout.addWidget(self.refuel_camera_button, row_offset + 5, 0, 1, 2)

        self.print_pulse_width_label = QtWidgets.QLabel("Print Pulse Width:")
        self.print_pulse_width_spinbox = QtWidgets.QSpinBox()
        self.print_pulse_width_spinbox.setRange(0, 10000)
        self.print_pulse_width_spinbox.setSingleStep(50)
        self.print_pulse_width_spinbox.setValue(3000)
        self._configure_editable_spinbox(
            self.print_pulse_width_spinbox,
            self.handle_print_pulse_width_change,
        )
        self.layout.addWidget(self.print_pulse_width_label,row_offset + 4,2,1,1)
        self.layout.addWidget(self.print_pulse_width_spinbox,row_offset + 4,3,1,1)


        if not self.legacy_mode:
            self.refuel_pulse_width_label = QtWidgets.QLabel("Refuel Pulse Width:")
            self.refuel_pulse_width_spinbox = QtWidgets.QSpinBox()
            self.refuel_pulse_width_spinbox.setRange(0, 10000)
            self.refuel_pulse_width_spinbox.setSingleStep(50)
            self.refuel_pulse_width_spinbox.setValue(3000)
            self._configure_editable_spinbox(
                self.refuel_pulse_width_spinbox,
                self.handle_refuel_pulse_width_change,
            )
            self.layout.addWidget(self.refuel_pulse_width_label,row_offset + 5,2,1,1)
            self.layout.addWidget(self.refuel_pulse_width_spinbox,row_offset + 5,3,1,1)

        frequency_row = row_offset + (5 if self.legacy_mode else 6)
        self.layout.addWidget(self.print_frequency_label, frequency_row, 2, 1, 1)
        self.layout.addWidget(self.print_frequency_spinbox, frequency_row, 3, 1, 1)


        self.model.machine_model.pressure_updated.connect(
            self._request_pressure_render
        )

    def handle_target_print_pressure_change(self):
        """Handle changes to the target pressure value."""
        value = self.target_print_pressure_spinbox.value()
        self.controller.set_absolute_print_pressure(value,manual=True)
        self._finish_spinbox_edit(self.target_print_pressure_spinbox)
        self._mark_print_profile_settings_changed()

    def handle_target_refuel_pressure_change(self):
        """Handle changes to the target pressure value."""
        value = self.target_refuel_pressure_spinbox.value()
        self.controller.set_absolute_refuel_pressure(value,manual=True)
        self._finish_spinbox_edit(self.target_refuel_pressure_spinbox)
        self._mark_print_profile_settings_changed()

    def handle_print_pulse_width_change(self):
        """Handle changes to the pulse width value."""
        value = self.print_pulse_width_spinbox.value()
        self.controller.set_print_pulse_width(value,manual=True)
        self._finish_spinbox_edit(self.print_pulse_width_spinbox)
        self._mark_print_profile_settings_changed()

    def handle_print_frequency_change(self):
        """Handle changes to the print pacing value."""
        value = self.print_frequency_spinbox.value()
        self.controller.set_dispense_frequency_hz(value, manual=True)
        self._finish_spinbox_edit(self.print_frequency_spinbox)
    
    def handle_refuel_pulse_width_change(self):
        """Handle changes to the pulse width value."""
        value = self.refuel_pulse_width_spinbox.value()
        self.controller.set_refuel_pulse_width(value,manual=True)
        self._finish_spinbox_edit(self.refuel_pulse_width_spinbox)
        self._mark_print_profile_settings_changed()

    def update_printing_controls(self):
        """Refresh editable print settings from the machine model."""
        machine_model = self.model.machine_model

        if not self._spinbox_is_being_edited(self.target_print_pressure_spinbox):
            self.target_print_pressure_spinbox.blockSignals(True)
            self.target_print_pressure_spinbox.setValue(machine_model.get_target_print_pressure())
            self.target_print_pressure_spinbox.blockSignals(False)

        if not self._spinbox_is_being_edited(self.print_pulse_width_spinbox):
            self.print_pulse_width_spinbox.blockSignals(True)
            self.print_pulse_width_spinbox.setValue(machine_model.print_pulse_width)
            self.print_pulse_width_spinbox.blockSignals(False)

        if not self._spinbox_is_being_edited(self.print_frequency_spinbox):
            self.print_frequency_spinbox.blockSignals(True)
            self.print_frequency_spinbox.setValue(machine_model.get_dispense_frequency_hz())
            self.print_frequency_spinbox.blockSignals(False)

        if not self.legacy_mode:
            if not self._spinbox_is_being_edited(self.target_refuel_pressure_spinbox):
                self.target_refuel_pressure_spinbox.blockSignals(True)
                self.target_refuel_pressure_spinbox.setValue(machine_model.get_target_refuel_pressure())
                self.target_refuel_pressure_spinbox.blockSignals(False)

            if not self._spinbox_is_being_edited(self.refuel_pulse_width_spinbox):
                self.refuel_pulse_width_spinbox.blockSignals(True)
                self.refuel_pulse_width_spinbox.setValue(machine_model.refuel_pulse_width)
                self.refuel_pulse_width_spinbox.blockSignals(False)

        self.update_print_profile_button_state()

    def _request_pressure_render(self):
        """Coalesce frequent pressure updates into a bounded trailing render."""
        if self._pressure_render_suspended:
            return
        if not self._pressure_render_timer.isActive():
            self._pressure_render_timer.start()

    def set_pressure_render_suspended(self, suspended: bool):
        """Transfer pressure-chart rendering without interrupting model sampling."""
        suspended = bool(suspended)
        if suspended == self._pressure_render_suspended:
            return
        self._pressure_render_suspended = suspended
        if suspended:
            self._pressure_render_timer.stop()
            return
        self.update_pressure()

    def update_pressure(self):
        """Immediately render the latest pressure values and labels."""
        print_log = self.model.machine_model.get_print_pressure_readings()
        if not self.legacy_mode:
            refuel_log = self.model.machine_model.get_refuel_pressure_readings()

        comp_log = list(print_log).copy()
        if not self.legacy_mode:
            comp_log.extend(refuel_log)

        self.print_series.replace(
            [
                QtCore.QPointF(index, float(pressure))
                for index, pressure in enumerate(print_log)
            ]
        )

        if not self.legacy_mode:
            self.refuel_series.replace(
                [
                    QtCore.QPointF(index, float(pressure))
                    for index, pressure in enumerate(refuel_log)
                ]
            )

        target_print_pressure = self.model.machine_model.get_target_print_pressure()
        self.target_print_pressure_series.replace(
            [
                QtCore.QPointF(0, float(target_print_pressure)),
                QtCore.QPointF(
                    max(0, len(print_log) - 1),
                    float(target_print_pressure),
                ),
            ]
        )

        target_pressures = [target_print_pressure]
        if not self.legacy_mode:
            target_refuel_pressure = self.model.machine_model.get_target_refuel_pressure()
            self.target_refuel_pressure_series.replace(
                [
                    QtCore.QPointF(0, float(target_refuel_pressure)),
                    QtCore.QPointF(
                        max(0, len(refuel_log) - 1),
                        float(target_refuel_pressure),
                    ),
                ]
            )
            target_pressures.append(target_refuel_pressure)

        min_pressure = min([*comp_log, *target_pressures]) - 0.5
        max_pressure = max([*comp_log, *target_pressures]) + 0.5
        self.axisY.setRange(min_pressure, max_pressure)

        self.current_print_pressure_value.setText(f"{print_log[-1]:.3f}")
        if not self.legacy_mode:
            self.current_refuel_pressure_value.setText(f"{refuel_log[-1]:.3f}")

    def closeEvent(self, event):
        self._pressure_render_timer.stop()
        super().closeEvent(event)

    def request_toggle_regulation(self):
        """Emit a signal to request toggling the motors."""
        if self.model.machine_model.motors_are_enabled():
            self.toggle_regulation_requested.emit()
        else:
            self.popup_message_signal.emit("Motors Not Enabled","Please enable and home the motors before regulating pressure")

    def update_regulation_button_state(self,machine_connected):
        self.pressure_regulation_button.setEnabled(machine_connected)
        self.update_print_profile_button_state()

    def update_regulation_button(self, regulating_pressure):
        """Update the motor button text and color based on the motor state."""
        if regulating_pressure:
            self.pressure_regulation_button.setText("Deregulate Pressure")
            self.pressure_regulation_button.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
        else:
            self.pressure_regulation_button.setText("Regulate Pressure")
            self.pressure_regulation_button.setStyleSheet(f"background-color: {self.color_dict['light_blue']}; color: white;")

    def _next_calibration_launch_token(self):
        self._calibration_launch_token_counter = int(
            getattr(self, "_calibration_launch_token_counter", 0)
        ) + 1
        return self._calibration_launch_token_counter

    def _set_pending_action(self, pending_attr, token_attr, pending):
        pending = bool(pending)
        if pending:
            current_token = getattr(self, token_attr, None)
            if getattr(self, pending_attr, False) and current_token is not None:
                return current_token
            token = self._next_calibration_launch_token()
            setattr(self, pending_attr, True)
            setattr(self, token_attr, token)
            return token
        setattr(self, pending_attr, False)
        setattr(self, token_attr, None)
        return None

    def _set_print_profile_apply_pending(self, pending):
        return self._set_pending_action(
            "_print_profile_apply_pending",
            "_print_profile_apply_token",
            pending,
        )

    def _set_manual_refuel_check_after_imager_pending(self, pending):
        return self._set_pending_action(
            "_manual_refuel_check_after_imager_pending",
            "_manual_refuel_check_after_imager_token",
            pending,
        )

    def _pending_action_token_is_current(self, token_attr, token):
        return token is not None and token == getattr(self, token_attr, None)

    def _droplet_imager_session_is_active(self):
        return bool(
            getattr(self, "_droplet_imager_dialog_state", "inactive")
            in {"opening", "active", "closing"}
            or getattr(self, "_droplet_imager_result_dialog", None) is not None
        )

    @QtCore.Slot(object)
    def handle_machine_workflow_interrupted(self, report=None):
        """Cancel pre-launch UI actions whose command callbacks can no longer run."""
        payload = dict(report) if isinstance(report, Mapping) else {}
        canceled_pending_action = False

        if (
            getattr(self, "_droplet_imager_launch_pending", False)
            and not self._droplet_imager_session_is_active()
        ):
            self._set_droplet_imager_launch_pending(False)
            canceled_pending_action = True
        if (
            getattr(self, "_refuel_camera_launch_pending", False)
            and getattr(self, "_refuel_camera_dialog", None) is None
        ):
            self._set_refuel_camera_launch_pending(False)
            canceled_pending_action = True
        if (
            getattr(self, "_manual_refuel_check_launch_pending", False)
            and getattr(self, "_manual_refuel_check_dialog", None) is None
        ):
            self._set_manual_refuel_check_launch_pending(False)
            canceled_pending_action = True
        if getattr(self, "_manual_refuel_check_after_imager_pending", False):
            self._set_manual_refuel_check_after_imager_pending(False)
            canceled_pending_action = True
        if getattr(self, "_print_profile_apply_pending", False):
            self._set_print_profile_apply_pending(False)
            canceled_pending_action = True

        self._refresh_droplet_imager_button_state()
        self._refresh_refuel_camera_button_state()
        self.update_print_profile_button_state()

        if canceled_pending_action and bool(payload.get("notify_user", False)):
            reason = str(payload.get("reason") or "machine workflow interruption")
            if reason == "queue_clear_requested":
                detail = "the Clear Queue request"
            elif reason == "mcu_reset_requested":
                detail = "the MCU reset request"
            else:
                detail = "a machine workflow interruption"
            self.popup_message_signal.emit(
                "Calibration Action Canceled",
                f"The pending calibration or camera action was canceled by {detail}. "
                "Start it again after the machine is ready.",
            )

    @QtCore.Slot(object)
    def handle_transport_fault_ui(self, report=None):
        """Release UI actions that were waiting for command-completion callbacks."""
        payload = dict(report) if isinstance(report, Mapping) else {}
        payload.setdefault("reason", "transport_fault")
        payload["notify_user"] = False
        self.handle_machine_workflow_interrupted(payload)

    def _droplet_imager_launch_is_active(self):
        return bool(
            getattr(self, "_droplet_imager_launch_pending", False)
            or getattr(self, "_droplet_imager_dialog_state", "inactive")
            in {"opening", "active", "closing", "shutdown"}
            or getattr(self, "_droplet_imager_result_dialog", None) is not None
        )

    def _historical_experiment_is_read_only(self):
        getter = getattr(self.model, "is_read_only_experiment_view_active", None)
        return bool(callable(getter) and getter())

    @staticmethod
    def _historical_calibration_unavailable_message():
        return (
            "Historical experiments are analysis-only. Return to a live experiment "
            "to run printer-head diagnostics."
        )

    def _refresh_droplet_imager_button_state(self):
        button = getattr(self, "calibrate_pressure_button", None)
        if button is None:
            return
        if self._historical_experiment_is_read_only():
            button.setEnabled(False)
            button.setToolTip(self._historical_calibration_unavailable_message())
            return
        if not self.legacy_mode:
            simulation_mode = bool(
                getattr(
                    getattr(self.main_window, "runtime_context", None),
                    "is_simulation",
                    False,
                )
            )
            if simulation_mode:
                bound = bool(
                    callable(self._simulation_calibration_generate_callback)
                    and callable(self._simulation_calibration_availability_callback)
                )
                button.setEnabled(bound and not self._droplet_imager_launch_is_active())
                button.setToolTip(
                    "Open the camera-free synthetic calibration workflow."
                    if bound
                    else "Waiting for the simulator calibration workflow to initialize."
                )
            else:
                blocker = self._droplet_imager_machine_blocker()
                launch_active = self._droplet_imager_launch_is_active()
                button.setEnabled(blocker is None and not launch_active)
                if blocker is not None:
                    button.setToolTip(blocker[1])
                elif launch_active:
                    button.setToolTip("The droplet imager is already opening or open.")
                else:
                    button.setToolTip("")

    def bind_simulation_workflows(
        self,
        *,
        calibration_generate_callback,
        calibration_availability_callback,
        manual_refuel_outcome_callback,
        manual_refuel_deferred_callback,
        manual_refuel_availability_callback,
    ):
        """Bind normal application dialogs to simulation-owned providers."""

        if getattr(self.main_window, "runtime_context", None) is not SIMULATION_RUNTIME_CONTEXT:
            raise RuntimeError("Simulation workflow binding requires canonical simulation runtime.")
        callbacks = (
            calibration_generate_callback,
            calibration_availability_callback,
            manual_refuel_outcome_callback,
            manual_refuel_deferred_callback,
            manual_refuel_availability_callback,
        )
        if not all(callable(callback) for callback in callbacks):
            raise TypeError("All simulation workflow callbacks must be callable.")
        self._simulation_calibration_generate_callback = calibration_generate_callback
        self._simulation_calibration_availability_callback = calibration_availability_callback
        self._simulation_manual_refuel_outcome_callback = manual_refuel_outcome_callback
        self._simulation_manual_refuel_deferred_callback = manual_refuel_deferred_callback
        self._simulation_manual_refuel_availability_callback = manual_refuel_availability_callback
        self._refresh_droplet_imager_button_state()

    def _simulation_default_calibration_profile(self):
        manager = getattr(self.model, "calibration_manager", None)
        getter = getattr(manager, "get_characterization_application_context", None)
        context = getter() if callable(getter) else None
        mode = str((context or {}).get("printing_mode") or "").strip().lower()
        return "nominal_stream" if mode == "stream" else "nominal_droplet"

    def _set_droplet_imager_launch_pending(self, pending):
        token = self._set_pending_action(
            "_droplet_imager_launch_pending",
            "_droplet_imager_launch_token",
            pending,
        )
        self._refresh_droplet_imager_button_state()
        return token

    def _clear_droplet_imager_launch_state(self, dialog=None):
        active_dialog = getattr(self, "_droplet_imager_dialog", None)
        cleared_active_dialog = dialog is None or active_dialog is dialog
        if cleared_active_dialog:
            if getattr(self, "_droplet_imager_dialog_state", "inactive") != "shutdown":
                self._droplet_imager_dialog_state = "inactive"
            self.set_pressure_render_suspended(False)
        self._set_droplet_imager_launch_pending(False)

    def _set_active_droplet_imager_dialog(self, dialog):
        """Make one constructed imager dialog the active pressure renderer."""
        self._droplet_imager_dialog = dialog
        self._droplet_imager_dialog_state = "active" if dialog is not None else "inactive"
        self.set_pressure_render_suspended(dialog is not None)
        self._refresh_droplet_imager_button_state()

    def _on_droplet_imager_session_deactivated(self, _reason=""):
        lease = getattr(self, "_droplet_imager_profile_lease", None)
        self._droplet_imager_profile_lease = None
        self._release_calibration_profile_lease(lease)
        self._clear_droplet_imager_launch_state(self._droplet_imager_dialog)

    def _on_droplet_imager_finished(self, _result=None):
        dialog = getattr(self, "_droplet_imager_dialog", None)
        if dialog is not None and getattr(dialog, "session_is_active", lambda: False)():
            dialog.deactivate_session(reason="finished")
        self._on_droplet_imager_session_deactivated("finished")

    def _create_primary_droplet_imager_dialog(self):
        dialog = getattr(self, "_droplet_imager_dialog", None)
        if dialog is not None:
            return dialog
        simulation_mode = (
            getattr(self.main_window, "runtime_context", None)
            is SIMULATION_RUNTIME_CONTEXT
        )
        kwargs = {
            "open_refuel_camera_callback": self.refuel_camera,
            "post_apply_manual_refuel_check_callback": (
                self.request_manual_refuel_check_after_imager_close
            ),
        }
        if simulation_mode:
            kwargs.update(
                simulation_workflow_mode=True,
                synthetic_generation_callback=(
                    self._simulation_calibration_generate_callback
                ),
                synthetic_availability_callback=(
                    self._simulation_calibration_availability_callback
                ),
                synthetic_deferred_refuel_callback=(
                    self._simulation_manual_refuel_deferred_callback
                ),
            )
        dialog = CalibrationClasses.DropletImagingDialog(
            self.main_window,
            self.model,
            self.controller,
            **kwargs,
        )
        self._droplet_imager_dialog = dialog
        dialog.finished.connect(self._on_droplet_imager_finished)
        deactivated = getattr(dialog, "sessionDeactivated", None)
        if deactivated is not None:
            deactivated.connect(self._on_droplet_imager_session_deactivated)
        return dialog

    def _activate_primary_droplet_imager_dialog(self, *, mode):
        if (
            getattr(self, "_droplet_imager_dialog_state", "inactive")
            in {"opening", "active", "closing", "shutdown"}
            or getattr(self, "_droplet_imager_result_dialog", None) is not None
        ):
            self._reject_duplicate_droplet_imager_launch()
            return self._droplet_imager_dialog
        self._set_droplet_imager_launch_pending(True)
        profile_lease = None
        simulation_mode = (
            getattr(self.main_window, "runtime_context", None)
            is SIMULATION_RUNTIME_CONTEXT
        )
        if not simulation_mode:
            profile_lease = self._acquire_calibration_profile_lease(
                "manual optics" if mode == "optics" else "droplet imager"
            )
            if profile_lease is None:
                self._clear_droplet_imager_launch_state(None)
                return None
        self._droplet_imager_profile_lease = profile_lease
        self._droplet_imager_dialog_state = "opening"
        dialog = None
        try:
            dialog = self._create_primary_droplet_imager_dialog()
            dialog.activate_session(mode=mode)
        except Exception:
            self._droplet_imager_profile_lease = None
            self._release_calibration_profile_lease(profile_lease)
            self._clear_droplet_imager_launch_state(dialog)
            raise
        self._set_active_droplet_imager_dialog(dialog)
        self._set_droplet_imager_launch_pending(False)
        return dialog

    def _focus_active_droplet_imager_dialog(self):
        result_dialog = getattr(self, "_droplet_imager_result_dialog", None)
        if result_dialog is not None:
            dialog = result_dialog
        elif getattr(self, "_droplet_imager_dialog_state", "inactive") in {
            "opening",
            "active",
            "closing",
        }:
            dialog = getattr(self, "_droplet_imager_dialog", None)
        else:
            dialog = None
        if dialog is None:
            return False
        for method_name in ("show", "raise_", "activateWindow"):
            method = getattr(dialog, method_name, None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass
        return True

    def _focus_active_calibration_dialog(self):
        if self._focus_active_droplet_imager_dialog():
            return True
        for dialog_attr in (
            "_refuel_camera_dialog",
            "_manual_refuel_check_dialog",
        ):
            dialog = getattr(self, dialog_attr, None)
            if dialog is None:
                continue
            for method_name in ("show", "raise_", "activateWindow"):
                method = getattr(dialog, method_name, None)
                if callable(method):
                    try:
                        method()
                    except Exception:
                        pass
            return True
        return False

    def _reject_duplicate_droplet_imager_launch(self):
        self._focus_active_droplet_imager_dialog()
        self.popup_message_signal.emit(
            "Droplet Imager Already Open",
            "The droplet imager is already opening or open. Close it before starting another calibration window.",
        )

    def _refuel_camera_launch_is_active(self):
        return bool(
            getattr(self, "_refuel_camera_launch_pending", False)
            or getattr(self, "_refuel_camera_dialog", None) is not None
        )

    def _refresh_refuel_camera_button_state(self):
        button = getattr(self, "refuel_camera_button", None)
        if button is not None and not self.legacy_mode:
            simulation_mode = bool(
                getattr(
                    getattr(self.main_window, "runtime_context", None),
                    "is_simulation",
                    False,
                )
            )
            button.setEnabled(
                not simulation_mode and not self._refuel_camera_launch_is_active()
            )

    def _set_refuel_camera_launch_pending(self, pending):
        token = self._set_pending_action(
            "_refuel_camera_launch_pending",
            "_refuel_camera_launch_token",
            pending,
        )
        self._refresh_refuel_camera_button_state()
        return token

    def _clear_refuel_camera_launch_state(self, dialog=None):
        if dialog is None or getattr(self, "_refuel_camera_dialog", None) is dialog:
            self._refuel_camera_dialog = None
        self._set_refuel_camera_launch_pending(False)

    def _focus_active_refuel_camera_dialog(self):
        dialog = getattr(self, "_refuel_camera_dialog", None)
        if dialog is None:
            return
        for method_name in ("show", "raise_", "activateWindow"):
            method = getattr(dialog, method_name, None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass

    def _reject_duplicate_refuel_camera_launch(self):
        self._focus_active_refuel_camera_dialog()
        self.popup_message_signal.emit(
            "Refuel Camera Already Open",
            "The refuel camera is already opening or open. Close it before starting another refuel camera window.",
        )

    def _manual_refuel_check_launch_is_active(self):
        return bool(
            getattr(self, "_manual_refuel_check_launch_pending", False)
            or getattr(self, "_manual_refuel_check_after_imager_pending", False)
            or getattr(self, "_manual_refuel_check_dialog", None) is not None
        )

    def _set_manual_refuel_check_launch_pending(self, pending):
        return self._set_pending_action(
            "_manual_refuel_check_launch_pending",
            "_manual_refuel_check_launch_token",
            pending,
        )

    def _clear_manual_refuel_check_launch_state(self, dialog=None):
        if dialog is None or getattr(self, "_manual_refuel_check_dialog", None) is dialog:
            self._manual_refuel_check_dialog = None
        self._set_manual_refuel_check_launch_pending(False)
        self._set_manual_refuel_check_after_imager_pending(False)

    def _focus_active_manual_refuel_check_dialog(self):
        dialog = getattr(self, "_manual_refuel_check_dialog", None)
        if dialog is None:
            return
        for method_name in ("show", "raise_", "activateWindow"):
            method = getattr(dialog, method_name, None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass

    def _reject_duplicate_manual_refuel_check_launch(self):
        self._focus_active_manual_refuel_check_dialog()
        self.popup_message_signal.emit(
            "Manual Refuel Check Already Open",
            "The manual refuel check is already opening or open. Close it before starting another check.",
        )

    def _acquire_calibration_profile_lease(self, owner):
        """Keep the p1=0 print profile active while a physical calibration window exists."""
        leases = self._calibration_profile_leases
        if not leases:
            try:
                queued = self.controller.enable_print_profile(
                    deferred_gripper_refresh=False,
                )
            except Exception as exc:
                self.popup_message_signal.emit(
                    "Calibration Profile Failed",
                    f"Could not enable the calibration pressure profile: {exc}",
                )
                return None
            if queued is False:
                self.popup_message_signal.emit(
                    "Calibration Profile Failed",
                    "Could not queue the calibration pressure profile. The calibration window was not opened.",
                )
                return None

        token = object()
        leases[token] = str(owner or "physical calibration window")
        return token

    def _release_calibration_profile_lease(self, token):
        """Release one lease and tear down the profile after the final window closes."""
        leases = self._calibration_profile_leases
        if token is None or token not in leases:
            return True
        leases.pop(token, None)
        if leases:
            return True

        cleanup_error = ""
        try:
            queued = self.controller.disable_print_profile()
            if queued is False:
                cleanup_error = "Could not queue the calibration pressure-profile disable command."
        except Exception as exc:
            cleanup_error = f"Could not disable the calibration pressure profile: {exc}"

        if not cleanup_error:
            return True

        try:
            request_clear = getattr(
                self.controller,
                "request_calibration_cleanup_queue_clear",
                None,
            )
            clear_requested = bool(callable(request_clear) and request_clear())
        except Exception as exc:
            clear_requested = False
            cleanup_error = f"{cleanup_error} Queue-clear fallback also failed: {exc}"

        if clear_requested:
            self.popup_message_signal.emit(
                "Calibration Profile Cleanup Failed",
                f"{cleanup_error} A guarded queue-clear fallback was requested. "
                "Verify the machine is idle before continuing.",
            )
        else:
            self.popup_message_signal.emit(
                "Calibration Profile Cleanup Blocked",
                f"{cleanup_error} The queue was not cleared because an experiment "
                "or queue-clear recovery may still be active. The experiment was "
                "preserved; keep the machine paused and use the confirmed abort "
                "workflow if clearing is required.",
            )
        return False

    def calibration_session_is_idle(self):
        return not bool(
            self._droplet_imager_session_is_active()
            or getattr(self, "_refuel_camera_dialog", None) is not None
            or getattr(self, "_manual_refuel_check_dialog", None) is not None
            or self._calibration_profile_leases
        )

    def shutdown_calibration_ui(self):
        """Destroy retained calibration UI after all visible sessions are idle."""
        if not self.calibration_session_is_idle():
            return False
        dialog = getattr(self, "_droplet_imager_dialog", None)
        if dialog is not None:
            dialog.shutdown()
            dialog.deleteLater()
            self._droplet_imager_dialog = None
        result_dialog = getattr(self, "_droplet_imager_result_dialog", None)
        if result_dialog is not None:
            result_dialog.shutdown()
            result_dialog.deleteLater()
            self._droplet_imager_result_dialog = None
        self._droplet_imager_dialog_state = "shutdown"
        return True

    def calibrate_pressure(self):
        """Calibrate the pressure for a specific printer head."""
        if self._historical_experiment_is_read_only():
            self._refresh_droplet_imager_button_state()
            self.popup_message_signal.emit(
                "Historical Experiment Read-Only",
                self._historical_calibration_unavailable_message(),
            )
            return

        # if not self.controller.check_if_all_completed():
        #     self.popup_message_signal.emit("Cannot calibrate pressure","Please wait for the current actions to complete")
        #     return

        # if self.model.rack_model.get_gripper_printer_head() == None:
        #     self.popup_message_signal.emit("No Printer Head","Please load a printer head before calibrating pressure")
        #     return
        # if self.model.machine_model.get_current_location() != 'balance':
        #     response = self.main_window.popup_yes_no("Must be positioned at the balance","Would you like to move to the balance?")
        #     if response == '&No':
        #         self.popup_message_signal.emit("Must be positioned at the balance","Please move to the balance before calibrating pressure")
        #         return
        #     elif response == '&Yes':
        #         self.controller.move_to_location('balance', manual=True, safe_y=True)
        # mass_calibration_dialog = MassCalibrationDialog(self.main_window,self.model,self.controller)
        # mass_calibration_dialog.exec()
        if not self.legacy_mode:
            self.droplet_imager()
        else:
            mass_calibration_dialog_cls = _get_mass_calibration_dialog_class()
            mass_calibration_dialog = mass_calibration_dialog_cls(self.main_window,self.model,self.controller)
            mass_calibration_dialog.exec()
        # droplet_imaging_dialog = DropletImagingDialog(self.main_window,self.model,self.controller)
        # droplet_imaging_dialog.exec()

    def _launch_droplet_imager_dialog(self):
        """Open the droplet imager dialog after preflight checks have passed."""
        dialog = self._activate_primary_droplet_imager_dialog(mode="calibration")
        if dialog is None:
            return None
        try:
            return dialog.exec()
        finally:
            if getattr(dialog, "session_is_active", lambda: False)():
                dialog.deactivate_session(reason="exec_returned")

    def _launch_simulation_calibration_dialog(self):
        """Open the real calibration layout without any physical camera lifecycle."""

        if getattr(self.main_window, "runtime_context", None) is not SIMULATION_RUNTIME_CONTEXT:
            raise RuntimeError("Synthetic calibration workflow is simulation-only.")
        dialog = self._activate_primary_droplet_imager_dialog(mode="calibration")
        if dialog is not None:
            try:
                dialog.open()
            except Exception:
                if getattr(dialog, "session_is_active", lambda: False)():
                    dialog.deactivate_session(reason="open_error")
                self._on_droplet_imager_session_deactivated("open_error")
                raise
        return dialog

    def open_simulated_calibration_result(self, candidate_id):
        """Present one transient calibration result without a camera lifecycle."""

        if getattr(self.main_window, "runtime_context", None) is not SIMULATION_RUNTIME_CONTEXT:
            raise RuntimeError(
                "Synthetic calibration results can be opened only in simulation."
            )
        if self._droplet_imager_launch_is_active():
            self._reject_duplicate_droplet_imager_launch()
            return self._droplet_imager_dialog
        manager = getattr(self.model, "calibration_manager", None)
        stored = getattr(manager, "_transient_characterization_candidate", None)
        if (
            not stored
            or stored["candidate"].candidate_id != str(candidate_id)
        ):
            raise RuntimeError("The requested transient calibration candidate is unavailable.")

        self._set_droplet_imager_launch_pending(True)
        dialog = None
        try:
            dialog = CalibrationClasses.DropletImagingDialog(
                self.main_window,
                self.model,
                self.controller,
                post_apply_manual_refuel_check_callback=(
                    self.request_manual_refuel_check_after_imager_close
                ),
                result_presentation_only=True,
                transient_candidate_id=str(candidate_id),
            )
            self._droplet_imager_result_dialog = dialog
            self.set_pressure_render_suspended(True)
            self._set_droplet_imager_launch_pending(False)
            finished_signal = getattr(dialog, "finished", None)
            if finished_signal is not None:
                finished_signal.connect(self._on_droplet_imager_result_finished)
            dialog.activate_session(mode="calibration")
            dialog.open()
            return dialog
        except Exception:
            self._droplet_imager_result_dialog = None
            self._clear_droplet_imager_launch_state(None)
            if dialog is not None:
                delete_later = getattr(dialog, "deleteLater", None)
                if callable(delete_later):
                    delete_later()
            raise

    def _on_droplet_imager_result_finished(self, _result=None):
        dialog = getattr(self, "_droplet_imager_result_dialog", None)
        self._droplet_imager_result_dialog = None
        self._set_droplet_imager_launch_pending(False)
        self.set_pressure_render_suspended(False)
        if dialog is not None:
            delete_later = getattr(dialog, "deleteLater", None)
            if callable(delete_later):
                delete_later()

    def _launch_manual_optics_calibration_dialog(self):
        """Open the droplet imager directly to the manual optics-calibration tab."""
        dialog = self._activate_primary_droplet_imager_dialog(mode="optics")
        if dialog is None:
            return None
        try:
            return dialog.exec()
        finally:
            if getattr(dialog, "session_is_active", lambda: False)():
                dialog.deactivate_session(reason="exec_returned")

    def _guided_optics_location_pair(self):
        try:
            return OpticsCalibrationApproachWizardDialog.validate_locations(self.model)
        except ValueError as exc:
            self.popup_message_signal.emit("Invalid Optics Locations", str(exc))
            return None

    def _machine_is_connected_for_guided_optics(self):
        getter = getattr(self.model.machine_model, "is_connected", None)
        try:
            return bool(getter()) if callable(getter) else bool(getattr(self.model.machine_model, "machine_connected", False))
        except Exception:
            return False

    def _motors_enabled_for_guided_optics(self):
        getter = getattr(self.model.machine_model, "motors_are_enabled", None)
        try:
            return bool(getter()) if callable(getter) else bool(getattr(self.model.machine_model, "motors_enabled", False))
        except Exception:
            return False

    def start_guided_optics_calibration(self):
        """Start the guided micrometer load/approach wizard for optics calibration."""
        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Commands Still Running",
                "Please wait for the current commands to finish before starting guided optics calibration.",
            )
            return

        if not self._machine_is_connected_for_guided_optics():
            self.popup_message_signal.emit(
                "Machine Not Connected",
                "Please connect to the machine before starting guided optics calibration.",
            )
            return

        if not self._motors_enabled_for_guided_optics():
            self.popup_message_signal.emit(
                "Motors Not Enabled",
                "Please enable the motors before starting guided optics calibration.",
            )
            return

        if self._guided_optics_location_pair() is None:
            return

        self._launch_guided_optics_calibration_dialog()

    def _launch_guided_optics_calibration_dialog(self):
        wizard = OpticsCalibrationApproachWizardDialog(self.main_window, self.model, self.controller)
        result = wizard.exec()
        accepted = int(result) == int(QtWidgets.QDialog.Accepted)
        try:
            prompt_cleanup = bool(wizard.should_prompt_cleanup())
        except Exception:
            prompt_cleanup = False
        if accepted:
            self._launch_manual_optics_calibration_dialog()
            self._prompt_guided_optics_cleanup()
        elif prompt_cleanup:
            self._prompt_guided_optics_cleanup()

    def _prompt_guided_optics_cleanup(self):
        if self._guided_optics_location_pair() is None:
            return
        response = self.main_window.popup_yes_no(
            "Clean Up Optics Calibration Setup",
            "Would you like to raise to home Z, move to home X/Y, open the gripper, and remove the micrometer now?",
        )
        if not self.main_window._is_yes_response(response):
            self.popup_message_signal.emit(
                "Optics Cleanup Reminder",
                "Leave the machine safe and remove the micrometer and adapter before returning to normal operation.",
            )
            return

        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Cleanup Deferred",
                "Commands are still running. Please clean up manually once the command queue is clear.",
            )
            return

        home, _camera = self._guided_optics_location_pair()
        if home is None:
            return

        def _after_open():
            self.popup_message_signal.emit(
                "Remove Micrometer",
                "The gripper is open. Remove the micrometer adapter before normal operation.",
            )

        def _after_xy():
            opener = getattr(self.controller, "open_gripper", None)
            if not callable(opener) or opener(handler=_after_open) is False:
                self.popup_message_signal.emit(
                    "Cleanup Incomplete",
                    "Failed to queue gripper open. Remove the micrometer manually when safe.",
                )

        def _after_z():
            mover = getattr(self.controller, "set_absolute_XY", None)
            if (
                not callable(mover)
                or mover(int(home["X"]), int(home["Y"]), manual=True, handler=_after_xy) is False
            ):
                self.popup_message_signal.emit(
                    "Cleanup Incomplete",
                    "Failed to queue the home X/Y move. Remove the micrometer manually when safe.",
                )

        mover_z = getattr(self.controller, "set_absolute_Z", None)
        if not callable(mover_z) or mover_z(int(home["Z"]), manual=True, handler=_after_z) is False:
            self.popup_message_signal.emit(
                "Cleanup Incomplete",
                "Failed to queue the home Z move. Remove the micrometer manually when safe.",
            )

    def _launch_refuel_camera_dialog(self):
        """Open the refuel camera dialog after preflight checks have passed."""
        if getattr(self, "_refuel_camera_dialog", None) is not None:
            self._reject_duplicate_refuel_camera_launch()
            return

        self._set_refuel_camera_launch_pending(True)
        refuel_camera_dialog = None
        profile_lease = None
        try:
            profile_lease = self._acquire_calibration_profile_lease("refuel camera")
            if profile_lease is None:
                return
            refuel_camera_dialog = CalibrationClasses.RefuelCameraWindow(
                self.main_window,
                self.model,
                self.controller,
            )
            self._refuel_camera_dialog = refuel_camera_dialog
            self._refresh_refuel_camera_button_state()
            finished_signal = getattr(refuel_camera_dialog, "finished", None)
            if finished_signal is not None:
                try:
                    finished_signal.connect(self._on_refuel_camera_finished)
                except Exception:
                    pass
            refuel_camera_dialog.exec()
        finally:
            self._release_calibration_profile_lease(profile_lease)
            self._clear_refuel_camera_launch_state(refuel_camera_dialog)

    def _on_refuel_camera_finished(self, _result=None):
        dialog = getattr(self, "_refuel_camera_dialog", None)
        self._clear_refuel_camera_launch_state(dialog)
        if dialog is not None:
            delete_later = getattr(dialog, "deleteLater", None)
            if callable(delete_later):
                delete_later()

    def _launch_manual_refuel_check_dialog(self):
        """Open the manual refuel check dialog after preflight checks have passed."""
        if getattr(self, "_manual_refuel_check_dialog", None) is not None:
            self._reject_duplicate_manual_refuel_check_launch()
            return

        self._set_manual_refuel_check_launch_pending(True)
        manual_dialog = None
        try:
            simulation_mode = (
                getattr(self.main_window, "runtime_context", None)
                is SIMULATION_RUNTIME_CONTEXT
            )
            readiness = None
            if simulation_mode and callable(self._simulation_manual_refuel_availability_callback):
                readiness = self._simulation_manual_refuel_availability_callback()
            if simulation_mode:
                manual_dialog = CalibrationClasses.ManualRefuelCheckDialog(
                    self.main_window,
                    self.model,
                    self.controller,
                    simulation_outcome_callback=(
                        self._simulation_manual_refuel_outcome_callback
                    ),
                    expected_calibration_fingerprint=str(
                        (readiness or {}).get("calibration_fingerprint") or ""
                    ),
                )
            else:
                manual_dialog = CalibrationClasses.ManualRefuelCheckDialog(
                    self.main_window,
                    self.model,
                    self.controller,
                )
            self._manual_refuel_check_dialog = manual_dialog
            finished_signal = getattr(manual_dialog, "finished", None)
            if finished_signal is not None:
                try:
                    finished_signal.connect(self._on_manual_refuel_check_finished)
                except Exception:
                    pass
            manual_dialog.exec()
        finally:
            self._clear_manual_refuel_check_launch_state(manual_dialog)

    def _on_manual_refuel_check_finished(self, _result=None):
        dialog = getattr(self, "_manual_refuel_check_dialog", None)
        self._clear_manual_refuel_check_launch_state(dialog)
        if dialog is not None:
            delete_later = getattr(dialog, "deleteLater", None)
            if callable(delete_later):
                delete_later()

    def droplet_imager(self):
        """Open the droplet imager dialog after verifying prerequisites."""
        if self._droplet_imager_launch_is_active():
            self._reject_duplicate_droplet_imager_launch()
            return

        if self._historical_experiment_is_read_only():
            self._refresh_droplet_imager_button_state()
            self.popup_message_signal.emit(
                "Historical Experiment Read-Only",
                self._historical_calibration_unavailable_message(),
            )
            return

        if getattr(self.main_window, "runtime_context", None) is SIMULATION_RUNTIME_CONTEXT:
            availability = self._simulation_calibration_availability_callback
            if not callable(availability):
                self.popup_message_signal.emit(
                    "Synthetic Calibration Unavailable",
                    "The simulator calibration workflow is still initializing.",
                )
                return
            readiness = availability(self._simulation_default_calibration_profile())
            if not bool((readiness or {}).get("ok")):
                self.popup_message_signal.emit(
                    "Synthetic Calibration Not Ready",
                    str((readiness or {}).get("message") or "Synthetic calibration is not ready."),
                )
                return
            return self._launch_simulation_calibration_dialog()

        blocker = self._droplet_imager_machine_blocker()
        if blocker is not None:
            self._refresh_droplet_imager_button_state()
            self.popup_message_signal.emit(*blocker)
            return

        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Commands Still Running",
                "Please wait for the current commands to finish before starting the droplet imager.",
            )
            return

        if self.model.rack_model.get_gripper_printer_head() is None:
            self.popup_message_signal.emit(
                "No Printer Head",
                "Please load a printer head into the gripper before starting calibration.",
            )
            return

        if not self.model.machine_model.regulating_print_pressure:
            self.popup_message_signal.emit(
                "Pressure Not Regulated",
                "Please regulate pressure before starting calibration.",
            )
            return

        current_location = str(self.model.machine_model.get_current_location() or "").strip().lower()
        if current_location == "camera":
            self._set_droplet_imager_launch_pending(True)
            self._launch_droplet_imager_dialog()
            return

        response = self.main_window.popup_yes_no(
            "Move To Camera",
            "Droplet calibration must start at the camera position. Would you like to move to the camera position now?",
        )
        if not self.main_window._is_yes_response(response):
            self.popup_message_signal.emit(
                "Must Be At Camera",
                "Please move the machine to the camera position before starting calibration.",
            )
            return

        launch_token = self._set_droplet_imager_launch_pending(True)

        def _launch_after_camera_move():
            if not isValid(self) or not self._pending_action_token_is_current(
                "_droplet_imager_launch_token",
                launch_token,
            ):
                return
            if getattr(self, "_droplet_imager_dialog_state", "inactive") in {
                "opening", "active", "closing", "shutdown"
            }:
                self._reject_duplicate_droplet_imager_launch()
                return
            self._launch_droplet_imager_dialog()

        move_queued = self.controller.move_to_location(
            "camera",
            manual=True,
            # Command completion runs inside MCU status delivery. Let that
            # frame finish before exec() opens a nested loop, otherwise the
            # reader watermark correctly blocks the dialog's arming commands.
            on_complete=lambda: QtCore.QTimer.singleShot(0, _launch_after_camera_move),
        )
        if move_queued is False:
            self._clear_droplet_imager_launch_state()

    def open_manual_optics_calibration(self):
        """Start the manual optics calibration slice without motion or pressure preflight."""
        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Commands Still Running",
                "Please wait for the current commands to finish before starting optics calibration.",
            )
            return

        response = self.main_window.popup_yes_no(
            "Begin Optics Calibration",
            "This opens the droplet imager for manual micrometer positioning and capture. No automatic homing, gripper, or camera-approach motion will run. Continue?",
        )
        if not self.main_window._is_yes_response(response):
            return

        self._launch_manual_optics_calibration_dialog()

    def refuel_camera(self):
        """Open the refuel camera dialog after verifying prerequisites."""
        if self._refuel_camera_launch_is_active():
            self._reject_duplicate_refuel_camera_launch()
            return

        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Commands Still Running",
                "Please wait for the current commands to finish before starting the refuel camera.",
            )
            return

        if self.model.rack_model.get_gripper_printer_head() is None:
            self.popup_message_signal.emit(
                "No Printer Head",
                "Please load a printer head into the gripper before starting refuel imaging.",
            )
            return

        if (
            not self.model.machine_model.regulating_print_pressure
            or not self.model.machine_model.regulating_refuel_pressure
        ):
            self.popup_message_signal.emit(
                "Pressure Not Regulated",
                "Please regulate both print and refuel pressure before starting the refuel camera.",
            )
            return

        current_location = str(self.model.machine_model.get_current_location() or "").strip().lower()
        if current_location == "camera":
            self._set_refuel_camera_launch_pending(True)
            self._launch_refuel_camera_dialog()
            return

        response = self.main_window.popup_yes_no(
            "Move To Camera",
            "Refuel imaging must start at the camera position. Would you like to move to the camera position now?",
        )
        if not self.main_window._is_yes_response(response):
            self.popup_message_signal.emit(
                "Must Be At Camera",
                "Please move the machine to the camera position before starting refuel imaging.",
            )
            return

        launch_token = self._set_refuel_camera_launch_pending(True)

        def _launch_refuel_after_camera_move():
            if not isValid(self) or not self._pending_action_token_is_current(
                "_refuel_camera_launch_token",
                launch_token,
            ):
                return
            if getattr(self, "_refuel_camera_dialog", None) is not None:
                self._reject_duplicate_refuel_camera_launch()
                return
            self._launch_refuel_camera_dialog()

        move_queued = self.controller.move_to_location(
            "camera",
            manual=True,
            # Refuel imaging is modal too; do not retain the status callback.
            on_complete=lambda: QtCore.QTimer.singleShot(0, _launch_refuel_after_camera_move),
        )
        if move_queued is False:
            self._clear_refuel_camera_launch_state()

    def _manual_refuel_check_preflight_passed(self):
        if not self.controller.check_if_all_completed():
            self.popup_message_signal.emit(
                "Commands Still Running",
                "Please wait for the current commands to finish before starting the manual refuel check.",
            )
            return False

        if self.model.rack_model.get_gripper_printer_head() is None:
            self.popup_message_signal.emit(
                "No Printer Head",
                "Please load a printer head into the gripper before starting the manual refuel check.",
            )
            return False

        if (
            not self.model.machine_model.regulating_print_pressure
            or not self.model.machine_model.regulating_refuel_pressure
        ):
            self.popup_message_signal.emit(
                "Pressure Not Regulated",
                "Please regulate both print and refuel pressure before starting the manual refuel check.",
            )
            return False

        imaging_preflight_getter = getattr(self.controller, "get_print_array_imaging_calibration_preflight", None)
        imaging_preflight = (
            imaging_preflight_getter()
            if callable(imaging_preflight_getter)
            else {"ok": False, "message": "Applied imaging calibration validation is unavailable."}
        )
        if not bool((imaging_preflight or {}).get("ok")):
            self.popup_message_signal.emit(
                "Applied Calibration Required",
                str((imaging_preflight or {}).get("message") or "Apply a stream calibration before checking refuel pressure."),
            )
            return False

        refuel_preflight_getter = getattr(self.controller, "get_print_array_refuel_check_preflight", None)
        refuel_preflight = (
            refuel_preflight_getter()
            if callable(refuel_preflight_getter)
            else {"ok": False, "code": "validation_unavailable", "message": "Manual refuel check validation is unavailable."}
        )
        code = str((refuel_preflight or {}).get("code") or "")
        if bool((refuel_preflight or {}).get("ok")) and code == "not_required":
            self.popup_message_signal.emit(
                "Stream Mode Required",
                "Manual refuel checks are only required for stream-mode printer heads.",
            )
            return False
        if code in {"context_unavailable", "validation_unavailable"}:
            self.popup_message_signal.emit(
                "Cannot Start Manual Refuel Check",
                str((refuel_preflight or {}).get("message") or "Manual refuel check context is unavailable."),
            )
            return False
        return True

    def request_manual_refuel_check_after_imager_close(self):
        """Schedule the post-apply manual refuel check after the droplet imager closes."""
        if self._manual_refuel_check_launch_is_active():
            self._reject_duplicate_manual_refuel_check_launch()
            return False

        after_imager_token = self._set_manual_refuel_check_after_imager_pending(
            True
        )

        def _launch_after_imager_closed():
            if not self._pending_action_token_is_current(
                "_manual_refuel_check_after_imager_token",
                after_imager_token,
            ):
                return
            if getattr(self, "_droplet_imager_dialog_state", "inactive") in {
                "opening", "active", "closing"
            }:
                QtCore.QTimer.singleShot(0, _launch_after_imager_closed)
                return
            queue_idle = False
            checker = getattr(self.controller, "check_if_all_completed", None)
            if callable(checker):
                try:
                    queue_idle = bool(checker())
                except Exception:
                    queue_idle = False
            if not queue_idle:
                QtCore.QTimer.singleShot(100, _launch_after_imager_closed)
                return
            self._set_manual_refuel_check_after_imager_pending(False)
            self.manual_refuel_check_after_stream_apply()

        QtCore.QTimer.singleShot(0, _launch_after_imager_closed)
        return True

    def manual_refuel_check_after_stream_apply(self):
        """Move to loading, then open the manual refuel check dialog after a stream apply."""
        if self._manual_refuel_check_launch_is_active():
            self._reject_duplicate_manual_refuel_check_launch()
            return

        if not self._manual_refuel_check_preflight_passed():
            return

        current_location = ""
        getter = getattr(self.model.machine_model, "get_current_location", None)
        if callable(getter):
            try:
                current_location = str(getter() or "").strip().lower()
            except Exception:
                current_location = ""
        if current_location == "loading":
            self._set_manual_refuel_check_launch_pending(True)
            self._launch_manual_refuel_check_dialog()
            return

        mover = getattr(self.controller, "move_to_location", None)
        if not callable(mover):
            self.popup_message_signal.emit(
                "Cannot Move To Loading",
                "The controller cannot move to the loading position for the manual refuel check.",
            )
            return

        launch_token = self._set_manual_refuel_check_launch_pending(True)

        def _launch_after_loading_move():
            if not self._pending_action_token_is_current(
                "_manual_refuel_check_launch_token",
                launch_token,
            ):
                return
            if getattr(self, "_manual_refuel_check_dialog", None) is not None:
                self._reject_duplicate_manual_refuel_check_launch()
                return

            # The move handler runs inside the machine command-completion stack.
            # Entering the dialog's modal event loop from that stack leaves the
            # simulator's non-reentrant completion guard active, so commands
            # queued by the dialog cannot start until the dialog closes.  Hand
            # ownership back to Qt first, then launch from a fresh event turn.
            def _launch_after_completion_unwinds():
                if not self._pending_action_token_is_current(
                    "_manual_refuel_check_launch_token",
                    launch_token,
                ):
                    return
                if getattr(self, "_manual_refuel_check_dialog", None) is not None:
                    self._reject_duplicate_manual_refuel_check_launch()
                    return
                self._launch_manual_refuel_check_dialog()

            QtCore.QTimer.singleShot(0, _launch_after_completion_unwinds)

        move_queued = mover(
            "loading",
            manual=True,
            on_complete=_launch_after_loading_move,
        )
        if move_queued is False:
            self._clear_manual_refuel_check_launch_state()
            self.popup_message_signal.emit(
                "Move To Loading Failed",
                "Could not queue the move to loading for the manual refuel check.",
            )

    def manual_refuel_check(self):
        """Open the manual refuel check dialog after verifying prerequisites."""
        if self._manual_refuel_check_launch_is_active():
            self._reject_duplicate_manual_refuel_check_launch()
            return

        if not self._manual_refuel_check_preflight_passed():
            return

        self._set_manual_refuel_check_launch_pending(True)
        self._launch_manual_refuel_check_dialog()

    def nozzle_position_dataset_capture(self):
        """Open the NozzlePosition checklist-driven dataset capture dialog."""
        profile_lease = self._acquire_calibration_profile_lease("nozzle-position dataset capture")
        if profile_lease is None:
            return
        dlg = None
        try:
            dlg = CalibrationClasses.NozzlePositionDatasetCaptureWindow(self.main_window, self.model, self.controller)
            dlg.exec()
        finally:
            if dlg is not None:
                delete_later = getattr(dlg, "deleteLater", None)
                if callable(delete_later):
                    delete_later()
            self._release_calibration_profile_lease(profile_lease)

    def print_calibration_droplets(self,num_droplets):
        print('Printing calibration droplets:',num_droplets,self.target_pressure)
        self.controller.print_calibration_droplets(num_droplets,self.target_pressure)

    def calibration_pressure_change(self,pressure):
        print('Pressure changed to:',pressure)
        self.target_pressure = pressure
        self.controller.set_absolute_print_pressure(pressure)

class StockPrepDialog(QDialog):
    COL_REAGENT = 0
    COL_TARGET_CONC = 1
    COL_UNITS = 2
    COL_REQUIRED_VOL = 3
    COL_PREP_VOL = 4
    COL_SOURCE_CONC = 5
    COL_STOCK_TO_ADD = 6
    COL_DILUENT_TO_ADD = 7
    COL_STATUS = 8

    DEFAULT_DEAD_VOLUME_UL = 20.0
    DEFAULT_CALIBRATION_EXTRA_UL = 10.0
    INFO_TEXT = (
        "One row per experiment stock solution. Fill reagent is excluded. Reagents "
        "that need two stock solutions appear as separate rows. Calculations assume "
        "a compatible diluent, typically water."
    )
    EMPTY_TEXT = (
        "No calculated stock solutions are available. Update the experiment in "
        "Experiment Editor first."
    )
    READ_ONLY_TEXT = (
        "This completed or historical worksheet is read-only. You can change values "
        "for calculations in this window, but changes will not be saved."
    )

    def __init__(self, experiment_model: ExperimentModel, main_window):
        parent = main_window if isinstance(main_window, QWidget) else None
        super().__init__(parent)
        self.experiment_model = experiment_model
        self.main_window = main_window
        self._stock_rows = self._load_stock_rows()
        self._close_persist_complete = False
        writable_getter = getattr(
            self.experiment_model,
            "can_persist_stock_prep_worksheet",
            None,
        )
        try:
            self._worksheet_writable = bool(
                writable_getter() if callable(writable_getter) else True
            )
        except Exception:
            self._worksheet_writable = False

        self.setWindowTitle("Stock Prep Calculator")
        self.setModal(True)
        self.resize(1100, 520)

        icon_factory = getattr(self.main_window, "make_transparent_icon", None)
        if callable(icon_factory):
            try:
                icon = icon_factory()
            except Exception:
                icon = None
            if icon is not None:
                self.setWindowIcon(icon)

        self._build_ui()
        self._hydrate_defaults_from_model()
        self._populate_table()
        self._refresh_worksheet_notice()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        info_label = QLabel(self.INFO_TEXT, self)
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        self.worksheet_notice_label = QLabel("", self)
        self.worksheet_notice_label.setWordWrap(True)
        self.worksheet_notice_label.setStyleSheet(
            "color:#7a4b00; background:#fff4d6; border:1px solid #d7b45a; padding:6px;"
        )
        self.worksheet_notice_label.hide()
        layout.addWidget(self.worksheet_notice_label)

        controls_layout = QHBoxLayout()
        controls_layout.addWidget(QLabel("Dead Volume Extra (uL)", self))
        self.dead_volume_spin = QDoubleSpinBox(self)
        self.dead_volume_spin.setDecimals(2)
        self.dead_volume_spin.setRange(0.0, 1_000_000.0)
        self.dead_volume_spin.setValue(self.DEFAULT_DEAD_VOLUME_UL)
        controls_layout.addWidget(self.dead_volume_spin)

        controls_layout.addWidget(QLabel("Calibration Extra (uL)", self))
        self.calibration_extra_spin = QDoubleSpinBox(self)
        self.calibration_extra_spin.setDecimals(2)
        self.calibration_extra_spin.setRange(0.0, 1_000_000.0)
        self.calibration_extra_spin.setValue(self.DEFAULT_CALIBRATION_EXTRA_UL)
        controls_layout.addWidget(self.calibration_extra_spin)

        self.apply_suggested_button = QPushButton("Apply Suggested Volumes", self)
        self.apply_suggested_button.clicked.connect(self._apply_suggested_prep_volumes)
        controls_layout.addWidget(self.apply_suggested_button)
        controls_layout.addStretch(1)
        layout.addLayout(controls_layout)

        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels([
            "Reagent",
            "Target Conc",
            "Units",
            "Required Vol (uL)",
            "Prep Vol (uL)",
            "Source Conc",
            "Stock To Add (uL)",
            "Diluent To Add (uL)",
            "Status",
        ])
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        self.empty_state_label = QLabel("", self)
        self.empty_state_label.setWordWrap(True)
        self.empty_state_label.setStyleSheet("color:#666; font-style: italic;")
        self.empty_state_label.hide()
        layout.addWidget(self.empty_state_label)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QPushButton(
            "Save and Close" if self._worksheet_writable else "Close",
            self,
        )
        self.close_button.clicked.connect(self.accept)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)

    def _load_stock_rows(self) -> List[Dict[str, Any]]:
        getter = getattr(self.experiment_model, "get_stock_prep_rows", None)
        use_legacy_signature = False
        if not callable(getter):
            getter = getattr(self.experiment_model, "get_stock_table_rows", None)
            use_legacy_signature = True
        if not callable(getter):
            return []

        rows: List[Dict[str, Any]] = []
        raw_rows = getter(include_fill=False) if use_legacy_signature else getter()
        for row in raw_rows:
            units = str(row.get("units", "") or "")
            if units == "--":
                continue

            total_volume = row.get("total_volume_uL", None)
            try:
                total_volume_uL = float(total_volume)
            except Exception:
                continue
            if not math.isfinite(total_volume_uL) or total_volume_uL <= 0:
                continue

            normalized = dict(row)
            normalized["total_volume_uL"] = total_volume_uL
            rows.append(normalized)
        return rows

    def _refresh_worksheet_notice(self):
        messages = []
        if not self._worksheet_writable:
            messages.append(self.READ_ONLY_TEXT)
        warning_getter = getattr(
            self.experiment_model,
            "get_stock_prep_worksheet_warning",
            None,
        )
        if callable(warning_getter):
            try:
                warning = str(warning_getter() or "").strip()
            except Exception:
                warning = ""
            if warning:
                messages.append(warning)
        if messages:
            self.worksheet_notice_label.setText("\n\n".join(messages))
            self.worksheet_notice_label.show()
        else:
            self.worksheet_notice_label.clear()
            self.worksheet_notice_label.hide()

    def _populate_table(self):
        self.table.setRowCount(0)
        if not self._stock_rows:
            self.empty_state_label.setText(self.EMPTY_TEXT)
            self.empty_state_label.show()
            return

        self.empty_state_label.clear()
        self.empty_state_label.hide()

        for row_index, row in enumerate(self._stock_rows):
            self.table.insertRow(row_index)
            label = str(row.get("option_name") or row.get("factor_name") or "")
            self._set_readonly_item(row_index, self.COL_REAGENT, label)
            self._set_readonly_item(
                row_index,
                self.COL_TARGET_CONC,
                self._fmt_num(row.get("stock_concentration", "")),
            )
            self._set_readonly_item(row_index, self.COL_UNITS, str(row.get("units", "")))
            self._set_readonly_item(
                row_index,
                self.COL_REQUIRED_VOL,
                self._fmt_num(row.get("total_volume_uL", "")),
            )
            persisted_entry = self._get_saved_row_state(row)

            prep_spin = QDoubleSpinBox(self.table)
            prep_spin.setDecimals(2)
            prep_spin.setRange(0.0, 1_000_000.0)
            prep_spin.setValue(self._resolve_prep_volume(row, persisted_entry))
            prep_spin.valueChanged.connect(lambda _value, rr=row_index: self._recompute_row(rr))
            self.table.setCellWidget(row_index, self.COL_PREP_VOL, prep_spin)

            source_spin = QDoubleSpinBox(self.table)
            source_spin.setDecimals(2)
            source_spin.setRange(0.0, 1_000_000.0)
            source_spin.setSpecialValueText("--")
            source_spin.setValue(self._resolve_source_concentration(persisted_entry))
            source_spin.valueChanged.connect(lambda _value, rr=row_index: self._recompute_row(rr))
            self.table.setCellWidget(row_index, self.COL_SOURCE_CONC, source_spin)

            self._set_readonly_item(row_index, self.COL_STOCK_TO_ADD, "")
            self._set_readonly_item(row_index, self.COL_DILUENT_TO_ADD, "")
            self._set_readonly_item(row_index, self.COL_STATUS, "", alignment=Qt.AlignLeft | Qt.AlignVCenter)

        self._recompute_all_rows()

    def _set_readonly_item(self, row: int, col: int, text: str, alignment=Qt.AlignCenter):
        item = QTableWidgetItem(str(text))
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setTextAlignment(alignment)
        self.table.setItem(row, col, item)

    def _hydrate_defaults_from_model(self):
        getter = getattr(self.experiment_model, "get_stock_prep_defaults", None)
        if not callable(getter):
            return
        try:
            defaults = getter() or {}
        except Exception:
            return
        dead_volume = self._coerce_nonnegative_float(
            defaults.get("dead_volume_extra_uL", self.DEFAULT_DEAD_VOLUME_UL),
            self.DEFAULT_DEAD_VOLUME_UL,
        )
        calibration_extra = self._coerce_nonnegative_float(
            defaults.get("calibration_extra_uL", self.DEFAULT_CALIBRATION_EXTRA_UL),
            self.DEFAULT_CALIBRATION_EXTRA_UL,
        )
        self.dead_volume_spin.setValue(dead_volume)
        self.calibration_extra_spin.setValue(calibration_extra)

    def _get_saved_row_state(self, row: Mapping[str, Any]) -> Dict[str, Any] | None:
        getter = getattr(self.experiment_model, "get_stock_prep_entry", None)
        if not callable(getter):
            return None
        try:
            entry = getter(row)
        except Exception:
            return None
        return entry if isinstance(entry, dict) else None

    def _resolve_prep_volume(self, row: Mapping[str, Any], persisted_entry: Dict[str, Any] | None) -> float:
        suggested = self._suggested_prep_volume(row)
        if not persisted_entry:
            return suggested
        return self._coerce_nonnegative_float(persisted_entry.get("prep_volume_uL"), suggested)

    def _resolve_source_concentration(self, persisted_entry: Dict[str, Any] | None) -> float:
        if not persisted_entry:
            return 0.0
        return self._coerce_nonnegative_float(persisted_entry.get("source_concentration"), 0.0)

    @staticmethod
    def _coerce_nonnegative_float(value, fallback: float) -> float:
        try:
            coerced = float(value)
        except Exception:
            return float(fallback)
        if not math.isfinite(coerced) or coerced < 0.0:
            return float(fallback)
        return coerced

    def _suggested_prep_volume(self, row: Mapping[str, Any]) -> float:
        required = float(row.get("total_volume_uL", 0.0) or 0.0)
        return required + float(self.dead_volume_spin.value()) + float(self.calibration_extra_spin.value())

    def _apply_suggested_prep_volumes(self):
        for row_index, row in enumerate(self._stock_rows):
            prep_spin = self.table.cellWidget(row_index, self.COL_PREP_VOL)
            if isinstance(prep_spin, QDoubleSpinBox):
                prep_spin.setValue(self._suggested_prep_volume(row))
        self._recompute_all_rows()

    def _recompute_all_rows(self):
        for row_index in range(self.table.rowCount()):
            self._recompute_row(row_index)

    def _recompute_row(self, row_index: int):
        if row_index < 0 or row_index >= len(self._stock_rows):
            return

        row = self._stock_rows[row_index]
        target_conc = float(row.get("stock_concentration", 0.0) or 0.0)
        prep_spin = self.table.cellWidget(row_index, self.COL_PREP_VOL)
        source_spin = self.table.cellWidget(row_index, self.COL_SOURCE_CONC)
        if not isinstance(prep_spin, QDoubleSpinBox) or not isinstance(source_spin, QDoubleSpinBox):
            return

        prep_volume_uL = float(prep_spin.value())
        source_conc = float(source_spin.value())

        stock_item = self.table.item(row_index, self.COL_STOCK_TO_ADD)
        diluent_item = self.table.item(row_index, self.COL_DILUENT_TO_ADD)
        status_item = self.table.item(row_index, self.COL_STATUS)
        if stock_item is None or diluent_item is None or status_item is None:
            return

        def _set_blank(message: str):
            stock_item.setText("")
            diluent_item.setText("")
            status_item.setText(message)

        if source_conc <= 0:
            _set_blank("Enter source concentration")
            return
        if prep_volume_uL <= 0:
            _set_blank("Enter prep volume")
            return
        if source_conc + 1e-12 < target_conc:
            _set_blank("Source concentration must be >= target concentration")
            return

        if abs(source_conc - target_conc) <= 1e-12:
            stock_uL = prep_volume_uL
            diluent_uL = 0.0
        else:
            stock_uL, diluent_uL = self._calculate_dilution(target_conc, source_conc, prep_volume_uL)

        stock_item.setText(self._fmt_num(stock_uL))
        diluent_item.setText(self._fmt_num(diluent_uL))
        status_item.setText("Ready")

    def _calculate_dilution(
        self,
        target_conc: float,
        source_conc: float,
        prep_volume_uL: float,
    ) -> Tuple[float, float]:
        stock_uL = (float(target_conc) / float(source_conc)) * float(prep_volume_uL)
        diluent_uL = float(prep_volume_uL) - stock_uL
        if -1e-9 < diluent_uL < 0:
            diluent_uL = 0.0
        return stock_uL, diluent_uL

    def _collect_stock_prep_snapshot(self) -> List[Dict[str, Any]]:
        snapshot_rows: List[Dict[str, Any]] = []
        for row_index, row in enumerate(self._stock_rows):
            prep_spin = self.table.cellWidget(row_index, self.COL_PREP_VOL)
            source_spin = self.table.cellWidget(row_index, self.COL_SOURCE_CONC)
            if not isinstance(prep_spin, QDoubleSpinBox) or not isinstance(source_spin, QDoubleSpinBox):
                continue
            snapshot_rows.append({
                "stock_id": str(row.get("stock_id", "") or ""),
                "factor_name": str(row.get("factor_name", "") or ""),
                "option_name": str(row.get("option_name", "") or ""),
                "stock_concentration": float(row.get("stock_concentration", 0.0) or 0.0),
                "units": str(row.get("units", "") or ""),
                "prep_volume_uL": float(prep_spin.value()),
                "source_concentration": float(source_spin.value()),
            })
        return snapshot_rows

    def _persist_stock_prep_state(self) -> bool:
        if not self._worksheet_writable:
            return True
        rows = self._collect_stock_prep_snapshot()
        setter = getattr(
            self.experiment_model,
            "save_stock_prep_worksheet",
            None,
        )
        if not callable(setter):
            setter = getattr(self.experiment_model, "set_stock_prep_snapshot", None)
        if callable(setter):
            setter(
                rows,
                dead_volume_extra_uL=float(self.dead_volume_spin.value()),
                calibration_extra_uL=float(self.calibration_extra_spin.value()),
            )
        return True

    def _prompt_stock_prep_save_failure(self, exc: Exception) -> bool:
        message = QMessageBox(self)
        message.setWindowTitle("Save Stock Prep Failed")
        message.setText(
            "Could not save the stock prep worksheet. Execution data was not changed.\n\n"
            f"{exc}"
        )
        retry_button = message.addButton("Retry", QMessageBox.AcceptRole)
        close_button = message.addButton(
            "Close Without Saving",
            QMessageBox.RejectRole,
        )
        message.setDefaultButton(close_button)
        icon_factory = getattr(self.main_window, "make_transparent_icon", None)
        if callable(icon_factory):
            try:
                message.setWindowIcon(icon_factory())
            except Exception:
                pass
        message.exec()
        return message.clickedButton() is retry_button

    def _persist_before_close(self) -> bool:
        if self._close_persist_complete:
            return True
        if not self._worksheet_writable:
            self._close_persist_complete = True
            return True
        while True:
            try:
                self._persist_stock_prep_state()
            except Exception as exc:
                if self._prompt_stock_prep_save_failure(exc):
                    continue
                self._close_persist_complete = True
                return True
            self._close_persist_complete = True
            return True

    def accept(self):
        if not self._persist_before_close():
            return
        super().accept()

    def reject(self):
        if not self._persist_before_close():
            return
        super().reject()

    def closeEvent(self, event):
        if self._close_persist_complete:
            super().closeEvent(event)
            return
        if not self._persist_before_close():
            event.ignore()
            return
        super().closeEvent(event)

    @staticmethod
    def _fmt_num(x) -> str:
        try:
            xv = float(x)
            if abs(xv - round(xv)) < 1e-9:
                return str(int(round(xv)))
            return f"{xv:.2f}".rstrip("0").rstrip(".")
        except Exception:
            return str(x)

class WellPlateWidget(QtWidgets.QGroupBox):
    def __init__(self, main_window, model, controller):
        super().__init__('PLATE')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller
        self.grid_layout = QGridLayout()
        self.well_labels = []
        self._plate_calibration_session_token = None
        self._plate_calibration_dialog = None
        # Set the max height of the widget
        self.setMaximumHeight(800)

        self.model.experiment_loaded.connect(self.on_experiment_loaded)
        self.model.rack_model.gripper_updated.connect(self.gripper_update_handler)
        self.model.well_plate.well_state_changed_signal.connect(self.update_well_colors)
        self.model.well_plate.well_state_changed_signal.connect(
            self.update_start_print_array_button
        )
        self.model.well_plate.clear_all_wells_signal.connect(self.update_well_colors)
        self.model.well_plate.clear_all_wells_signal.connect(
            self.update_start_print_array_button
        )
        self.model.well_plate.plate_format_changed_signal.connect(self.update_grid)
        self.model.well_plate.plate_summary_changed_signal.connect(self._update_plate_summary)
        self.model.rack_model.gripper_updated.connect(self.update_start_print_array_button)
        self.controller.array_state_changed.connect(self.update_start_print_array_button)
        plate_state_signal = getattr(
            self.controller, "plate_calibration_state_changed", None
        )
        if plate_state_signal is not None:
            plate_state_signal.connect(self._on_plate_calibration_state_changed)
        self.init_ui()

    def init_ui(self):
        self.layout = QVBoxLayout()
        self.top_layout = QHBoxLayout()
        self.plate_selection_label = QLabel("Plate Format:")
        self.plate_selection_label.setStyleSheet("color: white;")
        self.plate_selection_label.setAlignment(Qt.AlignRight)
        self.top_layout.addWidget(self.plate_selection_label)
        self.plate_format_value_label = QLabel("")
        self.plate_format_value_label.setStyleSheet("color: white;")
        self.top_layout.addWidget(self.plate_format_value_label)
        self._update_plate_summary(
            self.model.well_plate.get_current_plate_name(),
            self.model.well_plate.get_num_rows(),
            self.model.well_plate.get_num_cols(),
        )
        
        # Create a calibration button
        self.calibration_button = QPushButton("Calibrate Plate", self)
        self.calibration_button.clicked.connect(self.open_calibration_dialog)
        self.top_layout.addWidget(self.calibration_button)
        
        self.bottom_layout = QHBoxLayout()

        self.design_experiment_button = QPushButton("Experiment Editor")
        self.design_experiment_button.clicked.connect(self.open_experiment_designer)
        self.bottom_layout.addWidget(self.design_experiment_button)

        self.stock_prep_button = QPushButton("Prep Stocks")
        self.stock_prep_button.clicked.connect(self.open_stock_prep_dialog)
        self.bottom_layout.addWidget(self.stock_prep_button)

        self.start_print_array_button = QPushButton("Start Array")
        self.start_print_array_button.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
        self.start_print_array_button.setEnabled(False)
        self.start_print_array_button.clicked.connect(self.start_print_array)
        self.bottom_layout.addWidget(self.start_print_array_button)

        self.reagent_selection = QComboBox()
        self._populate_reagent_selection()
        self.reagent_selection.currentIndexChanged.connect(self.update_well_colors)
        self.bottom_layout.addWidget(self.reagent_selection)

        self.layout.addLayout(self.top_layout)
        self.layout.addLayout(self.grid_layout)
        self.layout.addLayout(self.bottom_layout)

        self.setLayout(self.layout)
        self.update_grid()
        self.update_start_print_array_button()

    def _set_array_button_state(self, button, enabled, active_color):
        button.setEnabled(bool(enabled))
        color = self.color_dict[active_color] if enabled else self.color_dict['darker_gray']
        button.setStyleSheet(f"background-color: {color}; color: white;")

    def _loaded_array_control_state(self):
        getter = getattr(self.controller, "get_loaded_array_control_state", None)
        if callable(getter):
            try:
                result = dict(getter() or {})
            except Exception:
                result = {"state": "unavailable"}
            result["state"] = str(result.get("state") or "unavailable")
            return result

        has_head = self.model.rack_model.gripper_printer_head is not None
        if not has_head:
            return {"state": "no_head"}
        state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = state_getter() if callable(state_getter) else "idle"
        return {
            "state": (
                "in_progress" if array_state == "resume_ready" else "not_started"
            )
        }

    def _print_array_terminal_guard(self):
        getter = getattr(self.controller, "get_print_array_terminal_guard", None)
        if callable(getter):
            try:
                result = dict(getter() or {})
            except Exception:
                result = {}
        else:
            result = {}
        return {
            "blocked": bool(result.get("blocked", False)),
            "code": str(result.get("code") or "ok"),
            "plan_state": result.get("plan_state"),
            "message": str(result.get("message") or ""),
        }

    def update_start_print_array_button(self, *_args):
        self.start_print_array_button.setToolTip("")
        terminal_guard = self._print_array_terminal_guard()
        state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = state_getter() if callable(state_getter) else "idle"

        if array_state == "running":
            self.start_print_array_button.setText("Stop After Well")
            self._set_array_button_state(self.start_print_array_button, True, 'dark_red')
            return

        if array_state == "stop_requested":
            self.start_print_array_button.setText("Stop Pending")
            self._set_array_button_state(self.start_print_array_button, False, 'dark_red')
            return

        read_only_view_getter = getattr(
            self.model, "is_read_only_experiment_view_active", None
        )
        if not callable(read_only_view_getter):
            read_only_view_getter = getattr(
                self.model, "is_completed_execution_view_active", None
            )
        if callable(read_only_view_getter) and read_only_view_getter():
            completed_getter = getattr(
                self.model, "is_completed_execution_view_active", None
            )
            completed = bool(callable(completed_getter) and completed_getter())
            self.start_print_array_button.setText(
                "Experiment Complete" if completed else "Experiment Read-Only"
            )
            if completed and bool(terminal_guard.get("blocked")):
                self.start_print_array_button.setToolTip(terminal_guard["message"])
            self._set_array_button_state(
                self.start_print_array_button,
                False,
                'dark_blue',
            )
            return

        if (
            bool(terminal_guard.get("blocked"))
            and terminal_guard.get("code") == "terminal_aborted"
        ):
            self.start_print_array_button.setText("Experiment Aborted")
            self.start_print_array_button.setToolTip(terminal_guard["message"])
            self._set_array_button_state(
                self.start_print_array_button, False, 'dark_blue'
            )
            return

        loaded_array_state = self._loaded_array_control_state().get("state")
        if loaded_array_state == "complete":
            self.start_print_array_button.setText("Array Complete")
            self._set_array_button_state(
                self.start_print_array_button, False, 'dark_blue'
            )
            return

        if (
            bool(terminal_guard.get("blocked"))
            and terminal_guard.get("code") == "terminal_completed"
        ):
            self.start_print_array_button.setText("Experiment Complete")
            self.start_print_array_button.setToolTip(terminal_guard["message"])
            self._set_array_button_state(
                self.start_print_array_button, False, 'dark_blue'
            )
            return

        if loaded_array_state == "no_array":
            self.start_print_array_button.setText("No Array")
            self._set_array_button_state(
                self.start_print_array_button, False, 'dark_blue'
            )
            return

        if loaded_array_state == "unavailable":
            self.start_print_array_button.setText("Array Unavailable")
            self._set_array_button_state(
                self.start_print_array_button, False, 'dark_blue'
            )
            return

        if loaded_array_state == "in_progress":
            self.start_print_array_button.setText("Resume Print")
            self._set_array_button_state(self.start_print_array_button, True, 'dark_blue')
            return

        self.start_print_array_button.setText("Start Array")
        self._set_array_button_state(
            self.start_print_array_button,
            loaded_array_state == "not_started",
            'dark_blue',
        )

    def start_print_array(self):
        read_only_view_getter = getattr(
            self.model, "is_read_only_experiment_view_active", None
        )
        if not callable(read_only_view_getter):
            read_only_view_getter = getattr(
                self.model, "is_completed_execution_view_active", None
            )
        if callable(read_only_view_getter) and read_only_view_getter():
            return

        state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = state_getter() if callable(state_getter) else "idle"

        if array_state == "running":
            self.request_array_soft_stop()
            return

        if array_state == "stop_requested":
            return

        if bool(self._print_array_terminal_guard().get("blocked")):
            return

        loaded_array_state = self._loaded_array_control_state().get("state")
        if loaded_array_state not in {"not_started", "in_progress"}:
            return

        if not self.controller.check_if_all_completed():
            return
        is_resume = loaded_array_state == "in_progress"
        title = "Resume Print Array" if is_resume else "Start Print Array"
        message = "Are you sure you want to resume the print array?" if is_resume else "Are you sure you want to start the print array?"
        response = self.main_window.popup_yes_no(title, message)
        if not self.main_window._is_yes_response(response):
            return

        print_kwargs = {}
        preflight_getter = getattr(self.controller, "get_print_array_imaging_calibration_preflight", None)
        preflight = preflight_getter() if callable(preflight_getter) else {"ok": True, "code": "ok"}
        if not bool((preflight or {}).get("ok")):
            code = str((preflight or {}).get("code") or "")
            message = str((preflight or {}).get("message") or "Applied imaging calibration could not be confirmed.")
            choice_getter = getattr(self.main_window, "popup_choice", None)
            if code in {"missing_record", "stale_design_volume"}:
                if callable(choice_getter):
                    choice = choice_getter(
                        "Applied Calibration Missing",
                        (
                            f"{message}\n\n"
                            "Proceeding may print with droplet counts or concentrations that do not match "
                            "a currently applied imaging calibration."
                        ),
                        ["Proceed without applied calibration", "Cancel"],
                        default="Cancel",
                    )
                    proceed = choice == "Proceed without applied calibration"
                else:
                    proceed = self.main_window._is_yes_response(
                        self.main_window.popup_yes_no(
                            "Applied Calibration Missing",
                            f"{message}\n\nProceed without applied imaging calibration?",
                        )
                    )
                if not proceed:
                    return
                print_kwargs["imaging_calibration_override"] = True
            elif code in {"pulse_width_mismatch", "pressure_mismatch"}:
                if callable(choice_getter):
                    choice = choice_getter(
                        "Print Settings Differ",
                        (
                            f"{message}\n\n"
                            "Choose whether to switch to the applied calibration settings, "
                            "print with the current settings, or cancel."
                        ),
                        [
                            "Switch to applied calibration settings",
                            "Proceed with current settings",
                            "Cancel",
                        ],
                        default="Cancel",
                    )
                else:
                    choice = "Cancel"

                if choice == "Switch to applied calibration settings":
                    applier = getattr(self.controller, "apply_applied_imaging_calibration_print_settings", None)
                    result = (
                        applier((preflight or {}).get("record"))
                        if callable(applier)
                        else {"ok": False, "message": "Controller cannot apply calibration settings."}
                    )
                    if bool((result or {}).get("ok")):
                        self.main_window.popup_message(
                            "Print Settings Changed",
                            (
                                f"{result.get('message', 'Applied calibration print settings.')}\n\n"
                                "Wait for the pressure to settle, then start the print array again."
                            ),
                        )
                    else:
                        self.main_window.popup_message(
                            "Print Settings Not Changed",
                            str((result or {}).get("message") or "Could not apply calibration settings."),
                        )
                    return
                if choice == "Proceed with current settings":
                    print_kwargs["settings_mismatch_override"] = True
                else:
                    return
            else:
                self.main_window.popup_message("Cannot Start Print Array", message)
                return

        refuel_preflight_getter = getattr(self.controller, "get_print_array_refuel_check_preflight", None)
        refuel_preflight = (
            refuel_preflight_getter()
            if callable(refuel_preflight_getter)
            else {"ok": True, "code": "not_required", "message": "", "record": None}
        )
        if not bool((refuel_preflight or {}).get("ok")):
            code = str((refuel_preflight or {}).get("code") or "")
            message = str((refuel_preflight or {}).get("message") or "Manual refuel check could not be confirmed.")
            if code not in PROMPTABLE_MANUAL_REFUEL_CHECK_CODES:
                self.main_window.popup_message("Cannot Start Print Array", message)
                return

            choice_getter = getattr(self.main_window, "popup_choice", None)
            if callable(choice_getter):
                choice = choice_getter(
                    "Manual Refuel Check Required",
                    (
                        f"{message}\n\n"
                        "Choose whether to run the manual refuel check now, "
                        "proceed without a recorded pass, or cancel."
                    ),
                    [
                        "Run manual refuel check now",
                        "Proceed without refuel check",
                        "Cancel",
                    ],
                    default="Cancel",
                )
            else:
                choice = "Cancel"

            if choice == "Run manual refuel check now":
                launcher = getattr(getattr(self.main_window, "pressure_box", None), "manual_refuel_check_after_stream_apply", None)
                if callable(launcher):
                    launcher()
                else:
                    self.main_window.popup_message(
                        "Manual Refuel Check Unavailable",
                        "The manual refuel check launcher is not available.",
                    )
                return

            if choice == "Proceed without refuel check":
                recorder = getattr(self.controller, "record_manual_refuel_check_bypass", None)
                result = (
                    recorder(source="print_array_preflight", reason="operator_bypass")
                    if callable(recorder)
                    else {
                        "ok": False,
                        "message": "Controller cannot record the manual refuel check bypass.",
                    }
                )
                if isinstance(result, dict) and result.get("ok") is False:
                    self.main_window.popup_message(
                        "Manual Refuel Check Bypass Not Recorded",
                        str(result.get("message") or "Could not record the manual refuel check bypass."),
                    )
                    return
                print_kwargs["manual_refuel_check_bypass"] = True
            else:
                return

        dock_context_getter = getattr(self.controller, "get_evap_plate_dock_check_context", None)
        dock_context = (
            dock_context_getter(request_kind="resume" if is_resume else "start")
            if callable(dock_context_getter)
            else {"required": False}
        )
        if bool((dock_context or {}).get("required")):
            response = self.main_window.popup_yes_no(
                str((dock_context or {}).get("title") or "Evaporation Plate Dock Check"),
                str(
                    (dock_context or {}).get("message")
                    or "Confirm the evaporation plate is in the dock position before continuing."
                ),
            )
            if not self.main_window._is_yes_response(response):
                return
            print_kwargs["evap_plate_dock_confirmed"] = True

        self.controller.print_array(**print_kwargs)

    def request_array_soft_stop(self):
        request_stop = getattr(self.controller, "request_array_soft_stop", None)
        if callable(request_stop):
            request_stop()

    def update_grid(self):
        """Update the grid layout to match the selected plate format."""
        self.grid_layout.setSpacing(1)
        self.clear_grid()

        rows, cols = self.model.well_plate.get_plate_dimensions()
        self.well_labels = [[QLabel() for _ in range(cols)] for _ in range(rows)]

        # Column headers
        for col in range(cols):
            hdr = QLabel(str(col + 1))
            hdr.setStyleSheet("color: white;")
            hdr.setAlignment(Qt.AlignCenter)
            self.grid_layout.addWidget(hdr, 0, col + 1)

        # Row headers + wells
        row_labels = list(self.model.well_plate.iter_rows())
        for row in range(rows):
            row_hdr = QLabel(row_labels[row])
            row_hdr.setStyleSheet("color: white;")
            row_hdr.setAlignment(Qt.AlignCenter)
            self.grid_layout.addWidget(row_hdr, row + 1, 0)

        for row in range(rows):
            for col in range(cols):
                label = QLabel()
                label.setStyleSheet("border: 0.5px solid black; border-radius: 4px;")
                label.setAlignment(Qt.AlignCenter)
                self.grid_layout.addWidget(label, row + 1, col + 1)
                self.well_labels[row][col] = label
        if hasattr(self, "reagent_selection"):
            self.update_well_colors()

    def _update_plate_summary(self, name: str, rows: int, cols: int):
        if hasattr(self, "plate_format_value_label"):
            self.plate_format_value_label.setText(f"{name} ({rows}x{cols})")

    def _populate_reagent_selection(self):
        selected_stock_id = self.reagent_selection.currentData()
        blocker = QSignalBlocker(self.reagent_selection)
        try:
            self.reagent_selection.clear()
            for stock_id in self.model.stock_solutions.get_stock_solution_names():
                stock_formatted = self.model.stock_solutions.get_formatted_from_stock_id(stock_id)
                self.reagent_selection.addItem(stock_formatted, userData=stock_id)
            selected_index = self.reagent_selection.findData(selected_stock_id)
            self.reagent_selection.setCurrentIndex(
                selected_index if selected_index >= 0 else 0
            )
        finally:
            del blocker

    def gripper_update_handler(self):
        """Handle when the gripper picks up a new printer head."""
        if self.model.rack_model.gripper_printer_head is not None:
            printer_head = self.model.rack_model.gripper_printer_head
            stock_id = printer_head.get_stock_id()
            find_data = getattr(self.reagent_selection, "findData", None)
            if callable(find_data):
                idx = find_data(stock_id)
            else:
                stock_name = printer_head.get_display_stock_name(new_line=False)
                idx = self.reagent_selection.findText(stock_name)
            # Selection changes normally refresh via currentIndexChanged. Keep
            # pickup to one refresh, including when the stock is already selected.
            with QSignalBlocker(self.reagent_selection):
                self.reagent_selection.setCurrentIndex(idx)
            self.update_well_colors()

    def _suspend_well_plate_repaints(self):
        setter = getattr(self, "setUpdatesEnabled", None)
        if not callable(setter):
            return False
        updates_enabled = getattr(self, "updatesEnabled", None)
        try:
            was_enabled = bool(updates_enabled()) if callable(updates_enabled) else True
            if not was_enabled:
                return False
            setter(False)
        except Exception:
            return False
        return True

    def _resume_well_plate_repaints(self, should_resume):
        if not should_resume:
            return
        try:
            self.setUpdatesEnabled(True)
            self.update()
        except Exception:
            pass

    def _well_display_context(self):
        """Resolve display values shared by full and incremental well refreshes."""
        rows, cols = self.model.well_plate.get_plate_dimensions()
        enable_tooltips = (rows * cols) <= 384
        stock_id = None
        if not self.model.reaction_collection.is_empty():
            stock_index = self.reagent_selection.currentIndex()
            item_data = getattr(self.reagent_selection, "itemData", None)
            if callable(item_data):
                stock_id = item_data(stock_index)
            else:
                stock_formatted = self.reagent_selection.itemText(stock_index)
                stock_id = self.model.stock_solutions.get_stock_id_from_formatted(stock_formatted)
            if stock_id is None:
                print('No reagent selected')
                stock_id = self.model.stock_solutions.get_stock_solution_names()[0]
                find_data = getattr(self.reagent_selection, "findData", None)
                if callable(find_data):
                    idx = find_data(stock_id)
                else:
                    stock_formatted = self.model.stock_solutions.get_formatted_from_stock_id(stock_id)
                    idx = self.reagent_selection.findText(stock_formatted)
                self.reagent_selection.setCurrentIndex(idx)
            max_concentration = self.model.reaction_collection.get_max_droplets(stock_id)
            printer_head = None
            read_only_view_getter = getattr(
                self.model, "is_read_only_experiment_view_active", None
            )
            if not callable(read_only_view_getter):
                read_only_view_getter = getattr(
                    self.model, "is_completed_execution_view_active", None
                )
            if callable(read_only_view_getter) and read_only_view_getter():
                display_heads_getter = getattr(
                    self.model, "get_read_only_experiment_display_heads", None
                )
                if not callable(display_heads_getter):
                    display_heads_getter = getattr(
                        self.model, "get_completed_execution_display_heads", None
                    )
                display_heads = (
                    display_heads_getter()
                    if callable(display_heads_getter)
                    else ()
                )
                printer_head = next(
                    (
                        head for head in display_heads
                        if head.get_stock_id() == stock_id
                    ),
                    None,
                )
            if printer_head is None:
                printer_head = self.model.printer_head_manager.get_printer_head_by_id(stock_id)
            color = printer_head.get_color()
        else:
            max_concentration = 0
            color = 'grey'

        history = getattr(self.model, "get_well_stock_calibration_history", None)
        return {
            "stock_id": stock_id,
            "calibration_history": history(stock_id) if stock_id and callable(history) else {},
            "max_concentration": max_concentration,
            "color": color,
            "enable_tooltips": enable_tooltips,
        }

    def _update_well_label(self, well, context):
        """Apply the current reagent display state to one existing well label."""
        stock_id = context["stock_id"]
        max_concentration = context["max_concentration"]
        color = context["color"]
        enable_tooltips = context["enable_tooltips"]
        label = self.well_labels[well.row_num][well.col-1]
        if well.assigned_reaction:
            concentration = well.assigned_reaction.get_target_droplets_for_stock(stock_id)
            state = well.assigned_reaction.check_stock_complete(stock_id)
            prior = context.get("calibration_history", {}).get(well.well_id)
            suspect = prior and prior["suspect"]
            outline = 'orange' if suspect else 'white' if state else 'black'
            if concentration is not None:
                opacity = (0 if max_concentration <= 0 else
                           min(1.0, max(0.0, concentration / max_concentration)))
                well_color = QtGui.QColor(color)
                well_color.setAlphaF(opacity)
                # QSS interprets rgba(...,1) as 100% opacity, not 1/255.
                # ARGB hex preserves low integer alpha values unambiguously.
                rgba_color = well_color.name(QtGui.QColor.HexArgb)
                label.setStyleSheet(
                    f"background-color: {rgba_color}; border: 1px solid {outline};"
                )
            else:
                label.setStyleSheet(
                    f"background-color: grey; border: 1px solid {outline};"
                )
            if enable_tooltips:
                if "final_concentrations" in context:
                    final_conc = context["final_concentrations"].get(well.well_id)
                else:
                    final_conc = self.model.get_well_stock_final_concentration(well.well_id, stock_id)
                if final_conc is None:
                    conc_text = "n/a"
                else:
                    try:
                        units = self.model.stock_solutions.get_stock_by_id(stock_id).units
                    except Exception:
                        units = ""
                    conc_text = f"{final_conc:.4f} {units}".strip()
                tooltip = (
                    f"Well {well.well_id}\n"
                    f"Target droplets: {int(concentration or 0)}\n"
                    f"Final concentration: {conc_text}"
                )
                if prior and prior.get("prefix"):
                    tooltip += "\nBefore recalibration " + " + ".join(
                        f"{count} × {volume:g} nL" for count, volume in prior["prefix"])
                elif prior:
                    tooltip += f"\nEarlier estimate {prior['volume_nL']:g} nL per ejection"
                if suspect:
                    tooltip += "\nDelivery uncertain. Concentration is an estimate."
                label.setToolTip(tooltip)
            else:
                label.setToolTip("Delivery uncertain" if suspect else "")
        else:
            label.setStyleSheet(
                "background-color: none; border: 1px solid black;"
            )
            if enable_tooltips:
                label.setToolTip(f"Well {well.well_id}\nNo reaction assigned")
            else:
                label.setToolTip("")
        return label

    def _incremental_well(self, args):
        if len(args) != 1 or not isinstance(args[0], str):
            return None
        well_id = args[0].strip()
        if not well_id or well_id.lower() == "all":
            return None
        getter = getattr(self.model.well_plate, "get_well", None)
        well = getter(well_id) if callable(getter) else None
        if well is None:
            return None
        try:
            self.well_labels[well.row_num][well.col - 1]
        except (IndexError, TypeError):
            return None
        return well

    def update_well_colors(self, *_args):
        """Refresh one changed well when possible, otherwise refresh the plate."""
        context = self._well_display_context()
        incremental_well = self._incremental_well(_args)
        if incremental_well is not None:
            label = self._update_well_label(incremental_well, context)
            update = getattr(label, "update", None)
            if callable(update):
                update()
            return

        wells = list(self.model.well_plate.get_all_wells())
        concentrations_getter = getattr(self.model, "get_well_stock_final_concentrations", None)
        if context["enable_tooltips"] and callable(concentrations_getter):
            context["final_concentrations"] = concentrations_getter(
                context["stock_id"],
                (well.well_id for well in wells if well.assigned_reaction),
            )
        resume_repaints = self._suspend_well_plate_repaints()
        try:
            for well in wells:
                self._update_well_label(well, context)
        finally:
            self._resume_well_plate_repaints(resume_repaints)


    def clear_grid(self):
        """Clear the existing grid."""
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def on_plate_selection_changed(self):
        """Deprecated: plate format is configured in Experiment Design dialog."""
        return
    
    def on_experiment_loaded(self):
        """Handle the experiment loaded signal."""
        # Update the options in the reagent selection combobox
        self._populate_reagent_selection()

        self.update_well_colors()
        read_only_view_getter = getattr(
            self.model, "is_read_only_experiment_view_active", None
        )
        if not callable(read_only_view_getter):
            read_only_view_getter = getattr(
                self.model, "is_completed_execution_view_active", None
            )
        read_only_view = bool(
            callable(read_only_view_getter) and read_only_view_getter()
        )
        stock_prep_button = getattr(self, "stock_prep_button", None)
        if stock_prep_button is not None:
            stock_prep_button.setEnabled(True)
        calibration_button = getattr(self, "calibration_button", None)
        if calibration_button is not None:
            calibration_button.setEnabled(not read_only_view)
        if getattr(self, "start_print_array_button", None) is not None:
            self.update_start_print_array_button()
        print('Completed experiment load')

    def open_calibration_dialog(self):
        """
        Function to open the well plate calibration dialog.
        This function will be triggered when the calibration button is pressed.
        """
        # Create an instance of the CalibrationDialog
        read_only_view_getter = getattr(
            self.model, "is_read_only_experiment_view_active", None
        )
        if not callable(read_only_view_getter):
            read_only_view_getter = getattr(
                self.model, "is_completed_execution_view_active", None
            )
        if callable(read_only_view_getter) and read_only_view_getter():
            return
        if self._plate_calibration_session_token is not None:
            self.main_window.popup_message(
                "Plate Calibration Active",
                "Wait for the current plate calibration to finish or cancel it.",
            )
            return False
        installation = self.main_window.popup_choice(
            "Install Plate Before Calibration",
            "Install the calibration plate with all four corner markers, or the "
            "plate of interest, before beginning calibration. No plate-directed "
            "motion will occur until you confirm that the plate is installed.",
            ["Plate is installed", "Cancel"],
            default="Cancel",
        )
        if installation != "Plate is installed":
            return False
        preflight_getter = getattr(
            self.controller, "plate_calibration_entry_preflight", None
        )
        starter = getattr(self.controller, "begin_plate_calibration_entry", None)
        if not callable(preflight_getter) or not callable(starter):
            self.main_window.popup_message(
                "Plate Calibration Unavailable",
                "The guarded plate-calibration entry workflow is unavailable.",
            )
            return False
        preflight = preflight_getter()
        if not preflight.get("allowed"):
            self.main_window.popup_message(
                "Plate Calibration Not Started",
                preflight.get("message", "Plate calibration preflight failed."),
            )
            return False

        manual_first = False
        if not preflight.get("verified"):
            candidate = preflight.get("historical_candidate")
            if candidate:
                choice = self.main_window.popup_choice(
                    "Plate Calibration Requires Verification",
                    "The stored plate position is not currently authorized. You may "
                    "review its existing controlled-calibration evidence without moving, "
                    "or begin a new calibration from safe height.",
                    ["Review Existing Calibration", "Calibrate from Safe Height", "Cancel"],
                    default="Cancel",
                )
                if choice == "Review Existing Calibration":
                    reviewer = getattr(
                        self.main_window, "review_configuration_target", None
                    )
                    if callable(reviewer):
                        reviewer(preflight["target_key"])
                    self.main_window.popup_message(
                        "Calibration Review Complete",
                        "Press Calibrate Plate again if you want to start calibration. "
                        "No motion was issued by the review.",
                    )
                    return False
                if choice != "Calibrate from Safe Height":
                    return False
            else:
                choice = self.main_window.popup_choice(
                    "Unverified Plate Calibration",
                    "The stored plate height is not authorized. Calibration will raise "
                    "to safe Z, travel above the stored top-left XY position, and stop. "
                    "You must manually descend and align the first point.",
                    ["Calibrate from Safe Height", "Cancel"],
                    default="Cancel",
                )
                if choice != "Calibrate from Safe Height":
                    return False
            manual_first = True

        self.calibration_button.setEnabled(False)
        self.calibration_button.setText("Staging Plate Safely...")
        result = starter(manual_first=manual_first)
        if result is False:
            self._reset_plate_calibration_launch_ui()
            return False
        self._plate_calibration_session_token = result["session_token"]
        return True

    def _reset_plate_calibration_launch_ui(self):
        self.calibration_button.setText("Calibrate Plate")
        read_only_getter = getattr(
            self.model, "is_read_only_experiment_view_active", None
        )
        read_only = bool(callable(read_only_getter) and read_only_getter())
        self.calibration_button.setEnabled(not read_only)

    def _on_plate_calibration_state_changed(self, snapshot):
        if not isinstance(snapshot, dict):
            return
        token = snapshot.get("session_token")
        if token != self._plate_calibration_session_token:
            return
        dialog = self._plate_calibration_dialog
        if dialog is not None:
            handler = getattr(dialog, "handle_controller_state", None)
            if callable(handler):
                handler(snapshot)
        state = snapshot.get("state")
        if state in {"manual_first_point", "automatic_points"} and dialog is None:
            QtCore.QTimer.singleShot(
                0,
                lambda expected_token=token: self._open_staged_plate_calibration_dialog(
                    expected_token
                ),
            )
        elif state in {"failed", "cancelled"}:
            self._plate_calibration_session_token = None
            self._reset_plate_calibration_launch_ui()

    def _open_staged_plate_calibration_dialog(self, session_token):
        if (
            session_token != self._plate_calibration_session_token
            or self._plate_calibration_dialog is not None
        ):
            return
        snapshot_getter = getattr(
            self.controller, "_plate_calibration_session_snapshot", None
        )
        snapshot = snapshot_getter() if callable(snapshot_getter) else {}
        if snapshot.get("session_token") != session_token or snapshot.get("state") not in {
            "manual_first_point", "automatic_points"
        }:
            return
        dialog = PlateCalibrationDialog(
            self.main_window,
            self.model,
            self.controller,
            session_token=session_token,
            manual_first=bool(snapshot.get("manual_first")),
        )
        self._plate_calibration_dialog = dialog
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            finisher = getattr(
                self.controller, "finish_plate_calibration_session", None
            )
            if callable(finisher):
                finisher(session_token, accepted=True)
        else:
            cancel = getattr(
                self.controller, "cancel_plate_calibration_entry", None
            )
            if callable(cancel):
                cancel(session_token)
        self._plate_calibration_dialog = None
        self._plate_calibration_session_token = None
        self._reset_plate_calibration_launch_ui()

        if accepted:
            print("Calibration completed successfully.")
            commit = getattr(self.controller, "commit_plate_calibration", None)
            identity_getter = getattr(self.main_window, "request_configuration_identity", None)
            prepare = getattr(self.controller, "prepare_plate_calibration_change", None)
            reviewer = getattr(self.main_window, "review_guarded_configuration_proposal", None)
            if callable(prepare) and callable(reviewer) and getattr(self.controller, "configuration_safety_guard", None) is not None:
                proposal = prepare()
                if not proposal or not reviewer(proposal, title="Save Plate Calibration"):
                    self.model.well_plate.discard_temp_calibrations()
                    self.controller.discard_configuration_capture_evidence(
                        "plate_calibration"
                    )
                    return
                self.model.well_plate.discard_temp_calibrations()
            elif callable(commit) and callable(identity_getter):
                identity = identity_getter(
                    "Save Plate Calibration",
                    f"Save all four corners for plate {self.model.well_plate.get_current_plate_name()}?",
                )
                if identity is None:
                    self.model.well_plate.discard_temp_calibrations()
                    self.controller.discard_configuration_capture_evidence(
                        "plate_calibration"
                    )
                    return
                if not commit(operator=identity[0], reason=identity[1]):
                    self.model.well_plate.discard_temp_calibrations()
                    self.controller.discard_configuration_capture_evidence(
                        "plate_calibration"
                    )
                    return
            else:
                self.model.well_plate.update_calibration_data()

        else:
            print("Calibration was canceled or failed.")
            self.model.well_plate.discard_temp_calibrations()
        return accepted

    def open_experiment_designer(self):
        # dialog = ExperimentDesignDialog(self.main_window, self.model)
        dialog = ExperimentDesignDialog(self.model.experiment_model,self.main_window)
        if hasattr(dialog, "prepare_progress_policy_for_current_design"):
            if not dialog.prepare_progress_policy_for_current_design():
                return
        if dialog.exec():
            print("Experiment file generated and loaded.")

    def open_stock_prep_dialog(self):
        dialog = StockPrepDialog(self.model.experiment_model, self.main_window)
        dialog.exec()

class SimplePositionWidget(QGroupBox):
    home_requested = QtCore.Signal()  # Signal to request homing
    toggle_motor_requested = QtCore.Signal()  # Signal to toggle motor state

    def __init__(self, main_window, model, controller):
        super().__init__('POSITIONS')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller

        self.init_ui()

        # Connect the model's state_updated signal to the update_labels method
        self.model.machine_state_updated.connect(self.update_labels)
        self.model.machine_model.step_size_changed.connect(self.update_step_size)


    def init_ui(self):
        """Initialize the user interface."""
        main_layout = QHBoxLayout()  # Main horizontal layout

        # Create a grid layout for motor positions
        grid_layout = QGridLayout()

        # Add column headers
        motor_label = QLabel('Motor')
        current_label = QLabel('Current')
        target_label = QLabel('Target')
        motor_label.setAlignment(Qt.AlignCenter)
        current_label.setAlignment(Qt.AlignCenter)
        target_label.setAlignment(Qt.AlignCenter)

        grid_layout.addWidget(motor_label, 0, 0)
        grid_layout.addWidget(current_label, 0, 1)
        grid_layout.addWidget(target_label, 0, 2)

        # Labels to display motor positions
        self.labels = {
            'X': {'current': QLabel('0'), 'target': QLabel('0')},
            'Y': {'current': QLabel('0'), 'target': QLabel('0')},
            'Z': {'current': QLabel('0'), 'target': QLabel('0')},
            'P': {'current': QLabel('0'), 'target': QLabel('0')}
        }

        row = 1
        for motor, positions in self.labels.items():
            motor_label = QLabel(motor)
            motor_label.setAlignment(Qt.AlignCenter)
            motor_label.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
            grid_layout.addWidget(motor_label, row, 0)
            grid_layout.addWidget(positions['current'], row, 1)
            grid_layout.addWidget(positions['target'], row, 2)
            positions['current'].setAlignment(Qt.AlignCenter)
            positions['current'].setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
            positions['target'].setAlignment(Qt.AlignCenter)
            positions['target'].setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
            row += 1

        # Create a vertical layout for buttons and spin box
        button_layout = QVBoxLayout()

        fixed_width = 100  # Desired fixed width for the buttons
        fixed_height = 30  # Desired fixed height for the buttons

        # Add Step Size label and spin box
        self.step_size_label = QtWidgets.QLabel("Step Size:")
        self.step_size_label.setFixedHeight(fixed_height)  # Set a fixed height
        self.step_size_label.setFixedWidth(fixed_width)  # Set fixed width
        button_layout.addWidget(self.step_size_label, alignment=Qt.AlignRight)
        self.step_size_input = CustomSpinBox(self.model.machine_model.possible_steps)
        self.step_size_input.setRange(min(self.model.machine_model.possible_steps), max(self.model.machine_model.possible_steps))
        self.step_size_input.setValue(self.model.machine_model.step_size)
        self.step_size_input.setFocusPolicy(QtCore.Qt.NoFocus)
        self.step_size_input.setFixedWidth(fixed_width)  # Set fixed width
        self.step_size_input.setFixedHeight(fixed_height)  # Set a fixed height
        self.step_size_input.valueChangedByStep.connect(self.change_step_size)
        button_layout.addWidget(self.step_size_input, alignment=Qt.AlignRight)

        # Add grid layout and button layout to the main horizontal layout
        main_layout.addLayout(grid_layout)
        main_layout.addLayout(button_layout)

        self.setLayout(main_layout)

    def update_labels(self):
        """Update the labels with the current motor positions."""
        self.labels['X']['current'].setText(str(self.model.machine_model.current_x))
        self.labels['X']['target'].setText(str(self.model.machine_model.target_x))
        self.labels['Y']['current'].setText(str(self.model.machine_model.current_y))
        self.labels['Y']['target'].setText(str(self.model.machine_model.target_y))
        self.labels['Z']['current'].setText(str(self.model.machine_model.current_z))
        self.labels['Z']['target'].setText(str(self.model.machine_model.target_z))
        self.labels['P']['current'].setText(str(self.model.machine_model.current_p))
        self.labels['P']['target'].setText(str(self.model.machine_model.target_p))

    def update_step_size(self, new_step_size):
        """Update the spin box with the new step size."""
        self.step_size_input.setValue(new_step_size)

    def change_step_size(self, steps):
        """Update the model's step size when the spin box value changes."""
        new_step_size = int(self.step_size_input.value())
        self.model.machine_model.set_step_size(new_step_size)

class SpeedProfilesTab(QtWidgets.QWidget):
    """
    A mid-panel maintenance tab for firmware, app updates, MCU logs, and
    MCU task usage. The class name is retained for compatibility with the
    existing MainWindow tab wiring.
    """
    set_axis_maxspeed = QtCore.Signal(int, int)
    set_axis_accel    = QtCore.Signal(int, int)

    def __init__(self, parent, model, controller, color_dict):
        super().__init__(parent)
        self.main_window = parent
        self.model = model
        self.controller = controller
        self.color_dict = color_dict
        self.simulation_mode = bool(
            getattr(
                getattr(self.main_window, "runtime_context", None),
                "is_simulation",
                False,
            )
        )
        self.setObjectName("SpeedProfilesTab")
        self._dfu_manual_session = False 
        self._qualification_window = None
        self._regulator_calibration_window = None

        # Retained for compatibility with older helper slots.
        self._updating = False

        self._build_ui()
        self._connect_model_signals()
        if self.simulation_mode:
            self._apply_simulation_safety()

        # Background to match the rest of the mid-panel
        self.setStyleSheet(f"QWidget#SpeedProfilesTab {{ background-color: {self.color_dict['darker_gray']}; }}")

    def _apply_simulation_safety(self):
        controls = (
            self.firmware_update_button,
            self.app_update_release_candidate_checkbox,
            self.app_update_check_button,
            self.app_update_offline_button,
            self.app_rollback_check_button,
            self.app_rollback_offline_button,
            self.app_update_button,
            self.app_rollback_button,
            self.machine_qualification_button,
            self.regulator_calibration_button,
            self.reset_mcu_button,
        )
        for control in controls:
            control.setEnabled(False)
            control.setToolTip(
                "Unavailable in simulation: physical service and update actions are blocked."
            )
        self.fw_status.setText("Unavailable in simulation.")
        self.app_update_status_label.setText("Unavailable in simulation.")

    # ---------------- UI ----------------

    def _build_ui(self):
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(0)

        actions_panel = QtWidgets.QWidget(self)
        actions_panel.setObjectName("firmwareMaintenanceActions")
        actions_panel.setMinimumWidth(320)
        actions_panel.setMaximumWidth(460)
        actions_v = QtWidgets.QVBoxLayout(actions_panel)
        actions_v.setContentsMargins(0, 0, 0, 0)
        actions_v.setSpacing(10)

        monitor_panel = QtWidgets.QWidget(self)
        monitor_panel.setObjectName("firmwareMaintenanceMonitor")
        monitor_v = QtWidgets.QVBoxLayout(monitor_panel)
        monitor_v.setContentsMargins(0, 0, 0, 0)
        monitor_v.setSpacing(10)

        fw_group = QtWidgets.QGroupBox("Firmware Update")
        fw_group.setObjectName("firmwareUpdateGroup")
        fw_v = QtWidgets.QVBoxLayout(fw_group)

        self.fw_status = QtWidgets.QLabel("Idle")
        self.fw_bar = QtWidgets.QProgressBar()
        self.fw_bar.setRange(0, 100)
        self.fw_bar.setValue(0)

        self.firmware_update_button = QtWidgets.QPushButton("Update Firmware")
        self.firmware_update_button.setStyleSheet("""
                QPushButton:disabled {
                    background-color: #555555;
                    color: #AAAAAA;
                    border: 1px solid #444444;
                }
                """)
        self.firmware_update_button.clicked.connect(self._on_firmware_update_requested)

        fw_v.addWidget(self.fw_status)
        fw_v.addWidget(self.fw_bar)
        fw_v.addWidget(self.firmware_update_button)
        actions_v.addWidget(fw_group)

        app_update_group = QtWidgets.QGroupBox("Application Update")
        app_update_group.setObjectName("applicationUpdateGroup")
        app_update_v = QtWidgets.QVBoxLayout(app_update_group)
        app_update_v.setSpacing(8)

        self.app_update_version_label = QtWidgets.QLabel(self._format_current_app_version_label())
        self.app_update_version_label.setWordWrap(True)
        app_update_v.addWidget(self.app_update_version_label)

        self.app_update_status_label = QtWidgets.QLabel("Check for updates before updating.")
        self.app_update_status_label.setWordWrap(True)
        app_update_v.addWidget(self.app_update_status_label)

        self.app_update_release_candidate_checkbox = QtWidgets.QCheckBox("Include release candidates")
        self.app_update_release_candidate_checkbox.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_update_release_candidate_checkbox.setChecked(False)
        self.app_update_release_candidate_checkbox.toggled.connect(self._on_app_release_candidate_toggled)
        app_update_v.addWidget(self.app_update_release_candidate_checkbox)

        app_button_grid = QtWidgets.QGridLayout()
        app_button_grid.setHorizontalSpacing(8)
        app_button_grid.setVerticalSpacing(8)

        self.app_update_check_button = QtWidgets.QPushButton("Check Updates")
        self.app_update_check_button.setObjectName("appUpdateCheckButton")
        self.app_update_check_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_update_check_button.setToolTip("Check the configured online release channel.")
        self.app_update_check_button.clicked.connect(self._on_app_update_check_requested)

        self.app_update_offline_button = QtWidgets.QPushButton("Install Bundle")
        self.app_update_offline_button.setObjectName("appUpdateOfflineButton")
        self.app_update_offline_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_update_offline_button.setToolTip("Install a support-provided offline update bundle.")
        self.app_update_offline_button.clicked.connect(self._on_offline_app_update_requested)

        self.app_rollback_check_button = QtWidgets.QPushButton("Check Rollback")
        self.app_rollback_check_button.setObjectName("appRollbackCheckButton")
        self.app_rollback_check_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_rollback_check_button.setToolTip("Check the configured rollback target.")
        self.app_rollback_check_button.clicked.connect(self._on_app_rollback_check_requested)

        self.app_rollback_offline_button = QtWidgets.QPushButton("Offline Restore")
        self.app_rollback_offline_button.setObjectName("appRollbackOfflineButton")
        self.app_rollback_offline_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_rollback_offline_button.setToolTip("Restore using a support-provided offline rollback bundle.")
        self.app_rollback_offline_button.clicked.connect(self._on_offline_app_rollback_requested)

        self.app_update_button = QtWidgets.QPushButton("Update App")
        self.app_update_button.setObjectName("appUpdateApplyButton")
        self.app_update_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_update_button.setEnabled(False)
        self.app_update_button.setToolTip("Apply the update found by the last check.")
        self.app_update_button.clicked.connect(self._on_app_update_requested)

        self.app_rollback_button = QtWidgets.QPushButton("Restore Previous")
        self.app_rollback_button.setObjectName("appRollbackApplyButton")
        self.app_rollback_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.app_rollback_button.setEnabled(False)
        self.app_rollback_button.setToolTip("Restore the rollback target found by the last check.")
        self.app_rollback_button.clicked.connect(self._on_app_rollback_requested)

        app_buttons = (
            self.app_update_check_button,
            self.app_update_button,
            self.app_update_offline_button,
            self.app_rollback_check_button,
            self.app_rollback_offline_button,
            self.app_rollback_button,
        )
        for idx, button in enumerate(app_buttons):
            button.setMinimumHeight(30)
            app_button_grid.addWidget(button, idx // 2, idx % 2)
        app_button_grid.setColumnStretch(0, 1)
        app_button_grid.setColumnStretch(1, 1)
        app_update_v.addLayout(app_button_grid)
        actions_v.addWidget(app_update_group)

        service_group = QtWidgets.QGroupBox("Service")
        service_group.setObjectName("serviceGroup")
        service_v = QtWidgets.QVBoxLayout(service_group)

        self.machine_qualification_button = QtWidgets.QPushButton("Machine Qualification...")
        self.machine_qualification_button.setObjectName("machineQualificationButton")
        self.machine_qualification_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.machine_qualification_button.clicked.connect(self._on_machine_qualification_requested)
        service_v.addWidget(self.machine_qualification_button)

        self.regulator_calibration_button = QtWidgets.QPushButton("Regulator Calibration...")
        self.regulator_calibration_button.setObjectName("regulatorCalibrationButton")
        self.regulator_calibration_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.regulator_calibration_button.clicked.connect(self._on_regulator_calibration_requested)
        service_v.addWidget(self.regulator_calibration_button)

        self.reset_mcu_button = QtWidgets.QPushButton("Reset MCU")
        self.reset_mcu_button.setObjectName("resetMcuButton")
        self.reset_mcu_button.setStyleSheet("""
            QPushButton {
                background-color: #FF5555;
                color: #FFFFFF;
                border: 1px solid #FF4444;
            }
            QPushButton:disabled {
                background-color: #555555;
                color: #AAAAAA;
                border: 1px solid #444444;
            }
        """)
        self.reset_mcu_button.clicked.connect(self._on_reset_mcu_requested)
        service_v.addWidget(self.reset_mcu_button)
        actions_v.addWidget(service_group)
        actions_v.addStretch(1)

        self.logs_group = QtWidgets.QGroupBox("Log Messages")
        self.logs_group.setObjectName("logMessagesGroup")
        logs_v = QtWidgets.QVBoxLayout(self.logs_group)

        self.logs_table = QtWidgets.QTableWidget(0, 1, self)
        self.logs_table.setHorizontalHeaderLabels(["Message"])
        self.logs_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.logs_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.logs_table.setAlternatingRowColors(True)
        self.logs_table.verticalHeader().setVisible(False)
        self.logs_table.horizontalHeader().setStretchLastSection(True)
        self.logs_table.setWordWrap(False)
        self.logs_table.setFocusPolicy(QtCore.Qt.NoFocus)
        self.logs_table.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        self.logs_table.setMinimumHeight(240)
        self._log_max_rows = 2000

        logs_v.addWidget(self.logs_table)
        monitor_v.addWidget(self.logs_group, 1)
        self.logs_group.setStyleSheet(
            f"QGroupBox {{ color: #DDD; border: 1px solid #444; margin-top: 6px; }}"
            f"QTableWidget {{ background-color: {self.color_dict['darker_gray']}; }}"
        )

        layout.addWidget(actions_panel, 0, 0)
        layout.addWidget(monitor_panel, 0, 1)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 1)
        layout.setRowStretch(0, 1)
        return

    # ------------- Model <-> View wiring -------------

    def _connect_model_signals(self):
        # Connect DFU signals if the controller exposes them
        if hasattr(self.controller, "dfu_progress"):
            self.controller.dfu_progress.connect(self._on_dfu_progress)
        if hasattr(self.controller, "dfu_stage"):
            self.controller.dfu_stage.connect(self._on_dfu_stage)
        if hasattr(self.controller, "dfu_finished"):
            self.controller.dfu_finished.connect(self._on_dfu_finished)
        # Optional: live log lines
        if hasattr(self.controller, "dfu_output"):
            self.controller.dfu_output.connect(self._on_dfu_output)
        if hasattr(self.controller, "app_update_check_started"):
            self.controller.app_update_check_started.connect(self._on_app_update_check_started)
        if hasattr(self.controller, "app_update_check_finished"):
            self.controller.app_update_check_finished.connect(self._on_app_update_check_finished)

        self.controller.machine.log_message_received.connect(self._on_log_message_received)

    def _pull_initial_values_if_available(self):
        """If the model already exposes current values, reflect them at startup."""
        # We intentionally don't fail if these attributes/methods don't exist.
        speeds = getattr(self.model.machine_model, "current_speeds", None)
        if speeds is None:
            get_speeds = getattr(self.model.machine_model, "get_current_speeds", None)
            if callable(get_speeds):
                speeds = get_speeds()
        if speeds is not None:
            self.on_speeds_changed(speeds)

        accels = getattr(self.model, "current_accelerations", None)
        if accels is None:
            get_accels = getattr(self.model, "get_current_accelerations", None)
            if callable(get_accels):
                accels = get_accels()
        if accels is not None:
            self.on_accels_changed(accels)

    # ---------------- Slots ----------------

    @QtCore.Slot(object)
    def on_speeds_changed(self, speeds: Any):
        """Update spin boxes from a model signal carrying X/Y/Z speeds."""
        boxes = getattr(self, "_speed_boxes", None)
        if not boxes:
            return
        # vals = self._extract_xyz(speeds)
        vals = self.model.machine_model.get_current_speeds()
        if vals is None:
            return
        x, y, z = vals
        self._updating = True
        try:
            for idx, val in enumerate((x, y, z)):
                box = self._speed_boxes[idx]
                # Clamp to UI limits so the control always accepts it
                box.setValue(int(max(self._speed_min, min(self._speed_max, int(val)))))
        finally:
            self._updating = False

    @QtCore.Slot(object)
    def on_accels_changed(self, accels: Any):
        """Update spin boxes from a model signal carrying X/Y/Z accelerations."""
        boxes = getattr(self, "_accel_boxes", None)
        if not boxes:
            return
        # vals = self._extract_xyz(accels)
        vals = self.model.machine_model.get_current_accelerations()
        if vals is None:
            return
        x, y, z = vals
        self._updating = True
        try:
            for idx, val in enumerate((x, y, z)):
                box = self._accel_boxes[idx]
                box.setValue(int(max(self._acc_min, min(self._acc_max, int(val)))))
        finally:
            self._updating = False

    @QtCore.Slot(str)
    def _on_log_message_received(self, text: str):
        self._append_log_line(text)

    # === Table appender with cap & autoscroll ===
    def _append_log_line(self, text: str):
        if not text:
            return
        # Cap the rows (remove oldest if needed)
        rowcount = self.logs_table.rowCount()
        if rowcount >= self._log_max_rows:
            # remove top chunk to avoid O(n) per message; drop 50 at once
            for _ in range(50):
                if self.logs_table.rowCount() == 0:
                    break
                self.logs_table.removeRow(0)

        row = self.logs_table.rowCount()
        self.logs_table.insertRow(row)
        item = QtWidgets.QTableWidgetItem(text)
        item.setFlags(QtCore.Qt.ItemIsEnabled)
        self.logs_table.setItem(row, 0, item)
        # Ensure view stays scrolled to latest
        self.logs_table.scrollToBottom()

    # ---------- DFU UI handlers ----------
    @QtCore.Slot()
    def _on_firmware_update_requested(self):
        # Lock the button and change its text
        self.firmware_update_button.setEnabled(False)
        self.firmware_update_button.setText("Updating…")
        # Indeterminate bar while the worker spins up
        self.fw_bar.setRange(0, 0)
        self.fw_status.setText("Starting…")

        manual = sys.platform.startswith("win")
        self._dfu_manual_session = manual

        if manual:
            msg = (
                "The legacy machine requires MANUAL DFU mode.\n\n"
                "Before clicking Yes:\n"
                "  1) Connect the MCU board to this computer via USB.\n"
                "  2) Place the jumper on the BOOT0/BOOT pins (BOOT0 = 1).\n"
                "  3) Press and release the RESET button on the MCU board.\n\n"
                "Then click Yes to start flashing."
            )
            response = self.main_window.popup_yes_no("Enter DFU Mode (Manual)", msg)
            if not self.main_window._is_yes_response(response):
                # user cancelled -> restore UI
                self.fw_bar.setRange(0, 100)
                self.fw_bar.setValue(0)
                self.fw_status.setText("Cancelled.")
                self.firmware_update_button.setEnabled(True)
                self.firmware_update_button.setText("Update Firmware")
                self._dfu_manual_session = False
                return
            
        # Kick the controller
        if hasattr(self.controller, "start_firmware_update"):
            print("[View] Starting firmware update...")
            self.controller.start_firmware_update(manual = self._dfu_manual_session)
        else:
            self.fw_status.setText("Controller does not support firmware update.")
            self.fw_bar.setRange(0, 100)
            self.fw_bar.setValue(0)
            self.firmware_update_button.setEnabled(True)
            self.firmware_update_button.setText("Update Firmware")
            self._dfu_manual_session = False
        # elif hasattr(self.controller, "update_firmware"):
        #     self.fw_status.setText("Running (UI will freeze)…")
        #     self.controller.update_firmware()

    @QtCore.Slot()
    def _on_app_update_requested(self):
        self.main_window.request_app_update()

    @QtCore.Slot()
    def _on_app_rollback_requested(self):
        self.main_window.request_app_rollback()

    @QtCore.Slot()
    def _on_app_update_check_requested(self):
        release_channel = self._selected_app_update_release_channel()
        self._app_update_check_mode = "release_candidate" if release_channel == "release_candidate" else "online"
        if not self.main_window.request_app_update_check(release_channel=release_channel):
            self._app_update_check_mode = ""

    @QtCore.Slot()
    def _on_offline_app_update_requested(self):
        self._app_update_check_mode = "offline"
        if not self.main_window.request_offline_app_update():
            self._app_update_check_mode = ""

    @QtCore.Slot()
    def _on_app_rollback_check_requested(self):
        self._app_update_check_mode = "rollback"
        if not self.main_window.request_app_rollback_check():
            self._app_update_check_mode = ""

    @QtCore.Slot()
    def _on_offline_app_rollback_requested(self):
        self._app_update_check_mode = "offline_rollback"
        if not self.main_window.request_offline_app_rollback():
            self._app_update_check_mode = ""

    def _format_current_app_version_label(self):
        getter = getattr(self.controller, "get_app_version", None)
        version = ""
        if callable(getter):
            try:
                version = str(getter() or "").strip()
            except Exception:
                version = ""
        return f"Current version: {version or 'unknown'}"

    def _selected_app_update_release_channel(self):
        checkbox = getattr(self, "app_update_release_candidate_checkbox", None)
        if checkbox is not None and checkbox.isChecked():
            return "release_candidate"
        return "stable"

    def _app_update_action_style(self):
        color = "#1b75bb"
        if isinstance(getattr(self, "color_dict", None), dict):
            color = self.color_dict.get("light_blue", color)
        return f"background-color: {color}; color: white;"

    def _set_app_action_highlight(self, button, active):
        if button is not None:
            button.setStyleSheet(self._app_update_action_style() if active else "")

    def _clear_app_action_highlights(self):
        self._set_app_action_highlight(getattr(self, "app_update_button", None), False)
        self._set_app_action_highlight(getattr(self, "app_rollback_button", None), False)

    @QtCore.Slot(bool)
    def _on_app_release_candidate_toggled(self, checked=False):
        self._clear_app_action_highlights()
        update_button = getattr(self, "app_update_button", None)
        if update_button is not None:
            update_button.setEnabled(False)
        rollback_button = getattr(self, "app_rollback_button", None)
        if rollback_button is not None:
            rollback_button.setEnabled(False)
        status_label = getattr(self, "app_update_status_label", None)
        if status_label is not None:
            status_label.setText("Check for updates before updating.")

    @QtCore.Slot()
    def _on_app_update_check_started(self):
        self._clear_app_action_highlights()
        mode = str(getattr(self, "_app_update_check_mode", "") or "")
        if mode == "offline_rollback":
            self.app_update_status_label.setText("Checking offline rollback bundle...")
        elif mode == "rollback":
            self.app_update_status_label.setText("Checking rollback target...")
        elif mode == "offline":
            self.app_update_status_label.setText("Checking offline bundle...")
        elif mode == "release_candidate":
            self.app_update_status_label.setText("Checking release candidate updates...")
        else:
            self.app_update_status_label.setText("Checking for updates...")
        self.app_update_check_button.setEnabled(False)
        candidate_checkbox = getattr(self, "app_update_release_candidate_checkbox", None)
        if candidate_checkbox is not None:
            candidate_checkbox.setEnabled(False)
        offline_button = getattr(self, "app_update_offline_button", None)
        if offline_button is not None:
            offline_button.setEnabled(False)
        rollback_check_button = getattr(self, "app_rollback_check_button", None)
        if rollback_check_button is not None:
            rollback_check_button.setEnabled(False)
        rollback_offline_button = getattr(self, "app_rollback_offline_button", None)
        if rollback_offline_button is not None:
            rollback_offline_button.setEnabled(False)
        self.app_update_button.setEnabled(False)
        rollback_button = getattr(self, "app_rollback_button", None)
        if rollback_button is not None:
            rollback_button.setEnabled(False)

    @QtCore.Slot(object)
    def _on_app_update_check_finished(self, result):
        self._clear_app_action_highlights()
        self.app_update_check_button.setEnabled(True)
        candidate_checkbox = getattr(self, "app_update_release_candidate_checkbox", None)
        if candidate_checkbox is not None:
            candidate_checkbox.setEnabled(True)
        offline_button = getattr(self, "app_update_offline_button", None)
        if offline_button is not None:
            offline_button.setEnabled(True)
        rollback_check_button = getattr(self, "app_rollback_check_button", None)
        if rollback_check_button is not None:
            rollback_check_button.setEnabled(True)
        rollback_offline_button = getattr(self, "app_rollback_offline_button", None)
        if rollback_offline_button is not None:
            rollback_offline_button.setEnabled(True)
        self._app_update_check_mode = ""
        status = str(getattr(result, "status", "") or "")
        message = str(getattr(result, "message", "") or "Update check finished.")

        if status == "update_available":
            behind_count = int(getattr(result, "behind_count", 0) or 0)
            self.app_update_status_label.setText(message)
            blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
            blockers = blockers_getter() if callable(blockers_getter) else []
            can_update = not blockers
            self.app_update_button.setEnabled(can_update)
            self._set_app_action_highlight(self.app_update_button, can_update)
            rollback_button = getattr(self, "app_rollback_button", None)
            if rollback_button is not None:
                rollback_button.setEnabled(False)
                self._set_app_action_highlight(rollback_button, False)
            commits = [str(commit) for commit in getattr(result, "commits", ()) if str(commit).strip()]
            details = [message]
            if str(getattr(result, "update_source", "") or "") == "offline":
                details.append("Source: Offline bundle")
                offline_manifest_path = str(getattr(result, "offline_manifest_path", "") or "")
                if offline_manifest_path:
                    details.append(f"Manifest: {offline_manifest_path}")
            target_release_version = str(getattr(result, "target_release_version", "") or "")
            release_summary = str(getattr(result, "release_summary", "") or "")
            rollback_version = str(getattr(result, "rollback_version", "") or "")
            release_notes = [
                str(note)
                for note in getattr(result, "release_notes", ())
                if str(note).strip()
            ]
            if target_release_version:
                details.append(f"Release: {target_release_version}")
            if (
                str(getattr(result, "update_source", "") or "") != "offline"
                and is_release_candidate_version(target_release_version)
            ):
                details.append("Release candidate: support-guided test release")
            if release_summary:
                details.append(f"Summary: {release_summary}")
            if release_notes:
                details.append("")
                details.append("Release notes:")
                details.extend(f"- {note}" for note in release_notes)
            if rollback_version:
                details.append(f"Rollback: {rollback_version}")
            if behind_count:
                details.append(f"Pending commits: {behind_count}")
            if commits:
                details.append("")
                details.extend(f"- {commit}" for commit in commits[:10])
                if len(commits) > 10:
                    details.append(f"- ...and {len(commits) - 10} more")
            self.main_window.popup_message("Updates Available", "\n".join(details))
            return

        if status == "rollback_available":
            self.app_update_status_label.setText(message)
            self.app_update_button.setEnabled(False)
            blockers_getter = getattr(self.controller, "get_app_update_blockers", None)
            blockers = blockers_getter() if callable(blockers_getter) else []
            rollback_button = getattr(self, "app_rollback_button", None)
            if rollback_button is not None:
                can_rollback = not blockers and not bool(
                    getattr(result, "legacy_support_required", False)
                )
                rollback_button.setEnabled(can_rollback)
                self._set_app_action_highlight(rollback_button, can_rollback)

            details = [message]
            if str(getattr(result, "update_source", "") or "") == "offline":
                details.append("Source: Offline rollback bundle")
                offline_manifest_path = str(getattr(result, "offline_manifest_path", "") or "")
                if offline_manifest_path:
                    details.append(f"Manifest: {offline_manifest_path}")
            else:
                details.append("Source: Configured release rollback target")
            before_release = str(getattr(result, "before_release_version", "") or "")
            after_release = str(
                getattr(result, "after_release_version", "")
                or getattr(result, "target_release_version", "")
                or ""
            )
            if before_release or after_release:
                details.append(f"Rollback: {before_release or 'unknown'} -> {after_release or 'unknown'}")
            target_release_version = str(getattr(result, "target_release_version", "") or "")
            target_release_tag = str(getattr(result, "target_release_tag", "") or "")
            release_summary = str(getattr(result, "release_summary", "") or "")
            release_notes = [
                str(note)
                for note in getattr(result, "release_notes", ())
                if str(note).strip()
            ]
            if target_release_version:
                details.append(f"Release: {target_release_version}")
            if target_release_tag:
                details.append(f"Tag: {target_release_tag}")
            if release_summary:
                details.append(f"Summary: {release_summary}")
            if release_notes:
                details.append("")
                details.append("Release notes:")
                details.extend(f"- {note}" for note in release_notes)
            self.main_window.popup_message("Rollback Available", "\n".join(details))
            return

        self.app_update_button.setEnabled(False)
        rollback_button = getattr(self, "app_rollback_button", None)
        if rollback_button is not None:
            rollback_button.setEnabled(False)
        self.app_update_status_label.setText(message)

    @QtCore.Slot()
    def _on_machine_qualification_requested(self):
        window = getattr(self, "_qualification_window", None)
        if window is not None:
            try:
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                self._qualification_window = None

        from QualificationView import MachineQualificationWindow

        self._qualification_window = MachineQualificationWindow(self.main_window, self.controller)
        self._qualification_window.destroyed.connect(
            lambda *_args: setattr(self, "_qualification_window", None)
        )
        self._qualification_window.show()
        self._qualification_window.raise_()
        self._qualification_window.activateWindow()

    @QtCore.Slot()
    def _on_regulator_calibration_requested(self):
        window = getattr(self, "_regulator_calibration_window", None)
        if window is not None:
            try:
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                self._regulator_calibration_window = None

        from RegulatorCalibrationWindow import RegulatorCalibrationWindow

        self._regulator_calibration_window = RegulatorCalibrationWindow(
            self.main_window,
            self.model,
            self.controller,
        )
        self._regulator_calibration_window.destroyed.connect(
            lambda *_args: setattr(self, "_regulator_calibration_window", None)
        )
        self._regulator_calibration_window.show()
        self._regulator_calibration_window.raise_()
        self._regulator_calibration_window.activateWindow()

    @QtCore.Slot()
    def _on_reset_mcu_requested(self):
        # Confirm with the user
        response = self.main_window.popup_yes_no("Reset MCU","Are you sure you want to reset the microcontroller unit (MCU)? This will interrupt any ongoing operations.")
        if self.main_window._is_yes_response(response):
            if hasattr(self.controller, "reset_mcu_board"):
                self.controller.reset_mcu_board()
            else:
                self.main_window.popup_message("Reset MCU","The controller does not support MCU reset.")

    @QtCore.Slot(int)
    def _on_dfu_progress(self, p):
        if self.fw_bar.maximum() == 0:
            self.fw_bar.setRange(0, 100)  # switch from indeterminate
        self.fw_bar.setValue(max(0, min(100, p)))

    @QtCore.Slot(str)
    def _on_dfu_stage(self, msg):
        self.fw_status.setText(msg)

    @QtCore.Slot(bool, str)
    def _on_dfu_finished(self, ok, msg):
        # Restore button & show result
        self.fw_status.setText(("✅ " if ok else "❌ ") + msg)
        self.fw_bar.setRange(0, 100)
        self.fw_bar.setValue(100 if ok else 0)
        self.firmware_update_button.setEnabled(True)
        self.firmware_update_button.setText("Update Firmware")

        # --- manual DFU exit prompt ---
        if ok and getattr(self, "_dfu_manual_session", False):
            self.main_window.popup_message(
                "Exit DFU Mode (Manual)",
                "Firmware upload complete.\n\n"
                "Now:\n"
                "  1) REMOVE the BOOT0/BOOT jumper (BOOT0 = 0)\n"
                "  2) Press and release RESET to boot the new firmware."
            )
        self._dfu_manual_session = False

    @QtCore.Slot(str)
    def _on_dfu_output(self, line):
        # Optional: surface raw dfu-util output somewhere if you want
        # print('DFU:', line)
        self._append_log_line(line)
        # pass
    # ---------------- Emitters ----------------

    def _mk_speed_handler(self, axis_idx: int):
        def _handler(value: int):
            if self._updating:
                return
            self.set_axis_maxspeed.emit(axis_idx, int(value))
        return _handler

    def _mk_accel_handler(self, axis_idx: int):
        def _handler(value: int):
            if self._updating:
                return
            self.set_axis_accel.emit(axis_idx, int(value))
        return _handler

    # ---------------- Helpers ----------------

    @staticmethod
    def _extract_xyz(payload: Any) -> Optional[tuple[int, int, int]]:
        """
        Accepts:
          - Sequence/tuple/list like [x, y, z]
          - Mapping/dict with keys 'x','y','z' (case-insensitive)
          - Mapping/dict with 0,1,2
        Returns (x,y,z) or None.
        """
        if payload is None:
            return None

        # Sequence
        if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
            if len(payload) >= 3:
                try:
                    return int(payload[0]), int(payload[1]), int(payload[2])
                except Exception:
                    return None

        # Mapping
        if isinstance(payload, Mapping):
            # common lowercase keys
            keys = {k.lower(): k for k in payload.keys()}
            def _get(k, fallback=None):
                if k in keys:
                    return payload[keys[k]]
                return fallback
            try:
                x = _get('x', payload.get(0))
                y = _get('y', payload.get(1))
                z = _get('z', payload.get(2))
                if x is None or y is None or z is None:
                    return None
                return int(x), int(y), int(z)
            except Exception:
                return None

        return None

class PreprogrammedSequencesTab(QtWidgets.QWidget):
    def __init__(self, main_window, model, controller, color_dict):
        super().__init__()
        self.main_window = main_window
        self.model = model
        self.controller = controller
        self.color_dict = color_dict

        self._auto_switch_threshold_s = 2.0
        self._switched_to_well_plate = False

        self._build_ui()
        self._wire_signals()
        self._set_state("idle")

    def _build_ui(self):
        self.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(12)

        # --- Delay / Countdown row ---
        top = QtWidgets.QGroupBox("Start Delay")
        top_layout = QtWidgets.QGridLayout(top)

        top_layout.addWidget(QtWidgets.QLabel("Delay before start (s):"), 0, 0)
        self.delay_spin = QtWidgets.QDoubleSpinBox()
        self.delay_spin.setRange(0, 120)
        self.delay_spin.setDecimals(1)
        self.delay_spin.setSingleStep(0.5)
        self.delay_spin.setValue(5.0)
        self.delay_spin.setFocusPolicy(QtCore.Qt.NoFocus)
        top_layout.addWidget(self.delay_spin, 0, 1)

        self.countdown_label = QtWidgets.QLabel("Ready")
        f = self.countdown_label.font()
        f.setPointSize(14)
        f.setBold(True)
        self.countdown_label.setFont(f)
        self.countdown_label.setAlignment(Qt.AlignCenter)
        top_layout.addWidget(self.countdown_label, 1, 0, 1, 2)

        self.cancel_btn = QtWidgets.QPushButton("Cancel Countdown")
        self.cancel_btn.setFocusPolicy(QtCore.Qt.NoFocus)
        self.cancel_btn.clicked.connect(self.controller.cancel_preprogrammed_sequence)
        top_layout.addWidget(self.cancel_btn, 2, 0, 1, 2)

        outer.addWidget(top)

        # --- Sequences list ---
        seq_box = QtWidgets.QGroupBox("Preprogrammed Sequences")
        seq_layout = QtWidgets.QGridLayout(seq_box)
        seq_layout.setColumnStretch(0, 1)
        seq_layout.setColumnStretch(1, 0)

        # 1) Pickup slot -> imager -> return
        self.pickup_btn = QtWidgets.QPushButton("Pickup Slot → Imager → Return")
        self.pickup_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        self.pickup_slot_spin = QtWidgets.QSpinBox()
        self.pickup_slot_spin.setRange(1, 4)
        self.pickup_slot_spin.setValue(1)
        self.pickup_slot_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        seq_layout.addWidget(self.pickup_btn,        0, 0)
        seq_layout.addWidget(QtWidgets.QLabel("Slot:"), 0, 1)
        seq_layout.addWidget(self.pickup_slot_spin,  0, 2)

        # 2) LED on -> wait -> off
        self.led_btn = QtWidgets.QPushButton("LED On → Wait → LED Off")
        self.led_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        self.led_wait_spin = QtWidgets.QDoubleSpinBox()
        self.led_wait_spin.setRange(0.1, 120.0)
        self.led_wait_spin.setDecimals(1)
        self.led_wait_spin.setSingleStep(0.5)
        self.led_wait_spin.setValue(5.0)
        self.led_wait_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        seq_layout.addWidget(self.led_btn,           1, 0)
        seq_layout.addWidget(QtWidgets.QLabel("On-time (s):"), 1, 1)
        seq_layout.addWidget(self.led_wait_spin,     1, 2)

        # 3) Imager -> plate -> imager
        self.move_btn = QtWidgets.QPushButton("Imager → Plate → Imager")
        self.move_btn.setFocusPolicy(QtCore.Qt.NoFocus)
        seq_layout.addWidget(self.move_btn,          2, 0, 1, 3)

        # 4) Snake grid droplet print
        self.grid_btn = QtWidgets.QPushButton("Snake Grid: Print Droplets")
        self.grid_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        # params widget so we don't fight the grid columns
        grid_params = QtWidgets.QWidget()
        grid_params_layout = QtWidgets.QHBoxLayout(grid_params)
        grid_params_layout.setContentsMargins(0, 0, 0, 0)
        grid_params_layout.setSpacing(8)

        self.grid_rows_spin = QtWidgets.QSpinBox()
        self.grid_rows_spin.setRange(1, 200)
        self.grid_rows_spin.setValue(5)
        self.grid_rows_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.grid_cols_spin = QtWidgets.QSpinBox()
        self.grid_cols_spin.setRange(1, 200)
        self.grid_cols_spin.setValue(5)
        self.grid_cols_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.grid_step_spin = QtWidgets.QSpinBox()
        self.grid_step_spin.setRange(0, 500000)
        self.grid_step_spin.setValue(50)
        self.grid_step_spin.setSingleStep(10)
        self.grid_step_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.grid_droplets_spin = QtWidgets.QSpinBox()
        self.grid_droplets_spin.setRange(1, 10000)
        self.grid_droplets_spin.setValue(1)
        self.grid_droplets_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        grid_params_layout.addWidget(QtWidgets.QLabel("Rows:"))
        grid_params_layout.addWidget(self.grid_rows_spin)
        grid_params_layout.addWidget(QtWidgets.QLabel("Cols:"))
        grid_params_layout.addWidget(self.grid_cols_spin)
        grid_params_layout.addWidget(QtWidgets.QLabel("Step (steps):"))
        grid_params_layout.addWidget(self.grid_step_spin)
        grid_params_layout.addWidget(QtWidgets.QLabel("Droplets/spot:"))
        grid_params_layout.addWidget(self.grid_droplets_spin)
        grid_params_layout.addStretch(1)

        # Add to the sequences grid layout
        seq_layout.addWidget(self.grid_btn,    3, 0)
        seq_layout.addWidget(grid_params,      3, 1, 1, 2)

        # 5) Droplet walk +Y (1,2,3,...)
        self.walk_btn = QtWidgets.QPushButton("Droplet Walk +Y (1,2,3,...)")
        self.walk_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        walk_params = QtWidgets.QWidget()
        walk_layout = QtWidgets.QHBoxLayout(walk_params)
        walk_layout.setContentsMargins(0, 0, 0, 0)
        walk_layout.setSpacing(8)

        self.walk_nspots_spin = QtWidgets.QSpinBox()
        self.walk_nspots_spin.setRange(1, 500)
        self.walk_nspots_spin.setValue(8)
        self.walk_nspots_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.walk_stepy_spin = QtWidgets.QSpinBox()
        self.walk_stepy_spin.setRange(0, 500000)
        self.walk_stepy_spin.setValue(50)
        self.walk_stepy_spin.setSingleStep(5)
        self.walk_stepy_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.walk_start_spin = QtWidgets.QSpinBox()
        self.walk_start_spin.setRange(1, 10000)
        self.walk_start_spin.setValue(1)
        self.walk_start_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.walk_inc_spin = QtWidgets.QSpinBox()
        self.walk_inc_spin.setRange(0, 10000)
        self.walk_inc_spin.setValue(1)
        self.walk_inc_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        walk_layout.addWidget(QtWidgets.QLabel("Spots:"))
        walk_layout.addWidget(self.walk_nspots_spin)
        walk_layout.addWidget(QtWidgets.QLabel("ΔY (steps):"))
        walk_layout.addWidget(self.walk_stepy_spin)
        walk_layout.addWidget(QtWidgets.QLabel("Start droplets:"))
        walk_layout.addWidget(self.walk_start_spin)
        walk_layout.addWidget(QtWidgets.QLabel("+ per spot:"))
        walk_layout.addWidget(self.walk_inc_spin)
        walk_layout.addStretch(1)

        seq_layout.addWidget(self.walk_btn, 4, 0)
        seq_layout.addWidget(walk_params, 4, 1, 1, 2)

        # --- Bridge & Pull sequence ---
        self.bridge_pull_btn = QtWidgets.QPushButton("Bridge & Pull +Y (Target → Payload)")
        self.bridge_pull_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        bridge_params = QtWidgets.QWidget()
        bridge_layout = QtWidgets.QHBoxLayout(bridge_params)
        bridge_layout.setContentsMargins(0, 0, 0, 0)
        bridge_layout.setSpacing(8)

        self.payload_droplets_spin = QtWidgets.QSpinBox()
        self.payload_droplets_spin.setRange(1, 10000)
        self.payload_droplets_spin.setValue(5)
        self.payload_droplets_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.target_droplets_spin = QtWidgets.QSpinBox()
        self.target_droplets_spin.setRange(1, 10000)
        self.target_droplets_spin.setValue(10)
        self.target_droplets_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.separation_steps_spin = QtWidgets.QSpinBox()
        self.separation_steps_spin.setRange(0, 500000)
        self.separation_steps_spin.setValue(100)
        self.separation_steps_spin.setSingleStep(10)
        self.separation_steps_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        self.bridge_spacing_steps_spin = QtWidgets.QSpinBox()
        self.bridge_spacing_steps_spin.setRange(1, 500000)
        self.bridge_spacing_steps_spin.setValue(10)
        self.bridge_spacing_steps_spin.setSingleStep(5)
        self.bridge_spacing_steps_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        bridge_layout.addWidget(QtWidgets.QLabel("Payload droplets:"))
        bridge_layout.addWidget(self.payload_droplets_spin)
        bridge_layout.addWidget(QtWidgets.QLabel("Target droplets:"))
        bridge_layout.addWidget(self.target_droplets_spin)
        bridge_layout.addWidget(QtWidgets.QLabel("Separation +Y (steps):"))
        bridge_layout.addWidget(self.separation_steps_spin)
        bridge_layout.addWidget(QtWidgets.QLabel("Bridge spacing (steps):"))
        bridge_layout.addWidget(self.bridge_spacing_steps_spin)
        bridge_layout.addStretch(1)

        # pick a row index that doesn't collide with your existing ones
        row = 5
        seq_layout.addWidget(self.bridge_pull_btn, row, 0)
        seq_layout.addWidget(bridge_params,       row, 1, 1, 2)

        # --- Bridge & Pull x3 (single payload, 3 steps) ---
        self.bridge3_btn = QtWidgets.QPushButton("Bridge & Pull x3 +Y (Target → Payload)")
        self.bridge3_btn.setFocusPolicy(QtCore.Qt.NoFocus)

        bridge3_params = QtWidgets.QWidget()
        bridge3_grid = QtWidgets.QGridLayout(bridge3_params)
        bridge3_grid.setContentsMargins(0, 0, 0, 0)
        bridge3_grid.setHorizontalSpacing(10)
        bridge3_grid.setVerticalSpacing(6)

        # Payload (only once)
        self.bridge3_payload_spin = QtWidgets.QSpinBox()
        self.bridge3_payload_spin.setRange(1, 10000)
        self.bridge3_payload_spin.setValue(5)
        self.bridge3_payload_spin.setFocusPolicy(QtCore.Qt.NoFocus)

        bridge3_grid.addWidget(QtWidgets.QLabel("Payload droplets (start):"), 0, 0)
        bridge3_grid.addWidget(self.bridge3_payload_spin,                     0, 1)

        # Helper to make step rows
        def _make_step_controls(default_target=10, default_sep=200, default_spacing=50):
            t = QtWidgets.QSpinBox()
            t.setRange(1, 10000)
            t.setValue(default_target)
            t.setFocusPolicy(QtCore.Qt.NoFocus)

            sep = QtWidgets.QSpinBox()
            sep.setRange(0, 500000)
            sep.setValue(default_sep)
            sep.setSingleStep(10)
            sep.setFocusPolicy(QtCore.Qt.NoFocus)

            sp = QtWidgets.QSpinBox()
            sp.setRange(1, 500000)
            sp.setValue(default_spacing)
            sp.setSingleStep(5)
            sp.setFocusPolicy(QtCore.Qt.NoFocus)
            return t, sep, sp

        # Headers
        bridge3_grid.addWidget(QtWidgets.QLabel(""),                  1, 0)
        bridge3_grid.addWidget(QtWidgets.QLabel("Target droplets"),   1, 1)
        bridge3_grid.addWidget(QtWidgets.QLabel("Separation +Y"),     1, 2)
        bridge3_grid.addWidget(QtWidgets.QLabel("Bridge spacing"),    1, 3)

        # Step 1
        self.bridge3_t1_spin, self.bridge3_sep1_spin, self.bridge3_sp1_spin = _make_step_controls()
        bridge3_grid.addWidget(QtWidgets.QLabel("Step 1:"), 2, 0)
        bridge3_grid.addWidget(self.bridge3_t1_spin,       2, 1)
        bridge3_grid.addWidget(self.bridge3_sep1_spin,     2, 2)
        bridge3_grid.addWidget(self.bridge3_sp1_spin,      2, 3)

        # Step 2
        self.bridge3_t2_spin, self.bridge3_sep2_spin, self.bridge3_sp2_spin = _make_step_controls()
        bridge3_grid.addWidget(QtWidgets.QLabel("Step 2:"), 3, 0)
        bridge3_grid.addWidget(self.bridge3_t2_spin,       3, 1)
        bridge3_grid.addWidget(self.bridge3_sep2_spin,     3, 2)
        bridge3_grid.addWidget(self.bridge3_sp2_spin,      3, 3)

        # Step 3
        self.bridge3_t3_spin, self.bridge3_sep3_spin, self.bridge3_sp3_spin = _make_step_controls()
        bridge3_grid.addWidget(QtWidgets.QLabel("Step 3:"), 4, 0)
        bridge3_grid.addWidget(self.bridge3_t3_spin,       4, 1)
        bridge3_grid.addWidget(self.bridge3_sep3_spin,     4, 2)
        bridge3_grid.addWidget(self.bridge3_sp3_spin,      4, 3)

        # Add into the sequences grid layout on the next available row
        row = seq_layout.rowCount()
        seq_layout.addWidget(self.bridge3_btn,    row, 0)
        seq_layout.addWidget(bridge3_params,      row, 1, 1, 2)


        outer.addWidget(seq_box)
        outer.addStretch(1)

        # Bind button actions
        self.pickup_btn.clicked.connect(self._run_pickup_sequence)
        self.led_btn.clicked.connect(self._run_led_sequence)
        self.move_btn.clicked.connect(self._run_move_sequence)
        self.grid_btn.clicked.connect(self._run_snake_grid_sequence)
        self.walk_btn.clicked.connect(self._run_walk_sequence)
        self.bridge_pull_btn.clicked.connect(self._run_bridge_pull_sequence)
        self.bridge3_btn.clicked.connect(self._run_bridge_pull3_sequence)


    def _wire_signals(self):
        self.controller.sequence_state_changed.connect(self._set_state)
        self.controller.sequence_countdown_s.connect(self._on_countdown)
        self.controller.sequence_error.connect(self._on_error)
        self.controller.sequence_completed.connect(self._on_completed)

        # If your model has a machine_state_updated signal, keep enable/disable fresh
        if hasattr(self.model, "machine_state_updated"):
            self.model.machine_state_updated.connect(self._refresh_enabled)

        # Also refresh once at startup
        self._refresh_enabled()

    def _refresh_enabled(self):
        connected = True
        try:
            connected = bool(self.model.machine_model.is_connected())
        except Exception:
            pass

        idle = (getattr(self.controller, "_seq_state", "idle") == "idle")
        enable = connected and idle

        # enable main controls only when idle
        self.pickup_btn.setEnabled(enable)
        self.pickup_slot_spin.setEnabled(enable)
        self.led_btn.setEnabled(enable)
        self.led_wait_spin.setEnabled(enable)
        self.move_btn.setEnabled(enable)
        self.delay_spin.setEnabled(enable)

        self.grid_btn.setEnabled(enable)
        self.grid_rows_spin.setEnabled(enable)
        self.grid_cols_spin.setEnabled(enable)
        self.grid_step_spin.setEnabled(enable)
        self.grid_droplets_spin.setEnabled(enable)

        self.walk_btn.setEnabled(enable)
        self.walk_nspots_spin.setEnabled(enable)
        self.walk_stepy_spin.setEnabled(enable)
        self.walk_start_spin.setEnabled(enable)
        self.walk_inc_spin.setEnabled(enable)

        self.bridge_pull_btn.setEnabled(enable)
        self.payload_droplets_spin.setEnabled(enable)
        self.target_droplets_spin.setEnabled(enable)
        self.separation_steps_spin.setEnabled(enable)
        self.bridge_spacing_steps_spin.setEnabled(enable)

        self.bridge3_btn.setEnabled(enable)
        self.bridge3_payload_spin.setEnabled(enable)

        self.bridge3_t1_spin.setEnabled(enable)
        self.bridge3_sep1_spin.setEnabled(enable)
        self.bridge3_sp1_spin.setEnabled(enable)

        self.bridge3_t2_spin.setEnabled(enable)
        self.bridge3_sep2_spin.setEnabled(enable)
        self.bridge3_sp2_spin.setEnabled(enable)

        self.bridge3_t3_spin.setEnabled(enable)
        self.bridge3_sep3_spin.setEnabled(enable)
        self.bridge3_sp3_spin.setEnabled(enable)

        # cancel only during countdown
        self.cancel_btn.setEnabled(getattr(self.controller, "_seq_state", "idle") == "countdown")

    def _format_seconds(self, s: float) -> str:
        s = max(0.0, float(s))
        return f"{s:.1f}s"

    def _set_state(self, state: str):
        if state == "idle":
            self._switched_to_well_plate = False
            self.countdown_label.setText("Ready")
        elif state == "countdown":
            self._switched_to_well_plate = False
            # countdown label gets updated by _on_countdown
            pass
        elif state == "running":
            self.countdown_label.setText("Running…")
        else:
            self.countdown_label.setText(state)
        self._refresh_enabled()

    def _on_countdown(self, remaining_s: float):
        if getattr(self.controller, "_seq_state", "") != "countdown":
            return

        self.countdown_label.setText(f"Starting in {self._format_seconds(remaining_s)}")

        if (remaining_s <= self._auto_switch_threshold_s) and (not self._switched_to_well_plate):
            # Switch UI to Well Plate tab for recordings
            if hasattr(self.main_window, "show_well_plate_tab"):
                self.main_window.show_well_plate_tab()
            self._switched_to_well_plate = True
            
    def _on_error(self, msg: str):
        if getattr(self.controller, "rack_recovery_required", lambda: False)() is True:
            # Clear, fault and disconnect handlers must return immediately.
            self.countdown_label.setText("Interrupted — Review Rack")
        else:
            self.main_window.popup_message("Sequence Error", msg)
        self._refresh_enabled()

    def _on_completed(self, seq_id: str):
        self.countdown_label.setText("Done")
        self._refresh_enabled()

    # -----------------
    # Run button actions
    # -----------------

    def _run_pickup_sequence(self):
        delay = float(self.delay_spin.value())
        slot  = int(self.pickup_slot_spin.value())
        self.controller.start_preprogrammed_sequence(
            "pickup_slot_imager_return",
            delay_s=delay,
            slot=slot
        )

    def _run_led_sequence(self):
        delay = float(self.delay_spin.value())
        on_s  = float(self.led_wait_spin.value())
        self.controller.start_preprogrammed_sequence(
            "led_on_wait_off",
            delay_s=delay,
            on_s=on_s
        )

    def _run_move_sequence(self):
        delay = float(self.delay_spin.value())
        self.controller.start_preprogrammed_sequence(
            "imager_plate_imager",
            delay_s=delay
        )

    def _run_snake_grid_sequence(self):
        delay = float(self.delay_spin.value())
        rows = int(self.grid_rows_spin.value())
        cols = int(self.grid_cols_spin.value())
        step = int(self.grid_step_spin.value())
        droplets = int(self.grid_droplets_spin.value())

        self.controller.start_preprogrammed_sequence(
            "snake_grid_droplet_print",
            delay_s=delay,
            rows=rows,
            cols=cols,
            step=step,
            droplets=droplets
        )
        
    def _run_walk_sequence(self):
        delay = float(self.delay_spin.value())
        n_spots = int(self.walk_nspots_spin.value())
        step_y = int(self.walk_stepy_spin.value())
        start = int(self.walk_start_spin.value())
        inc = int(self.walk_inc_spin.value())

        self.controller.start_preprogrammed_sequence(
            "droplet_walk_y",
            delay_s=delay,
            n_spots=n_spots,
            step_y=step_y,
            start_droplets=start,
            inc_droplets=inc,
        )
        
    def _run_bridge_pull_sequence(self):
        delay = float(self.delay_spin.value())

        payload = int(self.payload_droplets_spin.value())
        target = int(self.target_droplets_spin.value())
        separation = int(self.separation_steps_spin.value())
        bridge_spacing = int(self.bridge_spacing_steps_spin.value())

        self.controller.start_preprogrammed_sequence(
            "bridge_and_pull_y",
            delay_s=delay,
            payload_droplets=payload,
            target_droplets=target,
            separation_steps=separation,
            bridge_spacing_steps=bridge_spacing,
        )

    def _run_bridge_pull3_sequence(self):
        delay = float(self.delay_spin.value())

        payload = int(self.bridge3_payload_spin.value())

        t1 = int(self.bridge3_t1_spin.value())
        sep1 = int(self.bridge3_sep1_spin.value())
        sp1 = int(self.bridge3_sp1_spin.value())

        t2 = int(self.bridge3_t2_spin.value())
        sep2 = int(self.bridge3_sep2_spin.value())
        sp2 = int(self.bridge3_sp2_spin.value())

        t3 = int(self.bridge3_t3_spin.value())
        sep3 = int(self.bridge3_sep3_spin.value())
        sp3 = int(self.bridge3_sp3_spin.value())

        self.controller.start_preprogrammed_sequence(
            "bridge_pull_y_3step",
            delay_s=delay,

            payload_droplets=payload,

            step1_target_droplets=t1,
            step1_separation_steps=sep1,
            step1_bridge_spacing_steps=sp1,

            step2_target_droplets=t2,
            step2_separation_steps=sep2,
            step2_bridge_spacing_steps=sp2,

            step3_target_droplets=t3,
            step3_separation_steps=sep3,
            step3_bridge_spacing_steps=sp3,
        )

class BaseCalibrationDialog(QDialog):
    configuration_capture_workflow = None
    def __init__(self, main_window, model, controller, title, steps, name_dict,offsets):
        super().__init__()
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller
        self._automatic_motion_pending = False
        self._workflow_interrupted = False
        self.shortcut_manager = ShortcutManager(self)
        self.setup_shortcuts()
        self.steps = steps
        self.name_dict = name_dict
        self.current_step = 0
        self.initial_calibrations = self.get_initial_calibrations()

        self.offsets = offsets

        self.setWindowTitle(title)
        self.setFixedSize(1200, 600)
        
        # Layouts
        self.main_layout = QHBoxLayout(self)
        self.left_layout = QVBoxLayout()
        
        self.coordinates_box = SimplePositionWidget(self.main_window, self.model, self.controller)
        self.coordinates_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        self.left_layout.addWidget(self.coordinates_box)

        self.mid_layout = QVBoxLayout()
        self.right_layout = QVBoxLayout()
        self.shortcut_box = ShortcutTableWidget(self, self.shortcut_manager)
        self.shortcut_box.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.shortcut_box.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        self.right_layout.addWidget(self.shortcut_box)

        self.bottom_layout = QHBoxLayout()
        self.steps_layout = QVBoxLayout()
        self.instructions_label = QLabel(f"Move to the {self.steps[0]} position and confirm the location.", self)
        self.next_button = QPushButton("Confirm Position", self)
        self.next_button.clicked.connect(self.next_step)
        self.back_button = QPushButton("Back", self)
        self.back_button.clicked.connect(self.previous_step)
        self.back_button.setEnabled(False)  # Initially disable the back button
        self.submit_button = QPushButton("Submit", self)
        self.submit_button.setStyleSheet(f"background-color: {self.color_dict['darker_gray']};")
        self.submit_button.clicked.connect(self.submit_calibration)
        self.submit_button.setEnabled(False)

        # Create step indicators
        self.step_labels = []
        for step in self.steps:
            label = QLabel(step, self)
            label.setAlignment(Qt.AlignCenter)
            label.setStyleSheet("padding: 5px; border: 1px solid black;")
            self.steps_layout.addWidget(label)
            self.step_labels.append(label)
        
        self.bottom_layout.addLayout(self.steps_layout)

        # Vertical layout for buttons
        self.button_layout = QVBoxLayout()
        self.button_layout.addWidget(self.next_button)
        self.button_layout.addWidget(self.back_button)
        self.button_layout.addWidget(self.submit_button)
        self.bottom_layout.addLayout(self.button_layout)

        # Visual Aid (Graphics View for the illustration)
        self.visual_aid_view = QGraphicsView(self)
        self.visual_aid_scene = QGraphicsScene(self)
        self.visual_aid_view.setScene(self.visual_aid_scene)
        self.update_visual_aid()  # Update the visual aid for the initial step

        # Add widgets to the main layout
        self.mid_layout.addWidget(self.instructions_label)
        self.mid_layout.addWidget(self.visual_aid_view)  # Add the visual aid to the main layout
        self.mid_layout.addLayout(self.bottom_layout)

        self.main_layout.addLayout(self.left_layout)
        self.main_layout.addLayout(self.mid_layout)
        self.main_layout.addLayout(self.right_layout)
        
        # Update the UI to reflect the initial state
        self.update_step_labels()

    def setup_shortcuts(self):
        """Set up keyboard shortcuts using the shortcut manager."""
        self.shortcut_manager.add_shortcut('Left', 'Move left', lambda: self.request_relative_jog(0, -self.model.machine_model.step_size, 0))
        self.shortcut_manager.add_shortcut('Right', 'Move right', lambda: self.request_relative_jog(0, self.model.machine_model.step_size, 0))
        self.shortcut_manager.add_shortcut('Up', 'Move forward', lambda: self.request_relative_jog(self.model.machine_model.step_size, 0, 0))
        self.shortcut_manager.add_shortcut('Down', 'Move backward', lambda: self.request_relative_jog(-self.model.machine_model.step_size, 0, 0))
        self.shortcut_manager.add_shortcut('k', 'Move up', lambda: self.request_relative_jog(0, 0, -self.model.machine_model.step_size))
        self.shortcut_manager.add_shortcut('m', 'Move down', lambda: self.request_relative_jog(0, 0, self.model.machine_model.step_size))
        self.shortcut_manager.add_shortcut('Ctrl+Up', 'Increase step size', self.model.machine_model.increase_step_size)
        self.shortcut_manager.add_shortcut('Ctrl+Down', 'Decrease step size', self.model.machine_model.decrease_step_size)

    def request_relative_jog(self, x, y, z):
        if self._automatic_motion_pending or self._workflow_interrupted:
            return False
        return self.controller.set_relative_coordinates(
            x, y, z, manual=True, override=True
        )

    def set_automatic_motion_pending(self, pending):
        self._automatic_motion_pending = bool(pending)
        enabled = not self._automatic_motion_pending and not self._workflow_interrupted
        self.next_button.setEnabled(enabled and self.current_step < len(self.steps))
        self.back_button.setEnabled(enabled and self.current_step > 0)
        self.submit_button.setEnabled(
            enabled and self.current_step >= len(self.steps)
        )

    def update_step_labels(self):
        for i, label in enumerate(self.step_labels):
            if i < self.current_step:
                label.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white; padding: 5px; border: 1px solid black;")
            elif i == self.current_step:
                label.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white; padding: 5px; border: 1px solid black;")
            else:
                label.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white; padding: 5px; border: 1px solid black;")

    def apply_offset(self, coords):
        """Apply the calculated offset to the given coordinates."""
        return {
            axis: coords[axis] + self.offsets[axis] for axis in ['X', 'Y', 'Z'] 
        }
    
    def move_to_initial_position(self):
        """Move the machine to the initial calibration position for the current step, if available."""
        step_name = self.steps[self.current_step]
        converted_step_name = self.name_dict[step_name]
        starting_coordinates = self.get_calibration_by_name(converted_step_name)
        temp_coordinates = self.get_temp_calibration_by_name(converted_step_name)

        if temp_coordinates:
            target_coordinates = temp_coordinates.copy()
            #print(f"Moved to temporary position for {step_name}: {temp_coordinates}")
        elif starting_coordinates:
            #print(f'Starting coords: {starting_coordinates}')
            avg_offset = self.calculate_average_offset()
            adjusted_coordinates = {
                axis: int(starting_coordinates[axis]) + int(avg_offset[axis]) for axis in ['X', 'Y', 'Z']
            }
            target_coordinates = adjusted_coordinates.copy()
            #print(f"Offset: {avg_offset}")
            #print(f"Moved to initial position for {step_name}: {adjusted_coordinates}")
        else:
            target_coordinates = None

        if target_coordinates is None:
            #print(f"No initial calibration data for {step_name}.")
            return
        else:
            intermediate_coords = self.apply_offset(target_coordinates)
            self.controller.set_absolute_coordinates(*self.convert_dict_coords(intermediate_coords),override=True)
            self.controller.set_absolute_coordinates(*self.convert_dict_coords(target_coordinates),override=True)

    def move_to_offset_position(self):
        """Move the machine to the offset position from the current position."""
        current_position = self.model.machine_model.get_current_position_dict_capital().copy()
        offset_position = self.apply_offset(current_position)
        self.controller.set_absolute_coordinates(*self.convert_dict_coords(offset_position),override=True)

    def next_step(self):
        # Check if the machine has completed all commands in the queue
        if self.model.machine_model.is_busy():
            self.main_window.popup_message("Machine Busy", "The machine is currently executing a command. Please wait for it to complete.")
            return

        if self.current_step < len(self.steps):
            # Save the current position as the calibration for this step
            step_name = self.steps[self.current_step]
            converted_step_name = self.name_dict[step_name]
            capture = getattr(self.controller, "capture_configuration_point", None)
            if callable(capture) and getattr(self.controller, "configuration_safety_guard", None) is not None:
                current_position = capture(
                    converted_step_name,
                    workflow=self.configuration_capture_workflow,
                )
                if current_position is False:
                    return
            else:
                current_position = self.model.machine_model.get_current_position_dict_capital()
            self.set_calibration_position(converted_step_name, current_position)

            #print(f"Calibrating {self.steps[self.current_step]} position...")
            #print(f'Applying offset: {self.offsets}')
            self.move_to_offset_position()
            # Move to the next step
            self.current_step += 1

            # Update instructions and step labels
            if self.current_step < len(self.steps):
                self.instructions_label.setText(f"Move to the {self.steps[self.current_step]} position and confirm the location.")
                self.move_to_initial_position()
            else:
                self.instructions_label.setText("Calibration complete.")
                self.next_button.setEnabled(False)  # Disable the button when done
                self.submit_button.setEnabled(True)
                self.submit_button.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
            self.back_button.setEnabled(True)  # Enable the back button when not at the first step
            
            self.update_step_labels()
            self.update_visual_aid()  # Update the visual aid

    def previous_step(self):
        if self.current_step > 0:
            self.current_step -= 1

            # Update instructions and step labels
            self.instructions_label.setText(f"Move to the {self.steps[self.current_step]} position and confirm the location.")
            self.move_to_initial_position()
            self.next_button.setEnabled(True)  # Enable the next button if we're going back
            if self.current_step == 0:
                self.back_button.setEnabled(False)  # Disable the back button when at the first step
            
            self.update_step_labels()
            self.update_visual_aid()  # Update the visual aid

    def submit_calibration(self):
        """Submit the calibration data and close the dialog."""
        print("Submitting calibration data...")
        self.accept()

    def closeEvent(self, event):
        """Handle the window close event."""
        if self._automatic_motion_pending:
            self.main_window.popup_message(
                "Calibration Motion In Progress",
                "Wait for the current calibration move to finish before closing this window.",
            )
            event.ignore()
            return
        reply = QMessageBox.question(
            self,
            "Incomplete Calibration",
            "The calibration process is not complete. Are you sure you want to exit? All unsaved calibration data will be lost.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.discard_temp_calibrations()  # Discard temporary data
            event.accept()  # Close the dialog
        else:
            event.ignore()  # Keep the dialog open

    def calculate_average_offset(self):
        """Calculate the average offset based on saved temporary calibration positions."""
        offsets = {'X': 0, 'Y': 0, 'Z': 0}
        count = 0

        for step in self.steps:
            converted_step_name = self.name_dict[step]
            initial_coords = self.get_calibration_by_name(converted_step_name)
            temp_coords = self.get_temp_calibration_by_name(converted_step_name)

            if temp_coords and initial_coords:
                for axis in offsets.keys():
                    offsets[axis] += temp_coords[axis] - initial_coords[axis]
                count += 1

        if count > 0:
            for axis in offsets.keys():
                offsets[axis] /= count

        return offsets

    def convert_dict_coords(self, coords):
        return coords['X'], coords['Y'], coords['Z']

    # Methods that should be implemented in the subclass
    def get_initial_calibrations(self):
        raise NotImplementedError

    def get_calibration_by_name(self, name):
        raise NotImplementedError

    def get_temp_calibration_by_name(self, name):
        raise NotImplementedError

    def set_calibration_position(self, name, position):
        raise NotImplementedError

    def discard_temp_calibrations(self):
        raise NotImplementedError

    def update_visual_aid(self):
        raise NotImplementedError

class PlateCalibrationDialog(BaseCalibrationDialog):
    configuration_capture_workflow = "plate_calibration"
    def __init__(
        self,
        main_window,
        model,
        controller,
        *,
        session_token,
        manual_first,
    ):
        self.session_token = str(session_token)
        self.manual_first = bool(manual_first)
        steps = ["Top-Left", "Top-Right", "Bottom-Right", "Bottom-Left"]
        name_dict = {
            "Top-Left": "top_left",
            "Top-Right": "top_right",
            "Bottom-Right": "bottom_right",
            "Bottom-Left": "bottom_left"
        }
        offsets = {
            'X': 0,
            'Y': 0,
            'Z': -500
        }
        super().__init__(main_window, model, controller, "Well Plate Calibration", steps, name_dict,offsets)
        if self.manual_first:
            self.instructions_label.setText(
                "The machine is stopped above Top-Left at safe Z=500. Manually "
                "descend and align the calibration head, then confirm the position."
            )
        else:
            self.instructions_label.setText(
                "The machine reached the verified Top-Left position. Align it if "
                "needed, then confirm the position."
            )

    def move_to_initial_position(self):
        """Dialog construction and activation never issue plate motion."""

        return True

    def move_to_offset_position(self):
        return False

    def request_relative_jog(self, x, y, z):
        if self._automatic_motion_pending or self._workflow_interrupted:
            return False
        jog = getattr(self.controller, "jog_plate_calibration", None)
        if not callable(jog):
            return False
        return jog(self.session_token, x=x, y=y, z=z)

    def handle_controller_state(self, snapshot):
        if snapshot.get("session_token") != self.session_token:
            return
        state = snapshot.get("state")
        if state in {"staging", "reconciling"}:
            self.set_automatic_motion_pending(True)
            self.instructions_label.setText(
                "Calibration motion is in progress. Wait for position telemetry to settle."
            )
            return
        if state in {"manual_first_point", "automatic_points"}:
            self.set_automatic_motion_pending(False)
            if self.current_step < len(self.steps):
                self.instructions_label.setText(
                    f"Align the {self.steps[self.current_step]} position and confirm the location."
                )
            return
        if state == "complete":
            self.current_step = len(self.steps)
            self._automatic_motion_pending = False
            self.instructions_label.setText(
                "Calibration capture is complete and the head is clear of the final corner."
            )
            self.next_button.setEnabled(False)
            self.back_button.setEnabled(False)
            self.submit_button.setEnabled(True)
            self.submit_button.setStyleSheet(
                f"background-color: {self.color_dict['dark_blue']}; color: white;"
            )
            self.update_step_labels()
            self.update_visual_aid()
            return
        if state in {"failed", "cancelled"}:
            self._workflow_interrupted = True
            self._automatic_motion_pending = False
            self.next_button.setEnabled(False)
            self.back_button.setEnabled(False)
            self.submit_button.setEnabled(False)
            self.instructions_label.setText(
                "Calibration was interrupted. Close this window and start again."
            )
            QtCore.QTimer.singleShot(0, self.reject)

    def next_step(self):
        if self._automatic_motion_pending or self._workflow_interrupted:
            return False
        if self.current_step >= len(self.steps):
            return False
        if self.model.machine_model.is_busy():
            self.main_window.popup_message(
                "Machine Busy",
                "The machine is currently executing a command. Please wait for it to complete.",
            )
            return False
        point_name = self.name_dict[self.steps[self.current_step]]
        capture = getattr(
            self.controller, "capture_and_advance_plate_calibration", None
        )
        if not callable(capture) or capture(self.session_token, point_name) is False:
            return False
        self.current_step += 1
        self.set_automatic_motion_pending(True)
        self.update_step_labels()
        self.update_visual_aid()
        return True

    def previous_step(self):
        if (
            self._automatic_motion_pending
            or self._workflow_interrupted
            or self.current_step <= 0
            or self.current_step >= len(self.steps)
        ):
            return False
        previous_index = self.current_step - 1
        point_name = self.name_dict[self.steps[previous_index]]
        mover = getattr(
            self.controller, "move_plate_calibration_to_captured_point", None
        )
        if not callable(mover) or mover(self.session_token, point_name) is False:
            return False
        self.current_step = previous_index
        self.set_automatic_motion_pending(True)
        self.update_step_labels()
        self.update_visual_aid()
        return True

    def submit_calibration(self):
        if self._automatic_motion_pending or self.current_step != len(self.steps):
            return False
        self.accept()
        return True

    def get_initial_calibrations(self):
        return self.model.well_plate.get_all_current_plate_calibrations()

    def get_calibration_by_name(self, name):
        return self.model.well_plate.get_calibration_by_name(name)

    def get_temp_calibration_by_name(self, name):
        return self.model.well_plate.get_temp_calibration_by_name(name)

    def set_calibration_position(self, name, position):
        self.model.well_plate.set_calibration_position(name, position)

    def discard_temp_calibrations(self):
        self.model.well_plate.discard_temp_calibrations()

    def update_visual_aid(self):
        """Update the visual aid based on the current step."""
        # Clear the scene
        self.visual_aid_scene.clear()

        # Draw the outline of the well plate
        height = 250
        width = 400
        padding = 50
        offset_x = 100
        offset_y = 50
        well_plate_outline = QGraphicsRectItem(offset_x, offset_y, width, height)
        well_plate_outline.setPen(QPen(Qt.darkGray, 2))
        self.visual_aid_scene.addItem(well_plate_outline)

        # Define the positions of the wells on the well plate
        # Adjusted to center the wells based on their radius
        well_radius = 15  # Radius of the well (half of the diameter)
        well_position = {
            "Top-Left": (offset_x + padding - well_radius, offset_y + padding - well_radius),
            "Top-Right": (offset_x + width - padding - well_radius, offset_y + padding - well_radius),
            "Bottom-Right": (offset_x + width - padding - well_radius, offset_y + height - padding - well_radius),
            "Bottom-Left": (offset_x + padding - well_radius, offset_y + height - padding - well_radius)
        }

        # Draw all four wells as circles
        for i, step in enumerate(self.steps):
            pos = well_position[step]
            if i < self.current_step:
                pen = QPen(QColor(self.color_dict['dark_blue']), 2)
                brush = QBrush(Qt.NoBrush)
            elif i == self.current_step:
                pen = QPen(QColor(self.color_dict['dark_red']), 4)
                brush = QBrush(Qt.NoBrush)
            else:
                pen = QPen(QColor(self.color_dict['dark_gray']), 2)
                brush = QBrush(Qt.NoBrush)

            self.visual_aid_scene.addEllipse(pos[0], pos[1], well_radius * 2, well_radius * 2, pen=pen, brush=brush)

class RackCalibrationDialog(BaseCalibrationDialog):
    configuration_capture_workflow = "rack_calibration"

    def __init__(
        self,
        main_window,
        model,
        controller,
        *,
        session_token,
        manual_first,
    ):
        self.session_token = str(session_token)
        self.manual_first = bool(manual_first)
        steps = ["Left","Right"]
        name_dict = {
            "Left": "rack_position_Left",
            "Right": "rack_position_Right"
        }
        offsets = {
            'X': 2500,
            'Y': 0,
            'Z': 0
        }
        super().__init__(main_window, model, controller, "Rack Calibration", steps, name_dict,offsets)
        if self.manual_first:
            self.instructions_label.setText(
                "The machine is stopped at rack clearance and safe Z=500. "
                "Manually descend and align the Left rack anchor, then confirm it."
            )
        else:
            self.instructions_label.setText(
                "The machine reached the verified Left rack anchor through the "
                "safe-height route. Align it if needed, then confirm it."
            )

    def get_initial_calibrations(self):
        return self.model.rack_model.get_all_current_rack_calibrations()

    def get_calibration_by_name(self, name):
        return self.model.rack_model.get_calibration_by_name(name)

    def get_temp_calibration_by_name(self, name):
        return self.model.rack_model.get_temp_calibration_by_name(name)

    def set_calibration_position(self, name, position):
        self.model.rack_model.set_calibration_position(name, position)

    def discard_temp_calibrations(self):
        self.model.rack_model.discard_temp_calibrations()

    def move_to_initial_position(self):
        """Dialog construction and activation never issue rack motion."""

        return True

    def move_to_offset_position(self):
        return False

    def request_relative_jog(self, x, y, z):
        if self._automatic_motion_pending or self._workflow_interrupted:
            return False
        jog = getattr(self.controller, "jog_rack_calibration", None)
        if not callable(jog):
            return False
        return jog(self.session_token, x=x, y=y, z=z)

    def handle_controller_state(self, snapshot):
        if snapshot.get("session_token") != self.session_token:
            return
        state = snapshot.get("state")
        if state in {"staging", "reconciling"}:
            self.set_automatic_motion_pending(True)
            self.instructions_label.setText(
                "Rack calibration motion is in progress. Wait for position telemetry to settle."
            )
            return
        if state in {"manual_first_point", "automatic_points"}:
            self.set_automatic_motion_pending(False)
            if self.current_step < len(self.steps):
                self.instructions_label.setText(
                    f"Align the {self.steps[self.current_step]} rack anchor and confirm it."
                )
            return
        if state == "complete":
            self.current_step = len(self.steps)
            self._automatic_motion_pending = False
            self.instructions_label.setText(
                "Rack calibration capture is complete and the head is at safe Z=500."
            )
            self.next_button.setEnabled(False)
            self.back_button.setEnabled(False)
            self.submit_button.setEnabled(True)
            self.submit_button.setStyleSheet(
                f"background-color: {self.color_dict['dark_blue']}; color: white;"
            )
            self.update_step_labels()
            self.update_visual_aid()
            return
        if state in {"failed", "cancelled"}:
            self._workflow_interrupted = True
            self._automatic_motion_pending = False
            self.next_button.setEnabled(False)
            self.back_button.setEnabled(False)
            self.submit_button.setEnabled(False)
            self.instructions_label.setText(
                "Rack calibration was interrupted. Close this window and start again."
            )
            QtCore.QTimer.singleShot(0, self.reject)

    def next_step(self):
        if self._automatic_motion_pending or self._workflow_interrupted:
            return False
        if self.current_step >= len(self.steps):
            return False
        if self.model.machine_model.is_busy():
            self.main_window.popup_message(
                "Machine Busy",
                "The machine is currently executing a command. Please wait for it to complete.",
            )
            return False
        point_name = self.name_dict[self.steps[self.current_step]]
        capture = getattr(
            self.controller, "capture_and_advance_rack_calibration", None
        )
        if not callable(capture) or capture(self.session_token, point_name) is False:
            return False
        self.current_step += 1
        self.set_automatic_motion_pending(True)
        self.update_step_labels()
        self.update_visual_aid()
        return True

    def previous_step(self):
        if (
            self._automatic_motion_pending
            or self._workflow_interrupted
            or self.current_step <= 0
            or self.current_step >= len(self.steps)
        ):
            return False
        previous_index = self.current_step - 1
        point_name = self.name_dict[self.steps[previous_index]]
        mover = getattr(
            self.controller, "move_rack_calibration_to_point", None
        )
        if not callable(mover) or mover(self.session_token, point_name) is False:
            return False
        self.current_step = previous_index
        self.set_automatic_motion_pending(True)
        self.update_step_labels()
        self.update_visual_aid()
        return True

    def submit_calibration(self):
        if self._automatic_motion_pending or self.current_step != len(self.steps):
            return False
        self.accept()
        return True

    def update_visual_aid(self):
        """Update the visual aid for the rack position calibration."""
        # Clear the scene
        self.visual_aid_scene.clear()

        # Draw the outline of the rack
        height = 150  # Adjusted for rack dimensions
        width = 400
        padding = 50
        offset_x = 100
        offset_y = 100  # Adjusted vertical positioning
        rack_outline = QGraphicsRectItem(offset_x, offset_y, width, height)
        rack_outline.setPen(QPen(Qt.darkGray, 2))
        self.visual_aid_scene.addItem(rack_outline)

        # Define the positions of the left and right points on the rack
        well_radius = 20  # Radius of the position marker
        position_coordinates = {
            "Left": (offset_x + padding - well_radius, offset_y + height / 2 - well_radius),
            "Right": (offset_x + width - padding - well_radius, offset_y + height / 2 - well_radius)
        }

        # Draw the left and right positions as circles
        for i, step in enumerate(self.steps):
            pos = position_coordinates[step]
            if i < self.current_step:
                pen = QPen(QColor(self.color_dict['dark_blue']), 2)
                brush = QBrush(Qt.NoBrush)
            elif i == self.current_step:
                pen = QPen(QColor(self.color_dict['dark_red']), 4)
                brush = QBrush(Qt.NoBrush)
            else:
                pen = QPen(QColor(self.color_dict['dark_gray']), 2)
                brush = QBrush(Qt.NoBrush)

            self.visual_aid_scene.addEllipse(pos[0], pos[1], well_radius * 2, well_radius * 2, pen=pen, brush=brush)


class MovementBox(QtWidgets.QGroupBox):
    """
    A widget to display the movement of the machine in 2D (XY) and 1D (Z).

    The 2D plot shows the XY movement, and the 1D plot shows the Z movement over time.
    """

    def __init__(self, main_window,model, controller):
        super().__init__("Movement")
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller

        self.init_ui()

        self.x_min = -15000
        self.x_max = 0
        self.y_min = 0
        self.y_max = 10000
        self.z_min = -35000
        self.z_max = 0

        # Connect the model's state_updated signal to the update_plots method
        self.model.machine_state_updated.connect(self.update_machine_position)

    def init_ui(self):
        """Initialize the user interface."""
        self.layout = QtWidgets.QHBoxLayout(self)

        self.x_min = 0
        self.x_max = 15000
        self.y_min = 0
        self.y_max = 10000
        self.z_min = 0
        self.z_max = 35000

        # Create a chart, a chart view and a line series for X and Y coordinates
        self.xy_chart = QtCharts.QChart()
        self.xy_chart.setTheme(QtCharts.QChart.ChartThemeDark)
        self.xy_chart.setBackgroundBrush(QtGui.QBrush(self.color_dict['dark_gray']))  # Set the background color to grey
        self.xy_chart_view = QtCharts.QChartView(self.xy_chart)
        self.xy_series = QtCharts.QLineSeries()
        self.xy_position_series = QtCharts.QScatterSeries()

        # Add the series to the XY chart
        self.xy_chart.addSeries(self.xy_series)
        self.xy_chart.addSeries(self.xy_position_series)

        # Create a chart, a chart view and a line series for Z coordinate
        self.z_chart = QtCharts.QChart()
        self.z_chart.setTheme(QtCharts.QChart.ChartThemeDark)
        self.z_chart.setBackgroundBrush(QtGui.QBrush(self.color_dict['dark_gray']))  # Set the background color to grey
        self.z_chart_view = QtCharts.QChartView(self.z_chart)
        self.z_series = QtCharts.QLineSeries()
        self.z_position_series = QtCharts.QScatterSeries()

        # Add the series to the Z chart
        self.z_chart.addSeries(self.z_series)
        self.z_chart.addSeries(self.z_position_series)

        # Set the chart views to render using OpenGL (for better performance)
        self.xy_chart_view.setRenderHint(QtGui.QPainter.Antialiasing)
        self.z_chart_view.setRenderHint(QtGui.QPainter.Antialiasing)

        # Prevent the chart views from taking focus
        self.xy_chart_view.setFocusPolicy(QtCore.Qt.NoFocus)
        self.z_chart_view.setFocusPolicy(QtCore.Qt.NoFocus)

        self.xy_chart.legend().hide()  # Hide the legend
        self.z_chart.legend().hide()  # Hide the legend


        # Add the chart views to the layout
        self.layout.addWidget(self.xy_chart_view,3)
        self.layout.addWidget(self.z_chart_view,1)

        # Set the layout for the widget
        self.setLayout(self.layout)

        # Create axes, add them to the charts and attach them to the series
        self.xy_chart.createDefaultAxes()
        self.xy_chart.axisY().setRange(self.x_min, self.x_max)
        self.xy_chart.axisY().setLabelFormat("%d")  # Set label format to integer
        self.xy_chart.axisX().setRange(self.y_min, self.y_max)
        self.xy_chart.axisX().setLabelFormat("%d")  # Set label format to integer

        self.z_chart.createDefaultAxes()
        self.z_chart.axisX().setRange(-1, 1)
        self.z_chart.axisX().setLabelsVisible(False)
        self.z_chart.axisX().setTickCount(3)
        self.z_chart.axisY().setRange(-self.z_max, -self.z_min)
        self.z_chart.axisY().setLabelFormat("%d")  # Set label format to integer
        self.z_chart.axisY().setTickCount(1)

    def plot_movements(self):
        # Clear the series
        self.xy_series.clear()
        self.z_series.clear()

        # Get the target coordinates from the machine
        target_coordinates = self.model.machine_model.get_target_coordinates()

        # Add the coordinates to the series
        for coord in target_coordinates:
            self.xy_series.append(coord[0], coord[1])
            self.z_series.append(-coord[2], 0)

    def update_machine_position(self):
        # Clear the position series
        self.xy_position_series.clear()
        self.z_position_series.clear()

        # Get the current position from the machine
        x_pos = self.model.machine_model.current_x
        y_pos = self.model.machine_model.current_y
        z_pos = self.model.machine_model.current_z

        # Add the current position to the position series
        self.xy_position_series.append(y_pos, x_pos)
        self.z_position_series.append(0,-z_pos)

class ClickableLabel(QLabel):
    doubleClicked = QtCore.Signal()

    def mouseDoubleClickEvent(self, event):
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

class VolumeDialog(QDialog):
    def __init__(self, initial_volume, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Volume")
        self.setModal(True)
        self.color_dict = parent.color_dict
        # Define the size of the window
        self.setFixedSize(200, 100)

        # Layout and SpinBox for volume input
        layout = QVBoxLayout(self)
        self.volume_spinbox = QDoubleSpinBox()
        self.volume_spinbox.setDecimals(2)
        self.volume_spinbox.setRange(0.0, 1000.0)  # Set range according to your requirements
        if initial_volume:
            self.volume_spinbox.setValue(initial_volume)
        else:
            self.volume_spinbox.setValue(0.0)

        # Set spinbox color to dark gray
        self.volume_spinbox.setStyleSheet(f"background-color: {self.color_dict['black']};")
        layout.addWidget(self.volume_spinbox)

        # Save button
        save_button = QPushButton("Update volume")
        save_button.clicked.connect(self.accept)  # Close dialog with accept state
        layout.addWidget(save_button)

    def get_volume(self):
        return self.volume_spinbox.value()

class RackBox(QGroupBox):
    """
    A widget to display the reagent rack and the gripper.

    Each slot can contain 0 or 1 printer head. The reagent loaded in the printer head is displayed as a label, and the color of the slot changes to match the printer head color.
    - There is a button below the label to confirm the correct printer head is loaded.
    - There is a button to load the printer head into the gripper of the machine.
    - If the gripper is loaded, the button will unload the gripper to the empty slot.
    - The gripper section shows the printer head currently held by the gripper.
    """
    popup_message_signal = QtCore.Signal(str,str)
    def __init__(self,main_window, model, controller):
        super().__init__("RACK")
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.rack_model = model.rack_model
        self.controller = controller
        self._rack_calibration_session_token = None
        self._rack_calibration_dialog = None
        self._rack_calibration_manual_chip_loaded = False
        self._rack_calibration_origin_slot_number = None
        self.init_ui()
        self.current_volume = 0

        # Connect model signals to the update methods
        self.rack_model.slot_updated.connect(self.update_all_slots)
        self.rack_model.gripper_updated.connect(self.update_gripper)
        self.model.machine_model.machine_state_updated.connect(self.update_button_states)
        self.model.machine_model.gripper_state_changed.connect(self.update_gripper_state)
        self.model.experiment_loaded.connect(self.update_all_slots)
        self.controller.array_complete.connect(self.update_all_slots)
        self.controller.update_slots_signal.connect(self.update_all_slots)
        transfer_signal = getattr(controller, "rack_transfer_changed", None)
        if transfer_signal is not None:
            transfer_signal.connect(self.update_all_slots)
        rack_state_signal = getattr(
            self.controller, "rack_calibration_state_changed", None
        )
        if rack_state_signal is not None:
            rack_state_signal.connect(self._on_rack_calibration_state_changed)
        self.popup_message_signal.connect(self.main_window.popup_message)

        self.update_button_states(self.model.machine_model.is_connected())

    def init_ui(self):
        """Initialize the user interface."""
        main_layout = QHBoxLayout(self)
        self.setLayout(main_layout)

        # Gripper section
        gripper_widget = QWidget()
        gripper_layout = QVBoxLayout(gripper_widget)
        self.gripper_label = QLabel("Gripper Empty")
        self.gripper_label.setAlignment(Qt.AlignCenter)
        self.gripper_label.setMinimumWidth(100)

        gripper_layout.addWidget(self.gripper_label)

        # Add a clickable label to show the volume of the printer head in the gripper
        self.gripper_volume_label = ClickableLabel("---")
        self.gripper_volume_label.setToolTip("Double click to change the volume")
        self.gripper_volume_label.doubleClicked.connect(self.create_volume_dialog_callback(-1))
        self.gripper_volume_label.setAlignment(Qt.AlignCenter)
        self.gripper_volume_label.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
        self.gripper_volume_label.setMaximumHeight(20)
        gripper_layout.addWidget(self.gripper_volume_label)

        self.gripper_state = QLabel("Closed")
        self.gripper_state.setToolTip("Last commanded gripper state. Head retention is not sensed.")
        self.gripper_state.setAlignment(Qt.AlignCenter)
        self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
        self.gripper_state.setMaximumHeight(20)
        gripper_layout.addWidget(self.gripper_state)

        # Add a button to trigger the rack calibration
        self.calibrate_button = QPushButton("Calibrate Rack")
        self.calibrate_button.clicked.connect(self.open_rack_calibration_dialog)
        gripper_layout.addWidget(self.calibrate_button)
        self.review_rack_button = QPushButton("Review Rack")
        self.review_rack_button.clicked.connect(self.review_rack)
        gripper_layout.addWidget(self.review_rack_button)
        self.return_reviewed_button = QPushButton("Return to original slot")
        self.return_reviewed_button.clicked.connect(self.return_reviewed_head)
        gripper_layout.addWidget(self.return_reviewed_button)

         # Add a spacer to separate slots and gripper visually
        spacer = QSpacerItem(20, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)

        self.slot_widgets = []

        # Create UI for each slot in the rack
        slots_layout = QHBoxLayout()
        for slot in self.rack_model.slots:
            slot_widget = QGroupBox(f'Slot {slot.number+1}')
            slot_layout = QVBoxLayout(slot_widget)
            slot_label = QLabel("Empty")
            slot_label.setAlignment(Qt.AlignCenter)

            volume_label = ClickableLabel(f"---")
            volume_label.setToolTip(f"Double click to change the volume")
            volume_label.doubleClicked.connect(self.create_volume_dialog_callback(slot.number))
            volume_label.setAlignment(Qt.AlignCenter)
            volume_label.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
            volume_label.setMaximumHeight(20)
            
            combined_button = QPushButton("Confirm")
            combined_button.clicked.connect(self.create_combined_button_callback(slot.number))

            swap_combobox = QComboBox()
            swap_combobox.addItem("Swap")
            swap_combobox.currentIndexChanged.connect(self.create_swap_callback(slot.number, swap_combobox))

            slot_layout.addWidget(slot_label)
            slot_layout.addWidget(volume_label)
            slot_layout.addWidget(combined_button)
            slot_layout.addWidget(swap_combobox)

            slots_layout.addWidget(slot_widget)
            # self.slot_widgets.append((slot_label, confirm_button, load_button, swap_combobox))
            self.slot_widgets.append((slot_label, volume_label, combined_button, swap_combobox))

         # Add a spacer to separate slots and table visually
        spacer_right = QSpacerItem(20, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)

        # Table for unassigned printer heads
        self.unassigned_table = QTableWidget()
        self.unassigned_table.setColumnCount(1)
        self.unassigned_table.setHorizontalHeaderLabels(["Stock"])
        self.unassigned_table.verticalHeader().setVisible(False)  # Hide the index column
        self.unassigned_table.setMinimumWidth(100)
        self.unassigned_table.setFocusPolicy(Qt.NoFocus)  # Remove focus from the table
        self.unassigned_table.setEditTriggers(QAbstractItemView.NoEditTriggers)  # Disable editing
        self.unassigned_table.setSelectionMode(QAbstractItemView.NoSelection)  # Disable selection
        
        # Add slots, spacer, and gripper to the main layout
        main_layout.addWidget(gripper_widget)
        main_layout.addItem(spacer)
        main_layout.addLayout(slots_layout)
        main_layout.addItem(spacer_right)
        main_layout.addWidget(self.unassigned_table)

        # Initial population of unassigned printer heads
        self.update_unassigned_printer_heads()
        self.update_all_slots()
    
    def review_rack(self):
        def confirm(slot, head):
            prompt = QMessageBox(self)
            prompt.setWindowTitle("Check the rack before Home")
            prompt.setIcon(QMessageBox.Warning)
            prompt.setTextFormat(QtCore.Qt.PlainText)
            prompt.setText(f"Check head {head} and slot {slot}.\n\n"
                           "If the head or gripper is still engaged, cancel. Follow the approved "
                           "physical recovery procedure or contact support. Disable Motors alone "
                           "does not verify isolation or grip.\n\n"
                           "Confirm only with the machine stopped and the entire Home path clear. "
                           "Select the verified location of this head. If unsure, cancel. "
                           "This check requests no motion.")
            empty = prompt.addButton("In slot · gripper empty", QMessageBox.ActionRole)
            loaded = prompt.addButton("Securely held · slot empty", QMessageBox.ActionRole)
            cancel = prompt.addButton(QMessageBox.Cancel)
            prompt.setDefaultButton(cancel)
            prompt.setEscapeButton(cancel)
            prompt.exec()
            return {empty: "empty", loaded: "loaded"}.get(prompt.clickedButton())

        if self.controller.review_rack_transfer(confirm):
            self.popup_message_signal.emit(
                "Rack checked", "When clear, select Home. The warning stays until Home is verified. "
                "After a restart or change of assignment, a matching ID cannot verify the contents. "
                "If prompted, return the head and check assignments and volumes before confirming slots.")

    def return_reviewed_head(self):
        def confirm(slot, head):
            conflicts = self.controller._rack_return_review.conflicting_slots()
            warning = ""
            if conflicts:
                warning = (f"The same ID appears elsewhere in the rack ({', '.join(map(str, conflicts))}). "
                           "Verify the physical locations and correct assignments before reconfirming. ")
            return QMessageBox.warning(
                self, "Return head with unverified contents",
                f"Return head {head} to slot {slot}? {warning}"
                "This moves the gantry and operates the gripper. All slots will need confirmation. "
                "Confirm the head is securely held, the original slot is empty, the route is clear "
                "and everyone is clear of the machine.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes

        self.controller.return_reviewed_head(confirm)

    def open_rack_calibration_dialog(self):
        """Open the rack calibration dialog."""
        if getattr(self.controller, "_rack_in_use", lambda: False)():
            self.popup_message_signal.emit("Rack Unavailable", "Finish the transfer or use Review Rack first.")
            return False
        if self._rack_calibration_session_token is not None:
            self.main_window.popup_message(
                "Rack Calibration Active",
                "Wait for the current rack calibration to finish or cancel it.",
            )
            return False
        if not self._rack_calibration_machine_ready():
            return False

        gripper_head = self._rack_calibration_gripper_printer_head()
        if gripper_head is not None:
            if not self._is_rack_calibration_chip(gripper_head):
                self.main_window.popup_message(
                    "Calibration Chip Required",
                    "Please remove the current printer head and load the calibration chip before calibrating the rack.",
                )
                return False
            return self._run_guided_rack_calibration(manual_chip_loaded=False)

        chip, origin_slot_number, message = self._rack_calibration_chip_origin()
        if message:
            self.main_window.popup_message("Calibration Chip Required", message)
            return False

        response = self.main_window.popup_yes_no(
            "Manual Calibration Chip Load",
            "The rack calibration chip is not currently in the gripper. Open the gripper so you can insert the calibration chip manually?",
        )
        if self.main_window._is_no_response(response):
            return False

        return self._begin_manual_rack_calibration_chip_load(origin_slot_number)

    def _rack_calibration_machine_ready(self):
        machine_model = getattr(self.model, "machine_model", None)
        motors_enabled = getattr(machine_model, "motors_are_enabled", None)
        motors_homed = getattr(machine_model, "motors_are_homed", None)
        if not callable(motors_enabled) or not callable(motors_homed):
            self.main_window.popup_message(
                "Motors Not Enabled or Homed",
                "Motor status is unavailable. Please reconnect before calibrating the rack.",
            )
            return False
        if not motors_enabled() or not motors_homed():
            self.main_window.popup_message(
                "Motors Not Enabled or Homed",
                "Please enable and home the motors before calibrating the rack.",
            )
            return False
        return True

    def _rack_calibration_gripper_printer_head(self):
        getter = getattr(self.rack_model, "get_gripper_printer_head", None)
        if callable(getter):
            return getter()
        return getattr(self.rack_model, "gripper_printer_head", None)

    def _is_rack_calibration_chip(self, printer_head):
        checker = getattr(printer_head, "is_calibration_chip", None)
        return bool(callable(checker) and checker())

    def _rack_calibration_chip_origin(self):
        manager = getattr(self.model, "printer_head_manager", None)
        getter = getattr(manager, "get_calibration_chip", None)
        chip = getter() if callable(getter) else None
        if chip is None:
            return None, None, "The calibration chip is unavailable."
        if not self._is_rack_calibration_chip(chip):
            return None, None, "The configured calibration chip is not marked as a calibration chip."

        finder = getattr(self.rack_model, "find_slot_for_printer_head", None)
        origin_slot_number = finder(chip) if callable(finder) else None
        if origin_slot_number is None:
            slots = getattr(self.rack_model, "slots", None)
            if slots is None:
                get_all_slots = getattr(self.rack_model, "get_all_slots", None)
                slots = get_all_slots() if callable(get_all_slots) else None
            if slots is not None:
                for slot_number, slot in enumerate(slots):
                    if getattr(slot, "printer_head", None) is chip:
                        origin_slot_number = slot_number
                        break
        if origin_slot_number is None:
            return chip, None, "The calibration chip is not assigned to a rack slot."
        return chip, int(origin_slot_number), ""

    def _begin_manual_rack_calibration_chip_load(self, origin_slot_number):
        def after_open():
            self.main_window.popup_message(
                "Insert Calibration Chip",
                "Insert the calibration chip into the gripper, then click OK to close the gripper.",
            )
            self.controller.complete_manual_calibration_chip_load(
                origin_slot_number=origin_slot_number,
                on_loaded=lambda: self._run_guided_rack_calibration(
                    manual_chip_loaded=True,
                    origin_slot_number=origin_slot_number,
                ),
            )

        return self.controller.begin_manual_calibration_chip_load(
            origin_slot_number=origin_slot_number,
            on_open=after_open,
        )

    def _run_guided_rack_calibration(self, manual_chip_loaded=False, origin_slot_number=None):
        preflight_getter = getattr(
            self.controller, "rack_calibration_entry_preflight", None
        )
        starter = getattr(self.controller, "begin_rack_calibration_entry", None)
        if not callable(preflight_getter) or not callable(starter):
            self.main_window.popup_message(
                "Rack Calibration Unavailable",
                "The guarded rack-calibration entry workflow is unavailable.",
            )
            return False
        preflight = preflight_getter()
        if not preflight.get("allowed"):
            self.main_window.popup_message(
                "Rack Calibration Not Started",
                preflight.get("message", "Rack calibration preflight failed."),
            )
            return False

        manual_first = not bool(preflight.get("verified"))
        if manual_first:
            choice = self.main_window.popup_choice(
                "Unverified Rack Calibration",
                "The stored rack anchors are not authorized. Calibration will raise "
                "to safe Z=500, travel to the Left-anchor X clearance, and stop. "
                "You must manually descend and align the first anchor.",
                ["Calibrate from Safe Height", "Cancel"],
                default="Cancel",
            )
            if choice != "Calibrate from Safe Height":
                return False

        self.calibrate_button.setEnabled(False)
        self.calibrate_button.setText("Staging Rack Safely...")
        self._rack_calibration_manual_chip_loaded = bool(manual_chip_loaded)
        self._rack_calibration_origin_slot_number = origin_slot_number
        result = starter(manual_first=manual_first)
        if result is False:
            self._reset_rack_calibration_launch_ui()
            self._rack_calibration_manual_chip_loaded = False
            self._rack_calibration_origin_slot_number = None
            return False
        self._rack_calibration_session_token = result["session_token"]
        self._on_rack_calibration_state_changed(result)
        return True

    def _reset_rack_calibration_launch_ui(self):
        self.calibrate_button.setText("Calibrate Rack")
        self.calibrate_button.setEnabled(True)

    def _on_rack_calibration_state_changed(self, snapshot):
        if not isinstance(snapshot, dict):
            return
        token = snapshot.get("session_token")
        if token != self._rack_calibration_session_token:
            return
        dialog = self._rack_calibration_dialog
        if dialog is not None:
            handler = getattr(dialog, "handle_controller_state", None)
            if callable(handler):
                handler(snapshot)
        state = snapshot.get("state")
        if state in {"manual_first_point", "automatic_points"} and dialog is None:
            QtCore.QTimer.singleShot(
                0,
                lambda expected_token=token: self._open_staged_rack_calibration_dialog(
                    expected_token
                ),
            )
        elif state in {"failed", "cancelled"} and dialog is None:
            manual_chip_loaded = self._rack_calibration_manual_chip_loaded
            self._rack_calibration_session_token = None
            self._rack_calibration_manual_chip_loaded = False
            self._rack_calibration_origin_slot_number = None
            self._reset_rack_calibration_launch_ui()
            finisher = getattr(
                self.controller, "finish_rack_calibration_session", None
            )
            if callable(finisher):
                finisher(token, accepted=False)
            if manual_chip_loaded:
                self.main_window.popup_message(
                    "Calibration Chip Remains Loaded",
                    "The interrupted rack calibration left the calibration chip in "
                    "the gripper. Remove or return it through the normal rack controls.",
                )

    def _open_staged_rack_calibration_dialog(self, session_token):
        if (
            session_token != self._rack_calibration_session_token
            or self._rack_calibration_dialog is not None
        ):
            return
        snapshot_getter = getattr(
            self.controller, "_rack_calibration_session_snapshot", None
        )
        snapshot = snapshot_getter() if callable(snapshot_getter) else {}
        if snapshot.get("session_token") != session_token or snapshot.get("state") not in {
            "manual_first_point",
            "automatic_points",
        }:
            return
        dialog = RackCalibrationDialog(
            self.main_window,
            self.model,
            self.controller,
            session_token=session_token,
            manual_first=bool(snapshot.get("manual_first")),
        )
        self._rack_calibration_dialog = dialog
        accepted = dialog.exec() == QDialog.Accepted
        finisher = getattr(
            self.controller, "finish_rack_calibration_session", None
        )
        if callable(finisher):
            finished = finisher(session_token, accepted=accepted)
            if finished is False:
                accepted = False
        self._rack_calibration_dialog = None
        self._rack_calibration_session_token = None
        self._reset_rack_calibration_launch_ui()

        if accepted:
            print("Rack calibration completed successfully.")
            commit = getattr(self.controller, "commit_rack_calibration", None)
            identity_getter = getattr(self.main_window, "request_configuration_identity", None)
            prepare = getattr(self.controller, "prepare_rack_calibration_change", None)
            reviewer = getattr(self.main_window, "review_guarded_configuration_proposal", None)
            if callable(prepare) and callable(reviewer) and getattr(self.controller, "configuration_safety_guard", None) is not None:
                proposal = prepare()
                if not proposal or not reviewer(proposal, title="Save Rack Calibration"):
                    self.model.rack_model.discard_temp_calibrations()
                else:
                    self.model.rack_model.discard_temp_calibrations()
            elif callable(commit) and callable(identity_getter):
                identity = identity_getter(
                    "Save Rack Calibration",
                    "Save the Left and Right rack anchors as one audited change?",
                )
                if identity is None:
                    self.model.rack_model.discard_temp_calibrations()
                elif not commit(operator=identity[0], reason=identity[1]):
                    self.model.rack_model.discard_temp_calibrations()
            else:
                self.model.rack_model.update_calibration_data()
        else:
            print("Rack calibration was canceled or failed.")
            self.model.rack_model.discard_temp_calibrations()

        manual_chip_loaded = self._rack_calibration_manual_chip_loaded
        origin_slot_number = self._rack_calibration_origin_slot_number
        self._rack_calibration_manual_chip_loaded = False
        self._rack_calibration_origin_slot_number = None
        if manual_chip_loaded:
            self._prompt_manual_rack_calibration_chip_cleanup(origin_slot_number)
        return accepted

    def _prompt_manual_rack_calibration_chip_cleanup(self, origin_slot_number):
        if not self._rack_calibration_cleanup_chip_ready(silent_if_empty=True):
            return False

        options = ["Drop Off in Rack", "Manual Remove", "Leave in Gripper"]
        chooser = getattr(self.main_window, "popup_choice", None)
        if callable(chooser):
            choice = chooser(
                "Calibration Chip Cleanup",
                "The calibration chip is still in the gripper.",
                options,
                default="Drop Off in Rack",
            )
        else:
            response = self.main_window.popup_yes_no(
                "Calibration Chip Cleanup",
                "Drop the calibration chip back into its original rack slot?",
            )
            choice = "Leave in Gripper" if self.main_window._is_no_response(response) else "Drop Off in Rack"

        if choice == "Drop Off in Rack":
            return self._drop_off_manual_rack_calibration_chip(origin_slot_number)
        elif choice == "Manual Remove":
            return self._begin_manual_rack_calibration_chip_removal()
        return True

    def _rack_calibration_cleanup_failure(self, message):
        self.main_window.popup_message("Calibration Chip Cleanup", message)
        return False

    def _rack_calibration_cleanup_chip_ready(self, silent_if_empty=False):
        gripper_head = self._rack_calibration_gripper_printer_head()
        if gripper_head is None:
            if not silent_if_empty:
                self._rack_calibration_cleanup_failure(
                    "There is no calibration chip in the gripper to clean up.",
                )
            return False
        if not self._is_rack_calibration_chip(gripper_head):
            self._rack_calibration_cleanup_failure(
                "The gripper is not holding a calibration chip. Cleanup was not started.",
            )
            return False
        return True

    def _resolve_manual_rack_calibration_origin_slot(self, origin_slot_number):
        if origin_slot_number is None:
            origin_slot_number = getattr(self.rack_model, "gripper_slot_number", None)
        if origin_slot_number is None:
            return None, "Cannot drop off the calibration chip automatically because its origin slot is unknown."

        raw_slot_number = origin_slot_number
        try:
            origin_slot_number = int(origin_slot_number)
        except (TypeError, ValueError):
            return None, f"Calibration chip origin slot '{raw_slot_number}' is invalid."

        slots = getattr(self.rack_model, "slots", None)
        if slots is None:
            get_all_slots = getattr(self.rack_model, "get_all_slots", None)
            slots = get_all_slots() if callable(get_all_slots) else None
        if slots is not None and not 0 <= origin_slot_number < len(slots):
            return None, f"Calibration chip origin slot {origin_slot_number} is out of range."
        return origin_slot_number, ""

    def _drop_off_manual_rack_calibration_chip(self, origin_slot_number):
        if not self._rack_calibration_cleanup_chip_ready():
            return False

        origin_slot_number, message = self._resolve_manual_rack_calibration_origin_slot(origin_slot_number)
        if message:
            return self._rack_calibration_cleanup_failure(message)

        dropper = getattr(self.controller, "drop_off_printer_head", None)
        if not callable(dropper):
            return self._rack_calibration_cleanup_failure(
                "Controller does not support automatic calibration chip dropoff.",
            )

        result = dropper(origin_slot_number, manual=True)
        if result is not True:
            return self._rack_calibration_cleanup_failure(
                "Failed to queue automatic calibration chip dropoff.",
            )
        return True

    def _begin_manual_rack_calibration_chip_removal(self):
        if not self._rack_calibration_cleanup_chip_ready():
            return False

        mover = getattr(self.controller, "move_to_location", None)
        if not callable(mover):
            return self._rack_calibration_cleanup_failure(
                "Cannot move to home before manual calibration chip removal.",
            )

        begin_removal = getattr(self.controller, "begin_manual_calibration_chip_removal", None)
        complete_removal = getattr(self.controller, "complete_manual_calibration_chip_removal", None)
        if not callable(begin_removal) or not callable(complete_removal):
            return self._rack_calibration_cleanup_failure(
                "Controller does not support manual calibration chip removal.",
            )

        failure_reported = {"value": False}

        def report_failure(message):
            failure_reported["value"] = True
            self._rack_calibration_cleanup_failure(str(message or "Manual calibration chip removal failed."))

        def after_home():
            failure_reported["value"] = False
            result = begin_removal(on_open=after_open, on_failed=report_failure)
            if result is False and not failure_reported["value"]:
                report_failure("Failed to queue opening the gripper for calibration chip removal.")

        def after_open():
            self.main_window.popup_message(
                "Remove Calibration Chip",
                "Hold the calibration chip, remove it from the gripper, then click OK to close the gripper.",
            )
            failure_reported["value"] = False
            result = complete_removal(on_failed=report_failure)
            if result is False and not failure_reported["value"]:
                report_failure("Failed to queue closing the gripper after calibration chip removal.")

        if mover("home", manual=True, on_complete=after_home) is False:
            return self._rack_calibration_cleanup_failure(
                "Failed to queue the move home before manual calibration chip removal.",
            )
        return True

    def update_button_states(self, machine_connected):
        """Update the button states based on the machine connection state."""
        for _, _, combined_button, _ in self.slot_widgets:
            combined_button.setEnabled(machine_connected)

    def open_volume_dialog(self,volume):
        # Open the VolumeDialog with the current volume
        dialog = VolumeDialog(volume, self)
        if dialog.exec_():  # Check if the dialog was accepted
            # Update volume and label text after user saves
            new_volume = dialog.get_volume()
            return new_volume
    

    def create_volume_dialog_callback(self, slot_number):
        """Create a callback function that access the printer head loaded at the specified slot and passes the current volume of the 
        of the printer head to the volume dialogue."""
        def volume_dialog_callback():
            if self.controller._rack_controls_blocked():
                return
            if slot_number == -1:
                current_printer_head = self.rack_model.gripper_printer_head
            else:
                slot = self.rack_model.slots[slot_number]
                current_printer_head = slot.printer_head
            if current_printer_head:
                current_volume = current_printer_head.get_current_volume()
                new_volume = self.open_volume_dialog(current_volume)
                if new_volume is not None and not self.controller._rack_controls_blocked():
                    current_printer_head.set_absolute_volume(new_volume)
                    self.update_all_slots()
        return volume_dialog_callback
        

    def create_combined_button_callback(self, slot_number):
        """Create a callback function for the combined Confirm/Load/Unload button."""
        def combined_button_action():
            if not self.model.machine_model.motors_are_enabled():
                self.popup_message_signal.emit("Motors Not Enabled","Please enable and home the motors before picking up printer heads")
                return
            elif not self.model.machine_model.motors_are_homed():
                self.popup_message_signal.emit("Motors Not Homed","Please home the motors before picking up printer heads")
                return
            slot = self.rack_model.slots[slot_number]
            if not slot.confirmed:
                # Confirm the slot
                self.controller.confirm_slot(slot_number)
            elif slot.locked:
                # Unload the printer head
                self.controller.drop_off_printer_head(slot_number,manual=True)
            else:
                # Load the printer head
                self.controller.pick_up_printer_head(slot_number,manual=True)
            self.update_all_slots()
        return combined_button_action
    
    def create_dropdown_change_callback(self, slot_number):
        """Create a callback function for handling dropdown changes."""
        return lambda: self.on_dropdown_change(slot_number)
    
    def on_dropdown_change(self, slot_number):
        """Handle changes in the dropdown menu."""
        dropdown = self.slot_widgets[slot_number][2]
        selected_text = dropdown.currentText()
        if selected_text:
            other_slot_number = self.find_slot_by_printer_head_text(selected_text)
            if other_slot_number is not None:
                self.controller.swap_printer_heads_between_slots(slot_number, other_slot_number)

    
    def create_swap_callback(self, slot_number, combobox):
        """Create a callback function for swapping a slot."""
        def swap_printer_head():
            selected_text = combobox.currentText()
            if selected_text != "Swap":
                printer_head_manager = self.model.printer_head_manager
                # Check if the selected printer head is unassigned
                for printer_head in printer_head_manager.get_unassigned_printer_heads():
                    if selected_text == printer_head.get_display_stock_name():
                        self.controller.swap_printer_head(slot_number, printer_head)
                        self.update_all_slots()  # Update all dropdowns after swapping
                        self.update_unassigned_printer_heads()  # Update the table to reflect the change
                        return

                # Check if the selected printer head is in another slot
                for i, slot in enumerate(self.rack_model.slots):
                    if i != slot_number and slot.printer_head:
                        slot_text = f"Slot {i+1}: {slot.printer_head.get_display_stock_name()}"
                        if selected_text == slot_text:
                            self.controller.swap_printer_heads_between_slots(slot_number, i)
                            self.update_all_slots()  # Update all dropdowns after swapping
                            self.update_unassigned_printer_heads()  # Update the table to reflect the change
                            return
        return swap_printer_head
    
    def update_all_slots(self, *_args):
        """Update all slots in the rack."""
        for slot_number in range(len(self.rack_model.slots)):
            self.update_slot(slot_number)

        self.update_gripper()
        self.update_unassigned_printer_heads()

    def update_slot(self, slot_number):
        """Update the UI for a specific slot."""
        slot = self.rack_model.slots[slot_number]
        label, volume_label, combined_button, swap_combobox = self.slot_widgets[slot_number]

        if slot.printer_head:
            printer_head = slot.printer_head
            if not printer_head.is_calibration_chip():
                complete = printer_head.check_complete(self.model.well_plate)
            else:
                complete = False
            label.setText(printer_head.get_display_stock_name(new_line=True))
            color = QtGui.QColor(printer_head.color)
            color.setAlphaF(0.7)
            rgba_color = f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"
            if complete:
                border_color = 'white'
                label.setStyleSheet(f"background-color: {rgba_color}; border: 2px solid {border_color}; color: white;")
            else:
                label.setStyleSheet(f"background-color: {rgba_color}; color: white;")

            # print(f'slot: {slot_number} locked: {slot.locked} confirmed: {slot.confirmed}')
            if slot.confirmed and not slot.locked:
                combined_button.setText("Load")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
            elif slot.locked:
                combined_button.setText("Unload")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
            else:
                combined_button.setText("Confirm")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")
        else:
            label.setText("Empty")
            label.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")
            if slot.locked:
                combined_button.setText("Unload")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
            else:
                combined_button.setText("Confirm")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")

        # Update dropdown options
        self.update_dropdown(slot_number, swap_combobox)
        swap_combobox.setEnabled(not slot.is_locked())

        # Update the volume label
        if slot.printer_head:
            volume = slot.printer_head.get_current_volume()
            if volume is None:
                volume_label.setText("---")
            else:
                volume_label.setText(f"{round(volume,2)} uL")
        else:
            volume_label.setText("---")
        
        # Update the button's functionality
        combined_button.clicked.disconnect()
        combined_button.clicked.connect(self.create_combined_button_callback(slot_number))

    def update_dropdown(self, slot_number, dropdown):
        """
        Update the dropdown for a specific slot with all available printer heads.
        """
        dropdown.blockSignals(True)
        dropdown.clear()
        dropdown.addItem("Swap")

        # Add all unassigned printer heads
        for printer_head in self.model.printer_head_manager.get_unassigned_printer_heads():
            dropdown.addItem(printer_head.get_display_stock_name())

        # Add all printer heads in other slots
        for i, slot in enumerate(self.rack_model.get_all_slots()):
            if i != slot_number and slot.printer_head:
                dropdown.addItem(f"Slot {i+1}: {slot.printer_head.get_display_stock_name()}")
        
        dropdown.blockSignals(False)

    def update_gripper(self):
        """Update the UI when the gripper state changes."""
        review = getattr(self.controller, "rack_recovery_required", lambda: False)() is True
        self.review_rack_button.setVisible(review)
        returning = review and getattr(self.controller, "_rack_return_review", None) is not None
        self.return_reviewed_button.setVisible(returning)
        self.gripper_state.setVisible(not review)
        if review:
            waiting = getattr(self.controller, "_rack_home_review", None) is not None
            self.gripper_label.setText("Contents unverified" if returning else
                                       "Home required" if waiting else "Head or clearance unverified")
            self.gripper_volume_label.setText("---")
            return
        if self.rack_model.gripper_printer_head:
            printer_head = self.rack_model.gripper_printer_head
            self.gripper_label.setText(printer_head.get_display_stock_name(new_line=True))
            self.gripper_label.setStyleSheet(f"background-color: {printer_head.color}; color: white;")
            volume = printer_head.get_current_volume()
            if volume is None:
                self.gripper_volume_label.setText("---")
            else:
                self.gripper_volume_label.setText(f"{round(volume,2)} uL")
        else:
            self.gripper_volume_label.setText("---")
            self.gripper_label.setText("Gripper Empty")
            self.gripper_label.setStyleSheet("background-color: none; color: white;")

    def update_unassigned_printer_heads(self):
        """Update the table with unassigned printer heads."""
        unassigned_printer_heads = self.model.printer_head_manager.get_unassigned_printer_heads()
        self.unassigned_table.setRowCount(len(unassigned_printer_heads))

        for row, printer_head in enumerate(unassigned_printer_heads):
            if not printer_head.is_calibration_chip():
                complete = printer_head.check_complete(self.model.well_plate)
            else:
                complete = True
            color = printer_head.get_color()
            color = QtGui.QColor(color)
            color.setAlphaF(0.5)

            text_name = printer_head.get_display_stock_name()
            if printer_head.is_calibration_chip():
                text_name = f"Calibration"
            reagent_item = QTableWidgetItem(text_name)
            reagent_item.setTextAlignment(Qt.AlignCenter)
            if complete:
                font_color = self.color_dict['light_gray']
                font = reagent_item.font()
                font.setBold(False)  # Make the text bold
                reagent_item.setFont(font)  # Set the font
            else:
                font_color = self.color_dict['white']
                font = reagent_item.font()
                font.setBold(True)  # Make the text bold
                reagent_item.setFont(font)  # Set the font
            reagent_item.setForeground(QtGui.QBrush(QtGui.QColor(font_color)))  # Set the text color
            reagent_item.setBackground(QtGui.QBrush(QtGui.QColor(color)))

            self.unassigned_table.setItem(row, 0, reagent_item)
    
    def toggle_load(self, slot_number):
        """Toggle loading/unloading between the slot and gripper."""
        slot = self.rack_model.slots[slot_number]
        if slot.printer_head is None and self.rack_model.gripper_printer_head:
            self.controller.drop_off_printer_head(slot_number)
        elif slot.printer_head and self.rack_model.gripper_printer_head is None:
            self.controller.pick_up_printer_head(slot_number)

    def update_gripper_state(self, gripper_state):
        """Update the gripper state label."""
        if gripper_state == True:
            self.gripper_state.setText("Open")
            self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
        else:
            self.gripper_state.setText("Closed")
            self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")


class BoardStatusBox(QGroupBox):
    '''
    A widget to display the status of the machine board.
    Displays a grid with the label of the variable from the board and the value of the variable.
    Includes the cycle count and max cycle time for the board.
    '''
    def __init__(self, main_window, model, controller):
        super().__init__('STATUS')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller
        
        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True

        self.init_ui()

        # Connect model signals to the update methods
        self.model.machine_state_updated.connect(self.update_status)
        self.model.location_model.locations_updated.connect(self.update_status)
        self.model.machine_model.machine_paused.connect(self.update_status)
        self.model.machine_model.home_status_signal.connect(self.update_status)
        if self.legacy_mode:
            self.model.calibration_model.mass_updated_signal.connect(self.update_status)
    
    def init_ui(self):
        """Initialize the user interface."""
        self.layout = QtWidgets.QGridLayout(self)
        self.layout.setContentsMargins(8, 4, 8, 6)
        self.layout.setHorizontalSpacing(10)
        self.layout.setVerticalSpacing(2)

        self.labels = {
            'Homed': QLabel('False'),
            'Paused': QLabel('False'),
            'Location': QLabel('Unknown'),
            'Cycle Count': QLabel('0'),
            'Current Micros': QLabel('0'),
            # 'Mass': QLabel('0'),
            # 'Stable': QLabel('False')
        }
        if hasattr(self.model, "droplet_camera_model"):
            self.labels['Flash Session'] = QLabel('Disarmed')
            self.labels['Flash Fault'] = QLabel('None')
        if self.legacy_mode:
            self.labels['Mass'] = QLabel('0')
            self.labels['Stable'] = QLabel('False')

        self.status_name_labels = {}
        compact_items = [
            item for item in self.labels.items() if item[0] != 'Flash Fault'
        ]
        for index, (label, value) in enumerate(compact_items):
            row = index // 2
            pair_column = (index % 2) * 2
            label_label = QLabel(label)
            label_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.status_name_labels[label] = label_label
            self.layout.addWidget(label_label, row, pair_column)
            self.layout.addWidget(value, row, pair_column + 1)

        if 'Flash Fault' in self.labels:
            row = (len(compact_items) + 1) // 2
            fault_label = QLabel('Flash Fault')
            fault_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            fault_value = self.labels['Flash Fault']
            fault_value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.status_name_labels['Flash Fault'] = fault_label
            self.layout.addWidget(fault_label, row, 0)
            self.layout.addWidget(fault_value, row, 1, 1, 3)

        self.layout.setColumnStretch(1, 1)
        self.layout.setColumnStretch(3, 1)
        
        self.setLayout(self.layout)

    def update_status(self):
        """Update the labels with the current board status."""
        self.labels['Location'].setText(self.model.machine_model.current_location)
        self.labels['Homed'].setText(str(self.model.machine_model.motors_homed))
        self.labels['Paused'].setText(str(self.model.machine_model.paused))
        self.labels['Cycle Count'].setText(str(self.model.machine_model.cycle_count))
        self.labels['Current Micros'].setText(str(self.model.machine_model.current_micros))
        cam = getattr(self.model, "droplet_camera_model", None)
        if cam is not None and 'Flash Session' in self.labels:
            armed_getter = getattr(cam, "get_flash_session_armed", None)
            fault_getter = getattr(cam, "get_flash_fault_latched", None)
            reason_getter = getattr(cam, "get_flash_fault_reason_display", None)
            armed = bool(armed_getter()) if callable(armed_getter) else bool(getattr(cam, "flash_session_armed", False))
            fault_latched = bool(fault_getter()) if callable(fault_getter) else bool(getattr(cam, "flash_fault_latched", False))
            if callable(reason_getter):
                reason_text = str(reason_getter())
            else:
                reason_text = str(getattr(cam, "flash_fault_reason", "") or "None")
            self.labels['Flash Session'].setText('Armed' if armed else 'Disarmed')
            self.labels['Flash Fault'].setText(reason_text if fault_latched else 'None')

        if self.legacy_mode:
            self.labels['Mass'].setText(str(self.model.calibration_model.get_current_mass()))
            self.labels['Stable'].setText(str(self.model.calibration_model.is_mass_stable()))

class ExperimentTaskListWidget(QGroupBox):
    """Read-only experiment workflow guide for global readiness and per-head tasks."""

    REFRESH_DEBOUNCE_MS = 500
    STATE_LABELS = {
        "done": "Done",
        "current": "Current",
        "waiting": "Waiting",
        "blocked": "Blocked",
        "optional": "Optional",
        "in_progress": "In progress",
        "stopping": "Stopping",
    }
    STATE_COLORS = {
        "done": "#2f855a",
        "current": "#2b6cb0",
        "waiting": "#666666",
        "blocked": "#9b2c2c",
        "optional": "#805ad5",
        "in_progress": "#2b6cb0",
        "stopping": "#996515",
    }
    MANUAL_REFUEL_CHECK_STATUS_LABELS = {
        "passed_refuel_check": "Passed",
        "not_required": "Not required",
        "missing_refuel_check": "Required",
        "required_refuel_check": "Required",
        "deferred_refuel_check": "Deferred",
        "failed_refuel_check": "Failed",
        "unclear_refuel_check": "Unclear",
        "bypassed_refuel_check": "Bypassed",
        "stale_refuel_check": "Stale",
        "settings_unavailable": "Settings changed",
        "print_pulse_width_mismatch": "Settings changed",
        "refuel_pulse_width_mismatch": "Settings changed",
        "print_pressure_mismatch": "Settings changed",
        "refuel_pressure_mismatch": "Settings changed",
        "context_unavailable": "Status unavailable",
        "validation_unavailable": "Status unavailable",
    }

    def __init__(self, main_window, model, controller):
        super().__init__("EXPERIMENT GUIDE")
        self.main_window = main_window
        self.model = model
        self.controller = controller
        self.color_dict = getattr(main_window, "color_dict", {}) or {}
        self._sections = {}
        self._manual_section_states = {}
        self._connected_signals = []
        self._last_experiment_identity = None
        self._last_render_signature = None
        self._last_guide_snapshot_signatures = None
        self._last_calibration_summary_signature = None
        self._empty_label = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(self.REFRESH_DEBOUNCE_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        self._init_ui()
        self._connect_refresh_signals()
        self.refresh()
        self._last_calibration_summary_signature = self._calibration_summary_signature()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.next_label = QLabel("Next: Load or create an experiment")
        self.next_label.setWordWrap(True)
        self.next_label.setStyleSheet("color: white; font-weight: bold;")
        layout.addWidget(self.next_label)

        self.blocking_label = QLabel("")
        self.blocking_label.setWordWrap(True)
        self.blocking_label.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')};")
        layout.addWidget(self.blocking_label)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setFocusPolicy(Qt.NoFocus)
        self.scroll_widget = QWidget()
        self.sections_layout = QVBoxLayout(self.scroll_widget)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(6)
        self.sections_layout.addStretch(1)
        self.scroll_area.setWidget(self.scroll_widget)
        layout.addWidget(self.scroll_area, stretch=1)

    def _safe_connect(self, signal, callback):
        connector = getattr(signal, "connect", None)
        if not callable(connector):
            return
        try:
            connector(callback)
            self._connected_signals.append(signal)
        except Exception:
            pass

    def _connect_refresh_signals(self):
        self._safe_connect(getattr(self.model, "experiment_loaded", None), self._on_experiment_loaded)
        rack = getattr(self.model, "rack_model", None)
        well_plate = getattr(self.model, "well_plate", None)
        machine_model = getattr(self.model, "machine_model", None)
        calibration_manager = getattr(self.model, "calibration_manager", None)
        experiment_model = getattr(self.model, "experiment_model", None)

        self._safe_connect(getattr(rack, "gripper_updated", None), self.request_refresh)
        self._safe_connect(getattr(rack, "slot_updated", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "well_state_changed_signal", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "clear_all_wells_signal", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "plate_format_changed_signal", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "machine_state_updated", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "motor_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "home_status_signal", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "regulation_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(self.controller, "array_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(self.controller, "array_complete", None), self.request_refresh)
        self._safe_connect(
            getattr(calibration_manager, "characterizationSummaryUpdated", None),
            self._on_calibration_summary_updated,
        )
        self._safe_connect(getattr(experiment_model, "applied_imaging_calibration_changed", None), self.request_refresh)
        self._safe_connect(getattr(experiment_model, "manual_refuel_check_changed", None), self.request_refresh)

    def _on_experiment_loaded(self, *_args):
        self._manual_section_states.clear()
        self._last_render_signature = None
        self._last_guide_snapshot_signatures = None
        self._last_calibration_summary_signature = None
        self.refresh()
        self._last_calibration_summary_signature = self._calibration_summary_signature()

    def request_refresh(self, *_args):
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _on_calibration_summary_updated(self, *_args):
        signature = self._calibration_summary_signature()
        if signature == self._last_calibration_summary_signature:
            return
        self._last_calibration_summary_signature = signature
        self.request_refresh()

    @staticmethod
    def _call_bool(obj, name, default=False):
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return bool(default)
        return bool(getattr(obj, name, default))

    @staticmethod
    def _call_value(obj, name, default=None, *args, **kwargs):
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return fn(*args, **kwargs)
            except Exception:
                return default
        return getattr(obj, name, default)

    def _experiment_identity(self):
        em = getattr(self.model, "experiment_model", None)
        for attr in ("experiment_file_path", "experiment_dir_path"):
            value = getattr(em, attr, None)
            if value:
                return str(value)
        return id(em)

    def _all_wells(self):
        well_plate = getattr(self.model, "well_plate", None)
        getter = getattr(well_plate, "get_all_wells", None)
        if callable(getter):
            try:
                return list(getter() or [])
            except Exception:
                return []
        return list(getattr(well_plate, "wells", []) or [])

    def _well_assigned_reaction(self, well):
        return getattr(well, "assigned_reaction", getattr(well, "assigned_reaction", None))

    def _experiment_ready(self):
        reaction_collection = getattr(self.model, "reaction_collection", None)
        is_empty = getattr(reaction_collection, "is_empty", None)
        if callable(is_empty):
            try:
                if bool(is_empty()):
                    return False
            except Exception:
                pass

        return any(self._well_assigned_reaction(well) is not None for well in self._all_wells())

    def _read_only_experiment_view_active(self):
        getter = getattr(self.model, "is_read_only_experiment_view_active", None)
        if not callable(getter):
            getter = getattr(self.model, "is_completed_execution_view_active", None)
        return bool(callable(getter) and getter())

    def _completed_execution_view_active(self):
        getter = getattr(self.model, "is_completed_execution_view_active", None)
        return bool(callable(getter) and getter())

    def _queue_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        return True

    def _global_tasks(self):
        if self._read_only_experiment_view_active():
            completed = self._completed_execution_view_active()
            return [
                {
                    "key": "experiment",
                    "label": (
                        "Completed experiment loaded read-only"
                        if completed
                        else "Older experiment loaded read-only"
                    ),
                    "done": self._experiment_ready(),
                    "next": (
                        "Load the completed experiment"
                        if completed
                        else "Load the older experiment"
                    ),
                    "blocking": "The saved experiment could not be displayed.",
                }
            ]
        machine_model = getattr(self.model, "machine_model", None)
        well_plate = getattr(self.model, "well_plate", None)
        return [
            {
                "key": "experiment",
                "label": "Experiment loaded",
                "done": self._experiment_ready(),
                "next": "Load or create an experiment",
                "blocking": "Open Experiment Editor and generate a print array.",
            },
            {
                "key": "connected",
                "label": "Machine connected",
                "done": self._call_bool(machine_model, "is_connected", False),
                "next": "Connect to the machine",
                "blocking": "Use the connection controls before preparing the run.",
            },
            {
                "key": "motors_enabled",
                "label": "Motors enabled",
                "done": self._call_bool(machine_model, "motors_are_enabled", False),
                "next": "Enable motors",
                "blocking": "Motors must be enabled before head handling or printing.",
            },
            {
                "key": "motors_homed",
                "label": "Motors homed",
                "done": self._call_bool(machine_model, "motors_are_homed", False),
                "next": "Home motors",
                "blocking": "Home the motors before moving to rack, camera, or plate positions.",
            },
            {
                "key": "pressure",
                "label": "Pressure regulation running",
                "done": bool(getattr(machine_model, "regulating_print_pressure", False)),
                "next": "Start pressure regulation",
                "blocking": "Pressure regulation is required before calibration or array printing.",
            },
            {
                "key": "plate_calibration",
                "label": "Plate calibration applied",
                "done": self._call_bool(well_plate, "check_calibration_applied", False),
                "next": "Apply plate calibration",
                "blocking": "Calibrate the plate before starting a print array.",
            },
        ]

    def _first_incomplete_global_task(self):
        for task in self._global_tasks():
            if not task["done"]:
                return task
        return None

    def _active_head(self):
        if self._read_only_experiment_view_active():
            return None
        rack = getattr(self.model, "rack_model", None)
        getter = getattr(rack, "get_gripper_printer_head", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                return None
        return getattr(rack, "gripper_printer_head", None)

    def _head_stock_id(self, head):
        value = self._call_value(head, "get_stock_id", None)
        if value is not None:
            return str(value)
        stock = getattr(head, "stock_solution", None)
        value = self._call_value(stock, "get_stock_id", None)
        return None if value is None else str(value)

    def _head_key(self, head):
        stock_id = self._head_stock_id(head)
        if stock_id:
            return stock_id
        return str(id(head))

    def _is_calibration_chip(self, head):
        return self._call_bool(head, "is_calibration_chip", False)

    def _discover_heads(self):
        if self._read_only_experiment_view_active():
            getter = getattr(
                self.model, "get_read_only_experiment_display_heads", None
            )
            if not callable(getter):
                getter = getattr(
                    self.model, "get_completed_execution_display_heads", None
                )
            if not self._completed_execution_view_active():
                return []
            return list(getter() or ()) if callable(getter) else []

        heads = []
        manager = getattr(self.model, "printer_head_manager", None)
        heads.extend(list(getattr(manager, "printer_heads", []) or []))

        active = self._active_head()
        if active is not None:
            heads.append(active)

        rack = getattr(self.model, "rack_model", None)
        for slot in list(getattr(rack, "slots", []) or []):
            head = getattr(slot, "printer_head", None)
            if head is not None:
                heads.append(head)

        getter = getattr(manager, "get_unassigned_printer_heads", None)
        if callable(getter):
            try:
                heads.extend(list(getter() or []))
            except Exception:
                pass

        deduped = []
        seen = set()
        for head in heads:
            if head is None or self._is_calibration_chip(head):
                continue
            key = self._head_key(head)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(head)
        return deduped

    def _display_head_name(self, head):
        for args in ((False,), tuple()):
            fn = getattr(head, "get_display_stock_name", None)
            if callable(fn):
                try:
                    value = fn(*args)
                    if value:
                        return str(value).replace("\n", " ")
                except Exception:
                    pass
        stock_id = self._head_stock_id(head)
        if stock_id:
            stock_manager = getattr(self.model, "stock_solutions", None)
            formatter = getattr(stock_manager, "get_formatted_from_stock_id", None)
            if callable(formatter):
                try:
                    return str(formatter(stock_id))
                except Exception:
                    pass
            return stock_id
        return "Printer head"

    def _applied_calibration_record(self, head):
        em = getattr(self.model, "experiment_model", None)
        getter = getattr(em, "get_applied_imaging_calibration", None)
        if callable(getter):
            try:
                record = getter(printer_head=head)
                return record if isinstance(record, dict) else None
            except Exception:
                return None
        return None

    def _head_calibrated(self, head):
        return (
            self._call_bool(head, "check_calibration_complete", False)
            or self._applied_calibration_record(head) is not None
            or self._head_has_calibration_summary_row(head)
        )

    def _calibration_summary_rows(self):
        calibration_manager = getattr(self.model, "calibration_manager", None)
        getter = getattr(calibration_manager, "get_characterization_summary_rows", None)
        if not callable(getter):
            return []
        try:
            return list(getter() or [])
        except Exception:
            return []

    @staticmethod
    def _summary_value(row, key):
        if isinstance(row, dict):
            return row.get(key)
        return getattr(row, key, None)

    def _calibration_summary_row_signature(self, row):
        keys = (
            "run_id",
            "source_run_id",
            "source_phase_key",
            "source_step_index",
            "source_pressure_index",
            "phase",
            "pw_us",
            "pressure_psi",
            "delay_us",
            "printing_mode",
            "valid",
        )
        return tuple(str(self._summary_value(row, key)) for key in keys)

    def _calibration_summary_signature(self):
        return tuple(
            self._calibration_summary_row_signature(row)
            for row in self._calibration_summary_rows()
        )

    def _head_has_calibration_summary_row(self, head):
        rows = self._calibration_summary_rows()
        if not rows:
            return False

        head_stock_id = self._head_stock_id(head)
        head_name = self._display_head_name(head)
        active = self._active_head()
        is_active = active is head or (
            active is not None and self._head_key(active) == self._head_key(head)
        )

        for row in rows:
            valid = self._summary_value(row, "valid")
            if valid is False:
                continue

            row_tokens = [
                self._summary_value(row, key)
                for key in (
                    "stock_id",
                    "stock_solution",
                    "reagent_id",
                    "reagent_name",
                    "stock_name",
                    "stock_label",
                )
            ]
            normalized_tokens = {str(token) for token in row_tokens if token is not None}
            if head_stock_id and head_stock_id in normalized_tokens:
                return True
            if head_name and head_name in normalized_tokens:
                return True
            if not normalized_tokens and is_active:
                return True
        return False

    def _reaction_target_for_stock(self, reaction, stock_id):
        getter = getattr(reaction, "get_target_droplets_for_stock", None)
        if callable(getter):
            try:
                value = getter(stock_id)
                return int(value or 0)
            except Exception:
                return 0
        reagents = getattr(reaction, "reagents", None)
        reagent = reagents.get(stock_id) if isinstance(reagents, dict) else None
        return int(getattr(reagent, "target_droplets", 0) or 0)

    def _well_remaining_for_stock(self, well, stock_id):
        getter = getattr(well, "get_remaining_droplets", None)
        if callable(getter):
            try:
                return int(getter(stock_id) or 0)
            except Exception:
                pass
        reaction = self._well_assigned_reaction(well)
        getter = getattr(reaction, "get_remaining_droplets_for_stock", None)
        if callable(getter):
            try:
                return int(getter(stock_id) or 0)
            except Exception:
                return 0
        target = self._reaction_target_for_stock(reaction, stock_id)
        added = 0
        reagents = getattr(reaction, "reagents", None)
        reagent = reagents.get(stock_id) if isinstance(reagents, dict) else None
        if reagent is not None:
            added = int(getattr(reagent, "added_droplets", 0) or 0)
        return max(0, target - added)

    def _head_print_progress(self, head):
        stock_id = self._head_stock_id(head)
        total = 0
        printed = 0
        remaining_droplets = 0
        if not stock_id:
            return {"stock_id": stock_id, "total_wells": 0, "printed_wells": 0, "remaining_droplets": 0}

        for well in self._all_wells():
            reaction = self._well_assigned_reaction(well)
            if reaction is None:
                continue
            target = self._reaction_target_for_stock(reaction, stock_id)
            if target <= 0:
                continue
            total += 1
            remaining = self._well_remaining_for_stock(well, stock_id)
            remaining_droplets += remaining
            if remaining <= 0:
                printed += 1

        return {
            "stock_id": stock_id,
            "total_wells": total,
            "printed_wells": printed,
            "remaining_droplets": remaining_droplets,
        }

    def _preflight_blocking_message(self):
        getter = getattr(self.controller, "get_print_array_imaging_calibration_preflight", None)
        if not callable(getter):
            return ""
        try:
            result = getter() or {}
        except Exception:
            return ""
        if bool(result.get("ok", True)):
            return ""
        return str(result.get("message") or "")

    def _manual_refuel_preflight_for_head(self, head, *, is_active=False):
        if head is None:
            return {"ok": True, "code": "not_required", "message": ""}

        if is_active:
            getter = getattr(self.controller, "get_print_array_refuel_check_preflight", None)
            if callable(getter):
                try:
                    result = getter() or {}
                except Exception as exc:
                    result = {
                        "ok": False,
                        "code": "validation_unavailable",
                        "message": f"Manual refuel check status could not be read: {exc}",
                    }
                if isinstance(result, dict):
                    return result

        experiment_model = getattr(self.model, "experiment_model", None)
        validator = getattr(experiment_model, "validate_manual_refuel_check_for_print", None)
        if callable(validator):
            try:
                result = validator(
                    printer_head=head,
                    machine_model=getattr(self.model, "machine_model", None),
                )
            except Exception as exc:
                result = {
                    "ok": False,
                    "code": "validation_unavailable",
                    "message": f"Manual refuel check status could not be read: {exc}",
                }
            if isinstance(result, dict):
                return result

        return {"ok": True, "code": "not_required", "message": ""}

    def _manual_refuel_task_for_head(self, head, *, is_active=False):
        result = self._manual_refuel_preflight_for_head(head, is_active=is_active)
        if not isinstance(result, dict):
            return None

        ok = bool(result.get("ok", False))
        code = str(result.get("code") or ("passed_refuel_check" if ok else "required_refuel_check"))
        if ok and code == "not_required":
            return None

        message = str(result.get("message") or "").strip()
        if not ok and not message:
            status = self.MANUAL_REFUEL_CHECK_STATUS_LABELS.get(code, "Required")
            message = f"Manual refuel check status: {status}."
        return {
            "key": "manual_refuel",
            "label": "Manual refuel check",
            "done": ok,
            "blocking": "" if ok else message,
            "preflight_code": code,
        }

    def _head_context(self, head):
        active = self._active_head()
        is_active = active is head or (
            active is not None and self._head_key(active) == self._head_key(head)
        )
        completed_view = self._completed_execution_view_active()
        applied = completed_view or self._applied_calibration_record(head) is not None
        calibrated = completed_view or self._head_calibrated(head)
        progress = self._head_print_progress(head)
        has_work = progress["total_wells"] > 0
        printed = has_work and progress["remaining_droplets"] <= 0
        dropped_off = printed and not is_active
        load_done = is_active or dropped_off
        queue_idle = self._queue_idle()
        array_state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = array_state_getter() if callable(array_state_getter) else "idle"

        load_task = {"key": "load", "label": "Load printer head", "done": load_done, "blocking": ""}
        calibrate_task = {
            "key": "calibrate",
            "label": "Calibrate printer head",
            "done": calibrated,
            "blocking": "" if is_active else "Load this printer head before calibrating.",
        }
        apply_task = {
            "key": "apply",
            "label": "Apply calibration to experiment",
            "done": applied,
            "blocking": "" if calibrated else "Complete or select a calibration result first.",
        }
        manual_refuel_task = (
            None
            if completed_view
            else self._manual_refuel_task_for_head(head, is_active=is_active)
        )
        print_task = {
            "key": "print",
            "label": "Print array",
            "done": printed,
            "blocking": "",
        }
        recheck_task = {
            "key": "recheck",
            "label": "Bookend recheck",
            "done": False,
            "optional": True,
            "blocking": "Optional until this workflow saves recheck results.",
        }
        dropoff_task = {
            "key": "dropoff",
            "label": "Drop off printer head",
            "done": dropped_off,
            "blocking": "" if printed else "Print this head's assigned wells first.",
        }
        tasks = [load_task, calibrate_task, apply_task]
        if manual_refuel_task is not None:
            tasks.append(manual_refuel_task)
        tasks.extend([print_task, recheck_task, dropoff_task])

        if is_active and applied:
            preflight_message = self._preflight_blocking_message()
        else:
            preflight_message = ""

        for task in tasks:
            task["state"] = "done" if task.get("done") else "waiting"

        current = None
        if dropped_off:
            current = None
        elif not is_active:
            current = load_task
        elif not calibrated:
            current = calibrate_task
        elif not applied:
            current = apply_task
        elif manual_refuel_task is not None and not manual_refuel_task.get("done"):
            current = manual_refuel_task
        elif has_work and not printed:
            current = print_task
        elif printed and is_active:
            current = dropoff_task

        if current is not None:
            current["state"] = "current"

        if current is load_task and not queue_idle:
            current["state"] = "blocked"
            current["blocking"] = "The command queue must finish before loading this printer head."
        elif current is dropoff_task and not queue_idle:
            current["state"] = "blocked"
            current["blocking"] = "The command queue must finish before dropping off this printer head."

        if current is print_task:
            if array_state == "running":
                current["state"] = "in_progress"
                current["blocking"] = "Array printing is in progress."
            elif array_state == "stop_requested":
                current["state"] = "stopping"
                current["blocking"] = "The array will stop after the current well."
            elif not queue_idle:
                current["state"] = "blocked"
                current["blocking"] = "The command queue must finish before printing."
            elif preflight_message:
                current["state"] = "blocked"
                current["blocking"] = preflight_message
        elif manual_refuel_task is not None and current is manual_refuel_task:
            current["state"] = "blocked" if current.get("blocking") else "current"
        elif current is calibrate_task and not is_active:
            current["state"] = "blocked"
        elif current is apply_task and not calibrated:
            current["state"] = "blocked"
        elif current is dropoff_task and not printed:
            current["state"] = "blocked"

        recheck_task["state"] = "optional"

        done_count = sum(1 for task in tasks if task.get("done") and not task.get("optional"))
        total_count = sum(1 for task in tasks if not task.get("optional"))
        return {
            "head": head,
            "key": self._head_key(head),
            "name": self._display_head_name(head),
            "is_active": is_active,
            "applied": applied,
            "calibrated": calibrated,
            "printed": printed,
            "progress": progress,
            "tasks": tasks,
            "current_task": current,
            "done_count": done_count,
            "total_count": total_count,
        }

    def _choose_next(self, head_contexts):
        global_task = self._first_incomplete_global_task()
        if global_task is not None:
            return f"Next: {global_task['next']}", global_task.get("blocking", "")

        if self._read_only_experiment_view_active():
            return (
                ("Next: Experiment complete", "")
                if self._completed_execution_view_active()
                else ("Next: Read-only experiment", "")
            )

        for context in head_contexts:
            if context["is_active"] and context["current_task"] is not None:
                task = context["current_task"]
                if task.get("key") == "print" and task.get("state") == "in_progress":
                    return f"Next: Printing array for {context['name']}", task.get("blocking", "")
                if task.get("key") == "print" and task.get("state") == "stopping":
                    return f"Next: Stopping after current well for {context['name']}", task.get("blocking", "")
                return f"Next: {task['label']} for {context['name']}", task.get("blocking", "")

        for context in head_contexts:
            if context["current_task"] is not None:
                task = context["current_task"]
                return f"Next: {task['label']} for {context['name']}", task.get("blocking", "")

        if head_contexts:
            return "Next: Experiment complete", ""
        return "Next: Add printer heads to the experiment", "Create or load an experiment with reagent assignments."

    def _row_style(self, state):
        color = self.STATE_COLORS.get(state, "#666666")
        if state in {"current", "in_progress", "stopping"}:
            return f"color: white; background-color: {color}; padding: 2px 4px; border-radius: 2px;"
        if state == "blocked":
            return f"color: white; background-color: {color}; padding: 2px 4px; border-radius: 2px;"
        return f"color: {color};"

    def _style_color(self, name, fallback):
        value = str(self.color_dict.get(name) or fallback)
        return value if QtGui.QColor(value).isValid() else fallback

    def _make_task_row(self, task):
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)

        line = QWidget()
        line_layout = QHBoxLayout(line)
        line_layout.setContentsMargins(0, 0, 0, 0)
        line_layout.setSpacing(6)
        label = QLabel(str(task.get("label", "")))
        label.setWordWrap(True)
        label.setStyleSheet("color: white;")
        state = str(task.get("state") or ("done" if task.get("done") else "waiting"))
        state_label = QLabel(self.STATE_LABELS.get(state, state.title()))
        state_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        state_label.setStyleSheet(self._row_style(state))
        line_layout.addWidget(label, stretch=1)
        line_layout.addWidget(state_label)
        layout.addWidget(line)

        blocking = str(task.get("blocking") or "")
        if blocking and state in {"blocked", "current", "optional"}:
            detail = QLabel(blocking)
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')}; font-size: 10px;")
            layout.addWidget(detail)
        return row

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _make_section(self, key, title, expanded=False):
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)

        button = QtWidgets.QToolButton()
        button.setText(title)
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        button.setCheckable(True)
        button.setChecked(bool(expanded))
        header_bg = self._style_color("dark_gray", "#444444")
        button.setStyleSheet(
            f"color: #ffffff; background-color: {header_bg}; "
            "border: none; padding: 5px; font-weight: bold;"
        )
        outer.addWidget(button)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(8, 4, 4, 6)
        body_layout.setSpacing(4)
        body.setVisible(bool(expanded))
        outer.addWidget(body)

        def _toggle(checked):
            body.setVisible(bool(checked))
            button.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
            self._manual_section_states[key] = bool(checked)

        button.toggled.connect(_toggle)
        return {"container": container, "button": button, "body": body, "layout": body_layout}

    def _section_expanded(self, key, default=False):
        if key in self._manual_section_states:
            return bool(self._manual_section_states[key])
        return bool(default)

    def _add_section(self, key, title, rows, expanded=False):
        section = self._make_section(key, title, expanded=expanded)
        for row in rows:
            section["layout"].addWidget(row)
        insert_index = max(0, self.sections_layout.count() - 1)
        self.sections_layout.insertWidget(insert_index, section["container"])
        self._sections[key] = section
        return section

    def _replace_section_rows(self, section, rows):
        layout = section.get("layout") if isinstance(section, dict) else None
        if layout is None:
            return False
        self._clear_layout(layout)
        for row in rows:
            layout.addWidget(row)
        return True

    def _global_task_rows(self, tasks=None):
        tasks = list(tasks if tasks is not None else self._global_tasks())
        first_incomplete = next((task for task in tasks if not task["done"]), None)
        current_key = None if first_incomplete is None else first_incomplete.get("key")
        rows = []
        for task in tasks:
            state = "done" if task["done"] else ("current" if task.get("key") == current_key else "waiting")
            rows.append({"label": task["label"], "state": state, "blocking": task.get("blocking", "")})
        return rows

    def _render_global_section(self, snapshot=None):
        row_payloads = list(snapshot.get("global_rows", [])) if isinstance(snapshot, dict) else self._global_task_rows()
        rows = [self._make_task_row(row) for row in row_payloads]
        expanded = self._section_expanded(
            "global",
            default=any(row.get("state") == "current" for row in row_payloads),
        )
        self._add_section("global", "Run Readiness", rows, expanded=expanded)

    def _head_section_title(self, context):
        progress = context["progress"]
        printed = progress["printed_wells"]
        total = progress["total_wells"]
        title = (
            f"{context['name']} | {context['done_count']}/{context['total_count']} | "
            f"{printed}/{total} wells"
        )
        if context["is_active"]:
            title += " | Loaded"
        elif context["current_task"] is None:
            title += " | Complete"
        return title

    def _render_head_section(self, context):
        title = self._head_section_title(context)
        section_key = f"head:{context['key']}"
        rows = [self._make_task_row(task) for task in context["tasks"]]
        expanded = True if context["is_active"] else self._section_expanded(section_key, default=False)
        self._add_section(section_key, title, rows, expanded=expanded)

    def _render_empty_message(self):
        empty = QLabel("No printer heads found for the current experiment.")
        empty.setWordWrap(True)
        empty.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')};")
        self.sections_layout.insertWidget(max(0, self.sections_layout.count() - 1), empty)
        self._empty_label = empty

    @staticmethod
    def _global_section_signature(row_payloads):
        return tuple(
            (
                str(row.get("label")),
                str(row.get("state")),
                str(row.get("blocking") or ""),
            )
            for row in row_payloads
        )

    @staticmethod
    def _head_section_signature(context):
        current = context.get("current_task")
        task_signature = tuple(
            (
                str(task.get("key")),
                str(task.get("state")),
                bool(task.get("done")),
                str(task.get("blocking") or ""),
            )
            for task in context["tasks"]
        )
        return (
            str(context["key"]),
            str(context["name"]),
            bool(context["is_active"]),
            bool(context["applied"]),
            bool(context["calibrated"]),
            bool(context["printed"]),
            None if current is None else str(current.get("key")),
            int(context["done_count"]),
            int(context["total_count"]),
            task_signature,
        )

    @staticmethod
    def _head_progress_signature(context):
        progress = context["progress"]
        return (
            int(progress.get("printed_wells", 0)),
            int(progress.get("total_wells", 0)),
        )

    def _build_guide_snapshot(self, current_identity=None):
        current_identity = self._experiment_identity() if current_identity is None else current_identity
        head_contexts = [self._head_context(head) for head in self._discover_heads()]
        next_text, blocking_text = self._choose_next(head_contexts)
        global_rows = self._global_task_rows()
        active_key = next((str(context["key"]) for context in head_contexts if context["is_active"]), "")
        head_keys = tuple(str(context["key"]) for context in head_contexts)
        return {
            "identity": current_identity,
            "head_contexts": head_contexts,
            "next_text": next_text,
            "blocking_text": blocking_text,
            "global_rows": global_rows,
            "structure_signature": (
                str(current_identity),
                head_keys,
                active_key,
                bool(head_contexts),
            ),
            "next_signature": (str(next_text), str(blocking_text)),
            "global_section_signature": self._global_section_signature(global_rows),
            "head_section_signatures": {
                str(context["key"]): self._head_section_signature(context)
                for context in head_contexts
            },
            "head_progress_signatures": {
                str(context["key"]): self._head_progress_signature(context)
                for context in head_contexts
            },
        }

    @staticmethod
    def _snapshot_signatures(snapshot):
        return {
            "structure_signature": snapshot["structure_signature"],
            "next_signature": snapshot["next_signature"],
            "global_section_signature": snapshot["global_section_signature"],
            "head_section_signatures": dict(snapshot["head_section_signatures"]),
            "head_progress_signatures": dict(snapshot["head_progress_signatures"]),
        }

    def _needs_full_rebuild(self, snapshot):
        previous = self._last_guide_snapshot_signatures
        if previous is None:
            return True
        if snapshot["structure_signature"] != previous.get("structure_signature"):
            return True
        if "global" not in self._sections:
            return True
        for context in snapshot["head_contexts"]:
            if f"head:{context['key']}" not in self._sections:
                return True
        if not snapshot["head_contexts"] and self._empty_label is None:
            return True
        return False

    def _update_next_labels(self, next_text, blocking_text):
        self.next_label.setText(next_text)
        self.blocking_label.setText(blocking_text)
        self.blocking_label.setVisible(bool(blocking_text))

    def _update_global_section(self, snapshot):
        section = self._sections.get("global")
        if section is None:
            return False
        rows = [self._make_task_row(row) for row in snapshot["global_rows"]]
        return self._replace_section_rows(section, rows)

    def _update_head_section(self, context):
        section = self._sections.get(f"head:{context['key']}")
        if section is None:
            return False
        button = section.get("button")
        if button is not None:
            button.setText(self._head_section_title(context))
            if context["is_active"] and not button.isChecked():
                button.setChecked(True)
        rows = [self._make_task_row(task) for task in context["tasks"]]
        return self._replace_section_rows(section, rows)

    def _update_head_progress_header(self, context):
        section = self._sections.get(f"head:{context['key']}")
        button = section.get("button") if isinstance(section, dict) else None
        if button is None:
            return False
        button.setText(self._head_section_title(context))
        return True

    def _ensure_active_section_expanded(self, snapshot):
        for context in snapshot["head_contexts"]:
            if not context["is_active"]:
                continue
            section = self._sections.get(f"head:{context['key']}")
            button = section.get("button") if isinstance(section, dict) else None
            if button is not None and not button.isChecked():
                button.setChecked(True)

    def _full_rebuild(self, snapshot):
        self._clear_layout(self.sections_layout)
        self._sections.clear()
        self._empty_label = None
        self.sections_layout.addStretch(1)

        self._update_next_labels(snapshot["next_text"], snapshot["blocking_text"])
        self._render_global_section(snapshot)
        if snapshot["head_contexts"]:
            for context in snapshot["head_contexts"]:
                self._render_head_section(context)
        else:
            self._render_empty_message()

    def _apply_snapshot(self, snapshot):
        if self._needs_full_rebuild(snapshot):
            self._full_rebuild(snapshot)
            self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
            self._last_render_signature = self._last_guide_snapshot_signatures
            return

        previous = self._last_guide_snapshot_signatures or {}
        if snapshot["next_signature"] != previous.get("next_signature"):
            self._update_next_labels(snapshot["next_text"], snapshot["blocking_text"])
        if snapshot["global_section_signature"] != previous.get("global_section_signature"):
            if not self._update_global_section(snapshot):
                self._full_rebuild(snapshot)
                self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                self._last_render_signature = self._last_guide_snapshot_signatures
                return

        old_head_sections = previous.get("head_section_signatures", {})
        old_head_progress = previous.get("head_progress_signatures", {})
        for context in snapshot["head_contexts"]:
            key = str(context["key"])
            section_signature = snapshot["head_section_signatures"][key]
            progress_signature = snapshot["head_progress_signatures"][key]
            if section_signature != old_head_sections.get(key):
                if not self._update_head_section(context):
                    self._full_rebuild(snapshot)
                    self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                    self._last_render_signature = self._last_guide_snapshot_signatures
                    return
            elif progress_signature != old_head_progress.get(key):
                if not self._update_head_progress_header(context):
                    self._full_rebuild(snapshot)
                    self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                    self._last_render_signature = self._last_guide_snapshot_signatures
                    return

        self._ensure_active_section_expanded(snapshot)
        self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
        self._last_render_signature = self._last_guide_snapshot_signatures

    def refresh(self, *_args):
        if self._refresh_timer.isActive():
            self._refresh_timer.stop()

        current_identity = self._experiment_identity()
        if self._last_experiment_identity is None:
            self._last_experiment_identity = current_identity
        elif current_identity != self._last_experiment_identity:
            self._last_experiment_identity = current_identity
            self._manual_section_states.clear()
            self._last_render_signature = None
            self._last_guide_snapshot_signatures = None

        snapshot = self._build_guide_snapshot(current_identity=current_identity)
        self._apply_snapshot(snapshot)
        self._last_calibration_summary_signature = self._calibration_summary_signature()

class ShortcutTableWidget(QGroupBox):
    """
    A widget to display all keyboard shortcuts in a table format.

    The table has two columns: one for the key sequence and one for the description.
    """
    def __init__(self, main_window, shortcut_manager):
        super().__init__("SHORTCUTS")
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.shortcut_manager = shortcut_manager

        self.init_ui()

    def init_ui(self):
        """Initialize the user interface."""
        layout = QVBoxLayout(self)

        # Create the table widget
        self.table = QTableWidget()
        self.table.setColumnCount(2)  # Two columns: Key Sequence, Description
        self.table.setHorizontalHeaderLabels(["Key Sequence", "Description"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)  # Stretch columns to fill the width
        self.table.verticalHeader().setVisible(False)  # Hide row numbers
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)  # Make cells read-only

        # Add shortcuts to the table
        self.load_shortcuts()

        # Add the table to the layout
        layout.addWidget(self.table)

    def load_shortcuts(self):
        """Load shortcuts from the manager into the table."""
        shortcuts = self.shortcut_manager.get_shortcuts()
        self.table.setRowCount(len(shortcuts))

        for row, (key_sequence, description) in enumerate(shortcuts):
            key_item = QTableWidgetItem(key_sequence)
            description_item = QTableWidgetItem(description)
            key_item.setTextAlignment(Qt.AlignCenter)
            description_item.setTextAlignment(Qt.AlignLeft)

            self.table.setItem(row, 0, key_item)
            self.table.setItem(row, 1, description_item)


class KeyboardShortcutsDialog(QDialog):
    """Modal dialog that shows the application's keyboard shortcuts."""

    def __init__(self, main_window, shortcut_manager):
        super().__init__(main_window)
        self.main_window = main_window
        self.shortcut_manager = shortcut_manager

        self.setWindowTitle("Keyboard Shortcuts")
        self.setModal(True)
        self.setWindowModality(Qt.ApplicationModal)
        self.resize(520, 600)

        layout = QVBoxLayout(self)
        self.shortcut_table = ShortcutTableWidget(main_window, shortcut_manager)
        layout.addWidget(self.shortcut_table)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.accept)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)
        
class CommandQueueWidget(QGroupBox):
    """
    A widget to display the command queue with a scrollable table.

    The table has two columns: one for the command number and one for the command signal.
    The row color changes based on the status of the command:
    - Added: Dark grey
    - Sent: Lighter grey
    - Executing: Red
    - Completed: Black
    """

    def __init__(self,main_window, machine):
        super().__init__("QUEUE")
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.machine = machine
        self.init_ui()

        # Connect the queue_updated signal to the update_commands method
        self.machine.command_queue.queue_updated.connect(self.update_commands)

    def init_ui(self):
        """Initialize the user interface."""
        self.setLayout(QVBoxLayout())

        # Create a table to display the commands
        self.table = QTableWidget()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["Command ID", "Command Signal"])
        self.table.horizontalHeader().setStretchLastSection(True)
        # Hide the vertical index column
        self.table.verticalHeader().setVisible(False)

        # Set the table to be read-only
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setSelectionMode(QTableWidget.NoSelection)

        # Add the table to the layout
        self.layout().addWidget(self.table)

        # Initial update to populate the table
        self.update_commands()

    def update_commands(self):
        """Update the table with the current commands in the queue."""
        self.table.setRowCount(0)  # Clear the table

        # Get the commands from both the active queue and the completed queue
        completed = list(self.machine.command_queue.completed)
        if len(completed) > 10:
            completed = completed[-10:]
        in_queue = list(self.machine.command_queue.queue)
        if len(in_queue) > 50:
            in_queue = in_queue[:50]
        all_commands = in_queue + completed
        
        # Sort commands by command number in descending order
        all_commands.sort(key=lambda cmd: cmd.get_number(), reverse=True)

        for command in all_commands:
            row_position = self.table.rowCount()
            self.table.insertRow(row_position)

            # Add the command number and signal to the table
            command_num_label = QTableWidgetItem(str(command.get_number()))
            command_num_label.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row_position, 0, command_num_label)
            self.table.setItem(row_position, 1, QTableWidgetItem(command.get_command()))

            # Set the row color based on the command status
            if command.status == "Added":
                self.set_row_color(row_position, self._queue_color("darker_gray", "dark_gray", default="#2c2c2c"))
            elif command.status == "Sent":
                self.set_row_color(row_position, self._queue_color("mid_gray", "light_gray", default="#6e6e6e"))
            elif command.status == "Accepted":
                self.set_row_color(row_position, self._queue_color("dark_gray", "mid_gray", default="#4d4d4d"))
            elif command.status == "Executing":
                self.set_row_color(row_position, self._queue_color("dark_red", default="#8a0303"))
            elif command.status == "Completed":
                self.set_row_color(row_position, self._queue_color("darker_gray", "dark_gray", default="#2c2c2c"))
            elif command.status == "Canceled":
                self.set_row_color(row_position, self._queue_color("mid_red", "dark_red", default="#8a0303"))

    def _queue_color(self, *names, default):
        for name in names:
            color = self.color_dict.get(name)
            if color:
                return color
        return default

    def set_row_color(self, row, color):
        """Set the background color for a row."""
        for column in range(self.table.columnCount()):
            self.table.item(row, column).setBackground(QtGui.QColor(color))
        

class _NoElideTableItemDelegate(QtWidgets.QStyledItemDelegate):
    """Render table cells without replacing visible text with ellipses."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.textElideMode = Qt.TextElideMode.ElideNone


class _BusyUiContext:
    """Show an indeterminate busy dialog while synchronous UI work runs."""

    def __init__(
        self,
        parent,
        message: str,
        *,
        widgets: Sequence[Any] | None = None,
        status_setter=None,
        failure_status_setter=None,
        failure_message: str | None = None,
        show_dialog: bool = True,
    ):
        self.parent = parent
        self.message = str(message or "Working...")
        self.widgets = [widget for widget in (widgets or []) if widget is not None]
        self.status_setter = status_setter
        self.failure_status_setter = failure_status_setter
        self.failure_message = failure_message
        self.show_dialog = bool(show_dialog)
        self._enabled_states: list[tuple[Any, bool]] = []
        self._dialog = None

    def __enter__(self):
        for widget in self.widgets:
            try:
                self._enabled_states.append((widget, bool(widget.isEnabled())))
                widget.setEnabled(False)
            except Exception:
                pass

        if callable(self.status_setter):
            self.status_setter(self.message)

        app = QApplication.instance()
        if app is not None:
            try:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            except Exception:
                pass

        if self.show_dialog:
            try:
                self._dialog = QtWidgets.QProgressDialog(self.message, "", 0, 0, self.parent)
                self._dialog.setWindowTitle("Please wait")
                self._dialog.setCancelButton(None)
                self._dialog.setWindowModality(Qt.WindowModality.WindowModal)
                self._dialog.setMinimumDuration(0)
                self._dialog.setAutoClose(False)
                self._dialog.setAutoReset(False)
                self._dialog.setRange(0, 0)
                self._dialog.show()
                self._dialog.raise_()
                self._dialog.activateWindow()
                self._dialog.repaint()
            except Exception:
                self._dialog = None

        if app is not None:
            try:
                QApplication.sendPostedEvents(None, QtCore.QEvent.Type.Paint)
                app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)
                app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if self._dialog is not None:
            try:
                self._dialog.close()
                self._dialog.deleteLater()
            except Exception:
                pass
            self._dialog = None

        try:
            QApplication.restoreOverrideCursor()
        except Exception:
            pass

        for widget, enabled in self._enabled_states:
            try:
                widget.setEnabled(enabled)
            except Exception:
                pass
        self._enabled_states.clear()

        if exc_type is not None and self.failure_message:
            setter = self.failure_status_setter or self.status_setter
            if callable(setter):
                setter(self.failure_message)

        app = QApplication.instance()
        if app is not None:
            try:
                app.processEvents()
            except Exception:
                pass
        return False


class _OptimizationProgress(QWidget):
    """Inline job feedback; never creates or activates a separate window."""

    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName("optimization_progress")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        self.label = QLabel("Ready.", self)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(False)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.label, 1)
        self.bar = QtWidgets.QProgressBar(self)
        self.bar.setRange(0, 1)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(180)
        self.bar.setFixedHeight(self.label.fontMetrics().lineSpacing())
        layout.addWidget(self.bar)
        self.cancel_button = QPushButton("Cancel calculation", self)
        self.cancel_button.setAutoDefault(False)
        layout.addWidget(self.cancel_button)
        owner._optimization_progress_layout.addWidget(self)
        self.setFixedHeight(self.sizeHint().height())
        self.reset()

    def set_status(self, text):
        self.label.setText(text.replace("\n", " · "))
        self.label.setToolTip(text)

    def reset(self):
        self.set_status("Changes pending." if getattr(self.parent(), "_design_optimization_dirty", False)
                        else "Ready.")
        self.stop_activity()
        self.cancel_button.setEnabled(False)

    def start(self):
        self.stop_activity()
        self.set_status("Updating…")
        self.cancel_button.setEnabled(True)

    def show_activity(self):
        if self.bar.maximum() != 0:
            self.bar.setRange(0, 0)
            self.label.setStyleSheet("color:#1e64b4;")

    def stop_activity(self):
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.label.setStyleSheet("")


class _DesignEditGuard(QtCore.QObject):
    """Commit on field changes and coalesce edits behind the single worker."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.pending = False
        self.editing_field = None
        app = QApplication.instance()
        app.focusChanged.connect(self._focus_changed)
        owner.installEventFilter(self)
        optimization_job_manager().settled.connect(self.resume)

    def _is_input(self, widget):
        if widget is None or not self.owner.isAncestorOf(widget):
            return False
        while widget is not self.owner:
            if (isinstance(widget, (QLineEdit, QtWidgets.QAbstractSpinBox, QComboBox))
                    or widget is self.owner.reagent_table):
                return True
            widget = widget.parentWidget()
        return False

    def editing(self):
        app = QApplication.instance()
        # Opening another dialog, a combo popup, or switching applications is
        # not a commitment of the current edit.
        return ((self.editing_field is not None and isValid(self.editing_field)
                 and self.editing_field.hasFocus())
                or app.activePopupWidget() is not None
                or app.activeModalWidget() not in (None, self.owner)
                or (self.owner.isVisible() and not self.owner.isActiveWindow()))

    def defer_if_editing(self):
        if self.editing():
            self.owner._auto_timer.stop()
            return True
        return False

    def note_edit(self):
        self.pending = True
        focus = QApplication.focusWidget()
        self.editing_field = focus if self._is_input(focus) and isinstance(
            focus, (QLineEdit, QtWidgets.QAbstractSpinBox)
        ) else None

    def consume(self):
        self.pending = False
        self.editing_field = None
        self.owner._auto_timer.stop()

    @QtCore.Slot()
    def resume(self):
        owner = self.owner
        if not isValid(owner):
            return
        manager = optimization_job_manager()
        if (self.pending and owner.isVisible() and owner._auto_update_enabled()
                and not owner._auto_update_suspended and not manager.busy
                and not manager._shutting_down):
            owner._schedule_auto_update(mark_dirty=False)

    @QtCore.Slot(QtWidgets.QWidget, QtWidgets.QWidget)
    def _focus_changed(self, _old, new):
        owner = self.owner
        if (not isValid(owner) or not owner.isVisible() or owner._auto_update_suspended
                or not owner._auto_update_enabled()):
            return
        if self.pending and not self.editing():
            self.editing_field = None
            if owner._design_optimization_dirty:
                owner._schedule_auto_update(mark_dirty=False)
            else:
                self.pending = False

    def eventFilter(self, watched, event):
        if watched is self.owner and event.type() == QtCore.QEvent.Type.Hide:
            # QDialog.reject() can hide without invoking closeEvent().
            self.consume()
        if (event.type() == QtCore.QEvent.Type.MouseButtonPress
                and watched is self.owner
                and self._is_input(QApplication.focusWidget())
                and not self._is_input(self.owner.childAt(event.position().toPoint()))):
            # Labels and empty background need not accept keyboard focus.
            # Clicking them still explicitly leaves the design inputs.
            self.owner.setFocus(Qt.MouseFocusReason)
        return False


class _AsyncOptimizationUi:
    """Nonblocking busy state shared by the editor and import wizard."""
    def __init__(self, owner, widgets, status, restore, completed, *, editable=False):
        self.owner = owner
        self.status = status
        self.restore = restore
        self.completed = completed
        self.close_after = None
        self.canceling = False
        self.finished = False
        self.editable = editable
        self.superseded = False
        self.started = time.monotonic()
        self.phase_text = "Updating…"
        inputs = owner.findChildren(QtWidgets.QWidget)
        editable_types = (QtWidgets.QAbstractButton, QtWidgets.QAbstractSpinBox,
                          QLineEdit, QComboBox, QTableWidget)
        if editable:
            # Keep text, numeric and selection inputs usable during automatic
            # work. Lifecycle/structural actions still wait for the worker.
            keep_enabled = [getattr(owner, name, None) for name in (
                "randomization_options_row", "subset_design_options_row", "auto_update_chk",
            )]
            controls = [w for w in widgets if w not in keep_enabled]
        else:
            controls = list(widgets) + [w for w in inputs if isinstance(w, editable_types)]
        progress = owner._optimization_progress
        controls = [w for w in controls if w is not None and w is not progress
                    and not progress.isAncestorOf(w)]
        close_button = getattr(owner, "cancel_btn", None)
        controls = list(dict.fromkeys(w for w in controls if w is not None and w is not close_button))
        control_set = set(controls)
        def covered_by_parent(widget):
            parent = widget.parentWidget()
            while parent is not None:
                if parent in control_set:
                    return True
                parent = parent.parentWidget()
            return False
        # Disabling a table already disables its cell editors. Changing every
        # child separately triggers redundant style/layout work on the Pi.
        self.states = [(w, w.isEnabled()) for w in controls if not covered_by_parent(w)]
        self.previous_suspend = getattr(owner, "_auto_update_suspended", False)
        owner._auto_update_suspended = self.previous_suspend or not editable
        owner._optimization_ui = self
        timer = getattr(owner, "_auto_timer", None)
        if timer is not None:
            timer.stop()
        for widget, _ in self.states:
            widget.setEnabled(False)
        self.progress = progress
        self.progress.cancel_button.clicked.connect(self.cancel)
        self.progress.start()
        self.timer = QTimer(owner)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def phase(self, text):
        if not self.canceling and not self.finished:
            self.phase_text = text

    def refresh(self):
        if self.finished or not isValid(self.progress):
            return
        if self.canceling:
            self.progress.stop_activity()
            self.progress.set_status("Canceling…")
            return
        text = self.phase_text
        elapsed = time.monotonic() - self.started
        # Fast updates remain quiet. This gates presentation only; the worker,
        # Cancel and action interlocks have all been active since submission.
        if elapsed < 0.5:
            return
        self.progress.show_activity()
        if elapsed >= 1.0:
            seconds = int(elapsed)
            detail = f"{seconds:,} {'second' if seconds == 1 else 'seconds'} elapsed"
            activity = optimization_job_manager().activity_snapshot(self.owner)
            if activity and activity[0] == self.phase_text:
                _, label, count, total = activity
                counts = f"{count:,}" if total is None else f"{count:,} of {total:,}"
                detail = f"{counts} {label} · {detail}"
            text += "\n" + detail
        self.progress.set_status(text)

    def cancel(self):
        self.superseded = False
        self.progress.cancel_button.setEnabled(False)
        edit_guard = getattr(self.owner, "_auto_edit_guard", None)
        if edit_guard is not None:
            edit_guard.consume()
        self._cancel()

    def supersede(self):
        if self.editable and not self.finished:
            self.superseded = True
            self._cancel()

    def _cancel(self):
        if self.finished or self.canceling:
            return
        self.canceling = True
        optimization_job_manager().cancel(self.owner)
        self.status("Canceling optimization…")
        self.progress.cancel_button.setEnabled(self.superseded)
        self.refresh()

    def close_when_finished(self, callback):
        self.close_after = callback
        self.cancel()

    def finish(self, outcome):
        self.finished = True
        self.timer.stop()
        self.timer.deleteLater()
        self.progress.stop_activity()
        self.progress.cancel_button.setEnabled(False)
        self.progress.set_status("Finishing display update…")
        manager = optimization_job_manager()
        manager.begin_publication()
        try:
            result = self.completed(outcome)
        except Exception as exc:
            result = (False, {"reason": str(exc), "status": "failed"})
            error_status = getattr(self.owner, "_set_status", None)
            if error_status is not None:
                error_status(str(exc), severity="error")
            else:
                self.status(str(exc))
        # Let Qt paint the completed table before enabling its child controls.
        # Combining both style/layout passes can exceed one UI frame on the Pi.
        QTimer.singleShot(1, lambda: self._restore_after_publication(result, manager))

    def _restore_after_publication(self, result, manager):
        try:
            if not isValid(self.owner):
                return
            self.progress.cancel_button.clicked.disconnect(self.cancel)
            self.progress.reset()
            for widget, enabled in self.states:
                if isValid(widget):
                    widget.setEnabled(enabled)
            self.owner._optimization_ui = None
            self.owner._auto_update_suspended = self.previous_suspend
            self.restore()
            if result is not None:
                self.owner.optimization_finished.emit(*result)
            if self.close_after:
                QTimer.singleShot(0, self.close_after)
        finally:
            manager.finish_publication()


def _submit_optimization_ui_job(owner, kind, options, widgets, status, restore, completed, guard):
    """The testable boundary between UI preparation and isolated computation."""
    manager = optimization_job_manager()
    if manager.busy:
        return False, {"pending": True}
    source_model = owner.model
    def session_identity():
        return (
            getattr(source_model, "experiment_file_path", None),
            getattr(source_model, "experiment_dir_path", None),
            id(getattr(source_model, "_execution_plan_snapshot", None)),
        )
    source_session = session_identity()
    if kind == "duplicate":
        # A copy computes from its serialized source, not the current editor.
        snapshot = {"legacy_mode": source_model.legacy_mode}
        fingerprint = source_model.optimization_inputs_fingerprint()
    else:
        snapshot = source_model.capture_optimization_inputs()
        fingerprint = input_fingerprint(snapshot)
    editor_revision = getattr(owner, "_editor_input_revision", 0)
    raw_signature = owner._optimization_input_signature() if kind == "design" else None
    request = OptimizationRequest(snapshot, kind=kind, options=copy.deepcopy(options))

    def publish(outcome):
        if ui.canceling:
            outcome = OptimizationOutcome(request.job_id, "superseded" if ui.superseded else "cancelled")
        if outcome.status == "succeeded":
            try:
                if owner.model is not source_model or session_identity() != source_session or not guard():
                    raise ValueError("The experiment is no longer available for this update.")
                current_fingerprint = (source_model.optimization_inputs_fingerprint() if kind == "duplicate"
                                       else input_fingerprint(source_model.capture_optimization_inputs()))
                if current_fingerprint != fingerprint:
                    raise ValueError("The experiment changed during optimization.")
                if kind == "design" and (
                    getattr(owner, "_editor_input_revision", 0) != editor_revision
                    or owner._optimization_input_signature() != raw_signature
                ):
                    raise ValueError("The editor inputs changed during optimization.")
                owner._installing_job_result = True
                if outcome.result.get("best"):
                    if kind in {"design", "load"}:
                        source_model.install_optimization_outputs(outcome.computed, fingerprint)
                    elif kind == "import_apply":
                        available, _ = owner._available_wells_for_selected_plate(
                            imported_well_ids=outcome.computed["_uploaded_well_ids"] or [],
                        )
                        if available is not None and len(outcome.computed["_reactions_df"]) > available:
                            raise ValueError("The imported design exceeds the available wells.")
                        source_model.install_import_application(outcome.computed, fingerprint)
            except Exception as exc:
                outcome = OptimizationOutcome(request.job_id, "failed", error=str(exc))
            finally:
                owner._installing_job_result = False
        return completed(outcome)

    ui = _AsyncOptimizationUi(owner, widgets, status, restore, publish,
                              editable=bool(kind == "design" and options.get("editable")))
    def slow_optimizer():
        if (kind == "design" and options.get("automatic")
                and owner.model is source_model and session_identity() == source_session
                and guard()
                and getattr(owner, "_editor_input_revision", 0) == editor_revision
                and owner._optimization_input_signature() == raw_signature
                and input_fingerprint(source_model.capture_optimization_inputs()) == fingerprint):
            owner._pause_slow_auto_update()
    try:
        accepted = manager.submit(owner, request, ui.finish, ui.phase, slow_optimizer)
    except Exception as exc:
        ui.finish(OptimizationOutcome(request.job_id, "failed", error=str(exc)))
        return False, {"reason": str(exc)}
    if not accepted:
        message = "Optimization is unavailable while another job or shutdown is active."
        ui.finish(OptimizationOutcome(request.job_id, "failed", error=message))
        return False, {"reason": message}
    return False, {"pending": True, "job_id": request.job_id}


class ExperimentImportWizard(QDialog):
    optimization_finished = Signal(bool, object)
    """Preflight uploaded reaction designs before applying them to the editor."""

    COMPOSITION_FIRST_REAGENT_COL = 3
    COMPOSITION_TRAILING_COLS = 3
    COMPOSITION_REAGENT_COL_WIDTH = 118
    COMPOSITION_HEADER_HEIGHT = 58
    COMPOSITION_ROW_HEIGHT = 46

    STOCK_COL_REAGENT = 0
    STOCK_COL_UNITS = 1
    STOCK_COL_MODE = 2
    STOCK_COL_DROPLET = 3
    STOCK_COL_MAX = 4
    STOCK_COL_IDEAL = 5
    STOCK_COL_DELTA = 6
    STOCK_COL_MIN = 7
    STOCK_COL_MAX_TARGET = 8
    STOCK_COL_SPAN = 9
    STOCK_COL_SMALLEST = 10
    STOCK_COL_WORST_VOL = 11
    STOCK_COL_STEP = 12
    STOCK_COL_STATUS = 13

    def __init__(
        self,
        model: ExperimentModel,
        parent=None,
        *,
        printed_volume_nL: float = 2000.0,
        printed_volume_tolerance_nL: float = 50.0,
        final_volume_nL: float = 2000.0,
        allow_two: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle("Import Experiment Design")
        self.setMinimumSize(1280, 760)

        self.model = model
        self.design_df: pd.DataFrame | None = None
        self.max_stock_df: pd.DataFrame | None = None
        self.design_path: str | None = None
        self.max_stock_path: str | None = None
        self.report: Dict[str, Any] | None = None
        self._manual_max_stock_by_reagent: Dict[str, float] = {}
        self._populating_tables = False
        self._report_dirty = False
        self._has_calculated_report = False
        self._pending_change_message = ""

        outer = QVBoxLayout(self)
        root = QHBoxLayout()
        outer.addLayout(root, 1)
        left = QVBoxLayout()
        right = QVBoxLayout()
        root.addLayout(left, stretch=1)
        root.addLayout(right, stretch=3)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.design_path_lbl = QLabel("No design CSV loaded")
        self.design_path_lbl.setWordWrap(True)
        self.max_stock_path_lbl = QLabel("No max stock CSV loaded")
        self.max_stock_path_lbl.setWordWrap(True)

        self.load_design_btn = QPushButton("Upload Target Concentrations CSV...")
        self.load_design_btn.clicked.connect(self._on_load_design_clicked)
        left.addWidget(self.load_design_btn)
        left.addWidget(self.design_path_lbl)

        self.load_stock_btn = QPushButton("Upload Max Stock Concentrations CSV...")
        self.load_stock_btn.clicked.connect(self._on_load_max_stock_clicked)
        left.addWidget(self.load_stock_btn)
        left.addWidget(self.max_stock_path_lbl)

        self.printed_volume_spin = QDoubleSpinBox()
        self.printed_volume_spin.setDecimals(1)
        self.printed_volume_spin.setRange(1.0, 1_000_000.0)
        self.printed_volume_spin.setSingleStep(50.0)
        self.printed_volume_spin.setValue(float(printed_volume_nL))
        self.printed_volume_spin.editingFinished.connect(
            lambda: self._mark_report_dirty("Printed volume changed.")
        )
        form.addRow(QLabel("Printed Volume (nL)"), self.printed_volume_spin)

        self.final_volume_spin = QDoubleSpinBox()
        self.final_volume_spin.setDecimals(1)
        self.final_volume_spin.setRange(1.0, 1_000_000.0)
        self.final_volume_spin.setSingleStep(50.0)
        self.final_volume_spin.setValue(float(final_volume_nL))
        self.final_volume_spin.editingFinished.connect(
            lambda: self._mark_report_dirty("Final reaction volume changed.")
        )
        form.addRow(QLabel("Final Reaction Volume (nL)"), self.final_volume_spin)

        self.printed_volume_tolerance_spin = QDoubleSpinBox()
        self.printed_volume_tolerance_spin.setDecimals(1)
        self.printed_volume_tolerance_spin.setRange(0.0, 1_000_000.0)
        self.printed_volume_tolerance_spin.setSingleStep(10.0)
        self.printed_volume_tolerance_spin.setValue(max(0.0, float(printed_volume_tolerance_nL)))
        self.printed_volume_tolerance_spin.editingFinished.connect(
            lambda: self._mark_report_dirty("Printed volume tolerance changed.")
        )
        form.addRow(QLabel("Printed Volume Tolerance (nL)"), self.printed_volume_tolerance_spin)

        self.allow_two_chk = QCheckBox()
        self.allow_two_chk.setChecked(bool(allow_two))
        self.allow_two_chk.stateChanged.connect(
            lambda _state: self._mark_report_dirty("Two-stock setting changed.")
        )
        form.addRow(QLabel("Allow Two Stock Solutions"), self.allow_two_chk)

        left.addLayout(form)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_lbl.setStyleSheet("color:#666; font-style: italic;")
        left.addWidget(self.status_lbl)
        self._optimization_progress_layout = outer
        left.addStretch(1)

        self.calculate_btn = QPushButton("Calculate Feasibility")
        self.calculate_btn.clicked.connect(self._recompute_report)
        left.addWidget(self.calculate_btn)

        buttons = QHBoxLayout()
        self.apply_btn = QPushButton("Apply to Experiment Editor")
        self.apply_btn.clicked.connect(self._on_apply_clicked)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.apply_btn)
        left.addLayout(buttons)
        self._optimization_progress = _OptimizationProgress(self)

        right.addWidget(QLabel("Imported Formulations"))
        self.composition_table = QTableWidget(0, 0, self)
        self.composition_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.composition_table.setWordWrap(True)
        self.composition_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.composition_table.setItemDelegate(_NoElideTableItemDelegate(self.composition_table))
        self.composition_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.composition_table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
        self.composition_table.horizontalHeader().setFixedHeight(self.COMPOSITION_HEADER_HEIGHT)
        self.composition_table.verticalHeader().setDefaultSectionSize(self.COMPOSITION_ROW_HEIGHT)
        right.addWidget(self.composition_table, stretch=3)

        right.addWidget(QLabel("Stock Concentration Constraints"))
        self.stock_table = QTableWidget(0, 14, self)
        self.stock_table.setHorizontalHeaderLabels([
            "Reagent", "Units", "Print Mode", "Ejection Vol (nL)",
            "Max Stock", "Ideal Stock", "Delta/drop", "Target Min",
            "Target Max", "Span", "Smallest Nonzero", "Worst Vol @ Max",
            "Smallest Step", "Status / Recommendation"
        ])
        self.stock_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.stock_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.stock_table.cellChanged.connect(self._on_stock_cell_changed)
        right.addWidget(self.stock_table, stretch=2)

        self._populate_composition_table(None)
        self._populate_stock_table(None)
        self.status_lbl.setText("Upload a target concentrations CSV to begin.")
        self._update_calculate_button_state()
        self._update_apply_enabled()

    @staticmethod
    def _fmt_value(value, digits: int = 4) -> str:
        if value is None:
            return ""
        try:
            number = float(value)
        except Exception:
            return str(value)
        if not math.isfinite(number):
            return ""
        if abs(number - round(number)) < 1e-9:
            return str(int(round(number)))
        return f"{number:.{digits}f}".rstrip("0").rstrip(".")

    @staticmethod
    def _fmt_whole_nl(value) -> str:
        if value is None:
            return ""
        try:
            number = float(value)
        except Exception:
            return str(value)
        if not math.isfinite(number):
            return ""
        return f"{number:.0f}"

    @staticmethod
    def _fmt_printing_mode(value) -> str:
        mode = normalize_printing_mode(value, fallback=PRINTING_MODE_DROPLET)
        return "Stream" if mode == PRINTING_MODE_STREAM else "Droplet"

    @staticmethod
    def _display_feasibility_status(value) -> str:
        return _user_facing_stock_solution_text(value)

    @staticmethod
    def _display_stock_solution_text(value) -> str:
        return _user_facing_stock_solution_text(value)

    @staticmethod
    def _wrap_header_label(value, max_line_chars: int = 14) -> str:
        text = str(value or "").strip()
        if len(text) <= max_line_chars:
            return text

        prefix = ""
        suffix = ""
        inner = text
        if inner.startswith("[") and inner.endswith("]") and len(inner) > 2:
            prefix = "["
            suffix = "]"
            inner = inner[1:-1].strip()

        normalized = inner.replace("_", " ").replace("-", " ").replace("/", " / ")
        words = [word for word in normalized.split() if word]
        if not words:
            words = [inner]

        lines = []
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if len(candidate) <= max_line_chars or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)

        split_lines = []
        for line in lines:
            if len(line) <= max_line_chars:
                split_lines.append(line)
            else:
                split_lines.extend(
                    line[idx:idx + max_line_chars]
                    for idx in range(0, len(line), max_line_chars)
                )

        if prefix and split_lines:
            split_lines[0] = f"{prefix}{split_lines[0]}"
            split_lines[-1] = f"{split_lines[-1]}{suffix}"
        return "\n".join(split_lines)

    @staticmethod
    def _short_path(path: str | None) -> str:
        if not path:
            return ""
        return os.path.basename(str(path)) or str(path)

    def _dirty_calculate_stylesheet(self) -> str:
        color = "#1b3a57"
        parent = self.parent()
        parent_colors = getattr(parent, "color_dict", {}) if parent is not None else {}
        if isinstance(parent_colors, Mapping):
            color = str(parent_colors.get("dark_blue") or color)
        return f"background-color: {color}; color: white;"

    def _report_has_errors(self) -> bool:
        return any(
            issue.get("severity") == "error"
            for issue in (self.report or {}).get("issues", [])
        )

    def _update_calculate_button_state(self):
        has_design = self.design_df is not None
        self.calculate_btn.setEnabled(has_design)
        if has_design and self._report_dirty:
            self.calculate_btn.setStyleSheet(self._dirty_calculate_stylesheet())
        else:
            self.calculate_btn.setStyleSheet("")

    def _update_apply_enabled(self):
        self.apply_btn.setEnabled(
            self.design_df is not None
            and self.report is not None
            and not self._report_dirty
            and not self._report_has_errors()
        )

    def _mark_report_dirty(self, reason: str = "Inputs changed."):
        if self.design_df is None:
            self._report_dirty = False
            self._pending_change_message = ""
            self.status_lbl.setText("Upload a target concentrations CSV to begin.")
            self._update_calculate_button_state()
            self._update_apply_enabled()
            return

        self._report_dirty = True
        self._pending_change_message = str(reason or "Inputs changed.")
        if self._has_calculated_report and self.report is not None:
            self.status_lbl.setText(
                f"Results are stale: {self._pending_change_message} "
                "Press Calculate Feasibility to update."
            )
        else:
            self.status_lbl.setText(
                f"{self._pending_change_message} Press Calculate Feasibility to analyze."
            )
        self._update_calculate_button_state()
        self._update_apply_enabled()

    def _mark_report_clean(self):
        self._report_dirty = False
        self._has_calculated_report = True
        self._pending_change_message = ""
        self._update_calculate_button_state()
        self._update_apply_enabled()

    def _busy_widgets(self) -> list[Any]:
        return [
            self.load_design_btn,
            self.load_stock_btn,
            self.printed_volume_spin,
            self.final_volume_spin,
            self.printed_volume_tolerance_spin,
            self.allow_two_chk,
            self.calculate_btn,
            self.apply_btn,
            self.cancel_btn,
            self.composition_table,
            self.stock_table,
        ]

    def _collect_volume_input_issues(self) -> list[dict]:
        issue = _printed_final_volume_issue(
            float(self.printed_volume_spin.value()),
            float(self.final_volume_spin.value()),
        )
        return [issue] if issue is not None else []

    def _apply_volume_input_issue_state(self, issues: Sequence[Mapping[str, Any]]):
        _apply_volume_issue_style(
            self.printed_volume_spin,
            self.final_volume_spin,
            issues,
        )

    def _reject_invalid_volume_inputs(self) -> bool:
        issues = self._collect_volume_input_issues()
        self._apply_volume_input_issue_state(issues)
        if not issues:
            return False

        message = str(issues[0].get("message") or "").strip()
        self._report_dirty = True
        self._pending_change_message = message
        self.status_lbl.setText(message)
        self._update_calculate_button_state()
        self._update_apply_enabled()
        return True

    def load_design_dataframe(self, df: "pd.DataFrame", *, source_path: str | None = None):
        self.design_df = df.copy()
        self.design_path = source_path
        self.design_path_lbl.setText(self._short_path(source_path) if source_path else "Design CSV loaded")
        self._manual_max_stock_by_reagent.clear()
        self._mark_report_dirty("Target concentrations CSV loaded.")

    def load_max_stock_dataframe(self, df: "pd.DataFrame", *, source_path: str | None = None):
        self.max_stock_df = df.copy()
        self.max_stock_path = source_path
        self.max_stock_path_lbl.setText(self._short_path(source_path) if source_path else "Max stock CSV loaded")
        self._mark_report_dirty("Max stock concentrations CSV loaded.")

    def _on_load_design_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select reaction design CSV",
            "",
            "CSV files (*.csv);;All files (*)"
        )
        if not path:
            return
        try:
            df = pd.read_csv(path)
        except Exception as e:
            QMessageBox.critical(self, "Error loading CSV", f"Could not read file:\n{e}")
            return
        if df.empty:
            QMessageBox.warning(self, "Empty file", "The selected CSV has no data.")
            return
        self.load_design_dataframe(df, source_path=path)

    def _on_load_max_stock_clicked(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select max stock concentrations CSV",
            "",
            "CSV files (*.csv);;All files (*)"
        )
        if not path:
            return
        try:
            df = pd.read_csv(path)
        except Exception as e:
            QMessageBox.critical(self, "Error loading CSV", f"Could not read file:\n{e}")
            return
        if df.empty:
            QMessageBox.warning(self, "Empty file", "The selected CSV has no data.")
            return
        self.load_max_stock_dataframe(df, source_path=path)

    def _recompute_report(self):
        if self.design_df is None:
            self.report = None
            self._populate_composition_table(None)
            self._populate_stock_table(None)
            self.status_lbl.setText("Upload a target concentrations CSV to begin.")
            self._report_dirty = False
            self._has_calculated_report = False
            self._update_calculate_button_state()
            self._update_apply_enabled()
            return

        if self._reject_invalid_volume_inputs():
            return

        manager = optimization_job_manager()
        if manager.busy:
            return
        options = self._feasibility_job_options()
        fingerprint = input_fingerprint(options)
        def finished(outcome):
            if (outcome.status != "succeeded"
                    or input_fingerprint(self._feasibility_job_options()) != fingerprint
                    or ExperimentDesignDialog._model_execution_is_read_only(self.model)):
                self._mark_report_dirty(outcome.error or "Calculation canceled or inputs changed. Previous report retained.")
                return False, outcome.result
            self.report = outcome.result
            self._populate_composition_table(self.report)
            self._populate_stock_table(self.report)
            self._update_status()
            self._mark_report_clean()
            return True, self.report

        self._mark_report_dirty("Calculating feasibility…")
        return _submit_optimization_ui_job(
            self, "import", options, self._busy_widgets(), self.status_lbl.setText,
            lambda: (self._update_calculate_button_state(), self._update_apply_enabled()), finished,
            lambda: not ExperimentDesignDialog._model_execution_is_read_only(self.model)
                    and not (isinstance(self.parent(), ExperimentDesignDialog)
                             and self.parent()._gripper_edit_lock_is_active()),
        )

    def _feasibility_job_options(self):
        return dict(
                df=self.design_df,
                max_stock_df=self.max_stock_df,
                max_stock_map=self._manual_max_stock_by_reagent,
                units_default="",
                droplet_nL_default=printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET),
                starting_conc_default=0.0,
                printed_volume_nL=float(self.printed_volume_spin.value()),
                printed_volume_tolerance_nL=float(self.printed_volume_tolerance_spin.value()),
                final_volume_nL=float(self.final_volume_spin.value()),
                allow_two=bool(self.allow_two_chk.isChecked()),
        )

    def reject(self):
        ui = getattr(self, "_optimization_ui", None)
        if ui is not None:
            ui.close_when_finished(self.reject)
            return
        super().reject()

    def closeEvent(self, event):
        ui = getattr(self, "_optimization_ui", None)
        if ui is not None:
            event.ignore()
            ui.close_when_finished(self.close)
            return
        super().closeEvent(event)

    def _status_brush(self, status: str) -> QtGui.QBrush | None:
        status = str(status or "")
        if status in {"Volume impossible", "Invalid value", "Stock plan impossible"}:
            return QtGui.QBrush(QtGui.QColor("#8b1e1e"))
        if status in {"Missing max stock", "Unit mismatch", "Resolution warning", "Near budget", "Invalid print mode"}:
            return QtGui.QBrush(QtGui.QColor("#7a5a00"))
        return None

    def _set_row_status_background(self, table: QTableWidget, row: int, status: str):
        brush = self._status_brush(status)
        if brush is None:
            return
        foreground = QtGui.QBrush(QtGui.QColor("#ffffff"))
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item is not None:
                item.setBackground(brush)
                item.setForeground(foreground)

    def _populate_composition_table(self, report: Dict[str, Any] | None):
        self._populating_tables = True
        try:
            self.composition_table.clear()
            if not report:
                self.composition_table.setRowCount(0)
                self.composition_table.setColumnCount(0)
                return

            specs = report.get("reagent_specs", [])
            headers = ["Formulation", "Wells", "Count"]
            headers.extend(self._wrap_header_label(spec.get("name", "")) for spec in specs)
            headers.extend(["Total @ Max (nL)", "Remaining (nL)", "Status"])

            rows = report.get("composition_rows", [])
            self.composition_table.setColumnCount(len(headers))
            self.composition_table.setHorizontalHeaderLabels(headers)
            self.composition_table.setRowCount(len(rows))

            for row_idx, row in enumerate(rows):
                values = [
                    row.get("label", ""),
                    ", ".join(row.get("wells", [])[:8]) + ("..." if len(row.get("wells", [])) > 8 else ""),
                    str(row.get("count", "")),
                ]
                for spec in specs:
                    name = spec.get("name")
                    target = row.get("targets", {}).get(name)
                    volume = row.get("reagent_volumes_nL", {}).get(name)
                    text = self._fmt_value(target)
                    if volume is None and target not in (None, 0, 0.0):
                        text = f"{text}\nmissing"
                    elif volume is not None:
                        text = f"{text}\n{self._fmt_value(volume)} nL"
                    values.append(text)
                values.extend([
                    self._fmt_whole_nl(row.get("total_required_volume_nL")),
                    self._fmt_whole_nl(row.get("remaining_printed_volume_nL")),
                    self._display_feasibility_status(row.get("status", "")),
                ])

                for col_idx, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.composition_table.setItem(row_idx, col_idx, item)
                self._set_row_status_background(self.composition_table, row_idx, row.get("status", ""))

            self._apply_composition_table_layout(len(specs))
        finally:
            self._populating_tables = False

    def _apply_composition_table_layout(self, reagent_count: int):
        # Reagent cells have a fixed two-line presentation. Measuring every
        # cell only to overwrite those widths stalls large imported designs.
        header = self.composition_table.horizontalHeader()
        header.setFixedHeight(self.COMPOSITION_HEADER_HEIGHT)

        first_reagent = self.COMPOSITION_FIRST_REAGENT_COL
        last_reagent = first_reagent + int(reagent_count)
        for col in range(first_reagent, last_reagent):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.composition_table.setColumnWidth(col, self.COMPOSITION_REAGENT_COL_WIDTH)

        trailing = [
            (0, 110),
            (1, 130),
            (2, 58),
            (last_reagent, 112),
            (last_reagent + 1, 112),
            (last_reagent + 2, 140),
        ]
        for col, width in trailing:
            if col < self.composition_table.columnCount():
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
                self.composition_table.setColumnWidth(col, width)

        self.composition_table.verticalHeader().setDefaultSectionSize(self.COMPOSITION_ROW_HEIGHT)

    def _populate_stock_table(self, report: Dict[str, Any] | None):
        self._populating_tables = True
        try:
            rows = list((report or {}).get("stock_rows", []))
            self.stock_table.setRowCount(len(rows))
            for row_idx, row in enumerate(rows):
                reagent_text = str(row.get("reagent", ""))
                if int(row.get("stock_leg_count", 1) or 1) > 1:
                    reagent_text = (
                        f"{reagent_text}\n{row.get('stock_leg_label', '')}"
                    )
                droplet_mappings = dict(row.get("droplets_per_target") or {})
                mapping_tooltip = ""
                if droplet_mappings:
                    units = str(row.get("units", "") or "")
                    mapping_lines = [
                        (
                            f"{self._fmt_value(target)} {units}: "
                            f"{int(drops)} droplet{'s' if int(drops) != 1 else ''}"
                        ).strip()
                        for target, drops in sorted(
                            droplet_mappings.items(), key=lambda item: float(item[0])
                        )
                    ]
                    mapping_tooltip = (
                        "Target mappings for this stock leg:\n"
                        + "\n".join(mapping_lines)
                    )
                values = [
                    reagent_text,
                    row.get("units", ""),
                    self._fmt_printing_mode(row.get("printing_mode")),
                    self._fmt_value(row.get("droplet_nL")),
                    self._fmt_value(row.get("max_stock_conc")),
                    self._fmt_value(row.get("ideal_stock_conc")),
                    self._fmt_value(row.get("delta_per_drop")),
                    self._fmt_value(row.get("target_min")),
                    self._fmt_value(row.get("target_max")),
                    self._fmt_value(row.get("target_span")),
                    self._fmt_value(row.get("smallest_nonzero_target")),
                    self._fmt_value(row.get("worst_max_stock_volume_nL")),
                    self._fmt_value(row.get("smallest_useful_target_step")),
                    (
                        f"{self._display_feasibility_status(row.get('status', ''))}: "
                        f"{self._display_stock_solution_text(row.get('recommendation', ''))}"
                    ),
                ]
                for col_idx, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if (
                        col_idx == self.STOCK_COL_MAX
                        and int(row.get("stock_leg_index", 0) or 0) == 0
                    ):
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                        item.setData(Qt.ItemDataRole.UserRole, row.get("reagent", ""))
                    else:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if mapping_tooltip:
                        item.setToolTip(mapping_tooltip)
                    self.stock_table.setItem(row_idx, col_idx, item)
                self._set_row_status_background(self.stock_table, row_idx, row.get("status", ""))
            self.stock_table.resizeColumnsToContents()
        finally:
            self._populating_tables = False

    def _on_stock_cell_changed(self, row: int, col: int):
        if self._populating_tables or col != self.STOCK_COL_MAX:
            return
        item = self.stock_table.item(row, col)
        if item is None:
            return
        reagent = item.data(Qt.ItemDataRole.UserRole)
        if not reagent and self.stock_table.item(row, self.STOCK_COL_REAGENT) is not None:
            reagent = self.stock_table.item(row, self.STOCK_COL_REAGENT).text()
        if not reagent:
            return
        text = (item.text() or "").strip()
        if not text:
            self._manual_max_stock_by_reagent.pop(str(reagent), None)
            self._mark_report_dirty("Max stock override cleared.")
            return
        try:
            value = float(text)
        except Exception:
            self._mark_report_dirty("Max stock override changed.")
            return
        if value > 0 and math.isfinite(value):
            self._manual_max_stock_by_reagent[str(reagent)] = value
            self._mark_report_dirty("Max stock override changed.")

    def _update_status(self):
        report = self.report or {}
        rows = report.get("composition_rows", [])
        stock_rows = report.get("stock_rows", [])
        reagent_count = len({
            str(row.get("reagent", ""))
            for row in stock_rows
            if str(row.get("reagent", ""))
        })
        status_counts = report.get("status_counts", {})
        parts = [
            f"{len(rows)} imported formulation(s)",
            f"{reagent_count} reagent(s)",
        ]
        if status_counts:
            parts.append(", ".join(f"{key}: {value}" for key, value in status_counts.items()))
        if report.get("unmatched_stock_rows"):
            parts.append(f"{len(report['unmatched_stock_rows'])} unmatched stock row(s)")
        issues = report.get("issues", [])
        if issues:
            primary = next((issue for issue in issues if issue.get("severity") == "error"), issues[0])
            parts.append(str(primary.get("message", "")))
            for issue in issues:
                if issue is not primary and issue.get("code") == "unsupported_ejection_volume_column":
                    parts.append(str(issue.get("message", "")))
        self.status_lbl.setText(". ".join(part for part in parts if part))

    def _on_apply_clicked(self):
        if self.design_df is None:
            return
        if self._reject_invalid_volume_inputs():
            return
        if self._report_dirty or self.report is None:
            self._mark_report_dirty("Calculate feasibility before applying.")
            return
        if self.apply_btn.isEnabled():
            self.accept()

    def get_apply_payload(self) -> Dict[str, Any]:
        report = self.report or {}
        return {
            "design_df": self.design_df.copy() if self.design_df is not None else None,
            "source_path": self.design_path,
            "max_stock_by_reagent": dict(report.get("max_stock_by_reagent", {})),
            "stock_settings_by_reagent": dict(report.get("stock_settings_by_reagent", {})),
            "printed_volume_nL": float(self.printed_volume_spin.value()),
            "printed_volume_tolerance_nL": float(self.printed_volume_tolerance_spin.value()),
            "final_volume_nL": float(self.final_volume_spin.value()),
            "allow_two": bool(self.allow_two_chk.isChecked()),
            "stock_allocation_input_fingerprint": report.get(
                "stock_allocation_input_fingerprint"
            ),
            "stock_allocation_reuse_payload": copy.deepcopy(
                report.get("stock_allocation_reuse_payload")
            ),
        }


class AdditionalConditionsDialog(QDialog):
    COL_LABEL = 0

    def __init__(
        self,
        column_specs: Sequence[Mapping[str, Any]],
        conditions: Sequence[AdditionalConditionSpec] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Additional Conditions")
        self.setMinimumSize(900, 480)
        self.column_specs = [self._normalize_column_spec(spec) for spec in (column_specs or [])]
        self._accepted_conditions: List[AdditionalConditionSpec] | None = None

        root = QHBoxLayout(self)

        controls = QVBoxLayout()
        root.addLayout(controls, stretch=0)

        self.add_btn = QPushButton("Add Condition")
        self.add_btn.clicked.connect(self._add_empty_row)
        controls.addWidget(self.add_btn)

        self.delete_btn = QPushButton("Delete Selected")
        self.delete_btn.clicked.connect(self._delete_selected_rows)
        controls.addWidget(self.delete_btn)

        self.clear_btn = QPushButton("Clear All")
        self.clear_btn.clicked.connect(self.table_clear)
        controls.addWidget(self.clear_btn)
        controls.addStretch(1)

        table_col_count = 2 + len(self.column_specs)
        self.table = QTableWidget(0, table_col_count, self)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalHeaderLabels(self._header_labels())
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        root.addWidget(self.table, stretch=1)

        right = QVBoxLayout()
        root.addLayout(right, stretch=0)
        right.addStretch(1)
        self.ok_btn = QPushButton("OK")
        self.ok_btn.clicked.connect(self.accept)
        right.addWidget(self.ok_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        right.addWidget(self.cancel_btn)

        for condition in conditions or []:
            self._add_condition_row(condition)
        self._resize_table()

    @staticmethod
    def _normalize_column_spec(spec: Mapping[str, Any]) -> Dict[str, Any]:
        key = spec.get("key")
        if isinstance(key, (list, tuple)) and len(key) >= 2:
            factor = str(key[0]).strip()
            option = key[1]
            option = None if option in (None, "") else str(option).strip()
            key = (factor, option)
        else:
            factor = str(spec.get("factor", "")).strip()
            option = spec.get("option")
            option = None if option in (None, "") else str(option).strip()
            key = (factor, option)
        label = str(spec.get("label") or AdditionalConditionsDialog._key_label(key)).strip()
        units = str(spec.get("units") or "").strip()
        return {
            "key": key,
            "label": label,
            "units": units,
            "missing": bool(spec.get("missing", False)),
        }

    @staticmethod
    def _key_label(key: Tuple[str, Optional[str]]) -> str:
        factor, option = key
        return str(factor) if option in (None, "") else f"{factor}/{option}"

    @staticmethod
    def _fmt_value(value: Any) -> str:
        try:
            number = float(value)
        except Exception:
            return str(value)
        if not math.isfinite(number):
            return ""
        if abs(number - round(number)) < 1e-12:
            return str(int(round(number)))
        return f"{number:.6g}"

    def _header_labels(self) -> List[str]:
        labels = ["Label"]
        for spec in self.column_specs:
            text = str(spec.get("label") or self._key_label(spec["key"]))
            units = str(spec.get("units") or "").strip()
            if units:
                text = f"{text} ({units})"
            labels.append(text)
        labels.append("Replicates")
        return labels

    def _target_col_for_spec_index(self, spec_index: int) -> int:
        return self.COL_LABEL + 1 + int(spec_index)

    def _replicates_col(self) -> int:
        return self.COL_LABEL + 1 + len(self.column_specs)

    def _resize_table(self):
        try:
            self.table.resizeColumnsToContents()
            self.table.resizeRowsToContents()
        except Exception:
            pass

    def _add_empty_row(self):
        self._add_condition_row(None)

    def _add_condition_row(self, condition: AdditionalConditionSpec | None):
        row = self.table.rowCount()
        self.table.insertRow(row)

        label = getattr(condition, "label", "") if condition is not None else ""
        self.table.setItem(row, self.COL_LABEL, QTableWidgetItem(str(label or "")))

        targets = dict(getattr(condition, "targets", {}) or {})
        for spec_index, spec in enumerate(self.column_specs):
            key = spec["key"]
            text = self._fmt_value(targets[key]) if key in targets else ""
            self.table.setItem(row, self._target_col_for_spec_index(spec_index), QTableWidgetItem(text))

        reps = QSpinBox()
        reps.setMinimum(1)
        reps.setMaximum(9999)
        try:
            reps.setValue(max(1, int(getattr(condition, "replicates", 1) or 1)))
        except Exception:
            reps.setValue(1)
        self.table.setCellWidget(row, self._replicates_col(), reps)
        self._resize_table()

    def table_clear(self):
        self.table.setRowCount(0)

    def _delete_selected_rows(self):
        rows = {
            index.row()
            for index in self.table.selectionModel().selectedRows()
        }
        if not rows and self.table.currentRow() >= 0:
            rows = {self.table.currentRow()}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)

    def _parse_target_cell(self, row: int, spec_index: int) -> Tuple[bool, float, str]:
        col = self._target_col_for_spec_index(spec_index)
        item = self.table.item(row, col)
        text = (item.text() if item is not None else "").strip()
        if not text:
            return True, 0.0, ""
        try:
            value = float(text)
        except Exception:
            return False, 0.0, "must be a number"
        if not math.isfinite(value):
            return False, 0.0, "must be finite"
        if value < 0.0:
            return False, 0.0, "must be nonnegative"
        return True, float(value), ""

    def _collect_conditions(self, *, show_errors: bool) -> Tuple[bool, List[AdditionalConditionSpec]]:
        conditions: List[AdditionalConditionSpec] = []
        for row in range(self.table.rowCount()):
            label_item = self.table.item(row, self.COL_LABEL)
            label = (label_item.text() if label_item is not None else "").strip()
            targets: Dict[Tuple[str, Optional[str]], float] = {}
            for spec_index, spec in enumerate(self.column_specs):
                ok, value, reason = self._parse_target_cell(row, spec_index)
                if not ok:
                    header = self.table.horizontalHeaderItem(self._target_col_for_spec_index(spec_index))
                    column_label = header.text() if header is not None else str(spec.get("label", "target"))
                    if show_errors:
                        QMessageBox.warning(
                            self,
                            "Invalid Additional Condition",
                            f"Row {row + 1}, {column_label}: target {reason}.",
                        )
                    return False, []
                targets[spec["key"]] = float(value)

            reps_widget = self.table.cellWidget(row, self._replicates_col())
            replicates = int(reps_widget.value()) if isinstance(reps_widget, QSpinBox) else 1
            conditions.append(
                AdditionalConditionSpec(
                    label=label,
                    targets=targets,
                    replicates=replicates,
                )
            )
        return True, conditions

    def get_conditions(self) -> List[AdditionalConditionSpec]:
        if self._accepted_conditions is not None:
            return [
                AdditionalConditionSpec(
                    label=condition.label,
                    targets=dict(condition.targets),
                    replicates=int(condition.replicates),
                )
                for condition in self._accepted_conditions
            ]
        ok, conditions = self._collect_conditions(show_errors=False)
        return conditions if ok else []

    def accept(self):
        ok, conditions = self._collect_conditions(show_errors=True)
        if not ok:
            return
        self._accepted_conditions = conditions
        super().accept()


class ReactionPreviewDialog(QDialog):
    def __init__(self, preview_df: pd.DataFrame, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reaction Preview")
        self.setMinimumSize(980, 560)
        self.preview_df = preview_df.copy() if preview_df is not None else pd.DataFrame()

        root = QVBoxLayout(self)
        self.status_lbl = QLabel(self._status_text())
        self.status_lbl.setWordWrap(True)
        root.addWidget(self.status_lbl)

        self.table = QTableWidget(len(self.preview_df.index), len(self.preview_df.columns), self)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setHorizontalHeaderLabels([str(col) for col in self.preview_df.columns])
        self._populate_table()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        root.addWidget(self.table, stretch=1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        root.addLayout(buttons)

    @staticmethod
    def _format_cell_value(value: Any) -> str:
        if value is None:
            return ""
        try:
            if pd.isna(value):
                return ""
        except Exception:
            pass
        if isinstance(value, float):
            if not math.isfinite(value):
                return ""
            if abs(value - round(value)) < 1e-12:
                return str(int(round(value)))
            return f"{value:.6g}"
        return str(value)

    def _status_text(self) -> str:
        if self.preview_df is None or self.preview_df.empty:
            return (
                "Total rows: 0 | Base rows: 0 | Additional-condition rows: 0 | "
                "Additional reactions after replicates: 0"
            )
        source = self.preview_df.get("design_source", pd.Series([], dtype=object))
        base_rows = int((source == "base").sum())
        unique_rows = int((source == "additional_condition").sum())
        return (
            f"Total rows: {len(self.preview_df.index)} | "
            f"Base rows: {base_rows} | "
            f"Additional-condition rows: {unique_rows} | "
            f"Additional reactions after replicates: {unique_rows}"
        )

    def _populate_table(self):
        for row_idx, (_index, row) in enumerate(self.preview_df.iterrows()):
            for col_idx, column_name in enumerate(self.preview_df.columns):
                item = QTableWidgetItem(self._format_cell_value(row.get(column_name, "")))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row_idx, col_idx, item)
        try:
            self.table.resizeColumnsToContents()
        except Exception:
            pass


class WellSelectionGridWidget(QWidget):
    """Painted plate grid for selecting automatic-assignment wells."""

    selection_changed = Signal()

    def __init__(
        self,
        rows: int,
        columns: int,
        selected_wells: Sequence[str] | None = None,
        disabled_wells: Sequence[str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.rows = max(0, int(rows or 0))
        self.columns = max(0, int(columns or 0))
        self._cell_size = 26
        self._header_w = 42
        self._header_h = 28
        self._selected: set[str] = set()
        self._disabled: set[str] = set()
        self._drag_anchor: str | None = None
        self._drag_current: str | None = None
        self._drag_button = None
        self._drag_selecting: bool | None = None
        self.setMouseTracking(True)
        self.set_selected_wells(selected_wells or [], emit=False)
        self.set_disabled_wells(disabled_wells or [])

    def sizeHint(self):
        return QtCore.QSize(
            self._header_w + self.columns * self._cell_size + 8,
            self._header_h + self.rows * self._cell_size + 8,
        )

    def minimumSizeHint(self):
        return self.sizeHint()

    def _all_well_ids(self) -> list[str]:
        return [
            f"{Well.index_to_row_label(row)}{col + 1}"
            for row in range(self.rows)
            for col in range(self.columns)
        ]

    def _normalize_ids(self, well_ids: Sequence[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in well_ids or []:
            try:
                row_label, col_1 = Well.parse_well_id(str(raw).strip().upper())
                row_idx = Well.row_label_to_index(row_label)
                col_idx = int(col_1) - 1
            except Exception:
                continue
            if not (0 <= row_idx < self.rows and 0 <= col_idx < self.columns):
                continue
            well_id = f"{row_label}{int(col_1)}"
            if well_id not in seen:
                seen.add(well_id)
                normalized.append(well_id)
        return normalized

    def set_disabled_wells(self, well_ids: Sequence[str]):
        self._disabled = set(self._normalize_ids(well_ids or []))
        before = set(self._selected)
        self._selected.difference_update(self._disabled)
        self.updateGeometry()
        self.update()
        if self._selected != before:
            self.selection_changed.emit()

    def set_selected_wells(self, well_ids: Sequence[str], *, emit: bool = True):
        normalized = self._normalize_ids(well_ids or [])
        before = set(self._selected)
        self._selected = {well_id for well_id in normalized if well_id not in self._disabled}
        self.update()
        if emit and self._selected != before:
            self.selection_changed.emit()

    def selected_well_ids(self) -> list[str]:
        selected = set(self._selected)
        return [well_id for well_id in self._all_well_ids() if well_id in selected]

    def select_all(self):
        self.set_selected_wells(
            [well_id for well_id in self._all_well_ids() if well_id not in self._disabled]
        )

    def clear_selection(self):
        self.set_selected_wells([])

    def _rect_well_ids(self, start_well: str, end_well: str, *, include_disabled: bool = False) -> list[str]:
        try:
            start_row_label, start_col_1 = Well.parse_well_id(str(start_well).strip().upper())
            end_row_label, end_col_1 = Well.parse_well_id(str(end_well).strip().upper())
            start_row = Well.row_label_to_index(start_row_label)
            end_row = Well.row_label_to_index(end_row_label)
            start_col = int(start_col_1) - 1
            end_col = int(end_col_1) - 1
        except Exception:
            return []

        row_a, row_b = sorted((start_row, end_row))
        col_a, col_b = sorted((start_col, end_col))
        wells: list[str] = []
        for row in range(max(0, row_a), min(self.rows - 1, row_b) + 1):
            for col in range(max(0, col_a), min(self.columns - 1, col_b) + 1):
                well_id = f"{Well.index_to_row_label(row)}{col + 1}"
                if not include_disabled and well_id in self._disabled:
                    continue
                wells.append(well_id)
        return wells

    def drag_preview_well_ids(self) -> list[str]:
        if self._drag_anchor is None or self._drag_current is None:
            return []
        return self._rect_well_ids(self._drag_anchor, self._drag_current)

    def apply_rect_selection(self, start_well: str, end_well: str, selected: bool = True):
        before = set(self._selected)
        for well_id in self._rect_well_ids(start_well, end_well):
            if selected:
                self._selected.add(well_id)
            else:
                self._selected.discard(well_id)
        self.update()
        if self._selected != before:
            self.selection_changed.emit()

    def _cell_rect(self, row: int, col: int):
        return QtCore.QRect(
            self._header_w + col * self._cell_size,
            self._header_h + row * self._cell_size,
            self._cell_size - 3,
            self._cell_size - 3,
        )

    def _well_id_at(self, pos) -> str | None:
        point = pos.toPoint() if hasattr(pos, "toPoint") else pos
        x = int(point.x()) - self._header_w
        y = int(point.y()) - self._header_h
        if x < 0 or y < 0:
            return None
        col = x // self._cell_size
        row = y // self._cell_size
        if not (0 <= row < self.rows and 0 <= col < self.columns):
            return None
        return f"{Well.index_to_row_label(row)}{col + 1}"

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        painter.setFont(self.font())

        header_pen = QPen(QColor("#555555"))
        painter.setPen(header_pen)
        for col in range(self.columns):
            rect = QtCore.QRect(
                self._header_w + col * self._cell_size,
                0,
                self._cell_size - 3,
                self._header_h - 2,
            )
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(col + 1))
        for row in range(self.rows):
            rect = QtCore.QRect(0, self._header_h + row * self._cell_size, self._header_w - 4, self._cell_size - 3)
            painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, Well.index_to_row_label(row))

        border = QPen(QColor("#8a8f98"))
        selected_border = QPen(QColor("#245f9f"))
        disabled_pen = QPen(QColor("#b8bcc2"))
        preview_ids = set(self.drag_preview_well_ids())
        selecting_preview = self._drag_selecting is True
        clearing_preview = self._drag_selecting is False
        select_preview_pen = QPen(QColor("#1f6fb2"), 2)
        clear_preview_pen = QPen(QColor("#b23a3a"), 2)
        for row in range(self.rows):
            for col in range(self.columns):
                well_id = f"{Well.index_to_row_label(row)}{col + 1}"
                rect = self._cell_rect(row, col)
                if well_id in self._disabled:
                    painter.setPen(disabled_pen)
                    painter.setBrush(QBrush(QColor("#eceff3")))
                elif well_id in preview_ids and selecting_preview:
                    painter.setPen(select_preview_pen)
                    painter.setBrush(QBrush(QColor("#b9dcf7")))
                elif well_id in preview_ids and clearing_preview:
                    painter.setPen(clear_preview_pen)
                    painter.setBrush(QBrush(QColor("#f6c7c7")))
                elif well_id in self._selected:
                    painter.setPen(selected_border)
                    painter.setBrush(QBrush(QColor("#6fa8dc")))
                else:
                    painter.setPen(border)
                    painter.setBrush(QBrush(QColor("#ffffff")))
                painter.drawEllipse(rect)

    def mousePressEvent(self, event):
        well_id = self._well_id_at(event.position())
        if (
            event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton)
            or well_id is None
            or well_id in self._disabled
        ):
            return super().mousePressEvent(event)
        self._drag_button = event.button()
        self._drag_anchor = well_id
        self._drag_current = well_id
        self._drag_selecting = event.button() == Qt.MouseButton.LeftButton and well_id not in self._selected
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_anchor is None:
            return super().mouseMoveEvent(event)
        well_id = self._well_id_at(event.position())
        if well_id is not None and well_id != self._drag_current:
            self._drag_current = well_id
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_anchor is None:
            return super().mouseReleaseEvent(event)
        well_id = self._well_id_at(event.position()) or self._drag_current or self._drag_anchor
        anchor = self._drag_anchor
        selected = self._drag_selecting
        self._drag_anchor = None
        self._drag_current = None
        self._drag_button = None
        self._drag_selecting = None
        self.update()

        if selected is not None:
            self.apply_rect_selection(anchor, well_id, selected=selected)
        event.accept()


class WellSelectionDialog(QDialog):
    def __init__(
        self,
        plate_name: str,
        rows: int,
        columns: int,
        selected_wells: Sequence[str] | None = None,
        disabled_wells: Sequence[str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Select Reaction Wells")
        self.grid = WellSelectionGridWidget(
            rows,
            columns,
            selected_wells=selected_wells or [],
            disabled_wells=disabled_wells or [],
            parent=self,
        )

        root = QVBoxLayout(self)
        title = QLabel(f"Plate: {plate_name}")
        title.setStyleSheet("font-weight:600;")
        root.addWidget(title)

        self.summary_lbl = QLabel("")
        root.addWidget(self.summary_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setWidget(self.grid)
        scroll.setMinimumSize(min(760, self.grid.sizeHint().width() + 24), min(520, self.grid.sizeHint().height() + 24))
        root.addWidget(scroll, stretch=1)

        buttons = QHBoxLayout()
        self.all_btn = QPushButton("All")
        self.clear_btn = QPushButton("Clear")
        buttons.addWidget(self.all_btn)
        buttons.addWidget(self.clear_btn)
        buttons.addStretch(1)
        self.ok_btn = QPushButton("OK")
        self.cancel_btn = QPushButton("Cancel")
        buttons.addWidget(self.ok_btn)
        buttons.addWidget(self.cancel_btn)
        root.addLayout(buttons)

        self.all_btn.clicked.connect(self.grid.select_all)
        self.clear_btn.clicked.connect(self.grid.clear_selection)
        self.ok_btn.clicked.connect(self.accept)
        self.cancel_btn.clicked.connect(self.reject)
        self.grid.selection_changed.connect(self._update_summary)
        self._update_summary()

    def _update_summary(self):
        count = len(self.grid.selected_well_ids())
        self.summary_lbl.setText(f"Selected wells: {count}")
        self.ok_btn.setEnabled(count > 0)

    def selected_well_ids(self) -> list[str]:
        return self.grid.selected_well_ids()


class ExperimentDesignDialog(QDialog):
    optimization_finished = Signal(bool, object)
    """
    UI for composing reagents (additives and choice groups), optimizing stock solutions,
    and generating the design using ExperimentModelV2.
    """

    GROUP_ADDITIVE = "Additive"
    GROUP_NEW = "New choice group…"

    COL_STOCK_LABEL  = 0
    COL_REAGENT      = 1
    COL_GROUP        = 2
    COL_HEAD_TYPE    = 3
    COL_MODE         = 4
    COL_STARTING     = 5
    COL_TARGETS      = 6
    COL_UNITS        = 7
    COL_SET_STOCK    = 8
    COL_MAX_STOCK    = 9
    COL_DROPLET      = 10
    COL_PRIOR        = 11
    COL_ACTIONS      = 12
    # Compatibility alias for existing integrations/tests that still refer to
    # the former single-purpose Delete row.
    COL_DELETE       = COL_ACTIONS

    REAGENT_COLUMN_DEFAULT_WIDTH = 230
    REAGENT_COLUMN_MINIMUM_WIDTH = 170
    REAGENT_COLUMN_COMPACT_AFTER = 3

    STATUS_SEVERITIES = {"info", "success", "warning", "error"}
    LEGACY_RESOLUTION_POLICY_INFORMATION = (
        "This design predates target-resolution optimization. Historical "
        "concentration-first stock allocation is retained. Clear \u2018Allow avoidable "
        "target-level grouping\u2019 to use resolution-first optimization."
    )

    PROGRESS_POLICY_RESUME = "resume"
    PROGRESS_POLICY_RESET = "reset"

    ACTION_FINALIZE_DESIGN = "Finalize Experiment"
    ACTION_LOAD_EXECUTION = "Load Experiment"
    ACTION_VIEW_COMPLETED_EXECUTION = "View Completed Experiment"
    ACTION_VIEW_OLDER_EXPERIMENT = "View Older Experiment"
    ACTION_EXECUTION_LOADED = "Experiment Loaded"
    ACTION_EXECUTION_LOCKED = "Experiment Locked"

    ACTIVE_EXECUTION_BANNER = (
        "This experiment has started. Its settings are locked and read-only. Select "
        "Create Editable Copy to make changes. Printer-head calibration can still "
        "update the printing mode and measured ejection volume for a reagent that "
        "has not yet been dispensed."
    )
    GRIPPER_LOCK_STATUS = (
        "Design is view-only while a printer head is loaded in the gripper."
    )
    GRIPPER_LOCK_BANNER = (
        "Experiment design is locked while a printer head is loaded in the gripper. "
        "Return the printer head to its rack slot to edit the experiment."
    )
    GRIPPER_COPY_BLOCKED_GUIDANCE = (
        "Return the loaded printer head to its rack slot before selecting Create "
        "Editable Copy."
    )

    def __init__(self, model: ExperimentModel, main_window):
        super().__init__()
        self.main_window = main_window
        self.color_dict = getattr(
            self.main_window, "color_dict",
            {"dark_red": "#8a0303","blue": "#1e64b4","dark_blue": "#1b3a57", "light_blue": "#3b82f6"}
        )
                
        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True

        self.default_droplet_volume_nL = printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET)

        self.setWindowTitle("Experiment Design (v2)")
        # Leave room for the desktop panel and window decorations. Shorter
        # displays scroll the settings rather than compressing their controls.
        available_height = self.screen().availableGeometry().height() - 60
        self.setMinimumSize(1560, min(720, available_height))
        self.resize(1760, min(1000, available_height))

        self.model: ExperimentModel = model
        self.runtime_model = getattr(self.main_window, "model", None)
        self.choice_groups: Set[str] = set(
            f.name for f in getattr(self.model, "factors", []) if getattr(f, "kind", "") == "choice"
        )

        # Uploaded design UI state
        self._uploaded_design_active: bool = bool(self.model.has_uploaded_design())
        self._uploaded_design_path: str | None = getattr(self.model, "_uploaded_design_source", None)
        self._apply_requested: bool = False
        self._editing_locked_by_gripper: bool = False
        self._progress_protected: bool = False
        self._preserve_progress_on_finish: bool = False
        self._progress_reset_confirmed: bool = False
        self._progress_lock_status_message: str = ""
        self._gripper_lock_connection = None
        self._auto_update_suspended: bool = False
        self._design_optimization_dirty: bool = True
        self._stock_allocation_dirty: bool = True
        self._reaction_layout_dirty: bool = True
        self._stock_amounts_dirty: bool = True
        self._stock_table_refresh_scheduled: bool = False
        self._last_optimization_result: dict | None = None
        self._status_severity: str = "info"
        self._status_tip_text: str = ""
        self._stock_table_stale_active: bool = False
        self._draft_dirty: bool = bool(getattr(self.model, "unsaved_changes", False))
        self._allow_close_without_prompt: bool = False
        self._unsaved_prompt_active: bool = False


        # Debounced auto-update timer (4)
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(350)  # ms
        self._auto_timer.timeout.connect(self._recompute_silent)

        # -------------------------
        # Root layout: lifecycle banner over LEFT (organized controls) | RIGHT (wide tables)
        # -------------------------
        outer_root = QVBoxLayout(self)
        self._optimization_progress_layout = outer_root
        self.lifecycle_banner = QLabel("")
        self.lifecycle_banner.setObjectName("experiment_lifecycle_banner")
        self.lifecycle_banner.setWordWrap(True)
        self.lifecycle_banner.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lifecycle_banner.setStyleSheet(
            "QLabel {"
            " background-color:#fff4ce;"
            " border:1px solid #c58a00;"
            " border-radius:4px;"
            " color:#4d3900;"
            " font-weight:600;"
            " padding:10px;"
            "}"
        )
        self.lifecycle_banner.hide()
        outer_root.addWidget(self.lifecycle_banner)

        self.root = QHBoxLayout()
        outer_root.addLayout(self.root, stretch=1)

        left_panel = QWidget(self)
        left_panel.setMinimumWidth(390)
        left_panel.setMaximumWidth(430)
        self.controls_panel = left_panel
        left = QVBoxLayout(left_panel)
        left.setContentsMargins(0, 0, 8, 0)
        self.root.addWidget(left_panel, stretch=0)

        right = QVBoxLayout()
        self.root.addLayout(right, stretch=1)

        # ---------- Reagents table (top-right) ----------
        self.reagent_name_table = None
        self._reagent_field_labels = [
            "Stock / Label",
            "Reagent",
            "Group",
            "Head Type",
            "Mode",
            "Starting",
            "Targets",
            "Units",
            "Fixed Stock Conc",
            "Max Stock Conc",
            "Ejection Vol (nL)",
            "Prior",
            "Actions",
        ]
        self.reagent_table = QTableWidget(self.COL_DELETE + 1, 0, self)
        self.reagent_table.setVerticalHeaderLabels(self._reagent_field_labels)
        self.reagent_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.reagent_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.reagent_table.horizontalHeader().setMinimumSectionSize(self.REAGENT_COLUMN_MINIMUM_WIDTH)
        # Size explicitly after edits; automatic content sizing repeats during
        # every child-widget style/polish event when a large import is shown.
        self.reagent_table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.reagent_table.verticalHeader().setMinimumSectionSize(28)
        self.reagent_table.verticalHeader().setMinimumWidth(155)
        self.reagent_table.verticalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.reagent_table.verticalHeader().setStyleSheet(
            "QHeaderView::section { padding-left: 10px; padding-right: 8px; }"
        )
        self.reagent_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        right.addWidget(self.reagent_table, stretch=1)

        # ---------- Stock table (bottom-right) ----------
        self.stock_information_region = QWidget(self)
        self._stock_information_layout = QHBoxLayout(self.stock_information_region)
        self._stock_information_layout.setContentsMargins(0, 0, 0, 0)

        # Add "Max / Rxn (nL)" column
        self.stock_table_status_lbl = QLabel("", self.stock_information_region)
        self.stock_table_status_lbl.setWordWrap(True)
        self.stock_table_status_lbl.setVisible(False)

        self.stock_table = QTableWidget(0, 9, self.stock_information_region)
        self.stock_table.setMinimumWidth(700)
        self.stock_table.setHorizontalHeaderLabels([
            "Factor/Group", "Option", "Stock Conc", "Δ per drop",
            "Units", "Ejection Vol (nL)", "Max / Rxn (nL)", "Total Drops", "Total Vol (µL)"
        ])
        self.stock_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.stock_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stock_table.setToolTip(
            "Calculated stock solutions. Edit the reagent settings above, then update "
            "the design."
        )
        self.stock_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.stock_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        # ---------- Organized controls (left) ----------
        self.controls_scroll = QScrollArea(left_panel)
        self.controls_scroll.setWidgetResizable(True)
        self.controls_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.controls_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.controls_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        controls_content = QWidget(self.controls_scroll)
        controls_col = QVBoxLayout(controls_content)
        controls_col.setContentsMargins(0, 0, 4, 0)
        controls_col.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize)
        self.controls_scroll.setWidget(controls_content)
        left.addWidget(self.controls_scroll, stretch=1)

        experiment_group = QGroupBox("Experiment")
        experiment_form = QFormLayout(experiment_group)
        experiment_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        reaction_group = QGroupBox("Reaction Setup")
        reaction_form = QFormLayout(reaction_group)
        reaction_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        options_group = QGroupBox("Design Options")
        options_form = QFormLayout(options_group)
        options_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Experiment name
        self.exp_name_edit = QLineEdit(self.model.metadata.get("name", "Untitled"))
        experiment_form.addRow(QLabel("Experiment Name"), self.exp_name_edit)

        # Replicates
        self.rep_spin = QSpinBox()
        self.rep_spin.setMinimum(1); self.rep_spin.setMaximum(9999)
        self.rep_spin.setValue(int(self.model.metadata.get("replicates", 1)))
        reaction_form.addRow(QLabel("Replicates"), self.rep_spin)

        # Printed volume (nL)
        self.v_spin = QDoubleSpinBox()
        self.v_spin.setDecimals(1)
        self.v_spin.setRange(1.0, 1_000_000.0)
        self.v_spin.setValue(float(self.model.metadata.get("target_reaction_volume_nL", 2000.0)))
        self.v_spin.setSingleStep(50.0)
        reaction_form.addRow(QLabel("Printed Volume (nL)"), self.v_spin)
        
        self.final_v_spin = QDoubleSpinBox()
        self.final_v_spin.setDecimals(1)
        self.final_v_spin.setRange(1.0, 1_000_000.0)
        # default to metadata value or fall back to target if absent
        self.final_v_spin.setValue(float(self.model.metadata.get(
            "final_reaction_volume_nL",
            self.model.metadata.get("target_reaction_volume_nL", 2000.0)
        )))
        self.final_v_spin.setSingleStep(50.0)
        reaction_form.addRow(QLabel("Final Reaction Volume (nL)"), self.final_v_spin)

        self.volume_tolerance_spin = QDoubleSpinBox()
        self.volume_tolerance_spin.setDecimals(1)
        self.volume_tolerance_spin.setRange(0.0, 1_000_000.0)
        self.volume_tolerance_spin.setSingleStep(10.0)
        self.volume_tolerance_spin.setValue(float(self.model.metadata.get("printed_volume_tolerance_nL", 50.0)))
        self.volume_tolerance_spin.setToolTip(
            "Allows small droplet-rounding overages above the requested printed volume. "
            "It does not change the requested volume; accepted overages are reported "
            "as warnings."
        )

        self.allow_two_chk = QCheckBox()
        self.allow_two_chk.setChecked(bool(self.model.metadata.get("allow_two_stock_solutions", False)))
        self.allow_two_chk.setToolTip("Enable two-stock fallback when a single stock cannot satisfy the targets under the current bounds.")
        options_form.addRow(QLabel("Allow Two Stock Solutions"), self.allow_two_chk)

        # Fill reagent name
        self.fill_name_edit = QLineEdit(self.model.metadata.get("fill_reagent_name", "Water"))
        reaction_form.addRow(QLabel("Fill Reagent Name"), self.fill_name_edit)

        fill_dv_value = float(self.model.metadata.get("fill_droplet_volume_nL", self.default_droplet_volume_nL))
        fill_mode_value = normalize_printing_mode(
            self.model.metadata.get("fill_printing_mode"),
            fallback=infer_printing_mode_from_volume(fill_dv_value, fallback=PRINTING_MODE_DROPLET),
        )

        self.fill_mode_combo = self._build_printing_mode_selector(fill_mode_value)
        reaction_form.addRow(QLabel("Fill Mode"), self.fill_mode_combo)

        # Fill ejection volume
        self.fill_dv_spin = QDoubleSpinBox()
        self.fill_dv_spin.setDecimals(1)
        self.fill_dv_spin.setSingleStep(1.0)
        self._configure_ejection_volume_spinbox(
            self.fill_dv_spin,
            fill_mode_value,
            preferred_value=fill_dv_value,
        )
        reaction_form.addRow(QLabel("Fill Ejection Vol (nL)"), self.fill_dv_spin)

        # Randomize well assignments + seed
        self.randomization_options_row = QWidget(options_group)
        randomization_options_layout = QHBoxLayout(self.randomization_options_row)
        randomization_options_layout.setContentsMargins(0, 0, 0, 0)
        randomization_options_layout.setSpacing(8)
        self.randomize_chk = QCheckBox("Randomize well assignments")
        self.randomize_chk.setChecked(bool(self.model.metadata.get("randomize_assignments", False)))
        self.randomize_chk.setToolTip(
            "Randomize reaction assignments among the selected reaction wells."
        )
        randomization_options_layout.addWidget(self.randomize_chk)
        randomization_options_layout.addStretch(1)

        self.random_seed_lbl = QLabel("Random seed")
        self.random_seed_spin = QSpinBox()
        self.random_seed_spin.setMinimum(0); self.random_seed_spin.setMaximum(9999999)
        self.random_seed_spin.setFixedWidth(100)
        current_seed = self.model.metadata.get("random_seed", 0) or 0
        self.random_seed_spin.setValue(int(current_seed))
        random_seed_tooltip = (
            "Seed used to reproduce randomized reaction-well assignments. Available "
            "when randomization is enabled."
        )
        self.random_seed_lbl.setToolTip(random_seed_tooltip)
        self.random_seed_spin.setToolTip(random_seed_tooltip)
        randomization_options_layout.addWidget(self.random_seed_lbl)
        randomization_options_layout.addWidget(self.random_seed_spin)
        options_form.addRow(self.randomization_options_row)

        # Use subset design + reduction factor
        self.subset_design_options_row = QWidget(options_group)
        subset_design_options_layout = QHBoxLayout(self.subset_design_options_row)
        subset_design_options_layout.setContentsMargins(0, 0, 0, 0)
        subset_design_options_layout.setSpacing(8)
        self.subset_chk = QCheckBox("Use subset design")
        self.subset_chk.setChecked(bool(self.model.metadata.get("use_subset_design", False)))
        self.subset_chk.setToolTip(
            "Generate a reduced subset of the full factorial design."
        )
        subset_design_options_layout.addWidget(self.subset_chk)
        subset_design_options_layout.addStretch(1)

        self.reduction_factor_lbl = QLabel("Reduction factor")
        self.reduction_spin = QSpinBox()
        self.reduction_spin.setMinimum(1); self.reduction_spin.setMaximum(999)
        self.reduction_spin.setFixedWidth(100)
        self.reduction_spin.setValue(int(self.model.metadata.get("reduction_factor", 1)))
        reduction_tooltip = (
            "Controls how strongly the factorial source space is reduced. Available "
            "when subset design is enabled."
        )
        self.reduction_factor_lbl.setToolTip(reduction_tooltip)
        self.reduction_spin.setToolTip(reduction_tooltip)
        subset_design_options_layout.addWidget(self.reduction_factor_lbl)
        subset_design_options_layout.addWidget(self.reduction_spin)
        options_form.addRow(self.subset_design_options_row)
        self.randomize_chk.toggled.connect(
            self._refresh_conditional_design_option_states
        )
        self.subset_chk.toggled.connect(
            self._refresh_conditional_design_option_states
        )
        self._refresh_conditional_design_option_states()

        # Hidden legacy start-offset controls kept for old designs/tests.
        self.start_col_spin = QSpinBox(self)
        self.start_col_spin.setMinimum(0); self.start_col_spin.setMaximum(999)
        self.start_col_spin.setValue(int(self.model.metadata.get("start_col", 0)))
        self.start_col_spin.setVisible(False)

        self.start_row_spin = QSpinBox(self)
        self.start_row_spin.setMinimum(0); self.start_row_spin.setMaximum(999)
        self.start_row_spin.setValue(int(self.model.metadata.get("start_row", 0)))
        self.start_row_spin.setVisible(False)

        # Plate format (designer-owned source of truth)
        self.plate_format_combo = QComboBox()
        try:
            plate_names = list(self.main_window.model.well_plate.get_all_plate_names())
        except Exception:
            plate_names = []
        self.plate_format_combo.addItems(plate_names)
        selected_plate = self.model.metadata.get("plate_name")
        if not selected_plate and hasattr(self.main_window.model, "well_plate"):
            selected_plate = self.main_window.model.well_plate.get_current_plate_name()
        if selected_plate:
            idx = self.plate_format_combo.findText(str(selected_plate))
            if idx >= 0:
                self.plate_format_combo.setCurrentIndex(idx)
        experiment_form.addRow(QLabel("Plate format"), self.plate_format_combo)

        self.well_selection_btn = QPushButton("Select Reaction Wells...")
        self.well_selection_btn.clicked.connect(self._on_choose_printable_wells)
        self.well_selection_summary_lbl = QLabel("")
        self.well_selection_summary_lbl.setWordWrap(True)
        well_selection_row = QWidget()
        well_selection_layout = QHBoxLayout(well_selection_row)
        well_selection_layout.setContentsMargins(0, 0, 0, 0)
        well_selection_layout.addWidget(self.well_selection_btn)
        well_selection_layout.addWidget(self.well_selection_summary_lbl, stretch=1)
        experiment_form.addRow(QLabel("Reaction wells"), well_selection_row)

        controls_col.addWidget(experiment_group)
        controls_col.addWidget(reaction_group)
        controls_col.addWidget(options_group)

        self.advanced_settings_toggle = QPushButton("Advanced Settings ▸")
        self.advanced_settings_toggle.setCheckable(True)
        self.advanced_settings_toggle.setFlat(True)
        self.advanced_settings_toggle.setStyleSheet(
            "QPushButton { text-align:left; font-weight:600; padding:4px; }"
        )
        controls_col.addWidget(self.advanced_settings_toggle)

        self.advanced_settings_panel = QGroupBox("Advanced Settings")
        advanced_settings_form = QFormLayout(self.advanced_settings_panel)
        advanced_settings_form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        advanced_settings_form.addRow(
            QLabel("Allowed Printed-Volume Overage (nL)"),
            self.volume_tolerance_spin,
        )
        self.allow_avoidable_grouping_chk = QCheckBox()
        self.allow_avoidable_grouping_chk.setChecked(
            self._allow_avoidable_grouping_from_model()
        )
        self.allow_avoidable_grouping_chk.setToolTip(
            "Unchecked preserves requested concentration levels where the bounded search "
            "can do so. Checked permits concentration-first grouping when it reduces "
            "required stock concentrations or printed volume. Unavoidable grouping is "
            "always allowed and reported."
        )
        advanced_settings_form.addRow(
            QLabel("Allow avoidable target-level grouping"),
            self.allow_avoidable_grouping_chk,
        )
        self.advanced_settings_panel.setVisible(False)
        self.advanced_settings_toggle.toggled.connect(
            self._on_advanced_settings_toggled
        )
        controls_col.addWidget(self.advanced_settings_panel)

        # --- Design tools ---
        design_tools_group = QGroupBox("Design Tools")
        self.design_tools_layout = QGridLayout(design_tools_group)
        self.design_tools_layout.setColumnStretch(0, 1)
        self.design_tools_layout.setColumnStretch(1, 1)

        self.add_reagent_btn = QPushButton("Add Reagent")
        self.add_reagent_btn.setMinimumHeight(36)
        self.add_reagent_btn.clicked.connect(self._on_add_reagent)
        self.design_tools_layout.addWidget(self.add_reagent_btn, 0, 0, 1, 2)

        self.unique_conditions_btn = QPushButton("Additional Conditions...")
        self.unique_conditions_btn.clicked.connect(self._on_unique_conditions)
        self.design_tools_layout.addWidget(self.unique_conditions_btn, 1, 0)

        self.preview_reactions_btn = QPushButton("Preview Reactions...")
        self.preview_reactions_btn.clicked.connect(self._on_preview_reactions)
        self.design_tools_layout.addWidget(self.preview_reactions_btn, 1, 1)

        # --- Manual design vs uploaded design controls ---
        self.upload_design_btn = QPushButton("Import Reaction Design (CSV)…")
        self.upload_design_btn.clicked.connect(self._on_upload_design)

        self.reset_upload_btn = QPushButton("Clear Imported Design")
        self.reset_upload_btn.setToolTip(
            "Remove the imported reactions and reagent rows, then return to an empty manual design."
        )
        self.reset_upload_btn.clicked.connect(self._on_reset_uploaded_design)
        self._update_import_design_button_layout(self._uploaded_design_active)

        self.auto_update_chk = QCheckBox("Automatically recalculate design")
        self._auto_update_preference = True
        self._slow_auto_update_paused = False
        self._slow_auto_update_override = False
        self.auto_update_chk.setChecked(True)
        self.auto_update_chk.setToolTip(
            "When enabled, leaving a field (including Tab) schedules recalculation "
            "after a short delay. You can keep editing during automatic calculations; "
            "new edits cancel obsolete work. Recalculation does not save the experiment. Turn this "
            "off to make several edits before pressing Recalculate Stocks. Slow automatic "
            "stock calculations pause future automatic updates for this design."
        )
        self.auto_update_chk.toggled.connect(self._on_auto_update_toggled)
        self.design_tools_layout.addWidget(self.auto_update_chk, 3, 0, 1, 2)

        self.slow_auto_update_notice = QLabel(
            "Automatic updates paused because stock calculations are taking a while. "
            "Make your changes, then click Recalculate Stocks."
        )
        self.slow_auto_update_notice.setWordWrap(True)
        notice_policy = self.slow_auto_update_notice.sizePolicy()
        notice_policy.setRetainSizeWhenHidden(True)
        self.slow_auto_update_notice.setSizePolicy(notice_policy)
        self.slow_auto_update_notice.hide()
        self.design_tools_layout.addWidget(self.slow_auto_update_notice, 4, 0, 1, 2)

        self.run_btn = new_btn = QPushButton("Recalculate Stocks")
        self.run_btn.setToolTip("Recalculate stock solutions and reactions. This does not save the design.")
        self._run_btn_default_stylesheet = self.run_btn.styleSheet()
        self.run_btn.clicked.connect(self._on_optimize_and_generate)
        self.design_tools_layout.addWidget(self.run_btn, 5, 0, 1, 2)
        controls_col.addWidget(design_tools_group)

        # --- Experiment lifecycle actions ---
        experiment_actions_group = QGroupBox("Experiment Actions")
        self.experiment_actions_panel = experiment_actions_group
        experiment_actions_layout = QGridLayout(experiment_actions_group)
        experiment_actions_layout.setColumnStretch(0, 1)
        experiment_actions_layout.setColumnStretch(1, 1)

        self.new_btn = QPushButton("New Experiment")
        # self.new_btn.setStyleSheet(f"background-color: {self.color_dict['blue']}; color: white;")
        self.new_btn.clicked.connect(self._on_new_experiment)
        experiment_actions_layout.addWidget(self.new_btn, 0, 0)

        self.duplicate_btn = QPushButton("Create Editable Copy...")
        self.duplicate_btn.clicked.connect(self._on_duplicate_design)
        experiment_actions_layout.addWidget(self.duplicate_btn, 1, 1)

        self.recovery_btn = QPushButton("Recovery and History…")
        self.recovery_btn.setToolTip("Inspect or export this plate’s progress without starting the printer.")
        self.recovery_btn.clicked.connect(self._on_recovery)
        experiment_actions_layout.addWidget(self.recovery_btn, 3, 0, 1, 2)

        self.save_btn = QPushButton("Save Draft")
        self.save_btn.clicked.connect(self._on_save_design)
        experiment_actions_layout.addWidget(self.save_btn, 1, 0)

        self.load_btn = QPushButton("Load Design…")
        self.load_btn.clicked.connect(self._on_load_design)
        experiment_actions_layout.addWidget(self.load_btn, 0, 1)

        self.finish_btn = QPushButton(self.ACTION_FINALIZE_DESIGN)
        self.finish_btn.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
        self.finish_btn.clicked.connect(self._on_finish)
        experiment_actions_layout.addWidget(self.finish_btn, 2, 0, 1, 2)
        experiment_actions_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        left.addWidget(experiment_actions_group)

        # Fixed-size information panel beside the stock table. Variable-length
        # messages scroll inside this panel and cannot resize the controls column.
        self.design_information_panel = QGroupBox(
            "Design Information", self.stock_information_region
        )
        self.design_information_panel.setFixedWidth(350)
        self.design_information_panel.setSizePolicy(
            QSizePolicy.Fixed, QSizePolicy.Expanding
        )
        self.design_information_panel.setObjectName("designInformationPanel")
        design_information_layout = QVBoxLayout(self.design_information_panel)

        summary_heading = QLabel("Design Summary", self.design_information_panel)
        summary_heading.setStyleSheet("font-weight: 600;")
        design_information_layout.addWidget(summary_heading)

        design_summary_grid = QGridLayout()
        design_summary_grid.setColumnStretch(0, 1)
        design_summary_grid.setColumnStretch(1, 0)
        summary_rows = (
            ("Total reactions", "summary_total_reactions_value_lbl", "0"),
            ("Available wells", "summary_available_wells_value_lbl", "n/a"),
            ("Worst non-fill volume", "summary_worst_nonfill_value_lbl", "0 nL"),
        )
        for row, (label_text, attribute_name, initial_value) in enumerate(summary_rows):
            design_summary_grid.addWidget(
                QLabel(label_text, self.design_information_panel), row, 0
            )
            value_label = QLabel(initial_value, self.design_information_panel)
            value_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            setattr(self, attribute_name, value_label)
            design_summary_grid.addWidget(value_label, row, 1)
        design_information_layout.addLayout(design_summary_grid)

        messages_heading = QLabel("Messages and Tips", self.design_information_panel)
        messages_heading.setStyleSheet("font-weight: 600;")
        design_information_layout.addWidget(messages_heading)

        self.design_messages_scroll = QScrollArea(self.design_information_panel)
        self.design_messages_scroll.setWidgetResizable(True)
        self.design_messages_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.design_messages_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.design_messages_scroll.setSizeAdjustPolicy(
            QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored
        )

        design_messages_content = QWidget(self.design_messages_scroll)
        design_messages_layout = QVBoxLayout(design_messages_content)
        design_messages_layout.setContentsMargins(8, 8, 8, 8)
        design_messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        design_messages_layout.setSizeConstraint(
            QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize
        )

        self.stock_warning_heading_lbl = QLabel(
            "Stock Solution Warning", design_messages_content
        )
        self.stock_warning_heading_lbl.setStyleSheet(
            "color:#8a0303; font-weight:600;"
        )
        self.stock_warning_heading_lbl.setVisible(False)
        design_messages_layout.addWidget(self.stock_warning_heading_lbl)

        self.stock_table_status_lbl.setParent(design_messages_content)
        self.stock_table_status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.stock_table_status_lbl.setStyleSheet("")
        self.stock_table_status_lbl.setSizePolicy(
            QSizePolicy.Ignored, QSizePolicy.Preferred
        )
        design_messages_layout.addWidget(self.stock_table_status_lbl)

        self.status_heading_lbl = QLabel("Status", design_messages_content)
        self.status_heading_lbl.setStyleSheet("font-weight:600;")
        design_messages_layout.addWidget(self.status_heading_lbl)

        self.status_lbl = QLabel("", design_messages_content)
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        design_messages_layout.addWidget(self.status_lbl)

        self.tip_heading_lbl = QLabel("Tip", design_messages_content)
        self.tip_heading_lbl.setStyleSheet("color:#666; font-weight:600;")
        self.tip_heading_lbl.setVisible(False)
        design_messages_layout.addWidget(self.tip_heading_lbl)

        self.tip_lbl = QLabel("", design_messages_content)
        self.tip_lbl.setWordWrap(True)
        self.tip_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tip_lbl.setStyleSheet("color:#666; font-style:italic;")
        self.tip_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.tip_lbl.setVisible(False)
        design_messages_layout.addWidget(self.tip_lbl)

        self.design_messages_scroll.setWidget(design_messages_content)
        design_information_layout.addWidget(self.design_messages_scroll, stretch=1)
        self._stock_information_layout.addWidget(
            self.design_information_panel, stretch=0
        )
        self._stock_information_layout.addWidget(self.stock_table, stretch=1)
        self._refresh_design_information_style()
        right.addWidget(self.stock_information_region, stretch=1)

        # Reserve the scrollbar width up front, including the collapsed advanced
        # panel's minimum width. Showing it must not clip fields horizontally.
        controls_width = max(controls_col.itemAt(i).widget().minimumSizeHint().width()
                             for i in range(controls_col.count()))
        left_panel.setFixedWidth(max(
            430, controls_width + 4 + 8 + self.controls_scroll.verticalScrollBar().sizeHint().width()
        ))
        controls_col.addStretch(1)

        # ---- Auto-update bindings ----
        def _stock_update():
            self._schedule_auto_update(dirty_domain="stock")

        def _layout_update():
            self._schedule_auto_update(dirty_domain="layout")

        self.randomize_chk.stateChanged.connect(_layout_update)
        self.random_seed_spin.valueChanged.connect(_layout_update)
        self.subset_chk.stateChanged.connect(_stock_update)
        self.reduction_spin.valueChanged.connect(_stock_update)
        self.start_col_spin.valueChanged.connect(_layout_update)
        self.start_row_spin.valueChanged.connect(_layout_update)
        self.allow_two_chk.stateChanged.connect(_stock_update)
        self.allow_avoidable_grouping_chk.stateChanged.connect(_stock_update)

        self.exp_name_edit.textChanged.connect(self._on_experiment_name_changed)
        self.rep_spin.valueChanged.connect(
            lambda _value: self._schedule_auto_update(dirty_domain="count")
        )
        self.v_spin.valueChanged.connect(self._schedule_auto_update)
        self.final_v_spin.valueChanged.connect(self._schedule_auto_update)
        self.volume_tolerance_spin.valueChanged.connect(self._schedule_auto_update)
        self.fill_name_edit.textChanged.connect(
            lambda _text: self._schedule_auto_update(dirty_domain="count")
        )
        self.fill_dv_spin.valueChanged.connect(
            lambda _value: self._schedule_auto_update(dirty_domain="count")
        )
        self.fill_mode_combo.currentIndexChanged.connect(self._on_fill_printing_mode_changed)
        self.plate_format_combo.currentIndexChanged.connect(self._on_plate_format_changed)

        # ---- Model hooks & initial render ----
        self.model.stock_updated.connect(self._on_model_stock_updated)
        self.model.experiment_generated.connect(self._on_experiment_generated)

        self._load_factors_into_table()
        self._refresh_stock_table()
        self._update_well_selection_summary()
        self._update_summary_labels(initial=True)
        self._update_unique_conditions_button_label()
        self._refresh_all_lock_states()
        self._sync_reagent_tables_geometry()
        self._refresh_draft_dirty_indicator()
        self._gripper_lock_connection = self.main_window.model.rack_model.gripper_updated.connect(
            self._refresh_all_lock_states
        )
        delivery = getattr(getattr(self.main_window, "controller", None), "dispense_recovery_changed", None)
        if delivery is not None:
            delivery.connect(self._refresh_all_lock_states, Qt.QueuedConnection)
        self._auto_edit_guard = _DesignEditGuard(self)
        self._optimization_progress = _OptimizationProgress(self)


    # -----------------------------
    # Reagent table utilities
    # -----------------------------

    def _on_advanced_settings_toggled(self, checked: bool):
        panel = getattr(self, "advanced_settings_panel", None)
        if panel is not None:
            panel.setVisible(bool(checked))
        toggle = getattr(self, "advanced_settings_toggle", None)
        if toggle is not None:
            toggle.setText(
                "Advanced Settings ▾" if checked else "Advanced Settings ▸"
            )

    def _update_import_design_button_layout(self, active: bool):
        layout = getattr(self, "design_tools_layout", None)
        upload_button = getattr(self, "upload_design_btn", None)
        clear_button = getattr(self, "reset_upload_btn", None)
        if layout is None or upload_button is None or clear_button is None:
            return
        layout.removeWidget(upload_button)
        layout.removeWidget(clear_button)
        if active:
            layout.addWidget(upload_button, 2, 0)
            layout.addWidget(clear_button, 2, 1)
            clear_button.show()
        else:
            layout.addWidget(upload_button, 2, 0, 1, 2)
            clear_button.hide()
        layout.invalidate()

    @classmethod
    def _responsive_reagent_column_width(cls, reagent_count: int, available_width: int) -> int:
        if reagent_count <= cls.REAGENT_COLUMN_COMPACT_AFTER or available_width <= 0:
            return cls.REAGENT_COLUMN_DEFAULT_WIDTH
        fitted_width = int(available_width) // int(reagent_count)
        return max(
            cls.REAGENT_COLUMN_MINIMUM_WIDTH,
            min(cls.REAGENT_COLUMN_DEFAULT_WIDTH, fitted_width),
        )

    def _update_reagent_column_widths(self):
        if getattr(self, "_loading_reagent_table", False):
            return
        table = getattr(self, "reagent_table", None)
        if table is None:
            return
        reagent_count = table.columnCount()
        if reagent_count <= 0:
            return
        width = self._responsive_reagent_column_width(
            reagent_count,
            table.viewport().width(),
        )
        for column in range(reagent_count):
            table.setColumnWidth(column, width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._update_reagent_column_widths)

    def _has_frozen_reagent_column(self) -> bool:
        return False

    def _reagent_table_and_column(self, logical_col: int):
        return getattr(self, "reagent_table", None), int(logical_col)

    def _reagent_cell_widget(self, row: int, logical_col: int):
        table, field_row = self._reagent_table_and_column(logical_col)
        if (
            table is None
            or row < 0
            or row >= table.columnCount()
            or field_row < 0
            or field_row >= table.rowCount()
        ):
            return None
        return table.cellWidget(field_row, row)

    def _set_reagent_cell_widget(self, row: int, logical_col: int, widget):
        table, field_row = self._reagent_table_and_column(logical_col)
        if table is not None:
            table.setCellWidget(field_row, row, widget)

    def _reagent_column_width(self, logical_col: int) -> int:
        table = getattr(self, "reagent_table", None)
        return 0 if table is None or table.columnCount() == 0 else int(table.columnWidth(0))

    def _reagent_row_count(self) -> int:
        table = getattr(self, "reagent_table", None)
        return 0 if table is None else table.columnCount()

    def _reagent_insert_row(self, row: int):
        if getattr(self, "reagent_table", None) is not None:
            if self.reagent_table.rowCount() < self.COL_DELETE + 1:
                self.reagent_table.setRowCount(self.COL_DELETE + 1)
                labels = getattr(self, "_reagent_field_labels", None)
                if labels:
                    self.reagent_table.setVerticalHeaderLabels(labels)
            self.reagent_table.insertColumn(row)
            self._update_reagent_column_header(row)
            self._update_reagent_column_widths()

    def _reagent_remove_row(self, row: int):
        if getattr(self, "reagent_table", None) is not None:
            self.reagent_table.removeColumn(row)
            self._update_reagent_column_widths()

    def _clear_reagent_rows(self):
        if getattr(self, "reagent_table", None) is not None:
            self.reagent_table.setColumnCount(0)

    def _iter_reagent_widgets(self):
        for row in range(self._reagent_row_count()):
            for logical_col in range(self.COL_DELETE + 1):
                widget = self._reagent_cell_widget(row, logical_col)
                if widget is not None:
                    yield row, logical_col, widget

    def _sync_reagent_tables_geometry(self):
        if getattr(self, "_loading_reagent_table", False):
            return
        table = getattr(self, "reagent_table", None)
        if table is not None:
            table.resizeRowsToContents()
            self._update_reagent_column_widths()

    def _sync_reagent_row_height(self, row: int):
        self._sync_reagent_tables_geometry()

    def _sync_all_reagent_row_heights(self):
        self._sync_reagent_tables_geometry()

    def _sync_frozen_reagent_scroll(self, value: int):
        return

    def _sync_main_reagent_scroll(self, value: int):
        return

    def _sync_frozen_reagent_row_height(self, row: int, _old_size: int, new_size: int):
        return

    def _sync_main_reagent_row_height(self, row: int, _old_size: int, new_size: int):
        return

    def _reagent_header_label(self, row: int) -> str:
        name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
        if name_edit is not None:
            label = (name_edit.text() or "").strip()
            if label:
                return label
        return f"Reagent {row + 1}"

    def _update_reagent_column_header(self, row: int):
        table = getattr(self, "reagent_table", None)
        if table is None or row < 0 or row >= table.columnCount():
            return
        table.setHorizontalHeaderItem(row, QTableWidgetItem(self._reagent_header_label(row)))

    def _update_reagent_column_header_for_widget(self, widget):
        row = self._find_row_for_widget(widget)
        if row >= 0:
            self._update_reagent_column_header(row)

    def _update_all_reagent_column_headers(self):
        for row in range(self._reagent_row_count()):
            self._update_reagent_column_header(row)

    def _bridge_get_runtime_model(self):
        return getattr(self, "runtime_model", None) or getattr(getattr(self, "main_window", None), "model", None)

    def _list_known_reagent_identities(self):
        runtime_model = self._bridge_get_runtime_model()
        getter = getattr(runtime_model, "list_known_reagent_identities", None)
        if callable(getter):
            try:
                return list(getter() or [])
            except Exception:
                return []
        return []

    def _list_known_printer_head_types(self):
        runtime_model = self._bridge_get_runtime_model()
        getter = getattr(runtime_model, "list_known_printer_head_types", None)
        if callable(getter):
            try:
                return list(getter() or [])
            except Exception:
                return []
        return []

    def _resolve_design_reagent_identity(self, *, reagent_name=None, reagent_id=None, stock_label=None):
        runtime_model = self._bridge_get_runtime_model()
        getter = getattr(runtime_model, "resolve_design_reagent_identity", None)
        if callable(getter):
            try:
                return dict(
                    getter(
                        reagent_name=reagent_name,
                        reagent_id=reagent_id,
                        stock_label=stock_label,
                    )
                    or {}
                )
            except Exception:
                return {}
        raw_name = (reagent_name or stock_label or "").strip()
        reagent_id = getattr(runtime_model, "_slugify_identity_token", lambda value: value)(reagent_id or raw_name) if runtime_model else raw_name
        return {
            "reagent_id": reagent_id,
            "display_name": raw_name or reagent_id,
            "reagent_family": None,
            "known": False,
            "quality": {"reagent_id": "inferred" if raw_name else "unknown"},
            "match_source": "unavailable",
        }

    def _find_row_for_widget(self, widget):
        if widget is None or getattr(self, "reagent_table", None) is None:
            return -1
        for row in range(self._reagent_row_count()):
            for logical_col in range(self.COL_DELETE + 1):
                if self._reagent_cell_widget(row, logical_col) is widget:
                    return row
        return -1

    @staticmethod
    def _combo_current_text(combo: QComboBox) -> str:
        if combo is None:
            return ""
        try:
            return (combo.currentText() or "").strip()
        except Exception:
            return ""

    def _combo_current_payload(self, combo: QComboBox):
        if combo is None:
            return None
        data = combo.currentData()
        if isinstance(data, dict):
            return dict(data)
        text = self._combo_current_text(combo)
        if text:
            idx = combo.findText(text)
            if idx >= 0:
                data = combo.itemData(idx)
                if isinstance(data, dict):
                    return dict(data)
        return None

    def _current_printing_mode_from_combo(self, combo: QComboBox | None, *, fallback=PRINTING_MODE_DROPLET) -> str:
        if combo is None:
            return normalize_printing_mode(fallback)
        return normalize_printing_mode(combo.currentData(), fallback=fallback)

    def _build_printing_mode_selector(self, printing_mode: str | None = None) -> QComboBox:
        combo = QComboBox()
        combo.addItem("Droplet", PRINTING_MODE_DROPLET)
        combo.addItem("Stream", PRINTING_MODE_STREAM)
        normalized = normalize_printing_mode(printing_mode, fallback=PRINTING_MODE_DROPLET)
        for idx in range(combo.count()):
            if combo.itemData(idx) == normalized:
                combo.setCurrentIndex(idx)
                break
        return combo

    def _configure_ejection_volume_spinbox(
        self,
        spinbox: QDoubleSpinBox | None,
        printing_mode: str | None,
        *,
        preferred_value: float | None = None,
    ) -> None:
        if spinbox is None:
            return

        mode = normalize_printing_mode(printing_mode, fallback=PRINTING_MODE_DROPLET)
        min_value, max_value = printing_mode_allowed_range_nl(mode)
        candidate = float(spinbox.value()) if preferred_value is None else float(preferred_value)
        if not (min_value <= candidate <= max_value):
            candidate = printing_mode_default_ejection_volume_nl(mode)

        blocker = QSignalBlocker(spinbox)
        spinbox.setRange(min_value, max_value)
        spinbox.setValue(candidate)
        del blocker

    @staticmethod
    def _is_placeholder_stock_label(text: str) -> bool:
        lowered = (text or "").strip().lower()
        return (not lowered) or lowered.startswith("reagent-")

    def _build_known_reagent_selector(self, *, stock_label: str = "", reagent_display_name: str | None = None, reagent_id: str | None = None):
        combo = QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.NoInsert)
        combo.addItem("", None)
        for item in self._list_known_reagent_identities():
            combo.addItem(item.get("display_name") or item.get("reagent_id") or "", item)

        resolved = self._resolve_design_reagent_identity(
            reagent_name=reagent_display_name,
            reagent_id=reagent_id,
            stock_label=stock_label,
        )
        current_text = (
            reagent_display_name
            or resolved.get("display_name")
            or stock_label
            or ""
        )
        if current_text:
            idx = combo.findText(str(current_text))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                combo.setEditText(str(current_text))
        combo.currentTextChanged.connect(self._on_reagent_identity_changed)
        return combo

    def _build_head_type_selector(self, *, head_type_id: str | None = None):
        combo = QComboBox()
        combo.addItem("Unspecified", None)
        for item in self._list_known_printer_head_types():
            combo.addItem(item.get("display_name") or item.get("head_type_id") or "", item)

        if head_type_id:
            normalized = str(head_type_id).strip()
            for idx in range(combo.count()):
                data = combo.itemData(idx)
                if isinstance(data, dict) and data.get("head_type_id") == normalized:
                    combo.setCurrentIndex(idx)
                    break
        combo.setProperty("_previous_head_type_payload", self._combo_current_payload(combo))
        combo.currentIndexChanged.connect(self._on_reagent_identity_changed)
        return combo

    def _default_ejection_volume_for_head_type(
        self,
        printing_mode: str | None,
        head_type_payload: dict | None,
    ) -> float:
        mode = normalize_printing_mode(printing_mode, fallback=PRINTING_MODE_DROPLET)
        field_name = (
            "default_stream_ejection_volume_nL"
            if mode == PRINTING_MODE_STREAM
            else "default_droplet_ejection_volume_nL"
        )
        fallback = printing_mode_default_ejection_volume_nl(mode)
        try:
            candidate = float((head_type_payload or {}).get(field_name))
        except Exception:
            return fallback
        lo, hi = printing_mode_allowed_range_nl(mode)
        if math.isfinite(candidate) and lo <= candidate <= hi:
            return candidate
        return fallback

    def _volumes_close(self, a, b) -> bool:
        try:
            return abs(float(a) - float(b)) <= 1e-9
        except Exception:
            return False

    def _is_default_like_ejection_volume(
        self,
        value: float,
        printing_mode: str | None,
        *head_type_payloads: dict | None,
    ) -> bool:
        mode = normalize_printing_mode(printing_mode, fallback=PRINTING_MODE_DROPLET)
        candidates = [printing_mode_default_ejection_volume_nl(mode)]
        candidates.extend(
            self._default_ejection_volume_for_head_type(mode, payload)
            for payload in head_type_payloads
        )
        return any(self._volumes_close(value, candidate) for candidate in candidates)

    def _maybe_update_ejection_volume_for_head_type_change(
        self,
        row: int,
        previous_head_type_payload: dict | None,
        current_head_type_payload: dict | None,
    ) -> None:
        mode_combo: QComboBox = self._reagent_cell_widget(row, self.COL_MODE)
        dv_spin: QDoubleSpinBox = self._reagent_cell_widget(row, self.COL_DROPLET)
        if dv_spin is None:
            return

        mode = self._current_printing_mode_from_combo(mode_combo)
        current_value = float(dv_spin.value())
        if not self._is_default_like_ejection_volume(
            current_value,
            mode,
            previous_head_type_payload,
            current_head_type_payload,
        ):
            return

        self._configure_ejection_volume_spinbox(
            dv_spin,
            mode,
            preferred_value=self._default_ejection_volume_for_head_type(mode, current_head_type_payload),
        )

    def _format_prior_availability(self, preview: dict | None) -> tuple[str, str, str]:
        preview = dict(preview or {})
        status = str(preview.get("status") or "")
        prior = dict(preview.get("prior") or {})
        if status == "head_type_missing":
            return "Head type not set", "color:#996515;", "Choose an intended head type to check calibration memory."
        if status == "memory_disabled":
            return "Memory disabled", "color:#666;", "Calibration memory is disabled, so no prior lookup is performed."
        if status == "memory_unavailable":
            return "Memory unavailable", "color:#666;", "Calibration memory could not be queried."
        if status == "none":
            return "No prior", "color:#666;", "No calibration-memory prior found for this reagent/head-type combination."

        confidence = prior.get("recommendation_confidence_adjusted", prior.get("recommendation_confidence"))
        try:
            confidence_text = f"{float(confidence):.2f}"
        except Exception:
            confidence_text = None

        level = str(prior.get("aggregation_level") or "")
        source_labels = {
            "exact_pair": "Exact pair",
            "exact_reagent_head_type": "Exact reagent + head type",
            "reagent_family_head_type": "Reagent family + head type",
            "reagent_only": "Reagent fallback",
            "head_type_only": "Head-type fallback",
        }
        source_label = source_labels.get(level, level or "Unknown prior")
        label = "Strong prior" if status == "strong" else "Some prior"
        color = "color:#1f6f43;" if status == "strong" else "color:#1b3a57;"

        details = [source_label]
        if confidence_text is not None:
            details.append(f"confidence {confidence_text}")
        if prior.get("recommended_pressure_psi") is not None:
            try:
                details.append(f"start {float(prior.get('recommended_pressure_psi')):.3f} psi")
            except Exception:
                pass
        band = prior.get("recommended_pressure_band_psi") or prior.get("trajectory_pressure_band_psi")
        if isinstance(band, (list, tuple)) and len(band) == 2:
            try:
                details.append(f"band {float(band[0]):.3f}-{float(band[1]):.3f} psi")
            except Exception:
                pass
        if prior.get("expected_mean_volume_nL") is not None:
            try:
                details.append(f"volume {float(prior.get('expected_mean_volume_nL')):.3f} nL")
            except Exception:
                pass
        if prior.get("expected_cv_pct") is not None:
            try:
                details.append(f"CV {float(prior.get('expected_cv_pct')):.2f}%")
            except Exception:
                pass
        if prior.get("contributing_runs") is not None:
            details.append(f"{int(prior.get('contributing_runs'))} runs")
        return label, color, " | ".join(details)

    def _resolve_reagent_selection_from_row(self, row: int):
        name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
        reagent_combo: QComboBox = self._reagent_cell_widget(row, self.COL_REAGENT)
        stock_label = (name_edit.text() or "").strip() if name_edit is not None else ""
        reagent_payload = self._combo_current_payload(reagent_combo)
        reagent_text = self._combo_current_text(reagent_combo)
        resolved = self._resolve_design_reagent_identity(
            reagent_name=reagent_text,
            reagent_id=(reagent_payload or {}).get("reagent_id") if reagent_payload else None,
            stock_label=stock_label,
        )
        return {
            "stock_label": stock_label,
            "selection_text": reagent_text,
            "selection_payload": reagent_payload,
            "resolved": resolved,
        }

    def _refresh_prior_availability_for_row(self, row: int):
        if row < 0 or row >= self._reagent_row_count():
            return None
        runtime_model = self._bridge_get_runtime_model()
        prior_label: QLabel = self._reagent_cell_widget(row, self.COL_PRIOR)
        head_type_combo: QComboBox = self._reagent_cell_widget(row, self.COL_HEAD_TYPE)
        dv_spin: QDoubleSpinBox = self._reagent_cell_widget(row, self.COL_DROPLET)
        if prior_label is None:
            return None

        resolved = self._resolve_reagent_selection_from_row(row)
        head_type_payload = self._combo_current_payload(head_type_combo)
        head_type_id = (head_type_payload or {}).get("head_type_id") if head_type_payload else None
        target_volume = float(dv_spin.value()) if dv_spin is not None else None

        preview = None
        getter = getattr(runtime_model, "preview_experiment_design_prior", None)
        if callable(getter):
            try:
                preview = dict(
                    getter(
                        reagent_name=resolved["selection_text"] or resolved["stock_label"],
                        reagent_id=(resolved.get("resolved") or {}).get("reagent_id"),
                        head_type_id=head_type_id,
                        target_volume_nl=target_volume,
                        stock_label=resolved["stock_label"],
                    )
                    or {}
                )
            except Exception:
                preview = {"status": "memory_unavailable"}
        if preview is None:
            preview = {"status": "memory_unavailable"}

        label_text, style, tooltip = self._format_prior_availability(preview)
        prior_label.setText(label_text)
        prior_label.setStyleSheet(style)
        prior_label.setToolTip(tooltip)
        prior_label.setProperty("prior_preview", preview)
        return preview

    def _refresh_all_prior_availability(self):
        for row in range(self._reagent_row_count()):
            self._refresh_prior_availability_for_row(row)

    def _on_reagent_identity_changed(self, *_args):
        sender = self.sender()
        row = self._find_row_for_widget(sender)
        if row >= 0:
            name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
            head_type_combo: QComboBox = self._reagent_cell_widget(row, self.COL_HEAD_TYPE)
            if sender is head_type_combo or sender == head_type_combo:
                previous_payload = head_type_combo.property("_previous_head_type_payload")
                if not isinstance(previous_payload, dict):
                    previous_payload = None
                current_payload = self._combo_current_payload(head_type_combo)
                self._maybe_update_ejection_volume_for_head_type_change(
                    row,
                    previous_payload,
                    current_payload,
                )
                head_type_combo.setProperty("_previous_head_type_payload", current_payload)
            resolved = self._resolve_reagent_selection_from_row(row)
            suggested_label = (resolved.get("resolved") or {}).get("display_name")
            if name_edit is not None and self._is_placeholder_stock_label(name_edit.text()) and suggested_label:
                blocker = QSignalBlocker(name_edit)
                name_edit.setText(str(suggested_label))
                self._update_reagent_column_header(row)
            self._refresh_prior_availability_for_row(row)
        self._schedule_auto_update()

    def _on_reagent_printing_mode_changed(self, *_args):
        row = self._find_row_for_widget(self.sender())
        if row < 0:
            self._schedule_auto_update()
            return
        mode_combo: QComboBox = self._reagent_cell_widget(row, self.COL_MODE)
        head_type_combo: QComboBox = self._reagent_cell_widget(row, self.COL_HEAD_TYPE)
        dv_spin: QDoubleSpinBox = self._reagent_cell_widget(row, self.COL_DROPLET)
        mode = self._current_printing_mode_from_combo(mode_combo)
        self._configure_ejection_volume_spinbox(
            dv_spin,
            mode,
            preferred_value=self._default_ejection_volume_for_head_type(
                mode,
                self._combo_current_payload(head_type_combo),
            ),
        )
        self._refresh_prior_availability_for_row(row)
        self._schedule_auto_update()

    def _on_fill_printing_mode_changed(self, *_args):
        mode = self._current_printing_mode_from_combo(getattr(self, "fill_mode_combo", None))
        self._configure_ejection_volume_spinbox(
            self.fill_dv_spin,
            mode,
            preferred_value=printing_mode_default_ejection_volume_nl(mode),
        )
        self._schedule_auto_update(dirty_domain="count")

    def _on_experiment_name_changed(self, text: str):
        self.model.set_metadata(name=str(text).strip() or "Untitled")
        self._mark_draft_dirty()
        ui = getattr(self, "_optimization_ui", None)
        if ui is not None and ui.editable:
            self._schedule_auto_update(dirty_domain="count")

    def _make_group_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.addItem(self.GROUP_ADDITIVE)
        for g in sorted(self.choice_groups):
            combo.addItem(g)
        combo.addItem(self.GROUP_NEW)

        # 5) Use 'activated' so programmatic setCurrentIndex won't re-trigger the dialog
        combo.activated.connect(lambda _: self._maybe_create_group(combo))
        return combo

    def _maybe_create_group(self, combo: QComboBox):
        if combo.currentText() != self.GROUP_NEW:
            return

        name, ok = QInputDialog.getText(self, "Create choice group", "Group name:")
        if not ok or not name.strip():
            # revert to Additive if canceled or empty
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findText(self.GROUP_ADDITIVE)))
            combo.blockSignals(False)
            return

        name = name.strip()
        if name == self.GROUP_ADDITIVE:
            QMessageBox.warning(self, "Invalid name", "“Additive” is reserved.")
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findText(self.GROUP_ADDITIVE))
            combo.blockSignals(False)
            return

        if name in self.choice_groups:
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findText(name))
            combo.blockSignals(False)
            return

        # add to set and to all combos
        self.choice_groups.add(name)
        for row in range(self._reagent_row_count()):
            c: QComboBox = self._reagent_cell_widget(row, self.COL_GROUP)
            if c.findText(name) < 0:
                c.blockSignals(True)
                c.insertItem(c.count() - 1, name)
                c.blockSignals(False)

        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findText(name))
        combo.blockSignals(False)

        # No auto-recompute here; user still needs to assign reagents to that group

    def _parse_targets(self, text: str) -> List[float]:
        # Accept comma or whitespace separated floats
        text = (text or "").replace(",", " ")
        parts = [p for p in text.split() if p.strip()]
        vals: List[float] = []
        for p in parts:
            try:
                vals.append(float(p))
            except ValueError:
                pass
        # unique + sorted
        return sorted(set(vals))

    def _add_reagent_row(self, name: str = "", group: str = GROUP_ADDITIVE,
                        targets: str = "0, 1, 2", units: str = "mM",
                        droplet_nL: float = printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET),
                        starting_conc: float = 0.0,
                        forced_stock_conc: float | None = None,
                        max_stock_conc: float | None = None,
                        reagent_id: str | None = None,
                        reagent_display_name: str | None = None,
                        intended_head_type_id: str | None = None,
                        intended_head_type_display_name: str | None = None,
                        printing_mode: str | None = None,
                        insert_at: int | None = None,
                        schedule_update: bool = True,
                        forced_stock_concs: Tuple[float, float] | None = None):
        reagent_count = self._reagent_row_count()
        row = (
            reagent_count
            if insert_at is None
            else max(0, min(int(insert_at), reagent_count))
        )
        self._reagent_insert_row(row)

        # 0 Stock / Label
        name_edit = QLineEdit(name or f"reagent-{row+1}")
        name_edit.textEdited.connect(self._schedule_auto_update)
        name_edit.textChanged.connect(lambda _text, widget=name_edit: self._update_reagent_column_header_for_widget(widget))
        self._set_reagent_cell_widget(row, self.COL_STOCK_LABEL, name_edit)
        self._update_reagent_column_header(row)

        # 1 Reagent identity
        reagent_combo = self._build_known_reagent_selector(
            stock_label=name or f"reagent-{row+1}",
            reagent_display_name=reagent_display_name,
            reagent_id=reagent_id,
        )
        self._set_reagent_cell_widget(row, self.COL_REAGENT, reagent_combo)

        # 2 Group
        group_combo = self._make_group_combo()
        group_combo.setCurrentIndex(
            group_combo.findText(group if group in self.choice_groups or group == self.GROUP_ADDITIVE
                                else self.GROUP_ADDITIVE)
        )
        group_combo.activated.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_GROUP, group_combo)

        # 3 Intended head type
        head_type_combo = self._build_head_type_selector(head_type_id=intended_head_type_id)
        if intended_head_type_display_name and head_type_combo.currentIndex() <= 0:
            head_type_combo.setToolTip(str(intended_head_type_display_name))
        self._set_reagent_cell_widget(row, self.COL_HEAD_TYPE, head_type_combo)

        # 4 Printing mode
        initial_mode = normalize_printing_mode(
            printing_mode,
            fallback=infer_printing_mode_from_volume(droplet_nL, fallback=PRINTING_MODE_DROPLET),
        )
        mode_combo = self._build_printing_mode_selector(initial_mode)
        mode_combo.currentIndexChanged.connect(self._on_reagent_printing_mode_changed)
        self._set_reagent_cell_widget(row, self.COL_MODE, mode_combo)

        # 5 Starting concentration
        start_spin = QDoubleSpinBox()
        start_spin.setDecimals(4)
        start_spin.setRange(0.0, 1e12)
        start_spin.setSingleStep(0.1)
        start_spin.setValue(float(starting_conc or 0.0))
        start_spin.valueChanged.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_STARTING, start_spin)

        # 6 Targets
        tgt_edit = QLineEdit(targets)
        tgt_edit.textEdited.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_TARGETS, tgt_edit)

        # 7 Units
        units_edit = QLineEdit(units)
        units_edit.textEdited.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_UNITS, units_edit)

        # 8 Fixed Stock Conc (blank => optimize)
        stock_edit = QLineEdit(format_fixed_stock_text(forced_stock_conc, forced_stock_concs))
        stock_edit.setPlaceholderText("auto")
        stock_edit.setToolTip(self._default_fixed_stock_tooltip())
        stock_edit.textEdited.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_SET_STOCK, stock_edit)

        # 9 Max Stock Conc (blank => unbounded)
        max_stock_edit = QLineEdit("" if max_stock_conc in (None, 0.0) else str(max_stock_conc))
        max_stock_edit.setPlaceholderText("unbounded")
        max_stock_edit.setToolTip(self._default_max_stock_tooltip())
        max_stock_edit.textEdited.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_MAX_STOCK, max_stock_edit)

        # 10 Ejection volume
        dv_spin = QDoubleSpinBox()
        dv_spin.setDecimals(1)
        dv_spin.setSingleStep(1.0)
        self._configure_ejection_volume_spinbox(
            dv_spin,
            initial_mode,
            preferred_value=float(droplet_nL),
        )
        dv_spin.valueChanged.connect(self._schedule_auto_update)
        self._set_reagent_cell_widget(row, self.COL_DROPLET, dv_spin)

        # 11 Prior availability
        prior_label = QLabel("Head type not set")
        prior_label.setWordWrap(True)
        prior_label.setStyleSheet("color:#996515;")
        self._set_reagent_cell_widget(row, self.COL_PRIOR, prior_label)

        # 12 Actions
        actions_widget = QWidget()
        actions_layout = QHBoxLayout(actions_widget)
        actions_layout.setContentsMargins(2, 2, 2, 2)
        actions_layout.setSpacing(4)
        duplicate_btn = QPushButton("Duplicate", actions_widget)
        duplicate_btn.setObjectName("duplicateReagentButton")
        delete_btn = QPushButton("Delete", actions_widget)
        delete_btn.setObjectName("deleteReagentButton")
        duplicate_btn.clicked.connect(
            lambda _checked=False, button=duplicate_btn: self._duplicate_reagent_row(
                self._reagent_column_for_action_button(button)
            )
        )
        delete_btn.clicked.connect(
            lambda _checked=False, button=delete_btn: self._delete_row(
                self._reagent_column_for_action_button(button)
            )
        )
        actions_layout.addWidget(duplicate_btn)
        actions_layout.addWidget(delete_btn)
        self._set_reagent_cell_widget(row, self.COL_ACTIONS, actions_widget)

        self._refresh_prior_availability_for_row(row)
        self._sync_reagent_tables_geometry()
        if schedule_update:
            self._schedule_auto_update()

    def _reagent_column_for_action_button(self, button: QPushButton) -> int:
        for row in range(self._reagent_row_count()):
            actions = self._reagent_cell_widget(row, self.COL_ACTIONS)
            if actions is not None and actions.isAncestorOf(button):
                return row
        return -1

    def _duplicate_reagent_row(self, row: int):
        if row < 0 or row >= self._reagent_row_count():
            return
        if (
            getattr(self, "_uploaded_design_active", False)
            or getattr(self, "_progress_protected", False)
            or self._model_execution_is_read_only(self.model)
            or self._gripper_edit_lock_is_active()
        ):
            self._set_status(
                "Reagent duplication is unavailable while the design is read-only.",
                severity="warning",
            )
            return

        name_edit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
        reagent_combo = self._reagent_cell_widget(row, self.COL_REAGENT)
        group_combo = self._reagent_cell_widget(row, self.COL_GROUP)
        head_type_combo = self._reagent_cell_widget(row, self.COL_HEAD_TYPE)
        mode_combo = self._reagent_cell_widget(row, self.COL_MODE)
        start_spin = self._reagent_cell_widget(row, self.COL_STARTING)
        targets_edit = self._reagent_cell_widget(row, self.COL_TARGETS)
        units_edit = self._reagent_cell_widget(row, self.COL_UNITS)
        stock_edit = self._reagent_cell_widget(row, self.COL_SET_STOCK)
        max_stock_edit = self._reagent_cell_widget(row, self.COL_MAX_STOCK)
        droplet_spin = self._reagent_cell_widget(row, self.COL_DROPLET)

        reagent_payload = self._combo_current_payload(reagent_combo) or {}
        head_type_payload = self._combo_current_payload(head_type_combo) or {}
        try:
            fixed_single, fixed_pair = parse_fixed_stock_text(stock_edit.text() if stock_edit is not None else "")
        except ValueError:
            fixed_single, fixed_pair = None, None
        self._add_reagent_row(
            name=name_edit.text() if name_edit is not None else "",
            group=self._combo_current_text(group_combo) or self.GROUP_ADDITIVE,
            targets=targets_edit.text() if targets_edit is not None else "",
            units=units_edit.text() if units_edit is not None else "",
            droplet_nL=float(droplet_spin.value()) if droplet_spin is not None else self.default_droplet_volume_nL,
            starting_conc=float(start_spin.value()) if start_spin is not None else 0.0,
            forced_stock_conc=fixed_single,
            forced_stock_concs=fixed_pair,
            max_stock_conc=self._parse_float_or_none(max_stock_edit.text()) if max_stock_edit is not None else None,
            reagent_id=reagent_payload.get("reagent_id"),
            reagent_display_name=self._combo_current_text(reagent_combo),
            intended_head_type_id=head_type_payload.get("head_type_id"),
            intended_head_type_display_name=(
                head_type_payload.get("display_name")
                or self._combo_current_text(head_type_combo)
            ),
            printing_mode=(mode_combo.currentData() if mode_combo is not None else None),
            insert_at=row + 1,
            schedule_update=False,
        )
        if stock_edit is not None:
            self._reagent_cell_widget(row + 1, self.COL_SET_STOCK).setText(stock_edit.text())
        self._mark_design_optimization_dirty()
        self._mark_draft_dirty()
        message = (
            "Reagent duplicated. Rename one Stock / Label before updating the design."
        )
        self._apply_duplicate_reagent_label_state()
        self._set_stock_table_stale(
            True,
            "Showing the last valid stock solutions; duplicate reagent labels must be resolved.",
        )
        self._set_status(message, severity="warning")
        timer = getattr(self, "_auto_timer", None)
        if timer is not None:
            timer.stop()
        copied_name = self._reagent_cell_widget(row + 1, self.COL_STOCK_LABEL)
        if copied_name is not None:
            copied_name.setFocus(Qt.FocusReason.OtherFocusReason)
            copied_name.selectAll()

    def _duplicate_reagent_label_rows(self) -> set[int]:
        rows_by_key: Dict[tuple[str, str], list[int]] = {}
        for row in range(self._reagent_row_count()):
            name_edit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
            group_combo = self._reagent_cell_widget(row, self.COL_GROUP)
            label = (name_edit.text() if name_edit is not None else "").strip()
            if not label:
                continue
            group = self._combo_current_text(group_combo) or self.GROUP_ADDITIVE
            key = (group.casefold(), label.casefold())
            rows_by_key.setdefault(key, []).append(row)
        return {
            row
            for matching_rows in rows_by_key.values()
            if len(matching_rows) > 1
            for row in matching_rows
        }

    def _apply_duplicate_reagent_label_state(self) -> set[int]:
        duplicate_rows = self._duplicate_reagent_label_rows()
        for row in range(self._reagent_row_count()):
            name_edit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
            if name_edit is None:
                continue
            is_duplicate = row in duplicate_rows
            name_edit.setStyleSheet(
                "border:1px solid #8a0303;" if is_duplicate else ""
            )
            name_edit.setToolTip(
                "Stock / Label must be unique among additives or within this choice group."
                if is_duplicate
                else ""
            )
        return duplicate_rows

    def _delete_row(self, r: int):
        if r < 0 or r >= self._reagent_row_count():
            return
        self._reagent_remove_row(r)
        self._apply_duplicate_reagent_label_state()
        self._update_all_reagent_column_headers()
        self._sync_reagent_tables_geometry()
        self._refresh_all_prior_availability()
        self._schedule_auto_update()

    def _auto_update_enabled(self) -> bool:
        chk = getattr(self, "auto_update_chk", None)
        if chk is None:
            return True
        try:
            return bool(chk.isChecked())
        except Exception:
            return True

    def _run_button_dirty_stylesheet(self) -> str:
        color = str(self.color_dict.get("dark_blue") or "#1b3a57")
        return f"background-color: {color}; color: white;"

    def _update_run_button_dirty_state(self):
        run_btn = getattr(self, "run_btn", None)
        if run_btn is None:
            return
        dirty = bool(getattr(self, "_design_optimization_dirty", True))
        if dirty and not self._auto_update_enabled():
            run_btn.setStyleSheet(self._run_button_dirty_stylesheet())
        else:
            run_btn.setStyleSheet(getattr(self, "_run_btn_default_stylesheet", ""))

    def _on_auto_update_toggled(self, checked: bool):
        self._auto_update_preference = bool(checked)
        if checked:
            if getattr(self, "_slow_auto_update_paused", False):
                self._slow_auto_update_override = True
            self._slow_auto_update_paused = False
            self.slow_auto_update_notice.hide()
        timer = getattr(self, "_auto_timer", None)
        if not checked:
            if timer is not None:
                timer.stop()
            if getattr(self, "_design_optimization_dirty", False):
                self._set_status(
                    "Experiment changes are pending. Press Recalculate Stocks to apply them.",
                    severity="info",
                )
            self._update_run_button_dirty_state()
            return

        self._update_run_button_dirty_state()
        if getattr(self, "_design_optimization_dirty", False):
            if timer is not None:
                timer.start()

    def _pause_slow_auto_update(self):
        if (getattr(self, "_slow_auto_update_override", False)
                or not self._auto_update_enabled()):
            return
        self._slow_auto_update_paused = True
        with QSignalBlocker(self.auto_update_chk):
            self.auto_update_chk.setChecked(False)
        self._auto_timer.stop()
        self.slow_auto_update_notice.show()
        self._update_run_button_dirty_state()

    def _reset_auto_update_session(self):
        self._slow_auto_update_paused = False
        self._slow_auto_update_override = False
        checkbox = getattr(self, "auto_update_chk", None)
        if checkbox is not None:
            with QSignalBlocker(checkbox):
                checkbox.setChecked(getattr(self, "_auto_update_preference", True))
        notice = getattr(self, "slow_auto_update_notice", None)
        if notice is not None:
            notice.hide()
        self._update_run_button_dirty_state()

    def _mark_design_optimization_dirty(self, domain: str = "stock"):
        self._editor_input_revision = getattr(self, "_editor_input_revision", 0) + 1
        domain = str(domain or "stock").strip().casefold()
        if domain == "layout":
            self._reaction_layout_dirty = True
        elif domain == "count":
            self._stock_amounts_dirty = True
        else:
            self._stock_allocation_dirty = True
            self._reaction_layout_dirty = True
            self._stock_amounts_dirty = True
        self._design_optimization_dirty = bool(
            getattr(self, "_stock_allocation_dirty", False)
            or getattr(self, "_reaction_layout_dirty", False)
            or getattr(self, "_stock_amounts_dirty", False)
        )
        self._update_run_button_dirty_state()

    def _draft_is_dirty(self) -> bool:
        return bool(getattr(self, "_draft_dirty", False))

    def _refresh_draft_dirty_indicator(self):
        dirty = self._draft_is_dirty()
        base_title = "Experiment Design (v2)"
        try:
            self.setWindowTitle(f"{base_title} *" if dirty else base_title)
        except RuntimeError:
            pass
        save_button = getattr(self, "save_btn", None)
        if save_button is not None:
            save_button.setText("Save Draft *" if dirty else "Save Draft")
            save_button.setToolTip(
                "Save the current experiment design to disk."
                if dirty
                else "The current experiment design has no unsaved changes."
            )

    def _mark_draft_dirty(self):
        self._draft_dirty = True
        model = getattr(self, "model", None)
        if model is not None and hasattr(model, "unsaved_changes"):
            model.unsaved_changes = True
        self._refresh_draft_dirty_indicator()

    def _mark_draft_saved(self):
        self._draft_dirty = False
        model = getattr(self, "model", None)
        if model is not None and hasattr(model, "unsaved_changes"):
            model.unsaved_changes = False
        self._refresh_draft_dirty_indicator()

    def _reset_draft_dirty_from_model(self):
        self._draft_dirty = bool(
            getattr(getattr(self, "model", None), "unsaved_changes", False)
        )
        self._refresh_draft_dirty_indicator()

    def _mark_design_optimization_clean(self, result: dict | None = None):
        self._design_optimization_dirty = False
        self._stock_allocation_dirty = False
        self._reaction_layout_dirty = False
        self._stock_amounts_dirty = False
        self._last_optimization_result = result
        timer = getattr(self, "_auto_timer", None)
        if timer is not None:
            timer.stop()
        self._update_run_button_dirty_state()

    def _has_current_generated_design(self) -> bool:
        plans = getattr(self.model, "plans_per_option", None)
        if not plans:
            return False

        reactions_df = getattr(self.model, "_reactions_df", None)
        if reactions_df is not None:
            try:
                if not bool(getattr(reactions_df, "empty", True)):
                    return True
            except Exception:
                pass

        get_count = getattr(self.model, "get_number_of_reactions", None)
        if callable(get_count):
            try:
                return int(get_count() or 0) > 0
            except Exception:
                return False
        return False

    def _can_reuse_current_generated_design(self) -> bool:
        return (
            not bool(getattr(self, "_design_optimization_dirty", True))
            and self._has_current_generated_design()
        )

    def _schedule_auto_update(
        self,
        *_args,
        mark_dirty: bool = True,
        dirty_domain: str = "stock",
    ):
        if getattr(self, "_auto_update_suspended", False):
            return

        if self._gripper_edit_lock_is_active():
            timer = getattr(self, "_auto_timer", None)
            if timer is not None:
                timer.stop()
            return

        if mark_dirty:
            self._mark_design_optimization_dirty(dirty_domain)
            self._mark_draft_dirty()
            edit_guard = getattr(self, "_auto_edit_guard", None)
            if edit_guard is not None:
                edit_guard.note_edit()
            ui = getattr(self, "_optimization_ui", None)
            if ui is not None:
                ui.supersede()

        if (
            getattr(self, "_uploaded_design_active", False)
            and not getattr(self, "_design_optimization_dirty", True)
            and self._has_current_generated_design()
        ):
            return

        if not self._auto_update_enabled():
            timer = getattr(self, "_auto_timer", None)
            if timer is not None:
                timer.stop()
            if getattr(self, "_design_optimization_dirty", False):
                self._set_status(
                    "Experiment changes are pending. Press Recalculate Stocks to apply them.",
                    severity="info",
                )
            self._update_run_button_dirty_state()
            return

        guard = getattr(self, "_auto_edit_guard", None)
        if guard is not None and guard.defer_if_editing():
            message = "Changes pending. Leave this field or click Recalculate Stocks."
            # Avoid restyling every stock-table cell on each keystroke.
            if self.stock_table_status_lbl.text() != message:
                self._set_stock_table_stale(True, message)
            if getattr(self, "_optimization_ui", None) is None:
                self._optimization_progress.set_status(message)
            return

        # Debounce rapid edits
        timer = getattr(self, "_auto_timer", None)
        if timer is not None:
            timer.start()

    def _recompute_silent(self):
        if not self._auto_update_enabled():
            return
        guard = getattr(self, "_auto_edit_guard", None)
        if guard is not None and guard.defer_if_editing():
            return
        if optimization_job_manager().busy:
            return  # The edit guard resumes the latest request when settled.
        if (
            self._gripper_edit_lock_is_active()
            or self._model_execution_is_read_only(getattr(self, "model", None))
        ):
            return
        if (
            getattr(self, "_uploaded_design_active", False)
            and self._can_reuse_current_generated_design()
        ):
            return
        self._run_design_optimization_flow(
            automatic=True,
            show_failure_dialog=False,
            show_capacity_dialog=False,
            busy_message=(
                "Updating reactions and stock solutions... this may take a moment on "
                "Raspberry Pi."
            ),
            show_busy_dialog=False,
        )

    @staticmethod
    def _model_execution_is_read_only(model) -> bool:
        for getter_name in (
            "is_execution_design_locked",
            "is_read_only_legacy_execution",
        ):
            getter = getattr(model, getter_name, None)
            if callable(getter) and getter():
                return True
        return False

    @staticmethod
    def _model_authoritative_runtime_is_active(model) -> bool:
        getter = getattr(model, "is_authoritative_execution_runtime_active", None)
        return bool(callable(getter) and getter())

    @staticmethod
    def _execution_plan_state_text(model) -> str:
        getter = getattr(model, "get_execution_plan_snapshot", None)
        plan = getter() if callable(getter) else None
        state = getattr(plan, "state", None)
        return str(getattr(state, "value", state) or "").strip().casefold()

    @staticmethod
    def _dispense_review_message(intent):
        binding = intent.dispense
        result = binding.result
        count = result.print_completed
        return (f"Well {intent.well_id} • {intent.stock_id} • head {binding.printer_head_id}\n"
                f"{result.summary()} Stop reason — {result.reason}.\n\n"
                f"Record {count} pairs at {binding.effective_volume_nL:g} nL each "
                f"({count * binding.effective_volume_nL:g} nL estimated)? "
                f"With this calibration {result.requested - count} pairs will remain for this stock in this well. "
                "This may complete the experiment. Timer counts cannot prove liquid delivery. "
                "Cancel if delivery is suspect. No printing will start.")

    def _recovery_options(self, report):
        lifecycle = self._classify_editor_lifecycle()
        eligibility = lifecycle.get("eligibility", {})
        guidance = self._user_facing_eligibility_reason(eligibility, plan_state=report["state"])
        if report["state"] in {"aborted", "completed"} or report["status"] == "analysis_only":
            return f"{guidance} Counts are historical. No further printing is available.", None
        if report["review_intent"]:
            blocker = self.main_window.controller.dispense_review_blocker()
            guidance = "Delivery review available. " + eligibility["dispense_evidence"]
            if blocker:
                return f"{guidance} {blocker} Reopen this review when ready.", None
            guidance += " Verify the plate and head before accepting counts. Cancel if delivery is suspect."
        elif not eligibility.get("can_activate_runtime"):
            delivery = _delivery_guidance(self.main_window.controller, self.model, eligibility)
            if delivery:
                return f"{delivery} {eligibility.get('dispense_evidence', '')}".strip(), None
            return f"{guidance} Keep the original files together for inspection.", None
        elif self._model_authoritative_runtime_is_active(self.model):
            return ("This plate is loaded. Verify the stock, head and calibration before continuing "
                    "from the main window. Completed targets will be skipped."), None
        if not self.finish_btn.isEnabled():
            return f"{guidance} Return the head and resolve any editor locks before continuing.", None
        return f"{guidance} Loading or reviewing will not start printing.", lifecycle["action_text"]

    def _on_recovery(self):
        experiment = self.model
        try:
            report = experiment.execution_recovery_report()
            guidance, action = self._recovery_options(report)

            def export():
                name = f"recovery-{report['plan_id']}-r{report['revision']}.json"
                path, _ = QFileDialog.getSaveFileName(
                    dialog, "Export recovery report", str(Path.home() / name), "JSON (*.json)",
                    options=QFileDialog.DontConfirmOverwrite)
                if not path:
                    return
                try:
                    experiment.export_execution_recovery(path, report)
                    self._set_status("Recovery report exported.", severity="success")
                except Exception as exc:
                    QMessageBox.warning(dialog, "Could not export recovery report", str(exc))

            dialog = ExecutionRecoveryDialog(self, report, guidance, action, export)
            try:
                requested = dialog.exec() == QDialog.Accepted
            finally:
                dialog.deleteLater()
            if not requested or not action:
                return
            if (experiment is not self.model or experiment.execution_recovery_report() != report
                    or self._recovery_options(report)[1] != action):
                raise RuntimeError("The experiment or machine state changed. Reopen Recovery and History.")
            # Reuse the ordinary gated handoff and the separate, default-cancel
            # confirmation for the exact receipt. This never initiates printing.
            self._on_finish()
        except Exception as exc:
            QMessageBox.warning(self, "Recovery unavailable", str(exc))

    def _confirm_dispense_review(self, intent):
        box = QMessageBox(self)
        box.setWindowTitle("Review interrupted dispense")
        box.setTextFormat(Qt.PlainText)
        box.setText(self._dispense_review_message(intent))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes

    @staticmethod
    def _user_facing_eligibility_reason(
        eligibility: Mapping[str, Any] | None,
        *,
        plan_state: str = "",
    ) -> str:
        eligibility = dict(eligibility or {})
        status = str(eligibility.get("status") or "").strip().casefold()
        state = str(plan_state or "").strip().casefold()
        if status == "ready_to_start":
            return "This experiment has not started and is ready to load."
        if status == "ready_to_resume":
            return "This experiment is ready to continue printing from its saved progress."
        if status == "repairable_checkpoint":
            return "The saved progress can be recovered when this experiment is loaded."
        if status == "blocked_uncertain_checkpoint":
            return "The saved command boundary is uncertain. Keep the plate on hold. Printing is blocked."
        if status == "blocked_missing_checkpoint":
            return (
                "Saved progress is incomplete, so this experiment cannot be resumed "
                "safely."
            )
        if status == "blocked_checkpoint_reference":
            return (
                "The saved progress does not match this version of the experiment. "
                "Printing is unavailable."
            )
        if status == "blocked_ambiguous_intent":
            if eligibility.get("dispense_evidence"):
                guidance = ("Complete machine recovery and homing before review."
                            if eligibility.get("review_dispense")
                            else "Delivery remains uncertain. Printing is blocked to prevent duplicate dispensing.")
                return f"{eligibility['dispense_evidence']} {guidance}"
            return (
                "The app cannot determine whether some droplets were printed. Printing "
                "is unavailable to prevent duplicate dispensing."
            )
        if status == "blocked_checkpoint_progress":
            return (
                "The saved progress does not match the experiment data. Printing is "
                "unavailable."
            )
        if status == "complete" or state == "completed":
            return "This experiment is complete and can be viewed."
        if state == "aborted":
            return "This experiment was stopped and cannot be resumed. Keep the original for inspection."
        if status == "analysis_only":
            reason = str(eligibility.get("reason") or "").casefold()
            if "migrated" in reason or "legacy" in reason:
                return (
                    "This older experiment can be viewed, but it cannot be used for "
                    "printing."
                )
            return "This experiment can be viewed, but it cannot be used for printing."
        if status.startswith("blocked") or status == "blocked":
            return (
                "The saved experiment data could not be validated. Printing is "
                "unavailable."
            )
        return "This experiment cannot currently be loaded for printing."

    def _classify_editor_lifecycle(self) -> dict[str, Any]:
        locked = self._model_execution_is_read_only(self.model)
        runtime_active = self._model_authoritative_runtime_is_active(self.model)
        eligibility_getter = getattr(
            self.model, "get_execution_resume_eligibility", None
        )
        eligibility = (
            eligibility_getter() if callable(eligibility_getter) else None
        ) or {}
        plan_state = self._execution_plan_state_text(self.model)

        # Eligibility is intentionally secondary to the design lock. An editable
        # PREPARED design may also be ready_to_start, but still needs finalization
        # after any editor changes.
        if not locked:
            return {
                "state": "editable",
                "action_text": self.ACTION_FINALIZE_DESIGN,
                "action_enabled": True,
                "banner_text": "",
                "plan_state": plan_state,
                "eligibility": dict(eligibility),
            }

        delivery = _delivery_guidance(getattr(self.main_window, "controller", None), self.model, eligibility)
        if delivery and not eligibility.get("review_dispense"):
            return {
                "state": "locked_execution", "action_text": self.ACTION_EXECUTION_LOCKED,
                "action_enabled": False, "plan_state": plan_state, "eligibility": dict(eligibility),
                "banner_text": delivery,
            }
        if runtime_active and not eligibility.get("dispense_evidence"):
            return {
                "state": "runtime_loaded",
                "action_text": self.ACTION_EXECUTION_LOADED,
                "action_enabled": False,
                "banner_text": self.ACTIVE_EXECUTION_BANNER,
                "plan_state": plan_state,
                "eligibility": dict(eligibility),
            }

        can_view_legacy_getter = getattr(
            self.model, "can_view_legacy_execution", None
        )
        can_view_legacy = bool(
            callable(can_view_legacy_getter) and can_view_legacy_getter()
        )
        if can_view_legacy:
            completed = plan_state == "completed"
            return {
                "state": (
                    "completed_view_available"
                    if completed
                    else "legacy_view_available"
                ),
                "action_text": (
                    self.ACTION_VIEW_COMPLETED_EXECUTION
                    if completed
                    else self.ACTION_VIEW_OLDER_EXPERIMENT
                ),
                "action_enabled": True,
                "banner_text": (
                    "This completed experiment is locked and read-only. Select View "
                    "Completed Experiment to display the saved plate, stock solutions, "
                    "wells, and final progress. Printing cannot be started or resumed. "
                    "Select Create Editable Copy to change the experiment settings."
                    if completed
                    else (
                        "This older experiment is locked and read-only. Select View "
                        "Older Experiment to display the saved plate, stock solutions, "
                        "wells, and recorded progress. Printing cannot be started or "
                        "resumed. Select Create Editable Copy to change the experiment "
                        "settings."
                    )
                ),
                "plan_state": plan_state,
                "eligibility": dict(eligibility),
            }

        can_view_completed_getter = getattr(
            self.model, "can_view_completed_execution", None
        )
        can_view_completed = bool(
            plan_state == "completed"
            and callable(can_view_completed_getter)
            and can_view_completed_getter()
            and eligibility.get("status") == "analysis_only"
            and not eligibility.get("can_activate_runtime")
            and not eligibility.get("can_start_hardware")
            and not eligibility.get("can_resume_hardware")
        )
        if can_view_completed:
            return {
                "state": "completed_view_available",
                "action_text": self.ACTION_VIEW_COMPLETED_EXECUTION,
                "action_enabled": True,
                "banner_text": (
                    "This completed experiment is locked and read-only. Select View "
                    "Completed Experiment to display the saved plate, reagents, wells, "
                    "and final progress. Printing cannot be started or resumed. Select "
                    "Create Editable Copy to change the experiment settings."
                ),
                "plan_state": plan_state,
                "eligibility": dict(eligibility),
            }

        if eligibility.get("review_dispense"):
            return {
                "state": "saved_execution", "action_text": "Review interrupted dispense",
                "action_enabled": True, "plan_state": plan_state, "eligibility": dict(eligibility),
                "banner_text": f"{delivery} {eligibility.get('dispense_evidence', '')}",
            }
        can_activate = bool(eligibility.get("can_activate_runtime"))
        if can_activate:
            return {
                "state": "saved_execution",
                "action_text": self.ACTION_LOAD_EXECUTION,
                "action_enabled": True,
                "banner_text": (
                    "This saved experiment is locked and read-only. Select Load "
                    "Experiment to restore its saved setup and progress. Printing will "
                    "not start or resume automatically. Select Create Editable Copy to "
                    "change the experiment settings."
                ),
                "plan_state": plan_state,
                "eligibility": dict(eligibility),
            }

        unavailable_reason = self._user_facing_eligibility_reason(
            eligibility,
            plan_state=plan_state,
        )
        return {
            "state": "locked_execution",
            "action_text": self.ACTION_EXECUTION_LOCKED,
            "action_enabled": False,
            "banner_text": (
                "This saved experiment is locked and read-only. "
                f"{unavailable_reason} Select Create Editable Copy to change the "
                "experiment settings."
            ),
            "plan_state": plan_state,
            "eligibility": dict(eligibility),
        }

    def _refresh_editor_lifecycle_state(self) -> dict[str, Any]:
        lifecycle = self._classify_editor_lifecycle()
        recovery = getattr(self, "recovery_btn", None)
        if recovery is not None:
            recovery.setVisible(bool(lifecycle.get("eligibility")) and lifecycle["state"] != "editable")
        finish_btn = getattr(self, "finish_btn", None)
        if finish_btn is not None:
            finish_btn.setText(lifecycle["action_text"])
            finish_btn.setEnabled(bool(lifecycle["action_enabled"]))
            if lifecycle["state"] == "completed_view_available":
                finish_btn.setToolTip(
                    "Display the completed experiment and its final progress read-only."
                )
            elif lifecycle["state"] == "legacy_view_available":
                finish_btn.setToolTip(
                    "Display the older experiment and its recorded progress read-only."
                )
            elif lifecycle["state"] == "saved_execution":
                finish_btn.setToolTip(
                    "Restore the saved experiment setup and progress. Printing will not "
                    "start or resume automatically."
                )
            elif lifecycle["state"] == "editable":
                finish_btn.setToolTip(
                    "Save this experiment and load it into the main window. Printing "
                    "will not start automatically."
                )
            else:
                finish_btn.setToolTip(lifecycle["banner_text"])

        banner = getattr(self, "lifecycle_banner", None)
        if banner is not None:
            banner.setText(lifecycle["banner_text"])
            banner.setVisible(bool(lifecycle["banner_text"]))
            banner.setToolTip(lifecycle["banner_text"])
        return lifecycle

    def _resolve_current_persisted_design_source(
        self,
    ) -> tuple[Path | None, Path | None, str | None]:
        # Lock-state refreshes only need file availability. Parsing the full
        # design here stalls the GUI for large uploaded experiments. Validate
        # contents when the copy is requested, before submitting any work.
        source_file_raw = getattr(self.model, "experiment_file_path", None)
        source_dir_raw = getattr(self.model, "experiment_dir_path", None)
        if not source_file_raw or not source_dir_raw:
            return (
                None,
                None,
                "Create or load an experiment before making an editable copy.",
            )
        try:
            source_file = Path(source_file_raw).resolve()
            source_dir = Path(source_dir_raw).resolve()
        except (OSError, TypeError, ValueError) as exc:
            return None, None, f"The current experiment location is invalid: {exc}"

        expected_file = (source_dir / "experiment_design.json").resolve()
        if source_file != expected_file:
            return (
                None,
                None,
                "The current experiment file and folder do not identify the same experiment.",
            )
        if not source_dir.is_dir() or not source_file.is_file():
            return (
                None,
                None,
                "The current experiment file is not available.",
            )
        return source_file, source_dir, None

    def _refresh_editable_copy_availability(self) -> None:
        button = getattr(self, "duplicate_btn", None)
        if button is None:
            return
        _source_file, _source_dir, error = (
            self._resolve_current_persisted_design_source()
        )
        available = error is None
        button.setEnabled(available)
        button.setToolTip(
            "Create a new editable experiment from the currently loaded experiment."
            if available
            else str(error)
        )

    def _load_factors_into_table(self):
        """Populate the reagent table from the model's current factors (if any)."""
        previous_suspended = getattr(self, "_auto_update_suspended", False)
        self._auto_update_suspended = True
        self._loading_reagent_table = True
        self.reagent_table.setUpdatesEnabled(False)
        try:
            self._clear_reagent_rows()
            # Additives
            for f in getattr(self.model, "factors", []):
                if f.kind == "additive":
                    o = f.options[0]
                    self._add_reagent_row(
                        name=o.name,
                        group=self.GROUP_ADDITIVE,
                        targets=", ".join(str(x) for x in o.targets),
                        units=o.units,
                        droplet_nL=o.droplet_nL,
                        starting_conc=getattr(o, "starting_conc", 0.0),
                        forced_stock_conc=getattr(o, "forced_stock_conc", None),
                        forced_stock_concs=getattr(o, "forced_stock_concs", None),
                        max_stock_conc=getattr(o, "max_stock_conc", None),
                        reagent_id=getattr(o, "reagent_id", None),
                        reagent_display_name=getattr(o, "reagent_display_name", None),
                        intended_head_type_id=getattr(o, "intended_head_type_id", None),
                        intended_head_type_display_name=getattr(o, "intended_head_type_display_name", None),
                        printing_mode=getattr(o, "printing_mode", None),
                    )
            # Choice groups
            for f in getattr(self.model, "factors", []):
                if f.kind == "choice":
                    self.choice_groups.add(f.name)
                    for o in f.options:
                        self._add_reagent_row(
                            name=o.name,
                            group=f.name,
                            targets=", ".join(str(x) for x in o.targets),
                            units=o.units,
                            droplet_nL=o.droplet_nL,
                            starting_conc=getattr(o, "starting_conc", 0.0),
                            forced_stock_conc=getattr(o, "forced_stock_conc", None),
                            forced_stock_concs=getattr(o, "forced_stock_concs", None),
                            max_stock_conc=getattr(o, "max_stock_conc", None),
                            reagent_id=getattr(o, "reagent_id", None),
                            reagent_display_name=getattr(o, "reagent_display_name", None),
                            intended_head_type_id=getattr(o, "intended_head_type_id", None),
                            intended_head_type_display_name=getattr(o, "intended_head_type_display_name", None),
                            printing_mode=getattr(o, "printing_mode", None),
                        )
        finally:
            self._loading_reagent_table = False
            self.reagent_table.setUpdatesEnabled(True)
            self._auto_update_suspended = previous_suspended
        self._sync_reagent_tables_geometry()

    def _design_busy_widgets(self) -> list[Any]:
        return [
            getattr(self, "run_btn", None),
            getattr(self, "finish_btn", None),
            getattr(self, "recovery_btn", None),
            getattr(self, "save_btn", None),
            getattr(self, "upload_design_btn", None),
            getattr(self, "reset_upload_btn", None),
            getattr(self, "unique_conditions_btn", None),
            getattr(self, "preview_reactions_btn", None),
            getattr(self, "add_reagent_btn", None),
            getattr(self, "well_selection_btn", None),
            getattr(self, "auto_update_chk", None),
            getattr(self, "randomization_options_row", None),
            getattr(self, "subset_design_options_row", None),
            getattr(self, "new_btn", None),
            getattr(self, "load_btn", None),
        ]

    def _current_additional_condition_column_specs(self) -> List[Dict[str, Any]]:
        specs: List[Dict[str, Any]] = []
        seen: Set[Tuple[str, Optional[str]]] = set()

        def add_spec(key: Tuple[str, Optional[str]], label: str, units: str = "", *, missing: bool = False):
            norm_key = (str(key[0]).strip(), None if key[1] in (None, "") else str(key[1]).strip())
            if not norm_key[0] or norm_key in seen:
                return
            seen.add(norm_key)
            specs.append({
                "key": norm_key,
                "label": str(label or self._key_label(norm_key)),
                "units": str(units or ""),
                "missing": bool(missing),
            })

        for factor in getattr(self.model, "factors", []) or []:
            factor_name = str(getattr(factor, "name", "") or "").strip()
            if not factor_name:
                continue
            options = list(getattr(factor, "options", []) or [])
            if getattr(factor, "kind", "") == "additive":
                if not options:
                    continue
                option = options[0]
                add_spec(
                    (factor_name, None),
                    factor_name,
                    getattr(option, "units", "") or "",
                )
                continue
            if getattr(factor, "kind", "") == "choice":
                for option in options:
                    option_name = str(getattr(option, "name", "") or "").strip()
                    if not option_name:
                        continue
                    add_spec(
                        (factor_name, option_name),
                        f"{factor_name}/{option_name}",
                        getattr(option, "units", "") or "",
                    )

        getter = getattr(self.model, "get_additional_conditions", None)
        conditions = getter() if callable(getter) else []
        for condition in conditions or []:
            for key in (getattr(condition, "targets", {}) or {}).keys():
                if not isinstance(key, (list, tuple)) or len(key) < 2:
                    continue
                norm_key = (str(key[0]).strip(), None if key[1] in (None, "") else str(key[1]).strip())
                if norm_key in seen or not norm_key[0]:
                    continue
                add_spec(norm_key, f"Missing: {self._key_label(norm_key)}", "", missing=True)
        return specs

    def _additional_conditions_counts(self) -> Tuple[int, int]:
        getter = getattr(self.model, "get_additional_conditions", None)
        conditions = list(getter() if callable(getter) else [])
        expanded = 0
        for condition in conditions:
            try:
                expanded += max(1, int(getattr(condition, "replicates", 1) or 1))
            except Exception:
                expanded += 1
        return len(conditions), int(expanded)

    def _update_unique_conditions_button_label(self):
        button = getattr(self, "unique_conditions_btn", None)
        if button is None:
            return
        count, expanded = self._additional_conditions_counts()
        if count:
            button.setText(f"Additional Conditions ({count})...")
            button.setToolTip(
                f"{count} additional condition(s), producing {expanded} additional "
                "reaction(s) after replicates."
            )
        else:
            button.setText("Additional Conditions...")
            button.setToolTip(
                "Add conditions that produce extra reactions beyond the main design."
            )

    def _on_unique_conditions(self):
        if getattr(self, "_editing_locked_by_gripper", False):
            self._set_status("Design is view-only while a printer head is loaded in the gripper.")
            return
        if getattr(self, "_progress_protected", False):
            self._set_status(getattr(self, "_progress_lock_status_message", "Design is view-only."))
            return
        if self._manual_assignments_active():
            self._set_status(
                "Additional conditions are unavailable when imported well assignments "
                "control the layout."
            )
            return

        self._rebuild_model_from_table()
        column_specs = self._current_additional_condition_column_specs()
        getter = getattr(self.model, "get_additional_conditions", None)
        conditions = getter() if callable(getter) else []
        dialog = AdditionalConditionsDialog(column_specs, conditions, self)
        if dialog.exec() != QDialog.Accepted:
            return

        setter = getattr(self.model, "set_additional_conditions", None)
        if callable(setter):
            setter(dialog.get_conditions())
        self._update_unique_conditions_button_label()
        self._schedule_auto_update()
        self._refresh_all_lock_states()

    def _ensure_reaction_preview_current(self) -> bool:
        if self._reject_duplicate_reagent_labels(show_dialog=True) is not None:
            return False
        if self._manual_assignments_active() and not self._can_reuse_current_generated_design():
            message = (
                "Reaction preview requires a current generated design when explicit "
                "well assignments are active."
            )
            self._set_status(message, severity="error")
            return False

        if self._can_reuse_current_generated_design():
            return True

        ok, _res = self._run_design_optimization_flow(
            show_failure_dialog=True,
            failure_title="Could not update reactions and stock solutions",
            show_capacity_dialog=False,
            busy_message=(
                "Updating reactions and stock solutions before preview... this "
                "may take a moment on Raspberry Pi."
            ),
        )
        if ok:
            return True
        return bool(_res and _res.get("best") and self._has_current_generated_design())

    def _reaction_preview_dataframe(self) -> pd.DataFrame:
        getter = getattr(self.model, "get_reaction_preview_dataframe", None)
        if not callable(getter):
            return pd.DataFrame()
        return getter()

    def _on_preview_reactions(self):
        if self._reject_duplicate_reagent_labels(show_dialog=True) is not None:
            return
        if self._manual_assignments_active() and not self._can_reuse_current_generated_design():
            self._set_status(
                "Reaction preview requires a current generated design when explicit well assignments are active.",
                severity="error",
            )
            return
        if self._can_reuse_current_generated_design():
            self._show_current_reaction_preview()
        else:
            self._run_design_optimization_flow(
                show_failure_dialog=True, on_complete=self._show_current_reaction_preview,
                failure_title="Could not update reactions and stock solutions",
            )

    def _show_current_reaction_preview(self):
        preview_df = self._reaction_preview_dataframe()
        dialog = ReactionPreviewDialog(preview_df, self)
        dialog.exec()

    def _on_upload_design(self):
        """Launch a feasibility wizard for explicit reaction designs."""
        printed_volume = (
            float(self.v_spin.value())
            if hasattr(self, "v_spin") and self.v_spin is not None
            else float(getattr(self.model, "metadata", {}).get("target_reaction_volume_nL", 2000.0))
        )
        final_volume = (
            float(self.final_v_spin.value())
            if hasattr(self, "final_v_spin") and self.final_v_spin is not None
            else float(getattr(self.model, "metadata", {}).get("final_reaction_volume_nL", printed_volume))
        )
        printed_volume_tolerance = (
            float(self.volume_tolerance_spin.value())
            if hasattr(self, "volume_tolerance_spin") and self.volume_tolerance_spin is not None
            else float(getattr(self.model, "metadata", {}).get("printed_volume_tolerance_nL", 50.0))
        )
        allow_two = (
            bool(self.allow_two_chk.isChecked())
            if hasattr(self, "allow_two_chk") and self.allow_two_chk is not None
            else bool(getattr(self.model, "metadata", {}).get("allow_two_stock_solutions", False))
        )
        wizard = ExperimentImportWizard(
            self.model,
            self,
            printed_volume_nL=printed_volume,
            printed_volume_tolerance_nL=printed_volume_tolerance,
            final_volume_nL=final_volume,
            allow_two=allow_two,
        )
        if wizard.exec() != QDialog.Accepted:
            return

        payload = wizard.get_apply_payload()
        df = payload.get("design_df")
        if df is None or df.empty:
            return

        # Push into the model – this will rebuild factors and uploaded reactions.
        # We default to same droplet volume and units assumptions used elsewhere.
        if not self._validate_uploaded_design_well_assignments(df):
            return

        QTimer.singleShot(0, lambda payload=payload: self._apply_uploaded_design_payload(payload))

    def _apply_uploaded_design_payload(self, payload: Mapping[str, Any]):
        df = payload.get("design_df")
        if df is None or df.empty:
            return

        if (optimization_job_manager().busy or self._gripper_edit_lock_is_active()
                or self._model_execution_is_read_only(self.model)):
            return False, {"reason": "The experiment is unavailable for import."}
        metadata = self._metadata_options_from_controls()
        metadata.update(
            target_reaction_volume_nL=float(payload.get("printed_volume_nL", self.v_spin.value())),
            final_reaction_volume_nL=float(payload.get("final_volume_nL", self.final_v_spin.value())),
            printed_volume_tolerance_nL=float(payload.get("printed_volume_tolerance_nL", self.volume_tolerance_spin.value())),
            allow_two_stock_solutions=bool(payload.get("allow_two", self.allow_two_chk.isChecked())),
        )
        available, _ = self._available_wells_for_selected_plate(
            imported_well_ids=self.model.extract_uploaded_design_well_ids_from_dataframe(df) or [],
        )
        self._set_stock_table_stale(True, "Applying imported formulations…")
        self._set_status("Applying imported formulations…")

        def finished(outcome):
            if outcome.status != "succeeded" or not outcome.result.get("best"):
                self._mark_design_optimization_dirty()
                message = outcome.error or outcome.result.get("reason") or "Import canceled. Previous design retained."
                self._set_status(message, severity=(
                    "info" if outcome.status in ("cancelled", "superseded") else "error"
                ))
                return False, {"reason": message, "status": outcome.status}
            self._reset_auto_update_session()
            self._uploaded_design_active = True
            self._uploaded_design_path = payload.get("source_path")
            with (QSignalBlocker(self.v_spin), QSignalBlocker(self.final_v_spin),
                  QSignalBlocker(self.volume_tolerance_spin), QSignalBlocker(self.allow_two_chk)):
                self.v_spin.setValue(metadata["target_reaction_volume_nL"])
                self.final_v_spin.setValue(metadata["final_reaction_volume_nL"])
                self.volume_tolerance_spin.setValue(metadata["printed_volume_tolerance_nL"])
                self.allow_two_chk.setChecked(metadata["allow_two_stock_solutions"])
            self.choice_groups = set()
            self._load_factors_into_table()
            self._update_unique_conditions_button_label()
            self._mark_draft_dirty()
            ok, result = self._complete_design_optimization_flow(
                outcome.result, refresh_lock_states=True,
            )
            return ok, result

        return _submit_optimization_ui_job(
            self, "import_apply", dict(payload=payload, metadata=metadata,
                                       allow_two=metadata["allow_two_stock_solutions"],
                                       available_wells=available),
            self._design_busy_widgets(), self._set_status, self._refresh_all_lock_states,
            finished, lambda: not self._gripper_edit_lock_is_active()
                              and not self._model_execution_is_read_only(self.model),
        )

    def _validate_uploaded_design_well_assignments(self, df) -> bool:
        extract_well_ids = getattr(self.model, "extract_uploaded_design_well_ids_from_dataframe", None)
        if not callable(extract_well_ids):
            return True

        uploaded_well_ids = extract_well_ids(df)
        if not uploaded_well_ids:
            return True

        well_plate = getattr(getattr(self.main_window, "model", None), "well_plate", None)
        if well_plate is None:
            return True

        selected_plate_name = None
        if hasattr(self, "plate_format_combo") and self.plate_format_combo is not None:
            selected_plate_name = self.plate_format_combo.currentText().strip() or None

        try:
            well_plate.validate_explicit_well_ids(
                uploaded_well_ids,
                plate_name=selected_plate_name or None,
                excluded_wells=getattr(well_plate, "excluded_wells", set()),
            )
        except ValueError as e:
            message = str(e)
            self._set_status(message, severity="error")
            QMessageBox.warning(self, "Invalid well assignments", message)
            return False

        return True

    def _on_reset_uploaded_design(self):
        if not self._uploaded_design_active and not self.model.has_uploaded_design():
            return

        resp = QMessageBox.question(
            self,
            "Clear Imported Design",
            "This removes the imported reactions, all reagent rows, additional conditions, "
            "and calculated stock solutions. Experiment name, plate, and volume settings "
            "will remain. This cannot be undone. Continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if resp != QMessageBox.Yes:
            return

        timer = getattr(self, "_auto_timer", None)
        if timer is not None:
            timer.stop()
        previous_suspended = getattr(self, "_auto_update_suspended", False)
        self._auto_update_suspended = True
        try:
            self.model.clear_uploaded_design()
            self._reset_auto_update_session()
            self._uploaded_design_active = False
            self._uploaded_design_path = None
            self.choice_groups = set()
            self._load_factors_into_table()
            self._update_unique_conditions_button_label()
            self._refresh_stock_table()
            self._update_summary_labels(total_reactions=0, worst_nonfill_nL=0.0)
            self._clear_target_color_state()
            self._set_stock_table_stale(False, "")
            self._design_optimization_dirty = False
            self._stock_allocation_dirty = False
            self._reaction_layout_dirty = False
            self._stock_amounts_dirty = False
            self._last_optimization_result = None
            self._update_run_button_dirty_state()
        finally:
            self._auto_update_suspended = previous_suspended

        self._refresh_all_lock_states()
        self._mark_draft_dirty()
        self._set_tip("")
        self._set_status(
            "Imported design cleared. Add reagents or import another design.",
            severity="success",
        )

    def _manual_assignments_active(self) -> bool:
        """
        Return True if the ExperimentModel currently has explicit
        well assignments (manual layout) configured.
        """
        em = self.model
        try:
            if hasattr(em, "has_explicit_well_assignments") and callable(em.has_explicit_well_assignments):
                return bool(em.has_explicit_well_assignments())
            wells = getattr(em, "_uploaded_well_ids", None)
            return bool(wells)
        except Exception:
            return False

    def _apply_manual_assignment_lock_state(self):
        """
        When explicit well assignments are present:
          - Force replicates to 0 in the UI and disable the spinbox.
          - Disable randomize checkbox.
          - Disable random seed spinbox (regardless of randomize state).
        """
        active = self._manual_assignments_active()

        # Replicates spin: when manual layout is active, force 1 and lock.
        if hasattr(self, "rep_spin") and self.rep_spin is not None:
            blocker = QSignalBlocker(self.rep_spin)
            if active:
                # Allow 1 in the spinbox so it matches metadata
                if self.rep_spin.minimum() != 1:
                    self.rep_spin.setMinimum(1)
                if self.rep_spin.value() != 1:
                    self.rep_spin.setValue(1)
                self.rep_spin.setEnabled(False)
            else:
                # Restore normal behavior
                if self.rep_spin.minimum() != 1:
                    self.rep_spin.setMinimum(1)
                self.rep_spin.setEnabled(True)

        # Randomize checkbox
        if hasattr(self, "randomize_chk") and self.randomize_chk is not None:
            self.randomize_chk.setEnabled(not active)

        if hasattr(self, "start_col_spin") and self.start_col_spin is not None:
            self.start_col_spin.setEnabled(not active)
        if hasattr(self, "start_row_spin") and self.start_row_spin is not None:
            self.start_row_spin.setEnabled(not active)
        if hasattr(self, "plate_format_combo") and self.plate_format_combo is not None:
            self.plate_format_combo.setEnabled(not active)
        if hasattr(self, "well_selection_btn") and self.well_selection_btn is not None:
            self.well_selection_btn.setEnabled(not active)
        self._update_well_selection_summary()
        if hasattr(self, "unique_conditions_btn") and self.unique_conditions_btn is not None:
            self.unique_conditions_btn.setEnabled(not active)
        preview_enabled = (not active) or self._can_reuse_current_generated_design()
        for attr_name in ("preview_reactions_btn",):
            widget = getattr(self, attr_name, None)
            if widget is not None:
                widget.setEnabled(preview_enabled)
        self._refresh_conditional_design_option_states()

    def _is_gripper_loaded(self) -> bool:
        try:
            return self.main_window.model.rack_model.get_gripper_printer_head() is not None
        except Exception:
            return False

    def _gripper_edit_lock_is_active(self) -> bool:
        return bool(
            getattr(self, "_editing_locked_by_gripper", False)
            or self._is_gripper_loaded()
        )

    def _refresh_all_lock_states(self):
        self._apply_default_edit_state()
        self._apply_uploaded_design_mode_to_ui(active=self._uploaded_design_active)
        self._apply_manual_assignment_lock_state()
        self._apply_progress_edit_lock_state()
        self._apply_execution_edit_lock_state()
        lifecycle = self._refresh_editor_lifecycle_state()
        self._refresh_editable_copy_availability()
        self._apply_gripper_edit_lock_state(lifecycle=lifecycle)
        self._refresh_conditional_design_option_states()

        ui = getattr(self, "_optimization_ui", None)
        if ui is not None:
            for widget, _ in ui.states:
                widget.setEnabled(False)

    def _refresh_conditional_design_option_states(self, *_args):
        for checkbox_name, label_name, spin_name in (
            ("randomize_chk", "random_seed_lbl", "random_seed_spin"),
            ("subset_chk", "reduction_factor_lbl", "reduction_spin"),
        ):
            checkbox = getattr(self, checkbox_name, None)
            label = getattr(self, label_name, None)
            spin = getattr(self, spin_name, None)
            enabled = bool(
                checkbox is not None
                and checkbox.isEnabled()
                and checkbox.isChecked()
            )
            if label is not None:
                label.setEnabled(enabled)
            if spin is not None:
                spin.setEnabled(enabled)

    def _apply_uploaded_design_mode_to_ui(self, active: bool):
        self._uploaded_design_active = bool(active)

        self.add_reagent_btn.setEnabled(not active)
        self._update_import_design_button_layout(active)
        reset_button = getattr(self, "reset_upload_btn", None)
        if reset_button is not None:
            reset_button.setVisible(active)
        self.subset_chk.setEnabled(not active)

        lock_cols = {
            self.COL_STOCK_LABEL,
            self.COL_GROUP,
            self.COL_TARGETS,
            self.COL_UNITS,
            self.COL_DELETE,
        }

        for _row, col, w in self._iter_reagent_widgets():
            if col in lock_cols:
                if isinstance(w, QLineEdit):
                    w.setReadOnly(active)
                elif isinstance(w, QComboBox):
                    w.setEnabled(not active)
                elif isinstance(w, QPushButton):
                    w.setEnabled(not active)
                else:
                    w.setEnabled(not active)
            else:
                if isinstance(w, QLineEdit):
                    w.setReadOnly(False)
                else:
                    w.setEnabled(True)
        self._refresh_conditional_design_option_states()

    def _apply_gripper_edit_lock_state(self, *, lifecycle=None):
        self._editing_locked_by_gripper = self._is_gripper_loaded()
        locked = self._editing_locked_by_gripper
        duplicate_button = getattr(self, "duplicate_btn", None)
        copy_available_without_gripper = bool(
            locked
            and duplicate_button is not None
            and duplicate_button.isEnabled()
        )

        mutating_controls = [
            "exp_name_edit",
            "add_reagent_btn",
            "upload_design_btn",
            "reset_upload_btn",
            "unique_conditions_btn",
            "preview_reactions_btn",
            "run_btn",
            "new_btn",
            "save_btn",
            "load_btn",
            "duplicate_btn",
            "finish_btn",
            "auto_update_chk",
            "rep_spin",
            "v_spin",
            "final_v_spin",
            "volume_tolerance_spin",
            "fill_name_edit",
            "fill_mode_combo",
            "fill_dv_spin",
            "allow_two_chk",
            "allow_avoidable_grouping_chk",
            "randomize_chk",
            "random_seed_spin",
            "subset_chk",
            "reduction_spin",
            "start_col_spin",
            "start_row_spin",
            "plate_format_combo",
            "well_selection_btn",
        ]
        for attr_name in mutating_controls:
            widget = getattr(self, attr_name, None)
            if widget is not None and locked:
                widget.setEnabled(False)

        if locked:
            timer = getattr(self, "_auto_timer", None)
            if timer is not None:
                timer.stop()
            name_edit = getattr(self, "exp_name_edit", None)
            if name_edit is not None:
                name_edit.setReadOnly(True)
            if copy_available_without_gripper:
                duplicate_button.setToolTip(self.GRIPPER_COPY_BLOCKED_GUIDANCE)

        if hasattr(self, "reagent_table") and self.reagent_table is not None:
            for _row, _col, w in self._iter_reagent_widgets():
                if isinstance(w, QLineEdit):
                    if locked:
                        w.setReadOnly(True)
                elif locked:
                    w.setEnabled(False)

        if locked:
            if lifecycle is None:
                lifecycle = self._classify_editor_lifecycle()
            banner = getattr(self, "lifecycle_banner", None)
            if (
                lifecycle.get("state") == "editable"
                and not getattr(self, "_progress_protected", False)
            ):
                if banner is not None:
                    banner.setText(self.GRIPPER_LOCK_BANNER)
                    banner.setVisible(True)
                    banner.setToolTip(self.GRIPPER_LOCK_BANNER)
            elif copy_available_without_gripper and banner is not None:
                base_text = str(lifecycle.get("banner_text") or "").strip()
                if not base_text and getattr(self, "_progress_protected", False):
                    base_text = str(
                        getattr(self, "_progress_lock_status_message", "") or ""
                    ).strip()
                if base_text:
                    combined_text = (
                        base_text
                        if self.GRIPPER_COPY_BLOCKED_GUIDANCE in base_text
                        else f"{base_text} {self.GRIPPER_COPY_BLOCKED_GUIDANCE}"
                    )
                    banner.setText(combined_text)
                    banner.setVisible(True)
                    banner.setToolTip(combined_text)
            self._set_status(self.GRIPPER_LOCK_STATUS)
        elif hasattr(self, "status_lbl") and self.status_lbl is not None:
            if self.status_lbl.text() == self.GRIPPER_LOCK_STATUS:
                self._set_status("")

    def _apply_default_edit_state(self):
        baseline_controls = [
            "exp_name_edit",
            "add_reagent_btn",
            "upload_design_btn",
            "reset_upload_btn",
            "unique_conditions_btn",
            "preview_reactions_btn",
            "run_btn",
            "new_btn",
            "save_btn",
            "load_btn",
            "duplicate_btn",
            "finish_btn",
            "auto_update_chk",
            "rep_spin",
            "v_spin",
            "final_v_spin",
            "volume_tolerance_spin",
            "fill_name_edit",
            "fill_mode_combo",
            "fill_dv_spin",
            "allow_two_chk",
            "allow_avoidable_grouping_chk",
            "randomize_chk",
            "random_seed_spin",
            "subset_chk",
            "reduction_spin",
            "start_col_spin",
            "start_row_spin",
            "well_selection_btn",
        ]
        for attr_name in baseline_controls:
            widget = getattr(self, attr_name, None)
            if widget is not None:
                widget.setEnabled(True)

        if hasattr(self, "exp_name_edit") and self.exp_name_edit is not None:
            self.exp_name_edit.setReadOnly(False)

        self._refresh_conditional_design_option_states()

        if hasattr(self, "reagent_table") and self.reagent_table is not None:
            for _row, _col, w in self._iter_reagent_widgets():
                if isinstance(w, QLineEdit):
                    w.setReadOnly(False)
                else:
                    w.setEnabled(True)

    def _apply_execution_edit_lock_state(self):
        locked = self._model_execution_is_read_only(self.model)

        if not locked:
            return

        mutating_controls = [
            "exp_name_edit",
            "add_reagent_btn",
            "upload_design_btn",
            "reset_upload_btn",
            "unique_conditions_btn",
            "preview_reactions_btn",
            "run_btn",
            "save_btn",
            "finish_btn",
            "auto_update_chk",
            "rep_spin",
            "v_spin",
            "final_v_spin",
            "volume_tolerance_spin",
            "fill_name_edit",
            "fill_mode_combo",
            "fill_dv_spin",
            "allow_two_chk",
            "allow_avoidable_grouping_chk",
            "randomize_chk",
            "random_seed_spin",
            "subset_chk",
            "reduction_spin",
            "start_col_spin",
            "start_row_spin",
            "plate_format_combo",
            "well_selection_btn",
        ]
        for attr_name in mutating_controls:
            widget = getattr(self, attr_name, None)
            if widget is not None:
                widget.setEnabled(False)

        if hasattr(self, "exp_name_edit") and self.exp_name_edit is not None:
            self.exp_name_edit.setReadOnly(True)

        if hasattr(self, "reagent_table") and self.reagent_table is not None:
            for _row, _col, widget in self._iter_reagent_widgets():
                if isinstance(widget, QLineEdit):
                    widget.setReadOnly(True)
                else:
                    widget.setEnabled(False)

    def _progress_status_message(self, status: Mapping[str, Any]) -> str:
        wells = int(status.get("wells_with_progress", 0) or 0)
        droplets = int(status.get("total_added_droplets", 0) or 0)
        return (
            "This experiment has saved printing progress "
            f"({droplets} droplet(s) recorded across {wells} well(s)). "
            "The experiment is view-only. Select Create Editable Copy to make changes."
        )

    def _set_progress_protection(self, protected: bool, status: Mapping[str, Any] | None = None):
        self._progress_protected = bool(protected)
        self._preserve_progress_on_finish = bool(protected)
        self._progress_lock_status_message = (
            self._progress_status_message(status or {})
            if protected
            else ""
        )

    def prepare_progress_policy_for_current_design(self) -> bool:
        get_status = getattr(self.model, "get_progress_status", None)
        status = get_status() if callable(get_status) else {}
        if not status.get("has_printed_progress"):
            self._set_progress_protection(False)
            self._progress_reset_confirmed = False
            self._refresh_all_lock_states()
            return True

        self._progress_reset_confirmed = False
        self._set_progress_protection(True, status)
        self._set_status(self._progress_lock_status_message)
        self._refresh_all_lock_states()
        return True

    def _apply_progress_edit_lock_state(self):
        if not getattr(self, "_progress_protected", False):
            if hasattr(self, "status_lbl") and self.status_lbl is not None:
                if self.status_lbl.text() == getattr(self, "_progress_lock_status_message", ""):
                    self._set_status("")
            return

        mutating_controls = [
            "add_reagent_btn",
            "upload_design_btn",
            "reset_upload_btn",
            "unique_conditions_btn",
            "preview_reactions_btn",
            "run_btn",
            "save_btn",
            "rep_spin",
            "v_spin",
            "final_v_spin",
            "volume_tolerance_spin",
            "fill_name_edit",
            "fill_mode_combo",
            "fill_dv_spin",
            "allow_two_chk",
            "allow_avoidable_grouping_chk",
            "randomize_chk",
            "random_seed_spin",
            "subset_chk",
            "reduction_spin",
            "start_col_spin",
            "start_row_spin",
            "plate_format_combo",
            "well_selection_btn",
        ]
        for attr_name in mutating_controls:
            widget = getattr(self, attr_name, None)
            if widget is not None:
                widget.setEnabled(False)

        if hasattr(self, "reagent_table") and self.reagent_table is not None:
            for _row, _col, w in self._iter_reagent_widgets():
                if isinstance(w, QLineEdit):
                    w.setReadOnly(True)
                else:
                    w.setEnabled(False)

        message = getattr(self, "_progress_lock_status_message", "")
        if message:
            self._set_status(message)

    # -----------------------------
    # Model rebuild & metadata
    # -----------------------------
    def _parse_float_or_none(self, s: str) -> float | None:
        s = (s or "").strip()
        if not s:
            return None
        try:
            v = float(s)
            return v if v > 0 else None
        except ValueError:
            return None

    def _validation_key_for_row(self, row: int) -> tuple[str, Optional[str]]:
        name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
        group_combo: QComboBox = self._reagent_cell_widget(row, self.COL_GROUP)
        reagent_name = (name_edit.text() or "").strip() if name_edit is not None else ""
        group_name = group_combo.currentText() if group_combo is not None else self.GROUP_ADDITIVE
        if not reagent_name:
            return (f"__row_{row}__", None)
        if group_name == self.GROUP_ADDITIVE:
            return (reagent_name, None)
        return (group_name, reagent_name)

    @staticmethod
    def _default_fixed_stock_tooltip() -> str:
        return ("Leave blank to auto-optimize. Enter one positive concentration, or two separated by a comma "
                "(e.g. 5, 500) to keep both stocks fixed, even when automatic two-stock search is off. "
                "Both stocks are retained if one is unused.")

    @staticmethod
    def _default_max_stock_tooltip() -> str:
        return "Optional upper bound for auto-selected stock concentrations. Leave blank for no limit."

    def _parse_positive_float_issue(
        self,
        raw_text: str,
        *,
        key: tuple[str, Optional[str]],
        field: str,
        row_label: str,
    ) -> dict | None:
        text = (raw_text or "").strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            return {
                "field": field,
                "severity": "error",
                "code": "invalid_number",
                "message": f"{row_label}: {field.replace('_', ' ')} must be a positive number.",
                "raw_text": text,
            }
        if not math.isfinite(value):
            return {
                "field": field, "severity": "error", "code": "invalid_number",
                "message": f"{row_label}: {field.replace('_', ' ')} must be a positive finite number.",
                "raw_text": text,
            }
        if value <= 0:
            return {
                "field": field,
                "severity": "error",
                "code": "nonpositive_value",
                "message": f"{row_label}: {field.replace('_', ' ')} must be greater than zero.",
                "raw_text": text,
                "value": value,
            }
        return None

    def _collect_raw_stock_input_issues(self) -> Dict[tuple[str, Optional[str]], List[Dict[str, Any]]]:
        issues: Dict[tuple[str, Optional[str]], List[Dict[str, Any]]] = {}
        for row in range(self._reagent_row_count()):
            key = self._validation_key_for_row(row)
            stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_SET_STOCK)
            max_stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_MAX_STOCK)
            label = self._key_label(key) if not key[0].startswith("__row_") else f"Row {row + 1}"

            targets_edit = self._reagent_cell_widget(row, self.COL_TARGETS)
            if targets_edit is not None:
                parts = targets_edit.text().replace(",", " ").split()
                try:
                    valid_targets = bool(parts) and all(
                        math.isfinite(float(part)) and float(part) >= 0 for part in parts
                    )
                except ValueError:
                    valid_targets = False
                if not valid_targets:
                    issues.setdefault(key, []).append({
                        "field": "targets", "severity": "error", "code": "invalid_targets",
                        "message": f"{label}: enter complete, nonnegative target concentrations.",
                    })

            for field_name, widget in (("fixed_stock", stock_edit), ("max_stock", max_stock_edit)):
                if widget is None:
                    continue
                if field_name == "fixed_stock" and "," in widget.text():
                    try:
                        parse_fixed_stock_text(widget.text())
                    except ValueError as exc:
                        issues.setdefault(key, []).append({
                            "field": field_name, "severity": "error", "code": "invalid_number",
                            "message": f"{label}: {exc}", "raw_text": widget.text(),
                        })
                    continue
                issue = self._parse_positive_float_issue(
                    widget.text(),
                    key=key,
                    field=field_name,
                    row_label=label,
                )
                if issue is not None:
                    issues.setdefault(key, []).append(issue)
        return issues

    @staticmethod
    def _merge_issue_maps(*issue_maps: Mapping[tuple[str, Optional[str]], Sequence[Mapping[str, Any]]]) -> Dict[tuple[str, Optional[str]], List[Dict[str, Any]]]:
        merged: Dict[tuple[str, Optional[str]], List[Dict[str, Any]]] = {}
        for issue_map in issue_maps:
            for key, rows in (issue_map or {}).items():
                merged.setdefault(key, [])
                merged[key].extend(dict(row) for row in rows)
        return merged

    def _summarize_issue_map(
        self,
        issue_map: Mapping[tuple[str, Optional[str]], Sequence[Mapping[str, Any]]],
        *,
        fallback_reason: str | None = None,
        stale: bool = False,
        stale_message: str | None = None,
    ) -> str:
        messages: list[str] = []
        seen: set[str] = set()
        for rows in (issue_map or {}).values():
            for issue in rows:
                msg = _user_facing_stock_solution_text(
                    issue.get("message") or ""
                ).strip()
                if msg and msg not in seen:
                    messages.append(msg)
                    seen.add(msg)
        if not messages and fallback_reason:
            messages.append(_user_facing_stock_solution_text(fallback_reason))
        if not messages and stale:
            messages.append(
                stale_message
                or "Showing the last valid stock solutions; current stock inputs are invalid."
            )
        if not messages:
            return ""
        summary = messages[0]
        if len(messages) > 1:
            summary += f" (+{len(messages) - 1} more issue(s))"
        if stale and "Showing the last valid stock solutions" not in summary:
            prefix = (
                stale_message
                or "Showing the last valid stock solutions; current stock inputs are invalid."
            )
            summary = f"{prefix} {summary}"
        return summary

    def _style_stock_input_widget(
        self,
        widget: QLineEdit,
        *,
        issues: Sequence[Mapping[str, Any]],
        default_tooltip: str,
    ):
        if widget is None:
            return
        if not issues:
            widget.setStyleSheet("")
            widget.setToolTip(default_tooltip)
            return
        severity_rank = {"error": 2, "warning": 1}
        top_severity = max((severity_rank.get(str(issue.get("severity")), 0) for issue in issues), default=0)
        if top_severity >= 2:
            widget.setStyleSheet("border:1px solid #8a0303;")
        else:
            widget.setStyleSheet("border:1px solid #996515;")
        tooltip_lines = [str(issue.get("message") or "").strip() for issue in issues if str(issue.get("message") or "").strip()]
        widget.setToolTip("\n".join(tooltip_lines) if tooltip_lines else default_tooltip)

    def _apply_stock_input_issue_state(self, issue_map: Mapping[tuple[str, Optional[str]], Sequence[Mapping[str, Any]]]):
        for row in range(self._reagent_row_count()):
            key = self._validation_key_for_row(row)
            key_issues = list((issue_map or {}).get(key, []))
            stock_issues = [issue for issue in key_issues if str(issue.get("field")) == "fixed_stock"]
            max_issues = [issue for issue in key_issues if str(issue.get("field")) == "max_stock"]

            stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_SET_STOCK)
            max_stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_MAX_STOCK)
            self._style_stock_input_widget(
                stock_edit,
                issues=stock_issues,
                default_tooltip=self._default_fixed_stock_tooltip(),
            )
            self._style_stock_input_widget(
                max_stock_edit,
                issues=max_issues,
                default_tooltip=self._default_max_stock_tooltip(),
            )

    def _collect_volume_input_issues(self) -> Dict[tuple[str, Optional[str]], List[Dict[str, Any]]]:
        printed = (
            float(self.v_spin.value())
            if hasattr(self, "v_spin") and self.v_spin is not None
            else float(getattr(self.model, "metadata", {}).get("target_reaction_volume_nL", 2000.0))
        )
        final = (
            float(self.final_v_spin.value())
            if hasattr(self, "final_v_spin") and self.final_v_spin is not None
            else float(getattr(self.model, "metadata", {}).get("final_reaction_volume_nL", printed))
        )
        issue = _printed_final_volume_issue(printed, final)
        return {_VOLUME_INPUT_ISSUE_KEY: [issue]} if issue is not None else {}

    def _apply_volume_input_issue_state(
        self,
        issue_map: Mapping[tuple[str, Optional[str]], Sequence[Mapping[str, Any]]],
    ):
        issues = list((issue_map or {}).get(_VOLUME_INPUT_ISSUE_KEY, []))
        _apply_volume_issue_style(
            getattr(self, "v_spin", None),
            getattr(self, "final_v_spin", None),
            issues,
        )

    def _reject_invalid_volume_inputs(self, *, show_dialog: bool = False, title: str = "Invalid volumes") -> bool:
        volume_issues = self._collect_volume_input_issues()
        self._apply_volume_input_issue_state(volume_issues)
        if not volume_issues:
            return False

        self._mark_design_optimization_dirty()
        self._clear_target_color_state()
        stale_msg = (
            "Showing the last valid stock solutions; current volume settings are invalid."
        )
        self._set_stock_table_stale(True, stale_msg)
        summary = self._summarize_issue_map(volume_issues, stale=True, stale_message=stale_msg)
        self._set_status(summary, severity="error")
        if show_dialog:
            QMessageBox.warning(self, title, summary)
        return True

    def _clear_target_color_state(self):
        for row in range(self._reagent_row_count()):
            tgt_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_TARGETS)
            if tgt_edit is not None:
                tgt_edit.setStyleSheet("")
                tgt_edit.setToolTip("")

    def _set_stock_table_stale(self, stale: bool, message: str = ""):
        self._stock_table_stale_active = bool(stale)
        if hasattr(self, "stock_table_status_lbl") and self.stock_table_status_lbl is not None:
            self.stock_table_status_lbl.setText(message if stale else "")
            self.stock_table_status_lbl.setVisible(bool(stale and message))
        heading = getattr(self, "stock_warning_heading_lbl", None)
        if heading is not None:
            heading.setVisible(bool(stale and message))
        self._refresh_design_information_style()
        
    def _rebuild_model_from_table(self):
        """Clear and rebuild factors in the model based on the table."""
        self.model.factors.clear()
        created_choice_groups: Set[str] = set()

        for row in range(self._reagent_row_count()):
            name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
            reagent_combo: QComboBox = self._reagent_cell_widget(row, self.COL_REAGENT)
            group_combo: QComboBox = self._reagent_cell_widget(row, self.COL_GROUP)
            head_type_combo: QComboBox = self._reagent_cell_widget(row, self.COL_HEAD_TYPE)
            mode_combo: QComboBox = self._reagent_cell_widget(row, self.COL_MODE)
            start_spin: QDoubleSpinBox = self._reagent_cell_widget(row, self.COL_STARTING)
            tgt_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_TARGETS)
            units_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_UNITS)
            stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_SET_STOCK)
            max_stock_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_MAX_STOCK)
            dv_spin: QDoubleSpinBox = self._reagent_cell_widget(row, self.COL_DROPLET)

            r_name = (name_edit.text() or "").strip()
            reagent_payload = self._combo_current_payload(reagent_combo)
            resolved_reagent = self._resolve_design_reagent_identity(
                reagent_name=self._combo_current_text(reagent_combo),
                reagent_id=(reagent_payload or {}).get("reagent_id") if reagent_payload else None,
                stock_label=r_name,
            )
            r_group = group_combo.currentText()
            head_type_payload = self._combo_current_payload(head_type_combo)
            r_start = float(start_spin.value() if start_spin is not None else 0.0)
            r_targets = self._parse_targets(tgt_edit.text())
            r_units = (units_edit.text() or "mM").strip()
            try:
                r_forced, r_forced_pair = parse_fixed_stock_text(stock_edit.text())
            except ValueError:
                # Raw validation below blocks publication and keeps the last valid result.
                r_forced, r_forced_pair = None, None
            r_max_stock = self._parse_float_or_none(max_stock_edit.text()) if max_stock_edit is not None else None
            r_dv = float(dv_spin.value())
            r_reagent_id = resolved_reagent.get("reagent_id")
            r_reagent_display = resolved_reagent.get("display_name") or self._combo_current_text(reagent_combo) or r_name
            r_head_type_id = (head_type_payload or {}).get("head_type_id") if head_type_payload else None
            r_head_type_display = (head_type_payload or {}).get("display_name") if head_type_payload else None
            r_printing_mode = self._current_printing_mode_from_combo(
                mode_combo,
                fallback=infer_printing_mode_from_volume(r_dv, fallback=PRINTING_MODE_DROPLET),
            )

            if not r_name or not r_targets:
                continue

            if r_group == self.GROUP_ADDITIVE:
                self.model.add_additive(name=r_name, targets=r_targets,
                                        units=r_units, droplet_nL=r_dv,
                                        printing_mode=r_printing_mode,
                                        starting_conc=r_start,
                                        forced_stock_conc=r_forced,
                                        forced_stock_concs=r_forced_pair,
                                        max_stock_conc=r_max_stock,
                                        reagent_id=r_reagent_id,
                                        reagent_display_name=r_reagent_display,
                                        intended_head_type_id=r_head_type_id,
                                        intended_head_type_display_name=r_head_type_display)
            else:
                if r_group not in created_choice_groups:
                    self.model.add_choice_group(r_group)
                    created_choice_groups.add(r_group)
                self.model.add_choice_option(group_name=r_group, option_name=r_name,
                                            targets=r_targets, units=r_units, droplet_nL=r_dv,
                                            printing_mode=r_printing_mode,
                                            starting_conc=r_start,
                                            forced_stock_conc=r_forced,
                                            forced_stock_concs=r_forced_pair,
                                            max_stock_conc=r_max_stock,
                                            reagent_id=r_reagent_id,
                                            reagent_display_name=r_reagent_display,
                                            intended_head_type_id=r_head_type_id,
                                            intended_head_type_display_name=r_head_type_display)
        
    def _update_metadata_from_controls(self):
        self.model.set_metadata(**self._metadata_options_from_controls())

    def _metadata_options_from_controls(self):
        # If randomize is checked and no seed yet, create a fresh one
        randomize = self.randomize_chk.isChecked()
        seed = int(self.random_seed_spin.value())
        selected_plate_name = self.plate_format_combo.currentText().strip() or None
        plate_rows = None
        plate_columns = None
        printed_volume_tolerance = (
            float(self.volume_tolerance_spin.value())
            if hasattr(self, "volume_tolerance_spin") and self.volume_tolerance_spin is not None
            else float(getattr(self.model, "metadata", {}).get("printed_volume_tolerance_nL", 50.0))
        )
        grouping_widget = getattr(self, "allow_avoidable_grouping_chk", None)
        allow_avoidable_grouping = (
            bool(grouping_widget.isChecked())
            if grouping_widget is not None
            else self._allow_avoidable_grouping_from_model()
        )

        # Keep plate metadata coherent at save-time, before finish handoff mutates runtime state.
        try:
            wp = getattr(getattr(self.main_window, "model", None), "well_plate", None)
            if wp is not None and selected_plate_name:
                plate_data = wp.get_plate_data_by_name(selected_plate_name)
                plate_rows = int(plate_data.get("rows"))
                plate_columns = int(plate_data.get("columns"))
        except Exception:
            plate_rows = None
            plate_columns = None

        return dict(
            name=self.exp_name_edit.text().strip() or "Untitled",
            replicates=int(self.rep_spin.value()),
            target_reaction_volume_nL=float(self.v_spin.value()),
            printed_volume_tolerance_nL=printed_volume_tolerance,
            fill_reagent_name=self.fill_name_edit.text().strip() or "Water",
            fill_droplet_volume_nL=float(self.fill_dv_spin.value()),
            fill_printing_mode=self._current_printing_mode_from_combo(
                getattr(self, "fill_mode_combo", None),
                fallback=infer_printing_mode_from_volume(self.fill_dv_spin.value(), fallback=PRINTING_MODE_DROPLET),
            ),
            final_reaction_volume_nL=float(self.final_v_spin.value()),
            allow_two_stock_solutions=bool(self.allow_two_chk.isChecked()),
            allow_avoidable_target_grouping=allow_avoidable_grouping,
            randomize_assignments=randomize,
            random_seed=(seed if randomize else None),
            use_subset_design=bool(self.subset_chk.isChecked()),
            reduction_factor=int(self.reduction_spin.value()) if self.subset_chk.isChecked() else 1,
            start_col=int(self.start_col_spin.value()),
            start_row=int(self.start_row_spin.value()),
            plate_name=selected_plate_name,
            plate_rows=plate_rows,
            plate_columns=plate_columns,
        )

    def _persist_design_identity_registry_entries(self):
        runtime_model = self._bridge_get_runtime_model()
        writer = getattr(runtime_model, "register_experiment_design_reagents", None)
        if callable(writer):
            try:
                writer(self.model)
            except Exception as e:
                print(f"[ExperimentDesignDialog] WARNING: could not persist reagent identities: {e}")

    def _allow_two_setting(self) -> bool:
        if hasattr(self, "allow_two_chk") and self.allow_two_chk is not None:
            return bool(self.allow_two_chk.isChecked())
        return bool(self.model.metadata.get("allow_two_stock_solutions", False))

    def _resolution_policy_from_model(self) -> dict:
        getter = getattr(self.model, "get_stock_allocation_resolution_policy", None)
        if callable(getter):
            try:
                return dict(getter())
            except Exception:
                pass
        allow_grouping = bool(
            getattr(self.model, "metadata", {}).get(
                "allow_avoidable_target_grouping", False
            )
        )
        return {
            "mode": "concentration_first" if allow_grouping else "resolution_first",
            "source": "explicit",
            "allow_avoidable_target_grouping": allow_grouping,
            "inferred": False,
        }

    def _allow_avoidable_grouping_from_model(self) -> bool:
        return bool(
            self._resolution_policy_from_model().get(
                "allow_avoidable_target_grouping", False
            )
        )

    def _legacy_resolution_policy_information(self) -> str:
        if self._model_execution_is_read_only(self.model):
            return ""
        policy = self._resolution_policy_from_model()
        return self.LEGACY_RESOLUTION_POLICY_INFORMATION if policy.get("inferred") else ""

    def _key_label(self, key: tuple[str, Optional[str]]) -> str:
        factor_name, option_name = key
        return factor_name if option_name in (None, "") else f"{factor_name}/{option_name}"

    def _update_optimization_status(self, res: dict | None):
        if not res:
            return
        if not res.get("best"):
            self._set_status(
                _user_facing_stock_solution_text(
                    res.get(
                        "reason",
                        "Reactions and stock solutions could not be updated.",
                    )
                ),
                severity="error",
            )
            return

        preview = {}
        try:
            preview = self.model.get_target_preview_map() or {}
        except Exception:
            preview = {}

        two_stock = [
            self._key_label(key)
            for key, plan in getattr(self.model, "plans_per_option", {}).items()
            if plan.get("n_stocks", 1) == 2
        ]
        bounded_search = [
            self._key_label(key)
            for key in (res.get("two_stock_search_limited_keys") or [])
        ]
        collapsed = [
            self._key_label(key)
            for key in (res.get("collapsed_target_keys") or [])
        ]
        unreachable = []
        approximate = []
        for key, rows in preview.items():
            if any(not bool(row.get("reachable")) for row in rows):
                unreachable.append(self._key_label(key))
            elif any(abs(float(row.get("abs_error", 0.0))) > 1e-12 for row in rows):
                approximate.append(self._key_label(key))

        parts = ["Reactions and stock solutions updated."]
        if unreachable:
            parts.append(
                "Some targets remain unreachable under the selected stock settings: "
                + ", ".join(unreachable[:4])
                + ("..." if len(unreachable) > 4 else "")
                + "."
            )
        if two_stock:
            parts.append(
                "Two stock solutions are required for: "
                + ", ".join(two_stock[:4])
                + ("..." if len(two_stock) > 4 else "")
                + "."
            )
            parts.append(
                "Each stock leg requires its own identified printer head. A measured "
                "calibration can be applied before either leg or the fill stock dispenses."
            )
        if bounded_search:
            parts.append(
                "Two-stock search was capped for: "
                + ", ".join(bounded_search[:4])
                + ("..." if len(bounded_search) > 4 else "")
                + "."
            )
        if collapsed:
            parts.append(
                "Requested concentration levels are grouped for: "
                + ", ".join(collapsed[:4])
                + ("..." if len(collapsed) > 4 else "")
                + "."
            )
        seed_loss = res.get("optimizer_seed_distinct_level_loss")
        selected_rank = res.get("optimizer_selected_rank") or {}
        selected_loss = selected_rank.get(
            "total_distinct_level_loss", res.get("distinct_level_loss")
        )
        improved_seed = bool(res.get("stock_allocation_improved_seed"))
        time_to_best_ms = res.get("stock_allocation_time_to_best_ms")
        time_budget_ms = float(res.get("stock_allocation_time_budget_ms", 75.0))
        search_limited = bool(res.get("stock_allocation_search_limited"))
        performance_target_exceeded = bool(
            res.get("stock_allocation_time_budget_exceeded")
        )
        if performance_target_exceeded:
            elapsed_ms = float(res.get("stock_allocation_elapsed_ms", 0.0))
            parts.append(
                "Resolution-first completed deterministically in "
                f"{elapsed_ms:.1f} ms, above its {time_budget_ms:.0f} ms "
                "performance target."
            )
        if search_limited:
            allocation_limit_reasons = set(
                res.get("stock_allocation_limit_reasons") or []
            )
            if allocation_limit_reasons == {"time_budget"}:
                if improved_seed:
                    parts.append(
                        f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                        f"to {int(selected_loss)} before its {time_budget_ms:.0f} ms "
                        "limit; secondary optimality was not proven."
                    )
                else:
                    parts.append(
                        f"No better level resolution was found within "
                        f"{time_budget_ms:.0f} ms; the concentration-first plan was "
                        "retained."
                    )
            elif allocation_limit_reasons == {"work_cap"}:
                if improved_seed:
                    parts.append(
                        f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                        f"to {int(selected_loss)} before its deterministic work limit; "
                        "secondary optimality was not proven."
                    )
                else:
                    parts.append(
                        "Resolution-first reached its deterministic work limit without "
                        "finding better level resolution; the concentration-first plan "
                        "was retained."
                    )
            elif allocation_limit_reasons == {"state_cap"}:
                if improved_seed:
                    parts.append(
                        f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                        f"to {int(selected_loss)} before its allocation-state limit; "
                        "secondary optimality was not proven."
                    )
                else:
                    parts.append(
                        "Resolution-first reached its allocation-state limit without "
                        "finding better level resolution; the concentration-first plan "
                        "was retained."
                    )
            elif allocation_limit_reasons == {"work_cap", "state_cap"}:
                if improved_seed:
                    parts.append(
                        f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                        f"to {int(selected_loss)} before its deterministic work and "
                        "state limits; secondary optimality was not proven."
                    )
                else:
                    parts.append(
                        "Resolution-first reached its deterministic work and state "
                        "limits without finding better level resolution; the "
                        "concentration-first plan was retained."
                    )
            elif allocation_limit_reasons == {"time_budget", "state_cap"}:
                if improved_seed:
                    parts.append(
                        f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                        f"to {int(selected_loss)} before its time and state limits; "
                        "secondary optimality was not proven."
                    )
                else:
                    parts.append(
                        "Resolution-first reached its time and state limits without "
                        "finding better level resolution; the concentration-first plan "
                        "was retained."
                    )
            else:
                parts.append(
                    "Resolution-first stock allocation reached its bounded search limit."
                )
        elif improved_seed:
            if time_to_best_ms is not None and int(selected_loss) < int(seed_loss):
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} in {float(time_to_best_ms):.1f} ms."
                )
            elif time_to_best_ms is not None:
                parts.append(
                    "Resolution-first improved the stock allocation's secondary rank "
                    f"in {float(time_to_best_ms):.1f} ms without changing the "
                    f"{int(seed_loss)} grouped levels."
                )
        if res.get("optimizer_strategy_used") == "legacy_fallback":
            parts.append(
                "The feasible concentration-first stock allocation was retained after "
                "resolution-first validation failed."
            )
        severity = "warning" if (
            unreachable
            or two_stock
            or bounded_search
            or collapsed
            or search_limited
            or performance_target_exceeded
            or res.get("optimizer_strategy_used") == "legacy_fallback"
        ) else "success"
        self._set_status(" ".join(parts), severity=severity)
        self._set_tip(
            "Hover a Targets field to inspect the actual achieved concentrations."
            if approximate or preview
            else ""
        )

    def _preflight_design_size(
        self,
        *,
        show_dialog: bool,
    ) -> tuple[bool, Any | None, str | None]:
        estimator = getattr(self.model, "estimate_design_size", None)
        if not callable(estimator):
            # Compatibility for lightweight integration models. The production
            # ExperimentModel always provides the allocation-free estimator.
            return True, None, None

        try:
            estimate = estimator()
        except DesignSizeLimitError as exc:
            message = str(exc)
            if show_dialog:
                QMessageBox.warning(self, "Design Too Large", message)
            return False, getattr(exc, "estimate", None), message

        if getattr(estimate, "mode", "") == "empty" or int(estimate.total_runs) <= 0:
            message = "Add at least one reagent or import a reaction design."
            if show_dialog:
                QMessageBox.warning(self, "Cannot Generate Design", message)
            return False, estimate, message

        try:
            available, plate_name = self._available_wells_for_selected_plate()
        except Exception:
            available, plate_name = None, "unknown"

        if available is not None and int(estimate.total_runs) > int(available):
            message = (
                f"This design would generate {int(estimate.total_runs):,} reactions. "
                f"The selected plate has {int(available):,} available wells. "
                "No reactions were generated."
            )
            if plate_name and plate_name != "unknown":
                message += f" Selected plate: {plate_name}."
            if show_dialog:
                QMessageBox.warning(self, "Design Too Large", message)
            return False, estimate, message

        validator = getattr(self.model, "validate_design_size", None)
        if callable(validator):
            try:
                validator(estimate)
            except DesignSizeLimitError as exc:
                message = str(exc)
                title = "Cannot Generate Design" if exc.code == "empty_design" else "Design Too Large"
                if show_dialog:
                    QMessageBox.warning(self, title, message)
                return False, getattr(exc, "estimate", estimate), message

        return True, estimate, None

    def _handle_design_size_failure(
        self,
        message: str,
        *,
        estimate: Any | None = None,
        refresh_lock_states: bool = False,
    ) -> tuple[bool, dict]:
        self._mark_design_optimization_dirty()
        self._clear_target_color_state()
        self._set_stock_table_stale(
            True,
            "Showing the last valid stock solutions; the current design was not generated.",
        )
        if estimate is not None:
            try:
                self._update_summary_labels(
                    total_reactions=int(estimate.total_runs),
                    worst_nonfill_nL=0.0,
                )
            except Exception:
                pass
        self._set_status(message, severity="error")
        if refresh_lock_states:
            self._refresh_all_lock_states()
        return False, {
            "best": None,
            "reason": message,
            "issues_by_key": {},
            "design_size_estimate": estimate,
        }

    def _reject_duplicate_reagent_labels(
        self,
        *,
        show_dialog: bool,
        refresh_lock_states: bool = False,
    ) -> tuple[bool, dict] | None:
        duplicate_rows = self._apply_duplicate_reagent_label_state()
        if not duplicate_rows:
            return None
        message = (
            "Stock / Label must be unique among additives and within each choice "
            "group. Rename the highlighted reagent columns before updating the design."
        )
        self._mark_design_optimization_dirty()
        self._set_stock_table_stale(
            True,
            "Showing the last valid stock solutions; duplicate reagent labels must be resolved.",
        )
        self._set_status(message, severity="error")
        if refresh_lock_states:
            self._refresh_all_lock_states()
        if show_dialog:
            QMessageBox.warning(self, "Duplicate Reagent Labels", message)
        return False, {
            "best": None,
            "reason": message,
            "issues_by_key": {},
            "duplicate_reagent_rows": sorted(duplicate_rows),
        }

    def _optimization_input_signature(self):
        """Raw UI state catches even programmatic changes without edit signals."""
        values = []
        for widget in self.findChildren(QWidget):
            if isinstance(widget, QLineEdit):
                value = widget.text()
            elif isinstance(widget, QtWidgets.QAbstractSpinBox):
                value = widget.text()
            elif isinstance(widget, QComboBox):
                value = (widget.currentIndex(), widget.currentText(), repr(widget.currentData()))
            elif isinstance(widget, QtWidgets.QAbstractButton) and widget.isCheckable():
                if widget is getattr(self, "auto_update_chk", None):
                    continue  # Scheduling preference is not computation input.
                value = widget.isChecked()
            else:
                continue
            values.append((id(widget), value))
        return tuple(values)

    def _run_design_optimization_flow(
        self,
        *,
        show_failure_dialog: bool = False,
        failure_title: str = "Could not update reactions and stock solutions",
        failure_prefix: str = "",
        show_capacity_dialog: bool = False,
        refresh_lock_states: bool = False,
        busy_message: str | None = None,
        show_busy_dialog: bool = True,
        on_complete=None,
        automatic: bool = False,
    ) -> tuple[bool, dict | None]:
        if optimization_job_manager().busy:
            return False, {"best": None, "pending": True}
        guard = getattr(self, "_auto_edit_guard", None)
        if guard is not None:
            guard.consume()
        if self._gripper_edit_lock_is_active():
            message = self.GRIPPER_LOCK_STATUS
            self._set_status(message, severity="warning")
            return False, {
                "best": None,
                "reason": message,
                "issues_by_key": {},
                "read_only": True,
            }
        if self._model_execution_is_read_only(self.model):
            message = (
                "This experiment is locked. Reactions and stock solutions cannot be "
                "changed."
            )
            self._set_status(message, severity="warning")
            return False, {
                "best": None,
                "reason": message,
                "issues_by_key": {},
                "read_only": True,
            }
        duplicate_failure = self._reject_duplicate_reagent_labels(
            show_dialog=bool(show_failure_dialog or show_capacity_dialog),
            refresh_lock_states=refresh_lock_states,
        )
        if duplicate_failure is not None:
            return duplicate_failure
        stock_allocation_dirty = bool(
            getattr(
                self,
                "_stock_allocation_dirty",
                getattr(self, "_design_optimization_dirty", True),
            )
        )
        reuse_stock_allocation = bool(
            not stock_allocation_dirty
            and getattr(self.model, "plans_per_option", None)
        )
        if stock_allocation_dirty:
            self._rebuild_model_from_table()
        self._update_metadata_from_controls()

        size_ok, size_estimate, size_message = self._preflight_design_size(
            show_dialog=bool(show_failure_dialog or show_capacity_dialog)
        )
        if not size_ok:
            return self._handle_design_size_failure(
                size_message or "The reaction design could not be generated safely.",
                estimate=size_estimate,
                refresh_lock_states=refresh_lock_states,
            )

        self._refresh_all_prior_availability()

        volume_issues = self._collect_volume_input_issues()
        raw_issues = self._collect_raw_stock_input_issues()
        input_issues = self._merge_issue_maps(volume_issues, raw_issues)
        self._apply_volume_input_issue_state(volume_issues)
        if input_issues:
            self._mark_design_optimization_dirty()
            self._apply_stock_input_issue_state(raw_issues)
            self._clear_target_color_state()
            if volume_issues and raw_issues:
                stale_msg = (
                    "Showing the last valid stock solutions; current experiment settings "
                    "are invalid."
                )
            elif volume_issues:
                stale_msg = (
                    "Showing the last valid stock solutions; current volume settings are "
                    "invalid."
                )
            else:
                stale_msg = (
                    "Showing the last valid stock solutions; current stock inputs are "
                    "invalid."
                )
            self._set_stock_table_stale(True, stale_msg)
            summary = self._summarize_issue_map(input_issues, stale=True, stale_message=stale_msg)
            self._set_status(summary, severity="error")
            if refresh_lock_states:
                self._refresh_all_lock_states()
            if show_failure_dialog:
                QMessageBox.warning(self, failure_title, f"{failure_prefix}{summary}")
            return False, {
                "best": None,
                "reason": summary,
                "issues_by_key": input_issues,
            }

        options = {
            "allow_two": self._allow_two_setting(),
            "editable": bool(automatic),
            "automatic": bool(automatic and not reuse_stock_allocation),
            "reuse_allocation": reuse_stock_allocation,
            "previous_result": copy.deepcopy(getattr(self, "_last_optimization_result", None)),
        }
        self._set_stock_table_stale(True, "Updating reactions and stock solutions…")
        self._set_status("Updating reactions and stock solutions…")

        def finished(outcome):
            res = outcome.result
            try:
                if outcome.status != "succeeded":
                    self._mark_design_optimization_dirty()
                    self._set_stock_table_stale(
                        True,
                        "Stock results are out of date. Click Recalculate Stocks to update this design.",
                    )
                    message = outcome.error or (
                        "Inputs changed. Previous results retained until the next update."
                        if outcome.status == "superseded" else
                        "Optimization canceled. Previous results retained."
                    )
                    self._set_status(message, severity=(
                        "info" if outcome.status in ("cancelled", "superseded") else "error"
                    ))
                    return False, {"reason": message, "status": outcome.status}
                ok, res = self._complete_design_optimization_flow(
                    res, size_estimate=size_estimate,
                    show_failure_dialog=show_failure_dialog, failure_title=failure_title,
                    failure_prefix=failure_prefix, show_capacity_dialog=show_capacity_dialog,
                    refresh_lock_states=refresh_lock_states,
                )
            except Exception as exc:
                self._mark_design_optimization_dirty()
                self._set_status(str(exc), severity="error")
                return False, {"reason": str(exc)}
            if ok and on_complete is not None:
                try:
                    if on_complete() is False:
                        ok = False
                except Exception as exc:
                    ok = False
                    self._mark_draft_dirty()
                    self._set_status(str(exc), severity="error")
            return ok, res

        return _submit_optimization_ui_job(
            self, "design", options, self._design_busy_widgets(), self._set_status,
            self._refresh_all_lock_states, finished,
            lambda: not self._gripper_edit_lock_is_active()
                    and not self._model_execution_is_read_only(self.model),
        )

    def _complete_design_optimization_flow(
        self, res, *, size_estimate=None, show_failure_dialog=False,
        failure_title="Could not update reactions and stock solutions", failure_prefix="",
        show_capacity_dialog=False, refresh_lock_states=False,
    ):
        merged_issues = self._merge_issue_maps(res.get("issues_by_key") or {})
        self._apply_stock_input_issue_state(merged_issues)

        if not res.get("best"):
            self._mark_design_optimization_dirty()
            self._clear_target_color_state()
            stale_msg = (
                "Showing the last valid stock solutions; current stock inputs cannot "
                "produce the requested reactions."
            )
            self._set_stock_table_stale(True, stale_msg)
            summary = self._summarize_issue_map(
                merged_issues,
                fallback_reason=res.get("reason"),
                stale=True,
                stale_message=stale_msg,
            )
            self._set_status(summary, severity="error")
            if refresh_lock_states:
                self._refresh_all_lock_states()
            if show_failure_dialog:
                QMessageBox.warning(
                    self,
                    failure_title,
                    f"{failure_prefix}{summary or res.get('reason', 'Unknown error')}",
                )
            return False, res

        capacity_ok = (
            True
            if size_estimate is not None
            else self._validate_plate_capacity(show_dialog=show_capacity_dialog)
        )
        self._refresh_stock_table()
        self._update_summary_labels()
        self._apply_target_color_state()
        self._refresh_all_prior_availability()
        self._set_stock_table_stale(False, "")
        self._update_optimization_status(res)
        self._mark_design_optimization_clean(res)
        if refresh_lock_states:
            self._refresh_all_lock_states()
        return bool(capacity_ok), res

    # -----------------------------
    # Actions
    # -----------------------------

    def _on_add_reagent(self):
        # Default to Additive (per your request)
        self._add_reagent_row(
            group=self.GROUP_ADDITIVE,
            droplet_nL=printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET),
            printing_mode=PRINTING_MODE_DROPLET,
        )

    def _on_optimize_and_generate(
        self,
        show_capacity_dialog: bool = False,
        *,
        busy_message: str | None = None,
    ):
        ok, _res = self._run_design_optimization_flow(
            show_failure_dialog=True,
            failure_title="Could not update reactions and stock solutions",
            show_capacity_dialog=show_capacity_dialog,
            busy_message=busy_message
            or "Updating reactions and stock solutions... this may take a moment on Raspberry Pi.",
        )
        return ok

    def _well_plate_for_design(self):
        return getattr(getattr(self.main_window, "model", None), "well_plate", None)

    def _selected_plate_name_for_design(self) -> str:
        combo = getattr(self, "plate_format_combo", None)
        if combo is not None:
            text = combo.currentText().strip()
            if text:
                return text
        wp = self._well_plate_for_design()
        if wp is not None and hasattr(wp, "get_current_plate_name"):
            try:
                return str(wp.get_current_plate_name())
            except Exception:
                pass
        return "unknown"

    def _plate_dimensions_for_design(self, plate_name: str | None = None) -> tuple[int, int, str]:
        wp = self._well_plate_for_design()
        if wp is None:
            return 0, 0, plate_name or "unknown"
        target_name = plate_name or self._selected_plate_name_for_design()
        plate = wp.get_plate_data_by_name(target_name)
        return int(plate.get("rows", 0)), int(plate.get("columns", 0)), str(plate.get("name", target_name))

    def _well_ids_for_plate(self, plate_name: str | None = None) -> list[str]:
        rows, cols, _plate_name = self._plate_dimensions_for_design(plate_name)
        return [
            f"{Well.index_to_row_label(row)}{col + 1}"
            for row in range(rows)
            for col in range(cols)
        ]

    def _excluded_ids_for_plate(self, plate_name: str | None = None) -> set[str]:
        wp = self._well_plate_for_design()
        if wp is None:
            return set()
        rows, cols, _plate_name = self._plate_dimensions_for_design(plate_name)
        normalizer = getattr(wp, "_normalize_excluded_wells_for_plate", None)
        if callable(normalizer):
            return set(normalizer(rows, cols, excluded_wells=getattr(wp, "excluded_wells", set())))

        out: set[str] = set()
        for item in set(getattr(wp, "excluded_wells", set()) or set()):
            raw = item.well_id if isinstance(item, Well) else item
            try:
                row_label, col_1 = Well.parse_well_id(str(raw).strip().upper())
                row_idx = Well.row_label_to_index(row_label)
                col_idx = int(col_1) - 1
            except Exception:
                continue
            if 0 <= row_idx < rows and 0 <= col_idx < cols:
                out.add(f"{row_label}{int(col_1)}")
        return out

    def _legacy_start_offset_wells_for_plate(self, plate_name: str | None = None) -> list[str]:
        rows, cols, _plate_name = self._plate_dimensions_for_design(plate_name)
        row_spin = getattr(self, "start_row_spin", None)
        col_spin = getattr(self, "start_col_spin", None)
        start_row = int(row_spin.value()) if row_spin is not None else 0
        start_col = int(col_spin.value()) if col_spin is not None else 0
        excluded = self._excluded_ids_for_plate(plate_name)
        if start_row < 0 or start_col < 0 or start_row >= rows or start_col >= cols:
            return []
        return [
            f"{Well.index_to_row_label(row)}{col + 1}"
            for row in range(start_row, rows)
            for col in range(start_col, cols)
            if f"{Well.index_to_row_label(row)}{col + 1}" not in excluded
        ]

    def _current_selection_for_picker(self, plate_name: str | None = None) -> list[str]:
        wp = self._well_plate_for_design()
        if wp is None:
            return []
        target_name = plate_name or self._selected_plate_name_for_design()
        all_ids = set(self._well_ids_for_plate(target_name))
        excluded = self._excluded_ids_for_plate(target_name)
        included_getter = getattr(self.model, "get_auto_assignment_included_wells", None)
        included_wells = included_getter() if callable(included_getter) else None
        if included_wells is None:
            return self._legacy_start_offset_wells_for_plate(target_name)

        normalizer = getattr(wp, "normalize_included_wells", None)
        if callable(normalizer):
            try:
                normalized = normalizer(included_wells, plate_name=target_name)
            except ValueError:
                normalized = []
                seen: set[str] = set()
                for raw in included_wells or []:
                    try:
                        row_label, col_1 = Well.parse_well_id(str(raw).strip().upper())
                        well_id = f"{row_label}{int(col_1)}"
                    except Exception:
                        continue
                    if well_id in all_ids and well_id not in seen:
                        seen.add(well_id)
                        normalized.append(well_id)
        else:
            normalized = list(included_wells or [])
        return [
            well_id
            for well_id in normalized
            if well_id in all_ids and well_id not in excluded
        ]

    def _well_selection_summary_text(self) -> str:
        if self._manual_assignments_active():
            return "Explicit uploaded wells control layout."

        try:
            available, _plate_name = self._available_wells_for_selected_plate()
        except Exception:
            return "Reaction wells unavailable."

        included_getter = getattr(self.model, "get_auto_assignment_included_wells", None)
        included_wells = included_getter() if callable(included_getter) else None
        if included_wells is not None:
            return f"{available} reaction well(s) selected."

        try:
            non_excluded_total = len(self._well_ids_for_plate()) - len(self._excluded_ids_for_plate())
        except Exception:
            non_excluded_total = None
        if non_excluded_total is not None and available == non_excluded_total:
            return f"All non-excluded wells ({available})."
        return f"Legacy start offset ({available} reaction well(s))."

    def _update_well_selection_summary(self):
        label = getattr(self, "well_selection_summary_lbl", None)
        if label is not None:
            label.setText(self._well_selection_summary_text())

    def _on_plate_format_changed(self):
        self._update_well_selection_summary()
        self._schedule_auto_update(dirty_domain="layout")

    def _on_choose_printable_wells(self):
        if self._manual_assignments_active():
            self._set_status("Reaction-well selection is disabled because explicit uploaded wells control layout.")
            return
        if getattr(self, "_progress_protected", False):
            self._set_status(getattr(self, "_progress_lock_status_message", "Design is view-only."))
            return
        if getattr(self, "_editing_locked_by_gripper", False):
            self._set_status("Design is view-only while a printer head is loaded in the gripper.")
            return

        wp = self._well_plate_for_design()
        if wp is None:
            self._set_status("No plate format is available for reaction-well selection.")
            return

        try:
            rows, cols, plate_name = self._plate_dimensions_for_design()
        except Exception as e:
            self._set_status(f"Could not open reaction-well selection: {e}")
            return

        dialog = WellSelectionDialog(
            plate_name,
            rows,
            cols,
            selected_wells=self._current_selection_for_picker(plate_name),
            disabled_wells=sorted(self._excluded_ids_for_plate(plate_name)),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return

        selected_ids = dialog.selected_well_ids()
        setter = getattr(self.model, "set_well_selection", None)
        if callable(setter):
            setter(selected_ids)
        else:
            self.model.metadata["well_selection"] = {
                "mode": "custom",
                "included_wells": selected_ids,
            }
        self._update_well_selection_summary()
        self._update_summary_labels()
        self._schedule_auto_update(dirty_domain="layout")
        self._refresh_all_lock_states()

    def _available_wells_for_selected_plate(self, *, imported_well_ids=None) -> tuple[int, str]:
        """
        Compute assignable wells for the selected plate using the same gating inputs
        as runtime assignment (manual wells, reaction wells, start offset, exclusions).
        """
        selected_plate = self.plate_format_combo.currentText().strip()
        wp = getattr(getattr(self.main_window, "model", None), "well_plate", None)
        if wp is None:
            return 0, selected_plate or "unknown"

        plate_name = selected_plate or wp.get_current_plate_name()
        plate = wp.get_plate_data_by_name(plate_name)
        rows = int(plate.get("rows", 0))
        cols = int(plate.get("columns", 0))

        def _excluded_ids_for_plate():
            out = set()
            normalizer = getattr(wp, "_normalize_excluded_wells_for_plate", None)
            if callable(normalizer):
                return set(normalizer(rows, cols, excluded_wells=getattr(wp, "excluded_wells", set())))
            for item in set(getattr(wp, "excluded_wells", set()) or set()):
                if isinstance(item, Well):
                    well_id = item.well_id
                else:
                    well_id = str(item).strip().upper()
                try:
                    row_label, col_1 = Well.parse_well_id(well_id)
                    row_idx = Well.row_label_to_index(row_label)
                    col_idx = int(col_1) - 1
                except Exception:
                    continue
                if 0 <= row_idx < rows and 0 <= col_idx < cols:
                    out.add(f"{row_label}{int(col_1)}")
            return out

        manual_active = (self._manual_assignments_active() if imported_well_ids is None
                         else bool(imported_well_ids))
        if manual_active:
            get_manual = getattr(self.model, "get_explicit_well_assignments", None)
            manual_well_ids = (imported_well_ids if imported_well_ids is not None else
                               get_manual() if callable(get_manual) else getattr(self.model, "_uploaded_well_ids", None))
            if not manual_well_ids:
                return 0, plate_name
            normalized = wp.validate_explicit_well_ids(
                manual_well_ids,
                plate_name=plate_name,
                excluded_wells=getattr(wp, "excluded_wells", set()),
            )
            return len(normalized), plate_name

        included_getter = getattr(self.model, "get_auto_assignment_included_wells", None)
        included_wells = included_getter() if callable(included_getter) else None
        if included_wells is not None:
            normalized = wp.normalize_included_wells(included_wells, plate_name=plate_name)
            excluded_ids = _excluded_ids_for_plate()
            return sum(1 for well_id in normalized if well_id not in excluded_ids), plate_name

        start_row = int(self.start_row_spin.value())
        start_col = int(self.start_col_spin.value())

        if start_row < 0 or start_col < 0:
            return 0, plate_name
        if start_row >= rows or start_col >= cols:
            return 0, plate_name

        region_capacity = (rows - start_row) * (cols - start_col)
        excluded_count = 0
        for well_id in _excluded_ids_for_plate():
            try:
                row_label, col_1 = Well.parse_well_id(well_id)
                row_idx = Well.row_label_to_index(row_label)
                col_idx = int(col_1) - 1
            except Exception:
                continue
            if 0 <= row_idx < rows and 0 <= col_idx < cols and row_idx >= start_row and col_idx >= start_col:
                excluded_count += 1
        return max(0, region_capacity - excluded_count), plate_name

    def _validate_plate_capacity(self, show_dialog: bool = True) -> bool:
        required = int(self.model.get_number_of_reactions() or 0)
        available, plate_name = self._available_wells_for_selected_plate()
        if required <= available:
            return True

        message = (
            "Not enough available wells for this experiment design.\n\n"
            f"Required reactions: {required}\n"
            f"Available wells on '{plate_name}': {available}\n\n"
            "Choose a larger plate, reduce the design size, adjust reaction wells, "
            "or include more wells."
        )
        if show_dialog:
            QMessageBox.warning(self, "Insufficient Well Capacity", message)
        return False

    def _apply_target_color_state(self):
        """
        Colors grouped target levels orange and unreachable targets red. Unreachable
        styling takes precedence. Also sets a detailed achieved-concentration tooltip.
        """
        preview = {}
        try:
            preview = self.model.get_target_preview_map() or {}
        except Exception:
            preview = {}

        for row in range(self._reagent_row_count()):
            name_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_STOCK_LABEL)
            group_combo: QComboBox = self._reagent_cell_widget(row, self.COL_GROUP)
            tgt_edit: QLineEdit = self._reagent_cell_widget(row, self.COL_TARGETS)

            reagent_name = (name_edit.text() or "").strip()
            group_name = group_combo.currentText()

            # Map to key used by the model
            key = (reagent_name, None) if group_name == self.GROUP_ADDITIVE else (group_name, reagent_name)
            rows = preview.get(key, [])

            if not rows:
                tgt_edit.setStyleSheet("")
                tgt_edit.setToolTip("")
                continue

            tooltip = self._build_target_preview_tooltip(rows)
            has_unreachable = any(not bool(r.get("reachable")) for r in rows)
            has_collapsed = bool(self._collapsed_target_preview_groups(rows))

            if has_unreachable:
                tgt_edit.setStyleSheet("color: %s;" % self.color_dict.get("dark_red", "#8a0303"))
                tgt_edit.setToolTip(tooltip)
            elif has_collapsed:
                tgt_edit.setStyleSheet("color: %s;" % self.color_dict.get("orange", "#f4743b"))
                tgt_edit.setToolTip(tooltip)
            else:
                tgt_edit.setStyleSheet("")
                tgt_edit.setToolTip(tooltip)

    @staticmethod
    def _fmt_target_preview_num(x) -> str:
        try:
            xv = float(x)
        except Exception:
            return str(x)
        if abs(xv) <= 1e-12:
            return "0"
        ax = abs(xv)
        if 1e-3 <= ax < 1000:
            return f"{xv:.3f}".rstrip("0").rstrip(".")
        return f"{xv:.6g}"

    @staticmethod
    def _fmt_target_preview_signed(x) -> str:
        try:
            xv = float(x)
        except Exception:
            return str(x)
        sign = "+" if xv >= -1e-12 else "-"
        return f"{sign}{ExperimentDesignDialog._fmt_target_preview_num(abs(xv))}"

    @staticmethod
    def _target_preview_reason_text(reason: str) -> str:
        return {
            "rounds_to_zero_drops": "0 drops; positive targets may not round to zero",
            "outside_half_step": "outside half-step tolerance",
            "nonpositive_delta": "no positive per-drop increase",
        }.get(str(reason or ""), "")

    @classmethod
    def _collapsed_target_preview_groups(
        cls,
        rows: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        requested_rows: dict[float, Mapping[str, Any]] = {}
        for row in rows or []:
            try:
                requested = float(f"{float(row.get('requested_final', 0.0)):.12g}")
            except Exception:
                continue
            requested_rows.setdefault(requested, row)

        achieved_groups: dict[float, list[tuple[float, Mapping[str, Any]]]] = {}
        for requested, row in requested_rows.items():
            try:
                achieved = float(f"{float(row.get('achieved_final', 0.0)):.12g}")
            except Exception:
                continue
            achieved_groups.setdefault(achieved, []).append((requested, row))

        collapsed = []
        for achieved, entries in sorted(achieved_groups.items()):
            if len(entries) <= 1:
                continue
            ordered = sorted(entries, key=lambda item: item[0])
            collapsed.append({
                "achieved_final": achieved,
                "requested_targets": [requested for requested, _row in ordered],
                "droplets": [row.get("droplets", 0) for _requested, row in ordered],
            })
        return collapsed

    @classmethod
    def _build_target_preview_tooltip(cls, rows: Sequence[Mapping[str, Any]]) -> str:
        if not rows:
            return ""

        first = rows[0]
        units = str(first.get("units", "") or "").strip()
        plan_mode = str(first.get("plan_mode", "auto") or "auto")
        stock_info = first.get("stock_concentration", "")
        if isinstance(stock_info, tuple):
            stock_bits = [
                f"{cls._fmt_target_preview_num(val)} {units}".strip()
                for val in stock_info
            ]
            stock_kind = "2 fixed stocks" if plan_mode == "fixed" else "2 stocks"
            header = f"Achievable with {stock_kind} {' + '.join(stock_bits)}:"
        else:
            stock_text = cls._fmt_target_preview_num(stock_info)
            stock_label = f"{stock_text} {units}".strip()
            header = "Achievable with stock:"
            if plan_mode == "fixed":
                header = "Achievable with fixed stock:"
            if stock_label:
                header = f"{header[:-1]} {stock_label}:"

        lines = [header]
        collapsed_groups = cls._collapsed_target_preview_groups(rows)
        if collapsed_groups:
            lines.append("Collapsed requested levels:")
            for group in collapsed_groups:
                requested = ", ".join(
                    cls._fmt_target_preview_num(value)
                    for value in group["requested_targets"]
                )
                achieved = cls._fmt_target_preview_num(group["achieved_final"])
                achieved_label = f"{achieved} {units}".strip()
                lines.append(f"{requested} → {achieved_label}")
            lines.append("")
        for row in rows:
            requested = cls._fmt_target_preview_num(row.get("requested_final", 0.0))
            achieved = cls._fmt_target_preview_num(row.get("achieved_final", 0.0))
            drops_value = row.get("droplets", 0)
            if isinstance(drops_value, tuple):
                drops = " + ".join(str(int(v)) for v in drops_value)
                total = sum(int(v) for v in drops_value)
                drop_word = "drop" if total == 1 else "drops"
            else:
                total = int(drops_value or 0)
                drops = str(total)
                drop_word = "drop" if total == 1 else "drops"
            err = cls._fmt_target_preview_signed(row.get("signed_error", 0.0))
            line = f"{requested} -> {achieved} ({drops} {drop_word}, {err})"
            if not bool(row.get("reachable")):
                reason = cls._target_preview_reason_text(str(row.get("reason", "")))
                if reason:
                    line = f"{line}; {reason}"
            lines.append(line)
        return "\n".join(lines)

    # -----------------------------
    # Stock table & summary updates
    # -----------------------------

    @staticmethod
    def _stock_output_item(text: Any) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text))
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        return item

    def _refresh_stock_table(self):
        self._stock_table_refresh_scheduled = False
        rows = self.model.get_stock_table_rows(include_fill=True)
        self.stock_table.setRowCount(0)
        for r in rows:
            rr = self.stock_table.rowCount()
            self.stock_table.insertRow(rr)
            self.stock_table.setItem(rr, 0, self._stock_output_item(r.get("factor_name", "")))
            self.stock_table.setItem(rr, 1, self._stock_output_item(r.get("option_name", "")))
            self.stock_table.setItem(rr, 2, self._stock_output_item(self._fmt_stock_conc_display(r.get("stock_concentration", ""))))
            self.stock_table.setItem(rr, 3, self._stock_output_item(self._fmt_num(r.get("delta_per_drop", ""))))
            self.stock_table.setItem(rr, 4, self._stock_output_item(r.get("units", "")))
            self.stock_table.setItem(rr, 5, self._stock_output_item(self._fmt_num(r.get("droplet_volume_nL", ""))))
            # 3) New column: per-reaction max volume (nL)
            max_nL = r.get("max_per_rxn_nL", "")
            self.stock_table.setItem(rr, 6, self._stock_output_item(self._fmt_num(max_nL) if max_nL != "" else ""))
            self.stock_table.setItem(rr, 7, self._stock_output_item(r.get("total_droplets", "")))
            self.stock_table.setItem(rr, 8, self._stock_output_item(self._fmt_num(r.get("total_volume_uL", ""))))

    def _on_model_stock_updated(self):
        if getattr(self, "_installing_job_result", False):
            return  # The completion handler refreshes the whole published state.
        if getattr(self, "_stock_table_refresh_scheduled", False):
            return
        self._stock_table_refresh_scheduled = True
        QTimer.singleShot(0, self._flush_scheduled_stock_table_refresh)

    def _flush_scheduled_stock_table_refresh(self):
        if not isValid(self):
            return
        if not getattr(self, "_stock_table_refresh_scheduled", False):
            return
        self._refresh_stock_table()
    
    def _on_experiment_generated(self, total_reactions: int, worst_nonfill_nL: float):
        if getattr(self, "_installing_job_result", False):
            return  # Avoid repeating summary/capacity work during own publication.
        # Update summary when model emits
        self._update_summary_labels(total_reactions=total_reactions, worst_nonfill_nL=worst_nonfill_nL)
        self._validate_plate_capacity(show_dialog=False)
        self._update_well_selection_summary()

    def _update_summary_labels(self, initial: bool = False, total_reactions: int | None = None, worst_nonfill_nL: float | None = None):
        if total_reactions is None:
            df = self.model.get_reactions_dataframe()
            total_reactions = len(df)
        if worst_nonfill_nL is None:
            worst_nonfill_nL = self.model.get_worst_nonfill_volume_nL() or 0.0
        available_wells = None
        try:
            available_wells, _ = self._available_wells_for_selected_plate()
        except Exception:
            available_wells = None

        total_label = self.summary_total_reactions_value_lbl
        total_label.setText(str(int(total_reactions)))
        over_capacity = (
            available_wells is not None
            and int(total_reactions) > int(available_wells)
        )
        total_label.setStyleSheet(
            "color:#8a0303; font-weight:600;" if over_capacity else ""
        )
        self.summary_available_wells_value_lbl.setText(
            str(available_wells) if available_wells is not None else "n/a"
        )
        self.summary_worst_nonfill_value_lbl.setText(
            f"{self._fmt_num(worst_nonfill_nL)} nL"
        )
        self._update_well_selection_summary()
    
    def _sync_controls_from_model(self, *, recompute: bool = True):
        md = self.model.metadata

        blockers = []
        def blk(widget):
            if widget is not None:
                blockers.append(QSignalBlocker(widget))

        # Block signals while restoring to avoid re-entrancy/races
        blk(self.exp_name_edit); blk(self.rep_spin); blk(self.v_spin)
        blk(self.final_v_spin)
        blk(self.volume_tolerance_spin)
        blk(self.fill_name_edit); blk(getattr(self, "fill_mode_combo", None)); blk(self.fill_dv_spin)
        blk(self.allow_two_chk)
        blk(self.allow_avoidable_grouping_chk)
        blk(self.randomize_chk); blk(self.random_seed_spin)
        blk(self.subset_chk); blk(self.reduction_spin)
        blk(self.start_col_spin); blk(self.start_row_spin)
        blk(getattr(self, "plate_format_combo", None))

        self.exp_name_edit.setText(md.get("name", "Untitled"))
        self.rep_spin.setValue(int(md.get("replicates", 1)))
        self.v_spin.setValue(float(md.get("target_reaction_volume_nL", 2000.0)))
        self.fill_name_edit.setText(md.get("fill_reagent_name", "Water"))
        fill_dv_value = float(md.get(
            "fill_droplet_volume_nL",
            printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET),
        ))
        fill_mode_value = normalize_printing_mode(
            md.get("fill_printing_mode"),
            fallback=infer_printing_mode_from_volume(fill_dv_value, fallback=PRINTING_MODE_DROPLET),
        )
        if hasattr(self, "fill_mode_combo") and self.fill_mode_combo is not None:
            for idx in range(self.fill_mode_combo.count()):
                if self.fill_mode_combo.itemData(idx) == fill_mode_value:
                    self.fill_mode_combo.setCurrentIndex(idx)
                    break
        self._configure_ejection_volume_spinbox(
            self.fill_dv_spin,
            fill_mode_value,
            preferred_value=fill_dv_value,
        )
        self.final_v_spin.setValue(float(md.get(
            "final_reaction_volume_nL",
            md.get("target_reaction_volume_nL", 2000.0)
        )))
        self.volume_tolerance_spin.setValue(float(md.get("printed_volume_tolerance_nL", 50.0)))
        self.allow_two_chk.setChecked(bool(md.get("allow_two_stock_solutions", False)))
        self.allow_avoidable_grouping_chk.setChecked(
            self._allow_avoidable_grouping_from_model()
        )

        if hasattr(self, "randomize_chk"):
            self.randomize_chk.setChecked(bool(md.get("randomize_assignments", False)))
        if hasattr(self, "random_seed_spin"):
            seed = md.get("random_seed", 0) or 0
            self.random_seed_spin.setValue(int(seed))

        if hasattr(self, "subset_chk"):
            self.subset_chk.setChecked(bool(md.get("use_subset_design", False)))
        if hasattr(self, "reduction_spin"):
            self.reduction_spin.setValue(int(md.get("reduction_factor", 1)))

        if hasattr(self, "start_col_spin"):
            self.start_col_spin.setValue(int(md.get("start_col", 0)))
        if hasattr(self, "start_row_spin"):
            self.start_row_spin.setValue(int(md.get("start_row", 0)))

        if hasattr(self, "plate_format_combo"):
            selected_plate = md.get("plate_name")
            if not selected_plate and hasattr(self.main_window.model, "well_plate"):
                selected_plate = self.main_window.model.well_plate.get_current_plate_name()
            if selected_plate:
                idx = self.plate_format_combo.findText(str(selected_plate))
                if idx >= 0:
                    self.plate_format_combo.setCurrentIndex(idx)

        if recompute:
            self._recompute_silent()
        self._update_well_selection_summary()
        self._apply_manual_assignment_lock_state()
        self._refresh_conditional_design_option_states()

    def _ensure_experiment_dir(self):
        """
        Make sure the experiment folder exists and matches the current name.
        Will create the folder on first save, or rename it if the name changed.
        """
        name = self.exp_name_edit.text().strip() or "Untitled"
        # initialize paths if missing
        if not self.model.experiment_dir_path:
            self.model.initialize_experiment()
            return

        cur_dirname = os.path.basename(self.model.experiment_dir_path)
        if cur_dirname != name:
            # Try to rename; if the target exists, just keep the old folder and warn
            ok = self.model.rename_experiment(name)
            if not ok:
                QMessageBox.warning(self, "Rename failed",
                                    f"A folder named '{name}' already exists. Keeping the current folder.")

    def _confirm_resume_ready_new_experiment(self) -> bool:
        """Confirm detaching a safely paused execution before starting fresh."""
        controller = getattr(getattr(self, "main_window", None), "controller", None)
        if _verification_pending(controller):
            return _confirm_losing_verification(self)
        state_getter = getattr(controller, "get_array_run_state", None)
        if not callable(state_getter):
            return True
        try:
            array_state = str(state_getter() or "idle")
        except Exception:
            return True
        if array_state != "resume_ready":
            return True

        prompt = QMessageBox(self)
        prompt.setWindowTitle("Start New Experiment?")
        prompt.setIcon(QMessageBox.Warning)
        prompt.setText(
            "This experiment has unfinished printing progress."
        )
        prompt.setInformativeText(
            "Starting a new experiment will detach it from the printer. Its saved "
            "files and progress will not be deleted and can be loaded again."
        )
        start_button = prompt.addButton(
            "Start New Experiment", QMessageBox.DestructiveRole
        )
        cancel_button = prompt.addButton("Cancel", QMessageBox.RejectRole)
        prompt.setDefaultButton(cancel_button)
        prompt.setEscapeButton(cancel_button)
        prompt.exec()
        return prompt.clickedButton() is start_button

    def _on_new_experiment(self):
        """
        Reset the experiment to a fresh state (like app launch):
        - New Untitled-YYYYMMDD_HHMMSS name
        - Clear factors, cached tables
        - Create Experiments/<name>/ with initial files
        - Refresh UI
        """
        if not self._confirm_unsaved_changes("starting a new experiment", self._on_new_experiment):
            return False
        if not self._confirm_resume_ready_new_experiment():
            return False
        self._set_tip("")
        main_window = getattr(self, "main_window", None)
        if main_window is not None and hasattr(
            main_window, "start_new_experiment_session"
        ):
            try:
                main_window.start_new_experiment_session()
                live = getattr(getattr(main_window, "model", None), "experiment_model", None)
                if live is not None:
                    self._set_editor_model(live)
            except Exception as e:
                self._set_status(f"New experiment failed: {e}", severity="error")
                QMessageBox.warning(self, "Cannot start new experiment", str(e))
                return
        elif hasattr(self.model, "reset_experiment_model"):
            try:
                self.model.reset_experiment_model()
            except Exception as e:
                self._set_status(f"New experiment failed (reset_experiment_model): {e}", severity="error")
                return
        else:
            # Fallback: do a safe manual reset for the new ExperimentModel
            try:
                # fresh name
                temp_name = "Untitled-" + time.strftime("%Y%m%d_%H%M%S")
                # metadata defaults
                self.model.metadata = {
                    "name": temp_name,
                    "replicates": 1,
                    "target_reaction_volume_nL": 2000.0,
                    "printed_volume_tolerance_nL": 50.0,
                    "final_reaction_volume_nL": 2000.0,
                    "fill_reagent_name": "Water",
                    "fill_printing_mode": PRINTING_MODE_DROPLET,
                    "fill_droplet_volume_nL": printing_mode_default_ejection_volume_nl(PRINTING_MODE_DROPLET),
                    "allow_two_stock_solutions": False,
                    "allow_avoidable_target_grouping": False,
                    "randomize_assignments": False,
                    "random_seed": None,
                    "use_subset_design": False,
                    "reduction_factor": 1,
                    "start_row": 0,
                    "start_col": 0,
                    "well_selection": {
                        "mode": "start_offset",
                        "included_wells": None,
                    },
                }
                # factors + caches
                self.model.factors = []
                self.model.plans_per_option.clear()
                self.model._stock_rows_cache = []
                self.model._fill_row_cache = None
                import pandas as pd
                self.model._reactions_df = pd.DataFrame()
                self.model._last_worst_nonfill_volume_nL = None

                # create folder + initial files
                if hasattr(self.model, "initialize_experiment"):
                    self.model.initialize_experiment()
            except Exception as e:
                self._set_status(f"New experiment failed (fallback): {e}", severity="error")
                return

        timer = getattr(self, "_auto_timer", None)
        if timer is not None:
            timer.stop()

        self._reset_auto_update_session()
        self._uploaded_design_active = bool(self.model.has_uploaded_design())
        self._uploaded_design_path = getattr(
            self.model, "_uploaded_design_source", None
        )
        self._progress_reset_confirmed = False
        self._set_progress_protection(False)
        self._apply_requested = False
        self._design_optimization_dirty = True
        self._stock_allocation_dirty = True
        self._reaction_layout_dirty = True
        self._stock_amounts_dirty = True
        self._last_optimization_result = None

        # Repaint UI from the fresh model (avoid auto-update churn while setting)
        blockers = [
            QSignalBlocker(self.exp_name_edit), QSignalBlocker(self.rep_spin),
            QSignalBlocker(self.v_spin), QSignalBlocker(self.volume_tolerance_spin), QSignalBlocker(self.fill_name_edit),
            QSignalBlocker(getattr(self, "fill_mode_combo", None)), QSignalBlocker(self.fill_dv_spin), QSignalBlocker(self.allow_two_chk),
            QSignalBlocker(self.randomize_chk),
            QSignalBlocker(self.random_seed_spin), QSignalBlocker(self.subset_chk),
            QSignalBlocker(self.reduction_spin), QSignalBlocker(self.start_col_spin),
            QSignalBlocker(self.start_row_spin)
        ]
        grouping_widget = getattr(self, "allow_avoidable_grouping_chk", None)
        if grouping_widget is not None:
            blockers.append(QSignalBlocker(grouping_widget))

        self.choice_groups = set()
        self._load_factors_into_table()
        self._sync_controls_from_model(recompute=False)
        self._refresh_stock_table()
        self._update_summary_labels()
        self._update_well_selection_summary()
        self._update_unique_conditions_button_label()
        self._refresh_all_prior_availability()
        self._clear_target_color_state()
        self._apply_volume_input_issue_state({})
        self._apply_stock_input_issue_state({})
        self._set_stock_table_stale(False, "")
        self._update_run_button_dirty_state()
        self._reset_draft_dirty_from_model()
        self._refresh_all_lock_states()

        self._set_status(
            f"New experiment created: {getattr(self.model, 'experiment_dir_path', '(unsaved yet)')}",
            severity="success",
        )
        return True

    def _on_save_design(self, _checked=False, *, on_saved=None):
        """
        Save the current design (factors + metadata) to Experiments/<name>/experiment_design.json.
        If needed, optimize/generate so stock table is fresh in the preview.
        """
        if self._model_execution_is_read_only(self.model):
            self._set_status(
                "This experiment is locked and cannot be saved as changes.",
                severity="warning",
            )
            return False
        return self._run_design_optimization_flow(
            on_complete=lambda: self._save_computed_design(on_saved),
            show_failure_dialog=True,
            failure_title="Could not update reactions and stock solutions",
            show_capacity_dialog=False,
            busy_message=(
                "Updating reactions and stock solutions before saving... this may take "
                "a moment on Raspberry Pi."
            ),
        )
    def _save_computed_design(self, on_saved=None):
        self._persist_design_identity_registry_entries()

        has_prepared_plan = bool(
            getattr(self.model, "execution_plan_file_path", None)
            and os.path.isfile(self.model.execution_plan_file_path)
        )
        if has_prepared_plan:
            try:
                if isinstance(self.model, ExperimentModel) and self.model.get_execution_plan_snapshot() is None:
                    raise RuntimeError("A saved plan appeared in this folder. Reload it before saving.")
                if self.main_window is None or not hasattr(
                    self.main_window, "complete_experiment_design"
                ):
                    raise RuntimeError(
                        "The experiment could not be saved in its finalized state."
                    )
                with self._editor_handoff() as live:
                    if live is None:
                        return False
                    self.main_window.complete_experiment_design(
                        load_progress=False,
                        requested_name=self.exp_name_edit.text().strip() or "Untitled",
                    )
                self._apply_requested = True
                self._set_status(
                    f"Experiment saved: {self.model.experiment_file_path}",
                    severity="success",
                )
                self._mark_draft_saved()
            except Exception as exc:
                message = "The experiment could not be saved. See the application logs for details."
                self._set_status(message, severity="error")
                print(f"[ExperimentDesignDialog] finalize-save error: {exc}")
                QMessageBox.warning(
                    self,
                    "Could not save experiment",
                    message,
                )
                return False
            if on_saved:
                on_saved()
            return True

        # Ensure folder exists / name is current, then save
        try:
            if isinstance(self.model, ExperimentModel):
                self.model.require_unrun_design()
            self._ensure_experiment_dir()
            self.model.save_experiment()
        except Exception as exc:
            message = (
                "The experiment draft could not be saved. See the application logs "
                "for details."
            )
            self._set_status(message, severity="error")
            print(f"[ExperimentDesignDialog] draft-save error: {exc}")
            QMessageBox.warning(self, "Could not save draft", message)
            return False
        self._mark_draft_saved()
        self._set_status(
            f"Design saved to: {self.model.experiment_file_path}",
            severity="success",
        )
        if on_saved:
            on_saved()
        return True

    def _on_duplicate_design(self):
        if not self._confirm_unsaved_changes("creating an editable copy", self._on_duplicate_design):
            return False
        source_file, source_dir, source_error = (
            self._resolve_current_persisted_design_source()
        )
        if source_error or source_file is None or source_dir is None:
            message = source_error or "The current experiment design is unavailable."
            QMessageBox.warning(self, "Editable copy unavailable", message)
            self._set_status(message)
            self._refresh_editable_copy_availability()
            return

        try:
            with source_file.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict) or not isinstance(
                payload.get("metadata"), dict
            ):
                raise ValueError("The current experiment file is not valid.")
            metadata = payload["metadata"]
        except Exception as exc:
            message = f"The current experiment design cannot be read: {exc}"
            QMessageBox.warning(self, "Editable copy unavailable", message)
            self._set_status(message)
            return

        source_name = (
            str(metadata.get("name") or "").strip()
            if isinstance(metadata, dict)
            else ""
        ) or source_dir.name or "Experiment"

        default_name = self.model.default_duplicate_experiment_name(source_name)
        name_dialog = EditableCopyNameDialog(self)
        name_dialog.setWindowTitle("Create Editable Copy")
        name_dialog.setInputMode(QInputDialog.TextInput)
        name_dialog.setLabelText(
            f"Current experiment: {source_name}\nNew experiment name:"
        )
        name_dialog.setTextValue(default_name)
        name_dialog.setOkButtonText("Create Copy")
        name_dialog.setCancelButtonText("Cancel")
        name_field = name_dialog.findChild(QLineEdit)
        if name_field is not None:
            name_field.selectAll()
        name_dialog._enforce_minimum_widths()
        if name_dialog.exec() != QDialog.Accepted:
            self._set_status("Copy canceled; the current experiment was left unchanged.")
            return

        requested_name = name_dialog.textValue().strip()
        if not requested_name:
            self._set_status("Copy canceled; no experiment name was provided.")
            return
        new_name = self.model.sanitize_experiment_name(
            requested_name, fallback=""
        )
        if not new_name:
            self._set_status("Copy canceled; no experiment name was provided.")
            return

        destination_parent = source_dir.parent
        if not destination_parent.is_dir() or not os.access(
            destination_parent, os.W_OK
        ):
            message = (
                f"The source parent folder is not writable: {destination_parent}"
            )
            QMessageBox.warning(self, "Could not create editable copy", message)
            self._set_status(
                f"Could not create editable copy: {message}", severity="error"
            )
            return

        new_experiment_path = (destination_parent / new_name).resolve()
        if new_experiment_path == source_dir or new_experiment_path.exists():
            collision_detail = (
                f" after sanitizing {requested_name!r}"
                if requested_name != new_name
                else ""
            )
            QMessageBox.warning(
                self,
                "Could not create editable copy",
                f"A folder named '{new_name}' already exists{collision_detail}.",
            )
            self._set_status(
                f"Could not create editable copy; folder already exists: {new_experiment_path}",
                severity="error",
            )
            return

        return self._start_duplicate_design_job(
            source_file, source_dir, new_name, new_experiment_path, payload,
        )

    def _editor_target(self):
        """A folder selection must never redirect the main window's plate."""
        live = getattr(getattr(self, "runtime_model", None), "experiment_model", None)
        if live is None:
            return self.model  # Standalone editor with no machine-facing model.
        return ExperimentModel(
            prof=LEGACY_PROFILE if live.legacy_mode else CURRENT_PROFILE,
            experiments_root=live.experiments_root,
        )

    def _set_editor_model(self, experiment):
        if self.model is experiment:
            return
        self._auto_timer.stop()
        self.model.stock_updated.disconnect(self._on_model_stock_updated)
        self.model.experiment_generated.disconnect(self._on_experiment_generated)
        self.model = experiment
        self.model.stock_updated.connect(self._on_model_stock_updated)
        self.model.experiment_generated.connect(self._on_experiment_generated)

    @contextmanager
    def _editor_handoff(self):
        runtime = getattr(self, "runtime_model", None)
        live = getattr(runtime, "experiment_model", None)
        if live is None or live is self.model:
            yield self.model
            return
        controller = self.main_window.controller
        if _verification_pending(controller) and not _confirm_losing_verification(self):
            yield None
            return
        controller.require_editor_handoff()
        with runtime.apply_editor_selection(self.model) as live:
            yield live
            if live._runtime_well_plate is not None:
                controller.finish_editor_handoff()
                self._set_editor_model(live)

    def _start_duplicate_design_job(self, source_file, source_dir, new_name, new_experiment_path, payload):
        # Immutable serialization avoids repeatedly copying a large uploaded
        # reaction list at the UI/job-manager boundary.
        source_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        source_fingerprint = hashlib.sha256(source_json.encode("utf-8")).hexdigest()

        def finished(outcome):
            if outcome.status != "succeeded" or not outcome.result.get("best"):
                message = outcome.error or outcome.result.get("reason") or "Editable copy canceled."
                self._set_status(message)
                return False, {"reason": message, "status": outcome.status}
            try:
                self._installing_job_result = True
                try:
                    target = self._editor_target()
                    if target is not self.model:
                        manager = self.runtime_model.experiment_model._calibration_manager
                        require_idle = getattr(manager, "_require_idle_for_experiment_transition", None)
                        if callable(require_idle):
                            require_idle()
                    target.publish_editable_copy(outcome.computed)
                    self._set_editor_model(target)
                finally:
                    self._installing_job_result = False
            except Exception as exc:
                message = str(exc) or "The editable copy could not be created."
                QMessageBox.warning(self, "Could not create editable copy", message)
                self._set_status(message, severity="error")
                return False, {"reason": message}
            self._finish_duplicate_design(source_dir, new_experiment_path, outcome.result)
            return True, outcome.result

        return _submit_optimization_ui_job(
            self, "duplicate", {
                "source_json": source_json, "new_name": new_name,
                "source_path": str(source_file), "destination": str(new_experiment_path),
                "source_fingerprint": source_fingerprint,
            },
            self._design_busy_widgets(), self._set_status, self._refresh_all_lock_states,
            finished, lambda: not self._gripper_edit_lock_is_active(),
        )

    def _finish_duplicate_design(self, source_dir, new_experiment_path, optimization_result):
        self._progress_reset_confirmed = False
        self._set_progress_protection(False)
        self._reset_auto_update_session()
        self._uploaded_design_active = self.model.has_uploaded_design()
        self._uploaded_design_path = getattr(self.model, "_uploaded_design_source", None)

        self.choice_groups = set(
            f.name for f in getattr(self.model, "factors", []) if getattr(f, "kind", "") == "choice"
        )
        self._load_factors_into_table()
        self._sync_controls_from_model(recompute=False)
        self._complete_design_optimization_flow(optimization_result)
        self._update_unique_conditions_button_label()
        self._refresh_all_lock_states()
        self._apply_requested = False
        self._reset_draft_dirty_from_model()

        self._set_status(
            f"Editable copy saved in {new_experiment_path}. "
            "Finalize to load a new plate with no printed wells or applied calibrations.",
            severity="success",
        )
        return True

    def _on_load_design(self):
        # Default directory = Experiments
        default_dir = None
        try:
            maybe = os.fspath(getattr(self.model, "experiments_root", "") or "")
            default_dir = maybe if os.path.isdir(maybe) else None
        except Exception:
            pass

        exp_dir = QFileDialog.getExistingDirectory(
            self, "Select Experiment Folder", default_dir or os.getcwd()
        )
        if not exp_dir:
            return

        self._set_tip("")

        path = os.path.join(exp_dir, "experiment_design.json")
        if not os.path.exists(path):
            self._set_status(
                f"No 'experiment_design.json' found in: {exp_dir}",
                severity="error",
            )
            return

        if not self._confirm_unsaved_changes(
            "loading another experiment", lambda: self._load_selected_design(exp_dir, path),
        ):
            return False
        return self._load_selected_design(exp_dir, path)

    def _load_selected_design(self, exp_dir, path):
        progress_path = os.path.join(exp_dir, "progress.json")
        progress_status = {}
        get_status = getattr(self.model, "get_progress_status", None)
        if callable(get_status):
            progress_status = get_status(progress_file_path=progress_path)

        progress_policy = None

        # Load an unrun design or reconstruct a recorded execution snapshot.
        target = self._editor_target()
        try:
            target.load_experiment(
                path,
                exp_dir,
                progress_reset_confirmed=progress_policy == self.PROGRESS_POLICY_RESET,
                defer_optimization=True,
            )
        except Exception as exc:
            self._set_status(f"Could not load the selected experiment. {exc}", severity="error")
            return False
        self._set_editor_model(target)
        self._reset_auto_update_session()
        read_only_getter = getattr(self.model, "is_read_only_legacy_execution", None)
        legacy_read_only = bool(callable(read_only_getter) and read_only_getter())
        execution_lock_getter = getattr(self.model, "is_execution_design_locked", None)
        execution_locked = bool(
            callable(execution_lock_getter) and execution_lock_getter()
        )
        if legacy_read_only:
            issues = self.model.get_legacy_execution_issues()
            warning_messages = [
                str(issue.get("message") or "")
                for issue in issues
                if issue.get("severity") in {"warning", "fatal"}
            ]
            fatal = any(issue.get("severity") == "fatal" for issue in issues)
            completed = self._execution_plan_state_text(self.model) == "completed"
            base_message = (
                "This older experiment was opened view-only. Some saved data could not "
                "be validated, so printing is unavailable."
                if fatal
                else (
                    "Experiment complete. Press View Completed Experiment to display "
                    "the saved experiment and its final progress read-only."
                    if completed
                    else (
                        "Older experiment loaded read-only. Press View Older Experiment "
                        "to display its saved plate, wells, and recorded progress."
                    )
                )
            )
            if warning_messages:
                print(
                    "[ExperimentDesignDialog] older experiment validation details: "
                    + " | ".join(message for message in warning_messages if message)
                )
            self._progress_reset_confirmed = False
            self._set_progress_protection(True, progress_status)
            self._progress_lock_status_message = base_message
        elif execution_locked:
            self._progress_reset_confirmed = False
            self._set_progress_protection(True, progress_status)
            eligibility_getter = getattr(
                self.model, "get_execution_resume_eligibility", None
            )
            eligibility = eligibility_getter() if callable(eligibility_getter) else None
            status = str((eligibility or {}).get("status") or "")
            completed_view_getter = getattr(
                self.model, "can_view_completed_execution", None
            )
            can_view_completed = bool(
                callable(completed_view_getter) and completed_view_getter()
            )
            base_message = (
                "Experiment complete. Press View Completed Experiment to display the "
                "saved experiment and its final progress read-only."
                if can_view_completed
                else (
                    "This experiment is ready to load. Press Load Experiment to restore "
                    "its saved setup and progress. Printing will not start automatically."
                    if status in {"ready_to_start", "ready_to_resume", "repairable_checkpoint"}
                    else "This experiment can be viewed, but it cannot be used for printing."
                )
            )
            friendly_reason = self._user_facing_eligibility_reason(
                eligibility,
                plan_state=self._execution_plan_state_text(self.model),
            )
            self._progress_lock_status_message = "\n".join(
                item
                for item in (
                    base_message,
                    friendly_reason if friendly_reason not in base_message else "",
                )
                if item
            )
        elif progress_policy == self.PROGRESS_POLICY_RESUME:
            self._progress_reset_confirmed = False
            self._set_progress_protection(True, progress_status)
        else:
            self._progress_reset_confirmed = progress_policy == self.PROGRESS_POLICY_RESET
            self._set_progress_protection(False)

        # After loading, refresh uploaded-design UI state
        self._uploaded_design_active = self.model.has_uploaded_design()
        self._uploaded_design_path = getattr(self.model, "_uploaded_design_source", None)
        self._refresh_all_lock_states()

        # Repaint UI from model
        self.choice_groups = set(
            f.name for f in getattr(self.model, "factors", []) if getattr(f, "kind", "") == "choice"
        )
        self._load_factors_into_table()
        self._sync_controls_from_model(recompute=False)
        self._refresh_stock_table()
        self._update_summary_labels()
        self._update_unique_conditions_button_label()
        self._refresh_all_prior_availability()
        self._refresh_all_lock_states()
        self._apply_requested = False
        self._reset_draft_dirty_from_model()

        if legacy_read_only or execution_locked:
            self._set_status(self._progress_lock_status_message, severity="warning")
        elif progress_policy == self.PROGRESS_POLICY_RESUME:
            self._set_status(self._progress_lock_status_message, severity="warning")
        elif progress_policy == self.PROGRESS_POLICY_RESET:
            self._set_status(
                f"Design loaded from: {exp_dir}. Saved progress deleted; edits are enabled.",
                severity="success",
            )
        else:
            self._set_status(f"Design loaded from: {exp_dir}", severity="success")
        if not (legacy_read_only or execution_locked):
            self._mark_design_optimization_dirty()
            return self._start_loaded_design_job()
        return True

    def _start_loaded_design_job(self):
        """Use exact persisted model inputs; controls are a rounded presentation."""
        self._set_stock_table_stale(True, "Calculating the loaded design…")

        def finished(outcome):
            if outcome.status != "succeeded":
                self._mark_design_optimization_dirty()
                message = outcome.error or "Loaded-design calculation canceled."
                self._set_status(message)
                return False, {"reason": message, "status": outcome.status}
            return self._complete_design_optimization_flow(
                outcome.result, show_failure_dialog=True, refresh_lock_states=True,
            )

        return _submit_optimization_ui_job(
            self, "load", {"allow_two": self.model._allow_two_from_metadata()},
            self._design_busy_widgets(), self._set_status, self._refresh_all_lock_states,
            finished, lambda: not self._gripper_edit_lock_is_active()
                    and not self._model_execution_is_read_only(self.model),
        )

    def _on_finish(self):
        """
        Optimize & generate, save the design (creating/renaming the folder if needed),
        then close the dialog. Applying to the main app is explicit in this path only.
        """
        if (
            self._model_execution_is_read_only(self.model)
            and self._model_authoritative_runtime_is_active(self.model)
            and not (getattr(self.model, "get_execution_resume_eligibility", lambda: {})() or {}).get("review_dispense")
        ):
            self._set_status(
                "This experiment has started. Its settings are locked and read-only. "
                "Select Create Editable Copy to make changes."
            )
            return
        can_view_legacy_getter = getattr(
            self.model, "can_view_legacy_execution", None
        )
        can_view_legacy = bool(
            callable(can_view_legacy_getter) and can_view_legacy_getter()
        )
        if can_view_legacy:
            completed = self._execution_plan_state_text(self.model) == "completed"
            try:
                if self.main_window is None or not hasattr(
                    self.main_window, "view_read_only_experiment"
                ):
                    raise RuntimeError(
                        "The older experiment cannot currently be displayed."
                    )
                with self._editor_handoff() as live:
                    if live is None:
                        return
                    self.main_window.view_read_only_experiment()
                self._apply_requested = True
                self._set_status(
                    "Completed experiment displayed read-only."
                    if completed
                    else "Older experiment displayed read-only."
                )
                self._allow_close_without_prompt = True
                self.accept()
            except Exception as exc:
                print(f"[ExperimentDesignDialog] older experiment view error: {exc}")
                message = (
                    "The older experiment could not be displayed. See the application "
                    "logs for details."
                )
                self._set_status(message, severity="error")
                QMessageBox.warning(
                    self,
                    "Could not view older experiment",
                    message,
                )
            return
        bundle_getter = getattr(self.model, "get_authoritative_execution_bundle", None)
        bundle = bundle_getter() if callable(bundle_getter) else None
        if bundle is not None and self._model_execution_is_read_only(self.model):
            eligibility_getter = getattr(
                self.model, "get_execution_resume_eligibility", None
            )
            eligibility = (
                eligibility_getter() if callable(eligibility_getter) else None
            ) or {}
            completed_view_getter = getattr(
                self.model, "can_view_completed_execution", None
            )
            can_view_completed = bool(
                callable(completed_view_getter)
                and completed_view_getter()
                and self._execution_plan_state_text(self.model) == "completed"
                and eligibility.get("status") == "analysis_only"
                and not eligibility.get("can_activate_runtime")
                and not eligibility.get("can_start_hardware")
                and not eligibility.get("can_resume_hardware")
            )
            try:
                with self._editor_handoff() as live:
                    if live is None:
                        return
                    if eligibility.get("review_dispense"):
                        controller = self.main_window.controller
                        if not controller.review_interrupted_dispense(live, self._confirm_dispense_review):
                            return
                        eligibility = live.get_execution_resume_eligibility()
                        can_view_completed = live.can_view_completed_execution()
                    if self._model_authoritative_runtime_is_active(live):
                        # The live well was updated in place. Keep current rack assignments.
                        self.main_window.controller._set_array_run_state(
                            "resume_ready" if eligibility.get("can_resume_hardware") else "idle")
                    elif can_view_completed:
                        if self.main_window is None or not hasattr(
                            self.main_window, "view_completed_execution"
                        ):
                            raise RuntimeError(
                                "The completed experiment cannot currently be displayed."
                            )
                        eligibility = self.main_window.view_completed_execution()
                    elif eligibility.get("can_activate_runtime"):
                        if self.main_window is None or not hasattr(
                            self.main_window, "activate_authoritative_execution"
                        ):
                            raise RuntimeError("The experiment cannot currently be loaded.")
                        eligibility = self.main_window.activate_authoritative_execution()
                    else:
                        self._set_status(
                            self._user_facing_eligibility_reason(
                                eligibility,
                                plan_state=self._execution_plan_state_text(live),
                            )
                        )
                        return
                self._apply_requested = True
                self._set_status(
                    (
                        "Completed experiment displayed read-only."
                        if can_view_completed
                        else "Experiment loaded."
                    )
                )
                self._allow_close_without_prompt = True
                self.accept()
            except Exception as exc:
                print(f"[ExperimentDesignDialog] experiment load error: {exc}")
                message = (
                    str(exc) if eligibility.get("review_dispense") else
                    "The completed experiment could not be displayed. See the application "
                    "logs for details."
                    if can_view_completed
                    else (
                        "The saved experiment could not be loaded. See the application "
                        "logs for details."
                    )
                )
                self._set_status(message, severity="error")
                QMessageBox.warning(
                    self,
                    (
                        "Could not view completed experiment"
                        if can_view_completed
                        else "Could not load experiment"
                    ),
                    message,
                )
            return
        if self._model_execution_is_read_only(self.model):
            self._set_status(
                "This experiment is locked and cannot be changed or finalized again."
            )
            return
        if self._editing_locked_by_gripper:
            self._set_status("Design is view-only while a printer head is loaded in the gripper.")
            return
        if self._reject_duplicate_reagent_labels(show_dialog=True) is not None:
            return

        if (
            not getattr(self, "_progress_protected", False)
            and not getattr(self, "_progress_reset_confirmed", False)
        ):
            get_status = getattr(self.model, "get_progress_status", None)
            status = get_status() if callable(get_status) else {}
            if status.get("has_printed_progress"):
                if not self.prepare_progress_policy_for_current_design():
                    return

        if self._reject_invalid_volume_inputs(show_dialog=True):
            return

        if self._can_reuse_current_generated_design():
            timer = getattr(self, "_auto_timer", None)
            if timer is not None:
                timer.stop()
            if not self._validate_plate_capacity(show_dialog=True):
                return
            self._refresh_stock_table()
            self._update_summary_labels()
            self._apply_target_color_state()
        else:
            self._run_design_optimization_flow(
                show_failure_dialog=True, show_capacity_dialog=True,
                on_complete=self._finish_computed_design,
            )
            return

        self._finish_computed_design()

    def _finish_computed_design(self):
        self._persist_design_identity_registry_entries()
        has_prepared_plan = bool(
            getattr(self.model, "execution_plan_file_path", None)
            and os.path.isfile(self.model.execution_plan_file_path)
        )
        try:
            if has_prepared_plan and isinstance(self.model, ExperimentModel) and self.model.get_execution_plan_snapshot() is None:
                raise RuntimeError("A saved plan appeared in this folder. Reload it before finalizing.")
            if not has_prepared_plan:
                if isinstance(self.model, ExperimentModel):
                    self.model.require_unrun_design()
                self._ensure_experiment_dir()
                self.model.save_experiment()

            if self.main_window is not None and hasattr(self.main_window, "complete_experiment_design"):
                handoff = {
                    "load_progress": getattr(
                        self, "_preserve_progress_on_finish", False
                    )
                }
                if has_prepared_plan:
                    handoff["requested_name"] = (
                        self.exp_name_edit.text().strip() or "Untitled"
                    )
                with self._editor_handoff() as live:
                    if live is None:
                        return
                    self.main_window.complete_experiment_design(**handoff)
                self._apply_requested = True
        except Exception as e:
            message = str(e) or "Unknown error applying the experiment design."
            self._set_status(message, severity="error")
            QMessageBox.warning(self, "Could not apply experiment design", message)
            print(f"[ExperimentDesignDialog] finish handoff error: {e}")
            return

        # Close dialog after explicit apply.
        self._set_status("Design finalized and saved. Closing...", severity="success")
        self._mark_draft_saved()
        self._allow_close_without_prompt = True
        self.accept()

    def _effective_status_severity(self) -> str:
        severity = str(getattr(self, "_status_severity", "info") or "info")
        if severity == "success" and getattr(self, "_stock_table_stale_active", False):
            return "info"  # Old results are not ready for the current inputs.
        return severity if severity in self.STATUS_SEVERITIES else "info"

    def _refresh_design_information_style(self):
        severity = self._effective_status_severity()
        table = getattr(self, "stock_table", None)
        if table is not None:
            table_style = ("QTableWidget { border:1px solid #8a0303; }"
                           if severity == "error" and getattr(self, "_stock_table_stale_active", False)
                           else "")
            if table.styleSheet() != table_style:
                table.setStyleSheet(table_style)
        stock_heading = getattr(self, "stock_warning_heading_lbl", None)
        if stock_heading is not None:
            stock_heading.setText("Stock Solution Warning" if severity == "error" else "Stock Results")
            stock_heading.setStyleSheet(
                "color:#8a0303; font-weight:600;" if severity == "error" else "font-weight:600;"
            )
        border_color = {
            "error": "#8a0303",
            "warning": "#c58a00",
        }.get(severity, "#8c8c8c")

        panel = getattr(self, "design_information_panel", None)
        if panel is not None:
            panel.setStyleSheet(
                "QGroupBox#designInformationPanel {"
                f" border:2px solid {border_color};"
                " border-radius:4px; margin-top:8px;"
                "}"
                "QGroupBox#designInformationPanel::title {"
                " subcontrol-origin:margin; subcontrol-position:top left;"
                " left:8px; padding:0 4px;"
                "}"
            )

        heading = getattr(self, "status_heading_lbl", None)
        if heading is not None:
            heading_text = {
                "error": "Error",
                "warning": "Warning",
                "success": "Ready",
                "info": "Status",
            }[severity]
            heading_color = {
                "error": "#8a0303",
                "warning": "#996515",
            }.get(severity)
            heading.setText(heading_text)
            heading.setStyleSheet(
                f"color:{heading_color}; font-weight:600;"
                if heading_color
                else "font-weight:600;"
            )

        tip_visible = bool(getattr(self, "_status_tip_text", "")) and severity != "error"
        for attribute_name in ("tip_heading_lbl", "tip_lbl"):
            widget = getattr(self, attribute_name, None)
            if widget is not None:
                widget.setVisible(tip_visible)

    def _set_tip(self, msg: str = ""):
        message = str(msg or "")
        self._status_tip_text = message
        label = getattr(self, "tip_lbl", None)
        if label is not None:
            label.setToolTip(message)
            label.setText(message)
        self._refresh_design_information_style()

    def _set_status(self, msg: str, severity: str = "info"):
        normalized = str(severity or "info").lower()
        if normalized not in self.STATUS_SEVERITIES:
            raise ValueError(f"Unsupported status severity: {severity}")
        message = str(msg or "")
        compatibility_information = self._legacy_resolution_policy_information()
        if (
            message
            and compatibility_information
            and compatibility_information not in message
        ):
            message = f"{message} {compatibility_information}"
            if normalized == "success":
                normalized = "info"
        self._status_severity = normalized
        self.status_lbl.setToolTip(message)
        self.status_lbl.setText(message)
        if normalized == "error":
            self._set_tip("")
        else:
            self._refresh_design_information_style()

    @staticmethod
    def _fmt_stock_conc_display(x, sig_figs: int = 3) -> str:
        try:
            value = Decimal(str(x))
        except (InvalidOperation, TypeError, ValueError):
            return str(x)

        if not value.is_finite():
            return str(x)
        if value == 0:
            return "0"

        exponent = value.adjusted() - (int(sig_figs) - 1)
        quantum = Decimal(f"1e{exponent}")
        rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
        text = format(rounded, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("-0", "+0") else text

    @staticmethod
    def _fmt_num(x) -> str:
        try:
            xv = float(x)
            # show as int if very close
            if abs(xv - round(xv)) < 1e-9:
                return str(int(round(xv)))
            return f"{xv:.3f}".rstrip("0").rstrip(".")
        except Exception:
            return str(x)

    def _confirm_unsaved_changes(self, action_text: str, after_save=None) -> bool:
        if (
            getattr(self, "_allow_close_without_prompt", False)
            or not self._draft_is_dirty()
            or self._model_execution_is_read_only(self.model)
        ):
            return True
        if getattr(self, "_unsaved_prompt_active", False):
            return False

        self._unsaved_prompt_active = True
        try:
            prompt = QMessageBox(self)
            prompt.setWindowTitle("Unsaved Experiment Design")
            prompt.setIcon(QMessageBox.Warning)
            prompt.setText(
                f"This experiment design has unsaved changes. Save them before {action_text}?"
            )
            prompt.setInformativeText(
                "Save Draft validates and writes the current design. Discard Changes "
                "continues without saving."
            )
            save_button = prompt.addButton("Save Draft", QMessageBox.AcceptRole)
            discard_button = prompt.addButton(
                "Discard Changes", QMessageBox.DestructiveRole
            )
            cancel_button = prompt.addButton("Cancel", QMessageBox.RejectRole)
            prompt.setDefaultButton(save_button)
            prompt.setEscapeButton(cancel_button)
            prompt.exec()
            clicked = prompt.clickedButton()
            if clicked is save_button:
                self._on_save_design(on_saved=after_save)
                return False
            if clicked is discard_button:
                return True
            return False
        finally:
            self._unsaved_prompt_active = False

    def reject(self):
        ui = getattr(self, "_optimization_ui", None)
        if ui is not None:
            ui.close_when_finished(self.reject)
            return
        if not self._confirm_unsaved_changes("closing the editor", self.close):
            return
        self._allow_close_without_prompt = True
        super().reject()
        
    def closeEvent(self, event):
        """
        Protect unsaved drafts, then perform close-time cleanup.
        """
        ui = getattr(self, "_optimization_ui", None)
        if ui is not None:
            event.ignore()
            ui.close_when_finished(self.close)
            return
        if not self._confirm_unsaved_changes("closing the editor", self.close):
            event.ignore()
            return
        self._allow_close_without_prompt = True
        try:
            self._auto_timer.stop()
        except Exception:
            pass

        try:
            if self._gripper_lock_connection is not None:
                self.main_window.model.rack_model.gripper_updated.disconnect(self._refresh_all_lock_states)
                self._gripper_lock_connection = None
        except Exception:
            pass

        super().closeEvent(event)
