"""Qt presentation for the live characterization table and browse-only history."""

from datetime import datetime

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor

from CalibrationResultGrouping import (
    characterization_result_set_options,
    enrich_characterization_result_sets,
)


SUMMARY_RAW_ROW_ROLE = Qt.UserRole + 100
SUMMARY_SORT_ROLE = Qt.UserRole + 101


def _build_summary_muted_brush(color_dict):
    muted_hex = (
        (color_dict or {}).get("muted_text")
        or (color_dict or {}).get("light_gray")
        or (color_dict or {}).get("gray")
        or None
    )
    if muted_hex:
        return QBrush(QColor(muted_hex))
    return QBrush(QColor(255, 255, 255, 150))


def _summary_row_fingerprint(row):
    row = dict(row or {})

    def _normalize(value):
        if value is None:
            return None
        if isinstance(value, bool):
            return bool(value)
        if isinstance(value, (int, float)):
            try:
                return round(float(value), 9)
            except Exception:
                return value
        return str(value)

    return (
        _normalize(row.get("run_id")),
        _normalize(row.get("phase")),
        _normalize(row.get("timestamp")),
        _normalize(row.get("pw_us")),
        _normalize(row.get("pressure_psi")),
        _normalize(row.get("mean_nL")),
    )


def _characterization_table_stylesheet():
    return (
        "QTableView {"
        " border: 1px solid rgba(255, 255, 255, 40);"
        " alternate-background-color: transparent;"
        "}"
        "QTableView::item {"
        " padding: 4px 6px;"
        " border-bottom: 1px solid rgba(255, 255, 255, 22);"
        "}"
        "QHeaderView::section {"
        " padding: 4px 6px;"
        "}"
    )


_CHARACTERIZATION_COLUMN_WIDTHS = {
    "applied_marker": 30,
    "phase_label": 104,
    "pressure_psi": 88,
    "cv_pct": 52,
    "mean_nL": 78,
    "volume_difference": 66,
    "pw_us": 60,
    "result_set_no": 42,
    "timestamp_display": 86,
    "status_label": 72,
}


def _configure_characterization_table_view(table, model):
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.setAlternatingRowColors(False)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
    table.setMinimumHeight(220)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
    table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
    table.setStyleSheet(_characterization_table_stylesheet())
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionsClickable(True)
    header.setSortIndicatorShown(False)
    for idx, column in enumerate(model.columns()):
        key = column["key"]
        width = _CHARACTERIZATION_COLUMN_WIDTHS.get(key, 72)
        if key == "timestamp_display" and model.recorded_display_mode == "full":
            width = 150
        if key == "applied_marker":
            header.setSectionResizeMode(idx, QtWidgets.QHeaderView.Fixed)
        elif key == "status_label":
            header.setSectionResizeMode(idx, QtWidgets.QHeaderView.Stretch)
        else:
            header.setSectionResizeMode(idx, QtWidgets.QHeaderView.Interactive)
        table.setColumnWidth(idx, width)


def _synthetic_record_state_label(row):
    state = str((row or {}).get("application_record_state") or "").strip().lower()
    return {
        "pending_apply": "Pending Apply",
        "generated_unapplied": "Generated — Not Applied",
        "applied_history": "Applied History",
    }.get(state, "")


