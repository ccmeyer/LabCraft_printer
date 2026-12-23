"""Qt presentation for the experiment audit timeline."""

import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QHeaderView

from ExperimentAuditReader import ExperimentAuditReader, build_audit_markdown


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
