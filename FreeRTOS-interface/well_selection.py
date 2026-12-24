"""Reaction-well picker for automatic experiment layouts."""

from __future__ import annotations

from typing import Sequence

from PySide6 import QtCore
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from Model import Well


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