class CharacterizationSummaryTableModel(QtCore.QAbstractTableModel):
    def __init__(
        self,
        parent=None,
        *,
        include_recorded=False,
        recorded_display_mode="full",
        muted_brush=None,
        applied_brush=None,
        synthetic_brush=None,
    ):
        super().__init__(parent)
        self._include_recorded = bool(include_recorded)
        self.recorded_display_mode = str(recorded_display_mode or "full").strip().lower()
        if self.recorded_display_mode not in {"full", "time"}:
            raise ValueError("recorded_display_mode must be 'full' or 'time'")
        self._muted_brush = muted_brush or QBrush(QColor(255, 255, 255, 150))
        self._applied_brush = applied_brush or QBrush(QColor(59, 130, 246, 64))
        self._synthetic_brush = synthetic_brush or QBrush(QColor(245, 158, 11, 72))
        self._applied_row_fingerprint = None
        self._rows = []
        self._recorded_display_values = []
        self._columns = self._build_columns()

    @staticmethod
    def _format_float(value, ndigits):
        if value is None:
            return ""
        try:
            return f"{float(value):.{ndigits}f}"
        except Exception:
            return str(value)

    @staticmethod
    def _display_status(row):
        valid = row.get("valid")
        if str(row.get("row_state") or "") == "in_progress":
            if valid is True:
                return "In progress — Valid"
            if valid is False:
                return "In progress — Flagged"
            return "In progress"
        if valid is True:
            return "Valid"
        if valid is False:
            return "Flagged"
        return ""

    @staticmethod
    def _status_sort_value(row):
        valid = row.get("valid")
        if valid is True:
            return 0
        if valid is False:
            return 1
        return 2

    def _is_applied_row(self, row):
        return (
            self._applied_row_fingerprint is not None
            and _summary_row_fingerprint(row) == self._applied_row_fingerprint
        )

    @staticmethod
    def _compact_recorded_time(value):
        if value in (None, ""):
            return ""
        text = str(value)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return text
        return parsed.strftime("%H:%M:%S")

    def _build_columns(self):
        right = int(Qt.AlignRight | Qt.AlignVCenter)
        left = int(Qt.AlignLeft | Qt.AlignVCenter)
        center = int(Qt.AlignCenter)
        columns = [
            {
                "key": "applied_marker",
                "label": "✓",
                "alignment": center,
                "display": lambda row: "✓" if self._is_applied_row(row) else "",
                "sort": lambda row: 0 if self._is_applied_row(row) else 1,
            },
            {
                "key": "phase_label",
                "label": "Measurement",
                "alignment": left,
                "display": self._display_source,
                "sort": lambda row: str(row.get("phase_label") or "").lower(),
            },
            {
                "key": "pressure_psi",
                "label": "Pressure",
                "alignment": right,
                "display": lambda row: self._format_float(row.get("pressure_psi"), 3),
                "sort": lambda row: row.get("pressure_psi"),
            },
            {
                "key": "cv_pct",
                "label": "CV",
                "alignment": right,
                "display": lambda row: self._format_float(row.get("cv_pct"), 2),
                "sort": lambda row: row.get("cv_pct"),
            },
            {
                "key": "mean_nL",
                "label": "Volume",
                "alignment": right,
                "display": lambda row: self._format_float(row.get("mean_nL"), 3),
                "sort": lambda row: row.get("mean_nL"),
            },
            {
                "key": "volume_difference",
                "label": "Diff",
                "alignment": right,
                "display": self._display_difference,
                "sort": lambda row: row.get("volume_delta_nL"),
            },
            {
                "key": "pw_us",
                "label": "PW",
                "alignment": right,
                "display": lambda row: self._format_float(row.get("pw_us"), 0),
                "sort": lambda row: row.get("pw_us"),
            },
            {
                "key": "result_set_no",
                "label": "Set",
                "alignment": right,
                "display": lambda row: (
                    "Unlinked"
                    if row.get("row_role") == "unlinked_recheck"
                    else ("" if row.get("result_set_no") is None else str(row.get("result_set_no")))
                ),
                "sort": lambda row: row.get("result_set_no"),
            },
        ]
        if self._include_recorded:
            columns.append(
                {
                    "key": "timestamp_display",
                    "label": "Time" if self.recorded_display_mode == "time" else "Recorded",
                    "alignment": left,
                    "display": lambda row: str(row.get("timestamp_display") or ""),
                    "sort": lambda row: row.get("timestamp") or "",
                }
            )
        columns.append(
            {
                "key": "status_label",
                "label": "Status",
                "alignment": left,
                "display": self._display_status,
                "sort": self._status_sort_value,
            }
        )
        return columns

    @staticmethod
    def _display_source(row):
        role = str(row.get("row_role") or "")
        if role == "recheck":
            return f"\u21b3 Recheck {row.get('recheck_no') or ''}".rstrip()
        if role == "unlinked_recheck":
            return "\u21b3 Unlinked recheck"
        return str(row.get("phase_label") or "")

    @staticmethod
    def _display_difference(row):
        if str(row.get("row_role") or "") not in {"recheck", "unlinked_recheck"}:
            return "\u2014"
        try:
            delta = float(row.get("volume_delta_nL"))
        except (TypeError, ValueError):
            return "\u2014"
        return f"{delta:+.3f}"

    @staticmethod
    def _difference_tooltip(row):
        try:
            delta = float(row.get("volume_delta_nL"))
        except (TypeError, ValueError):
            return None
        detail = f"Difference from original candidate: {delta:+.3f} nL"
        try:
            percent = float(row.get("volume_delta_percent"))
        except (TypeError, ValueError):
            return detail
        return f"{detail} ({percent:+.1f}%)"

    def columns(self):
        return self._columns

    def column_index(self, key):
        for idx, column in enumerate(self._columns):
            if column["key"] == key:
                return idx
        raise KeyError(key)

    def set_rows(self, rows):
        prepared_rows = [dict(row) for row in (rows or [])]
        recorded_display_values = (
            [
                self._compact_recorded_time(row.get("timestamp_display"))
                for row in prepared_rows
            ]
            if self.recorded_display_mode == "time"
            else []
        )
        self.beginResetModel()
        self._rows = prepared_rows
        self._recorded_display_values = recorded_display_values
        self.endResetModel()

    def set_applied_row_fingerprint(self, fingerprint):
        fingerprint = None if fingerprint is None else tuple(fingerprint)
        if fingerprint == self._applied_row_fingerprint:
            return
        self._applied_row_fingerprint = fingerprint
        if self.rowCount() <= 0 or self.columnCount() <= 0:
            return
        top_left = self.index(0, 0)
        bottom_right = self.index(self.rowCount() - 1, self.columnCount() - 1)
        self.dataChanged.emit(
            top_left,
            bottom_right,
            [Qt.DisplayRole, Qt.ToolTipRole, Qt.BackgroundRole],
        )

    def raw_row_at(self, row):
        if row < 0 or row >= len(self._rows):
            return None
        return dict(self._rows[row])

    def rows_snapshot(self):
        return [dict(row) for row in self._rows]

    def rowCount(self, parent=QtCore.QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and 0 <= section < len(self._columns):
            column = self._columns[section]
            if role == Qt.DisplayRole:
                return column["label"]
            if role == Qt.ToolTipRole:
                if column["key"] == "applied_marker":
                    return "Applied to design"
                if column["key"] == "volume_difference":
                    return "Difference from original candidate (nL)"
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = self._columns[index.column()]
        key = column["key"]

        if (
            role in (Qt.DisplayRole, Qt.EditRole)
            and key == "timestamp_display"
            and self.recorded_display_mode == "time"
        ):
            return self._recorded_display_values[index.row()]
        if role in (Qt.DisplayRole, Qt.EditRole):
            return column["display"](row)
        if role == Qt.TextAlignmentRole:
            return column["alignment"]
        if role == SUMMARY_RAW_ROW_ROLE:
            return dict(row)
        if role == SUMMARY_SORT_ROLE:
            return column["sort"](row)
        if role == Qt.ToolTipRole:
            if key == "applied_marker" and self._is_applied_row(row):
                return "Applied to design"
            if key == "timestamp_display":
                return str(row.get("timestamp_display") or "")
            if key == "volume_difference":
                return self._difference_tooltip(row)
            if str(row.get("row_state") or "") == "in_progress":
                return (
                    "This result is saved as a canonical update but remains in progress. "
                    "Wait for the calibration process to complete before using it."
                )
            if row.get("synthetic") is True:
                fingerprint = str(row.get("synthetic_result_fingerprint") or "")
                limitations = ", ".join(row.get("synthetic_limitations") or [])
                detail = f"Synthetic SIL result {fingerprint}"
                state_label = _synthetic_record_state_label(row)
                if state_label:
                    detail = f"{detail}\nState: {state_label}"
                return f"{detail}\nLimitations: {limitations}" if limitations else detail
            invalid_reason = row.get("invalid_reason")
            if row.get("valid") is False and invalid_reason:
                return f"Invalid: {invalid_reason}"
            return None
        if role == Qt.BackgroundRole:
            if (
                self._applied_row_fingerprint is not None
                and _summary_row_fingerprint(row) == self._applied_row_fingerprint
            ):
                return self._applied_brush
            if row.get("synthetic") is True:
                return self._synthetic_brush
        if role == Qt.ForegroundRole and row.get("valid") is False:
            return self._muted_brush
        if role == Qt.FontRole and row.get("valid") is False:
            font = QtGui.QFont()
            font.setItalic(True)
            return font
        return None


class CharacterizationSummaryProxyModel(QtCore.QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._result_set_filter = "all"
        self._valid_only = False
        self._source_filter = "all"

    @staticmethod
    def _normalize_sort_value(value):
        if value is None:
            return (1, "")
        if isinstance(value, bool):
            return (0, int(value))
        if isinstance(value, (int, float)):
            return (0, float(value))
        return (0, str(value).lower())

    def _raw_row(self, source_row):
        model = self.sourceModel()
        if model is None or not hasattr(model, "raw_row_at"):
            return {}
        return model.raw_row_at(source_row) or {}

    def setCurrentRunOnly(self, enabled):
        """Compatibility shim for tests and extensions using the former run toggle."""
        self.setResultSetFilter("latest" if enabled else "all")

    def setResultSetFilter(self, selection):
        normalized = str(selection or "all").strip()
        if normalized == "":
            normalized = "all"
        if self._result_set_filter == normalized:
            return
        self._result_set_filter = normalized
        self.invalidateFilter()

    def setValidOnly(self, enabled):
        enabled = bool(enabled)
        if self._valid_only == enabled:
            return
        self._valid_only = enabled
        self.invalidateFilter()

    def setSourceFilter(self, source_key):
        normalized = str(source_key or "all").strip().lower()
        if normalized not in ("all", "sweep", "search", "recheck", "stream", "synthetic"):
            normalized = "all"
        if self._source_filter == normalized:
            return
        self._source_filter = normalized
        self.invalidateFilter()

    def _matches_result_set(self, row):
        if self._result_set_filter == "latest":
            return bool(row.get("is_latest_result_set"))
        if self._result_set_filter not in {"all", "latest"}:
            return str(row.get("result_set_key") or "") == self._result_set_filter
        return True

    def _matches_source(self, row):
        if self._source_filter == "all":
            return True
        source_key = row.get("source_filter_key") or row.get("phase")
        return str(source_key or "").strip().lower() == self._source_filter

    def _candidate_has_visible_child(self, row):
        if row.get("row_role") != "candidate":
            return False
        candidate_key = str(row.get("candidate_key") or "")
        model = self.sourceModel()
        for index in range(model.rowCount() if model is not None else 0):
            child = self._raw_row(index)
            if (
                child.get("row_role") == "recheck"
                and str(child.get("candidate_key") or "") == candidate_key
                and self._matches_result_set(child)
                and self._matches_source(child)
                and (not self._valid_only or child.get("valid") is True)
            ):
                return True
        return False

    def filterAcceptsRow(self, source_row, source_parent):
        row = self._raw_row(source_row)
        if not row:
            return False
        if not self._matches_result_set(row):
            return False
        matches = self._matches_source(row) and (
            not self._valid_only or row.get("valid") is True
        )
        return bool(matches or self._candidate_has_visible_child(row))

    def lessThan(self, left, right):
        left_row = self._raw_row(left.row())
        right_row = self._raw_row(right.row())
        left_candidate = str(left_row.get("candidate_key") or left_row.get("row_identity_key") or left.row())
        right_candidate = str(right_row.get("candidate_key") or right_row.get("row_identity_key") or right.row())
        descending = self.sortOrder() == Qt.DescendingOrder

        if left_candidate == right_candidate:
            def child_rank(row):
                if row.get("row_role") == "candidate":
                    return 0
                return int(row.get("recheck_no") or 1)

            left_rank = child_rank(left_row)
            right_rank = child_rank(right_row)
            return left_rank > right_rank if descending else left_rank < right_rank

        model = self.sourceModel()
        key = ""
        if model is not None and hasattr(model, "columns"):
            columns = model.columns()
            if 0 <= left.column() < len(columns):
                key = str(columns[left.column()].get("key") or "")

        def anchor_value(row, fallback):
            anchor = row.get("candidate_sort_anchor")
            if not isinstance(anchor, dict):
                return fallback
            if key == "status_label":
                valid = anchor.get("valid")
                return 0 if valid is True else (1 if valid is False else 2)
            if key == "volume_difference":
                return anchor.get("mean_nL")
            return anchor.get(key, fallback)

        left_value = anchor_value(left_row, left.data(SUMMARY_SORT_ROLE))
        right_value = anchor_value(right_row, right.data(SUMMARY_SORT_ROLE))
        left_normalized = self._normalize_sort_value(left_value)
        right_normalized = self._normalize_sort_value(right_value)
        if left_normalized == right_normalized:
            return left_candidate < right_candidate
        return left_normalized < right_normalized


def _populate_result_set_selector(combo, rows, *, default_selection):
    previous = str(combo.currentData() or default_selection)
    options = characterization_result_set_options(rows)
    latest = next((item for item in options if item.get("is_latest_result_set")), None)
    latest_label = "Latest"
    if latest and latest.get("result_set_no") is not None:
        latest_label = f"Latest \u2014 Set {latest.get('result_set_no')}"

    blocker = QtCore.QSignalBlocker(combo)
    combo.clear()
    combo.addItem(latest_label, "latest")
    combo.addItem("All result sets", "all")
    for option in options:
        label = str(option.get("result_set_label") or "Unlinked rechecks")
        recorded = str(option.get("timestamp_display") or "").strip()
        phase = str(option.get("phase_label") or "").strip()
        suffix = " \u2014 ".join(part for part in (recorded, phase) if part)
        combo.addItem(f"{label} \u2014 {suffix}" if suffix else label, option["result_set_key"])
    index = combo.findData(previous)
    if index < 0:
        index = combo.findData(default_selection)
    combo.setCurrentIndex(max(index, 0))
    combo.setToolTip(combo.currentText())
    del blocker


class CharacterizationHistoryDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, *, rows=None, muted_brush=None):
        super().__init__(parent)
        self.setWindowTitle("Characterization History")
        self.resize(980, 560)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        toolbar = QtWidgets.QHBoxLayout()
        toolbar.setSpacing(8)
        self.history_result_set_combo = QtWidgets.QComboBox()
        self.history_valid_only_checkbox = QtWidgets.QCheckBox("Valid only")
        self.history_source_combo = QtWidgets.QComboBox()
        self.history_source_combo.addItem("All", "all")
        self.history_source_combo.addItem("Sweep", "sweep")
        self.history_source_combo.addItem("Search", "search")
        self.history_source_combo.addItem("Recheck", "recheck")
        self.history_source_combo.addItem("Stream", "stream")
        self.history_source_combo.addItem("Synthetic", "synthetic")
        self.history_showing_label = QtWidgets.QLabel("")

        toolbar.addWidget(QtWidgets.QLabel("Result set:"))
        toolbar.addWidget(self.history_result_set_combo)
        toolbar.addWidget(self.history_valid_only_checkbox)
        toolbar.addWidget(QtWidgets.QLabel("Source:"))
        toolbar.addWidget(self.history_source_combo)
        toolbar.addStretch(1)
        toolbar.addWidget(self.history_showing_label)
        layout.addLayout(toolbar)

        self.history_table = QtWidgets.QTableView()
        self.history_table_model = CharacterizationSummaryTableModel(
            self,
            include_recorded=True,
            muted_brush=muted_brush,
        )
        self.history_table_proxy_model = CharacterizationSummaryProxyModel(self)
        self.history_table_proxy_model.setSourceModel(self.history_table_model)
        self.history_table.setModel(self.history_table_proxy_model)
        _configure_characterization_table_view(self.history_table, self.history_table_model)
        layout.addWidget(self.history_table, 1)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        close_btn = buttons.button(QtWidgets.QDialogButtonBox.Close)
        if close_btn is not None:
            close_btn.clicked.connect(self.close)
        layout.addWidget(buttons)

        self.history_result_set_combo.currentIndexChanged.connect(self._refresh_filters)
        self.history_valid_only_checkbox.toggled.connect(self._refresh_filters)
        self.history_source_combo.currentIndexChanged.connect(self._refresh_filters)
        self.history_table.horizontalHeader().sectionClicked.connect(self._handle_header_click)

        self._sort_column = self.history_table_model.column_index("timestamp_display")
        self._sort_order = Qt.DescendingOrder
        rows = enrich_characterization_result_sets(rows or [])
        self.history_table_model.set_rows(rows)
        _populate_result_set_selector(
            self.history_result_set_combo,
            rows,
            default_selection="all",
        )
        self._refresh_filters()
        self._apply_sort(self._sort_column, self._sort_order)

    def _update_count_label(self):
        visible = self.history_table_proxy_model.rowCount()
        total = self.history_table_model.rowCount()
        noun = "result" if total == 1 else "results"
        self.history_showing_label.setText(f"Showing {visible} of {total} {noun}")

    def _refresh_filters(self):
        self.history_table_proxy_model.setResultSetFilter(
            self.history_result_set_combo.currentData()
        )
        self.history_table_proxy_model.setValidOnly(self.history_valid_only_checkbox.isChecked())
        self.history_table_proxy_model.setSourceFilter(self.history_source_combo.currentData())
        self._update_count_label()

    def _apply_sort(self, column, order):
        self._sort_column = column
        self._sort_order = order
        header = self.history_table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(column, order)
        self.history_table_proxy_model.sort(column, order)

    def _handle_header_click(self, section):
        if self._sort_column == section:
            order = Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder else Qt.AscendingOrder
        else:
            order = Qt.AscendingOrder
        self._apply_sort(section, order)
