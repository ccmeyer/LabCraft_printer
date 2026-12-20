"""Read-only inspection of one saved plate. The editor owns loading and review."""

from PySide6 import QtCore, QtWidgets

from DispenseResult import DispenseResult
from ExecutionResumeStore import DispenseBinding


def _label(text):
    label = QtWidgets.QLabel()
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    return label


class _Deliveries(QtCore.QAbstractTableModel):
    columns = (
        ("Well", "well"), ("Stock", "stock"), ("Status", "state"), ("Suspect", "suspect"),
        ("Target", "target"), ("Credited", "credited"), ("Outstanding", "outstanding"),
        ("If approved, left", "after_review"), ("Saved", "saved"),
        ("Credited pairs × nL", "credited_segments"), ("Current head", "head"),
        ("Current nL per pair", "volume_nL"), ("Current calibration", "calibration"),
    )

    def __init__(self, rows, parent):
        super().__init__(parent)
        self.all_rows = self.rows = rows

    def select(self, key):
        self.beginResetModel()
        if key == "suspect":
            self.rows = [r for r in self.all_rows if r["suspect"]]
        elif key:
            self.rows = [r for r in self.all_rows if r["state"] == key]
        else:
            self.rows = self.all_rows
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role):
        if role == QtCore.Qt.DisplayRole and orientation == QtCore.Qt.Horizontal:
            return self.columns[section][0]

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid() or role not in (QtCore.Qt.DisplayRole, QtCore.Qt.ToolTipRole):
            return None
        key = self.columns[index.column()][1]
        value = self.rows[index.row()][key]
        if key == "suspect":
            return "Yes" if value else ""
        if key == "credited_segments":
            return " + ".join(f"{s['count']} × {s['volume_nL']:g}" for s in value) or "—"
        return "—" if value is None else str(value)


def _history(report):
    lines = []
    for item in report["pending"]:
        receipt = item.get("dispense", {}).get("result")
        lines.append(f"Pending • {item['well_id']} / {item['stock_id']}")
        if item.get("dispense", {}).get("observations"):
            lines.append(DispenseBinding.from_dict(item["dispense"]).observation_summary())
        elif receipt:
            result = DispenseResult(**receipt)
            lines.append(f"{result.summary()} Stop reason — {result.reason}.")
        else:
            lines.append("No verified result. Do not repeat this command.")
    last = report["last_completed_command"]
    if last:
        lines.append(f"Last completed command • {last['well_id']} / {last['stock_id']} • "
                     f"{last['commanded_droplets']} pairs • {last['completed_at_utc']}")
    for item in report["decisions"]:
        intent = item["intent"]
        binding = intent["dispense"]
        receipt = binding["result"]
        lines.append(
            f"{item['reviewed_at_utc']} • Revision {item['plan_revision']} • "
            f"{intent['well_id']} / {intent['stock_id']} • Head {binding['printer_head_id']}\n"
            f"Accepted {receipt['print_completed']} of {receipt['requested']} pairs "
            f"at {binding['effective_volume_nL']:g} nL. Total credited {item['credited_total']}. "
            f"Command {receipt['sequence']} stopped for {receipt['reason']}."
        )
    for event in report["calibration_boundaries"]:
        partial = ", ".join(f"{wid} ({count})" for wid, count in event.get("partial_counts", []))
        lines.append(
            f"{event['recorded_at_utc']} • Revision {event['revision']} • {event['stock_id']} • "
            f"{event['reason']}\n"
            f"Head {event['previous_head_id']} at {event['previous_volume_nL']:g} nL → "
            f"{event['printer_head_id']} at {event['volume_nL']:g} nL.\n"
            f"Previously complete — {', '.join(event['completed_wells']) or 'none'}. "
            f"Partial — {partial or 'none'}. Suspect — {', '.join(event['suspect_wells']) or 'none'}."
        )
    return "\n\n".join(lines) or "No pending commands, accepted interruptions or calibration changes."


class ExecutionRecoveryDialog(QtWidgets.QDialog):
    def __init__(self, parent, report, guidance, action, export):
        super().__init__(parent)
        self.setWindowTitle("Recovery and history")
        self.resize(980, 610)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(_label(
            f"{report['plate']} • {report['state'].capitalize()} • Revision {report['revision']} • "
            f"Plan {report['plan_id']}"))
        self.guidance = _label(guidance)
        layout.addWidget(self.guidance)
        if report["state"] == "active" and report["missing_calibration"]:
            layout.addWidget(_label(
                "A saved calibration is missing. Check the head and apply a valid calibration "
                "before further printing with " + ", ".join(report["missing_calibration"]) + "."))
        rows = report["deliveries"]
        layout.addWidget(_label(
            f"{report['completed_wells']} of {report['total_wells']} wells complete. "
            f"Well and stock combinations — {sum(r['state'] == 'remaining' for r in rows)} remaining, "
            f"{sum(r['state'] == 'review' for r in rows)} awaiting review, "
            f"{sum(r['state'] == 'uncertain' for r in rows)} uncertain, "
            f"{sum(r['suspect'] for r in rows)} flagged suspect."))
        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs, 1)
        self.table = QtWidgets.QTableView()
        self.table.setModel(_Deliveries(rows, self.table))
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.resizeColumnsToContents()
        counts = QtWidgets.QWidget()
        counts_layout = QtWidgets.QVBoxLayout(counts)
        self.filter = QtWidgets.QComboBox()
        self.filter.setAccessibleName("Filter well and stock counts")
        self.filter.addItem("All well and stock combinations", "")
        for key, label in (("review", "Awaiting review"), ("uncertain", "Uncertain"),
                           ("suspect", "Flagged suspect"), ("remaining", "Remaining"), ("complete", "Complete")):
            count = sum(r["suspect"] if key == "suspect" else r["state"] == key for r in rows)
            if count:
                self.filter.addItem(f"{label} ({count})", key)
        self.filter.currentIndexChanged.connect(self._filter_changed)
        counts_layout.addWidget(self.filter)
        counts_layout.addWidget(self.table, 1)
        tabs.addTab(counts, "Well and stock counts")
        self.history = QtWidgets.QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlainText(_history(report))
        tabs.addTab(self.history, "Commands and calibrations")
        layout.addWidget(_label(
            "Counts are in pulse pairs. A dash means unknown or inapplicable. A saved count can await "
            "approval after an interruption. Suspect wells retain their recorded counts. " + report["notice"]))
        layout.addWidget(_label(
            "Create Editable Copy starts a new plate with no progress. Never use a copy to continue this plate."))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        self.export_button = buttons.addButton("Export report…", QtWidgets.QDialogButtonBox.ActionRole)
        self.export_button.clicked.connect(export)
        self.action = None
        if action:
            self.action = buttons.addButton(action, QtWidgets.QDialogButtonBox.ActionRole)
            self.action.clicked.connect(self.accept)
        for button in buttons.buttons():
            button.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Close).setDefault(True)
        layout.addWidget(buttons)

    def _filter_changed(self):
        self.table.model().select(self.filter.currentData())
