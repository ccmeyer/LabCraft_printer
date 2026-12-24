"""Operator review of proposed coordinates, calibration evidence and saved locations."""

from __future__ import annotations

import copy
import json

from PySide6 import QtWidgets
from PySide6.QtWidgets import QMessageBox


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
