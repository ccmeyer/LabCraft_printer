"""Operator feedback for a calibration process."""

from PySide6 import QtWidgets


class CalibrationVerdictDialog(QtWidgets.QDialog):
    """
    Operator verdict dialog shown after each calibration process run.
    """

    def __init__(self, parent=None, *, process_name: str = "", default_outcome: str = "success", error_message: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Calibration Verdict")
        self.resize(560, 360)

        layout = QtWidgets.QVBoxLayout(self)

        header = QtWidgets.QLabel(f"Process: {process_name or 'unknown'}")
        header.setWordWrap(True)
        layout.addWidget(header)

        form = QtWidgets.QFormLayout()
        self.outcome_combo = QtWidgets.QComboBox()
        self.outcome_combo.addItem("success")
        self.outcome_combo.addItem("failed")
        self.outcome_combo.addItem("unknown")
        idx = self.outcome_combo.findText(str(default_outcome or "unknown"))
        self.outcome_combo.setCurrentIndex(max(0, idx))

        self.failure_summary_edit = QtWidgets.QLineEdit()
        self.suspected_cause_edit = QtWidgets.QLineEdit()
        self.notes_edit = QtWidgets.QTextEdit()
        self.notes_edit.setPlaceholderText("Optional notes about behavior, observations, and next steps.")

        if error_message:
            self.failure_summary_edit.setText(str(error_message))

        form.addRow("Outcome:", self.outcome_combo)
        form.addRow("Failure Summary:", self.failure_summary_edit)
        form.addRow("Suspected Cause:", self.suspected_cause_edit)
        form.addRow("Notes:", self.notes_edit)
        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        ok_btn = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setText("Save Verdict")
        cancel_btn = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("Skip")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_verdict_payload(self):
        return {
            "outcome": self.outcome_combo.currentText().strip().lower(),
            "failure_summary": self.failure_summary_edit.text().strip(),
            "suspected_cause": self.suspected_cause_edit.text().strip(),
            "notes": self.notes_edit.toPlainText().strip(),
        }
