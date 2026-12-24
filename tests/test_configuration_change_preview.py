import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QDialog, QLabel, QMainWindow, QPlainTextEdit

from ConfigurationSafetyPolicy import ConfigurationChangeGuard, load_configuration_change_policy, parse_safety_bounds
from View import (
    ConfigurationChangePreviewDialog,
    ControlledCalibrationPromotionDialog,
    LocationVerificationDialog,
    MainWindow,
)
from tests.fakes.fake_qt import drive_modal


def _assessment(*, y_delta=9000):
    preset = Path(__file__).resolve().parents[1] / "FreeRTOS-interface" / "Presets"
    docs = {
        name: json.loads((preset / name).read_text(encoding="utf-8"))
        for name in ("Locations.json", "Plates.json", "Settings.json", "Obstacles.json")
    }
    proposed = copy.deepcopy(docs["Locations.json"])
    proposed["camera"]["Y"] += y_delta
    guard = ConfigurationChangeGuard(load_configuration_change_policy(), parse_safety_bounds(docs["Obstacles.json"]))
    return guard.assess(
        before_documents=docs,
        proposed_documents={"Locations.json": proposed},
        workflow="named_location_modify",
        target_keys=("camera",),
        hardware_profile="current",
    )


def test_preview_requires_checkbox_and_returns_proposal_bound_confirmation(qapp, monkeypatch):
    assessment = _assessment()
    proposal_hash = assessment["proposal_sha256"]
    dialog = ConfigurationChangePreviewDialog(assessment)
    assessment.update(_assessment(y_delta=25))
    assert assessment["proposal_sha256"] != proposal_hash
    warnings = []
    monkeypatch.setattr("View.QMessageBox.warning", lambda *args: warnings.append(args))
    dialog.operator_edit.setText("Alice")
    dialog.reason_edit.setText("Camera recalibration")
    dialog.action_button.click()
    assert dialog.outcome == "cancelled"
    assert warnings and "Acknowledge" in warnings[-1][2]

    dialog.acknowledge.click()
    dialog.action_button.click()
    assert dialog.outcome == "accepted"
    result = dialog.result_payload()
    assert result["confirmation"] == {
        "proposal_sha256": proposal_hash,
        "acknowledged": True,
        "acknowledgement_version": assessment["confirmation_version"],
    }


@pytest.mark.parametrize("outcome", ["accepted", "cancelled", "rejected"])
def test_main_window_commits_only_an_accepted_preview(qapp, monkeypatch, outcome):
    assessment = _assessment(y_delta=100_000 if outcome == "rejected" else 9000)
    proposal = {"assessment": assessment}
    window = MainWindow.__new__(MainWindow)
    QMainWindow.__init__(window)
    controller = Mock()
    window.controller = controller
    controller.commit_guarded_configuration_proposal.return_value = True
    warning = Mock()
    monkeypatch.setattr("View.QMessageBox.warning", warning)

    def review():
        result = window.review_guarded_configuration_proposal(proposal, title="Camera")
        assert result is (outcome == "accepted")

    def respond(dialog):
        dialog.operator_edit.setText("Alice")
        dialog.reason_edit.setText("Camera recalibration")
        if outcome == "rejected":
            assert "outside_global_bounds_y" in dialog.findChild(QPlainTextEdit).toPlainText()
        else:
            dialog.acknowledge.click()
        if outcome == "cancelled":
            dialog.cancel_button.click()
        else:
            dialog.action_button.click()

    drive_modal(qapp, review, ConfigurationChangePreviewDialog, respond)
    warning.assert_not_called()

    if outcome == "accepted":
        controller.commit_guarded_configuration_proposal.assert_called_once_with(
            proposal, operator="Alice", reason="Camera recalibration",
            confirmation={
                "proposal_sha256": assessment["proposal_sha256"],
                "acknowledged": True,
                "acknowledgement_version": assessment["confirmation_version"],
            },
        )
        controller.record_configuration_attempt.assert_not_called()
    else:
        controller.commit_guarded_configuration_proposal.assert_not_called()
        controller.record_configuration_attempt.assert_called_once_with(
            event_type=outcome, operator="Alice", reason="Camera recalibration",
            workflow=assessment["workflow"],
            details={"stage": "guard_preview", "guard_assessment": assessment},
        )
        controller.discard_configuration_capture_evidence.assert_called_once_with(assessment["workflow"])


