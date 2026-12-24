"""Additional condition editing and read-only reaction previews."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from Model import AdditionalConditionSpec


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
