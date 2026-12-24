"""Stock preparation worksheet and dilution calculator."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from Model import ExperimentModel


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