def test_restore_preview_identifies_verified_backup_and_removed_target(qapp):
    assessment = _assessment()
    assessment["workflow"] = "configuration_restore"
    assessment["changes"] = [
        {
            "target_key": "qualification-unverified",
            "before": {"X": 1, "Y": 2, "Z": 3},
            "proposed": None,
            "signed_delta": {"X": None, "Y": None, "Z": None},
            "absolute_delta": {"X": None, "Y": None, "Z": None},
        }
    ]
    assessment["preconditions"] = {
        "captures": [],
        "restore": {
            "transaction_id": "00000000-0000-0000-0000-000000000123",
            "backup_manifest": {"raw_sha256": "a" * 64},
        },
    }

    dialog = ConfigurationChangePreviewDialog(assessment)

    assert dialog.table.item(0, 2).text() == "removed by exact backup"
    assert dialog.table.item(0, 6).text() == "removed"
    assert dialog.action_button.text() == "Restore Exact Backup and Revoke Changed Targets"
    labels = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "Verified backup transaction 00000000-0000-0000-0000-000000000123" in labels


def test_controlled_calibration_promotion_uses_review_checkbox_without_json(qapp, monkeypatch):
    candidate = {
        "target_key": "plate:plate-a",
        "workflow": "plate_calibration",
        "source_event_path": "history/configuration_events/0001-source.json",
        "source_created_at_utc": "2026-08-23T00:00:00Z",
        "integrity": "verified",
        "proposal_sha256": "a" * 64,
        "captures": [
            {
                "target_key": "top_left",
                "captured_position": {"X": 1, "Y": 2, "Z": 3},
                "expected_position": {"X": 1, "Y": 2, "Z": 3},
                "ready": True,
                "reason_codes": [],
            }
        ],
        "deltas": [],
    }
    dialog = ControlledCalibrationPromotionDialog(candidate)
    warnings = []
    monkeypatch.setattr("View.QMessageBox.warning", lambda *args: warnings.append(args))
    dialog.operator_edit.setText("Alice")
    dialog.reason_edit.setText("Review existing plate calibration")

    dialog.promote_button.click()
    assert warnings and "Acknowledge" in warnings[-1][2]
    assert dialog.result() == QDialog.Rejected

    dialog.acknowledge.click()
    dialog.promote_button.click()
    assert dialog.result() == QDialog.Accepted
    assert dialog.review_result() == {
        "operator": "Alice",
        "reason": "Review existing plate calibration",
    }


def test_location_verification_displays_values_and_requires_one_checkbox(
    qapp, monkeypatch
):
    snapshot = {
        "target_key": "location:pause",
        "value": {"X": 21060, "Y": 11415, "Z": 120050},
        "operator_default": "Conary-Codex",
        "acknowledgement_version": 1,
        "machine_id": "LC-001",
    }
    dialog = LocationVerificationDialog(snapshot)
    warnings = []
    monkeypatch.setattr("View.QMessageBox.warning", lambda *args: warnings.append(args))

    assert dialog.operator_edit.text() == "Conary-Codex"
    assert "120050" in "\n".join(
        child.toPlainText() for child in dialog.findChildren(QPlainTextEdit)
    )
    dialog.verify_button.click()
    assert warnings and "Acknowledge" in warnings[-1][2]
    assert dialog.result() == QDialog.Rejected

    dialog.acknowledge.click()
    dialog.verify_button.click()
    assert dialog.result() == QDialog.Accepted
    assert dialog.review_result() == {
        "operator": "Conary-Codex",
        "acknowledged": True,
        "acknowledgement_version": 1,
    }


def test_blocked_generic_move_offers_the_verification_window(qapp, monkeypatch):
    calls = []
    window = MainWindow.__new__(MainWindow)
    window.popup_choice = lambda title, message, options, **kwargs: (
        calls.append((title, message, options)),
        "Verify Location...",
    )[1]
    window.review_configuration_target = lambda target: calls.append(
        ("verify", target)
    )
    monkeypatch.setattr(
        "View.QtCore.QTimer.singleShot", lambda _delay, callback: callback()
    )

    MainWindow.show_configuration_verification_required(
        window,
        {
            "target_key": "location:pause",
            "target_kind": "location",
            "reason_code": "target_revoked",
            "message": "The saved Pause target requires verification.",
            "verification_route": "location_verification",
        },
    )

    assert calls[-1] == ("verify", "location:pause")
    assert calls[0][2] == ["Verify Location...", "Cancel"]
    assert "No motion was queued" in calls[0][1]
