"""Preview uploaded reaction designs and return reviewed inputs to the editor."""

from __future__ import annotations

import copy
import math
import os
from typing import TYPE_CHECKING, Any, Dict, Mapping, Sequence

import pandas as pd
from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from PrintingModes import (
    PRINTING_MODE_DROPLET, PRINTING_MODE_STREAM,
    normalize_printing_mode, printing_mode_default_ejection_volume_nl,
)
from OptimizationJobs import input_fingerprint, optimization_job_manager
from experiment_design_inputs import (
    _apply_volume_issue_style, _model_execution_is_read_only,
    _printed_final_volume_issue, _user_facing_stock_solution_text,
)
from optimization_ui import _OptimizationProgress, _submit_optimization_ui_job

if TYPE_CHECKING:
    from Model import ExperimentModel


class _NoElideTableItemDelegate(QtWidgets.QStyledItemDelegate):
    """Render table cells without replacing visible text with ellipses."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.textElideMode = Qt.TextElideMode.ElideNone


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

        def can_publish():
            if _model_execution_is_read_only(self.model):
                return False
            gripper_locked = getattr(self.parent(), "_gripper_edit_lock_is_active", None)
            return not (callable(gripper_locked) and gripper_locked())

        def finished(outcome):
            if (outcome.status != "succeeded"
                    or input_fingerprint(self._feasibility_job_options()) != fingerprint
                    or _model_execution_is_read_only(self.model)):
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
            can_publish,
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
