from PySide6 import QtCore, QtWidgets, QtGui, QtCharts
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QHBoxLayout, QVBoxLayout, QWidget, QTableWidget,
    QTableWidgetItem, QHeaderView, QLabel, QGridLayout, QGroupBox, QPushButton, QComboBox, QSpinBox, QSizePolicy,
    QSpacerItem, QInputDialog, QMessageBox, QAbstractItemView, QDialog,QLineEdit,QDoubleSpinBox,QGraphicsOpacityEffect
)
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QLabel, QPushButton, QHBoxLayout, QWidget, QGraphicsEllipseItem, QGraphicsScene, QGraphicsView, QGraphicsRectItem
from PySide6.QtGui import QShortcut, QKeySequence, QPixmap, QColor, QPen, QBrush, QImage, QPainter, QIcon
from PySide6.QtCore import Qt, QTimer, QEventLoop, Signal, Slot
from shiboken6 import isValid
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import copy
import numpy as np
import json
import math
import os
import random
import time
import shutil
import uuid
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
import cv2
from utilities import ShortcutManager, apply_pressure_plot_style
from CalibrationRecordExport import CalibrationRecordExportError, export_calibration_records
from CalibrationClasses.RecalibrationReview import review_recalibration
from CalibrationResultGrouping import (
    characterization_candidate_rollup,
    characterization_result_set_options,
    enrich_characterization_result_sets,
)
from .Model import NozzlePositionChecklistStore
from hardware.null_devices import NullCamera
from ApplicationComposition import SIMULATION_RUNTIME_CONTEXT


class _CalibrationRecordExportWorker(QtCore.QObject):
    succeeded = Signal(dict)
    failed = Signal(str, str)

    def __init__(self, experiment_dir, output_dir):
        super().__init__()
        self.experiment_dir = experiment_dir
        self.output_dir = output_dir

    @Slot()
    def run(self):
        try:
            result = export_calibration_records(self.experiment_dir, self.output_dir)
        except CalibrationRecordExportError as exc:
            self.failed.emit(str(exc), "warning")
        except Exception as exc:
            self.failed.emit(str(exc), "critical")
        else:
            self.succeeded.emit(result)


class RackCalibrationFixDialog(QtWidgets.QDialog):
    def __init__(self, main_window, model, controller):
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        super().__init__()
        print('\n---Created new rack calibration fix dialog---\n')
        self.model = model
        self.rack_model = model.rack_model
        self.controller = controller
        self.setWindowTitle("Rack Calibration Fix")
        
        self.init_ui()
    
    def init_ui(self):
        # Create layouts
        main_layout = QtWidgets.QVBoxLayout(self)
        
        # Group box for left calibration
        left_group = QtWidgets.QGroupBox("Rack Position Left")
        left_layout = QtWidgets.QFormLayout()
        self.left_x_spin = QtWidgets.QSpinBox()
        self.left_y_spin = QtWidgets.QSpinBox()
        self.left_z_spin = QtWidgets.QSpinBox()
        for spin in (self.left_x_spin, self.left_y_spin, self.left_z_spin):
            spin.setRange(-100000, 100000)
        left_layout.addRow("X:", self.left_x_spin)
        left_layout.addRow("Y:", self.left_y_spin)
        left_layout.addRow("Z:", self.left_z_spin)
        left_group.setLayout(left_layout)
        
        # Group box for right calibration
        right_group = QtWidgets.QGroupBox("Rack Position Right")
        right_layout = QtWidgets.QFormLayout()
        self.right_x_spin = QtWidgets.QSpinBox()
        self.right_y_spin = QtWidgets.QSpinBox()
        self.right_z_spin = QtWidgets.QSpinBox()
        for spin in (self.right_x_spin, self.right_y_spin, self.right_z_spin):
            spin.setRange(-100000, 100000)
        right_layout.addRow("X:", self.right_x_spin)
        right_layout.addRow("Y:", self.right_y_spin)
        right_layout.addRow("Z:", self.right_z_spin)
        right_group.setLayout(right_layout)
        
        # Populate with current calibration values if available.
        left_calib = self.rack_model.get_calibration_by_name("rack_position_Left")
        right_calib = self.rack_model.get_calibration_by_name("rack_position_Right")
        if left_calib is not None:
            self.left_x_spin.setValue(left_calib.get("X", 0))
            self.left_y_spin.setValue(left_calib.get("Y", 0))
            self.left_z_spin.setValue(left_calib.get("Z", 0))
        if right_calib is not None:
            self.right_x_spin.setValue(right_calib.get("X", 0))
            self.right_y_spin.setValue(right_calib.get("Y", 0))
            self.right_z_spin.setValue(right_calib.get("Z", 0))
        
        # Save button at the bottom
        btn_save = QtWidgets.QPushButton("Save")
        btn_save.clicked.connect(self.save_calibrations)
        
        # Add widgets to the main layout
        main_layout.addWidget(left_group)
        main_layout.addWidget(right_group)
        main_layout.addStretch()
        main_layout.addWidget(btn_save)
    
    def save_calibrations(self):
        # Retrieve values from spinboxes
        left_coords = {
            'X': self.left_x_spin.value(),
            'Y': self.left_y_spin.value(),
            'Z': self.left_z_spin.value()
        }
        right_coords = {
            'X': self.right_x_spin.value(),
            'Y': self.right_y_spin.value(),
            'Z': self.right_z_spin.value()
        }
        # Set temporary calibration data in the rack_model
        self.rack_model.set_calibration_position("rack_position_Left", left_coords)
        self.rack_model.set_calibration_position("rack_position_Right", right_coords)
        commit = getattr(self.controller, "commit_rack_calibration", None)
        identity_getter = getattr(self.main_window, "request_configuration_identity", None)
        if callable(commit) and callable(identity_getter):
            identity = identity_getter(
                "Save Rack Calibration",
                "Save the Left and Right rack anchors as one audited change?",
            )
            if identity is None or not commit(operator=identity[0], reason=identity[1]):
                self.rack_model.discard_temp_calibrations()
                return
        else:
            # Compatibility for isolated legacy/simulation dialog tests.
            self.rack_model.update_calibration_data()
        # Close dialog
        self.accept()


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


class CalibrationModePreflightDialog(QtWidgets.QDialog):
    ACTION_CANCEL = "cancel"
    ACTION_APPLY_PROFILE = "apply_profile"
    ACTION_REVIEW_SETTINGS = "review_settings"
    ACTION_SET_PULSE_WIDTH = "set_pulse_width"
    ACTION_CONTINUE_ANYWAY = "continue_anyway"
    ACTION_SWITCH_TAB = "switch_tab"

    def __init__(self, parent=None, *, preflight=None):
        super().__init__(parent)
        self.preflight = dict(preflight or {})
        self.action = self.ACTION_CANCEL
        self._selected_profile = None
        self._profile_summary_label = None
        self._profile_combo = None

        self.setWindowTitle("Calibration Settings Check")
        self.setModal(True)
        self.resize(560, 260)
        self._init_ui()

    @staticmethod
    def _normalize_mode(mode):
        value = str(mode or "").strip().lower()
        return value if value in ("droplet", "stream") else "droplet"

    @classmethod
    def _mode_label(cls, mode):
        return "Stream" if cls._normalize_mode(mode) == "stream" else "Droplet"

    @staticmethod
    def _format_pulse_width(value):
        try:
            return f"{int(value)} us"
        except Exception:
            return "-"

    @classmethod
    def _profile_summary(cls, profile):
        profile = dict(profile or {})
        try:
            print_pressure = float(profile["print_pressure"])
            refuel_pressure = float(profile["refuel_pressure"])
            print_pw = int(profile["print_pulse_width"])
            refuel_pw = int(profile["refuel_pulse_width"])
        except Exception:
            return "Selected profile settings could not be read."
        return (
            f"Print: {print_pressure:.2f} psi, {print_pw} us | "
            f"Refuel: {refuel_pressure:.2f} psi, {refuel_pw} us"
        )

    def _init_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        requested_mode = self.preflight.get("requested_mode")
        head_mode = self.preflight.get("head_mode")
        current_pw = self.preflight.get("current_print_pulse_width_us")
        expected_pw = self.preflight.get("expected_print_pulse_width_us")
        minimum_pw = self.preflight.get("minimum_print_pulse_width_us")
        maximum_pw = self.preflight.get("maximum_print_pulse_width_us")
        code = str(self.preflight.get("code") or "")
        profiles = list(self.preflight.get("matching_profiles") or [])

        message = str(self.preflight.get("message") or "Calibration settings should be reviewed before continuing.")
        message_label = QtWidgets.QLabel(message)
        message_label.setWordWrap(True)
        message_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(message_label)

        expected_description = self._format_pulse_width(expected_pw)
        if minimum_pw is not None and maximum_pw is not None:
            expected_description = (
                f"{self._format_pulse_width(minimum_pw)} to "
                f"{self._format_pulse_width(maximum_pw)}"
            )
        details = QtWidgets.QLabel(
            f"Requested: {self._mode_label(requested_mode)} calibration\n"
            f"Loaded head: {self._mode_label(head_mode) if head_mode else '-'}\n"
            f"Current print pulse width: {self._format_pulse_width(current_pw)}\n"
            f"Expected print pulse width: {expected_description}"
        )
        details.setWordWrap(True)
        layout.addWidget(details)

        profile_selection_codes = {
            "head_mode_mismatch",
            "pulse_width_mismatch",
            "synthetic_pulse_width_out_of_range",
        }
        if code in profile_selection_codes and profiles:
            self._profile_combo = QtWidgets.QComboBox()
            for profile in profiles:
                profile_data = dict(profile)
                self._profile_combo.addItem(
                    str(profile_data.get("name") or profile_data.get("id") or "Print Profile"),
                    profile_data,
                )
            self._profile_combo.currentIndexChanged.connect(self._refresh_profile_summary)
            layout.addWidget(QtWidgets.QLabel("Compatible print profile:"))
            layout.addWidget(self._profile_combo)
            self._profile_summary_label = QtWidgets.QLabel("")
            self._profile_summary_label.setWordWrap(True)
            layout.addWidget(self._profile_summary_label)
            self._refresh_profile_summary()

        button_row = QtWidgets.QHBoxLayout()
        button_row.addStretch(1)

        def add_button(text, action, *, default=False):
            button = QtWidgets.QPushButton(text)
            if default:
                button.setDefault(True)
            button.clicked.connect(lambda _checked=False, selected_action=action: self._finish(selected_action))
            button_row.addWidget(button)
            return button

        if code == "head_mode_mismatch" and profiles:
            requested_label = self._mode_label(requested_mode)
            add_button(
                f"Apply Selected {requested_label} Profile and Calibrate in {requested_label} Mode",
                self.ACTION_APPLY_PROFILE,
                default=True,
            )
            add_button(f"Switch to {self._mode_label(head_mode)} Tab", self.ACTION_SWITCH_TAB)
            add_button("Continue with Current Settings", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "head_mode_mismatch":
            add_button(f"Switch to {self._mode_label(head_mode)} Tab", self.ACTION_SWITCH_TAB, default=True)
            add_button("Continue with Current Settings", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "pulse_width_mismatch" and profiles:
            add_button("Apply Selected Profile and Continue", self.ACTION_APPLY_PROFILE, default=True)
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS)
            add_button("Continue Anyway", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "synthetic_pulse_width_out_of_range" and profiles:
            add_button("Apply Selected Profile and Continue", self.ACTION_APPLY_PROFILE, default=True)
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "synthetic_pulse_width_out_of_range":
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS, default=True)
            add_button("Set Pulse Width Only and Continue", self.ACTION_SET_PULSE_WIDTH)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "pulse_width_mismatch":
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS, default=True)
            add_button("Set Pulse Width Only and Continue", self.ACTION_SET_PULSE_WIDTH)
            add_button("Continue Anyway", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        else:
            add_button("Cancel", self.ACTION_CANCEL, default=True)

        layout.addLayout(button_row)

    def _refresh_profile_summary(self):
        if self._profile_combo is None or self._profile_summary_label is None:
            return
        profile = self._profile_combo.currentData()
        self._selected_profile = dict(profile) if isinstance(profile, dict) else None
        self._profile_summary_label.setText(self._profile_summary(self._selected_profile))

    def _finish(self, action):
        self.action = str(action or self.ACTION_CANCEL)
        if self.action == self.ACTION_CANCEL:
            self.reject()
        else:
            self.accept()

    def selected_action(self):
        return str(self.action or self.ACTION_CANCEL)

    def selected_profile(self):
        if self._profile_combo is not None:
            profile = self._profile_combo.currentData()
            return dict(profile) if isinstance(profile, dict) else None
        return dict(self._selected_profile) if isinstance(self._selected_profile, dict) else None


class StreamCaptureMassEntryDialog(QtWidgets.QDialog):
    def __init__(self, parent, *, controller, model):
        super().__init__(parent)
        self.controller = controller
        self.model = model
        self._shortcut_handles = []
        self._app_event_filter_installed = False

        self.setWindowTitle("Stream Capture Mass Entry")
        self.setModal(True)
        self.resize(460, 320)
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QtWidgets.QVBoxLayout(self)

        self.status_label = QtWidgets.QLabel(
            "Measure the waste tube mass, inspect the printer head state, and complete the session."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.summary_label = QtWidgets.QLabel("Session: -")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.shortcut_hint_label = QtWidgets.QLabel(
            "Available shortcuts: 1/2/3/4, z/x/c/v/t, =, -"
        )
        self.shortcut_hint_label.setWordWrap(True)
        layout.addWidget(self.shortcut_hint_label)

        form = QtWidgets.QFormLayout()
        self.ending_mass_spin = QtWidgets.QDoubleSpinBox()
        self.ending_mass_spin.setDecimals(4)
        self.ending_mass_spin.setRange(-100000.0, 100000.0)
        self.ending_mass_spin.setSingleStep(0.01)
        self.ending_mass_spin.setValue(0.0)
        self.ending_mass_spin.setKeyboardTracking(False)
        form.addRow("Ending Mass (mg):", self.ending_mass_spin)
        layout.addLayout(form)

        self.balance_status_label = QtWidgets.QLabel("")
        self.balance_status_label.setWordWrap(True)
        layout.addWidget(self.balance_status_label)

        self.balance_progress_label = QtWidgets.QLabel("")
        self.balance_progress_label.setWordWrap(True)
        layout.addWidget(self.balance_progress_label)

        self.balance_preview_label = QtWidgets.QLabel("")
        self.balance_preview_label.setWordWrap(True)
        layout.addWidget(self.balance_preview_label)

        self.balance_warning_label = QtWidgets.QLabel("")
        self.balance_warning_label.setWordWrap(True)
        self.balance_warning_label.setStyleSheet(
            "color: #b45309; font-weight: 600;"
        )
        layout.addWidget(self.balance_warning_label)

        balance_button_row = QtWidgets.QHBoxLayout()
        self.read_ending_mass_button = QtWidgets.QPushButton(
            "Sample Placed - Read Ending Mass"
        )
        self.read_ending_mass_button.clicked.connect(
            self._request_ending_balance_mass
        )
        balance_button_row.addWidget(self.read_ending_mass_button)

        self.cancel_ending_mass_button = QtWidgets.QPushButton("Cancel Reading")
        self.cancel_ending_mass_button.clicked.connect(
            self._cancel_ending_balance_mass
        )
        balance_button_row.addWidget(self.cancel_ending_mass_button)

        self.retry_ending_mass_button = QtWidgets.QPushButton("Read Again")
        self.retry_ending_mass_button.clicked.connect(
            self._retry_ending_balance_mass
        )
        balance_button_row.addWidget(self.retry_ending_mass_button)
        layout.addLayout(balance_button_row)

        self.manual_ending_mass_button = QtWidgets.QPushButton(
            "Enter Ending Mass Manually"
        )
        self.manual_ending_mass_button.clicked.connect(
            self._use_manual_ending_mass
        )
        layout.addWidget(self.manual_ending_mass_button)

        button_row = QtWidgets.QHBoxLayout()
        self.discard_button = QtWidgets.QPushButton("Discard Run")
        self.discard_button.setMinimumHeight(32)
        self.discard_button.clicked.connect(self._discard)
        button_row.addWidget(self.discard_button)

        self.complete_button = QtWidgets.QPushButton("Save Row And Return To Camera")
        self.complete_button.setMinimumHeight(32)
        self.complete_button.clicked.connect(self._complete)
        button_row.addWidget(self.complete_button)
        layout.addLayout(button_row)

        self._install_shortcuts()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._app_event_filter_installed = True

    def _install_shortcuts(self):
        for key_sequence, callback in (
            ("1", lambda: self.controller.set_relative_refuel_pressure(-1, manual=True)),
            ("2", lambda: self.controller.set_relative_refuel_pressure(-0.1, manual=True)),
            ("3", lambda: self.controller.set_relative_refuel_pressure(0.1, manual=True)),
            ("4", lambda: self.controller.set_relative_refuel_pressure(1, manual=True)),
            ("z", lambda: self.controller.refuel_only(20)),
            ("x", lambda: self.controller.refuel_only(5)),
            ("c", lambda: self.controller.print_only(5)),
            ("v", lambda: self.controller.print_only(20)),
            ("t", lambda: self.controller.print_droplets(20)),
            ("=", lambda: self._adjust_refuel_pulse_width(500)),
            ("-", lambda: self._adjust_refuel_pulse_width(-500)),
        ):
            shortcut = QShortcut(QKeySequence(key_sequence), self, activated=callback)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            self._shortcut_handles.append(shortcut)

    def _adjust_refuel_pulse_width(self, delta: int):
        getter = getattr(getattr(self.model, "machine_model", None), "get_refuel_pulse_width", None)
        try:
            current = int(getter()) if callable(getter) else int(getattr(self.model.machine_model, "refuel_pulse_width", 0))
        except Exception:
            current = 0
        target = max(0, int(current) + int(delta))
        self.controller.set_refuel_pulse_width(target, manual=True)

    def update_state(self, state: dict, *, rep_value: int, notes: str):
        status = str(state.get("status") or "idle")
        request_status = str(
            state.get("balance_request_status") or "inactive"
        )
        status_message = str(state.get("status_message") or "")
        dataset_run_id = str(state.get("dataset_run_id") or state.get("timecourse_run_id") or "-")
        capture_mode = str(state.get("capture_mode") or "timecourse")
        capture_process = str(state.get("dataset_process_name") or state.get("capture_process_name") or "-")
        printed_count = state.get("printed_capture_count")
        background_count = state.get("background_capture_count")
        flow_rate = state.get("flow_rate_nl_per_us")
        tail_start = state.get("tail_start_delay_from_emergence_us")
        predicted_duration = state.get("predicted_stream_duration_us")
        predicted_volume = state.get("predicted_volume_nl")
        segmented_tail_start = state.get("segmented_tail_start_delay_from_emergence_us")
        segmented_predicted_duration = state.get("segmented_predicted_stream_duration_us")
        segmented_predicted_volume = state.get("segmented_predicted_volume_nl")
        segmented_volume_delta = state.get("segmented_predicted_volume_delta_from_runtime_nl")
        self.status_label.setText(status_message or "Enter ending mass and inspect the printer head.")
        summary_text = (
            f"Session: {state.get('session_id') or '-'}\n"
            f"Capture Run: {dataset_run_id}\n"
            f"Mode: {capture_mode} | Process: {capture_process}\n"
            f"Num printed: {printed_count if printed_count is not None else '-'} | "
            f"Background captures: {background_count if background_count is not None else '-'}\n"
            f"Rep: {int(rep_value)} | Notes: {notes or '-'}"
        )
        if capture_mode == "online_stream":
            summary_text += (
                "\n"
                f"Flow rate: {flow_rate if flow_rate is not None else '-'} nL/us | "
                f"Tail start: {tail_start if tail_start is not None else '-'} us | "
                f"Duration: {predicted_duration if predicted_duration is not None else '-'} us | "
                f"Volume: {predicted_volume if predicted_volume is not None else '-'} nL"
            )
            if any(
                value is not None
                for value in (
                    segmented_tail_start,
                    segmented_predicted_duration,
                    segmented_predicted_volume,
                )
            ):
                summary_text += (
                    "\n"
                    f"Segmented tail: {segmented_tail_start if segmented_tail_start is not None else '-'} us | "
                    f"Segmented duration: {segmented_predicted_duration if segmented_predicted_duration is not None else '-'} us | "
                    f"Segmented volume: {segmented_predicted_volume if segmented_predicted_volume is not None else '-'} nL"
                )
                if segmented_volume_delta is not None:
                    summary_text += f" | Delta: {segmented_volume_delta} nL"
        self.summary_label.setText(summary_text)
        capture = dict(state.get("ending_mass_capture") or {})
        candidate_mass = capture.get("stable_mass_mg")
        ending_mass = state.get("ending_mass_mg")
        if (
            status == "awaiting_ending_balance_confirmation"
            and candidate_mass not in (None, "")
        ):
            ending_mass = candidate_mass
        if ending_mass is not None and not self._mass_editor_has_focus():
            self.ending_mass_spin.setValue(float(ending_mass))

        balance_states = {
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
        }
        balance_mode = status in balance_states
        active = (
            status == "awaiting_ending_balance_mass"
            and request_status in {"requesting", "waiting", "cancelling"}
        )
        retryable = (
            status
            in {
                "awaiting_ending_balance_mass",
                "awaiting_ending_balance_confirmation",
            }
            and request_status
            in {"stable_candidate", "timeout", "cancelled", "error", "rejected"}
        )
        confirming = (
            status == "awaiting_ending_balance_confirmation"
            and request_status == "stable_candidate"
        )

        balance_message = str(state.get("balance_status_message") or "")
        self.balance_status_label.setText(balance_message)
        progress = dict(state.get("balance_progress") or {})
        if progress:
            elapsed_s = float(int(progress.get("elapsed_ms") or 0)) / 1000.0
            samples = int(progress.get("retained_sample_count") or 0)
            latest_mass = progress.get("latest_mass_mg", "?")
            stability = (
                "stable" if progress.get("latest_device_stable") else "unstable"
            )
            self.balance_progress_label.setText(
                f"{elapsed_s:.1f} s | {samples} retained samples | "
                f"{latest_mass} mg ({stability})"
            )
        else:
            self.balance_progress_label.setText("")

        self.balance_preview_label.setText("")
        self.balance_warning_label.setText("")
        if confirming and candidate_mass not in (None, ""):
            starting_mass = float(state.get("starting_mass_mg") or 0.0)
            candidate_value = float(candidate_mass)
            mass_change = candidate_value - starting_mass
            printed_value = state.get("printed_capture_count")
            try:
                printed_count = int(printed_value)
            except (TypeError, ValueError):
                printed_count = 0
            mass_per_print = (
                mass_change / printed_count if printed_count > 0 else None
            )
            evidence = dict(capture.get("evidence") or {})
            duration_s = float(int(evidence.get("window_duration_ns") or 0)) / 1e9
            preview = (
                f"Starting: {starting_mass:.4f} mg | Ending: {candidate_value:.4f} mg\n"
                f"Mass change: {mass_change:.4f} mg | "
                f"Printed: {printed_count if printed_count > 0 else '-'} | "
                f"Mass/print: "
                f"{f'{mass_per_print:.4f} mg' if mass_per_print is not None else '-'}\n"
                f"Evidence: {int(evidence.get('sample_count') or 0)} samples, "
                f"{duration_s:.2f} s, span {evidence.get('span_mg', '-')} mg, "
                f"SD {evidence.get('population_standard_deviation_mg', '-')} mg, "
                f"slope {evidence.get('fitted_slope_mg_per_second', '-')} mg/s"
            )
            self.balance_preview_label.setText(preview)
            if mass_change <= 0:
                self.balance_warning_label.setText(
                    "Warning: ending mass does not exceed starting mass. "
                    "Verify sample placement. Saving remains available for diagnostic data."
                )

        for widget in (
            self.balance_status_label,
            self.balance_progress_label,
            self.balance_preview_label,
            self.balance_warning_label,
            self.read_ending_mass_button,
            self.cancel_ending_mass_button,
            self.retry_ending_mass_button,
            self.manual_ending_mass_button,
        ):
            widget.setVisible(balance_mode)
        self.balance_progress_label.setVisible(balance_mode and bool(progress))
        self.balance_preview_label.setVisible(confirming)
        self.balance_warning_label.setVisible(
            confirming and bool(self.balance_warning_label.text())
        )
        self.read_ending_mass_button.setVisible(
            status == "awaiting_ending_balance_ready"
        )
        self.cancel_ending_mass_button.setVisible(active)
        self.cancel_ending_mass_button.setEnabled(
            active and request_status != "cancelling"
        )
        self.retry_ending_mass_button.setVisible(retryable)
        self.manual_ending_mass_button.setVisible(balance_mode)
        self.ending_mass_spin.setEnabled(not balance_mode)
        self.complete_button.setText(
            "Same Tube Reinstalled - Confirm Ending Mass & Save"
            if confirming
            else "Save Row And Return To Camera"
        )
        self.complete_button.setVisible((not balance_mode) or confirming)
        self.complete_button.setEnabled((not balance_mode) or confirming)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, lambda: self.complete_button.setFocus(Qt.OtherFocusReason))

    def closeEvent(self, event):
        self._remove_app_event_filter()
        super().closeEvent(event)

    def _remove_app_event_filter(self):
        if not self._app_event_filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._app_event_filter_installed = False

    def _mass_editor_widgets(self):
        widgets = [self.ending_mass_spin]
        try:
            line_edit = self.ending_mass_spin.lineEdit()
        except Exception:
            line_edit = None
        if line_edit is not None:
            widgets.append(line_edit)
        return tuple(widget for widget in widgets if widget is not None)

    def _mass_editor_has_focus(self):
        focus_widget = QApplication.focusWidget()
        return any(focus_widget is widget for widget in self._mass_editor_widgets())

    def _widget_is_inside_mass_editor(self, obj):
        current = obj
        while current is not None:
            if any(current is widget for widget in self._mass_editor_widgets()):
                return True
            current = getattr(current, "parentWidget", lambda: None)()
        return False

    def _commit_and_clear_mass_editor_focus(self):
        try:
            self.ending_mass_spin.interpretText()
        except Exception:
            pass
        try:
            line_edit = self.ending_mass_spin.lineEdit()
        except Exception:
            line_edit = None
        if line_edit is not None:
            line_edit.clearFocus()
        self.ending_mass_spin.clearFocus()

    def eventFilter(self, obj, event):
        if (
            self.isVisible()
            and event is not None
            and event.type() == QtCore.QEvent.MouseButtonPress
            and self._mass_editor_has_focus()
            and not self._widget_is_inside_mass_editor(obj)
        ):
            self._commit_and_clear_mass_editor_focus()
        return super().eventFilter(obj, event)

    def _complete(self):
        parent = self.parent()
        if parent is None:
            return
        handler = getattr(parent, "_complete_stream_gravimetric_capture_from_popup", None)
        if callable(handler) and handler(float(self.ending_mass_spin.value())):
            self.accept()

    def _invoke_parent_handler(self, name):
        parent = self.parent()
        if parent is None:
            return False
        handler = getattr(parent, name, None)
        return bool(callable(handler) and handler())

    def _request_ending_balance_mass(self):
        self._invoke_parent_handler("_request_stream_gravimetric_ending_mass")

    def _retry_ending_balance_mass(self):
        self._invoke_parent_handler("_retry_stream_gravimetric_ending_mass")

    def _cancel_ending_balance_mass(self):
        self._invoke_parent_handler("_cancel_stream_gravimetric_ending_mass")

    def _use_manual_ending_mass(self):
        self._invoke_parent_handler("_use_manual_stream_gravimetric_ending_mass")

    def _discard(self):
        parent = self.parent()
        if parent is None:
            return
        handler = getattr(parent, "_discard_stream_gravimetric_capture_from_popup", None)
        if callable(handler) and handler():
            self.accept()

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


def _format_bridge_number(value, decimals=2, *, signed=False, trim=False, suffix=""):
    try:
        number = float(value)
    except Exception:
        return "—"
    fmt = f"{number:+.{decimals}f}" if signed else f"{number:.{decimals}f}"
    if trim:
        sign = ""
        body = fmt
        if signed and fmt[:1] in "+-":
            sign = fmt[0]
            body = fmt[1:]
        body = body.rstrip("0").rstrip(".")
        if not body:
            body = "0"
        fmt = f"{sign}{body}"
    return f"{fmt}{suffix}"


def _format_bridge_error_percent(error_value, target_value):
    try:
        error = float(error_value)
        target = float(target_value)
    except Exception:
        return "—"
    if abs(target) < 1e-12:
        return "+0.00%" if abs(error) < 1e-12 else "—"
    return f"{(error / target) * 100.0:+.2f}%"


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


def _calibration_dialog_target_size(available_geometry=None):
    if available_geometry is None:
        return 1600, 1000
    try:
        available_width = int(available_geometry.width())
        available_height = int(available_geometry.height())
    except Exception:
        return 1600, 1000
    if available_width <= 0 or available_height <= 0:
        return 1600, 1000
    return (
        min(1800, int(available_width * 0.94)),
        min(1000, int(available_height * 0.94)),
    )


def _calibration_panel_widths(available_width):
    available_width = max(0, int(available_width or 0))
    control_width = max(
        380,
        min(460, available_width // 4 if available_width > 0 else 380),
    )
    info_capacity = available_width - control_width - 560
    info_width = max(460, min(700, info_capacity))
    return control_width, info_width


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


class PrinterHeadRecoveryDialog(QtWidgets.QDialog):
    MODE_PULL_BACK = "pull_back"
    MODE_REFILL = "refill"
    PULL_BACK_MIN_PRESSURE_PSI = -1.0
    PULL_BACK_MAX_PRESSURE_PSI = 0.0
    REFILL_MIN_PRESSURE_PSI = 0.0
    REFILL_MAX_PRESSURE_PSI = 5.0
    DEFAULT_PULL_BACK_PRESSURE_PSI = -1.0
    DEFAULT_REFILL_PRESSURE_PSI = 2.0
    DEFAULT_REFILL_PULSE_WIDTH_US = 5000
    DEFAULT_PREP_POSITION_STEPS = 20000
    DEFAULT_PREP_MOVE_HZ = 5000

    def __init__(self, parent, model, controller):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self._mode = self.MODE_PULL_BACK
        self._phase = "opening"
        self._step_token = None
        self._pending_command = None
        self._last_committed_pressure = None
        self._last_committed_pulse_width = None
        self._saved_refuel_pressure = None
        self._saved_refuel_pulse_width = None

        self.setWindowTitle("Printer Head Recovery")
        self.setModal(True)
        self.setMinimumWidth(420)
        self._build_ui()
        self._setup_shortcuts()
        self._apply_mode_ui(self.MODE_PULL_BACK, enabled=False, set_pressure_default=True)
        self.restore_close_button.setEnabled(False)
        queue = getattr(getattr(controller, "machine", None), "command_queue", None)
        self._connections = []
        for source, name, slot in (
            (controller, "machine_workflow_interrupted_signal", self._interrupted),
            (self._machine_model(), "machine_paused", self._check_context),
            (self._machine_model(), "machine_state_updated", self._check_context),
            (self._machine_model(), "command_numbers_updated", self._check_context),
            (queue, "queue_updated", self._queue_updated),
        ):
            signal = getattr(source, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))
        QTimer.singleShot(0, self, self._enter_pull_back_mode)

    def _machine_model(self):
        return getattr(self.model, "machine_model", None)

    def _read_float_setting(self, getter_names, default=None):
        machine_model = self._machine_model()
        for name in getter_names:
            getter = getattr(machine_model, name, None)
            if callable(getter):
                try:
                    return float(getter())
                except Exception:
                    pass
        return default

    def _read_int_setting(self, getter_names, default=None):
        value = self._read_float_setting(getter_names, default=default)
        if value is None:
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.mode_label = QtWidgets.QLabel()
        font = self.mode_label.font()
        font.setBold(True)
        self.mode_label.setFont(font)
        layout.addWidget(self.mode_label)

        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)

        self.pressure_spin = QtWidgets.QDoubleSpinBox()
        self.pressure_spin.setDecimals(2)
        self.pressure_spin.setSingleStep(0.05)
        self._configure_recovery_spinbox(self.pressure_spin, self._commit_pressure_spin)
        form.addRow("Refuel pressure (psi):", self.pressure_spin)

        self.pulse_width_spin = QtWidgets.QSpinBox()
        self.pulse_width_spin.setRange(100, 10000)
        self.pulse_width_spin.setSingleStep(50)
        self.pulse_width_spin.setValue(3000)
        self._configure_recovery_spinbox(self.pulse_width_spin, self._commit_pulse_width_spin)
        form.addRow("Refuel pulse width (us):", self.pulse_width_spin)

        self.pulse_count_spin = QtWidgets.QSpinBox()
        self.pulse_count_spin.setRange(1, 1000)
        self.pulse_count_spin.setValue(5)
        self.pulse_count_spin.setKeyboardTracking(False)
        form.addRow("Pulse count:", self.pulse_count_spin)
        layout.addLayout(form)

        button_row = QtWidgets.QHBoxLayout()
        self.pulse_button = QtWidgets.QPushButton("Pulse Refuel")
        self.pulse_button.clicked.connect(self._pulse_refuel)
        self.loading_button = QtWidgets.QPushButton("Move to Loading")
        self.loading_button.clicked.connect(self._move_to_loading)
        self.camera_button = QtWidgets.QPushButton("Move to Camera")
        self.camera_button.clicked.connect(self._move_to_camera)
        button_row.addWidget(self.pulse_button)
        button_row.addWidget(self.loading_button)
        button_row.addWidget(self.camera_button)
        layout.addLayout(button_row)

        mode_row = QtWidgets.QHBoxLayout()
        self.switch_to_refill_button = QtWidgets.QPushButton("Switch to Refill")
        self.switch_to_refill_button.clicked.connect(self._switch_to_refill_mode)
        self.switch_to_pull_back_button = QtWidgets.QPushButton("Switch to Pull Back")
        self.switch_to_pull_back_button.clicked.connect(self._switch_to_pull_back_mode)
        mode_row.addWidget(self.switch_to_refill_button)
        mode_row.addWidget(self.switch_to_pull_back_button)
        layout.addLayout(mode_row)

        self.status_label = QtWidgets.QLabel("Preparing Pull Back Mode...")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        close_row = QtWidgets.QHBoxLayout()
        close_row.addStretch(1)
        self.restore_close_button = QtWidgets.QPushButton("Restore/Close")
        self.restore_close_button.clicked.connect(self.accept)
        close_row.addWidget(self.restore_close_button)
        layout.addLayout(close_row)

    def _setup_shortcuts(self):
        self.shortcut_refuel_many = QShortcut(QKeySequence("z"), self)
        self.shortcut_refuel_many.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_refuel_many.activated.connect(lambda: self._pulse_refuel_count(5))

        self.shortcut_refuel_few = QShortcut(QKeySequence("x"), self)
        self.shortcut_refuel_few.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_refuel_few.activated.connect(lambda: self._pulse_refuel_count(1))

        self.shortcut_pause = QShortcut(QKeySequence("Esc"), self)
        self.shortcut_pause.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_pause.activated.connect(self._pause_from_escape)

    def _configure_recovery_spinbox(self, spinbox, commit_handler):
        spinbox.setKeyboardTracking(False)
        spinbox.setFocusPolicy(QtCore.Qt.StrongFocus)
        spinbox.editingFinished.connect(commit_handler)

    @staticmethod
    def _set_spinbox_value(spinbox, value):
        blocked = spinbox.blockSignals(True)
        spinbox.setValue(value)
        spinbox.blockSignals(blocked)

    @staticmethod
    def _spinbox_is_being_edited(spinbox):
        line_edit = spinbox.lineEdit() if hasattr(spinbox, "lineEdit") else None
        return spinbox.hasFocus() or (line_edit is not None and line_edit.hasFocus())

    def _clear_spinbox_focus(self):
        for spinbox in (self.pressure_spin, self.pulse_width_spin, self.pulse_count_spin):
            if self._spinbox_is_being_edited(spinbox):
                spinbox.clearFocus()

    def _apply_mode_ui(self, mode, enabled, set_pressure_default=False, set_pulse_default=False):
        # Changing ranges or disabling a focused spin box can emit editingFinished.
        if self._phase == "active":
            self._phase = "preparing"
        self._mode = mode
        if mode == self.MODE_PULL_BACK:
            self.mode_label.setText("Pull Back Mode")
            self.pressure_spin.setRange(self.PULL_BACK_MIN_PRESSURE_PSI, self.PULL_BACK_MAX_PRESSURE_PSI)
            if set_pressure_default:
                self._set_spinbox_value(self.pressure_spin, self.DEFAULT_PULL_BACK_PRESSURE_PSI)
        else:
            self.mode_label.setText("Refill Mode")
            self.pressure_spin.setRange(self.REFILL_MIN_PRESSURE_PSI, self.REFILL_MAX_PRESSURE_PSI)
            if set_pressure_default:
                self._set_spinbox_value(self.pressure_spin, self.DEFAULT_REFILL_PRESSURE_PSI)
            if set_pulse_default:
                self._set_spinbox_value(self.pulse_width_spin, self.DEFAULT_REFILL_PULSE_WIDTH_US)
        self._set_controls_enabled(enabled)

    def _set_controls_enabled(self, enabled):
        enabled = bool(enabled) and self._phase == "active"
        for widget in (
            self.pressure_spin,
            self.pulse_width_spin,
            self.pulse_count_spin,
            self.pulse_button,
            self.loading_button,
        ):
            widget.setEnabled(enabled)
        self.camera_button.setEnabled(enabled and self._mode == self.MODE_REFILL)
        self.switch_to_refill_button.setEnabled(enabled and self._mode == self.MODE_PULL_BACK)
        self.switch_to_pull_back_button.setEnabled(enabled and self._mode == self.MODE_REFILL)

    def _block(self, message):
        if self._phase in ("blocked", "closed"):
            return
        self._phase = "blocked"
        self._step_token = self._pending_command = None
        self._set_controls_enabled(False)
        self.restore_close_button.setText("Close without restoring")
        self.restore_close_button.setEnabled(True)
        self.status_label.setText(
            f"{message} Saved settings are unconfirmed. Earlier commands may still run. "
            "Closing does not stop regulation. Check pressure and machine state before continuing."
        )

    def _interrupted(self, *_args):
        self._block("Printer Head Recovery interrupted.")

    def _check_context(self, *_args):
        if self._phase in ("blocked", "closed"):
            return False
        owner = self.parent()
        if owner is not None and (
            owner._printer_head_recovery_dialog is not self or not owner._recovery_window_active()
        ):
            self.close_for_parent()
            return False
        ready = getattr(self.controller, "printer_head_recovery_ready", None)
        if callable(ready) and not ready():
            self._interrupted()
            return False
        return True

    def _queue_updated(self):
        command = self._pending_command
        if not self._check_context() or command is None:
            return
        status = getattr(command, "status", None)
        if status is None:
            return
        queue = self.controller.machine.command_queue
        # A session reset can discard even a completed command before Qt
        # delivers its continuation. A reused sequence number is not ownership.
        if status == "Canceled" or (command not in queue.queue and command not in queue.completed):
            self._interrupted()
        elif status in ("Accepted", "Executing"):
            self.status_label.setText(f"{self._step_label} accepted by controller. Waiting for completion.")

    def _request_step(self, label, method, on_complete, *args, **kwargs):
        """Submit only one transition command. Its successor needs its own completion."""
        if not self._check_context():
            return
        self._phase = "requesting"
        self._step_label = label
        token = self._step_token = object()
        self._set_controls_enabled(False)
        self.restore_close_button.setEnabled(False)
        self.status_label.setText(f"Requesting {label}…")
        if not callable(method):
            self._block(f"{label} unavailable.")
            return

        def deliver(last_completed):
            if token is not self._step_token or not self._check_context():
                return
            # CommandQueue completes a whole prefix. A later command's
            # counter alone cannot confirm this particular transition.
            number = getattr(self._pending_command, "command_number", None)
            if (getattr(self._pending_command, "status", "Completed") != "Completed"
                    or (number is not None and number != last_completed)):
                self._block(f"{label} completion could not be verified.")
                return
            self._step_token = self._pending_command = None
            on_complete()

        # A completion can run inside queue reconciliation, even while a fault
        # is being latched. Finish that turn before considering the next step.
        early = False

        def completed():
            nonlocal early
            if token is not self._step_token or not isValid(self):
                return
            if self._phase == "requesting":
                early = True
            else:
                last = getattr(self._machine_model(), "last_completed_command_num", None)
                QTimer.singleShot(0, self, lambda: deliver(last))

        try:
            command = method(*args, **kwargs, manual=True, handler=completed)
        except Exception as exc:
            self._block(f"{label} failed. {exc}")
            return
        if token is not self._step_token or not self._check_context():
            return
        if not command:
            self._block(f"{label} refused.")
            return
        self._pending_command = command
        self._phase = "waiting"
        self.status_label.setText(f"{label} queued locally. Waiting for completion.")
        if early:
            completed()

    def _enter_pull_back_mode(self):
        if self._phase not in ("opening", "active") or not self._check_context():
            return
        # This also runs on the next event turn after opening. Never take
        # restoration settings from work that was still in progress.
        if not self.controller.printer_head_recovery_entry_ready():
            if self._phase == "opening":
                self._block("Printer not idle. Pull Back was not started.")
            else:
                self.status_label.setText("Wait for outstanding commands before switching to Pull Back.")
            return
        if self._phase == "opening":
            target = self._read_float_setting(
                ("get_target_refuel_pressure", "get_current_refuel_pressure"), default=0.0,
            )
            self._saved_refuel_pressure = max(0.0, target)
            self._saved_refuel_pulse_width = self._read_int_setting(("get_refuel_pulse_width",))
            if self._saved_refuel_pulse_width is not None and self._saved_refuel_pulse_width >= 100:
                self._set_spinbox_value(self.pulse_width_spin, self._saved_refuel_pulse_width)
        self._apply_mode_ui(self.MODE_PULL_BACK, enabled=False, set_pressure_default=True)
        self._request_step(
            "Pull Back", getattr(self.controller, "enter_refuel_vacuum_mode", None),
            self._mode_completed, target_psi=float(self.pressure_spin.value()),
            prep_position_steps=self.DEFAULT_PREP_POSITION_STEPS, move_hz=self.DEFAULT_PREP_MOVE_HZ,
        )

    def _mode_completed(self):
        self._phase = "active"
        self._last_committed_pressure = float(self.pressure_spin.value())
        self._last_committed_pulse_width = int(self.pulse_width_spin.value())
        self._set_controls_enabled(True)
        self.restore_close_button.setEnabled(True)
        self.status_label.setText(f"{self.mode_label.text()} active.")

    def _switch_to_refill_mode(self):
        if not self._active() or self._mode == self.MODE_REFILL:
            return
        width = getattr(self.controller, "set_refuel_pulse_width", None)
        if not callable(width):
            self._block("Refill pulse width unavailable.")
            return
        self._apply_mode_ui(
            self.MODE_REFILL, enabled=False, set_pressure_default=True, set_pulse_default=True,
        )

        def set_width():
            self._request_step("Refill pulse width", width, self._mode_completed,
                               self.DEFAULT_REFILL_PULSE_WIDTH_US)

        self._request_step(
            f"Refill pressure ({self.DEFAULT_REFILL_PRESSURE_PSI:.2f} psi)",
            getattr(self.controller, "exit_refuel_vacuum_mode", None),
            set_width, self.DEFAULT_REFILL_PRESSURE_PSI,
        )

    def _switch_to_pull_back_mode(self):
        if self._active() and self._mode == self.MODE_REFILL:
            self._enter_pull_back_mode()

    def _active(self):
        return self._phase == "active" and self._check_context()

    def _manual_command(self, label, method, *args):
        if not self._active():
            return False
        try:
            command = callable(method) and method(*args, manual=True)
        except Exception as exc:
            self._block(f"{label} failed. {exc}")
            return False
        if not self._active():
            return False
        if not command:
            self._block(f"{label} refused.")
            return False
        self.status_label.setText(f"Queued {label}.")
        return True

    def _commit_pressure_spin(self):
        if not self._active():
            return False
        self.pressure_spin.interpretText()
        value = float(self.pressure_spin.value())
        if self._last_committed_pressure is not None and abs(value - self._last_committed_pressure) < 0.0005:
            return True
        if self._mode == self.MODE_PULL_BACK:
            setter = getattr(self.controller, "set_refuel_vacuum_pressure", None)
        else:
            setter = getattr(self.controller, "set_absolute_refuel_pressure", None)
        if not self._manual_command(f"{self.mode_label.text()} pressure {value:.2f} psi", setter, value):
            return False
        self._last_committed_pressure = value
        self._clear_spinbox_focus()
        return True

    def _commit_pulse_width_spin(self):
        if not self._active():
            return False
        self.pulse_width_spin.interpretText()
        value = int(self.pulse_width_spin.value())
        if value == self._last_committed_pulse_width:
            return True
        setter = getattr(self.controller, "set_refuel_pulse_width", None)
        if not self._manual_command(f"{self.mode_label.text()} pulse width {value} us", setter, value):
            return False
        self._last_committed_pulse_width = value
        self._clear_spinbox_focus()
        return True

    def _pulse_refuel(self):
        self.pulse_count_spin.interpretText()
        self._pulse_refuel_count(int(self.pulse_count_spin.value()))

    def _pulse_refuel_count(self, count):
        if self._commit_pressure_spin() and self._commit_pulse_width_spin():
            self._manual_command(f"{int(count)} refuel pulses in {self.mode_label.text()}",
                                 getattr(self.controller, "refuel_only", None), int(count))

    def _move_to_loading(self):
        self._manual_command("move to loading", getattr(self.controller, "move_to_location", None), "loading")

    def _move_to_camera(self):
        if self._mode == self.MODE_REFILL:
            self._manual_command("move to camera", getattr(self.controller, "move_to_location", None), "camera")

    def _request_close(self, result):
        if self._phase in ("opening", "blocked"):
            super().reject()
            return
        if not self._active():
            return
        exit_mode = getattr(self.controller, "exit_refuel_vacuum_mode", None)
        if not callable(exit_mode):
            self._block("Restore unavailable.")
            return

        def finish():
            self.status_label.setText("Restore commands completed.")
            self.done(result)

        def restore_target():
            self._request_step(
                f"Saved refuel pressure ({self._saved_refuel_pressure:.2f} psi)",
                exit_mode, finish, self._saved_refuel_pressure,
            )

        if self._saved_refuel_pulse_width is None:
            restore_target()
        else:
            self._request_step("Saved pulse width", getattr(self.controller, "set_refuel_pulse_width", None),
                               restore_target, self._saved_refuel_pulse_width)

    def _pause_from_escape(self):
        # Invalidate callbacks before pause can enter a nested operator dialog.
        self._interrupted()
        main_window = getattr(self.parent(), "main_window", None)
        pause = getattr(main_window, "pause_machine", None)
        if not callable(pause):
            pause = getattr(self.controller, "pause_commands", None)
        if not callable(pause) or pause() is False:
            self.status_label.setText("Pause could not be confirmed. Check machine state immediately.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._pause_from_escape()
            event.accept()
            return
        super().keyPressEvent(event)

    def accept(self):
        self._request_close(QtWidgets.QDialog.Accepted)

    def close_for_parent(self):
        """Owner teardown never expresses an operator's intent to restore pressure."""
        self._block("Imaging session closing.")
        super().reject()

    def reject(self):
        if self._phase in ("requesting", "waiting"):
            self._block("Close requested before the transition completed.")
        else:
            self._request_close(QtWidgets.QDialog.Rejected)

    def closeEvent(self, event):
        self.reject()
        # Keep errors visible and wait for deliberate restoration to finish.
        event.setAccepted(not self.isVisible())

    def hideEvent(self, event):
        self._phase = "closed"
        self._step_token = self._pending_command = None
        for signal, slot in self._connections:
            signal.disconnect(slot)
        self._connections.clear()
        super().hideEvent(event)


class PrinterHeadCleaningDialog(QtWidgets.QDialog):
    """Modal, stateful handoff for cleaning the bottom of the printer head."""

    PHASE_CONFIRM = "confirm"
    PHASE_MOVING_TO_LOADING = "moving_to_loading"
    PHASE_AT_LOADING = "at_loading"
    PHASE_RETURNING = "returning"
    PHASE_RECOVERY_ERROR = "recovery_error"

    def __init__(self, parent, model, controller, return_checkpoint, read_camera_was_armed):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self.return_checkpoint_id = str(return_checkpoint["checkpoint_id"])
        self.saved_position = {
            axis: int(return_checkpoint["position"][axis])
            for axis in ("X", "Y", "Z")
        }
        self.read_camera_was_armed = bool(read_camera_was_armed)
        self.phase = self.PHASE_CONFIRM
        self._move_token = 0
        self._completion_observed_token = None
        self._pending_failure_reason = None
        self._allow_close = False
        self._cleanup_done = False

        self.setObjectName("printerHeadCleaningDialog")
        self.setWindowTitle("Clean Printer Head")
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._build_ui()

        self._monitor_timer = QTimer(self)
        self._monitor_timer.setInterval(100)
        self._monitor_timer.timeout.connect(self._monitor_state)
        self._monitor_timer.start()
        self.finished.connect(self._cleanup)
        self._render_phase()

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("printerHeadCleaningStatusLabel")
        self.status_label.setWordWrap(True)
        status_font = self.status_label.font()
        status_font.setBold(True)
        self.status_label.setFont(status_font)
        layout.addWidget(self.status_label)

        self.position_label = QtWidgets.QLabel(
            "Return position: "
            f"X {self.saved_position['X']}, "
            f"Y {self.saved_position['Y']}, "
            f"Z {self.saved_position['Z']}"
        )
        self.position_label.setObjectName("printerHeadCleaningPositionLabel")
        self.position_label.setWordWrap(True)
        layout.addWidget(self.position_label)

        self.detail_label = QtWidgets.QLabel()
        self.detail_label.setObjectName("printerHeadCleaningDetailLabel")
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        self.confirm_row = QtWidgets.QWidget()
        confirm_layout = QtWidgets.QHBoxLayout(self.confirm_row)
        confirm_layout.setContentsMargins(0, 0, 0, 0)
        confirm_layout.addStretch(1)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.setObjectName("printerHeadCleaningCancelButton")
        self.move_to_loading_button = QtWidgets.QPushButton("Move to Loading Position")
        self.move_to_loading_button.setObjectName("printerHeadCleaningMoveButton")
        self.move_to_loading_button.setDefault(True)
        confirm_layout.addWidget(self.cancel_button)
        confirm_layout.addWidget(self.move_to_loading_button)
        layout.addWidget(self.confirm_row)

        self.loading_row = QtWidgets.QWidget()
        loading_layout = QtWidgets.QHBoxLayout(self.loading_row)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        self.exit_imager_button = QtWidgets.QPushButton("Exit Imager — Stay at Loading")
        self.exit_imager_button.setObjectName("printerHeadCleaningExitButton")
        self.return_button = QtWidgets.QPushButton("Return to Previous Imager Position")
        self.return_button.setObjectName("printerHeadCleaningReturnButton")
        self.return_button.setDefault(True)
        loading_layout.addWidget(self.exit_imager_button)
        loading_layout.addWidget(self.return_button)
        layout.addWidget(self.loading_row)

        self.cancel_button.clicked.connect(self.reject)
        self.move_to_loading_button.clicked.connect(self._move_to_loading)
        self.return_button.clicked.connect(self._request_return)
        self.exit_imager_button.clicked.connect(self._exit_imager)

    def _parent_dialog(self):
        return self.parent()

    def _commands_idle(self):
        parent = self._parent_dialog()
        checker = getattr(parent, "_head_cleaning_commands_idle", None)
        return bool(callable(checker) and checker())

    def _return_is_available(self):
        parent = self._parent_dialog()
        checker = getattr(parent, "_head_cleaning_motion_ready", None)
        if not callable(checker):
            return False, "Machine readiness cannot be verified."
        return checker(require_idle=True)

    def _render_phase(self):
        confirm = self.phase == self.PHASE_CONFIRM
        choices = self.phase in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}
        self.confirm_row.setVisible(confirm)
        self.loading_row.setVisible(choices)

        if confirm:
            self.status_label.setText("Move the printer head to the loading position for cleaning?")
            self.detail_label.setText(
                "Imaging will pause during the move. The saved XYZ position shown above will be used "
                "when you return."
            )
        elif self.phase == self.PHASE_MOVING_TO_LOADING:
            self.status_label.setText("Moving to the loading position…")
            self.detail_label.setText(
                "Keep clear of the machine. Cleaning options will appear only after motion completes."
            )
        elif self.phase == self.PHASE_AT_LOADING:
            self.exit_imager_button.setText("Exit Imager — Stay at Loading")
            self.status_label.setText("Printer head is at the loading position.")
            self.detail_label.setText(
                "Clean the bottom of the printer head as needed. When finished, clear all hands and "
                "tools before returning to the saved imager position."
            )
        elif self.phase == self.PHASE_RETURNING:
            self.status_label.setText("Returning to the saved imager position…")
            self.detail_label.setText("Keep clear of the machine until motion completes.")
        else:
            self.exit_imager_button.setText("Exit Imager — Stay at Current Position")
            self.status_label.setText("Printer-head cleaning motion needs operator attention.")
            self.detail_label.setText(str(self._pending_failure_reason or "Motion did not complete."))

        self._refresh_action_availability()

    def _refresh_action_availability(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        ready, reason = self._return_is_available()
        self.return_button.setEnabled(bool(ready))
        self.return_button.setToolTip("" if ready else str(reason))
        self.exit_imager_button.setEnabled(True)

    def _disarm_imaging(self):
        if not self.read_camera_was_armed:
            return True
        parent = self._parent_dialog()
        setter = getattr(parent, "_set_stream_capture_read_camera_enabled", None)
        if not callable(setter):
            self._enter_recovery_error("Droplet imaging could not be paused safely.")
            return False
        try:
            setter(False)
        except Exception as exc:
            self._enter_recovery_error(f"Droplet imaging could not be paused safely: {exc}")
            return False
        return True

    def _begin_move(self, phase, name, *, completion, dispatcher=None):
        self.phase = phase
        self._pending_failure_reason = None
        self._move_token += 1
        token = self._move_token
        self._completion_observed_token = None
        self._render_phase()
        try:
            callback = lambda: completion(token)
            if dispatcher is None:
                mover = getattr(self.controller, "move_to_location", None)
                if not callable(mover):
                    self._enter_recovery_error(
                        "The move-to-location command is unavailable."
                    )
                    return False
                result = mover(name, manual=True, on_complete=callback)
            else:
                result = dispatcher(callback)
        except Exception as exc:
            self._pending_failure_reason = f"Could not queue the move: {exc}"
            if self._commands_idle():
                self._enter_recovery_error(self._pending_failure_reason)
            return False
        if result is False:
            self._pending_failure_reason = (
                "The complete motion route could not be queued. The printer may have moved partway."
            )
            if self._commands_idle():
                self._enter_recovery_error(self._pending_failure_reason)
            return False
        return True

    def _move_to_loading(self):
        if self.phase != self.PHASE_CONFIRM:
            return
        self.phase = self.PHASE_MOVING_TO_LOADING
        self._render_phase()
        if not self._disarm_imaging() or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._begin_move(
            self.PHASE_MOVING_TO_LOADING,
            "loading",
            completion=self._on_loading_complete,
        )

    def _on_loading_complete(self, token):
        if token != self._move_token or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._completion_observed_token = token
        QTimer.singleShot(0, lambda token=token: self._finish_loading_move(token))

    def _finish_loading_move(self, token):
        if token != self._move_token or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._completion_observed_token = None
        self.phase = self.PHASE_AT_LOADING
        self._pending_failure_reason = None
        self._render_phase()

    def _confirm_clear_to_return(self):
        message_box = QtWidgets.QMessageBox(self)
        message_box.setIcon(QtWidgets.QMessageBox.Warning)
        message_box.setWindowTitle("Clear the printer before returning")
        message_box.setText(
            "Remove all hands, wipes, and tools from the printer, then return to the saved imager position."
        )
        return_button = message_box.addButton(
            "Return to Previous Position", QtWidgets.QMessageBox.AcceptRole
        )
        cancel_button = message_box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        message_box.setDefaultButton(cancel_button)
        message_box.exec()
        return message_box.clickedButton() is return_button

    def _request_return(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        ready, reason = self._return_is_available()
        if not ready:
            self.return_button.setToolTip(str(reason))
            return
        if not self._confirm_clear_to_return():
            return
        returner = getattr(
            self.controller,
            "return_to_printer_head_cleaning_checkpoint",
            None,
        )
        if not callable(returner):
            self._enter_recovery_error(
                "The Controller-owned cleaning return command is unavailable."
            )
            return
        self._begin_move(
            self.PHASE_RETURNING,
            "camera",
            completion=self._on_return_complete,
            dispatcher=lambda callback: returner(
                self.return_checkpoint_id,
                on_complete=callback,
            ),
        )

    def _on_return_complete(self, token):
        if token != self._move_token or self.phase != self.PHASE_RETURNING:
            return
        self._completion_observed_token = token
        QTimer.singleShot(0, lambda token=token: self._finish_return_move(token))

    def _finish_return_move(self, token):
        if token != self._move_token or self.phase != self.PHASE_RETURNING:
            return
        self._completion_observed_token = None
        parent = self._parent_dialog()
        restorer = getattr(parent, "_finish_head_cleaning_return", None)
        if callable(restorer):
            restorer(self.read_camera_was_armed)
        self._allow_close = True
        self.accept()

    def _enter_recovery_error(self, reason):
        if self.phase == self.PHASE_CONFIRM:
            return
        self._completion_observed_token = None
        self.phase = self.PHASE_RECOVERY_ERROR
        self._pending_failure_reason = (
            f"{str(reason or 'Motion did not complete.')} "
            "Do not assume the printer is at the loading or saved imager position. Keep clear until motion stops."
        )
        self._render_phase()

    def handle_controller_error(self, title, message):
        if self.phase in {
            self.PHASE_MOVING_TO_LOADING,
            self.PHASE_AT_LOADING,
            self.PHASE_RETURNING,
        }:
            detail = ": ".join(part for part in (str(title or ""), str(message or "")) if part)
            self._enter_recovery_error(detail or "The controller reported a motion error.")

    def handle_transport_fault(self, report=None):
        if self.phase == self.PHASE_CONFIRM:
            return
        summary = "Command transport became untrusted during the cleaning workflow."
        if isinstance(report, dict) and report.get("summary"):
            summary = str(report["summary"])
        self._enter_recovery_error(summary)

    def _monitor_state(self):
        if self.phase in {self.PHASE_MOVING_TO_LOADING, self.PHASE_RETURNING}:
            if self._commands_idle():
                # The motion callback defers its UI transition out of the queue
                # handler. Do not mistake that short handoff window for a lost callback.
                if self._completion_observed_token == self._move_token:
                    return
                reason = self._pending_failure_reason or (
                    "The command queue became idle without confirming the requested destination."
                )
                self._enter_recovery_error(reason)
            return
        if self.phase == self.PHASE_AT_LOADING:
            parent = self._parent_dialog()
            checker = getattr(parent, "_head_cleaning_motion_ready", None)
            if callable(checker):
                ready, reason = checker(require_idle=False)
                if not ready:
                    self._enter_recovery_error(reason)
                    return
        self._refresh_action_availability()

    def _exit_imager(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        parent = self._parent_dialog()
        closer = getattr(parent, "_exit_imager_from_head_cleaning", None)
        if not callable(closer):
            self._enter_recovery_error("The droplet imager could not be closed.")
            return
        self.hide()
        if not closer(self):
            self.show()
            self.raise_()
            self.activateWindow()
            self._render_phase()

    def close_for_parent(self):
        self._allow_close = True
        self._cleanup()
        self.done(QtWidgets.QDialog.Rejected)

    def _cleanup(self, *_args):
        if self._cleanup_done:
            return
        self._cleanup_done = True
        self._completion_observed_token = None
        self._monitor_timer.stop()
        releaser = getattr(
            self.controller,
            "release_printer_head_cleaning_checkpoint",
            None,
        )
        if callable(releaser):
            try:
                releaser(self.return_checkpoint_id)
            except Exception:
                pass

    def reject(self):
        if self.phase != self.PHASE_CONFIRM and not self._allow_close:
            return
        self._allow_close = True
        super().reject()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.phase == self.PHASE_CONFIRM:
                self.reject()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.phase != self.PHASE_CONFIRM and not self._allow_close:
            event.ignore()
            return
        self._allow_close = True
        self._cleanup()
        super().closeEvent(event)


class ManualRefuelCheckDialog(QtWidgets.QDialog):
    DEFAULT_TRIAL_DROPLETS = 5
    SOURCE = "manual_refuel_check_dialog"
    OUTCOME_BLOCKED_MESSAGE = "Run a paired trial before recording a result."
    BUTTON_STYLE_COLORS = {
        "increase_strong": ("dark_blue", "#063f99", "#ffffff"),
        "increase_soft": ("light_blue", "#275fb8", "#ffffff"),
        "decrease_soft": ("red", "#a92222", "#ffffff"),
        "decrease_strong": ("dark_red", "#8a0303", "#ffffff"),
        "stable": ("green", "#1c591e", "#ffffff"),
        "done": ("dark_blue", "#063f99", "#ffffff"),
        "neutral": ("dark_gray", "#4d4d4d", "#ffffff"),
    }

    def __init__(
        self,
        parent,
        model,
        controller,
        *,
        simulation_outcome_callback=None,
        expected_calibration_fingerprint=None,
    ):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self.simulation_outcome_callback = (
            simulation_outcome_callback
            if callable(simulation_outcome_callback)
            else None
        )
        self.expected_calibration_fingerprint = (
            None
            if expected_calibration_fingerprint is None
            else str(expected_calibration_fingerprint)
        )
        if self.simulation_outcome_callback is not None:
            runtime_context = getattr(parent, "runtime_context", None)
            if runtime_context is not SIMULATION_RUNTIME_CONTEXT:
                raise RuntimeError(
                    "Simulated manual-refuel recording requires canonical simulation runtime."
                )
        self.color_dict = dict(getattr(parent, "color_dict", {}) or {})
        self.trial_count = 0
        self.last_trial_droplet_count = None
        self._shortcut_handles = []

        self.setWindowTitle("Manual Refuel Check")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._build_ui()
        self._setup_shortcuts()
        self._update_outcome_buttons_enabled()

    def _resolve_button_color(self, role):
        color_key, fallback, text = self.BUTTON_STYLE_COLORS.get(
            role,
            self.BUTTON_STYLE_COLORS["neutral"],
        )
        return str(self.color_dict.get(color_key) or fallback), str(text)

    @staticmethod
    def _shift_color(hex_color, amount):
        color = QColor(str(hex_color))
        if not color.isValid():
            color = QColor("#4d4d4d")
        amount = max(-1.0, min(1.0, float(amount)))
        channels = []
        for channel in (color.red(), color.green(), color.blue()):
            if amount >= 0:
                shifted = channel + (255 - channel) * amount
            else:
                shifted = channel * (1 + amount)
            channels.append(int(max(0, min(255, round(shifted)))))
        return QColor(*channels).name()

    def _button_style(self, role):
        fill, text = self._resolve_button_color(role)
        top = self._shift_color(fill, 0.28)
        hover_fill = self._shift_color(fill, 0.10)
        hover_top = self._shift_color(fill, 0.36)
        pressed_fill = self._shift_color(fill, -0.18)
        pressed_top = self._shift_color(fill, -0.06)
        return (
            "QPushButton {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {top}, stop:1 {fill});"
            f"color: {text};"
            "border: 1px solid #4d4d4d;"
            "border-radius: 4px;"
            "padding: 6px 8px;"
            "font-weight: 600;"
            "}"
            "QPushButton:hover {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hover_top}, stop:1 {hover_fill});"
            "}"
            "QPushButton:pressed {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pressed_top}, stop:1 {pressed_fill});"
            "padding-top: 7px;"
            "padding-bottom: 5px;"
            "}"
            "QPushButton:disabled {"
            "background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #777777, stop:1 #555555);"
            "color: #aaaaaa;"
            "border: 1px solid #444444;"
            "}"
        )

    def _apply_button_style(self, button, role):
        button.setProperty("manual_refuel_style_role", role)
        button.setStyleSheet(self._button_style(role))

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.synthetic_refuel_banner = None
        if self.simulation_outcome_callback is not None:
            self.synthetic_refuel_banner = QtWidgets.QLabel(
                "SIMULATED MANUAL REFUEL — NO PHYSICAL FLUID OBSERVATION"
            )
            self.synthetic_refuel_banner.setObjectName("syntheticManualRefuelBanner")
            self.synthetic_refuel_banner.setWordWrap(True)
            self.synthetic_refuel_banner.setStyleSheet(
                "font-weight: bold; color: #1f2937; background: #f59e0b; padding: 8px;"
            )
            layout.addWidget(self.synthetic_refuel_banner)

        self.status_label = QtWidgets.QLabel(
            "Step 1: move to loading and center the visible channel level."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        center_group = QtWidgets.QGroupBox("1. Center level")
        center_layout = QtWidgets.QVBoxLayout(center_group)
        center_help = QtWidgets.QLabel(
            "Use Move to Loading, Refuel Only, and Print Only until the fluid level is near the middle of the channel."
        )
        center_help.setWordWrap(True)
        center_layout.addWidget(center_help)
        move_row = QtWidgets.QHBoxLayout()
        self.move_loading_button = QtWidgets.QPushButton("Move to Loading")
        self.move_loading_button.clicked.connect(self.move_to_loading)
        move_row.addWidget(self.move_loading_button)
        move_row.addStretch(1)
        center_layout.addLayout(move_row)
        control_panel_layout = QtWidgets.QHBoxLayout()
        control_panel_layout.setSpacing(12)

        pulse_grid = QtWidgets.QGridLayout()
        self.pulse_grid = pulse_grid
        pulse_grid.setHorizontalSpacing(8)
        pulse_grid.setVerticalSpacing(6)
        self.increase_level_label = QtWidgets.QLabel("Increase level")
        self.increase_level_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.decrease_level_label = QtWidgets.QLabel("Decrease level")
        self.decrease_level_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.refuel_20_button = QtWidgets.QPushButton("Refuel only 20 pulses (z)")
        self.refuel_5_button = QtWidgets.QPushButton("Refuel only 5 pulses (x)")
        self.print_only_5_button = QtWidgets.QPushButton("Print only 5 pulses (c)")
        self.print_only_20_button = QtWidgets.QPushButton("Print only 20 pulses (v)")
        self._apply_button_style(self.refuel_20_button, "increase_strong")
        self._apply_button_style(self.refuel_5_button, "increase_soft")
        self._apply_button_style(self.print_only_5_button, "decrease_soft")
        self._apply_button_style(self.print_only_20_button, "decrease_strong")
        self.refuel_5_button.clicked.connect(lambda: self.refuel_only(5))
        self.refuel_20_button.clicked.connect(lambda: self.refuel_only(20))
        self.print_only_5_button.clicked.connect(lambda: self.print_only(5))
        self.print_only_20_button.clicked.connect(lambda: self.print_only(20))
        pulse_grid.addWidget(self.increase_level_label, 0, 0)
        pulse_grid.addWidget(self.refuel_20_button, 0, 1)
        pulse_grid.addWidget(self.refuel_5_button, 1, 1)
        pulse_grid.addWidget(self.print_only_5_button, 2, 1)
        pulse_grid.addWidget(self.decrease_level_label, 3, 0)
        pulse_grid.addWidget(self.print_only_20_button, 3, 1)
        pulse_grid.setColumnStretch(1, 1)
        control_panel_layout.addLayout(pulse_grid, 3)

        self.center_level_divider = QtWidgets.QFrame()
        self.center_level_divider.setFrameShape(QtWidgets.QFrame.VLine)
        self.center_level_divider.setFrameShadow(QtWidgets.QFrame.Plain)
        self.center_level_divider.setStyleSheet("color: #94a3b8;")
        control_panel_layout.addWidget(self.center_level_divider)

        pressure_layout = QtWidgets.QVBoxLayout()
        self.pressure_layout = pressure_layout
        pressure_layout.setSpacing(6)
        pressure_buttons = [
            ("+1.0 psi (4)", 1.0, "increase_strong"),
            ("+0.1 psi (3)", 0.1, "increase_soft"),
            ("-0.1 psi (2)", -0.1, "decrease_soft"),
            ("-1.0 psi (1)", -1.0, "decrease_strong"),
        ]
        self.refuel_pressure_buttons = []
        for label, delta, role in pressure_buttons:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _checked=False, value=delta: self.adjust_refuel_pressure(value))
            self._apply_button_style(button, role)
            self.refuel_pressure_buttons.append(button)
            pressure_layout.addWidget(button)
        control_panel_layout.addLayout(pressure_layout, 2)
        center_layout.addLayout(control_panel_layout)
        layout.addWidget(center_group)

        trial_group = QtWidgets.QGroupBox("2. Run paired trial")
        trial_outer_layout = QtWidgets.QVBoxLayout(trial_group)
        trial_help = QtWidgets.QLabel(
            "Run paired print/refuel droplets and watch whether the channel level stays stable, rises, or falls."
        )
        trial_help.setWordWrap(True)
        trial_outer_layout.addWidget(trial_help)
        trial_layout = QtWidgets.QHBoxLayout()
        trial_layout.addWidget(QtWidgets.QLabel("Droplets:"))
        self.trial_droplets_spin = QtWidgets.QSpinBox()
        self.trial_droplets_spin.setRange(1, 1000)
        self.trial_droplets_spin.setValue(self.DEFAULT_TRIAL_DROPLETS)
        self.trial_droplets_spin.setKeyboardTracking(False)
        trial_layout.addWidget(self.trial_droplets_spin)
        self.run_trial_button = QtWidgets.QPushButton("Run Trial")
        self.run_trial_button.clicked.connect(lambda _checked=False: self.run_paired_trial())
        trial_layout.addWidget(self.run_trial_button)
        trial_outer_layout.addLayout(trial_layout)
        layout.addWidget(trial_group)

        outcome_group = QtWidgets.QGroupBox("3. Record result")
        outcome_outer_layout = QtWidgets.QVBoxLayout(outcome_group)
        self.outcome_help_label = QtWidgets.QLabel(self.OUTCOME_BLOCKED_MESSAGE)
        self.outcome_help_label.setWordWrap(True)
        outcome_outer_layout.addWidget(self.outcome_help_label)
        outcome_button_layout = QtWidgets.QVBoxLayout()
        self.outcome_button_layout = outcome_button_layout
        outcome_button_layout.setSpacing(6)
        self.stable_button = QtWidgets.QPushButton("Stable")
        self.level_rose_button = QtWidgets.QPushButton("Level moved up")
        self.level_fell_button = QtWidgets.QPushButton("Level moved down")
        self.unclear_button = QtWidgets.QPushButton("Unclear")
        self._apply_button_style(self.stable_button, "stable")
        self._apply_button_style(self.level_rose_button, "increase_soft")
        self._apply_button_style(self.level_fell_button, "decrease_soft")
        self._apply_button_style(self.unclear_button, "neutral")
        self.outcome_buttons = [
            self.stable_button,
            self.level_rose_button,
            self.level_fell_button,
            self.unclear_button,
        ]
        self.stable_button.clicked.connect(lambda: self.record_outcome("passed", "stable"))
        self.level_rose_button.clicked.connect(lambda: self.record_outcome("failed", "level_rose"))
        self.level_fell_button.clicked.connect(lambda: self.record_outcome("failed", "level_fell"))
        self.unclear_button.clicked.connect(lambda: self.record_outcome("unclear", "unclear"))
        for button in self.outcome_buttons:
            outcome_button_layout.addWidget(button)
        outcome_outer_layout.addLayout(outcome_button_layout)
        layout.addWidget(outcome_group)

        self.shortcut_help_label = QtWidgets.QLabel(
            "Shortcuts: Refuel only 20 pulses (z), Refuel only 5 pulses (x), "
            "Print only 5 pulses (c), Print only 20 pulses (v), "
            "+1.0 psi (4), +0.1 psi (3), -0.1 psi (2), -1.0 psi (1), "
            "w/e/r/t paired trial 1/5/10/20, Esc pause."
        )
        self.shortcut_help_label.setWordWrap(True)
        layout.addWidget(self.shortcut_help_label)

        close_row = QtWidgets.QHBoxLayout()
        close_row.addStretch(1)
        self.close_button = QtWidgets.QPushButton("Close")
        self.close_button.clicked.connect(self.accept)
        self._apply_button_style(self.close_button, "neutral")
        close_row.addWidget(self.close_button)
        layout.addLayout(close_row)

    def _setup_shortcuts(self):
        shortcut_bindings = [
            ("1", lambda: self.adjust_refuel_pressure(-1.0)),
            ("2", lambda: self.adjust_refuel_pressure(-0.1)),
            ("3", lambda: self.adjust_refuel_pressure(0.1)),
            ("4", lambda: self.adjust_refuel_pressure(1.0)),
            ("z", lambda: self.refuel_only(20)),
            ("x", lambda: self.refuel_only(5)),
            ("c", lambda: self.print_only(5)),
            ("v", lambda: self.print_only(20)),
            ("w", lambda: self.run_paired_trial(1)),
            ("e", lambda: self.run_paired_trial(5)),
            ("r", lambda: self.run_paired_trial(10)),
            ("t", lambda: self.run_paired_trial(20)),
        ]
        for key_sequence, callback in shortcut_bindings:
            shortcut = QShortcut(QKeySequence(key_sequence), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda cb=callback: self._run_manual_shortcut(cb))
            self._shortcut_handles.append(shortcut)

        self.shortcut_pause = QShortcut(QKeySequence("Esc"), self)
        self.shortcut_pause.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_pause.activated.connect(self._pause_from_escape)
        self._shortcut_handles.append(self.shortcut_pause)

    def _manual_shortcuts_enabled(self):
        if self.trial_droplets_spin.hasFocus():
            return False
        focus_widget = QtWidgets.QApplication.focusWidget()
        if focus_widget is None:
            return True
        return not (
            focus_widget is self.trial_droplets_spin
            or self.trial_droplets_spin.isAncestorOf(focus_widget)
        )

    def _run_manual_shortcut(self, callback):
        if not self._manual_shortcuts_enabled():
            return False
        callback()
        return True

    def _update_outcome_buttons_enabled(self):
        enabled = self.trial_count > 0
        message = (
            "A paired trial has been queued. Wait for it to finish, then record how the channel level changed."
            if enabled
            else self.OUTCOME_BLOCKED_MESSAGE
        )
        self.outcome_help_label.setText(message)
        tooltip = "" if enabled else self.OUTCOME_BLOCKED_MESSAGE
        for button in self.outcome_buttons:
            button.setEnabled(enabled)
            button.setToolTip(tooltip)

    def _queue_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        if not callable(checker):
            self.status_label.setText("Command queue status is unavailable.")
            return False
        try:
            idle = bool(checker())
        except Exception:
            idle = False
        if not idle:
            self.status_label.setText("Commands are still running. Wait for the queue to finish.")
        return idle

    def _queue_action(self, method_name, *args, success_message):
        if not self._queue_idle():
            return False
        method = getattr(self.controller, method_name, None)
        if not callable(method):
            self.status_label.setText(f"{method_name} is unavailable.")
            return False
        result = method(*args, manual=True)
        if result is False:
            self.status_label.setText(f"Failed to queue {success_message.lower()}.")
            return False
        self.status_label.setText(success_message)
        return True

    def move_to_loading(self):
        return self._queue_action("move_to_location", "loading", success_message="Queued move to loading.")

    def refuel_only(self, count):
        return self._queue_action(
            "refuel_only",
            int(count),
            success_message=f"Queued {int(count)} refuel-only pulses.",
        )

    def print_only(self, count):
        return self._queue_action(
            "print_only",
            int(count),
            success_message=f"Queued {int(count)} print-only pulses.",
        )

    def adjust_refuel_pressure(self, delta):
        return self._queue_action(
            "set_relative_refuel_pressure",
            float(delta),
            success_message=f"Queued refuel pressure change {float(delta):+.1f} psi.",
        )

    def run_paired_trial(self, count=None):
        if count is None:
            count = int(self.trial_droplets_spin.value())
        else:
            count = int(count)
            self.trial_droplets_spin.setValue(count)
        if self._queue_action(
            "print_droplets",
            count,
            success_message=f"Queued paired trial with {count} droplets. Watch the level, then record the result.",
        ):
            self.trial_count += 1
            self.last_trial_droplet_count = count
            self._update_outcome_buttons_enabled()
            return True
        return False

    def record_outcome(self, status, judgment):
        if self.trial_count <= 0:
            self.status_label.setText(self.OUTCOME_BLOCKED_MESSAGE)
            self.outcome_help_label.setText(self.OUTCOME_BLOCKED_MESSAGE)
            return False
        if not self._queue_idle():
            return False
        recorder = self.simulation_outcome_callback
        if recorder is None:
            recorder = getattr(self.controller, "record_manual_refuel_check_outcome", None)
        if not callable(recorder):
            self.status_label.setText("Manual refuel check recording is unavailable.")
            return False
        if self.simulation_outcome_callback is not None:
            result = recorder(
                status,
                expected_calibration_fingerprint=(
                    self.expected_calibration_fingerprint
                ),
                operator_judgment=judgment,
                trial_droplet_count=self.last_trial_droplet_count,
                trial_count=self.trial_count,
            )
        else:
            result = recorder(
                status,
                self.SOURCE,
                operator_judgment=judgment,
                trial_droplet_count=self.last_trial_droplet_count,
                trial_count=self.trial_count,
            )
        if isinstance(result, dict) and result.get("ok") is False:
            self.status_label.setText(str(result.get("message") or "Failed to record manual refuel check."))
            return False
        if status == "passed":
            self.status_label.setText(
                "Manual refuel check passed. Close this window and start the print array again."
            )
            self.close_button.setText("Done")
            self._apply_button_style(self.close_button, "done")
            self.close_button.setDefault(True)
            self.close_button.setFocus()
        elif judgment == "level_rose":
            self.status_label.setText(
                "Recorded level moved up. Decrease refuel pressure, re-center the level if needed, and retest."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        elif judgment == "level_fell":
            self.status_label.setText(
                "Recorded level moved down. Increase refuel pressure, re-center the level if needed, and retest."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        else:
            self.status_label.setText(
                "Recorded unclear manual refuel check. Re-center the level and run another paired trial."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        return True

    def _pause_from_escape(self):
        parent = self.parent()
        pause = getattr(parent, "pause_machine", None)
        if callable(pause):
            pause()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
            return
        main_window = getattr(parent, "main_window", None)
        pause = getattr(main_window, "pause_machine", None)
        if callable(pause):
            pause()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
            return
        pause_commands = getattr(self.controller, "pause_commands", None)
        if callable(pause_commands):
            pause_commands()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
        else:
            self.status_label.setText("Pause shortcut is unavailable in manual refuel check.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._pause_from_escape()
            event.accept()
            return
        super().keyPressEvent(event)


class ExperimentalBalanceConnectionGroup(QtWidgets.QGroupBox):
    """Explicit connection controls for the opt-in HPB balance service."""

    _BUSY_STATES = {"connecting", "streaming", "disconnecting"}
    _PORT_LABEL_MAX_CHARS = 56

    @classmethod
    def _compact_port_display_label(cls, label):
        text = str(label or "")
        if len(text) <= cls._PORT_LABEL_MAX_CHARS:
            return text
        separator = " ... "
        remaining = cls._PORT_LABEL_MAX_CHARS - len(separator)
        leading = remaining // 2
        trailing = remaining - leading
        return f"{text[:leading]}{separator}{text[-trailing:]}"

    def __init__(self, controller, *, preselected_port="", parent=None):
        super().__init__("Experimental Balance", parent)
        self.controller = controller
        self._preselected_port = str(preselected_port or "").strip()
        self._state = "disconnected"
        self._stream_capture_status = "idle"

        layout = QtWidgets.QGridLayout(self)
        layout.setColumnStretch(1, 1)
        self.port_combo = QtWidgets.QComboBox()
        self.port_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.port_combo.setMinimumContentsLength(18)
        self.port_combo.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.refresh_button = QtWidgets.QPushButton("Refresh")
        self.connection_button = QtWidgets.QPushButton("Connect")
        self.connection_state_label = QtWidgets.QLabel("Disconnected")
        self.connection_state_label.setWordWrap(True)
        self.last_reading_label = QtWidgets.QLabel("Last reading: —")
        self.stream_opt_in_checkbox = QtWidgets.QCheckBox(
            "Use connected balance for stream capture"
        )
        self.measurement_status_label = QtWidgets.QLabel(
            "Starting-mass measurement: inactive"
        )
        self.measurement_status_label.setWordWrap(True)
        self.measurement_progress_label = QtWidgets.QLabel("")
        self.measurement_progress_label.setWordWrap(True)
        self.candidate_mass_label = QtWidgets.QLabel("Candidate starting mass: —")
        self.use_previous_mass_button = QtWidgets.QPushButton(
            "Use Previous Ending Mass"
        )
        self.measure_new_mass_button = QtWidgets.QPushButton(
            "Measure New Starting Mass"
        )
        self.start_reading_button = QtWidgets.QPushButton(
            "Sample Placed - Read Starting Mass"
        )
        self.cancel_reading_button = QtWidgets.QPushButton("Cancel Reading")
        self.retry_reading_button = QtWidgets.QPushButton("Read Again")
        self.manual_starting_mass_button = QtWidgets.QPushButton(
            "Use Manual Starting Mass"
        )
        self.confirm_starting_mass_button = QtWidgets.QPushButton(
            "Same Tube Reinstalled - Confirm Starting Mass & Return to Camera"
        )
        self.confirm_starting_return_button = QtWidgets.QPushButton(
            "Same Tube Reinstalled - Return to Camera"
        )

        layout.addWidget(QtWidgets.QLabel("Balance port:"), 0, 0)
        layout.addWidget(self.port_combo, 0, 1)
        layout.addWidget(self.refresh_button, 0, 2)
        layout.addWidget(self.connection_button, 1, 0, 1, 3)
        layout.addWidget(self.connection_state_label, 2, 0, 1, 3)
        layout.addWidget(self.last_reading_label, 3, 0, 1, 3)
        layout.addWidget(self.stream_opt_in_checkbox, 4, 0, 1, 3)
        layout.addWidget(self.measurement_status_label, 5, 0, 1, 3)
        layout.addWidget(self.measurement_progress_label, 6, 0, 1, 3)
        layout.addWidget(self.candidate_mass_label, 7, 0, 1, 3)
        layout.addWidget(self.use_previous_mass_button, 8, 0, 1, 3)
        layout.addWidget(self.measure_new_mass_button, 9, 0, 1, 3)
        layout.addWidget(self.start_reading_button, 10, 0, 1, 3)
        layout.addWidget(self.cancel_reading_button, 11, 0, 1, 3)
        layout.addWidget(self.retry_reading_button, 12, 0, 1, 3)
        layout.addWidget(self.manual_starting_mass_button, 13, 0, 1, 3)
        layout.addWidget(self.confirm_starting_mass_button, 14, 0, 1, 3)
        layout.addWidget(self.confirm_starting_return_button, 15, 0, 1, 3)

        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connection_button.clicked.connect(self._toggle_connection)
        self.port_combo.currentIndexChanged.connect(self._update_controls)
        self.port_combo.currentIndexChanged.connect(
            self._update_selected_port_tooltip
        )
        self.stream_opt_in_checkbox.toggled.connect(self._toggle_stream_opt_in)
        self.use_previous_mass_button.clicked.connect(
            getattr(controller, "use_previous_stream_gravimetric_starting_mass", lambda: None)
        )
        self.measure_new_mass_button.clicked.connect(
            getattr(controller, "measure_new_stream_gravimetric_starting_mass", lambda: None)
        )
        self.start_reading_button.clicked.connect(
            getattr(controller, "start_stream_gravimetric_starting_mass", lambda: None)
        )
        self.cancel_reading_button.clicked.connect(
            controller.cancel_stream_gravimetric_starting_mass
        )
        self.retry_reading_button.clicked.connect(
            controller.retry_stream_gravimetric_starting_mass
        )
        self.manual_starting_mass_button.clicked.connect(
            controller.use_manual_stream_gravimetric_starting_mass
        )
        self.confirm_starting_mass_button.clicked.connect(
            controller.confirm_stream_gravimetric_starting_mass
        )
        self.confirm_starting_return_button.clicked.connect(
            getattr(controller, "confirm_stream_gravimetric_starting_return_ready", lambda: None)
        )
        controller.experimental_balance_connection_changed.connect(
            self._on_connection_changed
        )
        controller.experimental_balance_reading_received.connect(
            self._on_reading_received
        )
        controller.experimental_balance_stream_opt_in_changed.connect(
            self._on_stream_opt_in_changed
        )

        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(
            bool(controller.experimental_balance_stream_opt_in)
        )
        self.stream_opt_in_checkbox.blockSignals(False)

        self.refresh_ports()
        cached_reading = controller.get_experimental_balance_last_reading()
        if cached_reading is not None:
            self._on_reading_received(cached_reading)
        cached_snapshot = controller.get_experimental_balance_connection_snapshot()
        if cached_snapshot is not None:
            self._on_connection_changed(cached_snapshot)
        else:
            self._update_controls()
        self.update_stream_capture_state({"status": "idle"})

    @staticmethod
    def _state_name(snapshot) -> str:
        state = getattr(snapshot, "state", "disconnected")
        return str(getattr(state, "value", state)).casefold()

    def refresh_ports(self):
        if self._state in self._BUSY_STATES:
            return
        previous = str(self.port_combo.currentData() or "")
        descriptors = self.controller.list_experimental_balance_ports()
        self.port_combo.clear()
        for descriptor in descriptors:
            display_label = str(descriptor.display_label)
            self.port_combo.addItem(
                self._compact_port_display_label(display_label),
                descriptor.device_path,
            )
            self.port_combo.setItemData(
                self.port_combo.count() - 1,
                display_label,
                QtCore.Qt.ItemDataRole.ToolTipRole,
            )
        preferred = self._preselected_port or previous
        if preferred:
            index = self.port_combo.findData(preferred)
            if index >= 0:
                self.port_combo.setCurrentIndex(index)
        self._update_selected_port_tooltip()
        self._update_controls()

    def _update_selected_port_tooltip(self, *_args):
        full_label = self.port_combo.itemData(
            self.port_combo.currentIndex(),
            QtCore.Qt.ItemDataRole.ToolTipRole,
        )
        self.port_combo.setToolTip(str(full_label or ""))

    def _toggle_connection(self):
        if self._state in {"streaming", "error"}:
            self.controller.disconnect_experimental_balance()
            return
        if self._state == "disconnected":
            selected = str(self.port_combo.currentData() or "").strip()
            if selected:
                self.controller.connect_experimental_balance(selected)

    def _on_connection_changed(self, snapshot):
        self._state = self._state_name(snapshot)
        detail = str(getattr(snapshot, "detail", "") or "").strip()
        labels = {
            "disconnected": "Disconnected",
            "connecting": "Connecting…",
            "streaming": "Streaming",
            "disconnecting": "Disconnecting…",
            "error": "Error",
            "closed": "Closed",
        }
        text = labels.get(self._state, self._state.title())
        self.connection_state_label.setText(
            f"{text}: {detail}" if detail else text
        )
        self._update_controls()

    def _on_reading_received(self, reading):
        mass = getattr(reading, "mass_mg", getattr(reading, "display_value", "?"))
        stability = "stable" if bool(getattr(reading, "device_stable", False)) else "unstable"
        self.last_reading_label.setText(
            f"Last reading: {mass} mg ({stability})"
        )

    def _toggle_stream_opt_in(self, checked):
        if self.controller.set_experimental_balance_stream_opt_in(bool(checked)):
            return
        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(
            bool(self.controller.experimental_balance_stream_opt_in)
        )
        self.stream_opt_in_checkbox.blockSignals(False)

    def _on_stream_opt_in_changed(self, enabled):
        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(bool(enabled))
        self.stream_opt_in_checkbox.blockSignals(False)
        self._update_controls()

    def update_stream_capture_state(self, state):
        state = dict(state or {})
        self._stream_capture_status = str(state.get("status") or "idle")
        request_status = str(state.get("balance_request_status") or "inactive")
        message = str(state.get("balance_status_message") or "").strip()
        self.measurement_status_label.setText(
            message
            or f"Starting-mass measurement: {request_status.replace('_', ' ')}"
        )
        progress = dict(state.get("balance_progress") or {})
        if progress:
            elapsed_s = float(int(progress.get("elapsed_ms") or 0)) / 1000.0
            samples = int(progress.get("retained_sample_count") or 0)
            mass = progress.get("latest_mass_mg", "?")
            stability = (
                "stable" if progress.get("latest_device_stable") else "unstable"
            )
            self.measurement_progress_label.setText(
                f"{elapsed_s:.1f} s | {samples} retained samples | "
                f"{mass} mg ({stability})"
            )
        else:
            self.measurement_progress_label.setText("")
        capture = dict(state.get("starting_mass_capture") or {})
        candidate_mass = capture.get("stable_mass_mg")
        self.candidate_mass_label.setText(
            "Candidate starting mass: —"
            if candidate_mass in (None, "")
            else f"Candidate starting mass: {candidate_mass} mg"
        )

        waiting = (
            self._stream_capture_status == "awaiting_starting_balance_mass"
            and request_status in {"requesting", "waiting", "cancelling"}
        )
        retryable = (
            self._stream_capture_status
            in {
                "awaiting_starting_balance_mass",
                "awaiting_starting_balance_confirmation",
            }
            and request_status
            in {"stable_candidate", "timeout", "cancelled", "error", "rejected"}
        )
        pending = self._stream_capture_status in {
            "awaiting_starting_balance_mass",
            "awaiting_starting_balance_confirmation",
        }
        confirming = (
            self._stream_capture_status == "awaiting_starting_balance_confirmation"
            and request_status == "stable_candidate"
        )
        choosing = self._stream_capture_status == "awaiting_starting_baseline_choice"
        ready = self._stream_capture_status == "awaiting_starting_balance_ready"
        return_ready = self._stream_capture_status == "awaiting_starting_camera_return_ready"
        baseline_mass = state.get("reusable_baseline_mass_mg")
        if choosing and baseline_mass not in (None, ""):
            self.candidate_mass_label.setText(
                f"Previous verified ending mass: {baseline_mass} mg"
            )
        self.use_previous_mass_button.setVisible(choosing)
        self.use_previous_mass_button.setEnabled(choosing and self._state == "streaming")
        self.measure_new_mass_button.setVisible(choosing)
        self.measure_new_mass_button.setEnabled(choosing)
        self.start_reading_button.setVisible(ready)
        self.start_reading_button.setEnabled(ready and self._state == "streaming")
        self.cancel_reading_button.setVisible(waiting)
        self.cancel_reading_button.setEnabled(
            waiting and request_status != "cancelling"
        )
        self.retry_reading_button.setVisible(retryable)
        self.retry_reading_button.setEnabled(
            retryable and self._state == "streaming"
        )
        self.manual_starting_mass_button.setVisible(pending or ready)
        self.manual_starting_mass_button.setEnabled(pending or ready)
        self.confirm_starting_mass_button.setVisible(confirming)
        self.confirm_starting_mass_button.setEnabled(confirming)
        self.confirm_starting_return_button.setVisible(return_ready)
        self.confirm_starting_return_button.setEnabled(return_ready)
        self.candidate_mass_label.setVisible(confirming or choosing)
        self.measurement_status_label.setVisible(
            pending or ready or choosing or return_ready
        )
        self.measurement_progress_label.setVisible(pending and bool(progress))
        self._update_controls()

    def _update_controls(self, *_args):
        busy = self._state in self._BUSY_STATES
        self.port_combo.setEnabled(not busy and self._state == "disconnected")
        self.refresh_button.setEnabled(not busy and self._state == "disconnected")
        if self._state in {"streaming", "error"}:
            self.connection_button.setText("Disconnect")
            self.connection_button.setEnabled(True)
        elif self._state == "disconnected":
            self.connection_button.setText("Connect")
            self.connection_button.setEnabled(self.port_combo.currentData() is not None)
        elif self._state == "connecting":
            self.connection_button.setText("Connecting…")
            self.connection_button.setEnabled(False)
        elif self._state == "disconnecting":
            self.connection_button.setText("Disconnecting…")
            self.connection_button.setEnabled(False)
        else:
            self.connection_button.setText("Connect")
            self.connection_button.setEnabled(False)
        opt_in_checked = self.stream_opt_in_checkbox.isChecked()
        self.stream_opt_in_checkbox.setEnabled(
            self._stream_capture_status == "idle"
            and (self._state == "streaming" or opt_in_checked)
        )
        if not self.retry_reading_button.isHidden():
            self.retry_reading_button.setEnabled(self._state == "streaming")


class DropletImagingDialog(QtWidgets.QDialog):
    sessionDeactivated = QtCore.Signal(str)
    PRINT_PROFILE_PRESSURE_TOLERANCE = 0.005
    CALIBRATION_MODE_CONFIRMATION_TIMEOUT_MS = 2_000
    LIVE_PRESSURE_RENDER_INTERVAL_MS = 100
    STATUS_UI_DIAGNOSTIC_SAMPLE_LIMIT = 256
    REFUEL_LEVEL_CHART_WINDOW_SAMPLES = 100
    REFUEL_LEVEL_CHART_FALLBACK_HEIGHT_PX = 100.0
    IMAGER_CLOSE_STOP_TIMEOUT_S = 10.0
    EXPORT_CALIBRATION_RECORDS_TEXT = "Export Calibration Records"
    EXPORT_CALIBRATION_RECORDS_ACTIVE_TEXT = "Exporting..."
    EXPORT_CALIBRATION_RECORDS_DEFAULT_TOOLTIP = (
        "Create a zip of the current experiment's calibration recordings in Downloads."
    )
    EXPORT_CALIBRATION_RECORDS_ACTIVE_TOOLTIP = "Calibration records export is in progress."
    FLASH_SESSION_NOT_ARMED_WARNING = (
        "The flash session did not successfully arm, so the droplet imager cannot capture an image. "
        "Check the logger connection, then close and reopen the droplet imager or reconnect the machine."
    )

    _quick_controls_expanded_default = False
    _printing_controls_expanded_default = True
    _live_pressure_expanded_default = True
    _info_panel_section_default_states = {
        "summary": True,
        "bridge": True,
        "recommendation": False,
        "machine_position": False,
        "status": True,
    }
    _STREAM_CAPTURE_READ_CAMERA_DISARM_STATUSES = {
        "pending_starting_loading_move",
        "moving_to_starting_loading",
        "awaiting_starting_balance_ready",
        "awaiting_starting_balance_mass",
        "awaiting_starting_balance_confirmation",
        "awaiting_starting_camera_return_ready",
        "awaiting_mass",
        "awaiting_mass_entry",
        "awaiting_ending_balance_ready",
        "awaiting_ending_balance_mass",
        "awaiting_ending_balance_confirmation",
    }

    def __init__(
        self,
        main_window,
        model,
        controller,
        service_mode=False,
        initial_tab=None,
        open_refuel_camera_callback=None,
        post_apply_manual_refuel_check_callback=None,
        result_presentation_only=False,
        transient_candidate_id=None,
        simulation_workflow_mode=False,
        synthetic_generation_callback=None,
        synthetic_availability_callback=None,
        synthetic_deferred_refuel_callback=None,
    ):
        dialog_parent = (
            main_window
            if (
                (result_presentation_only or simulation_workflow_mode)
                and isinstance(main_window, QtWidgets.QWidget)
            )
            else None
        )
        super().__init__(dialog_parent)
        print('\n---Created new droplet imaging dialog---\n')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.droplet_camera_model = model.droplet_camera_model
        self.refuel_camera_model = getattr(model, "refuel_camera_model", None)
        self.controller = controller
        self.result_presentation_only = bool(result_presentation_only)
        self.simulation_workflow_mode = bool(simulation_workflow_mode)
        if self.result_presentation_only and self.simulation_workflow_mode:
            raise ValueError(
                "result presentation and full simulation workflow modes are mutually exclusive"
            )
        self.camera_free_mode = bool(
            self.result_presentation_only or self.simulation_workflow_mode
        )
        self.synthetic_generation_callback = (
            synthetic_generation_callback
            if callable(synthetic_generation_callback)
            else None
        )
        self.synthetic_availability_callback = (
            synthetic_availability_callback
            if callable(synthetic_availability_callback)
            else None
        )
        self.synthetic_deferred_refuel_callback = (
            synthetic_deferred_refuel_callback
            if callable(synthetic_deferred_refuel_callback)
            else None
        )
        self.transient_candidate_id = (
            None if transient_candidate_id is None else str(transient_candidate_id)
        )
        if self.camera_free_mode:
            runtime_context = getattr(self.main_window, "runtime_context", None)
            if runtime_context is not SIMULATION_RUNTIME_CONTEXT:
                raise RuntimeError(
                    "Synthetic calibration UI is available only in the canonical simulation runtime."
                )
        if self.simulation_workflow_mode and (
            self.synthetic_generation_callback is None
            or self.synthetic_availability_callback is None
        ):
            raise RuntimeError(
                "Synthetic workflow mode requires generation and availability callbacks."
            )
        self.service_mode = bool(service_mode)
        self.initial_tab = str(initial_tab or "").strip().lower()
        self._session_state = "inactive"
        self._session_mode = "optics" if self.service_mode else "calibration"
        self._session_signal_connections = []
        self.open_refuel_camera_callback = open_refuel_camera_callback if callable(open_refuel_camera_callback) else None
        self.post_apply_manual_refuel_check_callback = (
            post_apply_manual_refuel_check_callback
            if callable(post_apply_manual_refuel_check_callback)
            else None
        )

        # Hardware bounds for pressures (used globally)
        try:
            self.hw_lo, self.hw_hi = self.model.machine_model.get_print_pressure_bounds()
        except Exception:
            self.hw_lo, self.hw_hi = 0.10, 5.00

        self.shortcut_manager = ShortcutManager(self)
        self.manual_flash_shortcut = None
        self._pressure_shortcuts = []
        self._print_profile_apply_pending = False
        self._selected_print_profile_ids_by_mode = {}
        self._displayed_print_profile_mode = None
        self._live_pressure_closing = False
        if not self.camera_free_mode:
            self.setup_shortcuts()

        self.flash_active = False
        self.saving_active = False
        self.analysis_active = False
        self._read_camera_stream_armed = False
        self._read_camera_stream_reconciled = False

        # Timer for periodic image capture
        self.camera_timer = QTimer(self)
        self.camera_timer.timeout.connect(self.capture_image)
        self.capturing = False
        self.refuel_monitor_interval_ms = 1000
        self.refuel_monitor_timer = QTimer(self)
        self.refuel_monitor_timer.setInterval(self.refuel_monitor_interval_ms)
        self.refuel_monitor_timer.timeout.connect(self._capture_refuel_monitor_sample)
        self.refuel_panel_refresh_timer = QTimer(self)
        self.refuel_panel_refresh_timer.setSingleShot(True)
        self.refuel_panel_refresh_timer.timeout.connect(self._run_refuel_level_panel_refresh)
        self.status_ui_refresh_timer = QTimer(self)
        self.status_ui_refresh_timer.setSingleShot(True)
        self.status_ui_refresh_timer.setInterval(0)
        self.status_ui_refresh_timer.timeout.connect(self._run_status_ui_refresh)
        self.manual_focus_refresh_timer = QTimer(self)
        self.manual_focus_refresh_timer.setSingleShot(True)
        self.manual_focus_refresh_timer.setInterval(0)
        self.manual_focus_refresh_timer.timeout.connect(self._run_manual_focus_refresh)
        self.gripper_settle_banner_timer = QTimer(self)
        self.gripper_settle_banner_timer.setInterval(100)
        self.gripper_settle_banner_timer.timeout.connect(
            self._sync_calibration_gripper_status_banner
        )
        self.calibration_mode_confirmation_timer = QTimer(self)
        self.calibration_mode_confirmation_timer.setSingleShot(True)
        self.calibration_mode_confirmation_timer.setInterval(
            self.CALIBRATION_MODE_CONFIRMATION_TIMEOUT_MS
        )
        self.calibration_mode_confirmation_timer.timeout.connect(
            self._on_calibration_mode_confirmation_timeout
        )
        self._calibration_mode_confirmation_generation = 0
        self._pending_calibration_mode_confirmation = None
        self._status_ui_dirty_categories = set()
        self._status_ui_refresh_requests = Counter()
        self._status_ui_refresh_batch_count = 0
        self._status_ui_refresh_coalesced_count = 0
        self._status_ui_refresh_max_pending = 0
        self._status_ui_refresh_scheduled_ns = None
        self._status_ui_refresh_queue_ms = deque(maxlen=self.STATUS_UI_DIAGNOSTIC_SAMPLE_LIMIT)
        self._status_ui_refresh_work_ms = deque(maxlen=self.STATUS_UI_DIAGNOSTIC_SAMPLE_LIMIT)
        self._manual_focus_refresh_request_count = 0
        self._manual_focus_refresh_batch_count = 0
        self._manual_focus_refresh_coalesced_count = 0
        self._manual_focus_refresh_max_pending = 0
        self._machine_state_ui_fingerprint = None
        self._refuel_monitor_camera_started = False
        self._refuel_first_sample_pending = False
        self._last_refuel_panel_auto_refresh_monotonic = None
        self._refuel_panel_rendered_version = None
        self._refuel_panel_pending_version = None
        self._refuel_level_chart_full_scale_px = None
        self._last_refuel_named_calibration_payload = {}

        self._bridge_preview_payload = None
        self._selected_characterization_readiness_cache = None
        self._memory_recommendation_preview = None
        self._memory_recommendation_logged_fingerprint = None
        self._memory_recommendation_refresh_active = False
        self._manual_focus_frame_active_spinbox = None
        self._manual_spinbox_committers = {}
        self._manual_spinbox_focus_targets = {}
        self._manual_spinbox_syncing = set()
        self._manual_spinbox_typed_drafts = {}
        self._managed_manual_spinboxes = []
        self._manual_controls_locked = False
        self._calibration_action_buttons = {}
        self._calibration_action_defaults = {}
        self._startup_focus_initialized = False
        self._stream_capture_last_status = None
        self._stream_capture_mass_dialog = None
        self._stream_capture_dialog_closing = False
        self._imager_close_after_stop_requested = False
        self._imager_close_after_stop_started_monotonic = None
        self._imager_close_retry_count = 0
        self._imager_force_close_requested = False
        self._imager_force_close_prompt_active = False
        self._stream_capture_loading_move_attempted = False
        self._stream_capture_camera_return_attempted = False
        self._stream_capture_starting_loading_move_attempted = False
        self._stream_capture_starting_camera_return_attempted = False
        self._stream_calibration_sequence_gripper_preamble_attempted = False
        self._droplet_calibration_sequence_gripper_preamble_attempted = False
        self._printer_head_recovery_dialog = None
        self._printer_head_cleaning_dialog = None
        self._optics_session_active = False
        self._optics_session_dir = None
        self._optics_rejected_filenames = []
        self._optics_last_analysis = None
        self._capture_request_pending = False
        self._droplet_capture_perf_ui_sequence = 0
        self._droplet_capture_perf_raw_sequence = 0
        self._droplet_capture_perf_last_request_id = None
        self._droplet_capture_perf_event_filter_installed = False
        self._droplet_capture_perf_last_raw_event = None
        self._calibration_record_export_thread = None
        self._calibration_record_export_worker = None
        self._calibration_record_export_in_progress = False
        self._last_panel_widths = None
        if not self.camera_free_mode:
            try:
                self.model.calibration_manager.clear_calibration_memory_ui_recommendation_state()
            except Exception:
                pass

        self.setWindowTitle("Droplet Imaging")
        screen = self.screen() or QApplication.primaryScreen()
        try:
            available_geometry = screen.availableGeometry() if screen is not None else None
        except Exception:
            available_geometry = None
        self._initial_window_size_target = _calibration_dialog_target_size(
            available_geometry
        )
        self.resize(*self._initial_window_size_target)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

        # =========================
        # Main three-column layout
        # =========================
        self.layout = QtWidgets.QHBoxLayout(self)
        self.layout.setContentsMargins(8, 8, 8, 8)
        self.layout.setSpacing(10)
        self.manual_edit_focus_frame = QtWidgets.QFocusFrame(self)
        self.manual_edit_focus_frame.setFocusPolicy(QtCore.Qt.NoFocus)
        self.manual_edit_focus_frame.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.manual_edit_focus_frame.setStyleSheet(
            "QFocusFrame {"
            f" border: 1px solid {self.color_dict.get('light_blue', '#3b82f6')};"
            " border-radius: 2px;"
            " background: transparent;"
            "}"
        )
        self.manual_edit_focus_frame.hide()

        # ---------- RIGHT RESULTS PANEL (fixed width): memory + summary ----------
        self.info_panel = QtWidgets.QWidget()
        info_panel_v = QtWidgets.QVBoxLayout(self.info_panel)
        info_panel_v.setContentsMargins(6, 6, 6, 6)
        info_panel_v.setSpacing(8)
        self.synthetic_calibration_banner = None
        self.synthetic_calibration_mode_label = None
        if self.camera_free_mode:
            self.synthetic_calibration_banner = QtWidgets.QLabel(
                "SYNTHETIC CALIBRATION — NO CAMERA OR PHYSICAL EVIDENCE"
            )
            self.synthetic_calibration_banner.setObjectName("syntheticCalibrationBanner")
            self.synthetic_calibration_banner.setWordWrap(True)
            self.synthetic_calibration_banner.setStyleSheet(
                "font-weight: bold; color: #1f2937; background: #f59e0b; padding: 8px;"
            )
            info_panel_v.addWidget(self.synthetic_calibration_banner)
            self.synthetic_calibration_mode_label = QtWidgets.QLabel()
            self.synthetic_calibration_mode_label.setObjectName(
                "syntheticCalibrationModeLabel"
            )
            self.synthetic_calibration_mode_label.setWordWrap(True)
            self.synthetic_calibration_mode_label.setStyleSheet(
                "font-weight: bold; color: #f59e0b; padding: 2px;"
            )
            info_panel_v.addWidget(self.synthetic_calibration_mode_label)
        self.info_panel_scroll = QtWidgets.QScrollArea()
        self.info_panel_scroll.setWidgetResizable(True)
        self.info_panel_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.info_panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.info_panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.info_panel_scroll.setWidget(self.info_panel)

        # ---------- LEFT CONTROL PANEL (fixed width): workflow tabs + run options ----------
        self.control_panel_scroll = QtWidgets.QScrollArea()
        self.control_panel_scroll.setWidgetResizable(True)
        self.control_panel_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.control_panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.control_panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.control_panel = QtWidgets.QWidget()
        control_panel_v = QtWidgets.QVBoxLayout(self.control_panel)
        control_panel_v.setContentsMargins(6, 6, 6, 6)
        control_panel_v.setSpacing(8)
        self.control_panel_scroll.setWidget(self.control_panel)

        self.reagent_title_widget = QtWidgets.QWidget()
        reagent_title_v = QtWidgets.QVBoxLayout(self.reagent_title_widget)
        reagent_title_v.setContentsMargins(0, 0, 0, 0)
        reagent_title_v.setSpacing(2)
        self.reagent_title_label = QtWidgets.QLabel("No reagent selected")
        self.reagent_title_label.setWordWrap(True)
        self.reagent_title_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.reagent_stock_label = QtWidgets.QLabel("Stock concentration(s): —")
        self.reagent_stock_label.setWordWrap(True)
        self.reagent_stock_label.setStyleSheet(
            f"color: {self.color_dict.get('muted_text', self.color_dict.get('light_gray', '#9ca3af'))};"
            " font-size: 12px;"
            " font-weight: 500;"
        )
        reagent_title_v.addWidget(self.reagent_title_label)
        reagent_title_v.addWidget(self.reagent_stock_label)

        quick_controls_expanded = self._get_saved_acquisition_controls_expanded()
        (
            self.acquisition_controls_section,
            self.acquisition_controls_toggle,
            self.acquisition_controls_content,
            acquisition_grid,
        ) = self._create_collapsible_section(
            "Acquisition Controls",
            expanded=quick_controls_expanded,
        )
        self.acquisition_controls_toggle.toggled.connect(self._set_acquisition_controls_expanded)
        self._set_acquisition_controls_expanded(quick_controls_expanded)

        printing_controls_expanded = self._get_saved_printing_controls_expanded()
        (
            self.printing_controls_section,
            self.printing_controls_toggle,
            self.printing_controls_content,
            printing_grid,
        ) = self._create_collapsible_section(
            "Printing Controls",
            expanded=printing_controls_expanded,
        )
        self.printing_controls_section.setObjectName("printingControlsSection")
        self.printing_controls_toggle.setObjectName("printingControlsToggle")
        self.printing_controls_toggle.toggled.connect(
            self._set_printing_controls_expanded
        )
        self._set_printing_controls_expanded(printing_controls_expanded)

        live_pressure_expanded = self._get_saved_live_pressure_expanded()
        (
            self.live_pressure_section,
            self.live_pressure_toggle,
            self.live_pressure_content,
            live_pressure_grid,
        ) = self._create_collapsible_section(
            "Live Pressure",
            expanded=live_pressure_expanded,
        )
        self.live_pressure_section.setObjectName("livePressureSection")
        self.live_pressure_toggle.setObjectName("livePressureToggle")
        self._build_live_pressure_chart(live_pressure_grid)
        self.live_pressure_toggle.toggled.connect(self._set_live_pressure_expanded)
        self._set_live_pressure_expanded(live_pressure_expanded)

        self.calibration_tabs = QtWidgets.QTabWidget()
        self.droplet_tab = QtWidgets.QWidget()
        self.stream_tab = QtWidgets.QWidget()
        self.debug_tab = QtWidgets.QWidget()
        self.optics_tab = QtWidgets.QWidget()
        for tab_page in (self.droplet_tab, self.stream_tab, self.optics_tab):
            tab_layout = QtWidgets.QVBoxLayout(tab_page)
            tab_layout.setContentsMargins(10, 10, 10, 0)
            tab_layout.setSpacing(8)
        debug_tab_layout = QtWidgets.QVBoxLayout(self.debug_tab)
        debug_tab_layout.setContentsMargins(0, 0, 0, 0)
        debug_tab_layout.setSpacing(0)
        self.calibration_tabs.addTab(self.droplet_tab, "Droplet")
        self.calibration_tabs.addTab(self.stream_tab, "Stream")
        self.calibration_tabs.addTab(self.debug_tab, "Debug / Specialty")
        self.calibration_tabs.addTab(self.optics_tab, "Optics")
        self.calibration_tabs.currentChanged.connect(self._refresh_calibration_tab_lock_state)
        self.calibration_tabs.currentChanged.connect(
            self._refresh_calibration_tabs_compact_height
        )
        self.calibration_tabs.currentChanged.connect(
            self._on_printing_controls_tab_changed
        )
        self.calibration_tabs.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

        # --- Debug tab: Manual Controls ---
        self.manual_group = QtWidgets.QGroupBox("Manual Controls")
        manual_grid = QtWidgets.QGridLayout(self.manual_group)
        manual_grid.setHorizontalSpacing(8)
        manual_grid.setVerticalSpacing(6)
        row = 0

        # Counters
        self.flash_count_label = QtWidgets.QLabel("Flashes: 0")
        self.trigger_count_label = QtWidgets.QLabel("Triggers: 0")
        self.flash_safety_label = QtWidgets.QLabel("Flash session disarmed.")
        self.flash_safety_label.setWordWrap(True)
        manual_grid.addWidget(self.flash_count_label,   row, 0, 1, 2); row += 1
        manual_grid.addWidget(self.trigger_count_label, row, 0, 1, 2); row += 1
        manual_grid.addWidget(self.flash_safety_label, row, 0, 1, 2); row += 1

        # Flash duration
        self.flash_duration_label = QtWidgets.QLabel("Flash Duration (µs):")
        self.flash_duration_spinbox = QtWidgets.QSpinBox()
        self.flash_duration_spinbox.setRange(0, 10000)
        self.flash_duration_spinbox.setSingleStep(1000)
        self.flash_duration_spinbox.setValue(self.droplet_camera_model.flash_duration)
        manual_grid.addWidget(self.flash_duration_label,  row, 0)
        manual_grid.addWidget(self.flash_duration_spinbox,row, 1); row += 1

        # Flash delay
        self.flash_delay_label = QtWidgets.QLabel("Flash Delay (µs):")
        self.flash_delay_spinbox = QtWidgets.QSpinBox()
        self.flash_delay_spinbox.setRange(0, 50000)
        self.flash_delay_spinbox.setSingleStep(100)
        self.flash_delay_spinbox.setValue(self.droplet_camera_model.flash_delay)
        manual_grid.addWidget(self.flash_delay_label,  row, 0)
        manual_grid.addWidget(self.flash_delay_spinbox,row, 1); row += 1

        # Number of droplets (pre-imaging)
        self.num_droplets_label = QtWidgets.QLabel("Number of droplets:")
        self.num_droplets_spinbox = QtWidgets.QSpinBox()
        self.num_droplets_spinbox.setRange(0, 20)
        self.num_droplets_spinbox.setSingleStep(1)
        self.num_droplets_spinbox.setValue(self.droplet_camera_model.num_droplets)
        manual_grid.addWidget(self.num_droplets_label,  row, 0)
        manual_grid.addWidget(self.num_droplets_spinbox,row, 1); row += 1

        # Print pulse width
        self.print_pulse_width_label = QtWidgets.QLabel("Print Pulse Width (µs):")
        self.print_pulse_width_spinbox = QtWidgets.QSpinBox()
        self.print_pulse_width_spinbox.setRange(0, 10000)
        self.print_pulse_width_spinbox.setSingleStep(50)
        self.print_pulse_width_spinbox.setValue(self.model.machine_model.get_print_pulse_width())
        manual_grid.addWidget(self.print_pulse_width_label,  row, 0)
        manual_grid.addWidget(self.print_pulse_width_spinbox,row, 1); row += 1

        # Exposure time
        self.exposure_time_label = QtWidgets.QLabel("Exposure Time (µs):")
        self.exposure_time_spinbox = QtWidgets.QSpinBox()
        self.exposure_time_spinbox.setRange(0, 1_000_000)
        self.exposure_time_spinbox.setSingleStep(2000)
        self.exposure_time_spinbox.setValue(self.droplet_camera_model.exposure_time)
        manual_grid.addWidget(self.exposure_time_label,  row, 0)
        manual_grid.addWidget(self.exposure_time_spinbox,row, 1); row += 1
        self._register_manual_spinbox(self.flash_duration_spinbox, self.set_flash_duration)
        self._register_manual_spinbox(self.flash_delay_spinbox, self.set_flash_delay)
        self._register_manual_spinbox(self.num_droplets_spinbox, self.set_imaging_droplets)
        self._register_manual_spinbox(self.print_pulse_width_spinbox, self.handle_print_pulse_width_change)
        self._register_manual_spinbox(self.exposure_time_spinbox, self.set_exposure_time)

        # Trigger flash
        self.flash_button = QtWidgets.QPushButton("Trigger Flash")
        self.flash_button.clicked.connect(self.toggle_flash)
        manual_grid.addWidget(self.flash_button, row, 0, 1, 2); row += 1

        self.benchmark_profile_button = QtWidgets.QPushButton("Apply Benchmark Capture Profile")
        self.benchmark_profile_button.clicked.connect(self.apply_benchmark_capture_profile)
        manual_grid.addWidget(self.benchmark_profile_button, row, 0, 1, 2); row += 1

        manual_grid.removeWidget(self.flash_delay_label)
        manual_grid.removeWidget(self.flash_delay_spinbox)
        manual_grid.removeWidget(self.print_pulse_width_label)
        manual_grid.removeWidget(self.print_pulse_width_spinbox)
        manual_grid.removeWidget(self.flash_button)

        acquisition_grid.addWidget(self.flash_delay_label, 0, 0)
        acquisition_grid.addWidget(self.flash_delay_spinbox, 0, 1)
        acquisition_grid.addWidget(self.flash_button, 1, 0, 1, 2)

        self.printing_mode_status_label = QtWidgets.QLabel()
        self.printing_mode_status_label.setObjectName("printingModeStatusLabel")
        self.printing_mode_status_label.setWordWrap(True)
        printing_grid.addWidget(self.printing_mode_status_label, 0, 0, 1, 4)

        self.print_profile_label = QtWidgets.QLabel("Print Profile:")
        self.print_profile_combo = QtWidgets.QComboBox()
        self.print_profile_combo.setObjectName("printingProfileCombo")
        self.print_profile_combo.setFocusPolicy(QtCore.Qt.NoFocus)
        self.print_profile_combo.currentIndexChanged.connect(
            self._handle_print_profile_selection_change
        )
        self.print_profile_apply_button = QtWidgets.QPushButton("Apply")
        self.print_profile_apply_button.setObjectName("printingProfileApplyButton")
        self.print_profile_apply_button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.print_profile_apply_button.clicked.connect(self._handle_print_profile_apply)
        printing_grid.addWidget(self.print_profile_label, 1, 0)
        printing_grid.addWidget(self.print_profile_combo, 1, 1, 1, 2)
        printing_grid.addWidget(self.print_profile_apply_button, 1, 3)

        channel_header = QtWidgets.QLabel("Channel")
        current_header = QtWidgets.QLabel("Current")
        target_header = QtWidgets.QLabel("Target")
        for header in (channel_header, current_header, target_header):
            header.setStyleSheet("font-weight: 600;")
        printing_grid.addWidget(channel_header, 2, 0)
        printing_grid.addWidget(current_header, 2, 1)
        printing_grid.addWidget(target_header, 2, 2, 1, 2)

        self.current_print_pressure_value = QtWidgets.QLabel("-- psi")
        self.current_print_pressure_value.setObjectName("currentPrintPressureValue")
        self.target_print_pressure_spinbox = QtWidgets.QDoubleSpinBox()
        self.target_print_pressure_spinbox.setObjectName("targetPrintPressureSpinbox")
        self.target_print_pressure_spinbox.setDecimals(2)
        self.target_print_pressure_spinbox.setSingleStep(0.1)
        self.target_print_pressure_spinbox.setRange(self.hw_lo, self.hw_hi)
        self.target_print_pressure_spinbox.setSuffix(" psi")
        self.target_print_pressure_spinbox.setValue(
            self._printing_machine_value("get_target_print_pressure", self.hw_lo)
        )
        self._register_manual_spinbox(
            self.target_print_pressure_spinbox,
            self.handle_target_print_pressure_change,
        )
        printing_grid.addWidget(QtWidgets.QLabel("Print pressure"), 3, 0)
        printing_grid.addWidget(self.current_print_pressure_value, 3, 1)
        printing_grid.addWidget(self.target_print_pressure_spinbox, 3, 2, 1, 2)

        self.current_refuel_pressure_value = QtWidgets.QLabel("-- psi")
        self.current_refuel_pressure_value.setObjectName("currentRefuelPressureValue")
        self.target_refuel_pressure_spinbox = QtWidgets.QDoubleSpinBox()
        self.target_refuel_pressure_spinbox.setObjectName("targetRefuelPressureSpinbox")
        self.target_refuel_pressure_spinbox.setDecimals(2)
        self.target_refuel_pressure_spinbox.setSingleStep(0.1)
        self.target_refuel_pressure_spinbox.setRange(self.hw_lo, self.hw_hi)
        self.target_refuel_pressure_spinbox.setSuffix(" psi")
        self.target_refuel_pressure_spinbox.setValue(
            self._printing_machine_value("get_target_refuel_pressure", self.hw_lo)
        )
        self._register_manual_spinbox(
            self.target_refuel_pressure_spinbox,
            self.handle_target_refuel_pressure_change,
        )
        printing_grid.addWidget(QtWidgets.QLabel("Refuel pressure"), 4, 0)
        printing_grid.addWidget(self.current_refuel_pressure_value, 4, 1)
        printing_grid.addWidget(self.target_refuel_pressure_spinbox, 4, 2, 1, 2)

        self.print_pulse_width_label.setText("Print pulse width (\u00b5s):")
        self.print_pulse_width_spinbox.setObjectName("printPulseWidthSpinbox")
        printing_grid.addWidget(self.print_pulse_width_label, 5, 0, 1, 2)
        printing_grid.addWidget(self.print_pulse_width_spinbox, 5, 2, 1, 2)

        self.refuel_pulse_width_label = QtWidgets.QLabel("Refuel pulse width (\u00b5s):")
        self.refuel_pulse_width_spinbox = QtWidgets.QSpinBox()
        self.refuel_pulse_width_spinbox.setObjectName("refuelPulseWidthSpinbox")
        self.refuel_pulse_width_spinbox.setRange(0, 10000)
        self.refuel_pulse_width_spinbox.setSingleStep(50)
        self.refuel_pulse_width_spinbox.setValue(
            int(self._printing_machine_value("get_refuel_pulse_width", 0))
        )
        self._register_manual_spinbox(
            self.refuel_pulse_width_spinbox,
            self.handle_refuel_pulse_width_change,
        )
        printing_grid.addWidget(self.refuel_pulse_width_label, 6, 0, 1, 2)
        printing_grid.addWidget(self.refuel_pulse_width_spinbox, 6, 2, 1, 2)

        self._quick_manual_lock_widgets = (
            self.flash_delay_spinbox,
            self.flash_button,
        )
        self._debug_manual_lock_widgets = (
            self.flash_duration_spinbox,
            self.num_droplets_spinbox,
            self.exposure_time_spinbox,
            self.benchmark_profile_button,
        )
        self._manual_lock_widgets = self._quick_manual_lock_widgets + self._debug_manual_lock_widgets
        self._printing_control_edit_widgets = (
            self.target_print_pressure_spinbox,
            self.target_refuel_pressure_spinbox,
            self.print_pulse_width_spinbox,
            self.refuel_pulse_width_spinbox,
            self.print_profile_combo,
        )

        # --- Droplet tab: standard droplet workflow ---
        self.calib_group = QtWidgets.QGroupBox("Droplet Calibration")
        calib_grid = QtWidgets.QGridLayout(self.calib_group)
        calib_grid.setHorizontalSpacing(8)
        calib_grid.setVerticalSpacing(6)
        crow = 0

        self.prime_head_button = QtWidgets.QPushButton("Prime Printer Head")
        self.prime_head_button.clicked.connect(self.toggle_start_head_prime_calibration)
        self._register_calibration_action_button("head_prime", self.prime_head_button)
        calib_grid.addWidget(self.prime_head_button, crow, 0, 1, 2); crow += 1

        self.calibrate_nozzle_button = QtWidgets.QPushButton("Calibrate Nozzle Position")
        self.calibrate_nozzle_button.clicked.connect(self.toggle_start_nozzle_calibration)
        self._register_calibration_action_button("nozzle_position", self.calibrate_nozzle_button)
        calib_grid.addWidget(self.calibrate_nozzle_button, crow, 0, 1, 2); crow += 1

        self.calibrate_focus_button = QtWidgets.QPushButton("Calibrate Nozzle Focus")
        self.calibrate_focus_button.clicked.connect(self.toggle_start_focus_calibration)
        self._register_calibration_action_button("nozzle_focus", self.calibrate_focus_button)
        calib_grid.addWidget(self.calibrate_focus_button, crow, 0, 1, 2); crow += 1

        self.calibrate_emergence_button = QtWidgets.QPushButton("Calibrate Droplet Emergence")
        self.calibrate_emergence_button.clicked.connect(self.toggle_start_emergence_calibration)
        self._register_calibration_action_button("droplet_emergence", self.calibrate_emergence_button)
        calib_grid.addWidget(self.calibrate_emergence_button, crow, 0, 1, 2); crow += 1

        # Starting Pressure (psi)
        self.start_pressure_label = QtWidgets.QLabel("Starting Pressure (psi):")
        self.start_pressure_spin = QtWidgets.QDoubleSpinBox()
        self.start_pressure_spin.setDecimals(2)
        self.start_pressure_spin.setRange(self.hw_lo, self.hw_hi)
        self.start_pressure_spin.setSingleStep(0.01)
        try:
            cur_p = float(self.model.machine_model.get_current_print_pressure())
            cur_p = min(max(cur_p, self.hw_lo), self.hw_hi)
        except Exception:
            cur_p = (self.hw_lo + self.hw_hi) / 2.0
        self.start_pressure_spin.setValue(round(cur_p, 2))
        calib_grid.addWidget(self.start_pressure_label, crow, 0)
        calib_grid.addWidget(self.start_pressure_spin,  crow, 1); crow += 1

        # Number of pressures to test in characterization process
        self.num_pressure_tests_label = QtWidgets.QLabel("Number of pressures to sample")
        self.num_pressure_tests_spin = QtWidgets.QSpinBox()
        self.num_pressure_tests_spin.setRange(2, 20)
        self.num_pressure_tests_spin.setSingleStep(1)
        self.num_pressure_tests_spin.setValue(4)
        calib_grid.addWidget(self.num_pressure_tests_label, crow, 0)
        calib_grid.addWidget(self.num_pressure_tests_spin,  crow, 1); crow += 1

        self.calibrate_pressure_scan_button = QtWidgets.QPushButton("Scan Pressures")
        self.calibrate_pressure_scan_button.clicked.connect(self.toggle_start_pressure_scan_calibration)
        self._register_calibration_action_button("pressure_scan", self.calibrate_pressure_scan_button)
        calib_grid.addWidget(self.calibrate_pressure_scan_button, crow, 0, 1, 2); crow += 1

        self.find_single_pressure_button = QtWidgets.QPushButton("Find Single Pressure")
        self.find_single_pressure_button.clicked.connect(self.toggle_start_single_pressure_scan_calibration)
        self._register_calibration_action_button("single_pressure_scan", self.find_single_pressure_button)
        calib_grid.addWidget(self.find_single_pressure_button, crow, 0, 1, 2); crow += 1

        # self.calibrate_trajectory_button = QtWidgets.QPushButton("Calibrate Droplet Trajectory")
        # self.calibrate_trajectory_button.clicked.connect(self.toggle_start_trajectory_calibration)
        # calib_grid.addWidget(self.calibrate_trajectory_button, crow, 0, 1, 2); crow += 1

        self.scan_trajectory_button = QtWidgets.QPushButton("Scan Trajectory Pressures")
        self.scan_trajectory_button.clicked.connect(self.toggle_start_pressure_trajectory_calibration)
        self._register_calibration_action_button("pressure_trajectory", self.scan_trajectory_button)
        calib_grid.addWidget(self.scan_trajectory_button, crow, 0, 1, 2); crow += 1

        # self.calibrate_droplet_search_button = QtWidgets.QPushButton("Search for Droplets")
        # self.calibrate_droplet_search_button.clicked.connect(self.toggle_start_droplet_search_calibration)
        # calib_grid.addWidget(self.calibrate_droplet_search_button, crow, 0, 1, 2); crow += 1

        self.calibrate_pressure_sweep_button = QtWidgets.QPushButton("Pressure Sweep Characterization")
        self.calibrate_pressure_sweep_button.clicked.connect(self.toggle_start_pressure_sweep_calibration)
        self._register_calibration_action_button(
            "pressure_sweep_characterization",
            self.calibrate_pressure_sweep_button,
        )
        calib_grid.addWidget(self.calibrate_pressure_sweep_button, crow, 0, 1, 2); crow += 1

        self.calibrate_all_pressure_mode_label = QtWidgets.QLabel("Calibrate All pressure step")
        self.calibrate_all_pressure_mode_combo = QtWidgets.QComboBox()
        self.calibrate_all_pressure_mode_combo.setObjectName("calibrateAllPressureModeCombo")
        self.calibrate_all_pressure_mode_combo.addItem("Full Band Scan", "band")
        self.calibrate_all_pressure_mode_combo.addItem(
            "Find Single Pressure",
            "single_candidate",
        )
        calib_grid.addWidget(self.calibrate_all_pressure_mode_label, crow, 0)
        calib_grid.addWidget(self.calibrate_all_pressure_mode_combo, crow, 1); crow += 1

        self.calibrate_all_button = QtWidgets.QPushButton("Calibrate All")
        self.calibrate_all_button.clicked.connect(self.toggle_start_all_calibration)
        self._register_calibration_action_button("calibrate_all", self.calibrate_all_button)
        calib_grid.addWidget(self.calibrate_all_button, crow, 0, 1, 2); crow += 1

        self.calibrate_characterization_button = QtWidgets.QPushButton("Manually Characterize Droplets")
        self.calibrate_characterization_button.clicked.connect(self.toggle_start_characterization_calibration)
        self._register_calibration_action_button(
            "droplet_characterization",
            self.calibrate_characterization_button,
        )
        calib_grid.addWidget(self.calibrate_characterization_button, crow, 0, 1, 2); crow += 1

        # --- Stream tab: standard stream workflow ---
        self.stream_calib_group = QtWidgets.QGroupBox("Stream Calibration")
        stream_calib_grid = QtWidgets.QGridLayout(self.stream_calib_group)
        stream_calib_grid.setHorizontalSpacing(8)
        stream_calib_grid.setVerticalSpacing(6)
        stream_crow = 0

        self.prime_head_stream_button = QtWidgets.QPushButton("Prime Printer Head")
        self.prime_head_stream_button.clicked.connect(self.toggle_start_head_prime_calibration)
        self._register_calibration_action_button("head_prime", self.prime_head_stream_button)
        stream_calib_grid.addWidget(self.prime_head_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        self.calibrate_nozzle_stream_button = QtWidgets.QPushButton("Calibrate Nozzle Position")
        self.calibrate_nozzle_stream_button.clicked.connect(self.toggle_start_nozzle_calibration)
        self._register_calibration_action_button("nozzle_position", self.calibrate_nozzle_stream_button)
        stream_calib_grid.addWidget(self.calibrate_nozzle_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        self.calibrate_focus_stream_button = QtWidgets.QPushButton("Calibrate Nozzle Focus")
        self.calibrate_focus_stream_button.clicked.connect(self.toggle_start_focus_calibration)
        self._register_calibration_action_button("nozzle_focus", self.calibrate_focus_stream_button)
        stream_calib_grid.addWidget(self.calibrate_focus_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        self.calibrate_emergence_stream_button = QtWidgets.QPushButton("Calibrate Droplet Emergence")
        self.calibrate_emergence_stream_button.clicked.connect(self.toggle_start_emergence_calibration)
        self._register_calibration_action_button("droplet_emergence", self.calibrate_emergence_stream_button)
        stream_calib_grid.addWidget(self.calibrate_emergence_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        self.calibrate_online_stream_button = QtWidgets.QPushButton("Calibrate Stream Volume")
        self.calibrate_online_stream_button.clicked.connect(self.toggle_start_online_stream_calibration)
        self._register_calibration_action_button(
            "online_stream_calibration",
            self.calibrate_online_stream_button,
        )
        stream_calib_grid.addWidget(self.calibrate_online_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        self.calibrate_all_stream_button = QtWidgets.QPushButton("Calibrate All")
        self.calibrate_all_stream_button.clicked.connect(self.toggle_start_all_stream_calibration)
        self._register_calibration_action_button(
            "stream_calibrate_all",
            self.calibrate_all_stream_button,
        )
        stream_calib_grid.addWidget(self.calibrate_all_stream_button, stream_crow, 0, 1, 2); stream_crow += 1

        # --- Debug tab: Pulse Width Sweep ---
        self.pw_sweep_group = QtWidgets.QGroupBox("Pulse Width Sweep")
        pw_grid = QtWidgets.QGridLayout(self.pw_sweep_group)
        pw_grid.setHorizontalSpacing(8)
        pw_grid.setVerticalSpacing(6)
        pw_row = 0
        self.pw_start_label = QtWidgets.QLabel("PW Start (µs):")
        self.pw_start_spin  = QtWidgets.QSpinBox()
        self.pw_start_spin.setRange(0, 10000)
        self.pw_start_spin.setSingleStep(50)

        self.pw_end_label = QtWidgets.QLabel("PW End (µs):")
        self.pw_end_spin  = QtWidgets.QSpinBox()
        self.pw_end_spin.setRange(0, 10000)
        self.pw_end_spin.setSingleStep(50)

        self.pw_step_label = QtWidgets.QLabel("PW Step (µs):")
        self.pw_step_spin  = QtWidgets.QSpinBox()
        self.pw_step_spin.setRange(1, 10000)
        self.pw_step_spin.setSingleStep(50)

        self.pw_start_spin.setValue(1300)
        self.pw_end_spin.setValue(1800)
        self.pw_step_spin.setValue(50)

        pw_grid.addWidget(self.pw_start_label, pw_row, 0)
        pw_grid.addWidget(self.pw_start_spin,  pw_row, 1); pw_row += 1
        pw_grid.addWidget(self.pw_end_label,   pw_row, 0)
        pw_grid.addWidget(self.pw_end_spin,    pw_row, 1); pw_row += 1
        pw_grid.addWidget(self.pw_step_label,  pw_row, 0)
        pw_grid.addWidget(self.pw_step_spin,   pw_row, 1); pw_row += 1

        self.calibrate_all_pw_button = QtWidgets.QPushButton("Calibrate All (PW Range)")
        self.calibrate_all_pw_button.clicked.connect(self.toggle_start_pw_sweep)
        self._register_calibration_action_button("pulsewidth_sweep", self.calibrate_all_pw_button)
        pw_grid.addWidget(self.calibrate_all_pw_button, pw_row, 0, 1, 2); pw_row += 1

        self.timecourse_group = QtWidgets.QGroupBox("Droplet Timecourse")
        timecourse_v = QtWidgets.QVBoxLayout(self.timecourse_group)
        timecourse_v.setContentsMargins(8, 8, 8, 8)
        timecourse_v.setSpacing(6)
        self.calibrate_timecourse_button = QtWidgets.QPushButton("Droplet Timecourse Imaging")
        self.calibrate_timecourse_button.clicked.connect(self.toggle_start_timecourse_calibration)
        self._register_calibration_action_button("droplet_timecourse", self.calibrate_timecourse_button)
        timecourse_v.addWidget(self.calibrate_timecourse_button)

        self._calibration_readiness_button_specs = (
            ("pressure_scan", "pressure_scan"),
            ("single_pressure_scan", "single_pressure_scan"),
            ("trajectory_pressure_scan", "pressure_trajectory"),
            ("droplet_characterization", "droplet_characterization"),
            ("pressure_sweep_characterization", "pressure_sweep_characterization"),
            ("online_stream_calibration", "online_stream_calibration"),
        )
        self._last_calibration_readiness = {}

        self.stream_capture_group = QtWidgets.QGroupBox("Stream Gravimetric Capture")
        stream_grid = QtWidgets.QGridLayout(self.stream_capture_group)
        stream_grid.setHorizontalSpacing(8)
        stream_grid.setVerticalSpacing(6)
        srow = 0

        self.stream_capture_status_label = QtWidgets.QLabel("Ready to begin stream gravimetric capture.")
        self.stream_capture_status_label.setWordWrap(True)
        stream_grid.addWidget(self.stream_capture_status_label, srow, 0, 1, 2); srow += 1

        self.stream_capture_summary_label = QtWidgets.QLabel("Run: - | Counts: -")
        self.stream_capture_summary_label.setWordWrap(True)
        stream_grid.addWidget(self.stream_capture_summary_label, srow, 0, 1, 2); srow += 1

        self.stream_capture_starting_mass_label = QtWidgets.QLabel("Starting Mass (mg):")
        self.stream_capture_starting_mass_spin = QtWidgets.QDoubleSpinBox()
        self.stream_capture_starting_mass_spin.setDecimals(4)
        self.stream_capture_starting_mass_spin.setRange(-100000.0, 100000.0)
        self.stream_capture_starting_mass_spin.setSingleStep(0.01)
        self.stream_capture_starting_mass_spin.setValue(0.0)
        stream_grid.addWidget(self.stream_capture_starting_mass_label, srow, 0)
        stream_grid.addWidget(self.stream_capture_starting_mass_spin, srow, 1); srow += 1

        self.stream_capture_rep_label = QtWidgets.QLabel("Rep:")
        self.stream_capture_rep_spin = QtWidgets.QSpinBox()
        self.stream_capture_rep_spin.setRange(1, 999)
        self.stream_capture_rep_spin.setValue(1)
        stream_grid.addWidget(self.stream_capture_rep_label, srow, 0)
        stream_grid.addWidget(self.stream_capture_rep_spin, srow, 1); srow += 1

        self.stream_capture_notes_label = QtWidgets.QLabel("Notes:")
        self.stream_capture_notes_edit = QtWidgets.QPlainTextEdit()
        self.stream_capture_notes_edit.setPlaceholderText("Optional notes for stream_metadata.csv and session provenance.")
        self.stream_capture_notes_edit.setMaximumBlockCount(20)
        self.stream_capture_notes_edit.setMinimumHeight(72)
        stream_grid.addWidget(self.stream_capture_notes_label, srow, 0, QtCore.Qt.AlignTop)
        stream_grid.addWidget(self.stream_capture_notes_edit, srow, 1); srow += 1

        self.stream_capture_online_mode_checkbox = QtWidgets.QCheckBox("Use Online Stream Analysis")
        self.stream_capture_online_mode_checkbox.setChecked(False)
        stream_grid.addWidget(self.stream_capture_online_mode_checkbox, srow, 0, 1, 2); srow += 1

        self.stream_capture_begin_button = QtWidgets.QPushButton("Begin Session")
        self.stream_capture_begin_button.clicked.connect(self.begin_stream_gravimetric_capture)
        self.stream_capture_discard_button = QtWidgets.QPushButton("Discard")
        self.stream_capture_discard_button.clicked.connect(self.discard_stream_gravimetric_capture)
        self.stream_capture_begin_button.setMinimumHeight(32)
        self.stream_capture_discard_button.setMinimumHeight(32)
        stream_grid.addWidget(self.stream_capture_begin_button, srow, 0, 1, 2); srow += 1
        stream_grid.addWidget(self.stream_capture_discard_button, srow, 0, 1, 2); srow += 1

        if bool(getattr(self.controller, "experimental_balance_enabled", False)):
            try:
                preselected_balance_port = self.model.get_default_balance_port()
            except (AttributeError, KeyError, TypeError):
                preselected_balance_port = ""
            self.experimental_balance_group = ExperimentalBalanceConnectionGroup(
                self.controller,
                preselected_port=preselected_balance_port,
            )
            stream_grid.addWidget(
                self.experimental_balance_group,
                srow,
                0,
                1,
                2,
            )
            srow += 1

        self.run_options_group = QtWidgets.QGroupBox("Run Options")
        run_options_v = QtWidgets.QVBoxLayout(self.run_options_group)
        run_options_v.setContentsMargins(8, 8, 8, 8)
        run_options_v.setSpacing(6)

        manager = self.model.calibration_manager
        capture_row = QtWidgets.QHBoxLayout()
        capture_row.addWidget(QtWidgets.QLabel("Capture Retention:"))
        self.capture_retention_combo = QtWidgets.QComboBox()
        self.capture_retention_combo.addItem("Structured only", "structured_only")
        self.capture_retention_combo.addItem("Key evidence", "key_evidence")
        self.capture_retention_combo.addItem("Full", "full")
        self.capture_retention_combo.setToolTip(
            "Structured calibration results are always saved. This controls retained image pixels for future runs."
        )
        policy_getter = getattr(manager, "get_capture_retention_policy", None)
        selected_policy = str(
            policy_getter() if callable(policy_getter) else "full"
        )
        selected_index = self.capture_retention_combo.findData(selected_policy)
        self.capture_retention_combo.setCurrentIndex(max(0, selected_index))
        capture_row.addWidget(self.capture_retention_combo, 1)
        run_options_v.addLayout(capture_row)

        self.export_calibration_records_button = QtWidgets.QPushButton(
            self.EXPORT_CALIBRATION_RECORDS_TEXT
        )
        self.export_calibration_records_button.setToolTip(
            self.EXPORT_CALIBRATION_RECORDS_DEFAULT_TOOLTIP
        )
        run_options_v.addWidget(self.export_calibration_records_button)

        self.enable_calibration_memory_checkbox = QtWidgets.QCheckBox("Enable Calibration Memory")
        self.enable_calibration_memory_checkbox.setToolTip(
            "When disabled, prior lookup and calibration-memory sidecar writes are skipped."
        )
        try:
            memory_enabled = bool(self.model.calibration_manager.get_calibration_memory_enabled())
        except Exception:
            memory_enabled = True
        self.enable_calibration_memory_checkbox.setChecked(memory_enabled)
        run_options_v.addWidget(self.enable_calibration_memory_checkbox)

        self.enable_refuel_level_tracking_checkbox = QtWidgets.QCheckBox("Enable Refuel Level Tracking")
        self.enable_refuel_level_tracking_checkbox.setToolTip(
            "Show and sample refuel level while the droplet imager is open."
        )
        refuel_tracking_enabled = False
        refuel_process_monitoring_enabled = False
        if self.refuel_camera_model is not None:
            try:
                refuel_tracking_enabled = bool(self.refuel_camera_model.is_refuel_tracking_enabled())
            except Exception:
                refuel_tracking_enabled = False
            process_getter = getattr(self.refuel_camera_model, "is_refuel_process_monitoring_enabled", None)
            if callable(process_getter):
                try:
                    refuel_process_monitoring_enabled = bool(process_getter())
                except Exception:
                    refuel_process_monitoring_enabled = False
        else:
            self.enable_refuel_level_tracking_checkbox.setEnabled(False)
        self.enable_refuel_level_tracking_checkbox.setChecked(refuel_tracking_enabled)
        run_options_v.addWidget(self.enable_refuel_level_tracking_checkbox)

        self.enable_refuel_process_monitoring_checkbox = QtWidgets.QCheckBox("Monitor Calibration Processes")
        self.enable_refuel_process_monitoring_checkbox.setToolTip(
            "Record refuel-level markers around calibration lifecycle events. "
            "Requires refuel level tracking."
        )
        self.enable_refuel_process_monitoring_checkbox.setChecked(
            bool(refuel_tracking_enabled and refuel_process_monitoring_enabled)
        )
        self.enable_refuel_process_monitoring_checkbox.setEnabled(
            bool(self.refuel_camera_model is not None and refuel_tracking_enabled)
        )
        run_options_v.addWidget(self.enable_refuel_process_monitoring_checkbox)

        self.printer_head_recovery_button = QtWidgets.QPushButton("Printer Head Recovery")
        self.printer_head_recovery_button.setToolTip("Open pull-back and refill recovery controls.")
        run_options_v.addWidget(self.printer_head_recovery_button)

        self.printer_head_cleaning_button = QtWidgets.QPushButton("Clean Printer Head")
        self.printer_head_cleaning_button.setObjectName("printerHeadCleaningButton")
        self.printer_head_cleaning_button.setToolTip(
            "Move to loading for cleaning, then return to the exact current imager position."
        )
        self.printer_head_cleaning_button.setVisible(not self.result_presentation_only)
        run_options_v.addWidget(self.printer_head_cleaning_button)

        self.droplet_standard_workflow_widget = QtWidgets.QWidget()
        droplet_standard_grid = QtWidgets.QGridLayout(
            self.droplet_standard_workflow_widget
        )
        droplet_standard_grid.setContentsMargins(0, 0, 0, 0)
        droplet_standard_grid.setHorizontalSpacing(8)
        droplet_standard_grid.setVerticalSpacing(6)
        droplet_standard_grid.addWidget(self.prime_head_button, 0, 0, 1, 2)
        droplet_standard_grid.addWidget(self.start_pressure_label, 1, 0)
        droplet_standard_grid.addWidget(self.start_pressure_spin, 1, 1)
        droplet_standard_grid.addWidget(self.num_pressure_tests_label, 2, 0)
        droplet_standard_grid.addWidget(self.num_pressure_tests_spin, 2, 1)
        droplet_standard_grid.addWidget(self.calibrate_all_pressure_mode_label, 3, 0)
        droplet_standard_grid.addWidget(self.calibrate_all_pressure_mode_combo, 3, 1)
        droplet_standard_grid.addWidget(self.calibrate_all_button, 4, 0, 1, 2)

        (
            self.droplet_individual_steps_section,
            self.droplet_individual_steps_toggle,
            self.droplet_individual_steps_content,
            droplet_individual_grid,
        ) = self._create_collapsible_section(
            "Individual Calibration Steps",
            expanded=False,
        )
        self.droplet_individual_steps_toggle.setObjectName(
            "dropletIndividualCalibrationStepsToggle"
        )
        for row, button in enumerate(
            (
                self.calibrate_nozzle_button,
                self.calibrate_focus_button,
                self.calibrate_emergence_button,
                self.calibrate_pressure_scan_button,
                self.find_single_pressure_button,
                self.scan_trajectory_button,
                self.calibrate_pressure_sweep_button,
                self.calibrate_characterization_button,
            )
        ):
            droplet_individual_grid.addWidget(button, row, 0, 1, 2)
        self.droplet_individual_steps_toggle.toggled.connect(
            lambda expanded: self._set_individual_calibration_steps_expanded(
                "droplet",
                expanded,
            )
        )

        self.stream_standard_workflow_widget = QtWidgets.QWidget()
        stream_standard_grid = QtWidgets.QGridLayout(
            self.stream_standard_workflow_widget
        )
        stream_standard_grid.setContentsMargins(0, 0, 0, 0)
        stream_standard_grid.setHorizontalSpacing(8)
        stream_standard_grid.setVerticalSpacing(6)
        stream_standard_grid.addWidget(self.prime_head_stream_button, 0, 0, 1, 2)
        stream_standard_grid.addWidget(
            self.calibrate_all_stream_button,
            1,
            0,
            1,
            2,
        )

        (
            self.stream_individual_steps_section,
            self.stream_individual_steps_toggle,
            self.stream_individual_steps_content,
            stream_individual_grid,
        ) = self._create_collapsible_section(
            "Individual Calibration Steps",
            expanded=False,
        )
        self.stream_individual_steps_toggle.setObjectName(
            "streamIndividualCalibrationStepsToggle"
        )
        for row, button in enumerate(
            (
                self.calibrate_nozzle_stream_button,
                self.calibrate_focus_stream_button,
                self.calibrate_emergence_stream_button,
                self.calibrate_online_stream_button,
            )
        ):
            stream_individual_grid.addWidget(button, row, 0, 1, 2)
        self.stream_individual_steps_toggle.toggled.connect(
            lambda expanded: self._set_individual_calibration_steps_expanded(
                "stream",
                expanded,
            )
        )

        self.debug_scroll = QtWidgets.QScrollArea()
        self.debug_scroll.setWidgetResizable(True)
        self.debug_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.debug_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.debug_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.debug_tab_content = QtWidgets.QWidget()
        debug_content_v = QtWidgets.QVBoxLayout(self.debug_tab_content)
        debug_content_v.setContentsMargins(10, 10, 10, 0)
        debug_content_v.setSpacing(8)
        debug_content_v.addWidget(self.manual_group)
        debug_content_v.addWidget(self.pw_sweep_group)
        debug_content_v.addWidget(self.timecourse_group)
        debug_content_v.addWidget(self.stream_capture_group)
        self.calibration_recorder_debug_group = self._build_calibration_recorder_debug_group()
        debug_content_v.addWidget(self.calibration_recorder_debug_group)
        self.droplet_capture_performance_debug_group = self._build_droplet_capture_performance_debug_group()
        debug_content_v.addWidget(self.droplet_capture_performance_debug_group)
        self.refuel_performance_debug_group = self._build_refuel_performance_debug_group()
        debug_content_v.addWidget(self.refuel_performance_debug_group)
        debug_content_v.addStretch(1)
        self.debug_scroll.setWidget(self.debug_tab_content)

        for button in (self.flash_button, self.benchmark_profile_button):
            button.setMinimumHeight(32)
        for buttons in self._calibration_action_buttons.values():
            for button in buttons:
                button.setMinimumHeight(32)

        self.droplet_tab.layout().addWidget(
            self._create_lightweight_tab_section_header("Standard Workflow")
        )
        self.droplet_tab.layout().addWidget(self.droplet_standard_workflow_widget)
        self.droplet_tab.layout().addWidget(self.droplet_individual_steps_section)
        self.droplet_tab.layout().addStretch(1)
        self.stream_tab.layout().addWidget(
            self._create_lightweight_tab_section_header("Standard Workflow")
        )
        self.stream_tab.layout().addWidget(self.stream_standard_workflow_widget)
        self.stream_tab.layout().addWidget(self.stream_individual_steps_section)
        self.stream_tab.layout().addStretch(1)
        self.debug_tab.layout().addWidget(self.debug_scroll)
        self._build_optics_tab()
        self._refresh_calibration_tabs_compact_height()

        self.refuel_level_group = self._build_refuel_level_panel()
        control_panel_v.addWidget(self.reagent_title_widget)
        control_panel_v.addWidget(self.acquisition_controls_section)
        control_panel_v.addWidget(self.calibration_tabs, 1)
        control_panel_v.addWidget(self.printing_controls_section)
        control_panel_v.addWidget(self.live_pressure_section)
        control_panel_v.addWidget(self.run_options_group)
        control_panel_v.addWidget(self.refuel_level_group)

        self.recommendation_group = QtWidgets.QWidget()
        recommendation_v = QtWidgets.QVBoxLayout(self.recommendation_group)
        recommendation_v.setContentsMargins(8, 8, 8, 8)
        recommendation_v.setSpacing(6)

        self.memory_recommendation_status_label = QtWidgets.QLabel("No calibration-memory recommendation loaded yet.")
        self.memory_recommendation_status_label.setWordWrap(True)
        self.memory_recommendation_seed_label = QtWidgets.QLabel("Seed: -")
        self.memory_recommendation_seed_label.setWordWrap(True)
        self.memory_recommendation_expected_label = QtWidgets.QLabel("Expected: -")
        self.memory_recommendation_expected_label.setWordWrap(True)
        self.memory_recommendation_mode_label = QtWidgets.QLabel("Mode: -")
        self.memory_recommendation_mode_label.setWordWrap(True)

        recommendation_btn_h = QtWidgets.QHBoxLayout()
        self.memory_recommendation_refresh_btn = QtWidgets.QPushButton("Refresh Recommendation")
        self.memory_recommendation_refresh_btn.clicked.connect(self.refresh_calibration_memory_recommendation)
        self.memory_recommendation_apply_btn = QtWidgets.QPushButton("Use Recommended Seed")
        self.memory_recommendation_apply_btn.setEnabled(False)
        self.memory_recommendation_apply_btn.clicked.connect(self.apply_calibration_memory_recommendation)
        self.memory_recommendation_ignore_btn = QtWidgets.QPushButton("Keep Manual Start")
        self.memory_recommendation_ignore_btn.setEnabled(False)
        self.memory_recommendation_ignore_btn.clicked.connect(self.ignore_calibration_memory_recommendation)
        self.memory_recommendation_refresh_btn.setMinimumHeight(32)
        self.memory_recommendation_apply_btn.setMinimumHeight(32)
        self.memory_recommendation_ignore_btn.setMinimumHeight(32)
        recommendation_btn_h.addWidget(self.memory_recommendation_refresh_btn)
        recommendation_btn_h.addWidget(self.memory_recommendation_apply_btn)
        recommendation_btn_h.addWidget(self.memory_recommendation_ignore_btn)

        recommendation_v.addWidget(self.memory_recommendation_status_label)
        recommendation_v.addWidget(self.memory_recommendation_seed_label)
        recommendation_v.addWidget(self.memory_recommendation_expected_label)
        recommendation_v.addWidget(self.memory_recommendation_mode_label)
        recommendation_v.addLayout(recommendation_btn_h)

        # --- Group 3: Characterization Results ---
        self.summary_group = QtWidgets.QWidget()
        self.summary_group.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        summary_v = QtWidgets.QVBoxLayout(self.summary_group)
        summary_v.setContentsMargins(8, 8, 8, 8)
        summary_v.setSpacing(6)

        self._summary_muted_brush = _build_summary_muted_brush(self.color_dict)
        applied_color = QColor(self.color_dict.get("light_blue", "#3b82f6"))
        applied_color.setAlpha(64)
        self._summary_applied_brush = QBrush(applied_color)
        self.summary_toolbar = QtWidgets.QHBoxLayout()
        self.summary_toolbar.setSpacing(8)
        self.summary_result_set_combo = QtWidgets.QComboBox()
        self.summary_result_set_combo.setMinimumWidth(220)
        self.summary_result_set_combo.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Preferred,
        )
        _populate_result_set_selector(
            self.summary_result_set_combo,
            [],
            default_selection="latest",
        )
        self.summary_valid_only_checkbox = QtWidgets.QCheckBox("Valid only")
        self.summary_source_combo = QtWidgets.QComboBox()
        self.summary_source_combo.addItem("All", "all")
        self.summary_source_combo.addItem("Sweep", "sweep")
        self.summary_source_combo.addItem("Search", "search")
        self.summary_source_combo.addItem("Recheck", "recheck")
        self.summary_source_combo.addItem("Stream", "stream")
        self.summary_source_combo.addItem("Synthetic", "synthetic")
        self.summary_history_button = QtWidgets.QPushButton("History...")
        self.summary_history_button.setMinimumHeight(28)
        self.summary_count_label = QtWidgets.QLabel("Showing 0 of 0 results")
        self.summary_count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.summary_toolbar.addWidget(QtWidgets.QLabel("Result set:"))
        self.summary_toolbar.addWidget(self.summary_result_set_combo, 1)
        self.summary_toolbar.addWidget(self.summary_valid_only_checkbox)
        self.summary_toolbar.addWidget(QtWidgets.QLabel("Source:"))
        self.summary_toolbar.addWidget(self.summary_source_combo)
        self.summary_toolbar.addWidget(self.summary_history_button)
        self.summary_toolbar.addStretch(1)

        self.summary_applied_calibration_banner = QtWidgets.QLabel()
        self.summary_applied_calibration_banner.setWordWrap(True)
        self.summary_applied_calibration_banner.setMinimumHeight(28)
        self.summary_applied_calibration_banner.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        summary_v.addWidget(self.summary_applied_calibration_banner)
        # Backward-compatible alias for older tests/helpers; the banner above the
        # table is now the only visible applied-calibration status surface.
        self.bridge_applied_calibration_label = self.summary_applied_calibration_banner

        summary_v.addLayout(self.summary_toolbar)

        self.summary_table_model = CharacterizationSummaryTableModel(
            self,
            include_recorded=True,
            recorded_display_mode="time",
            muted_brush=self._summary_muted_brush,
            applied_brush=self._summary_applied_brush,
        )
        self.summary_table_proxy_model = CharacterizationSummaryProxyModel(self)
        self.summary_table_proxy_model.setSourceModel(self.summary_table_model)
        self.summary_table = QtWidgets.QTableView()
        self.summary_table.setObjectName("characterizationSummaryTable")
        self.summary_table.setModel(self.summary_table_proxy_model)
        _configure_characterization_table_view(self.summary_table, self.summary_table_model)
        self._unused_summary_columns = []
        self.summary_table.setMinimumHeight(280)
        summary_v.addWidget(self.summary_table, 1)
        summary_v.addWidget(self.summary_count_label)

        self.summary_detail_widget = QtWidgets.QWidget()
        detail_v = QtWidgets.QVBoxLayout(self.summary_detail_widget)
        detail_v.setContentsMargins(0, 0, 0, 0)
        detail_v.setSpacing(2)
        self.summary_detail_meta_label = QtWidgets.QLabel("Select a result to see set details.")
        self.summary_detail_meta_label.setWordWrap(True)
        self.summary_detail_status_label = QtWidgets.QLabel("No result selected.")
        self.summary_detail_status_label.setWordWrap(True)
        detail_v.addWidget(self.summary_detail_meta_label)
        detail_v.addWidget(self.summary_detail_status_label)
        summary_v.addWidget(self.summary_detail_widget)
        self._summary_sort_column = None
        self._summary_sort_order = Qt.AscendingOrder

        # Load Selected button
        self.load_selected_button = QtWidgets.QPushButton("Load selected")
        self.load_selected_button.setMinimumHeight(32)
        self.load_selected_button.setEnabled(False)
        self.load_selected_button.setToolTip("Select a row above, then click to apply its PW and pressure.")
        self.load_selected_button.clicked.connect(self.load_selected_summary_row)
        self.load_selected_button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.recheck_selected_button = QtWidgets.QPushButton("Recheck selected")
        self.recheck_selected_button.setMinimumHeight(32)
        self.recheck_selected_button.setEnabled(False)
        self.recheck_selected_button.setToolTip(
            "Select a valid trajectory-aware droplet result, then click to image it again."
        )
        self.recheck_selected_button.clicked.connect(self.recheck_selected_summary_row)
        self.recheck_selected_button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        summary_action_row = QtWidgets.QHBoxLayout()
        summary_action_row.setContentsMargins(0, 0, 0, 0)
        summary_action_row.setSpacing(8)
        summary_action_row.addWidget(self.load_selected_button)
        summary_action_row.addWidget(self.recheck_selected_button)
        summary_v.addLayout(summary_action_row)

        # --- Group 4: Design ↔ Calibration Bridge ---
        self.bridge_group = QtWidgets.QWidget()
        self.bridge_group.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        bridge_v = QtWidgets.QVBoxLayout(self.bridge_group)
        bridge_v.setContentsMargins(8, 8, 8, 8)
        bridge_v.setSpacing(6)

        self.bridge_reagent_label = QtWidgets.QLabel("Reagent: —")
        self.bridge_design_dv_label = QtWidgets.QLabel("Design ejection volume (nL): —")
        self.bridge_design_targets_label = QtWidgets.QLabel("Design targets: —")
        self.bridge_design_stock_label = QtWidgets.QLabel("Stock concentration(s): —")

        preview_h = QtWidgets.QHBoxLayout()
        self.bridge_preview_btn = QtWidgets.QPushButton("Preview from selected result")
        self.bridge_preview_btn.setMinimumHeight(32)
        self.bridge_preview_btn.clicked.connect(self._bridge_preview_from_last_char)
        preview_h.addWidget(self.bridge_preview_btn)

        self.bridge_table = QtWidgets.QTableWidget(0, 7, self.bridge_group)
        self.bridge_table.setHorizontalHeaderLabels([
            "Target", "Achievable", "Error (%)", "Drops", "Δ/drop", "Printed nL (new)", "Δ printed nL"
        ])
        self.bridge_table.horizontalHeader().setStretchLastSection(True)
        self.bridge_table.verticalHeader().setVisible(False)
        self.bridge_table.setWordWrap(False)
        self.bridge_table.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.bridge_table.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.AdjustIgnored)
        self.bridge_table.setFixedHeight(280)
        self.bridge_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.bridge_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.bridge_table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.bridge_table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)

        self.bridge_apply_btn = QtWidgets.QPushButton("Apply new ejection volume to design")
        self.bridge_apply_btn.setObjectName("applyCharacterizationResultButton")
        self.bridge_apply_btn.setMinimumHeight(32)
        self.bridge_apply_btn.setEnabled(False)
        self.bridge_apply_btn.clicked.connect(self._apply_previewed_droplet_volume)
        self.bridge_apply_btn.setToolTip("Update ejection counts and the concentration key using this volume")

        bridge_v.addWidget(self.bridge_design_dv_label)
        bridge_v.addWidget(self.bridge_table, 1)
        self.bridge_status_label = QtWidgets.QLabel("Select a characterization result to preview design impact.")
        self.bridge_status_label.setWordWrap(True)
        self.bridge_status_label.setStyleSheet(
            f"color: {self.color_dict.get('muted_text', self.color_dict.get('light_gray', '#9ca3af'))};"
        )
        bridge_v.addWidget(self.bridge_status_label)
        bridge_v.addWidget(self.bridge_apply_btn)
        self.bridge_recover_btn = QtWidgets.QPushButton("Refresh / recover calibration")
        self.bridge_recover_btn.setObjectName("recoverCalibrationApplicationButton")
        self.bridge_recover_btn.clicked.connect(self._recover_calibration_application)
        bridge_v.addWidget(self.bridge_recover_btn)

        self.diff_widget = QWidget()
        self.diff_layout = QGridLayout(self.diff_widget)
        self.diff_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        motor_label = QLabel('Motor')
        current_label = QLabel('Current')
        target_label = QLabel('Diff')
        motor_label.setAlignment(Qt.AlignCenter)
        current_label.setAlignment(Qt.AlignCenter)
        target_label.setAlignment(Qt.AlignCenter)
        self.diff_layout.addWidget(motor_label, 0, 0)
        self.diff_layout.addWidget(current_label, 0, 1)
        self.diff_layout.addWidget(target_label, 0, 2)

        self.diff_labels = {
            'X': {'current': QLabel('0'), 'diff': QLabel('0')},
            'Y': {'current': QLabel('0'), 'diff': QLabel('0')},
            'Z': {'current': QLabel('0'), 'diff': QLabel('0')},
        }
        r = 1
        for motor, positions in self.diff_labels.items():
            ml = QLabel(motor); ml.setAlignment(Qt.AlignCenter)
            positions['current'].setAlignment(Qt.AlignCenter)
            positions['diff'].setAlignment(Qt.AlignCenter)
            self.diff_layout.addWidget(ml,                 r, 0)
            self.diff_layout.addWidget(positions['current'], r, 1)
            self.diff_layout.addWidget(positions['diff'],   r, 2)
            r += 1

        self.machine_position_group = QtWidgets.QWidget()
        self.machine_position_group.setObjectName("machine_position_group")
        machine_position_v = QtWidgets.QVBoxLayout(self.machine_position_group)
        machine_position_v.setContentsMargins(8, 8, 8, 8)
        machine_position_v.setSpacing(6)
        machine_position_v.addWidget(self.diff_widget)

        # --- Group 5: Calibration Status ---
        self.status_group = QtWidgets.QWidget()
        self.status_group.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        status_v = QtWidgets.QVBoxLayout(self.status_group)
        status_v.setContentsMargins(8, 8, 8, 8)
        status_v.setSpacing(6)

        self.stageLabel = QtWidgets.QLabel("Status: Idle")
        status_v.addWidget(self.stageLabel)

        (
            self.summary_section,
            self.summary_section_toggle,
            self.summary_section_content,
        ) = self._create_info_panel_section("summary", "Characterization Results", self.summary_group)
        (
            self.bridge_section,
            self.bridge_section_toggle,
            self.bridge_section_content,
        ) = self._create_info_panel_section("bridge", "Design ↔ Calibration Bridge", self.bridge_group)
        (
            self.recommendation_section,
            self.recommendation_section_toggle,
            self.recommendation_section_content,
        ) = self._create_info_panel_section(
            "recommendation",
            "Calibration Memory Recommendation",
            self.recommendation_group,
        )
        (
            self.machine_position_section,
            self.machine_position_section_toggle,
            self.machine_position_section_content,
        ) = self._create_info_panel_section(
            "machine_position",
            "Machine Position",
            self.machine_position_group,
        )
        (
            self.status_section,
            self.status_section_toggle,
            self.status_section_content,
        ) = self._create_info_panel_section("status", "Calibration Status", self.status_group)

        self.info_panel_sections = (
            self.summary_section,
            self.bridge_section,
            self.recommendation_section,
            self.machine_position_section,
            self.status_section,
        )
        for section in self.info_panel_sections:
            info_panel_v.addWidget(section)
        info_panel_v.addStretch(1)

        # Keep the side panels stable so buttons and labels remain readable.
        self.info_panel.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)
        self.info_panel_scroll.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        self.control_panel.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.control_panel_scroll.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        self.info_panel.adjustSize()
        self.control_panel.adjustSize()

        # ---------- MIDDLE PANEL (image + online debug plots): expands ----------
        self.analysis_layout = QtWidgets.QVBoxLayout()
        self.analysis_layout.setContentsMargins(0, 0, 0, 0)
        self.analysis_layout.setSpacing(10)

        self.image_label = QLabel("No image captured yet.")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(480, 360)
        self.image_label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.image_label.setStyleSheet("background-color: black; border: 1px solid #444; padding: 8px;")

        self.calibration_gripper_status_banner = QtWidgets.QLabel()
        self.calibration_gripper_status_banner.setObjectName(
            "calibrationGripperStatusBanner"
        )
        self.calibration_gripper_status_banner.setAlignment(Qt.AlignCenter)
        self.calibration_gripper_status_banner.setWordWrap(False)
        self.calibration_gripper_status_banner.setAccessibleName(
            "Calibration gripper status"
        )
        gripper_banner_color = self.color_dict.get("dark_blue", "#063f99")
        self.calibration_gripper_status_banner.setStyleSheet(
            f"background-color: {gripper_banner_color}; color: white; "
            "font-weight: 600; padding: 8px; border-radius: 4px;"
        )
        self.calibration_gripper_status_banner.hide()

        self.analysis_layout.addWidget(self.calibration_gripper_status_banner, 0)

        self._analysis_image_layout_index = self.analysis_layout.count()
        self.analysis_layout.addWidget(self.image_label, 1)

        self.online_stream_plot_container = QtWidgets.QWidget()
        self.online_stream_plot_container.setObjectName("online_stream_plot_container")
        self.online_stream_plot_container.setMinimumHeight(220)
        self.online_stream_plot_container.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.MinimumExpanding,
        )
        plot_container_v = QtWidgets.QVBoxLayout(self.online_stream_plot_container)
        plot_container_v.setContentsMargins(0, 0, 0, 0)
        plot_container_v.setSpacing(6)
        plot_row_widget = QtWidgets.QWidget()
        plot_row = QtWidgets.QHBoxLayout(plot_row_widget)
        plot_row.setContentsMargins(0, 0, 0, 0)
        plot_row.setSpacing(10)

        self._online_stream_flow_chart_bundle = self._create_online_stream_chart_bundle(
            title="Visible Volume vs Time",
            y_title="Visible Volume (nL)",
            use_scatter_data=True,
            reference_color_key="blue",
            reference_fallback="#2d7ff9",
        )
        self.online_stream_flow_chart_view = self._online_stream_flow_chart_bundle["view"]
        self.online_stream_flow_chart_view.setObjectName("online_stream_flow_chart_view")
        plot_row.addWidget(self.online_stream_flow_chart_view, 1)

        self._online_stream_tail_chart_bundle = self._create_online_stream_chart_bundle(
            title="Attached Width vs Time",
            y_title="Attached Width (px)",
        )
        self._online_stream_tail_chart_bundle["reference_series"].setPen(
            self._make_chart_pen("light_gray", "#cfd8dc", width=2, style=Qt.DashLine)
        )
        self.online_stream_tail_chart_view = self._online_stream_tail_chart_bundle["view"]
        self.online_stream_tail_chart_view.setObjectName("online_stream_tail_chart_view")
        plot_row.addWidget(self.online_stream_tail_chart_view, 1)
        plot_container_v.addWidget(plot_row_widget, 1)

        self.online_stream_tail_override_panel = QtWidgets.QWidget()
        self.online_stream_tail_override_panel.setObjectName("online_stream_tail_override_panel")
        tail_override_row = QtWidgets.QHBoxLayout(self.online_stream_tail_override_panel)
        tail_override_row.setContentsMargins(0, 0, 0, 0)
        tail_override_row.setSpacing(6)
        tail_override_row.addWidget(QtWidgets.QLabel("Tail start"))
        self.online_stream_tail_start_spinbox = QtWidgets.QSpinBox()
        self.online_stream_tail_start_spinbox.setObjectName("online_stream_tail_start_spinbox")
        self.online_stream_tail_start_spinbox.setRange(0, 1_000_000)
        self.online_stream_tail_start_spinbox.setSingleStep(25)
        self.online_stream_tail_start_spinbox.setSuffix(" us")
        self.online_stream_tail_start_spinbox.setKeyboardTracking(False)
        tail_override_row.addWidget(self.online_stream_tail_start_spinbox)
        self.online_stream_tail_apply_button = QtWidgets.QPushButton("Apply")
        self.online_stream_tail_apply_button.setObjectName("online_stream_tail_apply_button")
        self.online_stream_tail_apply_button.setEnabled(False)
        tail_override_row.addWidget(self.online_stream_tail_apply_button)
        self.online_stream_tail_reset_button = QtWidgets.QPushButton("Reset")
        self.online_stream_tail_reset_button.setObjectName("online_stream_tail_reset_button")
        self.online_stream_tail_reset_button.setEnabled(False)
        tail_override_row.addWidget(self.online_stream_tail_reset_button)
        tail_override_row.addStretch(1)
        self.online_stream_tail_override_panel.hide()
        plot_container_v.addWidget(self.online_stream_tail_override_panel, 0)

        self.online_stream_plot_container.hide()
        self._online_stream_debug_active = False
        self._last_online_stream_tail_plot = {}
        self._online_stream_tail_committed_start_us = None
        self._online_stream_tail_override_preview_x_us = None
        self._online_stream_tail_override_available = False
        self._online_stream_tail_override_controls_updating = False
        self._analysis_stream_plot_layout_index = self.analysis_layout.count()
        self.analysis_layout.addWidget(self.online_stream_plot_container, 0)

        self._analysis_bottom_spacer_index = self.analysis_layout.count()
        self.analysis_layout.addStretch(1)

        # Add panels to the main layout: left controls, middle image, right results.
        self.analysis_panel = QtWidgets.QWidget()
        self.analysis_panel.setLayout(self.analysis_layout)
        self.analysis_panel.setMinimumWidth(560)
        self.analysis_panel.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.layout.addWidget(self.control_panel_scroll, 0)
        self.layout.setStretchFactor(self.control_panel_scroll, 0)
        self.layout.addWidget(self.analysis_panel, 1)
        self.layout.setStretchFactor(self.analysis_panel, 1)
        self.layout.addWidget(self.info_panel_scroll, 0)
        self.layout.setStretchFactor(self.info_panel_scroll, 0)
        self._set_equal_panel_widths()

        # ---------------- Connections ----------------
        # Widget-local signals are permanent. Signals owned by the manager,
        # cameras, machine, and controller are connected only while this
        # reusable dialog has an active visible session.

        self.start_pressure_spin.valueChanged.connect(self.set_start_pressure)
        self.num_pressure_tests_spin.valueChanged.connect(self.set_num_pressure_tests)
        self.online_stream_tail_start_spinbox.valueChanged.connect(
            self._on_online_stream_tail_override_spin_changed
        )
        self.online_stream_tail_apply_button.clicked.connect(self.apply_online_stream_tail_start_override)
        self.online_stream_tail_reset_button.clicked.connect(self.reset_online_stream_tail_start_override)
        if hasattr(self, "capture_retention_combo"):
            self.capture_retention_combo.currentIndexChanged.connect(
                self.set_capture_retention_policy
            )
        self.export_calibration_records_button.clicked.connect(self.export_calibration_records_to_downloads)
        self.enable_calibration_memory_checkbox.toggled.connect(self.set_calibration_memory_enabled)
        self.enable_refuel_level_tracking_checkbox.toggled.connect(self._set_refuel_tracking_enabled)
        self.enable_refuel_process_monitoring_checkbox.toggled.connect(self._set_refuel_process_monitoring_enabled)
        self.printer_head_recovery_button.clicked.connect(self.open_printer_head_recovery_dialog)
        self.printer_head_cleaning_button.clicked.connect(self.open_printer_head_cleaning_dialog)
        self.summary_result_set_combo.currentIndexChanged.connect(self._refresh_summary_filters)
        self.summary_valid_only_checkbox.toggled.connect(self._refresh_summary_filters)
        self.summary_source_combo.currentIndexChanged.connect(self._refresh_summary_filters)
        self.summary_history_button.clicked.connect(self.open_characterization_history_dialog)
        self.summary_table.doubleClicked.connect(self._handle_summary_double_click)
        self.summary_table.horizontalHeader().sectionClicked.connect(self._handle_summary_header_click)
        self.summary_table.selectionModel().selectionChanged.connect(self._on_summary_selection_changed)

        self._on_printing_controls_tab_changed()

        if self.result_presentation_only:
            self._apply_result_presentation_only_ui()
        elif self.simulation_workflow_mode:
            self._apply_simulation_workflow_ui()

    def session_is_active(self):
        return self._session_state in {"opening", "active", "closing"}

    @staticmethod
    def _runtime_timing_distribution(values):
        ordered = sorted(float(value) for value in values)
        if not ordered:
            return {"count": 0, "median_ms": None, "p95_ms": None, "maximum_ms": None}
        count = len(ordered)
        midpoint = count // 2
        median = (
            ordered[midpoint]
            if count % 2
            else (ordered[midpoint - 1] + ordered[midpoint]) / 2.0
        )
        p95_index = max(0, min(count - 1, int((0.95 * count) + 0.999999) - 1))
        return {
            "count": count,
            "median_ms": median,
            "p95_ms": ordered[p95_index],
            "maximum_ms": ordered[-1],
        }

    def _reset_status_ui_runtime_diagnostics(self):
        self.status_ui_refresh_timer.stop()
        self.manual_focus_refresh_timer.stop()
        self._status_ui_dirty_categories.clear()
        self._status_ui_refresh_requests.clear()
        self._status_ui_refresh_batch_count = 0
        self._status_ui_refresh_coalesced_count = 0
        self._status_ui_refresh_max_pending = 0
        self._status_ui_refresh_scheduled_ns = None
        self._status_ui_refresh_queue_ms.clear()
        self._status_ui_refresh_work_ms.clear()
        self._manual_focus_refresh_request_count = 0
        self._manual_focus_refresh_batch_count = 0
        self._manual_focus_refresh_coalesced_count = 0
        self._manual_focus_refresh_max_pending = 0
        self._machine_state_ui_fingerprint = None

    def _schedule_status_ui_refresh(self, category):
        if self._session_state not in {"opening", "active"}:
            return False
        category = str(category or "")
        if category not in {"pressure", "printing", "flash", "control_lock"}:
            raise ValueError(f"Unknown status UI refresh category: {category}")
        self._status_ui_refresh_requests[category] += 1
        self._status_ui_dirty_categories.add(category)
        if self.status_ui_refresh_timer.isActive():
            self._status_ui_refresh_coalesced_count += 1
            return False
        self._status_ui_refresh_scheduled_ns = time.monotonic_ns()
        self._status_ui_refresh_max_pending = max(self._status_ui_refresh_max_pending, 1)
        self.status_ui_refresh_timer.start()
        return True

    def _schedule_pressure_ui_refresh(self, *_args):
        return self._schedule_status_ui_refresh("pressure")

    def _schedule_printing_ui_refresh(self, *_args):
        return self._schedule_status_ui_refresh("printing")

    def _schedule_flash_ui_refresh(self, *_args):
        return self._schedule_status_ui_refresh("flash")

    def _machine_state_ui_fingerprint_value(self):
        machine = getattr(self.model, "machine_model", None)
        connected_getter = getattr(machine, "is_connected", None)
        try:
            connected = (
                bool(connected_getter())
                if callable(connected_getter)
                else bool(getattr(machine, "machine_connected", False))
            )
        except Exception:
            connected = False
        return (
            connected,
            bool(DropletImagingDialog._is_calibration_busy(self)),
            bool(self._is_flash_fault_latched()),
            bool(self._capture_pending_for_ui()),
            bool(self._imager_dirty_shutdown_active()),
        )

    def _schedule_machine_state_ui_refresh(self, *_args):
        if (
            self._pending_calibration_mode_confirmation is not None
            and not self._machine_is_connected_for_printing_controls()
        ):
            self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        fingerprint = self._machine_state_ui_fingerprint_value()
        if fingerprint == self._machine_state_ui_fingerprint:
            return False
        self._machine_state_ui_fingerprint = fingerprint
        return self._schedule_status_ui_refresh("control_lock")

    def _run_status_ui_refresh(self):
        categories = set(self._status_ui_dirty_categories)
        self._status_ui_dirty_categories.clear()
        scheduled_ns = self._status_ui_refresh_scheduled_ns
        self._status_ui_refresh_scheduled_ns = None
        if not categories or self._session_state not in {"opening", "active"}:
            return
        started_ns = time.monotonic_ns()
        if scheduled_ns is not None:
            self._status_ui_refresh_queue_ms.append(
                max(0.0, (started_ns - scheduled_ns) / 1_000_000.0)
            )
        self._status_ui_refresh_batch_count += 1
        if "printing" in categories:
            self._sync_printing_controls_from_model()
            if self._pending_calibration_mode_confirmation is not None:
                self._try_finish_calibration_mode_setting_confirmation()
        elif "pressure" in categories:
            self._refresh_current_pressure_values()
            self._request_live_pressure_render()
        if "flash" in categories:
            self.update_flash_info()
        if "control_lock" in categories:
            self._refresh_manual_control_lock_state()
            self._refresh_result_actions_for_context_change()
        self._status_ui_refresh_work_ms.append(
            max(0.0, (time.monotonic_ns() - started_ns) / 1_000_000.0)
        )

    def _schedule_manual_focus_refresh(self):
        self._manual_focus_refresh_request_count += 1
        if self.manual_focus_refresh_timer.isActive():
            self._manual_focus_refresh_coalesced_count += 1
            return False
        self._manual_focus_refresh_max_pending = max(
            self._manual_focus_refresh_max_pending,
            1,
        )
        self.manual_focus_refresh_timer.start()
        return True

    def _run_manual_focus_refresh(self):
        if self._session_state not in {"opening", "active"}:
            return
        self._manual_focus_refresh_batch_count += 1
        self._refresh_manual_spinbox_focus_frame()

    def get_status_ui_refresh_diagnostics(self):
        return {
            "requests_by_category": dict(self._status_ui_refresh_requests),
            "request_count": int(sum(self._status_ui_refresh_requests.values())),
            "batch_count": int(self._status_ui_refresh_batch_count),
            "coalesced_request_count": int(self._status_ui_refresh_coalesced_count),
            "pending_count": int(self.status_ui_refresh_timer.isActive()),
            "max_pending_count": int(self._status_ui_refresh_max_pending),
            "dirty_categories": sorted(self._status_ui_dirty_categories),
            "queue_delay_ms": self._runtime_timing_distribution(
                self._status_ui_refresh_queue_ms
            ),
            "work_duration_ms": self._runtime_timing_distribution(
                self._status_ui_refresh_work_ms
            ),
            "manual_focus": {
                "request_count": int(self._manual_focus_refresh_request_count),
                "batch_count": int(self._manual_focus_refresh_batch_count),
                "coalesced_request_count": int(self._manual_focus_refresh_coalesced_count),
                "pending_count": int(self.manual_focus_refresh_timer.isActive()),
                "max_pending_count": int(self._manual_focus_refresh_max_pending),
            },
        }

    def _connect_session_signal(self, signal, slot, connection_type=None):
        if signal is None:
            return
        try:
            if connection_type is None:
                signal.connect(slot)
            else:
                signal.connect(slot, connection_type)
        except TypeError:
            signal.connect(slot)
        self._session_signal_connections.append((signal, slot))

    def _refresh_result_actions_for_context_change(self, *_args):
        if getattr(self, "_session_state", None) not in {"opening", "active"}:
            return
        self._invalidate_selected_characterization_readiness_cache()
        if hasattr(self, "summary_table_model"):
            self._sync_applied_summary_row_highlight()
        if hasattr(self, "load_selected_button"):
            self._update_load_button_state()
        if hasattr(self, "bridge_table"):
            self._refresh_bridge_preview_for_current_state()

    def _on_gripper_calibration_context_changed(self, *_args):
        self._invalidate_selected_characterization_readiness_cache()
        if hasattr(self, "bridge_table"):
            self._bridge_refresh_design_labels()
        self._refresh_result_actions_for_context_change()

    def _on_machine_workflow_interrupted_for_results(self, *_args):
        self._machine_state_ui_fingerprint = None
        self._schedule_machine_state_ui_refresh()
        self._refresh_result_actions_for_context_change()

    def _connect_external_session_signals(self):
        if self._session_signal_connections:
            return
        camera = self.model.droplet_camera_model
        manager = self.model.calibration_manager
        if hasattr(manager, "historyReady"):
            self._connect_session_signal(manager.historyReady, self._on_history_ready)
        machine = getattr(self.model, "machine_model", None)
        rack = getattr(self.model, "rack_model", None)

        self._connect_session_signal(camera.droplet_image_updated, self.update_image)
        self._connect_session_signal(
            camera.droplet_image_updated,
            self._on_droplet_capture_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._connect_session_signal(camera.flash_signal, self._schedule_flash_ui_refresh)
        self._connect_session_signal(manager.analyzedImageUpdated, self.display_analyzed_image)
        self._connect_session_signal(
            getattr(manager, "onlineStreamDebugUpdated", None),
            self.on_online_stream_debug_updated,
        )
        if self.refuel_camera_model is not None:
            self._connect_session_signal(
                getattr(self.refuel_camera_model, "update_level_ui_signal", None),
                self._schedule_refuel_level_panel_refresh,
            )

        pressure_signal = getattr(machine, "pressure_updated", None)
        self._connect_session_signal(pressure_signal, self._schedule_pressure_ui_refresh)
        self._connect_session_signal(
            getattr(machine, "printing_parameters_updated", None),
            self._schedule_printing_ui_refresh,
        )
        self._connect_session_signal(
            getattr(machine, "machine_state_updated", None),
            self._schedule_machine_state_ui_refresh,
        )
        self._connect_session_signal(
            getattr(self.controller, "transport_fault_ui_signal", None),
            self._handle_printing_controls_transport_fault,
        )
        self._connect_session_signal(
            getattr(self.controller, "error_occurred_signal", None),
            self._handle_printer_head_cleaning_controller_error,
        )
        self._connect_session_signal(
            getattr(rack, "gripper_updated", None),
            self._on_gripper_calibration_context_changed,
        )
        self._connect_session_signal(
            getattr(self.controller, "machine_workflow_interrupted_signal", None),
            self._on_machine_workflow_interrupted_for_results,
        )

        for signal, slot in (
            (manager.calibrationStageChanged, self.update_stage_and_log),
            (manager.calibrationCompleted, self.on_calibration_completed),
            (manager.calibrationCompleted, self._retry_imager_close_after_stop),
            (manager.calibrationQueueCompleted, self.on_calibration_queue_completed),
            (manager.calibrationQueueCompleted, self._retry_imager_close_after_stop),
            (manager.calibrationError, self.on_calibration_error),
            (manager.calibrationError, self._retry_imager_close_after_stop),
            (manager.calibrationStageChanged, self._on_refuel_calibration_stage_changed),
            (manager.calibrationCompleted, self._on_refuel_calibration_completed),
            (manager.calibrationQueueCompleted, self._on_refuel_calibration_queue_completed),
            (manager.calibrationError, self._on_refuel_calibration_error),
            (getattr(manager, "captureFailed", None), self._on_droplet_capture_failed),
            (getattr(manager, "captureFailed", None), self._retry_imager_close_after_stop),
            (manager.position_diff_dict_signal, self.update_position_diffs),
            (manager.characterizationSummaryUpdated, self.populate_summary_table),
            (manager.calibrationStageChanged, self._refresh_manual_control_lock_state),
            (manager.calibrationCompleted, self._refresh_manual_control_lock_state),
            (manager.calibrationQueueCompleted, self._refresh_manual_control_lock_state),
            (manager.calibrationError, self._refresh_manual_control_lock_state),
            (manager.calibrationCompleted, self._refresh_result_actions_for_context_change),
            (manager.calibrationQueueCompleted, self._refresh_result_actions_for_context_change),
            (manager.calibrationError, self._refresh_result_actions_for_context_change),
            (manager.readinessChanged, self.on_readiness_changed),
        ):
            self._connect_session_signal(signal, slot)

        stream_capture = getattr(manager, "streamCaptureStateChanged", None)
        for slot in (
            self._sync_stream_capture_panel_state,
            self._refresh_manual_control_lock_state,
            self._ensure_stream_capture_followup_state,
            self._on_refuel_stream_capture_state_changed,
        ):
            self._connect_session_signal(stream_capture, slot)
        stream_sequence = getattr(manager, "streamCalibrationSequenceStateChanged", None)
        for slot in (
            self._refresh_manual_control_lock_state,
            self._sync_calibration_gripper_status_banner,
            self._ensure_stream_calibration_sequence_followup_state,
            self._on_refuel_stream_sequence_state_changed,
        ):
            self._connect_session_signal(stream_sequence, slot)
        droplet_sequence = getattr(manager, "dropletCalibrationSequenceStateChanged", None)
        for slot in (
            self._refresh_manual_control_lock_state,
            self._sync_calibration_gripper_status_banner,
            self._ensure_droplet_calibration_sequence_followup_state,
            self._on_refuel_droplet_sequence_state_changed,
        ):
            self._connect_session_signal(droplet_sequence, slot)

    def _disconnect_external_session_signals(self):
        connections = list(reversed(self._session_signal_connections))
        self._session_signal_connections = []
        for signal, slot in connections:
            try:
                signal.disconnect(slot)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass

    def activate_session(self, mode="calibration"):
        """Activate hardware and external callbacks for one visible session."""
        if self._session_state == "shutdown":
            raise RuntimeError("The calibration dialog has been shut down.")
        normalized_mode = str(mode or "calibration").strip().lower()
        if normalized_mode not in {"calibration", "optics"}:
            raise ValueError("mode must be 'calibration' or 'optics'")
        if self.session_is_active():
            self.show()
            self.raise_()
            self.activateWindow()
            return False

        self._session_state = "opening"
        self._invalidate_selected_characterization_readiness_cache()
        self._reset_status_ui_runtime_diagnostics()
        self._session_mode = normalized_mode
        self.service_mode = normalized_mode == "optics"
        self.initial_tab = "optics" if self.service_mode else ""
        self._live_pressure_closing = False
        self._stream_capture_dialog_closing = False
        self._imager_force_close_requested = False
        self._reset_imager_deferred_close_state()
        self._connect_external_session_signals()
        try:
            if not self.camera_free_mode:
                try:
                    self.model.calibration_manager.clear_calibration_memory_ui_recommendation_state()
                except Exception:
                    pass
                self.start_droplet_camera()
                self._session_camera_started = True
                self._arm_read_camera_stream_on_open()
                self.set_exposure_time(self.droplet_camera_model.exposure_time)
                self.set_flash_delay(self.droplet_camera_model.flash_delay)
                self.set_flash_duration(self.droplet_camera_model.flash_duration)
                self.set_imaging_droplets(self.droplet_camera_model.num_droplets)
                self.set_start_pressure(self.start_pressure_spin.value())
                self.set_num_pressure_tests(self.num_pressure_tests_spin.value())
                if self.service_mode:
                    self.calibration_tabs.setCurrentWidget(self.optics_tab)
                else:
                    self._apply_default_calibration_tab_from_printing_mode()
                self._install_droplet_capture_raw_attempt_filter()
                self._refresh_manual_control_lock_state()
                self._refresh_optics_controls()
                if callable(getattr(self.droplet_camera_model, "get_num_flashes", None)):
                    self.update_flash_info()
                else:
                    self._apply_flash_safety_ui_state()
                self._sync_stream_capture_panel_state()
                self._schedule_refuel_level_panel_refresh(force=True)
                if self._is_refuel_tracking_enabled():
                    self._start_refuel_monitor()
            self._sync_printing_controls_from_model(force=True)
            self._sync_calibration_gripper_status_banner()
            self.populate_summary_table()
            self.model.calibration_manager._emit_readiness()
            if not self.camera_free_mode:
                QTimer.singleShot(0, self._ensure_stream_capture_followup_state)
                QTimer.singleShot(0, self._ensure_stream_calibration_sequence_followup_state)
                QTimer.singleShot(0, self._ensure_droplet_calibration_sequence_followup_state)
        except Exception:
            self.deactivate_session(reason="activation_error")
            raise
        self._session_state = "active"
        return True

    def deactivate_session(self, reason="closed"):
        """Release all run/session resources while retaining the dialog widgets."""
        if self._session_state in {"inactive", "shutdown"}:
            return False
        force_close = str(reason or "").strip().lower() == "force_close"
        self._session_state = "closing"
        self._close_recovery_for_parent()
        self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        self._stream_capture_dialog_closing = True
        child = getattr(self, "_printer_head_cleaning_dialog", None)
        if child is not None:
            try:
                closer = getattr(child, "close_for_parent", None)
                closer() if callable(closer) else child.close()
            except Exception:
                pass
            self._printer_head_cleaning_dialog = None
        if getattr(self, "_optics_session_active", False) and not force_close:
            try:
                self.model.droplet_camera_model.stop_saving()
            except Exception:
                pass
            self._optics_session_active = False
        elif self.saving_active and not force_close:
            try:
                self.model.droplet_camera_model.stop_saving()
            except Exception:
                pass
        self._optics_session_active = False
        self.saving_active = False
        save_button = getattr(self, "save_button", None)
        if save_button is not None:
            save_button.setText("Save Images")
        if self.analysis_active and not force_close:
            try:
                self.model.droplet_camera_model.stop_analyzing()
            except Exception:
                pass
        self.analysis_active = False
        analyze_button = getattr(self, "analyze_button", None)
        if analyze_button is not None:
            analyze_button.setText("Analyze Images")
        try:
            self._close_stream_capture_mass_dialog()
        except Exception:
            pass
        try:
            self._reset_online_stream_debug_view(hide=True)
        except Exception:
            pass
        for timer_name in (
            "camera_timer",
            "refuel_monitor_timer",
            "refuel_panel_refresh_timer",
            "status_ui_refresh_timer",
            "manual_focus_refresh_timer",
            "gripper_settle_banner_timer",
            "calibration_mode_confirmation_timer",
        ):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        self._hide_calibration_gripper_status_banner()
        if not self.camera_free_mode and not force_close:
            try:
                self._auto_export_refuel_performance_snapshot_on_close()
            except Exception:
                pass
            try:
                self._stop_refuel_monitor("Monitoring disabled")
            except Exception:
                pass
            try:
                self.controller.set_droplet_capture_profile("default")
                self.controller.set_command_dispatch_interval(90)
            except Exception:
                pass
            if bool(getattr(self, "_session_camera_started", False)):
                try:
                    self.stop_droplet_camera()
                except Exception:
                    pass
            self._session_camera_started = False
            try:
                self._set_stream_capture_read_camera_enabled(False)
            except Exception:
                self._read_camera_stream_armed = False
                self._read_camera_stream_reconciled = False
            try:
                self._remove_droplet_capture_raw_attempt_filter()
            except Exception:
                pass
        elif force_close:
            try:
                self._remove_droplet_capture_raw_attempt_filter()
            except Exception:
                pass
        try:
            self._stop_live_pressure_rendering()
        except Exception:
            pass
        self._status_ui_dirty_categories.clear()
        self._status_ui_refresh_scheduled_ns = None
        self._machine_state_ui_fingerprint = None
        self._manual_focus_frame_active_spinbox = None
        if hasattr(self, "manual_edit_focus_frame"):
            self.manual_edit_focus_frame.hide()
        self._disconnect_external_session_signals()
        self._invalidate_selected_characterization_readiness_cache()
        self._capture_request_pending = False
        self.capturing = False
        repeat_button = getattr(self, "repeat_capture_button", None)
        if repeat_button is not None:
            repeat_button.setText("Start Repeated Capture")
        self._session_state = "inactive"
        self.hide()
        self.sessionDeactivated.emit(str(reason or "closed"))
        return True

    def shutdown(self):
        """Permanently tear down the reusable dialog at application shutdown."""
        if self._session_state == "shutdown":
            return False
        if self._session_state != "inactive":
            self.deactivate_session(reason="shutdown")
        self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        self._disconnect_external_session_signals()
        self._invalidate_selected_characterization_readiness_cache()
        self._session_state = "shutdown"
        self.hide()
        return True

    def _apply_result_presentation_only_ui(self):
        manager = getattr(self.model, "calibration_manager", None)
        stored = getattr(manager, "_transient_characterization_candidate", None)
        candidate = stored.get("candidate") if isinstance(stored, dict) else None
        requested_mode = str(
            getattr(candidate, "requested_printing_mode", None)
            or getattr(candidate, "printing_mode", "droplet")
        ).strip().lower()
        applied_mode = str(
            getattr(candidate, "printing_mode", requested_mode)
        ).strip().lower()
        requested_label = self._printing_mode_label(requested_mode)
        applied_label = self._printing_mode_label(applied_mode)
        mode_text = (
            f"{requested_label} → {applied_label}"
            if requested_mode != applied_mode
            else applied_label
        )
        self.setWindowTitle(
            f"Synthetic {applied_label} Calibration Result — No Hardware"
        )
        if self.synthetic_calibration_mode_label is not None:
            self.synthetic_calibration_mode_label.setText(
                f"Synthetic mode: {mode_text}. No physical stream or droplet evidence was captured."
            )
        self.resize(760, 900)
        self.live_pressure_section.hide()
        self.control_panel_scroll.hide()
        self.analysis_panel.hide()
        self.info_panel_scroll.setMinimumWidth(700)
        self._select_summary_result_set("latest")
        self.summary_valid_only_checkbox.setChecked(True)
        synthetic_index = self.summary_source_combo.findData("synthetic")
        if synthetic_index >= 0:
            self.summary_source_combo.setCurrentIndex(synthetic_index)
        self.populate_summary_table()

    def _apply_simulation_workflow_ui(self):
        """Keep the real result/Apply layout while making physical controls inert."""

        self.setWindowTitle("Synthetic Calibration Workflow — No Hardware")
        if self.synthetic_calibration_mode_label is not None:
            self.synthetic_calibration_mode_label.setText(
                "Use the Droplet or Stream tab and its Calibrate All button. "
                "The result is deterministic and contains no physical evidence."
            )
        self.image_label.clear()
        self.image_label.setText(
            "CAMERA DISABLED IN SIMULATION\n\nNo image or physical evidence is available."
        )
        self.image_label.setObjectName("syntheticCalibrationCameraPlaceholder")
        self.image_label.setStyleSheet(
            "background-color: #111827; color: #f59e0b; border: 1px solid #f59e0b; "
            "padding: 16px; font-weight: bold;"
        )
        self.online_stream_plot_container.hide()
        self.acquisition_controls_section.setEnabled(False)
        tabs = self.calibration_tabs
        tabs.setTabEnabled(tabs.indexOf(self.droplet_tab), True)
        tabs.setTabEnabled(tabs.indexOf(self.stream_tab), True)
        tabs.setTabEnabled(tabs.indexOf(self.debug_tab), False)
        tabs.setTabEnabled(tabs.indexOf(self.optics_tab), False)

        allowed = {self.calibrate_all_button, self.calibrate_all_stream_button}
        guarded_types = (
            QtWidgets.QAbstractButton,
            QtWidgets.QAbstractSpinBox,
            QtWidgets.QComboBox,
            QtWidgets.QLineEdit,
        )
        for tab in (self.droplet_tab, self.stream_tab):
            for widget in tab.findChildren(QtWidgets.QWidget):
                if isinstance(widget, guarded_types) and widget not in allowed:
                    widget.setEnabled(False)
                    widget.setToolTip(
                        "Physical calibration control disabled in simulation."
                    )
        self._apply_default_calibration_tab_from_printing_mode()
        self._refresh_synthetic_workflow_controls()

    def _synthetic_profile_for_target_mode(self, target_mode):
        current_mode = self._resolve_active_printer_head_printing_mode()
        target_mode = self._normalize_printing_mode(target_mode)
        mapping = {
            ("droplet", "droplet"): "nominal_droplet",
            ("droplet", "stream"): "droplet_to_stream",
            ("stream", "stream"): "nominal_stream",
            ("stream", "droplet"): "stream_to_droplet",
        }
        return mapping[(current_mode, target_mode)]

    def _refresh_synthetic_workflow_controls(self):
        if not bool(getattr(self, "simulation_workflow_mode", False)):
            return
        readiness_by_target = {}
        for target_mode, button in (
            ("droplet", self.calibrate_all_button),
            ("stream", self.calibrate_all_stream_button),
        ):
            profile_id = self._synthetic_profile_for_target_mode(target_mode)
            try:
                readiness = self.synthetic_availability_callback(profile_id)
            except Exception as exc:
                readiness = {"ok": False, "message": str(exc)}
            readiness_by_target[target_mode] = readiness or {}
            button.setEnabled(
                not bool(getattr(self, "_synthetic_settings_correction_pending", False))
                and bool(
                    (readiness or {}).get("ok")
                    or (readiness or {}).get("correctable")
                )
            )
            button.setToolTip(
                str((readiness or {}).get("message") or "Synthetic calibration is unavailable.")
            )
            button.setProperty("synthetic_profile_id", profile_id)
        active_target = (
            "stream"
            if self.calibration_tabs.currentWidget() is self.stream_tab
            else "droplet"
        )
        active_readiness = readiness_by_target.get(active_target, {})
        if self.synthetic_calibration_mode_label is not None:
            current_mode = self._resolve_active_printer_head_printing_mode()
            transition = (
                f"{current_mode.title()} \u2192 {active_target.title()}"
                if current_mode != active_target
                else active_target.title()
            )
            self.synthetic_calibration_mode_label.setText(
                f"{transition}: "
                f"{str(active_readiness.get('message') or 'Synthetic calibration is unavailable.')}"
            )
            color = (
                "#f59e0b"
                if active_readiness.get("ok") or active_readiness.get("correctable")
                else "#ef4444"
            )
            self.synthetic_calibration_mode_label.setStyleSheet(
                f"font-weight: bold; color: {color}; padding: 2px;"
            )

    def _execute_synthetic_generation(self, profile_id):
        profile_id = str(profile_id or "").strip()
        try:
            result = self.synthetic_generation_callback(profile_id)
        except Exception as exc:
            result = {"ok": False, "message": f"Generation failed: {exc}"}
        if not bool((result or {}).get("ok")):
            QtWidgets.QMessageBox.warning(
                self,
                "Synthetic Calibration Not Generated",
                str((result or {}).get("message") or "Synthetic generation failed."),
            )
            self._refresh_synthetic_workflow_controls()
            return False
        self._select_summary_result_set("latest")
        self.summary_valid_only_checkbox.setChecked(True)
        synthetic_index = self.summary_source_combo.findData("synthetic")
        if synthetic_index >= 0:
            self.summary_source_combo.setCurrentIndex(synthetic_index)
        self.populate_summary_table()
        self.update_stage_and_log(
            f"Synthetic result {str(result.get('result_fingerprint') or '')[:12]} is ready. "
            "Select the row, review the preview, and Apply.",
            "orange",
        )
        self._refresh_synthetic_workflow_controls()
        QTimer.singleShot(0, self._restore_camera_free_window_activation)
        return True

    def _finish_synthetic_settings_correction(self, profile_id, *, applied_profile=None):
        self._synthetic_settings_correction_pending = False
        if not self.isVisible():
            return False
        if isinstance(applied_profile, dict):
            self._sync_pressure_scan_start_pressure_from_profile(applied_profile)
        self._refresh_print_pulse_width_control()
        self._refresh_synthetic_workflow_controls()
        return self._execute_synthetic_generation(profile_id)

    def _apply_synthetic_profile_then_generate(self, profile_id, profile):
        if not isinstance(profile, dict):
            self._show_calibration_mode_preflight_error(
                {"message": "No compatible print profile was selected."}
            )
            return False
        applier = getattr(self.controller, "apply_print_profile", None)
        if not callable(applier):
            self._show_calibration_mode_preflight_error(
                {"message": "Print profiles cannot be applied by this controller."}
            )
            return False
        self._synthetic_settings_correction_pending = True
        self._refresh_synthetic_workflow_controls()

        def _after_apply(*_args, **_kwargs):
            QTimer.singleShot(
                0,
                lambda: self._finish_synthetic_settings_correction(
                    profile_id,
                    applied_profile=profile,
                ),
            )

        result = applier(profile, callback=_after_apply)
        if result is False:
            self._synthetic_settings_correction_pending = False
            self._refresh_synthetic_workflow_controls()
            return False
        return True

    def _set_synthetic_pulse_width_then_generate(self, profile_id, preflight):
        setter = getattr(self.controller, "set_print_pulse_width", None)
        if not callable(setter):
            self._show_calibration_mode_preflight_error(
                {"message": "Print pulse width cannot be changed by this controller."}
            )
            return False
        try:
            expected_pw = int(preflight.get("expected_print_pulse_width_us"))
        except Exception:
            self._show_calibration_mode_preflight_error(
                {"message": "Default print pulse width could not be determined."}
            )
            return False
        self._synthetic_settings_correction_pending = True
        self._refresh_synthetic_workflow_controls()

        def _after_set(*_args, **_kwargs):
            QTimer.singleShot(
                0,
                lambda: self._finish_synthetic_settings_correction(profile_id),
            )

        result = setter(expected_pw, manual=True, handler=_after_set)
        if result is False:
            self._synthetic_settings_correction_pending = False
            self._refresh_synthetic_workflow_controls()
            return False
        return True

    def _generate_synthetic_for_target_mode(self, target_mode):
        profile_id = self._synthetic_profile_for_target_mode(target_mode)
        try:
            preflight = dict(self.synthetic_availability_callback(profile_id) or {})
        except Exception as exc:
            preflight = {"ok": False, "message": str(exc)}
        if preflight.get("ok"):
            return self._execute_synthetic_generation(profile_id)
        if not preflight.get("correctable"):
            QtWidgets.QMessageBox.warning(
                self,
                "Synthetic Calibration Not Generated",
                str(preflight.get("message") or "Synthetic generation is unavailable."),
            )
            self._refresh_synthetic_workflow_controls()
            return False
        action, selected_profile = self._run_calibration_mode_preflight_dialog(preflight)
        if action == CalibrationModePreflightDialog.ACTION_APPLY_PROFILE:
            return self._apply_synthetic_profile_then_generate(profile_id, selected_profile)
        if action == CalibrationModePreflightDialog.ACTION_SET_PULSE_WIDTH:
            return self._set_synthetic_pulse_width_then_generate(profile_id, preflight)
        if action == CalibrationModePreflightDialog.ACTION_REVIEW_SETTINGS:
            self._review_calibration_mode_settings()
        self._refresh_synthetic_workflow_controls()
        return False

    def _restore_camera_free_window_activation(self):
        """Keep the owned asynchronous simulator dialog above its main window."""

        if not bool(getattr(self, "camera_free_mode", False)) or not self.isVisible():
            return
        self.raise_()
        self.activateWindow()

    def _build_calibration_recorder_debug_group(self):
        group = QtWidgets.QGroupBox("Calibration Recorder Debug")
        group_v = QtWidgets.QVBoxLayout(group)
        group_v.setContentsMargins(8, 8, 8, 8)
        group_v.setSpacing(6)

        self.prompt_calibration_verdict_checkbox = QtWidgets.QCheckBox(
            "Prompt for Calibration Verdict / Comments"
        )
        self.prompt_calibration_verdict_checkbox.setToolTip(
            "Show the optional operator verdict and comments dialog after each eligible recorded calibration run."
        )
        self.prompt_calibration_verdict_checkbox.setChecked(False)
        group_v.addWidget(self.prompt_calibration_verdict_checkbox)
        return group

    @staticmethod
    def _is_calibration_verdict_prompt_enabled(dialog):
        checkbox = getattr(dialog, "prompt_calibration_verdict_checkbox", None)
        try:
            return bool(checkbox is not None and checkbox.isChecked())
        except Exception:
            return False

    def _build_droplet_capture_performance_debug_group(self):
        group = QtWidgets.QGroupBox("Droplet Capture Performance Debug")
        group_v = QtWidgets.QVBoxLayout(group)
        group_v.setContentsMargins(8, 8, 8, 8)
        group_v.setSpacing(6)

        self.enable_droplet_capture_performance_diagnostics_checkbox = QtWidgets.QCheckBox(
            "Enable Droplet/Calibration Capture Performance Diagnostics"
        )
        self.enable_droplet_capture_performance_diagnostics_checkbox.setToolTip(
            "Record batched, non-intrusive timing summaries for manual and calibration captures. "
            "Warnings and errors remain immediate and durable."
        )
        diagnostics_enabled = self._is_droplet_capture_performance_diagnostics_enabled()
        self.enable_droplet_capture_performance_diagnostics_checkbox.setChecked(diagnostics_enabled)
        self.enable_droplet_capture_performance_diagnostics_checkbox.toggled.connect(
            self._set_droplet_capture_performance_diagnostics_enabled
        )
        group_v.addWidget(self.enable_droplet_capture_performance_diagnostics_checkbox)

        self.legacy_full_rgb_detection_checkbox = QtWidgets.QCheckBox("Use Legacy Full-RGB Detection")
        self.legacy_full_rgb_detection_checkbox.setToolTip(
            "Use the older full-RGB flash detection path for comparison or rollback testing."
        )
        self.legacy_full_rgb_detection_checkbox.setChecked(False)
        self.legacy_full_rgb_detection_checkbox.toggled.connect(
            self._set_legacy_full_rgb_detection_enabled
        )
        group_v.addWidget(self.legacy_full_rgb_detection_checkbox)

        self.previous_single_stream_detection_checkbox = QtWidgets.QCheckBox(
            "Use Previous Single-Stream Detection"
        )
        self.previous_single_stream_detection_checkbox.setToolTip(
            "Use the previous main-stream green-channel detection path instead of the optimized dual-stream default."
        )
        self.previous_single_stream_detection_checkbox.setChecked(False)
        self.previous_single_stream_detection_checkbox.toggled.connect(
            self._set_previous_single_stream_detection_enabled
        )
        group_v.addWidget(self.previous_single_stream_detection_checkbox)

        self.export_droplet_capture_performance_button = QtWidgets.QPushButton("Export Capture Perf Snapshot")
        self.export_droplet_capture_performance_button.setToolTip(
            "Write recent droplet capture timing markers to a JSON file."
        )
        self.export_droplet_capture_performance_button.clicked.connect(
            self._export_droplet_capture_performance_snapshot
        )
        self.export_droplet_capture_performance_button.setEnabled(diagnostics_enabled)
        group_v.addWidget(self.export_droplet_capture_performance_button)

        self.droplet_capture_performance_debug_status_label = QtWidgets.QLabel(
            "Capture performance diagnostics disabled"
            if not diagnostics_enabled
            else "Capture performance diagnostics enabled"
        )
        self.droplet_capture_performance_debug_status_label.setWordWrap(True)
        group_v.addWidget(self.droplet_capture_performance_debug_status_label)
        return group

    def _is_droplet_capture_performance_diagnostics_enabled(self):
        getter = getattr(self.controller, "is_droplet_capture_performance_diagnostics_enabled", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        checkbox = getattr(self, "enable_droplet_capture_performance_diagnostics_checkbox", None)
        return bool(checkbox is not None and checkbox.isChecked())

    def _set_droplet_capture_performance_debug_status(self, message):
        label = getattr(self, "droplet_capture_performance_debug_status_label", None)
        if label is not None:
            label.setText(str(message or ""))

    def _set_droplet_capture_performance_diagnostics_enabled(self, checked):
        checked = bool(checked)
        setter = getattr(self.controller, "set_droplet_capture_performance_diagnostics_enabled", None)
        if callable(setter):
            try:
                checked = bool(setter(checked))
            except Exception:
                checked = False
        checkbox = getattr(self, "enable_droplet_capture_performance_diagnostics_checkbox", None)
        if checkbox is not None and checkbox.isChecked() != checked:
            was_blocked = checkbox.blockSignals(True)
            try:
                checkbox.setChecked(checked)
            finally:
                checkbox.blockSignals(was_blocked)
        button = getattr(self, "export_droplet_capture_performance_button", None)
        if button is not None:
            button.setEnabled(checked)
        self._set_droplet_capture_performance_debug_status(
            "Capture performance diagnostics enabled" if checked else "Capture performance diagnostics disabled"
        )

    def _set_legacy_full_rgb_detection_checkbox_checked(self, checked):
        checkbox = getattr(self, "legacy_full_rgb_detection_checkbox", None)
        if checkbox is None:
            return
        if checkbox.isChecked() == bool(checked):
            return
        was_blocked = checkbox.blockSignals(True)
        try:
            checkbox.setChecked(bool(checked))
        finally:
            checkbox.blockSignals(was_blocked)

    def _set_legacy_full_rgb_detection_enabled(self, checked):
        checked = bool(checked)
        if DropletImagingDialog._is_calibration_busy(self) or self._capture_pending_for_ui():
            self._set_legacy_full_rgb_detection_checkbox_checked(not checked)
            self._set_droplet_capture_performance_debug_status(
                "Cannot change capture profile while calibration or capture is active."
            )
            return
        setter = getattr(self.controller, "set_droplet_capture_profile", None)
        if not callable(setter):
            self._set_legacy_full_rgb_detection_checkbox_checked(False)
            self._set_droplet_capture_performance_debug_status("Capture profile control is unavailable.")
            return
        profile = "legacy_full_rgb" if checked else "default"
        try:
            applied = setter(profile)
        except Exception as exc:
            self._set_legacy_full_rgb_detection_checkbox_checked(False)
            self._set_droplet_capture_performance_debug_status(f"Could not set capture profile: {exc}")
            return
        normalized = str(applied or profile or "default").strip().lower()
        enabled = normalized == "legacy_full_rgb"
        self._set_legacy_full_rgb_detection_checkbox_checked(enabled)
        if enabled:
            self._set_previous_single_stream_detection_checkbox_checked(False)
        self._set_droplet_capture_performance_debug_status(
            "Legacy full-RGB detection enabled" if enabled else "Legacy full-RGB detection disabled"
        )

    def _set_previous_single_stream_detection_checkbox_checked(self, checked):
        checkbox = getattr(self, "previous_single_stream_detection_checkbox", None)
        if checkbox is None:
            return
        if checkbox.isChecked() == bool(checked):
            return
        was_blocked = checkbox.blockSignals(True)
        try:
            checkbox.setChecked(bool(checked))
        finally:
            checkbox.blockSignals(was_blocked)

    def _set_previous_single_stream_detection_enabled(self, checked):
        checked = bool(checked)
        if DropletImagingDialog._is_calibration_busy(self) or self._capture_pending_for_ui():
            self._set_previous_single_stream_detection_checkbox_checked(not checked)
            self._set_droplet_capture_performance_debug_status(
                "Cannot change capture profile while calibration or capture is active."
            )
            return
        setter = getattr(self.controller, "set_droplet_capture_profile", None)
        if not callable(setter):
            self._set_previous_single_stream_detection_checkbox_checked(False)
            self._set_droplet_capture_performance_debug_status("Capture profile control is unavailable.")
            return
        profile = "single_stream_detection" if checked else "default"
        try:
            applied = setter(profile)
        except Exception as exc:
            self._set_previous_single_stream_detection_checkbox_checked(False)
            self._set_droplet_capture_performance_debug_status(f"Could not set capture profile: {exc}")
            return
        state = {}
        state_getter = getattr(self.controller, "get_droplet_capture_profile_state", None)
        if callable(state_getter):
            try:
                maybe_state = state_getter()
                if isinstance(maybe_state, dict):
                    state = maybe_state
            except Exception:
                state = {}
        normalized = str(applied or profile or "default").strip().lower()
        effective_profile = str(state.get("effective_profile") or normalized).strip().lower()
        fallback_active = bool(state.get("fallback_active"))
        enabled = effective_profile == "single_stream_detection"
        self._set_previous_single_stream_detection_checkbox_checked(enabled)
        if enabled:
            self._set_legacy_full_rgb_detection_checkbox_checked(False)
        if fallback_active and effective_profile == "single_stream_detection":
            self._set_droplet_capture_performance_debug_status(
                "Dual-stream default unavailable; using previous single-stream detection."
            )
        else:
            self._set_droplet_capture_performance_debug_status(
                "Previous single-stream detection enabled"
                if enabled else
                "Optimized dual-stream default enabled"
            )

    def _export_droplet_capture_performance_snapshot(self, *, reason="manual_export", show_status=True):
        if not self._is_droplet_capture_performance_diagnostics_enabled():
            if show_status:
                self._set_droplet_capture_performance_debug_status(
                    "Enable capture performance diagnostics before exporting."
                )
            return None
        writer = getattr(self.controller, "write_droplet_capture_performance_snapshot", None)
        if not callable(writer):
            if show_status:
                self._set_droplet_capture_performance_debug_status(
                    "Capture performance snapshot export is unavailable."
                )
            return None
        try:
            path = writer(
                reason=reason,
                runtime_summaries={
                    "calibration_ui_refresh": self.get_status_ui_refresh_diagnostics(),
                },
            )
        except Exception as exc:
            print(f"[DropletCapturePerf] snapshot export failed: {exc}")
            if show_status:
                self._set_droplet_capture_performance_debug_status(f"Capture perf snapshot export failed: {exc}")
            return None
        if show_status:
            message = f"Capture perf snapshot saved: {path}"
            self._set_droplet_capture_performance_debug_status(message)
            button = getattr(self, "export_droplet_capture_performance_button", None)
            if button is not None:
                button.setToolTip(message)
        return path

    def _build_refuel_performance_debug_group(self):
        group = QtWidgets.QGroupBox("Refuel Performance Debug")
        group_v = QtWidgets.QVBoxLayout(group)
        group_v.setContentsMargins(8, 8, 8, 8)
        group_v.setSpacing(6)

        self.enable_refuel_performance_diagnostics_checkbox = QtWidgets.QCheckBox(
            "Enable Refuel Performance Diagnostics"
        )
        self.enable_refuel_performance_diagnostics_checkbox.setToolTip(
            "Record calibration stopwatch events and enable refuel performance snapshot export."
        )
        diagnostics_enabled = self._is_refuel_performance_diagnostics_enabled()
        self.enable_refuel_performance_diagnostics_checkbox.setChecked(diagnostics_enabled)
        self.enable_refuel_performance_diagnostics_checkbox.toggled.connect(
            self._set_refuel_performance_diagnostics_enabled
        )
        group_v.addWidget(self.enable_refuel_performance_diagnostics_checkbox)

        self.export_refuel_performance_button = QtWidgets.QPushButton("Export Perf Snapshot")
        self.export_refuel_performance_button.setToolTip(
            "Write refuel monitor timing and process telemetry to a JSON file."
        )
        self.export_refuel_performance_button.clicked.connect(self._export_refuel_performance_snapshot)
        self.export_refuel_performance_button.setEnabled(bool(self.refuel_camera_model is not None and diagnostics_enabled))
        group_v.addWidget(self.export_refuel_performance_button)

        self.refuel_performance_debug_status_label = QtWidgets.QLabel(
            "Performance diagnostics disabled"
            if not diagnostics_enabled
            else "Performance diagnostics enabled"
        )
        self.refuel_performance_debug_status_label.setWordWrap(True)
        group_v.addWidget(self.refuel_performance_debug_status_label)
        return group

    def _build_refuel_level_panel(self):
        group = QtWidgets.QGroupBox("Refuel Level")
        group_v = QtWidgets.QVBoxLayout(group)
        group_v.setContentsMargins(8, 8, 8, 8)
        group_v.setSpacing(6)

        self.refuel_level_value_label = QtWidgets.QLabel("Level: -")
        self.refuel_level_value_label.setStyleSheet("font-weight: 600;")
        self.refuel_level_status_label = QtWidgets.QLabel("Off")
        self.refuel_level_last_update_label = QtWidgets.QLabel("-")
        self.refuel_level_timing_label = QtWidgets.QLabel("-")
        self.refuel_level_timing_label.setWordWrap(True)
        self.refuel_level_process_label = QtWidgets.QLabel("Process monitoring off")
        self.refuel_level_process_label.setWordWrap(True)
        self.refuel_level_ejection_label = QtWidgets.QLabel("-")
        self.refuel_level_ejection_label.setWordWrap(True)
        self.refuel_level_advisory_label = QtWidgets.QLabel("Monitoring disabled")
        self.refuel_level_advisory_label.setWordWrap(True)
        self.refuel_level_process_result_label = QtWidgets.QLabel("")
        self.refuel_level_process_result_label.setWordWrap(True)
        self.refuel_level_process_result_label.hide()
        group_v.addWidget(self.refuel_level_value_label)

        self._refuel_level_chart_bundle = self._create_refuel_level_chart_bundle()
        chart_view = self._refuel_level_chart_bundle["view"]
        chart_view.setObjectName("refuel_level_chart_view")
        chart_view.setMinimumHeight(190)
        chart_view.setMaximumHeight(240)
        group_v.addWidget(chart_view)

        group_v.addWidget(self.refuel_level_advisory_label)
        group_v.addWidget(self.refuel_level_process_result_label)

        self.open_refuel_camera_button = QtWidgets.QPushButton("Open Refuel Camera")
        opener = self.open_refuel_camera_callback
        for attr_name in (
            "open_refuel_camera_window",
            "open_refuel_camera",
            "_launch_refuel_camera_dialog",
        ):
            if opener is not None:
                break
            candidate = getattr(self.main_window, attr_name, None)
            if callable(candidate):
                opener = candidate
                break
        if opener is not None:
            self.open_refuel_camera_button.clicked.connect(opener)
        else:
            self.open_refuel_camera_button.setEnabled(False)
            self.open_refuel_camera_button.setToolTip("Open the main refuel camera window from the app launcher.")
        group_v.addWidget(self.open_refuel_camera_button)

        group.hide()
        return group

    def _is_refuel_performance_diagnostics_enabled(self):
        if self.refuel_camera_model is None:
            return False
        checkbox = getattr(self, "enable_refuel_performance_diagnostics_checkbox", None)
        if checkbox is not None and not checkbox.isChecked():
            return False
        getter = getattr(self.refuel_camera_model, "is_refuel_calibration_performance_enabled", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(checkbox is not None and checkbox.isChecked())

    def _set_refuel_performance_debug_status(self, message):
        label = getattr(self, "refuel_performance_debug_status_label", None)
        if label is not None:
            label.setText(str(message or ""))

    def _set_refuel_performance_diagnostics_enabled(self, checked):
        checked = bool(checked and self.refuel_camera_model is not None)
        checkbox = getattr(self, "enable_refuel_performance_diagnostics_checkbox", None)
        if checkbox is not None and checkbox.isChecked() != checked:
            was_blocked = checkbox.blockSignals(True)
            try:
                checkbox.setChecked(checked)
            finally:
                checkbox.blockSignals(was_blocked)
        if self.refuel_camera_model is not None:
            setter = getattr(self.refuel_camera_model, "set_refuel_calibration_performance_enabled", None)
            if callable(setter):
                try:
                    setter(checked)
                except Exception:
                    checked = False
        button = getattr(self, "export_refuel_performance_button", None)
        if button is not None:
            button.setEnabled(bool(checked and self.refuel_camera_model is not None))
        self._set_refuel_performance_debug_status(
            "Performance diagnostics enabled" if checked else "Performance diagnostics disabled"
        )

    def _export_refuel_performance_snapshot(self, *, reason="manual_export", show_status=True):
        model = self.refuel_camera_model
        if model is None:
            return None
        if not self._is_refuel_performance_diagnostics_enabled():
            if show_status:
                self._set_refuel_performance_debug_status("Enable refuel performance diagnostics before exporting.")
            return None
        writer = getattr(model, "write_refuel_performance_snapshot", None)
        if not callable(writer):
            return None
        try:
            path = writer(reason=reason)
        except Exception as exc:
            print(f"[RefuelMonitor] performance snapshot export failed: {exc}")
            if show_status:
                self._set_refuel_performance_debug_status(f"Performance snapshot export failed: {exc}")
            return None
        if show_status:
            message = f"Performance snapshot saved: {path}"
            self._set_refuel_performance_debug_status(message)
            button = getattr(self, "export_refuel_performance_button", None)
            if button is not None:
                button.setToolTip(message)
        return path

    def _auto_export_refuel_performance_snapshot_on_close(self):
        if self.refuel_camera_model is None:
            return None
        if not self._is_refuel_performance_diagnostics_enabled():
            return None
        try:
            getter = getattr(self.refuel_camera_model, "get_refuel_monitor_timing_log", None)
            timing_log = list(getter() or []) if callable(getter) else []
        except Exception:
            timing_log = []
        has_calibration_performance = False
        try:
            perf_getter = getattr(self.refuel_camera_model, "get_refuel_calibration_performance_summary", None)
            performance = dict(perf_getter() or {}) if callable(perf_getter) else {}
            has_calibration_performance = bool(
                performance.get("active")
                or performance.get("last")
                or int(performance.get("event_count") or 0) > 0
            )
        except Exception:
            has_calibration_performance = False
        if not timing_log and not has_calibration_performance:
            return None
        return self._export_refuel_performance_snapshot(reason="dialog_close", show_status=False)

    def _create_refuel_level_chart_bundle(self):
        chart = QtCharts.QChart()
        chart.setTheme(QtCharts.QChart.ChartThemeDark)
        chart.setBackgroundBrush(QBrush(self._chart_color("darker_gray", "#242424")))
        chart.legend().hide()
        chart.setMargins(QtCore.QMargins(2, 2, 2, 2))

        axis_x = QtCharts.QValueAxis()
        axis_x.setTitleText("Recent Sample")
        axis_x.setLabelFormat("%.0f")
        axis_x.setRange(0.0, float(self.REFUEL_LEVEL_CHART_WINDOW_SAMPLES - 1))
        axis_y = QtCharts.QValueAxis()
        axis_y.setTitleText("Level (px)")
        axis_y.setLabelFormat("%.1f")
        axis_y.setRange(0.0, float(self.REFUEL_LEVEL_CHART_FALLBACK_HEIGHT_PX))
        chart.addAxis(axis_x, Qt.AlignBottom)
        chart.addAxis(axis_y, Qt.AlignLeft)

        primary_series = QtCharts.QLineSeries()
        primary_series.setPen(self._make_chart_pen("light_blue", "#6fb6ff", width=2))
        current_series = QtCharts.QScatterSeries()
        current_series.setMarkerSize(9.0)
        current_series.setBorderColor(self._chart_color("light_gray", "#cfd8dc"))
        current_series.setColor(QColor("#ffffff"))
        process_start_line_series = QtCharts.QLineSeries()
        process_start_line_series.setPen(self._make_chart_pen("yellow", "#f1c40f", width=2, style=Qt.DashLine))
        process_end_line_series = QtCharts.QLineSeries()
        process_end_line_series.setPen(self._make_chart_pen("magenta", "#ff4fd8", width=2, style=Qt.DashLine))
        process_start_marker_series = QtCharts.QScatterSeries()
        process_start_marker_series.setMarkerSize(10.0)
        process_start_marker_series.setBorderColor(self._chart_color("yellow", "#f1c40f"))
        process_start_marker_series.setColor(self._chart_color("yellow", "#f1c40f"))
        process_end_marker_series = QtCharts.QScatterSeries()
        process_end_marker_series.setMarkerSize(10.0)
        process_end_marker_series.setBorderColor(self._chart_color("magenta", "#ff4fd8"))
        process_end_marker_series.setColor(self._chart_color("magenta", "#ff4fd8"))

        for series in (
            primary_series,
            process_start_line_series,
            process_end_line_series,
            current_series,
            process_start_marker_series,
            process_end_marker_series,
        ):
            chart.addSeries(series)
            series.attachAxis(axis_x)
            series.attachAxis(axis_y)

        view = QtCharts.QChartView(chart)
        view.setRenderHint(QPainter.Antialiasing)
        view.setFocusPolicy(QtCore.Qt.NoFocus)
        view.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

        return {
            "chart": chart,
            "view": view,
            "axis_x": axis_x,
            "axis_y": axis_y,
            "primary_series": primary_series,
            "current_series": current_series,
            "process_start_line_series": process_start_line_series,
            "process_end_line_series": process_end_line_series,
            "process_start_marker_series": process_start_marker_series,
            "process_end_marker_series": process_end_marker_series,
        }

    def _set_refuel_tracking_enabled(self, checked):
        checked = bool(checked)
        if self.refuel_camera_model is not None:
            try:
                self.refuel_camera_model.set_refuel_tracking_enabled(checked)
            except Exception:
                pass
        process_checkbox = getattr(self, "enable_refuel_process_monitoring_checkbox", None)
        if process_checkbox is not None:
            process_checkbox.setEnabled(bool(checked and self.refuel_camera_model is not None))
            if not checked:
                was_blocked = process_checkbox.blockSignals(True)
                try:
                    process_checkbox.setChecked(False)
                finally:
                    process_checkbox.blockSignals(was_blocked)
                if self.refuel_camera_model is not None:
                    setter = getattr(self.refuel_camera_model, "set_refuel_process_monitoring_enabled", None)
                    if callable(setter):
                        try:
                            setter(False)
                        except Exception:
                            pass
        if checked:
            self._start_refuel_monitor()
        else:
            self._stop_refuel_monitor("Monitoring disabled")
        self._schedule_refuel_level_panel_refresh(force=True)

    def _set_refuel_process_monitoring_enabled(self, checked):
        checked = bool(checked and self._is_refuel_tracking_enabled())
        checkbox = getattr(self, "enable_refuel_process_monitoring_checkbox", None)
        if checkbox is not None:
            checkbox.setEnabled(bool(self.refuel_camera_model is not None and self._is_refuel_tracking_enabled()))
            if checkbox.isChecked() != checked:
                was_blocked = checkbox.blockSignals(True)
                try:
                    checkbox.setChecked(checked)
                finally:
                    checkbox.blockSignals(was_blocked)
        if self.refuel_camera_model is not None:
            setter = getattr(self.refuel_camera_model, "set_refuel_process_monitoring_enabled", None)
            if callable(setter):
                try:
                    setter(checked)
                except Exception:
                    pass
        self._schedule_refuel_level_panel_refresh(force=True)

    def _recovery_window_active(self):
        return (
            self._session_state == "active" and self.isVisible()
            and not self._stream_capture_dialog_closing and not self._imager_force_close_requested
        )

    def _close_recovery_for_parent(self):
        dialog = getattr(self, "_printer_head_recovery_dialog", None)
        if dialog is None:
            return
        # Revoke ownership before any Qt signals or nested event loops.
        self._printer_head_recovery_dialog = None
        if isValid(dialog):
            dialog.close_for_parent()
        warning = (
            "Printer Head Recovery interrupted. Saved settings are unconfirmed. "
            "Commands may still run. Check pressure and machine state."
        )
        self.update_stage_and_log(warning, "orange")
        status_bar = getattr(self.main_window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(warning)

    def _recovery_finished(self, _result):
        if self.sender() is self._printer_head_recovery_dialog:
            self._printer_head_recovery_dialog = None

    def open_printer_head_recovery_dialog(self):
        if not self._recovery_window_active():
            return
        existing = self._printer_head_recovery_dialog
        if existing is not None and isValid(existing) and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        if DropletImagingDialog._is_calibration_busy(self):
            QtWidgets.QMessageBox.warning(
                self,
                "Printer Head Recovery",
                "Finish the active calibration before opening Printer Head Recovery.",
            )
            return
        if not self.controller.printer_head_recovery_entry_ready():
            self.update_stage_and_log(
                "Wait for the printer and command queue to be idle before opening Printer Head Recovery.",
                "orange",
            )
            return
        dialog = PrinterHeadRecoveryDialog(self, self.model, self.controller)
        self._printer_head_recovery_dialog = dialog
        dialog.finished.connect(self._recovery_finished)
        dialog.open()

    def _head_cleaning_commands_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        if not callable(checker):
            checker = getattr(getattr(self.controller, "machine", None), "check_if_all_completed", None)
        if not callable(checker):
            return False
        try:
            return bool(checker())
        except Exception:
            return False

    def _head_cleaning_motion_ready(self, *, require_idle):
        machine_model = getattr(self.model, "machine_model", None)
        if machine_model is None:
            return False, "Machine state is unavailable."

        connected_getter = getattr(machine_model, "is_connected", None)
        try:
            connected = (
                bool(connected_getter())
                if callable(connected_getter)
                else bool(getattr(machine_model, "machine_connected", False))
            )
        except Exception:
            connected = False
        if not connected:
            return False, "Connect to the machine before moving the printer head."

        homed_getter = getattr(machine_model, "motors_are_homed", None)
        try:
            homed = (
                bool(homed_getter())
                if callable(homed_getter)
                else bool(getattr(machine_model, "motors_homed", False))
            )
        except Exception:
            homed = False
        if not homed:
            return False, "Home the motors before moving the printer head."

        if bool(getattr(machine_model, "transport_paused", False)) or bool(
            getattr(machine_model, "paused", False)
        ):
            return False, "Machine motion is paused or its transport state is not trusted."

        machine = getattr(self.controller, "machine", None)
        blocked_reason = getattr(machine, "_command_queue_blocked_reason", None)
        if blocked_reason:
            return (
                False,
                "Machine motion is not trusted. Reconnect and home the motors before returning.",
            )

        if require_idle and not self._head_cleaning_commands_idle():
            return False, "Wait for all queued machine commands to finish."
        return True, ""

    def _head_cleaning_preflight(self):
        if bool(getattr(self, "result_presentation_only", False)):
            return None, "Printer-head cleaning motion is unavailable in a result-only window."

        recovery = getattr(self, "_printer_head_recovery_dialog", None)
        if recovery is not None and recovery.isVisible():
            return None, "Close Printer Head Recovery before starting the cleaning workflow."

        if DropletImagingDialog._is_calibration_busy(self):
            return None, "Finish the active calibration before cleaning the printer head."
        if bool(getattr(self, "capturing", False)):
            return None, "Stop repeated capture before cleaning the printer head."
        if self._capture_pending_for_ui():
            return None, "Wait for the pending image capture to finish."
        if self._imager_dirty_shutdown_active():
            return None, self._imager_dirty_shutdown_warning()

        ready, reason = self._head_cleaning_motion_ready(require_idle=True)
        if not ready:
            return None, reason
        creator = getattr(
            self.controller,
            "create_printer_head_cleaning_checkpoint",
            None,
        )
        if not callable(creator):
            return None, "The Controller-owned cleaning checkpoint is unavailable."
        try:
            checkpoint = creator()
        except Exception as exc:
            return None, f"The cleaning return position could not be captured: {exc}"
        if not isinstance(checkpoint, dict) or not checkpoint.get("allowed"):
            message = (
                checkpoint.get("message")
                if isinstance(checkpoint, dict)
                else None
            )
            return None, str(
                message or "The current XYZ position could not be verified."
            )
        try:
            if not checkpoint.get("checkpoint_id"):
                raise ValueError("checkpoint ID is missing")
            position = checkpoint["position"]
            if set(position) != {"X", "Y", "Z"}:
                raise ValueError("checkpoint position must contain exact XYZ")
            checkpoint = dict(checkpoint)
            checkpoint["position"] = {
                axis: int(position[axis]) for axis in ("X", "Y", "Z")
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            releaser = getattr(
                self.controller,
                "release_printer_head_cleaning_checkpoint",
                None,
            )
            if callable(releaser):
                try:
                    releaser(checkpoint.get("checkpoint_id"))
                except Exception:
                    pass
            return None, "The Controller returned an invalid cleaning checkpoint."
        return checkpoint, ""

    def open_printer_head_cleaning_dialog(self):
        existing = getattr(self, "_printer_head_cleaning_dialog", None)
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return

        checkpoint, error = self._head_cleaning_preflight()
        if checkpoint is None:
            QtWidgets.QMessageBox.warning(self, "Clean Printer Head", error)
            return

        try:
            dialog = PrinterHeadCleaningDialog(
                self,
                self.model,
                self.controller,
                checkpoint,
                read_camera_was_armed=bool(
                    getattr(self, "_read_camera_stream_armed", False)
                ),
            )
        except Exception as exc:
            releaser = getattr(
                self.controller,
                "release_printer_head_cleaning_checkpoint",
                None,
            )
            if callable(releaser):
                try:
                    releaser(checkpoint.get("checkpoint_id"))
                except Exception:
                    pass
            QtWidgets.QMessageBox.warning(
                self,
                "Clean Printer Head",
                f"The cleaning dialog could not be opened: {exc}",
            )
            return
        self._printer_head_cleaning_dialog = dialog

        def clear_dialog_reference(_result, dialog=dialog):
            if getattr(self, "_printer_head_cleaning_dialog", None) is dialog:
                self._printer_head_cleaning_dialog = None

        dialog.finished.connect(clear_dialog_reference)
        dialog.open()

    def _finish_head_cleaning_return(self, read_camera_was_armed):
        if not bool(read_camera_was_armed) or bool(getattr(self, "_stream_capture_dialog_closing", False)):
            return
        try:
            self._set_stream_capture_read_camera_enabled(True)
        except Exception as exc:
            self._read_camera_stream_armed = False
            self._read_camera_stream_reconciled = False
            QtWidgets.QMessageBox.warning(
                self,
                "Droplet imaging unavailable",
                f"The printer returned to the saved position, but imaging could not be restarted: {exc}",
            )

    def _exit_imager_from_head_cleaning(self, cleaning_dialog):
        if getattr(self, "_printer_head_cleaning_dialog", None) is not cleaning_dialog:
            return False
        try:
            closed = bool(self.close())
        except Exception:
            return False
        return bool(closed or not self.isVisible())

    def _handle_printer_head_cleaning_controller_error(self, title, message):
        dialog = getattr(self, "_printer_head_cleaning_dialog", None)
        if dialog is not None:
            dialog.handle_controller_error(title, message)

    def open_refuel_vacuum_dialog(self):
        self.open_printer_head_recovery_dialog()

    def _start_refuel_monitor(self):
        if self.refuel_camera_model is None:
            return False
        if self.refuel_monitor_timer.isActive():
            return True

        self.refuel_camera_model.set_refuel_monitor_state("starting", "Starting refuel camera")
        try:
            self.controller.start_refuel_camera()
        except Exception as exc:
            self._refuel_monitor_camera_started = False
            try:
                self.refuel_camera_model.set_refuel_monitor_camera_active(False)
            except Exception:
                pass
            self.refuel_monitor_timer.stop()
            self.refuel_camera_model.record_refuel_monitor_failure(f"Refuel camera unavailable: {exc}")
            return False

        self._refuel_monitor_camera_started = True
        try:
            self.refuel_camera_model.set_refuel_monitor_camera_active(True)
        except Exception:
            pass
        self.refuel_camera_model.set_refuel_monitor_state("monitoring", "Waiting for first refuel sample")
        self.refuel_monitor_timer.start(self.refuel_monitor_interval_ms)
        self._refuel_first_sample_pending = True
        QTimer.singleShot(0, self._capture_initial_refuel_monitor_sample)
        return True

    def _stop_refuel_monitor(self, message="Monitoring disabled"):
        self.refuel_monitor_timer.stop()
        self._refuel_first_sample_pending = False
        if self._refuel_monitor_camera_started:
            try:
                self.controller.stop_refuel_camera()
            except Exception as exc:
                print(f"[RefuelMonitor] stop_refuel_camera failed: {exc}")
        self._refuel_monitor_camera_started = False
        if self.refuel_camera_model is not None:
            try:
                self.refuel_camera_model.set_refuel_monitor_state("off", message)
            except Exception:
                pass
            try:
                self.refuel_camera_model.set_refuel_monitor_camera_active(False)
            except Exception:
                pass

    def _capture_initial_refuel_monitor_sample(self):
        if not getattr(self, "_refuel_first_sample_pending", False):
            return
        self._capture_refuel_monitor_sample()

    def _handle_refuel_monitor_failure(self, message):
        if self.refuel_camera_model is None:
            return
        self.refuel_camera_model.record_refuel_monitor_failure(str(message or "Refuel camera unavailable"))
        status = self.refuel_camera_model.get_refuel_monitor_status()
        if int(status.get("consecutive_failures", 0)) >= 3:
            self.refuel_monitor_timer.stop()
            if self._refuel_monitor_camera_started:
                try:
                    self.controller.stop_refuel_camera()
                except Exception as exc:
                    print(f"[RefuelMonitor] stop_refuel_camera failed after failures: {exc}")
            self._refuel_monitor_camera_started = False
            try:
                self.refuel_camera_model.set_refuel_monitor_camera_active(False)
            except Exception:
                pass

    def _new_refuel_monitor_timing_context(self):
        model = self.refuel_camera_model
        tick_index = model.next_refuel_monitor_tick_index() if model is not None else None
        return {
            "refuel_monitor_tick_index": tick_index,
            "refuel_monitor_tick_started_perf_s": time.perf_counter(),
            "refuel_monitor_tick_started_monotonic_s": time.monotonic(),
            "refuel_monitor_interval_ms": int(self.refuel_monitor_interval_ms),
        }

    @staticmethod
    def _elapsed_refuel_monitor_ms(timing_context):
        try:
            return float((time.perf_counter() - float(timing_context["refuel_monitor_tick_started_perf_s"])) * 1000.0)
        except Exception:
            return None

    def _record_refuel_monitor_tick_timing(
        self,
        timing_context,
        *,
        event_kind,
        skip_reason=None,
        failure_message=None,
        analysis_started=None,
        capture_duration_ms=None,
        extra_payload=None,
    ):
        model = self.refuel_camera_model
        if model is None:
            return None
        payload = {
            "tick_index": timing_context.get("refuel_monitor_tick_index"),
            "event_kind": event_kind,
            "monitor_state": model.get_refuel_monitor_status().get("state"),
            "capture_duration_ms": capture_duration_ms,
            "total_latency_ms": self._elapsed_refuel_monitor_ms(timing_context),
            "skip_reason": skip_reason,
            "failure_message": failure_message,
            "analysis_started": analysis_started,
            "time_since_last_valid_sample_s": model._time_since_last_valid_sample_s(
                timing_context.get("refuel_monitor_tick_started_monotonic_s")
            ),
        }
        if isinstance(extra_payload, dict):
            for key, value in extra_payload.items():
                if key not in payload and not str(key).endswith("_perf_s"):
                    payload[str(key)] = value
        return model.record_refuel_monitor_timing(payload)

    def _capture_refuel_monitor_sample(self):
        self._refuel_first_sample_pending = False
        model = self.refuel_camera_model
        if model is None or not self._is_refuel_tracking_enabled():
            return
        timing_context = self._new_refuel_monitor_timing_context()

        try:
            if model.is_refuel_diagnostic_capture_active():
                model.record_refuel_monitor_skip(
                    "diagnostic_capture_active",
                    state="paused",
                    message="Paused by refuel camera window",
                )
                self._record_refuel_monitor_tick_timing(
                    timing_context,
                    event_kind="skip",
                    skip_reason="diagnostic_capture_active",
                )
                return
        except Exception:
            pass

        try:
            if model.is_analysis_in_progress():
                model.record_refuel_monitor_skip(
                    "analysis_in_progress",
                    state="monitoring",
                    message="Waiting for refuel analysis",
                )
                self._record_refuel_monitor_tick_timing(
                    timing_context,
                    event_kind="skip",
                    skip_reason="analysis_in_progress",
                )
                return
        except Exception:
            pass

        model.record_refuel_monitor_attempt("Monitoring")
        try:
            result = self.controller.capture_refuel_image_with_context(
                analyze=True,
                context_overrides=timing_context,
            )
        except Exception as exc:
            self._handle_refuel_monitor_failure(f"Refuel capture failed: {exc}")
            self._record_refuel_monitor_tick_timing(
                timing_context,
                event_kind="failure",
                failure_message=f"Refuel capture failed: {exc}",
            )
            return

        frame = result[0] if isinstance(result, tuple) else result
        context = result[1] if isinstance(result, tuple) and len(result) > 1 else {}
        capture_duration_ms = None
        if isinstance(context, dict):
            capture_duration_ms = context.get("refuel_monitor_capture_duration_ms")
        if frame is None:
            self._handle_refuel_monitor_failure("Camera did not return a frame.")
            self._record_refuel_monitor_tick_timing(
                timing_context,
                event_kind="failure",
                failure_message="Camera did not return a frame.",
                analysis_started=False,
                capture_duration_ms=capture_duration_ms,
                extra_payload=context if isinstance(context, dict) else None,
            )
            return

        model.record_refuel_monitor_success("Monitoring")
        if isinstance(context, dict) and context.get("analysis_started") is False:
            self._record_refuel_monitor_tick_timing(
                timing_context,
                event_kind="analysis_not_started",
                analysis_started=False,
                capture_duration_ms=capture_duration_ms,
                extra_payload=context,
            )

    def _is_refuel_tracking_enabled(self):
        checkbox = getattr(self, "enable_refuel_level_tracking_checkbox", None)
        if checkbox is None or not checkbox.isChecked():
            return False
        if self.refuel_camera_model is None:
            return False
        try:
            return bool(self.refuel_camera_model.is_refuel_tracking_enabled())
        except Exception:
            return bool(checkbox.isChecked())

    def _is_refuel_process_monitoring_enabled(self):
        checkbox = getattr(self, "enable_refuel_process_monitoring_checkbox", None)
        if checkbox is None or not checkbox.isChecked():
            return False
        if not self._is_refuel_tracking_enabled() or self.refuel_camera_model is None:
            return False
        getter = getattr(self.refuel_camera_model, "is_refuel_process_monitoring_enabled", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return True

    def _refuel_process_summary(self):
        if self.refuel_camera_model is None:
            return {}
        getter = getattr(self.refuel_camera_model, "get_refuel_process_summary", None)
        if callable(getter):
            try:
                return dict(getter() or {})
            except Exception:
                return {}
        return {}

    def _record_refuel_calibration_performance_marker(self, event_kind, source, extra=None):
        if self.refuel_camera_model is None or not self._is_refuel_performance_diagnostics_enabled():
            return None
        recorder = getattr(self.refuel_camera_model, "record_refuel_calibration_performance_marker", None)
        if not callable(recorder):
            return None
        try:
            return recorder(str(event_kind), self._active_calibration_refuel_payload(source, extra))
        except Exception as exc:
            print(f"[RefuelMonitor] calibration performance marker failed: {exc}")
            return None

    def _complete_refuel_calibration_performance_observation(self, outcome, source, extra=None):
        if self.refuel_camera_model is None or not self._is_refuel_performance_diagnostics_enabled():
            return None
        completer = getattr(self.refuel_camera_model, "complete_refuel_calibration_performance_observation", None)
        if not callable(completer):
            return None
        try:
            return completer(str(outcome), self._active_calibration_refuel_payload(source, extra))
        except Exception as exc:
            print(f"[RefuelMonitor] calibration performance completion failed: {exc}")
            return None

    def _remember_refuel_named_calibration_payload(self, payload):
        if not isinstance(payload, dict):
            return
        if not (payload.get("process_name") or payload.get("phase_name")):
            return
        remembered = dict(getattr(self, "_last_refuel_named_calibration_payload", {}) or {})
        for key in ("process_name", "phase_name", "session_id"):
            if payload.get(key) is not None:
                remembered[key] = payload.get(key)
        self._last_refuel_named_calibration_payload = remembered

    def _active_calibration_refuel_payload(self, source, extra=None):
        payload = {"source": str(source or "droplet_imager")}
        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        active = getattr(manager, "activeCalibration", None)
        if active is not None:
            payload["process_name"] = (
                getattr(active, "PROCESS_NAME", None)
                or getattr(active, "process_name", None)
                or active.__class__.__name__
            )
            payload["phase_name"] = getattr(active, "phase_name", None) or getattr(active, "PHASE_NAME", None)
            session_id = getattr(active, "session_id", None) or getattr(active, "_session_id", None)
            if session_id is not None:
                payload["session_id"] = session_id
        elif manager is not None:
            phase_name = getattr(manager, "phase_name", None)
            if phase_name:
                payload["phase_name"] = phase_name
        if isinstance(extra, dict):
            for key, value in extra.items():
                payload[str(key)] = value
        fallback = dict(getattr(self, "_last_refuel_named_calibration_payload", {}) or {})
        for key in ("process_name", "phase_name", "session_id"):
            if payload.get(key) is None and fallback.get(key) is not None:
                payload[key] = fallback[key]
        self._remember_refuel_named_calibration_payload(payload)
        return payload

    def _ensure_refuel_process_observation(self, source, extra=None):
        if not self._is_refuel_process_monitoring_enabled() or self.refuel_camera_model is None:
            return None
        payload = self._active_calibration_refuel_payload(source, extra)
        summary = self._refuel_process_summary()
        if not summary.get("active"):
            begin = getattr(self.refuel_camera_model, "begin_refuel_process_observation", None)
            if callable(begin):
                try:
                    return begin(payload)
                except Exception as exc:
                    print(f"[RefuelMonitor] process observation start failed: {exc}")
                    return None
        return summary.get("active")

    def _record_refuel_process_marker(self, event_kind, source, extra=None):
        if not self._is_refuel_process_monitoring_enabled() or self.refuel_camera_model is None:
            return None
        self._ensure_refuel_process_observation(source, extra)
        recorder = getattr(self.refuel_camera_model, "record_refuel_process_marker", None)
        if not callable(recorder):
            return None
        try:
            return recorder(str(event_kind), self._active_calibration_refuel_payload(source, extra))
        except Exception as exc:
            print(f"[RefuelMonitor] process marker failed: {exc}")
            return None

    def _complete_refuel_process_observation(self, outcome, source, extra=None, *, require_active=False):
        if not self._is_refuel_process_monitoring_enabled() or self.refuel_camera_model is None:
            return None
        summary = self._refuel_process_summary()
        if require_active and not summary.get("active"):
            recorder = getattr(self.refuel_camera_model, "record_refuel_process_marker", None)
            if callable(recorder):
                try:
                    return recorder(
                        str(extra.get("event_kind") if isinstance(extra, dict) and extra.get("event_kind") else source),
                        self._active_calibration_refuel_payload(source, extra),
                    )
                except Exception as exc:
                    print(f"[RefuelMonitor] terminal process marker failed: {exc}")
                    return None
            return None
        completer = getattr(self.refuel_camera_model, "complete_refuel_process_observation", None)
        if not callable(completer):
            return None
        try:
            return completer(str(outcome), self._active_calibration_refuel_payload(source, extra))
        except Exception as exc:
            print(f"[RefuelMonitor] process observation completion failed: {exc}")
            return None

    def _on_refuel_calibration_stage_changed(self, message, color=None):
        self._record_refuel_calibration_performance_marker(
            "stage_changed",
            "calibrationStageChanged",
            {
                "stage_message": str(message or ""),
                "color_name": str(color or ""),
            },
        )
        self._record_refuel_process_marker(
            "stage_changed",
            "calibrationStageChanged",
            {
                "stage_message": str(message or ""),
                "color_name": str(color or ""),
            },
        )

    def _on_refuel_calibration_completed(self):
        self._complete_refuel_calibration_performance_observation(
            "completed",
            "calibrationCompleted",
            {"event_kind": "calibration_completed"},
        )
        self._complete_refuel_process_observation(
            "completed",
            "calibrationCompleted",
            {"event_kind": "calibration_completed"},
        )

    def _on_refuel_calibration_queue_completed(self):
        self._complete_refuel_calibration_performance_observation(
            "queue_completed",
            "calibrationQueueCompleted",
            {"event_kind": "queue_completed"},
        )
        self._complete_refuel_process_observation(
            "queue_completed",
            "calibrationQueueCompleted",
            {"event_kind": "queue_completed"},
            require_active=True,
        )

    def _on_refuel_calibration_error(self, message):
        self._complete_refuel_calibration_performance_observation(
            "error",
            "calibrationError",
            {
                "event_kind": "calibration_error",
                "error_message": str(message or ""),
            },
        )
        self._complete_refuel_process_observation(
            "error",
            "calibrationError",
            {
                "event_kind": "calibration_error",
                "error_message": str(message or ""),
            },
        )

    def _on_refuel_sequence_state_changed(self, state, source, event_kind):
        if not isinstance(state, dict):
            state = {}
        status = str(state.get("status") or state.get("sequence_status") or "").strip().lower()
        payload = dict(state)
        payload["sequence_status"] = status
        terminal_statuses = {
            "completed",
            "complete",
            "success",
            "finished",
            "done",
            "error",
            "failed",
            "failure",
            "stopped",
            "cancelled",
            "canceled",
        }
        if status in terminal_statuses:
            outcome = "completed" if status in {"completed", "complete", "success", "finished", "done"} else status
            payload["event_kind"] = event_kind
            self._complete_refuel_calibration_performance_observation(outcome, source, payload)
            self._complete_refuel_process_observation(outcome, source, payload, require_active=True)
            return
        if status and status != "idle":
            self._record_refuel_calibration_performance_marker(event_kind, source, payload)
            self._record_refuel_process_marker(event_kind, source, payload)

    def _on_refuel_stream_capture_state_changed(self, state):
        self._on_refuel_sequence_state_changed(
            state,
            "streamCaptureStateChanged",
            "stream_capture_state_changed",
        )

    def _on_refuel_stream_sequence_state_changed(self, state):
        self._on_refuel_sequence_state_changed(
            state,
            "streamCalibrationSequenceStateChanged",
            "stream_sequence_state_changed",
        )

    def _on_refuel_droplet_sequence_state_changed(self, state):
        self._on_refuel_sequence_state_changed(
            state,
            "dropletCalibrationSequenceStateChanged",
            "droplet_sequence_state_changed",
        )

    @staticmethod
    def _format_refuel_status(status):
        if status is None or status == "":
            return None
        normalized = str(status).replace("_", " ").strip()
        if not normalized:
            return None
        return normalized[:1].upper() + normalized[1:]

    @staticmethod
    def _format_refuel_timing_label(timing):
        if not isinstance(timing, dict) or not timing:
            return "-"
        event_kind = str(timing.get("event_kind") or "")
        if event_kind == "skip":
            return f"Skipped: {timing.get('skip_reason') or 'monitor busy'}"
        if event_kind == "failure":
            return f"Failure: {timing.get('failure_message') or 'capture failed'}"
        if event_kind == "analysis_not_started":
            return "Analysis not started"

        def _fmt_ms(value):
            if value is None:
                return "-"
            try:
                return f"{float(value):.0f} ms"
            except Exception:
                return "-"

        capture = _fmt_ms(timing.get("capture_duration_ms"))
        detector = _fmt_ms(timing.get("detector_runtime_ms"))
        total = _fmt_ms(timing.get("total_latency_ms"))
        return f"Capture {capture} | Detector {detector} | Total {total}"

    @staticmethod
    def _format_refuel_process_label(process_enabled, summary):
        if not process_enabled:
            return "Process monitoring off"
        if not isinstance(summary, dict):
            return "Waiting for calibration"
        active = summary.get("active")
        if isinstance(active, dict) and active:
            name = active.get("phase_name") or active.get("process_name") or "calibration"
            return f"Monitoring {name}"
        last = summary.get("last")
        if isinstance(last, dict) and last:
            drift = last.get("drift_px")
            if drift is None:
                return "Drift unavailable"
            drift_per_ejection = last.get("drift_px_per_ejection")
            ejection_count = last.get("ejection_count_delta")
            try:
                if drift_per_ejection is not None and ejection_count is not None and int(ejection_count) > 0:
                    return (
                        f"Drift {float(drift):+.1f} px | "
                        f"{float(drift_per_ejection):+.3f} px/ejection"
                    )
                return f"Drift {float(drift):+.1f} px"
            except Exception:
                return f"Drift {drift} px"
        return "Waiting for calibration"

    @staticmethod
    def _format_refuel_process_result_label(summary):
        last = summary.get("last") if isinstance(summary, dict) else None
        if not isinstance(last, dict) or not last:
            return ""
        drift = last.get("drift_px")
        if drift is None:
            return "Last process: drift unavailable"
        try:
            drift_value = float(drift)
            if drift_value < 0:
                drift_text = f"level fell {abs(drift_value):.1f} px"
            elif drift_value > 0:
                drift_text = f"level rose {abs(drift_value):.1f} px"
            else:
                drift_text = "level stable"
        except Exception:
            drift_text = f"level changed by {drift} px"

        ejection_count = last.get("ejection_count_delta")
        drift_per_ejection = last.get("drift_px_per_ejection")
        if ejection_count is not None:
            try:
                ejection_count_value = int(ejection_count)
            except Exception:
                ejection_count_value = None
            if ejection_count_value is not None and ejection_count_value > 0:
                if drift_per_ejection is not None:
                    try:
                        return (
                            f"Last process: {drift_text} over {ejection_count_value} ejections "
                            f"({float(drift_per_ejection):+.3f} px/ejection)"
                        )
                    except Exception:
                        return (
                            f"Last process: {drift_text} over {ejection_count_value} ejections "
                            f"({drift_per_ejection} px/ejection)"
                        )
                return f"Last process: {drift_text} over {ejection_count_value} ejections"
        return f"Last process: {drift_text}"

    @staticmethod
    def _format_refuel_ejection_label(counter, summary):
        last = summary.get("last") if isinstance(summary, dict) else None
        if isinstance(last, dict) and last:
            ejection_count = last.get("ejection_count_delta")
            drift_per_ejection = last.get("drift_px_per_ejection")
            if ejection_count is not None:
                try:
                    count_text = f"{int(ejection_count)}"
                except Exception:
                    count_text = str(ejection_count)
                if drift_per_ejection is not None:
                    try:
                        return f"{count_text} | {float(drift_per_ejection):+.3f} px/ejection"
                    except Exception:
                        return f"{count_text} | {drift_per_ejection} px/ejection"
                source = last.get("ejection_count_source")
                return f"{count_text} ({source})" if source else count_text
        active = summary.get("active") if isinstance(summary, dict) else None
        if isinstance(active, dict) and active:
            try:
                observed = int((counter or {}).get("active_observed_ejection_delta") or 0)
                commanded = int((counter or {}).get("active_commanded_ejection_delta") or 0)
                return f"Process observed {observed} | commanded {commanded}"
            except Exception:
                return "Process counting"
        try:
            observed = int((counter or {}).get("observed_ejection_count") or 0)
            commanded = int((counter or {}).get("commanded_ejection_count") or 0)
            return f"Observed {observed} | commanded {commanded}"
        except Exception:
            return "-"

    def _refuel_advisory_message(self, process_enabled):
        if not process_enabled or self.refuel_camera_model is None:
            return None
        getter = getattr(self.refuel_camera_model, "get_refuel_advisory", None)
        if not callable(getter):
            return None
        try:
            advisory = getter() or {}
        except Exception:
            return None
        if not isinstance(advisory, dict) or not advisory.get("enabled"):
            return None
        message = str(advisory.get("message") or "").strip()
        return message or None

    def _latest_refuel_sample(self):
        model = self.refuel_camera_model
        if model is None:
            return None
        getter = getattr(model, "get_sample_trace", None)
        if callable(getter):
            try:
                trace = list(getter() or [])
                if trace:
                    return trace[-1]
            except Exception:
                pass
        level_getter = getattr(model, "get_current_level", None)
        if callable(level_getter):
            try:
                level = level_getter()
                if level is not None:
                    return {"level_px": level}
            except Exception:
                pass
        return None

    def _refuel_panel_refresh_version(self):
        model = self.refuel_camera_model
        if model is None:
            return None
        try:
            sample_count = len(getattr(model, "sample_trace", []) or [])
        except Exception:
            sample_count = 0

        timing_key = None
        try:
            timing_log = getattr(model, "refuel_monitor_timing_log", []) or []
            latest = getattr(model, "last_refuel_monitor_timing", None)
            if not isinstance(latest, dict) and timing_log:
                latest = timing_log[-1]
            latest = latest if isinstance(latest, dict) else {}
            timing_key = (
                len(timing_log),
                latest.get("tick_index"),
                latest.get("event_kind"),
                latest.get("detector_status"),
                latest.get("level_px"),
            )
        except Exception:
            timing_key = None

        marker_count = 0
        try:
            marker_count = len(getattr(model, "refuel_process_marker_log", []) or [])
        except Exception:
            marker_count = 0

        advisory_count = 0
        try:
            advisory_count = len(getattr(model, "refuel_advisory_log", []) or [])
        except Exception:
            advisory_count = 0

        ejection_event_count = 0
        try:
            ejection_event_count = int(getattr(model, "_refuel_ejection_next_event_index", 1) or 1) - 1
        except Exception:
            ejection_event_count = 0

        return (sample_count, timing_key, marker_count, advisory_count, ejection_event_count)

    def _schedule_refuel_level_panel_refresh(self, *args, force=False):
        timer = getattr(self, "refuel_panel_refresh_timer", None)
        if timer is None:
            self._refresh_refuel_level_panel()
            return

        version = self._refuel_panel_refresh_version()
        if force:
            if timer.isActive():
                timer.stop()
            self._refuel_panel_pending_version = None
            self._refuel_panel_rendered_version = version
            self._refresh_refuel_level_panel()
            return

        if version == self._refuel_panel_rendered_version or version == self._refuel_panel_pending_version:
            return
        self._refuel_panel_pending_version = version
        if timer.isActive():
            return

        min_interval_s = max(0.0, float(getattr(self, "refuel_monitor_interval_ms", 1000)) / 1000.0)
        last_refresh = getattr(self, "_last_refuel_panel_auto_refresh_monotonic", None)
        now = time.monotonic()
        if last_refresh is None or now - float(last_refresh) >= min_interval_s:
            delay_ms = 0
        else:
            delay_ms = max(1, int(round((min_interval_s - (now - float(last_refresh))) * 1000.0)))
        timer.start(delay_ms)

    def _run_refuel_level_panel_refresh(self):
        self._last_refuel_panel_auto_refresh_monotonic = time.monotonic()
        self._refuel_panel_rendered_version = (
            self._refuel_panel_pending_version
            if self._refuel_panel_pending_version is not None
            else self._refuel_panel_refresh_version()
        )
        self._refuel_panel_pending_version = None
        self._refresh_refuel_level_panel()

    def _refresh_refuel_level_panel(self, *_args):
        enabled = self._is_refuel_tracking_enabled()
        monitor_status = {}
        if self.refuel_camera_model is not None:
            getter = getattr(self.refuel_camera_model, "get_refuel_monitor_status", None)
            if callable(getter):
                try:
                    monitor_status = dict(getter() or {})
                except Exception:
                    monitor_status = {}
        monitor_state = str(monitor_status.get("state") or "off")
        monitor_message = str(
            monitor_status.get("message")
            or {
                "off": "Monitoring disabled",
                "starting": "Starting refuel camera",
                "monitoring": "Monitoring",
                "paused": "Paused by refuel camera window",
                "unavailable": "Refuel camera unavailable",
            }.get(monitor_state, "Monitoring disabled")
        )
        repeated_frame_count = int(monitor_status.get("consecutive_repeated_frame_count") or 0)
        stale_frame_threshold = int(monitor_status.get("stale_frame_repeat_threshold") or 3)
        captured_frames = int(monitor_status.get("captured_frames") or 0)
        valid_level_samples = int(monitor_status.get("valid_level_samples") or 0)
        if not enabled:
            self.refuel_level_group.hide()
            self.refuel_level_value_label.setText("Level: -")
            self.refuel_level_status_label.setText("Off")
            self.refuel_level_last_update_label.setText("-")
            self.refuel_level_timing_label.setText("-")
            self.refuel_level_process_label.setText("Process monitoring off")
            self.refuel_level_ejection_label.setText("-")
            self.refuel_level_advisory_label.setText("Monitoring disabled")
            self.refuel_level_process_result_label.setText("")
            self.refuel_level_process_result_label.hide()
            self._refresh_refuel_level_chart()
            return

        self.refuel_level_group.show()
        timing = None
        if self.refuel_camera_model is not None:
            summary_getter = getattr(self.refuel_camera_model, "get_refuel_monitor_timing_summary", None)
            if callable(summary_getter):
                try:
                    timing = (summary_getter() or {}).get("latest")
                except Exception:
                    timing = None
        self.refuel_level_timing_label.setText(self._format_refuel_timing_label(timing))
        process_enabled = self._is_refuel_process_monitoring_enabled()
        process_summary = self._refuel_process_summary()
        self.refuel_level_process_label.setText(
            self._format_refuel_process_label(process_enabled, process_summary)
        )
        process_result_text = self._format_refuel_process_result_label(process_summary)
        self.refuel_level_process_result_label.setText(process_result_text)
        self.refuel_level_process_result_label.setVisible(bool(process_result_text))
        ejection_counter = {}
        if self.refuel_camera_model is not None:
            counter_getter = getattr(self.refuel_camera_model, "get_refuel_ejection_counter", None)
            if callable(counter_getter):
                try:
                    ejection_counter = dict(counter_getter() or {})
                except Exception:
                    ejection_counter = {}
        self.refuel_level_ejection_label.setText(
            self._format_refuel_ejection_label(ejection_counter, process_summary)
        )
        sample = self._latest_refuel_sample()
        if not sample:
            self.refuel_level_value_label.setText("Level: -")
            if monitor_state in ("starting", "paused", "unavailable"):
                self.refuel_level_status_label.setText(self._format_refuel_status(monitor_state) or "No sample")
            else:
                self.refuel_level_status_label.setText("No sample")
            self.refuel_level_last_update_label.setText("-")
            stale_frame_warning = monitor_state == "monitoring" and repeated_frame_count >= stale_frame_threshold
            if monitor_state != "monitoring":
                advisory = monitor_message
            elif stale_frame_warning:
                advisory = "Refuel camera image appears stale"
            elif captured_frames >= int(getattr(self.refuel_camera_model, "REFUEL_NO_VALID_SAMPLE_TICK_THRESHOLD", 3) or 3) and valid_level_samples <= 0:
                advisory = "No new valid refuel level detected"
            elif int(monitor_status.get("successful_captures") or 0) <= 0:
                advisory = "Waiting for first refuel sample"
            else:
                advisory = "No valid refuel level detected"
            if not stale_frame_warning:
                advisory = self._refuel_advisory_message(process_enabled) or advisory
            self.refuel_level_advisory_label.setText(advisory)
            self._refresh_refuel_level_chart()
            return

        level = sample.get("level_px", sample.get("level"))
        if level is None:
            self.refuel_level_value_label.setText("Level: -")
        else:
            try:
                self.refuel_level_value_label.setText(f"Level: {float(level):.1f} px")
            except Exception:
                self.refuel_level_value_label.setText(f"Level: {level}")

        status = sample.get("status") or sample.get("detected_status") or sample.get("predicted_status")
        if status is None and self.refuel_camera_model is not None:
            live_getter = getattr(self.refuel_camera_model, "get_live_status", None)
            if callable(live_getter):
                try:
                    status = live_getter()
                except Exception:
                    status = None
        if status is None and level is not None:
            status = "Visible"
        self.refuel_level_status_label.setText(self._format_refuel_status(status) or "No sample")

        elapsed_s = sample.get("elapsed_s")
        timestamp_utc = sample.get("timestamp_utc")
        if elapsed_s is not None:
            try:
                self.refuel_level_last_update_label.setText(f"{float(elapsed_s):.1f} s")
            except Exception:
                self.refuel_level_last_update_label.setText(str(elapsed_s))
        elif timestamp_utc:
            self.refuel_level_last_update_label.setText(str(timestamp_utc))
        else:
            self.refuel_level_last_update_label.setText("-")

        advisory = "Level stable" if monitor_state == "monitoring" else monitor_message
        advisory_message = self._refuel_advisory_message(process_enabled)
        live_status = None
        stale_frame_warning = monitor_state == "monitoring" and repeated_frame_count >= stale_frame_threshold
        if stale_frame_warning:
            advisory = "Refuel camera image appears stale"
        elif process_enabled and advisory_message:
            advisory = advisory_message
        elif process_enabled and self.refuel_camera_model is not None:
            live_getter = getattr(self.refuel_camera_model, "get_live_status", None)
            if callable(live_getter):
                try:
                    live_status = live_getter()
                except Exception:
                    live_status = None
            burst_getter = getattr(self.refuel_camera_model, "get_last_burst_result", None)
            if callable(burst_getter):
                try:
                    burst_result = burst_getter()
                    if isinstance(burst_result, dict) and burst_result.get("recommendation"):
                        advisory = str(burst_result["recommendation"])
                except Exception:
                    pass
        if monitor_state in ("starting", "paused", "unavailable"):
            advisory = advisory_message or monitor_message
        elif stale_frame_warning:
            advisory = "Refuel camera image appears stale"
        elif process_enabled and live_status == "In Band":
            advisory = "Level stable"
        elif process_enabled and live_status == "Low":
            advisory = "Level below target"
        elif process_enabled and live_status == "High":
            advisory = "Level above target"
        self.refuel_level_advisory_label.setText(advisory)
        self._refresh_refuel_level_chart()

    def _refresh_refuel_level_chart(self):
        bundle = getattr(self, "_refuel_level_chart_bundle", None)
        if not bundle:
            return
        valid_samples = []
        model = self.refuel_camera_model
        if model is not None and self._is_refuel_tracking_enabled():
            getter = getattr(model, "get_sample_trace", None)
            if callable(getter):
                try:
                    trace = list(getter() or [])
                    for sample in trace:
                        level = sample.get("level_px", sample.get("level")) if isinstance(sample, dict) else None
                        if level is None:
                            continue
                        if self._refuel_level_chart_full_scale_px is None and isinstance(sample, dict):
                            channel_height = sample.get("channel_height_px")
                            if channel_height is not None:
                                try:
                                    channel_height = float(channel_height)
                                    if channel_height > 0:
                                        self._refuel_level_chart_full_scale_px = channel_height
                                except Exception:
                                    pass
                        try:
                            level = float(level)
                        except Exception:
                            continue
                        sample_index = sample.get("sample_index") if isinstance(sample, dict) else None
                        try:
                            sample_index = int(sample_index)
                        except Exception:
                            sample_index = len(valid_samples) + 1
                        valid_samples.append({"sample_index": sample_index, "level_px": level})
                except Exception:
                    valid_samples = []
            if not valid_samples:
                log_getter = getattr(model, "get_level_log", None)
                if callable(log_getter):
                    try:
                        for index, level in enumerate(list(log_getter() or []), start=1):
                            if level is None:
                                continue
                            valid_samples.append({"sample_index": int(index), "level_px": float(level)})
                    except Exception:
                        valid_samples = []

        window_size = int(self.REFUEL_LEVEL_CHART_WINDOW_SAMPLES)
        visible_samples = valid_samples[-window_size:]
        points = [
            (float(index), float(sample["level_px"]))
            for index, sample in enumerate(visible_samples)
        ]
        visible_x_by_sample_index = {
            int(sample["sample_index"]): float(index)
            for index, sample in enumerate(visible_samples)
            if sample.get("sample_index") is not None
        }
        self._replace_xy_series(bundle["primary_series"], points)
        self._replace_xy_series(bundle["current_series"], points[-1:] if points else [])

        annotation_summary = {}
        if model is not None and self._is_refuel_tracking_enabled():
            annotation_summary = self._refuel_process_summary()
        active_process = annotation_summary.get("active") if isinstance(annotation_summary, dict) else None
        last_process = annotation_summary.get("last") if isinstance(annotation_summary, dict) else None
        process_for_annotations = active_process if isinstance(active_process, dict) and active_process else last_process

        def _float_or_none(value):
            if value is None:
                return None
            try:
                return float(value)
            except Exception:
                return None

        def _sample_x_or_none(value):
            if value is None:
                return None
            try:
                return visible_x_by_sample_index.get(int(value))
            except Exception:
                return None

        start_line_points = []
        end_line_points = []
        start_marker_points = []
        end_marker_points = []
        if isinstance(process_for_annotations, dict) and process_for_annotations:
            baseline_level = _float_or_none(process_for_annotations.get("baseline_level_px"))
            if baseline_level is not None:
                start_line_points = [(0.0, baseline_level), (float(window_size - 1), baseline_level)]
                start_x = _sample_x_or_none(process_for_annotations.get("baseline_sample_index"))
                if start_x is not None:
                    start_marker_points = [(start_x, baseline_level)]
            if not (isinstance(active_process, dict) and active_process):
                end_level = _float_or_none(process_for_annotations.get("end_level_px"))
                if end_level is not None:
                    end_line_points = [(0.0, end_level), (float(window_size - 1), end_level)]
                    end_x = _sample_x_or_none(process_for_annotations.get("end_sample_index"))
                    if end_x is not None:
                        end_marker_points = [(end_x, end_level)]

        self._replace_xy_series(bundle["process_start_line_series"], start_line_points)
        self._replace_xy_series(bundle["process_end_line_series"], end_line_points)
        self._replace_xy_series(bundle["process_start_marker_series"], start_marker_points)
        self._replace_xy_series(bundle["process_end_marker_series"], end_marker_points)
        bundle["axis_x"].setRange(0.0, float(window_size - 1))
        y_max = self._refuel_level_chart_full_scale_px
        if y_max is None or y_max <= 0:
            y_max = float(self.REFUEL_LEVEL_CHART_FALLBACK_HEIGHT_PX)
        bundle["axis_y"].setRange(0.0, float(y_max))

    def setup_shortcuts(self):
        """Set up keyboard shortcuts using the shortcut manager."""
        self.shortcut_manager.add_shortcut('Left', 'Move left', lambda: self.move_fraction_of_frame(-0.1,0))
        self.shortcut_manager.add_shortcut('Right', 'Move right', lambda: self.move_fraction_of_frame(0.1,0))
        self.shortcut_manager.add_shortcut('Up', 'Move up', lambda: self.move_fraction_of_frame(0,-0.1))
        self.shortcut_manager.add_shortcut('Down', 'Move down', lambda: self.move_fraction_of_frame(0,0.1))
        self.shortcut_manager.add_shortcut('Ctrl+Left', 'Move left', lambda: self.move_fraction_of_frame(-1,0))
        self.shortcut_manager.add_shortcut('Ctrl+Right', 'Move right', lambda: self.move_fraction_of_frame(1,0))
        self.shortcut_manager.add_shortcut('Ctrl+Up', 'Move up', lambda: self.move_fraction_of_frame(0,-1))
        self.shortcut_manager.add_shortcut('Ctrl+Down', 'Move down', lambda: self.move_fraction_of_frame(0,1))
        
        self.shortcut_manager.add_shortcut('k', 'Move forward', lambda: self.controller.set_relative_Y(5,manual=True))
        self.shortcut_manager.add_shortcut('j', 'Move backward', lambda: self.controller.set_relative_Y(-5,manual=True))
        self.shortcut_manager.add_shortcut('Ctrl+k', 'Move forward', lambda: self.controller.set_relative_Y(25,manual=True))
        self.shortcut_manager.add_shortcut('Ctrl+j', 'Move backward', lambda: self.controller.set_relative_Y(-25,manual=True))
        
        self.manual_flash_shortcut = self.shortcut_manager.add_shortcut('Space', "Toggle flash", self.toggle_flash)

        pressure_shortcut_specs = (
            ('1', 'Large refuel pressure decrease', 'refuel', -0.1),
            ('2', 'Small refuel pressure decrease', 'refuel', -0.01),
            ('3', 'Small refuel pressure increase', 'refuel', 0.01),
            ('4', 'Large refuel pressure increase', 'refuel', 0.1),
            ('6', 'Large print pressure decrease', 'print', -0.1),
            ('7', 'Small print pressure decrease', 'print', -0.01),
            ('8', 'Small print pressure increase', 'print', 0.01),
            ('9', 'Large print pressure increase', 'print', 0.1),
        )
        for key, description, channel, delta in pressure_shortcut_specs:
            shortcut = self.shortcut_manager.add_shortcut(
                key,
                description,
                lambda ch=channel, amount=delta: self._handle_relative_pressure_shortcut(
                    ch,
                    amount,
                ),
            )
            self._pressure_shortcuts.append(shortcut)
  
        self.shortcut_manager.add_shortcut('z','Refuel only 20', lambda: self.controller.refuel_only(20))  
        self.shortcut_manager.add_shortcut('x','Refuel only 5', lambda: self.controller.refuel_only(5))  
        self.shortcut_manager.add_shortcut('c','Print only 5', lambda: self.controller.print_only(5))
        self.shortcut_manager.add_shortcut('v','Print only 20', lambda: self.controller.print_only(20))
        self.shortcut_manager.add_shortcut('t','Print 20 droplets', lambda: self.controller.print_droplets(20))

        self.shortcut_manager.add_shortcut('Shift+7','Home Regulators', lambda: self.controller.home_regulators())

        self.shortcut_manager.add_shortcut('Esc', 'Pause Action', lambda: self.main_window.pause_machine())

    def _handle_relative_pressure_shortcut(self, channel, delta):
        if not self._printing_controls_base_available() or self._print_profile_apply_pending:
            return False
        setter_name = (
            "set_relative_refuel_pressure"
            if str(channel) == "refuel"
            else "set_relative_print_pressure"
        )
        setter = getattr(self.controller, setter_name, None)
        if not callable(setter):
            return False
        result = setter(float(delta), manual=True)
        return result is not False

    @staticmethod
    def _manual_spinbox_line_edit(spinbox):
        return spinbox.lineEdit() if hasattr(spinbox, "lineEdit") else None

    def _manual_spinbox_is_being_edited(self, spinbox):
        line_edit = self._manual_spinbox_line_edit(spinbox)
        return spinbox.hasFocus() or (line_edit is not None and line_edit.hasFocus())

    @staticmethod
    def _manual_spinbox_step_subcontrol_hit(spinbox, event):
        option = QtWidgets.QStyleOptionSpinBox()
        spinbox.initStyleOption(option)
        if hasattr(event, "position"):
            point = event.position().toPoint()
        else:
            point = event.pos()
        subcontrol = spinbox.style().hitTestComplexControl(
            QtWidgets.QStyle.CC_SpinBox,
            option,
            point,
            spinbox,
        )
        return subcontrol in (QtWidgets.QStyle.SC_SpinBoxUp, QtWidgets.QStyle.SC_SpinBoxDown)

    def _register_manual_spinbox(self, spinbox, commit_handler):
        spinbox.setKeyboardTracking(False)
        spinbox.setFocusPolicy(QtCore.Qt.StrongFocus)
        spinbox.installEventFilter(self)
        spinbox.valueChanged.connect(
            lambda value, sb=spinbox: self._handle_manual_spinbox_value_changed(sb, value)
        )
        spinbox.editingFinished.connect(
            lambda sb=spinbox: self._handle_manual_spinbox_editing_finished(sb)
        )

        self._managed_manual_spinboxes.append(spinbox)
        self._manual_spinbox_committers[spinbox] = commit_handler
        self._manual_spinbox_focus_targets[spinbox] = spinbox
        self._manual_spinbox_typed_drafts[spinbox] = False

        line_edit = self._manual_spinbox_line_edit(spinbox)
        if line_edit is not None:
            line_edit.installEventFilter(self)
            line_edit.textEdited.connect(
                lambda _text, sb=spinbox: self._mark_manual_spinbox_typed_edit(sb)
            )
            self._manual_spinbox_focus_targets[line_edit] = spinbox

    def _mark_manual_spinbox_typed_edit(self, spinbox):
        self._manual_spinbox_typed_drafts[spinbox] = True
        self._schedule_manual_focus_refresh()

    def _dispatch_manual_spinbox_value(self, spinbox):
        if DropletImagingDialog._is_calibration_busy(self):
            return
        handler = self._manual_spinbox_committers.get(spinbox)
        if handler is not None:
            handler(spinbox.value())

    def _finish_manual_spinbox_edit(self, spinbox):
        self._manual_spinbox_typed_drafts[spinbox] = False
        spinbox.clearFocus()
        self._schedule_manual_focus_refresh()

    def _handle_manual_spinbox_value_changed(self, spinbox, _value):
        if spinbox in self._manual_spinbox_syncing:
            return
        if self._manual_spinbox_typed_drafts.get(spinbox, False):
            return
        self._dispatch_manual_spinbox_value(spinbox)
        self._finish_manual_spinbox_edit(spinbox)

    def _handle_manual_spinbox_editing_finished(self, spinbox):
        if spinbox in self._manual_spinbox_syncing:
            return
        if not self._manual_spinbox_typed_drafts.get(spinbox, False):
            self._schedule_manual_focus_refresh()
            return
        spinbox.interpretText()
        self._manual_spinbox_typed_drafts[spinbox] = False
        self._dispatch_manual_spinbox_value(spinbox)
        self._finish_manual_spinbox_edit(spinbox)

    def _refresh_manual_spinbox_focus_frame(self):
        active_spinbox = next(
            (
                spinbox
                for spinbox in self._managed_manual_spinboxes
                if self._manual_spinbox_is_being_edited(spinbox)
            ),
            None,
        )
        if active_spinbox is None:
            self._manual_focus_frame_active_spinbox = None
            self.manual_edit_focus_frame.hide()
            return
        self._manual_focus_frame_active_spinbox = active_spinbox
        self.manual_edit_focus_frame.setWidget(active_spinbox)
        self.manual_edit_focus_frame.show()
        self.manual_edit_focus_frame.raise_()

    def _sync_manual_spinbox_value(self, spinbox, value, force=False):
        if isinstance(spinbox, QtWidgets.QDoubleSpinBox):
            normalized_value = round(float(value), int(spinbox.decimals()))
            current_value = round(float(spinbox.value()), int(spinbox.decimals()))
        else:
            normalized_value = int(value)
            current_value = int(spinbox.value())
        typed_drafts = getattr(self, "_manual_spinbox_typed_drafts", None)
        syncing = getattr(self, "_manual_spinbox_syncing", None)
        if typed_drafts is None or syncing is None:
            if current_value == normalized_value:
                return
            spinbox.blockSignals(True)
            try:
                spinbox.setValue(normalized_value)
            finally:
                spinbox.blockSignals(False)
            return

        if not force and (
            typed_drafts.get(spinbox, False)
            or DropletImagingDialog._manual_spinbox_is_being_edited(self, spinbox)
        ):
            return
        if current_value == normalized_value:
            return
        typed_drafts[spinbox] = False
        syncing.add(spinbox)
        spinbox.blockSignals(True)
        try:
            spinbox.setValue(normalized_value)
        finally:
            spinbox.blockSignals(False)
            syncing.discard(spinbox)

    def _register_calibration_action_button(self, action_key: str, button: QtWidgets.QPushButton, *, default_text: str | None = None):
        key = str(action_key)
        self._calibration_action_buttons.setdefault(key, []).append(button)
        self._calibration_action_defaults.setdefault(key, str(default_text or button.text()))
        button.setProperty("calibration_action_key", key)
        return button

    def _get_calibration_action_buttons(self, action_key: str):
        return list(getattr(self, "_calibration_action_buttons", {}).get(str(action_key), []))

    def _set_calibration_action_text(self, action_key: str, text: str | None = None, *, use_default: bool = False):
        key = str(action_key)
        if use_default:
            text = getattr(self, "_calibration_action_defaults", {}).get(key, "")
        if text is None:
            return
        for button in self._get_calibration_action_buttons(key):
            button.setText(str(text))

    def _set_calibration_action_enabled(self, action_key: str, enabled: bool):
        for button in self._get_calibration_action_buttons(action_key):
            button.setEnabled(bool(enabled))

    def _set_calibration_action_state(
        self,
        action_key: str,
        ready: bool,
        missing: list[str] | None = None,
        *,
        tooltip_override: str | None = None,
    ):
        for button in self._get_calibration_action_buttons(action_key):
            self._set_btn_state(
                button,
                ready,
                missing,
                tooltip_override=tooltip_override,
            )

    def _render_pending_calibration_mode_confirmation(self):
        pending = self._pending_calibration_mode_confirmation
        if not isinstance(pending, dict):
            return
        action_key = pending.get("action_key")
        if not action_key:
            return
        self._set_calibration_action_text(action_key, "Applying...")
        self._set_calibration_action_state(
            action_key,
            False,
            tooltip_override=(
                "Waiting for the machine to confirm the requested print pulse width."
            ),
        )

    @staticmethod
    def _normalize_printing_mode(value, *, fallback: str = "droplet") -> str:
        mode = str(value or "").strip().lower()
        if mode in {"droplet", "stream"}:
            return mode
        return str(fallback or "droplet")

    def _resolve_active_printer_head_printing_mode(self) -> str:
        rack_model = getattr(getattr(self, "model", None), "rack_model", None)
        if rack_model is None:
            rack_model = getattr(getattr(self.main_window, "model", None), "rack_model", None)
        if rack_model is None:
            return "droplet"

        getter = getattr(rack_model, "get_gripper_printer_head", None)
        if not callable(getter):
            return "droplet"

        try:
            printer_head = getter()
        except Exception:
            printer_head = None
        if printer_head is None:
            return "droplet"

        mode_getter = getattr(printer_head, "get_printing_mode", None)
        try:
            if callable(mode_getter):
                return self._normalize_printing_mode(mode_getter())
        except Exception:
            pass
        return self._normalize_printing_mode(getattr(printer_head, "printing_mode", None))

    def _apply_default_calibration_tab_from_printing_mode(self):
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is None:
            return
        mode = self._resolve_active_printer_head_printing_mode()
        tabs.setCurrentWidget(self.stream_tab if mode == "stream" else self.droplet_tab)

    def _refresh_calibration_tab_lock_state(self, *_args):
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is None:
            return
        if bool(getattr(self, "simulation_workflow_mode", False)):
            self._refresh_synthetic_workflow_controls()
            return
        tab_bar = tabs.tabBar()
        lock_tabs = (
            DropletImagingDialog._is_calibration_busy(self)
            or self._stream_capture_blocks_new_starts(self._get_stream_capture_state())
        )
        current_index = tabs.currentIndex()
        for idx in range(tabs.count()):
            tab_bar.setTabEnabled(idx, (not lock_tabs) or idx == current_index)

    def _build_optics_tab(self):
        layout = self.optics_tab.layout()
        layout.addWidget(self._create_lightweight_tab_section_header("Scale Bar Capture"))

        current_group = QtWidgets.QGroupBox("Current Factor")
        current_layout = QtWidgets.QVBoxLayout(current_group)
        current_layout.setContentsMargins(8, 8, 8, 8)
        current_layout.setSpacing(6)
        self.optics_current_factor_label = QtWidgets.QLabel()
        self.optics_current_factor_label.setWordWrap(True)
        self.optics_session_dir_label = QtWidgets.QLabel("Session: none")
        self.optics_session_dir_label.setWordWrap(True)
        self.optics_session_dir_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        current_layout.addWidget(self.optics_current_factor_label)
        current_layout.addWidget(self.optics_session_dir_label)
        layout.addWidget(current_group)

        setup_group = QtWidgets.QGroupBox("Session")
        setup_grid = QtWidgets.QGridLayout(setup_group)
        setup_grid.setHorizontalSpacing(8)
        setup_grid.setVerticalSpacing(6)
        self.optics_division_um_spin = QtWidgets.QDoubleSpinBox()
        self.optics_division_um_spin.setRange(0.001, 1000.0)
        self.optics_division_um_spin.setDecimals(3)
        self.optics_division_um_spin.setSingleStep(1.0)
        self.optics_division_um_spin.setSuffix(" um")
        self.optics_division_um_spin.setValue(10.0)
        self.optics_division_um_spin.valueChanged.connect(lambda *_args: self._refresh_optics_controls())
        setup_grid.addWidget(QtWidgets.QLabel("Division size:"), 0, 0)
        setup_grid.addWidget(self.optics_division_um_spin, 0, 1)

        self.optics_start_session_button = QtWidgets.QPushButton("Start Session")
        self.optics_start_session_button.clicked.connect(self.start_optics_capture_session)
        self.optics_capture_frame_button = QtWidgets.QPushButton("Capture Frame")
        self.optics_capture_frame_button.clicked.connect(self.capture_optics_frame)
        self.optics_reject_last_button = QtWidgets.QPushButton("Reject Last Frame")
        self.optics_reject_last_button.clicked.connect(self.reject_last_optics_frame)
        self.optics_analyze_button = QtWidgets.QPushButton("End Session and Analyze")
        self.optics_analyze_button.clicked.connect(self.end_and_analyze_optics_session)
        self.optics_apply_button = QtWidgets.QPushButton("Apply Result")
        self.optics_apply_button.clicked.connect(self.apply_optics_result)
        self.optics_manual_override_button = QtWidgets.QPushButton("Manual Override")
        self.optics_manual_override_button.clicked.connect(self.manual_override_optics_factor)

        setup_grid.addWidget(self.optics_start_session_button, 1, 0, 1, 2)
        setup_grid.addWidget(self.optics_capture_frame_button, 2, 0, 1, 2)
        setup_grid.addWidget(self.optics_reject_last_button, 3, 0, 1, 2)
        setup_grid.addWidget(self.optics_analyze_button, 4, 0, 1, 2)
        setup_grid.addWidget(self.optics_apply_button, 5, 0, 1, 2)
        setup_grid.addWidget(self.optics_manual_override_button, 6, 0, 1, 2)
        layout.addWidget(setup_group)

        self.optics_status_label = QtWidgets.QLabel("Ready.")
        self.optics_status_label.setWordWrap(True)
        layout.addWidget(self.optics_status_label)

        self.optics_results_text = QtWidgets.QPlainTextEdit()
        self.optics_results_text.setReadOnly(True)
        self.optics_results_text.setMaximumHeight(180)
        self.optics_results_text.setPlainText("No optics analysis has been run yet.")
        layout.addWidget(self.optics_results_text)
        layout.addStretch(1)
        self._refresh_optics_controls()

    def _optics_camera_model(self):
        return getattr(self.model, "droplet_camera_model", None)

    def _optics_current_factor(self):
        cam = self._optics_camera_model()
        getter = getattr(cam, "get_um_per_pixel", None)
        try:
            if callable(getter):
                return float(getter())
        except Exception:
            pass
        return 1.5696

    def _optics_current_source(self):
        cam = self._optics_camera_model()
        getter = getattr(cam, "get_um_per_pixel_source", None)
        try:
            if callable(getter):
                return str(getter())
        except Exception:
            pass
        return "default"

    def _optics_step_conversion_source(self):
        cam = self._optics_camera_model()
        getter = getattr(cam, "get_step_conversion_source", None)
        try:
            if callable(getter):
                return str(getter())
        except Exception:
            pass
        return "preset"

    def _set_optics_status(self, text, color=None):
        if not hasattr(self, "optics_status_label"):
            return
        self.optics_status_label.setText(str(text))
        self.optics_status_label.setStyleSheet("" if not color else f"color:{color};")

    def _set_capture_request_pending(self, pending):
        pending = bool(pending)
        if pending == bool(getattr(self, "_capture_request_pending", False)):
            return False
        self._capture_request_pending = pending
        self._refresh_manual_control_lock_state()
        self._refresh_optics_controls()
        return True

    def _record_droplet_capture_performance_marker(self, event_kind, payload=None):
        recorder = getattr(self.controller, "record_droplet_capture_performance_marker", None)
        if callable(recorder):
            try:
                return recorder(event_kind, payload if isinstance(payload, dict) else {})
            except Exception:
                return None
        return None

    def _droplet_capture_performance_diagnostics_enabled(self):
        getter = getattr(self.controller, "is_droplet_capture_performance_diagnostics_enabled", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return False

    def _install_droplet_capture_raw_attempt_filter(self):
        if bool(getattr(self, "_droplet_capture_perf_event_filter_installed", False)):
            return
        app = QApplication.instance()
        if app is None:
            return
        try:
            app.installEventFilter(self)
            self._droplet_capture_perf_event_filter_installed = True
        except Exception:
            self._droplet_capture_perf_event_filter_installed = False

    def _remove_droplet_capture_raw_attempt_filter(self):
        if not bool(getattr(self, "_droplet_capture_perf_event_filter_installed", False)):
            return
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        self._droplet_capture_perf_event_filter_installed = False

    def _event_object_belongs_to_imager(self, watched):
        current = watched
        while current is not None:
            if current is self:
                return True
            try:
                current = current.parent()
            except Exception:
                return False
        return False

    def _event_global_pos(self, event):
        getter = getattr(event, "globalPosition", None)
        if callable(getter):
            try:
                return getter().toPoint()
            except Exception:
                pass
        getter = getattr(event, "globalPos", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return None

    def _event_hits_flash_button(self, event):
        button = getattr(self, "flash_button", None)
        if button is None:
            return False
        try:
            if not self.isVisible() or not button.isVisible():
                return False
        except Exception:
            return False
        global_pos = self._event_global_pos(event)
        if global_pos is None:
            return False
        try:
            return bool(button.rect().contains(button.mapFromGlobal(global_pos)))
        except Exception:
            return False

    def _raw_trigger_attempt_state(self):
        state = self._get_droplet_capture_ui_state()
        pending = bool(state.get("pending_active", False))
        if bool(state.get("_authoritative", False)):
            self._capture_request_pending = pending
        else:
            pending = bool(pending or getattr(self, "_capture_request_pending", False))
        calibration_busy = bool(DropletImagingDialog._is_calibration_busy(self))
        dirty_shutdown = bool(self._imager_dirty_shutdown_active())
        flash_fault_latched = bool(self._is_flash_fault_latched())
        ignored_reason = None
        if calibration_busy:
            ignored_reason = "calibration_busy"
        elif pending:
            ignored_reason = "pending_capture"
        elif dirty_shutdown:
            ignored_reason = "dirty_shutdown"
        elif flash_fault_latched:
            ignored_reason = "flash_fault_latched"
        return {
            "ignored_reason": ignored_reason,
            "capture_pending": pending,
            "calibration_busy": calibration_busy,
            "dirty_shutdown": dirty_shutdown,
            "flash_fault_latched": flash_fault_latched,
            "pending_request_id": state.get("pending_request_id"),
        }

    def _trigger_manual_control_enabled_state(self):
        button_enabled = None
        shortcut_enabled = None
        button = getattr(self, "flash_button", None)
        if button is not None:
            try:
                button_enabled = bool(button.isEnabled())
            except Exception:
                button_enabled = None
        shortcut = getattr(self, "manual_flash_shortcut", None)
        if shortcut is not None:
            try:
                shortcut_enabled = bool(shortcut.isEnabled())
            except Exception:
                shortcut_enabled = None
        return button_enabled, shortcut_enabled

    def _event_auto_repeat(self, event):
        if event is None:
            return None
        auto_repeat = getattr(event, "isAutoRepeat", None)
        if callable(auto_repeat):
            try:
                return bool(auto_repeat())
            except Exception:
                return None
        return None

    def _raw_trigger_event_identity(self, source, event):
        if event is None:
            return None
        event_type = None
        key = None
        button = None
        event_timestamp = None
        try:
            event_type = int(event.type())
        except Exception:
            event_type = str(getattr(event, "type", lambda: "")())
        getter = getattr(event, "key", None)
        if callable(getter):
            try:
                key = int(getter())
            except Exception:
                key = None
        getter = getattr(event, "button", None)
        if callable(getter):
            try:
                button = int(getter())
            except Exception:
                button = None
        getter = getattr(event, "timestamp", None)
        if callable(getter):
            try:
                event_timestamp = int(getter())
            except Exception:
                event_timestamp = None
        return (
            str(source or "unknown"),
            event_type,
            key,
            button,
            event_timestamp,
            self._event_auto_repeat(event),
            id(event),
        )

    def _should_record_droplet_capture_raw_trigger_event(self, source, event):
        identity = self._raw_trigger_event_identity(source, event)
        if identity is None:
            return True
        try:
            now = time.monotonic()
        except Exception:
            now = 0.0
        previous = getattr(self, "_droplet_capture_perf_last_raw_event", None)
        if isinstance(previous, dict):
            same_event_object = previous.get("event_id") == id(event)
            previous_identity = previous.get("identity")
            previous_identity_without_object = previous.get("identity_without_object")
            identity_without_object = identity[:-1]
            elapsed_ms = max(0.0, (now - float(previous.get("monotonic", 0.0))) * 1000.0)
            if same_event_object:
                return False
            if (
                previous_identity == identity
                or previous_identity_without_object == identity_without_object
            ) and elapsed_ms <= 25.0:
                return False
        self._droplet_capture_perf_last_raw_event = {
            "identity": identity,
            "identity_without_object": identity[:-1],
            "event_id": id(event),
            "monotonic": now,
        }
        return True

    def _record_droplet_capture_raw_trigger_attempt(self, source, *, event=None, watched=None):
        if not self._droplet_capture_performance_diagnostics_enabled():
            return None
        try:
            raw_sequence = int(getattr(self, "_droplet_capture_perf_raw_sequence", 0) or 0) + 1
        except Exception:
            raw_sequence = 1
        self._droplet_capture_perf_raw_sequence = raw_sequence
        state = self._raw_trigger_attempt_state()
        button_enabled, shortcut_enabled = self._trigger_manual_control_enabled_state()
        if state.get("ignored_reason") is None and (
            button_enabled is False or shortcut_enabled is False
        ):
            state["ignored_reason"] = "manual_controls_disabled"
        payload = {
            "raw_sequence": raw_sequence,
            "source": str(source or "unknown"),
            **state,
        }
        if button_enabled is not None:
            payload["button_enabled"] = button_enabled
        if shortcut_enabled is not None:
            payload["shortcut_enabled"] = shortcut_enabled
        if event is not None:
            auto_repeat = self._event_auto_repeat(event)
            if auto_repeat is not None:
                payload["auto_repeat"] = auto_repeat
        if watched is not None:
            try:
                payload["event_target"] = type(watched).__name__
            except Exception:
                pass
        return self._record_droplet_capture_performance_marker("ui_raw_trigger_attempt", payload)

    def _record_droplet_capture_raw_trigger_attempt_from_event(self, watched, event):
        try:
            event_type = event.type()
            if event_type == QtCore.QEvent.KeyPress:
                if self._event_object_belongs_to_imager(watched) and event.key() == Qt.Key_Space:
                    source = "space_key"
                    if self._should_record_droplet_capture_raw_trigger_event(source, event):
                        self._record_droplet_capture_raw_trigger_attempt(
                            source,
                            event=event,
                            watched=watched,
                        )
            elif event_type == QtCore.QEvent.MouseButtonPress:
                button = getattr(event, "button", None)
                if callable(button) and button() == Qt.LeftButton and self._event_hits_flash_button(event):
                    source = "trigger_button_mouse"
                    if self._should_record_droplet_capture_raw_trigger_event(source, event):
                        self._record_droplet_capture_raw_trigger_attempt(
                            source,
                            event=event,
                            watched=watched,
                        )
        except Exception:
            pass

    def _get_droplet_capture_ui_state(self):
        controller = getattr(self, "controller", None)
        getter = getattr(controller, "get_droplet_capture_ui_state", None)
        if callable(getter):
            try:
                state = dict(getter() or {})
                state["_authoritative"] = True
                return state
            except Exception:
                pass
        pending_active = False
        try:
            pending_active = bool(getattr(controller, "pending_capture_active", False))
        except Exception:
            pending_active = False
        dirty_shutdown = False
        try:
            dirty_shutdown = bool(getattr(controller, "droplet_imager_dirty_shutdown", False))
        except Exception:
            dirty_shutdown = False
        return {
            "_authoritative": False,
            "pending_active": pending_active,
            "pending_request_id": None,
            "pending_context": None,
            "pending_started_monotonic": None,
            "pending_recovery_attempted": False,
            "pending_throughput_mode": False,
            "coordinator_state": "unknown",
            "last_result_status": None,
            "last_result_reason": "",
            "last_result_stale": False,
            "last_result_dirty_shutdown": False,
            "dirty_shutdown": dirty_shutdown,
        }

    def _capture_pending_for_ui(self):
        state = self._get_droplet_capture_ui_state()
        pending = bool(state.get("pending_active", False))
        if bool(state.get("_authoritative", False)):
            self._capture_request_pending = pending
            return pending
        return bool(pending or getattr(self, "_capture_request_pending", False))

    def _capture_pending_for_close(self):
        state = self._get_droplet_capture_ui_state()
        pending = bool(state.get("pending_active", False))
        if bool(state.get("_authoritative", False)):
            self._capture_request_pending = pending
            return pending
        return bool(pending or getattr(self, "_capture_request_pending", False))

    def _imager_dirty_shutdown_active(self):
        state = self._get_droplet_capture_ui_state()
        return bool(
            state.get("dirty_shutdown", False)
            or state.get("last_result_dirty_shutdown", False)
        )

    def _imager_dirty_shutdown_warning(self):
        return (
            "Droplet imager was force closed. "
            "Close and reopen the app before using the droplet imager again."
        )

    def _last_capture_rejection_indicates_flash_disarmed(self):
        controller = getattr(self, "controller", None)
        reason = str(getattr(controller, "last_capture_queue_rejection_reason", "") or "")
        if reason == "flash_disarmed":
            return True
        if reason:
            return False
        try:
            state = self._get_droplet_capture_ui_state()
            status = str(state.get("last_result_status", "") or "")
            result_reason = str(state.get("last_result_reason", "") or "")
            return status == "flash_disarmed" or result_reason == "flash_disarmed"
        except Exception:
            return False

    def _flash_session_not_armed_warning(self):
        return self.FLASH_SESSION_NOT_ARMED_WARNING

    def _show_flash_session_not_armed_warning(self, *, popup=True):
        message = self._flash_session_not_armed_warning()
        updater = getattr(self, "update_stage_and_log", None)
        if callable(updater):
            try:
                updater(message, "orange")
            except Exception:
                pass
        if popup:
            try:
                QtWidgets.QMessageBox.warning(self, "Flash Session Not Armed", message)
            except Exception:
                pass

    def _show_imager_dirty_shutdown_warning(self, *, optics=False):
        message = self._imager_dirty_shutdown_warning()
        if optics:
            try:
                self._set_optics_status(message, "red")
                return
            except Exception:
                pass
        updater = getattr(self, "update_stage_and_log", None)
        if callable(updater):
            try:
                updater(message, "red")
                return
            except Exception:
                pass
        print(message)

    def _on_droplet_capture_finished(self, *_args):
        request_id = getattr(self, "_droplet_capture_perf_last_request_id", None)
        self._record_droplet_capture_performance_marker(
            "ui_pending_cleared",
            {"request_id": request_id, "reason": "image_updated"},
        )
        self._droplet_capture_perf_last_request_id = None
        self._set_capture_request_pending(False)

    def _on_droplet_capture_failed(self, message=""):
        request_id = getattr(self, "_droplet_capture_perf_last_request_id", None)
        self._record_droplet_capture_performance_marker(
            "ui_capture_failed",
            {"request_id": request_id, "message": str(message or "")},
        )
        self._record_droplet_capture_performance_marker(
            "ui_pending_cleared",
            {"request_id": request_id, "reason": "capture_failed"},
        )
        self._droplet_capture_perf_last_request_id = None
        self._set_capture_request_pending(False)
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is not None and tabs.currentWidget() is getattr(self, "optics_tab", None):
            detail = str(message or "Camera did not return a frame.")
            self._set_optics_status(f"Capture failed: {detail}", "red")

    def _refresh_optics_controls(self):
        if not hasattr(self, "optics_start_session_button"):
            return
        active = bool(getattr(self, "_optics_session_active", False))
        capture_pending = self._capture_pending_for_ui()
        dirty_shutdown = self._imager_dirty_shutdown_active()
        flash_fault_latched = self._is_flash_fault_latched()
        analysis = getattr(self, "_optics_last_analysis", None) or {}
        summary = dict(analysis.get("summary") or {})
        if "apply_ready" in summary:
            result_ready = summary.get("status") == "ok"
            auto_apply_ok = bool(summary.get("apply_ready"))
            failed_criteria = list(summary.get("failed_criteria") or [])
        else:
            scale_summary = dict(summary)
            accepted_count = int(scale_summary.get("accepted_count") or 0)
            cv_pct = scale_summary.get("cv_pct")
            try:
                cv_pct = float(cv_pct)
            except Exception:
                cv_pct = None
            result_ready = scale_summary.get("status") == "ok"
            auto_apply_ok = bool(result_ready and accepted_count >= 5 and cv_pct is not None and cv_pct <= 2.0)
            failed_criteria = [] if auto_apply_ok else ["scale gate failed"]

        self.optics_current_factor_label.setText(
            f"Current: {self._optics_current_factor():.6f} um/pixel ({self._optics_current_source()}); "
            f"motion conversion: {self._optics_step_conversion_source()}"
        )
        session_dir = getattr(self, "_optics_session_dir", None)
        self.optics_session_dir_label.setText(f"Session: {session_dir or 'none'}")
        self.optics_start_session_button.setEnabled(not active)
        self.optics_capture_frame_button.setEnabled(
            (not capture_pending)
            and (not flash_fault_latched)
            and (not dirty_shutdown)
        )
        self.optics_reject_last_button.setEnabled(active and not capture_pending)
        self.optics_analyze_button.setEnabled(active and not capture_pending)
        self.optics_apply_button.setEnabled(auto_apply_ok)
        if result_ready and not auto_apply_ok:
            detail = ", ".join(failed_criteria) if failed_criteria else "quality gates failed"
            self.optics_apply_button.setToolTip(f"Cannot apply until optics quality gates pass: {detail}.")
        else:
            self.optics_apply_button.setToolTip("")
        self.optics_manual_override_button.setEnabled(True)

    def _write_optics_session_json(self, filename, payload):
        session_dir = getattr(self, "_optics_session_dir", None)
        if not session_dir:
            return None
        path = Path(session_dir) / filename
        try:
            path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
            return path
        except Exception as exc:
            self._set_optics_status(f"Could not write {filename}: {exc}", "red")
            return None

    def start_optics_capture_session(self):
        cam = self._optics_camera_model()
        starter = getattr(cam, "start_saving", None)
        if not callable(starter):
            self._set_optics_status("Camera saving is not available in this model.", "red")
            return
        try:
            self.set_imaging_droplets(0)
        except Exception:
            pass
        try:
            session_dir = starter(prefix="scale_bar", image_ext="png")
        except TypeError:
            session_dir = starter()
        except Exception as exc:
            self._set_optics_status(f"Could not start optics capture session: {exc}", "red")
            return

        self._optics_session_active = True
        self._optics_session_dir = session_dir
        self._optics_rejected_filenames = []
        self._optics_last_analysis = None
        self.optics_results_text.setPlainText("Capture multiple micrometer frames, reject any bad frame, then end and analyze.")
        self._set_optics_status("Optics capture session started.", "green")
        self._write_optics_session_json(
            "scale_bar_rejections.json",
            {
                "schema_version": 1,
                "rejected_filenames": [],
                "updated_at": datetime.now().isoformat(),
            },
        )
        self._refresh_optics_controls()

    def capture_optics_frame(self):
        if self._imager_dirty_shutdown_active():
            self._show_imager_dirty_shutdown_warning(optics=True)
            return
        if self._capture_pending_for_ui():
            self._set_optics_status("Capture already pending; wait for it to finish before requesting another.", "red")
            return
        active = bool(getattr(self, "_optics_session_active", False))
        checker = getattr(self.controller, "check_if_all_completed", None)
        try:
            commands_idle = bool(checker()) if callable(checker) else True
        except Exception:
            commands_idle = False
        if not commands_idle:
            self._set_optics_status(
                "Wait for all machine commands to finish before capturing an optics frame.",
                "red",
            )
            return
        try:
            if active:
                ok = self.controller.capture_droplet_image(capture_context="optics_scale_bar")
            else:
                ok = self.controller.capture_droplet_image()
        except Exception as exc:
            self._set_optics_status(f"Capture request failed: {exc}", "red")
            return
        if ok is False:
            self._set_optics_status("Capture was not queued; another capture may already be pending.", "red")
            return
        self._set_capture_request_pending(True)
        if active:
            self._set_optics_status("Capture requested.", "green")
        else:
            self._set_optics_status("Preview capture requested. Start a session when ready to save frames.", "green")

    def reject_last_optics_frame(self):
        if not getattr(self, "_optics_session_active", False):
            self._set_optics_status("Start a session before rejecting frames.", "red")
            return
        cam = self._optics_camera_model()
        getter = getattr(cam, "get_last_saved_capture", None)
        last_saved = None
        try:
            if callable(getter):
                last_saved = getter()
            else:
                last_saved = getattr(cam, "_last_saved", None)
        except Exception:
            last_saved = None
        filename = (last_saved or {}).get("filename") if isinstance(last_saved, dict) else None
        if not filename:
            self._set_optics_status("No saved frame is available to reject yet.", "red")
            return
        if filename not in self._optics_rejected_filenames:
            self._optics_rejected_filenames.append(filename)
        self._write_optics_session_json(
            "scale_bar_rejections.json",
            {
                "schema_version": 1,
                "rejected_filenames": list(self._optics_rejected_filenames),
                "updated_at": datetime.now().isoformat(),
            },
        )
        self._set_optics_status(f"Rejected {filename}.", "green")
        self._refresh_optics_controls()

    def end_and_analyze_optics_session(self):
        if not getattr(self, "_optics_session_active", False):
            self._set_optics_status("No optics session is active.", "red")
            return
        session_dir = getattr(self, "_optics_session_dir", None)
        cam = self._optics_camera_model()
        stopper = getattr(cam, "stop_saving", None)
        try:
            if callable(stopper):
                stopper()
        except Exception:
            pass
        self._optics_session_active = False

        if not session_dir:
            self._set_optics_status("No session directory is available for analysis.", "red")
            self._refresh_optics_controls()
            return

        try:
            from tools.scale_bar_conversion import analyze_scale_bar_directory

            scale_analysis = analyze_scale_bar_directory(
                session_dir,
                division_um=float(self.optics_division_um_spin.value()),
                rejected_filenames=set(self._optics_rejected_filenames),
            )
        except Exception as exc:
            self._set_optics_status(f"Scale-bar analysis failed: {exc}", "red")
            self._refresh_optics_controls()
            return

        self._write_optics_session_json("scale_bar_analysis.json", scale_analysis)
        scale_summary = dict((scale_analysis or {}).get("summary") or {})
        if scale_summary.get("status") != "ok":
            self._optics_last_analysis = scale_analysis
            self._render_optics_analysis(scale_analysis)
            self._refresh_optics_controls()
            return

        try:
            from tools.scale_bar_motion_conversion import (
                analyze_scale_bar_motion_directory,
                summarize_motion_fit_quality,
                write_debug_outputs,
            )

            motion_analysis = analyze_scale_bar_motion_directory(
                session_dir,
                rejected_filenames=set(self._optics_rejected_filenames),
            )
            motion_quality = summarize_motion_fit_quality(motion_analysis)
            motion_analysis["motion_quality"] = motion_quality
            debug_dir = Path(session_dir) / "motion_fit_summary"
            debug_summary = write_debug_outputs(
                motion_analysis,
                debug_dir,
                debug_limit=0,
                contact_limit=0,
                summary_only=True,
            )
            debug_index = str(debug_dir / "index.html")
            motion_analysis.setdefault("summary", {})["debug_index_path"] = debug_index
            motion_analysis["debug_summary"] = debug_summary
        except Exception as exc:
            self._set_optics_status(f"Motion conversion analysis failed: {exc}", "red")
            motion_analysis = {
                "schema_version": 1,
                "status": "error",
                "summary": {"status": "error", "run_directory": str(session_dir)},
                "motion_fit": {"status": "error", "error": str(exc), "fit_count": 0},
                "motion_quality": {
                    "schema_version": 1,
                    "status": "failed",
                    "apply_ready": False,
                    "failed_criteria": ["motion_analysis_failed"],
                },
            }
            motion_quality = dict(motion_analysis["motion_quality"])
            debug_index = None

        self._write_optics_session_json("scale_bar_motion_analysis.json", motion_analysis)
        analysis = self._build_combined_optics_analysis(scale_analysis, motion_analysis, motion_quality, debug_index)
        self._optics_last_analysis = analysis
        self._write_optics_session_json("optics_calibration_analysis.json", analysis)
        self._render_optics_analysis(analysis)
        self._refresh_optics_controls()

    def _scale_apply_ready(self, scale_summary):
        try:
            accepted_count = int(scale_summary.get("accepted_count") or 0)
            cv_pct = float(scale_summary.get("cv_pct"))
        except Exception:
            return False
        return bool(scale_summary.get("status") == "ok" and accepted_count >= 5 and cv_pct <= 2.0)

    def _build_combined_optics_analysis(self, scale_analysis, motion_analysis, motion_quality, debug_index):
        scale_summary = dict((scale_analysis or {}).get("summary") or {})
        motion_summary = dict((motion_analysis or {}).get("summary") or {})
        motion_fit = dict((motion_analysis or {}).get("motion_fit") or {})
        motion_quality = dict(motion_quality or {})
        scale_ready = self._scale_apply_ready(scale_summary)
        motion_ready = bool(motion_quality.get("apply_ready"))
        failed = []
        if not scale_ready:
            failed.append("scale_gate_failed")
        failed.extend(str(item) for item in (motion_quality.get("failed_criteria") or []))
        summary = {
            "schema_version": 1,
            "status": "ok" if scale_summary.get("status") == "ok" and motion_summary.get("status") == "ok" else "error",
            "apply_ready": bool(scale_ready and motion_ready),
            "failed_criteria": failed,
            "scale_apply_ready": bool(scale_ready),
            "motion_apply_ready": bool(motion_ready),
            "median_um_per_pixel": scale_summary.get("median_um_per_pixel"),
            "mean_um_per_pixel": scale_summary.get("mean_um_per_pixel"),
            "std_um_per_pixel": scale_summary.get("std_um_per_pixel"),
            "cv_pct": scale_summary.get("cv_pct"),
            "division_um": scale_summary.get("division_um"),
            "accepted_count": scale_summary.get("accepted_count"),
            "rejected_count": scale_summary.get("rejected_count"),
            "failed_count": scale_summary.get("failed_count"),
            "run_directory": scale_summary.get("run_directory"),
            "motion_fit_count": motion_fit.get("fit_count"),
            "motion_repeat_position_group_count": motion_summary.get("repeat_position_group_count"),
            "motion_rmse_2d_px": motion_fit.get("rmse_2d_px"),
            "motion_p95_2d_residual_px": motion_fit.get("p95_2d_residual_px"),
            "motion_max_2d_residual_px": motion_fit.get("max_2d_residual_px"),
            "motion_debug_index_path": debug_index or motion_summary.get("debug_index_path"),
        }
        return {
            "schema_version": 1,
            "status": "ok" if summary["apply_ready"] else "warning",
            "summary": summary,
            "scale_bar_analysis": scale_analysis,
            "motion_analysis": motion_analysis,
            "motion_quality": motion_quality,
        }

    def _render_optics_analysis(self, analysis):
        analysis = analysis or {}
        if "scale_bar_analysis" in analysis:
            summary = dict(analysis.get("summary") or {})
            scale_summary = dict((analysis.get("scale_bar_analysis") or {}).get("summary") or {})
            motion_fit = dict((analysis.get("motion_analysis") or {}).get("motion_fit") or {})
            motion_summary = dict((analysis.get("motion_analysis") or {}).get("summary") or {})
            motion_quality = dict(analysis.get("motion_quality") or {})
            lines = [
                "Measurement conversion",
                f"Median: {float(scale_summary.get('median_um_per_pixel')):.6f} um/pixel",
                f"Mean: {float(scale_summary.get('mean_um_per_pixel')):.6f} um/pixel",
                f"Std: {float(scale_summary.get('std_um_per_pixel')):.6f} um/pixel",
                f"CV: {float(scale_summary.get('cv_pct')):.3f}%",
                f"Accepted images: {int(scale_summary.get('accepted_count') or 0)}",
                f"Rejected images: {int(scale_summary.get('rejected_count') or 0)}",
                f"Failed images: {int(scale_summary.get('failed_count') or 0)}",
                "",
                "Motion conversion",
                f"Fit frames: {int(motion_fit.get('fit_count') or 0)}",
                f"Repeat groups: {int(motion_summary.get('repeat_position_group_count') or 0)}",
                f"2D RMSE: {float(motion_fit.get('rmse_2d_px') or 0.0):.3f} px",
                f"2D residual P95: {float(motion_fit.get('p95_2d_residual_px') or 0.0):.3f} px",
                f"2D residual max: {float(motion_fit.get('max_2d_residual_px') or 0.0):.3f} px",
                f"Debug report: {summary.get('motion_debug_index_path') or 'not available'}",
                f"Run directory: {scale_summary.get('run_directory')}",
            ]
            failed = list(summary.get("failed_criteria") or motion_quality.get("failed_criteria") or [])
            if bool(summary.get("apply_ready")):
                lines.append("Apply status: ready")
                self.optics_results_text.setPlainText("\n".join(lines))
                self._set_optics_status("Analysis complete. Measurement and motion calibration are ready to apply.", "green")
            else:
                lines.append(f"Apply status: blocked ({', '.join(failed) if failed else 'quality gates failed'})")
                self.optics_results_text.setPlainText("\n".join(lines))
                self._set_optics_status("Analysis complete, but apply requires measurement and motion quality gates to pass.", "red")
            return

        summary = dict(analysis.get("summary") or {})
        if summary.get("status") != "ok":
            self.optics_results_text.setPlainText(json.dumps(analysis, indent=2, default=str))
            self._set_optics_status("No valid scale-bar images were found.", "red")
            return
        lines = [
            f"Median: {float(summary.get('median_um_per_pixel')):.6f} um/pixel",
            f"Mean: {float(summary.get('mean_um_per_pixel')):.6f} um/pixel",
            f"Std: {float(summary.get('std_um_per_pixel')):.6f} um/pixel",
            f"CV: {float(summary.get('cv_pct')):.3f}%",
            f"Accepted images: {int(summary.get('accepted_count') or 0)}",
            f"Rejected images: {int(summary.get('rejected_count') or 0)}",
            f"Failed images: {int(summary.get('failed_count') or 0)}",
            f"Run directory: {summary.get('run_directory')}",
        ]
        self.optics_results_text.setPlainText("\n".join(lines))
        if int(summary.get("accepted_count") or 0) >= 5 and float(summary.get("cv_pct") or 999.0) <= 2.0:
            self._set_optics_status("Analysis complete. Result is ready to apply.", "green")
        else:
            self._set_optics_status("Analysis complete, but apply requires at least 5 valid images and CV <= 2%.", "red")

    def apply_optics_result(self):
        analysis = getattr(self, "_optics_last_analysis", None)
        if not analysis:
            self._set_optics_status("Run analysis before applying an optics result.", "red")
            return
        cam = self._optics_camera_model()
        applier = getattr(cam, "apply_optics_calibration", None)
        try:
            if callable(applier):
                applier(analysis)
            else:
                summary = dict(analysis.get("summary") or {})
                setter = getattr(cam, "set_um_per_pixel", None)
                if not callable(setter):
                    raise RuntimeError("Camera model cannot persist optics calibration.")
                setter(float(summary["median_um_per_pixel"]), source="scale_bar_calibration", summary=summary)
        except Exception as exc:
            self._set_optics_status(f"Could not apply optics calibration: {exc}", "red")
            return
        self._set_optics_status("Optics calibration applied.", "green")
        self._refresh_optics_controls()

    def manual_override_optics_factor(self):
        current = self._optics_current_factor()
        value, ok = QtWidgets.QInputDialog.getDouble(
            self,
            "Manual Optics Override",
            "Micrometers per pixel:",
            current,
            0.000001,
            10000.0,
            6,
        )
        if not ok:
            return
        response = self.main_window.popup_yes_no(
            "Apply Manual Override",
            f"Apply {float(value):.6f} um/pixel as the droplet imager optics calibration?",
        )
        if not self.main_window._is_yes_response(response):
            return
        cam = self._optics_camera_model()
        setter = getattr(cam, "set_um_per_pixel", None)
        if not callable(setter):
            self._set_optics_status("Camera model cannot persist optics calibration.", "red")
            return
        try:
            setter(
                float(value),
                source="manual_override",
                division_um=float(self.optics_division_um_spin.value()),
                run_directory=getattr(self, "_optics_session_dir", None),
            )
        except Exception as exc:
            self._set_optics_status(f"Could not apply manual override: {exc}", "red")
            return
        self._set_optics_status("Manual optics override applied.", "green")
        self._refresh_optics_controls()

    def _is_calibration_busy(self):
        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        if manager is None:
            return False

        active = getattr(manager, "activeCalibration", None)
        queue = getattr(manager, "calibration_queue", None) or []
        sweep_active = False
        if hasattr(manager, "is_pulsewidth_sweep_active"):
            try:
                sweep_active = bool(manager.is_pulsewidth_sweep_active())
            except Exception:
                sweep_active = False
        stream_busy = False
        stream_busy_getter = getattr(manager, "is_stream_gravimetric_capture_busy", None)
        if callable(stream_busy_getter):
            try:
                stream_busy = bool(stream_busy_getter())
            except Exception:
                stream_busy = False
        stream_sequence_busy = False
        stream_sequence_busy_getter = getattr(
            manager,
            "is_stream_calibration_sequence_busy",
            None,
        )
        if callable(stream_sequence_busy_getter):
            try:
                stream_sequence_busy = bool(stream_sequence_busy_getter())
            except Exception:
                stream_sequence_busy = False
        droplet_sequence_busy = False
        droplet_sequence_busy_getter = getattr(
            manager,
            "is_droplet_calibration_sequence_busy",
            None,
        )
        if callable(droplet_sequence_busy_getter):
            try:
                droplet_sequence_busy = bool(droplet_sequence_busy_getter())
            except Exception:
                droplet_sequence_busy = False
        return (
            active is not None
            or bool(queue)
            or sweep_active
            or stream_busy
            or stream_sequence_busy
            or droplet_sequence_busy
        )

    def _sync_manual_controls_from_model(self, force=False):
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.flash_duration_spinbox,
            self.model.droplet_camera_model.get_flash_duration(),
            force=force,
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.flash_delay_spinbox,
            self.model.droplet_camera_model.get_flash_delay(),
            force=force,
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.num_droplets_spinbox,
            self.model.droplet_camera_model.get_num_droplets(),
            force=force,
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.print_pulse_width_spinbox,
            self.model.machine_model.get_print_pulse_width(),
            force=force,
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.exposure_time_spinbox,
            self.model.droplet_camera_model.get_exposure_time(),
            force=force,
        )

    def _clear_manual_control_edit_state(self):
        typed_drafts = getattr(self, "_manual_spinbox_typed_drafts", {})
        for spinbox in getattr(self, "_managed_manual_spinboxes", []):
            typed_drafts[spinbox] = False
            spinbox.clearFocus()
        self._manual_focus_frame_active_spinbox = None
        if hasattr(self, "manual_edit_focus_frame"):
            self.manual_edit_focus_frame.hide()

    def _is_flash_fault_latched(self):
        getter = getattr(self.model.droplet_camera_model, "get_flash_fault_latched", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(getattr(self.model.droplet_camera_model, "flash_fault_latched", False))

    def _flash_fault_reason_text(self):
        getter = getattr(self.model.droplet_camera_model, "get_flash_fault_reason_display", None)
        if callable(getter):
            try:
                return str(getter())
            except Exception:
                pass
        raw = str(getattr(self.model.droplet_camera_model, "flash_fault_reason", "") or "").strip()
        return raw.replace("_", " ") if raw else "None"

    def _is_online_stream_calibration_active(self):
        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        active = getattr(manager, "activeCalibration", None)
        return str(getattr(active, "phase_name", "") or "") == "online_stream_calibration"

    def _get_stream_calibration_sequence_state(self):
        mgr = getattr(self.model, "calibration_manager", None)
        getter = getattr(mgr, "get_stream_calibration_sequence_state", None)
        if callable(getter):
            try:
                state = getter()
            except Exception:
                state = None
            if isinstance(state, dict):
                return state
        return {
            "status": "idle",
            "status_message": "Ready to begin stream calibration sequence.",
            "error_message": "",
            "session_id": None,
            "session_outcome": None,
        }

    def _get_droplet_calibration_sequence_state(self):
        mgr = getattr(self.model, "calibration_manager", None)
        getter = getattr(mgr, "get_droplet_calibration_sequence_state", None)
        if callable(getter):
            try:
                state = getter()
            except Exception:
                state = None
            if isinstance(state, dict):
                return state
        return {
            "status": "idle",
            "status_message": "Ready to begin droplet calibration sequence.",
            "error_message": "",
            "session_id": None,
            "session_outcome": None,
        }

    def _active_calibration_gripper_banner_state(self):
        for state in (
            self._get_droplet_calibration_sequence_state(),
            self._get_stream_calibration_sequence_state(),
        ):
            if str(state.get("status") or "idle") in {
                "pending_gripper_refresh",
                "refreshing_gripper",
            }:
                return state
        return None

    def _hide_calibration_gripper_status_banner(self):
        timer = getattr(self, "gripper_settle_banner_timer", None)
        if timer is not None:
            timer.stop()
        banner = getattr(self, "calibration_gripper_status_banner", None)
        if banner is not None:
            banner.clear()
            banner.hide()

    def _sync_calibration_gripper_status_banner(self, *_args):
        if (
            self._session_state not in {"opening", "active"}
            or self.camera_free_mode
            or self.service_mode
        ):
            self._hide_calibration_gripper_status_banner()
            return

        state = self._active_calibration_gripper_banner_state()
        if state is None:
            self._hide_calibration_gripper_status_banner()
            return

        status = str(state.get("status") or "idle")
        phase = str(state.get("gripper_phase") or "").strip().lower()
        banner = self.calibration_gripper_status_banner

        if status == "pending_gripper_refresh" or phase in {"", "closing"}:
            self.gripper_settle_banner_timer.stop()
            banner.setText("Refreshing gripper pressure…")
            banner.show()
            return

        if status != "refreshing_gripper" or phase != "settling":
            self._hide_calibration_gripper_status_banner()
            return

        try:
            deadline = float(state.get("gripper_settle_deadline_monotonic_s"))
        except (TypeError, ValueError):
            deadline = None
        if deadline is None or not math.isfinite(deadline):
            self.gripper_settle_banner_timer.stop()
            banner.setText("Waiting for gripper pressure to settle…")
            banner.show()
            return

        remaining_s = deadline - time.monotonic()
        if remaining_s <= 0.0:
            self.gripper_settle_banner_timer.stop()
            banner.setText("Gripper pressure settled — starting calibration…")
            banner.show()
            return

        remaining_tenths = max(1, int(math.ceil(remaining_s * 10.0)))
        banner.setText(
            "Gripper pressure settling — calibration starts in "
            f"{remaining_tenths / 10.0:.1f} seconds"
        )
        banner.show()
        if not self.gripper_settle_banner_timer.isActive():
            self.gripper_settle_banner_timer.start()

    @staticmethod
    def _filter_stream_calibration_sequence_missing(missing):
        ignored = {
            "Emergence time",
            "Emergence-derived nozzle center (image coords)",
        }
        return [
            str(item)
            for item in list(missing or [])
            if str(item) not in ignored
        ]

    def _recompute_online_stream_button_state(self):
        if not self._get_calibration_action_buttons("online_stream_calibration"):
            return

        if self._is_online_stream_calibration_active():
            self._set_calibration_action_state(
                "online_stream_calibration",
                True,
                tooltip_override="Stop the active online stream calibration.",
            )
            return

        readiness = dict(getattr(self, "_last_calibration_readiness", {}) or {})
        info = dict(readiness.get("online_stream_calibration", {}) or {})
        ready = bool(info.get("ready", True))
        missing = list(info.get("missing") or [])
        flash_fault_latched = self._is_flash_fault_latched()
        stream_capture_blocked = self._stream_capture_blocks_new_starts(self._get_stream_capture_state())

        if flash_fault_latched:
            self._set_calibration_action_state(
                "online_stream_calibration",
                False,
                tooltip_override="Unavailable while flash safety fault is latched.",
            )
            return
        if stream_capture_blocked:
            self._set_calibration_action_state(
                "online_stream_calibration",
                False,
                tooltip_override="Unavailable while a stream gravimetric capture session is open.",
            )
            return

        self._set_calibration_action_state("online_stream_calibration", ready, missing)

    def _recompute_stream_calibration_sequence_button_state(self):
        if not self._get_calibration_action_buttons("stream_calibrate_all"):
            return

        state = self._get_stream_calibration_sequence_state()
        status = str(state.get("status") or "idle")
        if status != "idle":
            self._set_calibration_action_text(
                "stream_calibrate_all",
                "Stop Calibration",
            )
            self._set_calibration_action_state(
                "stream_calibrate_all",
                True,
                tooltip_override="Stop the active stream calibration sequence.",
            )
            return
        self._set_calibration_action_text("stream_calibrate_all", use_default=True)

        readiness = dict(getattr(self, "_last_calibration_readiness", {}) or {})
        info = dict(readiness.get("online_stream_calibration", {}) or {})
        missing = self._filter_stream_calibration_sequence_missing(
            info.get("missing") or []
        )
        ready = len(missing) == 0
        flash_fault_latched = self._is_flash_fault_latched()
        stream_capture_blocked = self._stream_capture_blocks_new_starts(self._get_stream_capture_state())

        if flash_fault_latched:
            self._set_calibration_action_state(
                "stream_calibrate_all",
                False,
                tooltip_override="Unavailable while flash safety fault is latched.",
            )
            return
        if stream_capture_blocked:
            self._set_calibration_action_state(
                "stream_calibrate_all",
                False,
                tooltip_override="Unavailable while a stream gravimetric capture session is open.",
            )
            return

        self._set_calibration_action_state(
            "stream_calibrate_all",
            ready,
            missing,
        )

    def _recompute_droplet_calibration_sequence_button_state(self):
        if not self._get_calibration_action_buttons("calibrate_all"):
            return

        state = self._get_droplet_calibration_sequence_state()
        status = str(state.get("status") or "idle")
        if status != "idle":
            self._set_calibrate_all_pressure_mode_controls_enabled(False)
            self._set_calibration_action_text(
                "calibrate_all",
                "Stop Calibration",
            )
            self._set_calibration_action_state(
                "calibrate_all",
                True,
                tooltip_override="Stop the active droplet calibration sequence.",
            )
            return
        self._set_calibration_action_text("calibrate_all", use_default=True)

        flash_fault_latched = self._is_flash_fault_latched()
        stream_capture_blocked = self._stream_capture_blocks_new_starts(self._get_stream_capture_state())

        if flash_fault_latched:
            self._set_calibrate_all_pressure_mode_controls_enabled(False)
            self._set_calibration_action_state(
                "calibrate_all",
                False,
                tooltip_override="Unavailable while flash safety fault is latched.",
            )
            return
        if stream_capture_blocked:
            self._set_calibrate_all_pressure_mode_controls_enabled(False)
            self._set_calibration_action_state(
                "calibrate_all",
                False,
                tooltip_override="Unavailable while a stream gravimetric capture session is open.",
            )
            return

        self._set_calibrate_all_pressure_mode_controls_enabled(True)
        self._set_calibration_action_state("calibrate_all", True)

    def _set_calibrate_all_pressure_mode_controls_enabled(self, enabled: bool):
        for widget in (
            getattr(self, "calibrate_all_pressure_mode_label", None),
            getattr(self, "calibrate_all_pressure_mode_combo", None),
        ):
            if widget is not None:
                widget.setEnabled(bool(enabled))

    def _get_calibrate_all_pressure_scan_mode(self) -> str:
        combo = getattr(self, "calibrate_all_pressure_mode_combo", None)
        if combo is None:
            return "band"
        mode = str(combo.currentData() or "band")
        return mode if mode in {"band", "single_candidate"} else "band"

    def _apply_flash_safety_ui_state(self):
        fault_latched = self._is_flash_fault_latched()
        armed_getter = getattr(self.model.droplet_camera_model, "get_flash_session_armed", None)
        session_armed = bool(armed_getter()) if callable(armed_getter) else bool(
            getattr(self.model.droplet_camera_model, "flash_session_armed", False)
        )

        if fault_latched:
            self.camera_timer.stop()
            self.capturing = False
            repeat_button = getattr(self, "repeat_capture_button", None)
            if repeat_button is not None:
                repeat_button.setText("Start Repeated Capture")
            self.flash_safety_label.setText(
                "Flash safety fault latched: "
                f"{self._flash_fault_reason_text()}. Close and reopen the imager after PE8 is low."
            )
            self.flash_safety_label.setStyleSheet("color: darkred; font-weight: 600;")
        elif session_armed:
            self.flash_safety_label.setText("Flash session armed.")
            self.flash_safety_label.setStyleSheet("color: darkgreen;")
        else:
            self.flash_safety_label.setText("Flash session disarmed.")
            self.flash_safety_label.setStyleSheet("color: #555555;")

        if fault_latched:
            flash_widgets = ("flash_button", "benchmark_profile_button", "repeat_capture_button")
            for widget_name in flash_widgets:
                widget = getattr(self, widget_name, None)
                if widget is not None:
                    widget.setEnabled(False)
            for action_key in (
                "head_prime",
                "nozzle_position",
                "nozzle_focus",
                "droplet_emergence",
                "pressure_scan",
                "single_pressure_scan",
                "pressure_trajectory",
                "pressure_sweep_characterization",
                "droplet_characterization",
                "droplet_timecourse",
                "online_stream_calibration",
                "stream_calibrate_all",
                "calibrate_all",
                "pulsewidth_sweep",
            ):
                self._set_calibration_action_enabled(action_key, False)

        self._refresh_manual_control_lock_state()

    def _refresh_manual_control_lock_state(self, *_args):
        busy = DropletImagingDialog._is_calibration_busy(self)
        was_locked = getattr(self, "_manual_controls_locked", False)
        flash_fault_latched = self._is_flash_fault_latched()
        capture_pending = self._capture_pending_for_ui()
        dirty_shutdown = self._imager_dirty_shutdown_active()
        self._machine_state_ui_fingerprint = self._machine_state_ui_fingerprint_value()

        if busy and not was_locked:
            DropletImagingDialog._clear_manual_control_edit_state(self)
            DropletImagingDialog._sync_manual_controls_from_model(self, force=True)

        self._manual_controls_locked = busy
        self._refresh_individual_calibration_steps_lock_state(busy)
        enabled = (
            (not busy)
            and (not flash_fault_latched)
            and (not capture_pending)
            and (not dirty_shutdown)
        )

        manual_enabled = enabled and not bool(
            getattr(self, "simulation_workflow_mode", False)
        )
        for widget in getattr(self, "_manual_lock_widgets", ()):
            if widget is not None:
                widget.setEnabled(manual_enabled)

        if getattr(self, "manual_flash_shortcut", None) is not None:
            self.manual_flash_shortcut.setEnabled(manual_enabled)

        self._refresh_printing_controls_enabled_state()
        if bool(getattr(self, "simulation_workflow_mode", False)):
            self._refresh_synthetic_workflow_controls()
            return

        if hasattr(self, "memory_recommendation_apply_btn"):
            if busy:
                self.memory_recommendation_apply_btn.setEnabled(False)
                self.memory_recommendation_apply_btn.setToolTip("Unavailable while calibration is running.")
            elif flash_fault_latched:
                self.memory_recommendation_apply_btn.setEnabled(False)
                self.memory_recommendation_apply_btn.setToolTip("Unavailable while flash safety fault is latched.")
            elif getattr(self, "_memory_recommendation_preview", None) is not None:
                self._render_calibration_memory_recommendation(self._memory_recommendation_preview)

        if hasattr(self, "load_selected_button"):
            blocked_state = self._selected_result_action_block_state(
                busy=busy,
                capture_pending=capture_pending,
                flash_fault_latched=flash_fault_latched,
                dirty_shutdown=dirty_shutdown,
            )
            if blocked_state is not None:
                self._render_selected_result_actions_blocked(blocked_state)
            else:
                self._update_load_button_state()

        if hasattr(self, "stream_capture_group"):
            self._sync_stream_capture_panel_state()

        if hasattr(self, "capture_retention_combo"):
            self.capture_retention_combo.setEnabled(not busy)

        self._refresh_calibration_record_export_button_state()
        self._recompute_online_stream_button_state()
        self._recompute_stream_calibration_sequence_button_state()
        self._recompute_droplet_calibration_sequence_button_state()
        self._render_pending_calibration_mode_confirmation()
        self._refresh_calibration_tab_lock_state()

    def eventFilter(self, watched, event):
        self._record_droplet_capture_raw_trigger_attempt_from_event(watched, event)
        spinbox = self._manual_spinbox_focus_targets.get(watched)
        if spinbox is not None:
            if event.type() in (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut):
                self._schedule_manual_focus_refresh()
            elif watched is spinbox and event.type() == QtCore.QEvent.MouseButtonPress:
                if self._manual_spinbox_step_subcontrol_hit(spinbox, event):
                    self._manual_spinbox_typed_drafts[spinbox] = False
            elif event.type() == QtCore.QEvent.Wheel:
                self._manual_spinbox_typed_drafts[spinbox] = False
            elif event.type() == QtCore.QEvent.KeyPress and event.key() in (
                QtCore.Qt.Key_Up,
                QtCore.Qt.Key_Down,
                QtCore.Qt.Key_PageUp,
                QtCore.Qt.Key_PageDown,
            ):
                self._manual_spinbox_typed_drafts[spinbox] = False
        return super().eventFilter(watched, event)

    def move_fraction_of_frame(self, x_fraction, y_fraction):
        """
        Moves the camera frame by a fraction of the frame size.
        """
        dX, dY, dZ = self.model.droplet_camera_model.compute_move_by_fraction(x_fraction, y_fraction)
        self.controller.set_relative_coordinates(dX, dY, dZ, manual=False)

    def _set_equal_panel_widths(self):
        if not all(hasattr(self, name) for name in ("control_panel", "control_panel_scroll", "analysis_panel", "info_panel", "info_panel_scroll")):
            return

        margins = self.layout.contentsMargins()
        spacing = max(0, self.layout.spacing())
        available_width = max(
            0,
            self.width() - margins.left() - margins.right() - (2 * spacing),
        )
        control_width, info_width = _calibration_panel_widths(available_width)
        panel_widths = (control_width, info_width)
        if panel_widths == getattr(self, "_last_panel_widths", None):
            return False
        self._last_panel_widths = panel_widths

        # QScrollArea's vertical scrollbar reduces the viewport width. Keep the
        # outer column fixed and let widgetResizable size its child to that viewport.
        self.control_panel.setMinimumWidth(0)
        self.control_panel.setMaximumWidth(16777215)
        self.control_panel_scroll.setMinimumWidth(control_width)
        self.control_panel_scroll.setMaximumWidth(control_width)
        self.info_panel.setMinimumWidth(info_width)
        self.info_panel.setMaximumWidth(info_width)
        self.info_panel_scroll.setMinimumWidth(info_width)
        self.info_panel_scroll.setMaximumWidth(info_width)
        self.analysis_panel.setMinimumWidth(560)
        self.analysis_panel.setMaximumWidth(16777215)
        self.control_panel.updateGeometry()
        self.analysis_panel.updateGeometry()
        return True

    def _create_lightweight_tab_section_header(self, title):
        header = QtWidgets.QWidget()
        header_layout = QtWidgets.QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        left_divider = QtWidgets.QFrame()
        left_divider.setFrameShape(QtWidgets.QFrame.HLine)
        left_divider.setFrameShadow(QtWidgets.QFrame.Plain)
        left_divider.setStyleSheet("color: #666666;")

        label = QtWidgets.QLabel(str(title))
        label.setAlignment(QtCore.Qt.AlignCenter)
        label.setStyleSheet("color: #666666; font-weight: 600;")

        right_divider = QtWidgets.QFrame()
        right_divider.setFrameShape(QtWidgets.QFrame.HLine)
        right_divider.setFrameShadow(QtWidgets.QFrame.Plain)
        right_divider.setStyleSheet("color: #666666;")

        header_layout.addWidget(left_divider, 1)
        header_layout.addWidget(label, 0)
        header_layout.addWidget(right_divider, 1)
        return header

    def _create_collapsible_section(self, title, *, expanded=False):
        container = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(container)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(4)

        toggle = QtWidgets.QToolButton()
        toggle.setText(str(title))
        toggle.setCheckable(True)
        toggle.setChecked(bool(expanded))
        toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        toggle.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        toggle.setStyleSheet(
            "QToolButton {"
            " font-weight: 600;"
            " border: none;"
            " padding: 4px 0px;"
            " text-align: left;"
            "}"
        )

        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QGridLayout(content)
        content_layout.setContentsMargins(8, 0, 0, 0)
        content_layout.setHorizontalSpacing(8)
        content_layout.setVerticalSpacing(6)
        content.setVisible(bool(expanded))

        outer_layout.addWidget(toggle)
        outer_layout.addWidget(content)
        return container, toggle, content, content_layout

    def _set_individual_calibration_steps_expanded(self, mode, expanded):
        mode = self._normalize_printing_mode(mode)
        toggle = getattr(self, f"{mode}_individual_steps_toggle", None)
        content = getattr(self, f"{mode}_individual_steps_content", None)
        section = getattr(self, f"{mode}_individual_steps_section", None)
        page = getattr(self, f"{mode}_tab", None)
        expanded = bool(expanded)
        if content is not None:
            content.setVisible(expanded)
            content.updateGeometry()
        if toggle is not None:
            toggle.setArrowType(
                QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow
            )
        if section is not None:
            section_layout = section.layout()
            if section_layout is not None:
                section_layout.invalidate()
            section.updateGeometry()
        if page is not None:
            page_layout = page.layout()
            if page_layout is not None:
                page_layout.invalidate()
            page.updateGeometry()
        self._refresh_calibration_tabs_compact_height()

    def _refresh_calibration_tabs_compact_height(self, *_args):
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is None:
            return
        current_page = tabs.currentWidget()
        standard_pages = {
            getattr(self, "droplet_tab", None),
            getattr(self, "stream_tab", None),
        }
        if current_page not in standard_pages:
            tabs.setMaximumHeight(16777215)
            tabs.setSizePolicy(
                QtWidgets.QSizePolicy.Expanding,
                QtWidgets.QSizePolicy.Expanding,
            )
            tabs.updateGeometry()
            return

        page_layout = current_page.layout()
        if page_layout is not None:
            page_layout.activate()
        page_height = max(
            current_page.minimumSizeHint().height(),
            current_page.sizeHint().height(),
        )
        tab_chrome_height = (
            tabs.tabBar().sizeHint().height()
            + 8
        )
        tabs.setMaximumHeight(max(1, page_height + tab_chrome_height))
        tabs.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Fixed,
        )
        tabs.updateGeometry()

    def _refresh_individual_calibration_steps_lock_state(self, busy):
        busy = bool(busy)
        for mode in ("droplet", "stream"):
            toggle = getattr(self, f"{mode}_individual_steps_toggle", None)
            if toggle is None:
                continue
            toggle.setEnabled(not busy)
            toggle.setToolTip(
                "Individual calibration steps cannot be hidden while calibration is running."
                if busy
                else "Show independently runnable calibration and recovery steps."
            )

    def _get_saved_acquisition_controls_expanded(self):
        try:
            if hasattr(self, "main_window"):
                return bool(
                    getattr(
                        self.main_window,
                        "_droplet_imaging_quick_controls_expanded",
                        type(self)._quick_controls_expanded_default,
                    )
                )
        except Exception:
            pass
        return bool(type(self)._quick_controls_expanded_default)

    def _set_acquisition_controls_expanded(self, expanded):
        expanded = bool(expanded)
        if hasattr(self, "acquisition_controls_content"):
            self.acquisition_controls_content.setVisible(expanded)
        if hasattr(self, "acquisition_controls_toggle"):
            self.acquisition_controls_toggle.setArrowType(
                QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow
            )
        type(self)._quick_controls_expanded_default = expanded
        try:
            if hasattr(self, "main_window"):
                setattr(self.main_window, "_droplet_imaging_quick_controls_expanded", expanded)
        except Exception:
            pass

    def _get_saved_printing_controls_expanded(self):
        try:
            if hasattr(self, "main_window"):
                return bool(
                    getattr(
                        self.main_window,
                        "_droplet_imaging_printing_controls_expanded",
                        type(self)._printing_controls_expanded_default,
                    )
                )
        except Exception:
            pass
        return bool(type(self)._printing_controls_expanded_default)

    def _set_printing_controls_expanded(self, expanded):
        expanded = bool(expanded)
        if hasattr(self, "printing_controls_content"):
            self.printing_controls_content.setVisible(expanded)
        if hasattr(self, "printing_controls_toggle"):
            self.printing_controls_toggle.setArrowType(
                QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow
            )
        type(self)._printing_controls_expanded_default = expanded
        try:
            if hasattr(self, "main_window"):
                setattr(
                    self.main_window,
                    "_droplet_imaging_printing_controls_expanded",
                    expanded,
                )
        except Exception:
            pass

    def _get_saved_live_pressure_expanded(self):
        try:
            if hasattr(self, "main_window"):
                return bool(
                    getattr(
                        self.main_window,
                        "_droplet_imaging_live_pressure_expanded",
                        type(self)._live_pressure_expanded_default,
                    )
                )
        except Exception:
            pass
        return bool(type(self)._live_pressure_expanded_default)

    def _set_live_pressure_expanded(self, expanded):
        expanded = bool(expanded)
        if hasattr(self, "live_pressure_content"):
            self.live_pressure_content.setVisible(expanded)
        if hasattr(self, "live_pressure_toggle"):
            self.live_pressure_toggle.setArrowType(
                QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow
            )
        type(self)._live_pressure_expanded_default = expanded
        try:
            if hasattr(self, "main_window"):
                setattr(
                    self.main_window,
                    "_droplet_imaging_live_pressure_expanded",
                    expanded,
                )
        except Exception:
            pass

        timer = getattr(self, "live_pressure_render_timer", None)
        if not expanded:
            if timer is not None:
                timer.stop()
            return
        if timer is not None and self.isVisible():
            self._render_live_pressure_plot()

    def _build_live_pressure_chart(self, layout):
        self.live_pressure_chart = QtCharts.QChart()
        self.live_pressure_chart.setTheme(QtCharts.QChart.ChartThemeDark)
        self.live_pressure_chart.setBackgroundBrush(
            QBrush(self._chart_color("darker_gray", "#242424"))
        )
        self.live_pressure_chart.setMargins(QtCore.QMargins(2, 2, 2, 2))

        self.live_print_pressure_series = QtCharts.QLineSeries()
        self.live_refuel_pressure_series = QtCharts.QLineSeries()
        self.live_target_print_pressure_series = QtCharts.QLineSeries()
        self.live_target_refuel_pressure_series = QtCharts.QLineSeries()

        self.live_pressure_axis_x = QtCharts.QValueAxis()
        self.live_pressure_axis_x.setTitleText("Recent samples")
        self.live_pressure_axis_x.setLabelFormat("%.0f")
        self.live_pressure_axis_x.setRange(0.0, 99.0)
        self.live_pressure_axis_y = QtCharts.QValueAxis()
        self.live_pressure_axis_y.setTitleText("Pressure (psi)")
        self.live_pressure_axis_y.setLabelFormat("%.2f")
        self.live_pressure_axis_y.setRange(0.0, max(1.0, float(self.hw_hi)))
        self.live_pressure_chart.addAxis(self.live_pressure_axis_x, Qt.AlignBottom)
        self.live_pressure_chart.addAxis(self.live_pressure_axis_y, Qt.AlignLeft)
        for series in (
            self.live_print_pressure_series,
            self.live_refuel_pressure_series,
            self.live_target_print_pressure_series,
            self.live_target_refuel_pressure_series,
        ):
            self.live_pressure_chart.addSeries(series)
            series.attachAxis(self.live_pressure_axis_x)
            series.attachAxis(self.live_pressure_axis_y)

        self.live_pressure_plot_style = apply_pressure_plot_style(
            self.live_pressure_chart,
            (self.live_pressure_axis_x, self.live_pressure_axis_y),
            colors=self.color_dict,
            print_series=self.live_print_pressure_series,
            refuel_series=self.live_refuel_pressure_series,
            target_print_series=self.live_target_print_pressure_series,
            target_refuel_series=self.live_target_refuel_pressure_series,
        )

        self.live_pressure_chart_view = QtCharts.QChartView(self.live_pressure_chart)
        self.live_pressure_chart_view.setObjectName("livePressureChartView")
        self.live_pressure_chart_view.setRenderHint(QPainter.Antialiasing)
        self.live_pressure_chart_view.setFocusPolicy(QtCore.Qt.NoFocus)
        self.live_pressure_chart_view.setMinimumHeight(210)
        self.live_pressure_chart_view.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Fixed,
        )
        layout.addWidget(self.live_pressure_chart_view, 0, 0, 1, 2)

        self.live_pressure_render_timer = QTimer(self)
        self.live_pressure_render_timer.setSingleShot(True)
        self.live_pressure_render_timer.setInterval(
            self.LIVE_PRESSURE_RENDER_INTERVAL_MS
        )
        self.live_pressure_render_timer.timeout.connect(
            self._render_live_pressure_plot
        )

    @staticmethod
    def _finite_pressure_values(values):
        finite_values = []
        try:
            candidates = list(values)
        except Exception:
            candidates = []
        for value in candidates[-100:]:
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if np.isfinite(numeric):
                finite_values.append(numeric)
        return finite_values

    def _pressure_history(self, getter_name):
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        getter = getattr(machine_model, getter_name, None)
        if not callable(getter):
            return []
        try:
            return self._finite_pressure_values(getter())
        except Exception:
            return []

    def _live_pressure_render_allowed(self):
        section = getattr(self, "live_pressure_section", None)
        return bool(
            not self._live_pressure_closing
            and getattr(self, "live_pressure_toggle", None) is not None
            and self.live_pressure_toggle.isChecked()
            and section is not None
            and not section.isHidden()
        )

    def _request_live_pressure_render(self, *_args):
        if not self._live_pressure_render_allowed():
            return
        if not self.live_pressure_render_timer.isActive():
            self.live_pressure_render_timer.start()

    def _render_live_pressure_plot(self):
        if not self._live_pressure_render_allowed():
            return

        print_values = self._pressure_history("get_print_pressure_readings")
        refuel_values = self._pressure_history("get_refuel_pressure_readings")
        target_print = float(
            self._printing_machine_value("get_target_print_pressure", self.hw_lo)
        )
        target_refuel = float(
            self._printing_machine_value("get_target_refuel_pressure", self.hw_lo)
        )
        max_count = max(len(print_values), len(refuel_values), 1)
        last_x = float(max(0, max_count - 1))

        self.live_print_pressure_series.replace(
            [QtCore.QPointF(index, value) for index, value in enumerate(print_values)]
        )
        self.live_refuel_pressure_series.replace(
            [QtCore.QPointF(index, value) for index, value in enumerate(refuel_values)]
        )
        self.live_target_print_pressure_series.replace(
            [QtCore.QPointF(0.0, target_print), QtCore.QPointF(last_x, target_print)]
        )
        self.live_target_refuel_pressure_series.replace(
            [QtCore.QPointF(0.0, target_refuel), QtCore.QPointF(last_x, target_refuel)]
        )
        self.live_pressure_axis_x.setRange(0.0, max(1.0, last_x))

        range_values = [*print_values, *refuel_values]
        if np.isfinite(target_print):
            range_values.append(target_print)
        if np.isfinite(target_refuel):
            range_values.append(target_refuel)
        if not range_values:
            self.live_pressure_axis_y.setRange(0.0, max(1.0, float(self.hw_hi)))
            return
        low = min(range_values)
        high = max(range_values)
        span = high - low
        padding = max(0.10, span * 0.10, abs(high) * 0.02)
        lower = max(0.0, low - padding)
        upper = high + padding
        if upper <= lower:
            upper = lower + 0.10
        self.live_pressure_axis_y.setRange(lower, upper)

    def _stop_live_pressure_rendering(self):
        self._live_pressure_closing = True
        timer = getattr(self, "live_pressure_render_timer", None)
        if timer is not None:
            timer.stop()

    def _printing_machine_value(self, getter_name, fallback=0):
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        getter = getattr(machine_model, str(getter_name), None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return fallback

    def _active_printing_controls_mode(self):
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is None:
            return None
        current = tabs.currentWidget()
        if current is getattr(self, "droplet_tab", None):
            return "droplet"
        if current is getattr(self, "stream_tab", None):
            return "stream"
        return None

    @staticmethod
    def _format_print_profile_tooltip(profile):
        try:
            return (
                f"Print pressure: {float(profile['print_pressure']):.2f} psi\n"
                f"Refuel pressure: {float(profile['refuel_pressure']):.2f} psi\n"
                f"Print PW: {int(profile['print_pulse_width'])} us\n"
                f"Refuel PW: {int(profile['refuel_pulse_width'])} us"
            )
        except (KeyError, TypeError, ValueError):
            return "Invalid print profile"

    def _refresh_print_profile_options(self):
        combo = getattr(self, "print_profile_combo", None)
        mode = self._active_printing_controls_mode()
        if combo is None or mode is None:
            return
        current = combo.currentData()
        previous_mode = getattr(self, "_displayed_print_profile_mode", None)
        if previous_mode and isinstance(current, dict) and current.get("id"):
            self._selected_print_profile_ids_by_mode[previous_mode] = str(
                current["id"]
            )
        selected_id = self._selected_print_profile_ids_by_mode.get(mode)
        profiles = []
        for raw_profile in list(getattr(self.model, "print_profiles", []) or []):
            if not isinstance(raw_profile, dict):
                continue
            profile = dict(raw_profile)
            profile_mode = str(profile.get("mode") or "").strip().lower()
            if profile_mode not in {"droplet", "stream"} or profile_mode != mode:
                continue
            profiles.append(profile)

        combo.blockSignals(True)
        try:
            combo.clear()
            selected_index = -1
            for profile in profiles:
                combo.addItem(
                    str(profile.get("name") or profile.get("id") or "Profile"),
                    profile,
                )
                index = combo.count() - 1
                combo.setItemData(
                    index,
                    self._format_print_profile_tooltip(profile),
                    QtCore.Qt.ToolTipRole,
                )
                if selected_id and str(profile.get("id") or "") == selected_id:
                    selected_index = index
            if combo.count() and selected_index < 0:
                selected_index = 0
            if selected_index >= 0:
                combo.setCurrentIndex(selected_index)
        finally:
            combo.blockSignals(False)
        self._displayed_print_profile_mode = mode
        self._handle_print_profile_selection_change()

    def _selected_print_profile(self):
        combo = getattr(self, "print_profile_combo", None)
        if combo is None or combo.count() <= 0:
            return None
        profile = combo.currentData()
        return dict(profile) if isinstance(profile, dict) else None

    def _current_authoritative_print_settings(self):
        return {
            "print_pressure": float(
                self._printing_machine_value("get_target_print_pressure", 0.0)
            ),
            "refuel_pressure": float(
                self._printing_machine_value("get_target_refuel_pressure", 0.0)
            ),
            "print_pulse_width": int(
                self._printing_machine_value("get_print_pulse_width", 0)
            ),
            "refuel_pulse_width": int(
                self._printing_machine_value("get_refuel_pulse_width", 0)
            ),
        }

    def _selected_print_profile_is_loaded(self, profile):
        if not isinstance(profile, dict):
            return False
        try:
            current = self._current_authoritative_print_settings()
            return (
                abs(current["print_pressure"] - float(profile["print_pressure"]))
                <= self.PRINT_PROFILE_PRESSURE_TOLERANCE
                and abs(
                    current["refuel_pressure"] - float(profile["refuel_pressure"])
                )
                <= self.PRINT_PROFILE_PRESSURE_TOLERANCE
                and current["print_pulse_width"] == int(profile["print_pulse_width"])
                and current["refuel_pulse_width"] == int(profile["refuel_pulse_width"])
            )
        except (KeyError, TypeError, ValueError):
            return False

    def _machine_is_connected_for_printing_controls(self):
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        getter = getattr(machine_model, "is_connected", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(getattr(machine_model, "machine_connected", False))

    def _printing_controls_base_available(self):
        return bool(
            not self.result_presentation_only
            and self._active_printing_controls_mode() is not None
            and self._machine_is_connected_for_printing_controls()
            and not self._is_calibration_busy()
            and not self._is_flash_fault_latched()
            and not self._capture_pending_for_ui()
            and not self._imager_dirty_shutdown_active()
        )

    def _set_print_profile_button_state(self, text, *, enabled, color):
        button = getattr(self, "print_profile_apply_button", None)
        if button is None:
            return
        button.setText(str(text))
        button.setEnabled(bool(enabled))
        button.setProperty("profile_state", str(text).lower())
        button.setStyleSheet(f"background-color: {color}; color: white;")

    def _update_print_profile_button_state(self):
        button = getattr(self, "print_profile_apply_button", None)
        if button is None:
            return
        profile = self._selected_print_profile()
        muted = "#777777"
        accent = self.color_dict.get("light_blue", "#3b82f6")
        if profile is None:
            self._set_print_profile_button_state(
                "No Profiles", enabled=False, color=muted
            )
        elif self._print_profile_apply_pending:
            self._set_print_profile_button_state(
                "Applying...", enabled=False, color=accent
            )
        elif self._selected_print_profile_is_loaded(profile):
            self._set_print_profile_button_state("Loaded", enabled=False, color=muted)
        elif not self._printing_controls_base_available():
            self._set_print_profile_button_state("Apply", enabled=False, color=muted)
        else:
            self._set_print_profile_button_state("Apply", enabled=True, color=accent)

    def _refresh_printing_controls_enabled_state(self):
        available = self._printing_controls_base_available()
        editable = available and not self._print_profile_apply_pending
        for widget in getattr(self, "_printing_control_edit_widgets", ()):
            if widget is not None:
                widget.setEnabled(editable)
        self._update_print_profile_button_state()
        for shortcut in getattr(self, "_pressure_shortcuts", ()):
            try:
                shortcut.setEnabled(editable)
            except Exception:
                pass

    def _handle_print_profile_selection_change(self, _index=None):
        profile = self._selected_print_profile()
        mode = self._active_printing_controls_mode()
        if mode and profile and profile.get("id"):
            self._selected_print_profile_ids_by_mode[mode] = str(profile["id"])
        combo = getattr(self, "print_profile_combo", None)
        if combo is not None and combo.count() > 0:
            tooltip = combo.itemData(combo.currentIndex(), QtCore.Qt.ToolTipRole)
            combo.setToolTip(str(tooltip or ""))
        self._print_profile_apply_pending = False
        self._refresh_printing_controls_enabled_state()

    def _handle_print_profile_apply(self):
        profile = self._selected_print_profile()
        if profile is None or not self._printing_controls_base_available():
            self._refresh_printing_controls_enabled_state()
            return
        applier = getattr(self.controller, "apply_print_profile", None)
        if not callable(applier):
            self._refresh_printing_controls_enabled_state()
            return
        self._print_profile_apply_pending = True
        self._refresh_printing_controls_enabled_state()
        try:
            result = applier(
                profile,
                callback=self._handle_print_profile_apply_complete,
            )
        except Exception:
            self._print_profile_apply_pending = False
            self._refresh_printing_controls_enabled_state()
            raise
        if result is False:
            self._print_profile_apply_pending = False
            self._refresh_printing_controls_enabled_state()

    def _handle_print_profile_apply_complete(self, *_args, **_kwargs):
        QTimer.singleShot(0, self._finish_print_profile_apply)

    def _finish_print_profile_apply(self):
        self._print_profile_apply_pending = False
        self._sync_printing_controls_from_model()
        self._refresh_printing_controls_enabled_state()

    def _handle_printing_controls_transport_fault(self, _report=None):
        self._print_profile_apply_pending = False
        self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        self._sync_printing_controls_from_model(force=True)
        self._refresh_printing_controls_enabled_state()
        dialog = getattr(self, "_printer_head_cleaning_dialog", None)
        if dialog is not None:
            dialog.handle_transport_fault(_report)

    def _refresh_current_pressure_values(self, *_args):
        print_value = self._printing_machine_value("get_current_print_pressure", None)
        refuel_value = self._printing_machine_value("get_current_refuel_pressure", None)
        if hasattr(self, "current_print_pressure_value"):
            self.current_print_pressure_value.setText(
                "-- psi" if print_value is None else f"{float(print_value):.2f} psi"
            )
        if hasattr(self, "current_refuel_pressure_value"):
            self.current_refuel_pressure_value.setText(
                "-- psi" if refuel_value is None else f"{float(refuel_value):.2f} psi"
            )

    def _sync_printing_controls_from_model(self, *_args, force=False):
        self._refresh_current_pressure_values()
        values = (
            (
                getattr(self, "target_print_pressure_spinbox", None),
                self._printing_machine_value("get_target_print_pressure", self.hw_lo),
            ),
            (
                getattr(self, "target_refuel_pressure_spinbox", None),
                self._printing_machine_value("get_target_refuel_pressure", self.hw_lo),
            ),
            (
                getattr(self, "print_pulse_width_spinbox", None),
                self._printing_machine_value("get_print_pulse_width", 0),
            ),
            (
                getattr(self, "refuel_pulse_width_spinbox", None),
                self._printing_machine_value("get_refuel_pulse_width", 0),
            ),
        )
        for spinbox, value in values:
            if spinbox is not None:
                self._sync_manual_spinbox_value(spinbox, value, force=force)
        self._update_print_profile_button_state()
        self._request_live_pressure_render()

    def _refresh_printing_mode_status(self):
        label = getattr(self, "printing_mode_status_label", None)
        mode = self._active_printing_controls_mode()
        if label is None or mode is None:
            return
        head_mode = self._resolve_active_printer_head_printing_mode()
        label.setText(
            f"Workflow: {mode.title()} | Loaded head mode: {head_mode.title()}"
        )
        if mode != head_mode:
            label.setStyleSheet("color: #f59e0b; font-weight: 600;")
            label.setToolTip(
                "The selected calibration workflow differs from the saved printer-head mode. "
                "Applying a profile changes settings only."
            )
        else:
            label.setStyleSheet("")
            label.setToolTip("")

    def _on_printing_controls_tab_changed(self, *_args):
        section = getattr(self, "printing_controls_section", None)
        mode = self._active_printing_controls_mode()
        if section is not None:
            section.setVisible(mode is not None and not self.result_presentation_only)
        if mode is not None:
            self._refresh_print_profile_options()
            self._refresh_printing_mode_status()
            self._sync_printing_controls_from_model()
        self._refresh_printing_controls_enabled_state()

    def _get_saved_info_panel_section_states(self):
        states = dict(type(self)._info_panel_section_default_states)
        try:
            if hasattr(self, "main_window"):
                raw = dict(
                    getattr(
                        self.main_window,
                        "_droplet_imaging_info_panel_sections_expanded",
                        {},
                    )
                    or {}
                )
                for key in states:
                    if key in raw:
                        states[key] = bool(raw[key])
        except Exception:
            pass
        return states

    def _get_saved_info_panel_section_expanded(self, key):
        return bool(self._get_saved_info_panel_section_states().get(str(key), False))

    def _set_info_panel_section_expanded(self, key, expanded, *, content_widget=None, toggle_button=None):
        expanded = bool(expanded)
        if content_widget is not None:
            content_widget.setVisible(expanded)
        if toggle_button is not None:
            toggle_button.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        try:
            if hasattr(self, "main_window"):
                states = self._get_saved_info_panel_section_states()
                states[str(key)] = expanded
                setattr(self.main_window, "_droplet_imaging_info_panel_sections_expanded", states)
        except Exception:
            pass

    def _create_info_panel_section(self, key, title, body_widget):
        expanded = self._get_saved_info_panel_section_expanded(key)
        container = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(container)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(4)

        toggle = QtWidgets.QToolButton()
        toggle.setText(str(title))
        toggle.setCheckable(True)
        toggle.setChecked(expanded)
        toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        toggle.setArrowType(QtCore.Qt.DownArrow if expanded else QtCore.Qt.RightArrow)
        toggle.setStyleSheet(
            "QToolButton {"
            " font-weight: 600;"
            " border: none;"
            " padding: 4px 0px;"
            " text-align: left;"
            "}"
        )

        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(body_widget)
        content.setVisible(expanded)

        toggle.toggled.connect(
            lambda checked, section_key=str(key), section_content=content, section_toggle=toggle:
            self._set_info_panel_section_expanded(
                section_key,
                checked,
                content_widget=section_content,
                toggle_button=section_toggle,
            )
        )

        outer_layout.addWidget(toggle)
        outer_layout.addWidget(content)
        return container, toggle, content

    def _get_current_reagent_context_key(self):
        experiment_model = getattr(getattr(self, "model", None), "experiment_model", None)
        plan_getter = getattr(experiment_model, "get_execution_plan_snapshot", None)
        try:
            plan = plan_getter() if callable(plan_getter) else None
        except Exception:
            plan = None
        plan_context = (
            f"{getattr(plan, 'plan_id', '')}:{getattr(plan, 'plan_revision', '')}"
            if plan is not None
            else str(getattr(experiment_model, "experiment_dir_path", None) or "draft")
        )

        printer_head = self._get_loaded_printer_head()
        stock_id = None
        if printer_head is not None:
            stock_getter = getattr(printer_head, "get_stock_id", None)
            try:
                stock_id = (
                    stock_getter()
                    if callable(stock_getter)
                    else getattr(printer_head, "stock_id", None)
                )
            except Exception:
                stock_id = None
        identity_getter = getattr(experiment_model, "_printer_head_identity", None)
        try:
            printer_head_id = (
                identity_getter(printer_head)
                if callable(identity_getter)
                else None
            )
        except Exception:
            printer_head_id = None
        return (
            str(plan_context),
            str(stock_id or "__no_stock__"),
            str(printer_head_id or "__no_head__"),
        )

    def _get_saved_applied_summary_row_fingerprints(self):
        try:
            if hasattr(self, "main_window"):
                return dict(
                    getattr(
                        self.main_window,
                        "_droplet_imaging_applied_summary_rows",
                        {},
                    )
                    or {}
                )
        except Exception:
            pass
        return {}

    def _get_saved_applied_summary_row_fingerprint(self):
        record = self._get_applied_imaging_calibration_record()
        if isinstance(record, dict):
            fingerprint = record.get("source_row_fingerprint")
            if fingerprint is not None:
                return tuple(fingerprint)
        key = self._get_current_reagent_context_key()
        raw = self._get_saved_applied_summary_row_fingerprints().get(key)
        if raw is None:
            return None
        return tuple(raw)

    def _set_saved_applied_summary_row_fingerprint(self, fingerprint):
        key = self._get_current_reagent_context_key()
        try:
            if hasattr(self, "main_window"):
                mapping = self._get_saved_applied_summary_row_fingerprints()
                if fingerprint is None:
                    mapping.pop(key, None)
                else:
                    mapping[key] = tuple(fingerprint)
                setattr(self.main_window, "_droplet_imaging_applied_summary_rows", mapping)
        except Exception:
            pass

    def _sync_applied_summary_row_highlight(self):
        fingerprint = self._get_saved_applied_summary_row_fingerprint()
        if hasattr(self, "summary_table_model"):
            self.summary_table_model.set_applied_row_fingerprint(fingerprint)
        self._refresh_applied_calibration_banner()

    def _get_loaded_printer_head(self):
        try:
            rack_model = getattr(self.model, "rack_model", None)
            getter = getattr(rack_model, "get_gripper_printer_head", None)
            if callable(getter):
                return getter()
            return getattr(rack_model, "gripper_printer_head", None)
        except Exception:
            return None

    def _sync_loaded_printer_head_printing_mode(self, printing_mode) -> bool:
        mode = self._normalize_printing_mode_value(printing_mode, fallback=None)
        if mode is None:
            return False
        printer_head = self._get_loaded_printer_head()
        if printer_head is None:
            return False

        candidates = [printer_head]
        getter = getattr(printer_head, "get_stock_solution", None)
        if callable(getter):
            try:
                candidates.append(getter())
            except Exception:
                pass
        candidates.append(getattr(printer_head, "stock_solution", None))

        updated = False
        seen = set()
        for candidate in candidates:
            if candidate is None:
                continue
            identity = id(candidate)
            if identity in seen:
                continue
            seen.add(identity)
            setter = getattr(candidate, "set_printing_mode", None)
            if callable(setter):
                try:
                    setter(mode)
                    updated = True
                    continue
                except Exception:
                    pass
            if hasattr(candidate, "printing_mode"):
                try:
                    setattr(candidate, "printing_mode", mode)
                    updated = True
                except Exception:
                    pass
        return updated

    def _get_applied_imaging_calibration_record(self):
        em = getattr(self.model, "experiment_model", None)
        getter = getattr(em, "get_applied_imaging_calibration", None)
        if not callable(getter):
            return None
        try:
            return getter(printer_head=self._get_loaded_printer_head())
        except Exception:
            return None

    @staticmethod
    def _format_applied_record_value(record, key, decimals=None, suffix=""):
        value = (record or {}).get(key)
        if value in (None, ""):
            return "-"
        if decimals is None:
            return f"{value}{suffix}"
        try:
            return f"{float(value):.{decimals}f}{suffix}"
        except Exception:
            return f"{value}{suffix}"

    @staticmethod
    def _manual_refuel_status_label_from_preflight(result):
        if not isinstance(result, dict):
            return "Status unavailable"
        code = str(result.get("code") or "").strip()
        if bool(result.get("ok", False)):
            if code == "not_required":
                return "Not required"
            return "Passed"
        message = str(result.get("message") or "").strip()
        if message:
            return message
        labels = {
            "missing_refuel_check": "Required",
            "required_refuel_check": "Required",
            "deferred_refuel_check": "Deferred",
            "failed_refuel_check": "Failed",
            "unclear_refuel_check": "Unclear",
            "bypassed_refuel_check": "Bypassed",
            "stale_refuel_check": "Stale",
            "settings_unavailable": "Settings changed",
            "print_pulse_width_mismatch": "Settings changed",
            "refuel_pulse_width_mismatch": "Settings changed",
            "print_pressure_mismatch": "Settings changed",
            "refuel_pressure_mismatch": "Settings changed",
            "context_unavailable": "Status unavailable",
            "validation_unavailable": "Status unavailable",
        }
        return labels.get(code, "Status unavailable")

    def _manual_refuel_status_banner_line(self, record):
        if not self._post_apply_manual_refuel_check_is_stream(record):
            return ""
        getter = getattr(self.controller, "get_print_array_refuel_check_preflight", None)
        if not callable(getter):
            return "Manual refuel: Status unavailable"
        try:
            result = getter() or {}
        except Exception:
            result = {
                "ok": False,
                "code": "validation_unavailable",
            }
        status = self._manual_refuel_status_label_from_preflight(result)
        return f"Manual refuel: {status}"

    def _refresh_applied_calibration_status_label(self):
        self._refresh_applied_calibration_banner()

    def _refresh_applied_calibration_banner(self):
        label = getattr(self, "summary_applied_calibration_banner", None)
        if label is None:
            return
        record = self._get_applied_imaging_calibration_record()
        if not isinstance(record, dict):
            label.setText("No calibration applied to this design for the loaded stock/head.")
            color = self.color_dict.get("dark_red", "#8a0303")
            label.setStyleSheet(
                f"QLabel {{ background-color: {color}; color: white; padding: 5px; }}"
            )
            return
        run_id = record.get("run_id") or "-"
        measured = self._format_applied_record_value(record, "measured_volume_nL", 3, " nL")
        pw = self._format_applied_record_value(record, "pw_us", None, " us")
        pressure = self._format_applied_record_value(record, "pressure_psi", 3, " psi")
        text = f"Applied: Run {run_id}, {measured}, PW {pw}, {pressure}"
        manual_refuel_line = self._manual_refuel_status_banner_line(record)
        if manual_refuel_line:
            text = f"{text}\n{manual_refuel_line}"
        label.setText(text)
        color = self.color_dict.get("dark_blue", "#063f99")
        label.setStyleSheet(
            f"QLabel {{ background-color: {color}; color: white; padding: 5px; }}"
        )

    def _selected_summary_row_matches_applied(self, raw=None):
        if raw is None:
            _, raw = self._selected_summary_row()
        if not raw:
            return False
        applied = self._get_saved_applied_summary_row_fingerprint()
        if applied is None:
            return False
        if tuple(self._summary_row_fingerprint(raw)) != tuple(applied):
            return False
        policy = (getattr(self, "_bridge_preview_payload", None) or {}).get("allocation_policy")
        if policy:
            record = self._get_applied_imaging_calibration_record() or {}
            return record.get("allocation_policy") == policy
        return True

    def _set_bridge_apply_button_state(self, state, reason=None):
        button = getattr(self, "bridge_apply_btn", None)
        if button is None:
            return
        state = str(state or "unavailable").strip().lower()
        self._bridge_apply_button_state = state

        neutral_style = ""
        primary_color = self.color_dict.get("dark_blue", "#063f99")
        primary_style = f"background-color: {primary_color}; color: white;"
        experiment_model = getattr(self.model, "experiment_model", None)
        snapshot_getter = getattr(experiment_model, "get_execution_plan_snapshot", None)
        execution_plan_active = bool(
            callable(snapshot_getter) and snapshot_getter() is not None
        )
        destination = "execution plan" if execution_plan_active else "design"

        if state == "ready":
            button.setEnabled(True)
            button.setText(f"Apply selected calibration to {destination}")
            button.setToolTip(
                str(reason or f"Apply this calibration result to the experiment {destination}.")
            )
            button.setStyleSheet(primary_style)
        elif state == "applied":
            button.setEnabled(False)
            button.setText("Selected calibration is applied")
            button.setToolTip(
                str(reason or f"This calibration result is already applied to the {destination}.")
            )
            button.setStyleSheet(neutral_style)
        else:
            button.setEnabled(False)
            button.setText(f"Apply selected calibration to {destination}")
            button.setToolTip(str(reason or "Select a usable characterization result to preview a new ejection volume."))
            button.setStyleSheet(neutral_style)

    def _get_bridge_apply_eligibility(self):
        experiment_model = getattr(getattr(self, "model", None), "experiment_model", None)
        getter = getattr(
            experiment_model,
            "get_calibration_application_eligibility",
            None,
        )
        if not callable(getter):
            # Lightweight service/test models may not expose authoritative
            # execution state. Preserve their existing mutable-design behavior.
            return {
                "ok": True,
                "code": "eligibility_unavailable",
                "message": "",
                "stock_id": None,
            }
        try:
            loaded_head_getter = getattr(self, "_get_loaded_printer_head", None)
            printer_head = loaded_head_getter() if callable(loaded_head_getter) else None
            result = getter(printer_head=printer_head)
            if isinstance(result, dict) and result.get("code") == "printed_progress":
                result = getter(printer_head=printer_head, allow_recalibration=True)
        except Exception as exc:
            return {
                "ok": False,
                "code": "eligibility_unavailable",
                "message": f"Calibration application eligibility is unavailable: {exc}",
                "stock_id": None,
            }
        if not isinstance(result, dict):
            return {
                "ok": False,
                "code": "eligibility_unavailable",
                "message": "Calibration application eligibility is unavailable.",
                "stock_id": None,
            }
        return {
            "ok": bool(result.get("ok")),
            "code": str(result.get("code") or "eligibility_unavailable"),
            "message": str(result.get("message") or ""),
            "stock_id": result.get("stock_id"),
        }

    @staticmethod
    def _bridge_status_with_apply_eligibility(status, eligibility):
        text = str(status or "").strip()
        if bool((eligibility or {}).get("ok")):
            return text
        reason = str((eligibility or {}).get("message") or "").strip()
        if not reason or reason in text:
            return text
        return f"{text} {reason}".strip()

    @staticmethod
    def _bridge_volume_warning_text(volume_warning):
        warning = dict(volume_warning or {})
        if not warning:
            return ""
        count = int(warning.get("affected_row_count", 0) or 0)
        max_excess = float(warning.get("max_excess_nL", 0.0) or 0.0)
        threshold = float(warning.get("warning_threshold_nL", 0.0) or 0.0)
        row_ids = [
            str(row.get("row_id") or "").strip()
            for row in warning.get("affected_rows", [])
            if isinstance(row, dict) and str(row.get("row_id") or "").strip()
        ]
        shown = row_ids[:12]
        affected = ", ".join(shown)
        if len(row_ids) > len(shown):
            affected = f"{affected}, and {len(row_ids) - len(shown)} more"
        row_label = "row exceeds" if count == 1 else "rows exceed"
        text = (
            f"Volume warning: {count} reaction {row_label} the "
            f"{threshold:.3f} nL design threshold; maximum excess is "
            f"{max_excess:.3f} nL."
        )
        if affected:
            text = f"{text} Affected: {affected}."
        return text

    def _set_bridge_status_message(self, status, volume_warning=None):
        label = getattr(self, "bridge_status_label", None)
        if label is None:
            return
        warning_text = self._bridge_volume_warning_text(volume_warning)
        text = str(status or "").strip()
        if warning_text:
            text = f"{text} {warning_text}".strip()
            color = self.color_dict.get("orange", "#f59e0b")
            label.setStyleSheet(f"color: {color}; font-weight: 600;")
        else:
            color = self.color_dict.get(
                "muted_text",
                self.color_dict.get("light_gray", "#9ca3af"),
            )
            label.setStyleSheet(f"color: {color};")
        label.setText(text)

    def _has_applied_calibration_design_context(self):
        if bool(getattr(self, "service_mode", False)):
            return False
        em = getattr(self.model, "experiment_model", None)
        printer_head = self._get_loaded_printer_head()
        if em is None or printer_head is None:
            return False
        resolver = getattr(em, "_resolve_applied_imaging_context", None)
        if callable(resolver):
            try:
                return resolver(printer_head=printer_head) is not None
            except Exception:
                return False
        try:
            return bool(self._bridge_get_current_reagent_name())
        except Exception:
            return False

    def _should_confirm_close_without_applied_calibration(self):
        if not self._has_applied_calibration_design_context():
            return False
        if self._get_applied_imaging_calibration_record() is None:
            return True
        return (
            str(getattr(self, "_bridge_apply_button_state", "")).lower() == "ready"
            and getattr(self, "bridge_apply_btn", None) is not None
            and self.bridge_apply_btn.isEnabled()
        )

    def _close_without_applied_calibration_message(self):
        if self._get_applied_imaging_calibration_record() is None:
            return (
                "No calibration result has been applied to this design for the loaded stock/head. "
                "Exit the droplet imager anyway?"
            )
        return (
            "A different calibration result is selected and ready to apply, but it has not been applied "
            "to the design. Exit the droplet imager anyway?"
        )

    def _build_applied_imaging_calibration_payload(self, raw, measured_volume_nL, *, source_row_fingerprint=None):
        raw = dict(raw or {})
        if source_row_fingerprint is None and raw:
            source_row_fingerprint = self._summary_row_fingerprint(raw)
        machine_model = getattr(self.model, "machine_model", None)
        original_mode, applied_mode = self._bridge_result_mode_pair(raw)

        def _machine_value(getter_name):
            getter = getattr(machine_model, getter_name, None)
            if callable(getter):
                try:
                    return getter()
                except Exception:
                    return None
            return None

        return {
            "printer_head": self._get_loaded_printer_head(),
            "measured_volume_nL": measured_volume_nL,
            "pw_us": raw.get("pw_us", _machine_value("get_print_pulse_width")),
            "pressure_psi": raw.get("pressure_psi", _machine_value("get_current_print_pressure")),
            "run_id": raw.get("run_id") or raw.get("run_no"),
            "phase": raw.get("phase"),
            "timestamp": raw.get("timestamp"),
            "source_row_fingerprint": source_row_fingerprint,
            "result_id": raw.get("result_id"),
            "result_sha256": raw.get("result_sha256"),
            "process_run_id": raw.get("process_run_id"),
            "update_id": raw.get("update_id"),
            "printing_mode": applied_mode,
            "original_printing_mode": original_mode,
            "applied_printing_mode": applied_mode,
        }

    @staticmethod
    def _response_is_yes(response) -> bool:
        if isinstance(response, QtWidgets.QMessageBox.StandardButton):
            return response == QtWidgets.QMessageBox.Yes
        if isinstance(response, int):
            return response == int(QtWidgets.QMessageBox.Yes)
        if isinstance(response, str):
            normalized = response.replace("&", "").strip().lower()
            return normalized in {"yes", "y"}
        return False

    def _post_apply_manual_refuel_check_is_stream(self, applied_calibration) -> bool:
        applied_calibration = dict(applied_calibration or {})
        mode = (
            self._normalize_printing_mode_value(applied_calibration.get("printing_mode"), fallback=None)
            or self._normalize_printing_mode_value(applied_calibration.get("applied_printing_mode"), fallback=None)
        )
        return mode == "stream"

    def _post_apply_manual_refuel_prompt_message(self, completion_message):
        base = str(completion_message or "Stream calibration was applied to the design.")
        return (
            f"{base}\n\n"
            "A manual refuel check is required before stream printing. "
            "Run it now? The imager will close, the printer will move to the loading position, "
            "and the manual refuel check window will open after the move completes."
        )

    def _record_post_apply_manual_refuel_deferred(self):
        if bool(getattr(self, "simulation_workflow_mode", False)):
            recorder = getattr(self, "synthetic_deferred_refuel_callback", None)
            if not callable(recorder):
                QtWidgets.QMessageBox.warning(
                    self,
                    "Manual Refuel Check Not Deferred",
                    "The simulated deferred-outcome recorder is unavailable.",
                )
                return False
            try:
                result = recorder()
            except Exception as exc:
                result = {"ok": False, "message": str(exc)}
            if isinstance(result, dict) and result.get("ok") is False:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Manual Refuel Check Not Deferred",
                    str(result.get("message") or "Could not record the deferred check."),
                )
                return False
            return True
        recorder = getattr(self.controller, "mark_manual_refuel_check_deferred", None)
        if not callable(recorder):
            QtWidgets.QMessageBox.warning(
                self,
                "Manual Refuel Check Not Deferred",
                "The controller cannot record the deferred manual refuel check.",
            )
            return False
        try:
            result = recorder(source="post_apply_prompt")
        except Exception as exc:
            result = {
                "ok": False,
                "message": f"Could not record deferred manual refuel check: {exc}",
            }
        if isinstance(result, dict) and result.get("ok") is False:
            QtWidgets.QMessageBox.warning(
                self,
                "Manual Refuel Check Not Deferred",
                str(result.get("message") or "Could not record the deferred manual refuel check."),
            )
            return False
        return True

    def _prompt_post_apply_manual_refuel_check(self, applied_calibration, completion_message, *, settings_result=None):
        if not self._post_apply_manual_refuel_check_is_stream(applied_calibration):
            return False
        if settings_result is not None and not bool(dict(settings_result or {}).get("ok")):
            return False

        profile_name = str(getattr(getattr(self.main_window, "profile", None), "name", "") or "").lower()
        if profile_name == "legacy":
            return False

        message = self._post_apply_manual_refuel_prompt_message(completion_message)
        prompt = getattr(self.main_window, "popup_yes_no", None)
        if callable(prompt):
            response = prompt("Manual Refuel Check Required", message, parent=self)
        else:
            response = QtWidgets.QMessageBox.question(
                self,
                "Manual Refuel Check Required",
                message,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.Yes,
            )

        if not self._response_is_yes(response):
            self._record_post_apply_manual_refuel_deferred()
            return True

        launcher = getattr(self, "post_apply_manual_refuel_check_callback", None)
        if not callable(launcher):
            QtWidgets.QMessageBox.warning(
                self,
                "Manual Refuel Check Unavailable",
                "The manual refuel check launcher is not available from this calibration window.",
            )
            return True
        try:
            scheduled = launcher()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Manual Refuel Check Unavailable",
                f"Could not schedule the manual refuel check: {exc}",
            )
            return True
        if scheduled is False:
            QtWidgets.QMessageBox.warning(
                self,
                "Manual Refuel Check Not Started",
                "The manual refuel check could not be scheduled.",
            )
            return True
        self.close()
        return True

    def _apply_print_settings_for_applied_calibration(self, applied_calibration, *, run_label="-"):
        applied_calibration = dict(applied_calibration or {})
        try:
            pw = int(round(float(applied_calibration.get("pw_us"))))
            pressure = float(applied_calibration.get("pressure_psi"))
        except Exception:
            return {
                "ok": False,
                "message": "Selected calibration is missing usable PW or pressure settings.",
            }

        def _after_apply(*_):
            try:
                DropletImagingDialog._sync_manual_spinbox_value(
                    self,
                    self.print_pulse_width_spinbox,
                    pw,
                    force=True,
                )
            except Exception:
                pass
            try:
                self.update_stage_and_log(
                    f"Loaded PW {pw} us and {pressure:.3f} psi from applied calibration Run {run_label or '-'}",
                    "blue",
                )
            except Exception:
                pass

        mgr = getattr(self.model, "calibration_manager", None)
        signal = getattr(mgr, "changeSettingsRequested", None)
        if signal is not None:
            try:
                signal.emit({"print_pulse_width": pw, "print_pressure": pressure}, _after_apply)
                return {
                    "ok": True,
                    "message": f"Loaded PW {pw} us and {pressure:.3f} psi.",
                }
            except Exception:
                pass

        applied_ok = False
        try:
            if hasattr(self.controller, "set_print_pulse_width"):
                self.controller.set_print_pulse_width(pw, manual=True)
                applied_ok = True
        except Exception:
            pass
        try:
            if hasattr(self.controller, "set_absolute_print_pressure"):
                self.controller.set_absolute_print_pressure(pressure, manual=True)
                applied_ok = True
            elif hasattr(self.controller, "set_print_pressure"):
                self.controller.set_print_pressure(pressure, manual=True)
                applied_ok = True
        except Exception:
            pass

        if applied_ok:
            _after_apply()
            return {
                "ok": True,
                "message": f"Loaded PW {pw} us and {pressure:.3f} psi.",
            }
        return {
            "ok": False,
            "message": "Could not apply settings via calibration manager or controller.",
        }

    @staticmethod
    def _summary_row_fingerprint(row):
        return _summary_row_fingerprint(row)

    def _chart_color(self, key, fallback):
        return QColor(self.color_dict.get(key, fallback))

    def _make_chart_pen(self, color_key, fallback, *, width=2, style=Qt.SolidLine):
        pen = QPen(self._chart_color(color_key, fallback))
        pen.setWidth(width)
        pen.setStyle(style)
        return pen

    @staticmethod
    def _make_hollow_scatter_series(*, marker_size=9.0):
        series = QtCharts.QScatterSeries()
        series.setMarkerShape(QtCharts.QScatterSeries.MarkerShapeCircle)
        series.setMarkerSize(marker_size)
        series.setBorderColor(QColor("#ffffff"))
        series.setColor(QColor(255, 255, 255, 0))
        return series

    def _create_online_stream_chart_bundle(
        self,
        *,
        title: str,
        y_title: str,
        use_scatter_data: bool = False,
        reference_color_key: str = "orange",
        reference_fallback: str = "#f39c12",
    ):
        chart = QtCharts.QChart()
        chart.setTheme(QtCharts.QChart.ChartThemeDark)
        chart.setTitle(title)
        chart.setBackgroundBrush(QBrush(self._chart_color("darker_gray", "#242424")))
        chart.legend().hide()

        axis_x = QtCharts.QValueAxis()
        axis_x.setTitleText("Delay From Emergence (us)")
        axis_x.setLabelFormat("%.0f")
        axis_y = QtCharts.QValueAxis()
        axis_y.setTitleText(y_title)
        axis_y.setLabelFormat("%.2f")
        chart.addAxis(axis_x, Qt.AlignBottom)
        chart.addAxis(axis_y, Qt.AlignLeft)

        if use_scatter_data:
            primary_series = self._make_hollow_scatter_series()
            secondary_series = self._make_hollow_scatter_series()
        else:
            primary_series = QtCharts.QLineSeries()
            primary_series.setPen(self._make_chart_pen("light_blue", "#6fb6ff", width=2))
            secondary_series = QtCharts.QLineSeries()
            secondary_series.setPen(self._make_chart_pen("teal", "#2aa198", width=2, style=Qt.DashLine))
        current_series = QtCharts.QScatterSeries()
        current_series.setMarkerSize(11.0)
        current_series.setBorderColor(self._chart_color("light_gray", "#cfd8dc"))
        current_series.setColor(self._chart_color("green", "#2ecc71"))
        reference_series = QtCharts.QLineSeries()
        reference_series.setPen(self._make_chart_pen(reference_color_key, reference_fallback, width=2))
        marker_series = QtCharts.QLineSeries()
        marker_series.setPen(self._make_chart_pen("yellow", "#f1c40f", width=2, style=Qt.DashLine))
        root_trace_series = QtCharts.QLineSeries()
        root_trace_series.setPen(self._make_chart_pen("light_gray", "#cfd8dc", width=1, style=Qt.DotLine))
        manual_preview_series = QtCharts.QLineSeries()
        manual_preview_series.setPen(self._make_chart_pen("magenta", "#ff4fd8", width=2, style=Qt.DashLine))
        segmented_fit_series = QtCharts.QLineSeries()
        segmented_fit_series.setPen(self._make_chart_pen("purple", "#d946ef", width=2))
        segmented_marker_series = QtCharts.QLineSeries()
        segmented_marker_series.setPen(self._make_chart_pen("green", "#2ecc71", width=2, style=Qt.DashLine))
        segmented_knee_series = QtCharts.QLineSeries()
        segmented_knee_series.setPen(self._make_chart_pen("gray", "#9ca3af", width=1, style=Qt.DotLine))
        segmented_second_knee_series = QtCharts.QLineSeries()
        segmented_second_knee_series.setPen(self._make_chart_pen("gray", "#9ca3af", width=1, style=Qt.DotLine))
        segmented_bracket_left_series = QtCharts.QLineSeries()
        segmented_bracket_left_series.setPen(self._make_chart_pen("gray", "#9ca3af", width=1, style=Qt.DashDotLine))
        segmented_bracket_right_series = QtCharts.QLineSeries()
        segmented_bracket_right_series.setPen(self._make_chart_pen("gray", "#9ca3af", width=1, style=Qt.DashDotLine))

        for series in (
            primary_series,
            secondary_series,
            current_series,
            reference_series,
            marker_series,
            root_trace_series,
            manual_preview_series,
            segmented_fit_series,
            segmented_marker_series,
            segmented_knee_series,
            segmented_second_knee_series,
            segmented_bracket_left_series,
            segmented_bracket_right_series,
        ):
            chart.addSeries(series)
            series.attachAxis(axis_x)
            series.attachAxis(axis_y)

        view = QtCharts.QChartView(chart)
        view.setRenderHint(QPainter.Antialiasing)
        view.setFocusPolicy(QtCore.Qt.NoFocus)
        view.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

        return {
            "chart": chart,
            "view": view,
            "axis_x": axis_x,
            "axis_y": axis_y,
            "primary_series": primary_series,
            "secondary_series": secondary_series,
            "current_series": current_series,
            "reference_series": reference_series,
            "marker_series": marker_series,
            "root_trace_series": root_trace_series,
            "manual_preview_series": manual_preview_series,
            "segmented_fit_series": segmented_fit_series,
            "segmented_marker_series": segmented_marker_series,
            "segmented_knee_series": segmented_knee_series,
            "segmented_second_knee_series": segmented_second_knee_series,
            "segmented_bracket_left_series": segmented_bracket_left_series,
            "segmented_bracket_right_series": segmented_bracket_right_series,
        }

    @staticmethod
    def _replace_xy_series(series, points):
        series.clear()
        for x_value, y_value in list(points or []):
            series.append(float(x_value), float(y_value))

    def _set_online_stream_axis_range(self, axis_x, axis_y, *, xs, ys):
        x_values = [float(value) for value in list(xs or [])]
        y_values = [float(value) for value in list(ys or [])]

        if x_values:
            x_min = min(x_values)
            x_max = max(x_values)
            if x_min == x_max:
                x_pad = max(1.0, abs(x_min) * 0.10)
            else:
                x_pad = max(1.0, (x_max - x_min) * 0.08)
            axis_x.setRange(float(x_min - x_pad), float(x_max + x_pad))
        else:
            axis_x.setRange(0.0, 1.0)

        if y_values:
            y_min = min(y_values)
            y_max = max(y_values)
            if y_min == y_max:
                y_pad = max(0.5, abs(y_min) * 0.10 if y_min else 0.5)
            else:
                y_pad = max(0.5, (y_max - y_min) * 0.12)
            axis_y.setRange(float(min(0.0, y_min - y_pad)), float(y_max + y_pad))
        else:
            axis_y.setRange(0.0, 1.0)

    def _clear_online_stream_chart_bundle(self, bundle):
        for key in (
            "primary_series",
            "secondary_series",
            "current_series",
            "reference_series",
            "marker_series",
            "root_trace_series",
            "manual_preview_series",
            "segmented_fit_series",
            "segmented_marker_series",
            "segmented_knee_series",
            "segmented_second_knee_series",
            "segmented_bracket_left_series",
            "segmented_bracket_right_series",
        ):
            bundle[key].clear()
        bundle["axis_x"].setRange(0.0, 1.0)
        bundle["axis_y"].setRange(0.0, 1.0)

    def _reset_online_stream_debug_view(self, *, hide=True):
        if hasattr(self, "_online_stream_flow_chart_bundle"):
            self._clear_online_stream_chart_bundle(self._online_stream_flow_chart_bundle)
        if hasattr(self, "_online_stream_tail_chart_bundle"):
            self._clear_online_stream_chart_bundle(self._online_stream_tail_chart_bundle)
        self._online_stream_debug_active = False
        self._last_online_stream_tail_plot = {}
        self._online_stream_tail_committed_start_us = None
        self._online_stream_tail_override_preview_x_us = None
        if hasattr(self, "online_stream_tail_override_panel"):
            self.online_stream_tail_override_panel.hide()
            self._set_online_stream_tail_override_buttons()
        if hide:
            self._set_online_stream_debug_layout_active(False)

    def _set_online_stream_debug_layout_active(self, active):
        layout = getattr(self, "analysis_layout", None)
        plot_container = getattr(self, "online_stream_plot_container", None)
        if layout is None or plot_container is None:
            return

        active = bool(active)
        plot_container.setVisible(active)
        layout.setStretch(
            int(getattr(self, "_analysis_image_layout_index", 0)),
            1,
        )
        layout.setStretch(
            int(getattr(self, "_analysis_stream_plot_layout_index", 1)),
            1 if active else 0,
        )
        layout.setStretch(
            int(getattr(self, "_analysis_bottom_spacer_index", 2)),
            0 if active else 1,
        )
        layout.invalidate()
        plot_container.updateGeometry()
        analysis_panel = getattr(self, "analysis_panel", None)
        if analysis_panel is not None:
            analysis_panel.updateGeometry()

    def _update_online_stream_flow_chart(self, flow_plot: dict | None):
        plot = dict(flow_plot or {})
        bundle = self._online_stream_flow_chart_bundle
        point_rows = [dict(row or {}) for row in list(plot.get("points") or [])]
        committed_points = [
            (float(row["x_us"]), float(row["y_nl"]))
            for row in point_rows
            if row.get("x_us") is not None and row.get("y_nl") is not None and not bool(row.get("provisional"))
        ]
        provisional_points = [
            (float(row["x_us"]), float(row["y_nl"]))
            for row in point_rows
            if row.get("x_us") is not None and row.get("y_nl") is not None and bool(row.get("provisional"))
        ]
        current_point = dict(plot.get("current_frame_point") or {})
        current_points = []
        if current_point.get("x_us") is not None and current_point.get("y_nl") is not None:
            current_points = [(float(current_point["x_us"]), float(current_point["y_nl"]))]
            current_color = self._chart_color(
                "green" if bool(current_point.get("accepted")) else "dark_red",
                "#2ecc71" if bool(current_point.get("accepted")) else "#c0392b",
            )
            bundle["current_series"].setColor(current_color)
            bundle["current_series"].setBorderColor(current_color)

        fit = dict(plot.get("fit") or {})
        fit_points = []
        if (
            fit.get("x_start_us") is not None
            and fit.get("x_end_us") is not None
            and fit.get("slope_nl_per_us") is not None
            and fit.get("intercept_nl") is not None
        ):
            x_start = float(fit["x_start_us"])
            x_end = float(fit["x_end_us"])
            slope = float(fit["slope_nl_per_us"])
            intercept = float(fit["intercept_nl"])
            fit_points = [
                (x_start, intercept + (slope * x_start)),
                (x_end, intercept + (slope * x_end)),
            ]

        self._replace_xy_series(bundle["primary_series"], committed_points)
        self._replace_xy_series(bundle["secondary_series"], provisional_points)
        self._replace_xy_series(bundle["current_series"], current_points)
        self._replace_xy_series(bundle["reference_series"], fit_points)
        self._replace_xy_series(bundle["marker_series"], [])
        self._replace_xy_series(bundle["root_trace_series"], [])
        self._replace_xy_series(bundle["manual_preview_series"], [])

        all_xs = [x for x, _ in committed_points + provisional_points + current_points + fit_points]
        all_ys = [y for _, y in committed_points + provisional_points + current_points + fit_points]
        self._set_online_stream_axis_range(bundle["axis_x"], bundle["axis_y"], xs=all_xs, ys=all_ys)

    def _update_online_stream_tail_chart(self, tail_plot: dict | None):
        plot = dict(tail_plot or {})
        bundle = self._online_stream_tail_chart_bundle
        scout_points = [
            (float(row["x_us"]), float(row["y_px"]))
            for row in list(plot.get("scout_points") or [])
            if dict(row or {}).get("x_us") is not None and dict(row or {}).get("y_px") is not None
        ]
        backtrack_points = [
            (float(row["x_us"]), float(row["y_px"]))
            for row in list(plot.get("backtrack_points") or [])
            if dict(row or {}).get("x_us") is not None and dict(row or {}).get("y_px") is not None
        ]
        root_window_points = [
            (float(row["x_us"]), float(row["y_px"]))
            for row in list(plot.get("root_window_points") or [])
            if dict(row or {}).get("x_us") is not None and dict(row or {}).get("y_px") is not None
        ]
        current_point = dict(plot.get("current_frame_point") or {})
        current_points = []
        if current_point.get("x_us") is not None and current_point.get("y_px") is not None:
            current_points = [(float(current_point["x_us"]), float(current_point["y_px"]))]
            current_color = self._chart_color(
                "green" if bool(current_point.get("accepted")) else "dark_red",
                "#2ecc71" if bool(current_point.get("accepted")) else "#c0392b",
            )
            bundle["current_series"].setColor(current_color)
            bundle["current_series"].setBorderColor(current_color)

        baseline_width_px = plot.get("baseline_width_px")
        tail_start_x_us = plot.get("tail_start_x_us")
        segmented_tail = dict(plot.get("segmented_tail") or {})
        segmented_status = str(segmented_tail.get("status") or "")
        segmented_fit_points = [
            (float(row["delay_from_emergence_us"]), float(row["fitted_width_px"]))
            for row in list(segmented_tail.get("fit_points") or [])
            if dict(row or {}).get("delay_from_emergence_us") is not None
            and dict(row or {}).get("fitted_width_px") is not None
        ]
        segmented_start_x_us = segmented_tail.get("tail_start_delay_from_emergence_us")
        segmented_knee_x_us = segmented_tail.get("knee_delay_from_emergence_us")
        segmented_second_knee_x_us = segmented_tail.get("second_knee_delay_from_emergence_us")
        segmented_bracket_left_x_us = None
        segmented_bracket_right_x_us = None
        if str(segmented_tail.get("tail_start_source") or "") == "three_two_midpoint":
            segmented_bracket_left_x_us = segmented_tail.get("three_break_tail_start_delay_from_emergence_us")
            segmented_bracket_right_x_us = segmented_tail.get("two_break_tail_start_delay_from_emergence_us")

        all_xs = [x for x, _ in scout_points + backtrack_points + current_points + segmented_fit_points]
        all_xs.extend([x for x, _ in root_window_points])
        if tail_start_x_us is not None:
            all_xs.append(float(tail_start_x_us))
        preview_tail_start_x_us = getattr(self, "_online_stream_tail_override_preview_x_us", None)
        if preview_tail_start_x_us is not None:
            all_xs.append(float(preview_tail_start_x_us))
        for guide_x in (
            segmented_start_x_us,
            segmented_knee_x_us,
            segmented_second_knee_x_us,
            segmented_bracket_left_x_us,
            segmented_bracket_right_x_us,
        ):
            if guide_x is not None:
                all_xs.append(float(guide_x))
        all_ys = [y for _, y in scout_points + backtrack_points + current_points + segmented_fit_points]
        all_ys.extend([y for _, y in root_window_points])
        if baseline_width_px is not None:
            all_ys.append(float(baseline_width_px))

        self._set_online_stream_axis_range(bundle["axis_x"], bundle["axis_y"], xs=all_xs, ys=all_ys)

        x_min = bundle["axis_x"].min()
        x_max = bundle["axis_x"].max()
        y_min = bundle["axis_y"].min()
        y_max = bundle["axis_y"].max()

        baseline_points = []
        if baseline_width_px is not None:
            baseline_points = [(x_min, float(baseline_width_px)), (x_max, float(baseline_width_px))]
        tail_start_points = []
        if tail_start_x_us is not None:
            tail_start_points = [(float(tail_start_x_us), y_min), (float(tail_start_x_us), y_max)]
        def _vertical_guide(x_value):
            if x_value is None:
                return []
            return [(float(x_value), y_min), (float(x_value), y_max)]

        self._replace_xy_series(bundle["primary_series"], scout_points)
        self._replace_xy_series(bundle["secondary_series"], backtrack_points)
        self._replace_xy_series(bundle["current_series"], current_points)
        self._replace_xy_series(bundle["reference_series"], baseline_points)
        self._replace_xy_series(bundle["marker_series"], tail_start_points)
        self._replace_xy_series(bundle["root_trace_series"], root_window_points)
        self._replace_xy_series(bundle["manual_preview_series"], _vertical_guide(preview_tail_start_x_us))
        self._replace_xy_series(bundle["segmented_fit_series"], segmented_fit_points)
        self._replace_xy_series(bundle["segmented_marker_series"], _vertical_guide(segmented_start_x_us))
        self._replace_xy_series(bundle["segmented_knee_series"], _vertical_guide(segmented_knee_x_us))
        self._replace_xy_series(bundle["segmented_second_knee_series"], _vertical_guide(segmented_second_knee_x_us))
        self._replace_xy_series(bundle["segmented_bracket_left_series"], _vertical_guide(segmented_bracket_left_x_us))
        self._replace_xy_series(bundle["segmented_bracket_right_series"], _vertical_guide(segmented_bracket_right_x_us))

        title = "Attached Width vs Time"
        if segmented_status == "running":
            title = f"{title} | segmented fit running..."
        elif segmented_start_x_us is not None:
            runtime_label = "-" if tail_start_x_us is None else f"{float(tail_start_x_us):.0f}"
            segmented_label = f"{float(segmented_start_x_us):.0f}"
            title = f"{title} | runtime {runtime_label} us | segmented {segmented_label} us"
            segmented_window_step = segmented_tail.get("segmented_tail_source_window_step_index")
            if segmented_window_step is not None:
                title = f"{title} | segmented window step={int(segmented_window_step)}"
            runtime_volume = segmented_tail.get("runtime_predicted_volume_nl")
            segmented_volume = segmented_tail.get("predicted_volume_nl")
            volume_parts = []
            if runtime_volume is not None:
                volume_parts.append(f"runtime vol {float(runtime_volume):.4g} nL")
            if segmented_volume is not None:
                volume_parts.append(f"segmented vol {float(segmented_volume):.4g} nL")
            if volume_parts:
                title = f"{title} | " + " | ".join(volume_parts)
        trace_window_step = plot.get("width_trace_source_window_step_index")
        if trace_window_step is not None:
            title = f"{title} | trace window step={int(trace_window_step)}"
        if preview_tail_start_x_us is not None:
            title = f"{title} | preview {float(preview_tail_start_x_us):.0f} us"
        bundle["chart"].setTitle(title)

    @staticmethod
    def _online_stream_tail_start_int(value):
        try:
            return int(value)
        except Exception:
            return None

    def _set_online_stream_tail_override_buttons(self):
        committed = self._online_stream_tail_start_int(
            getattr(self, "_online_stream_tail_committed_start_us", None)
        )
        available = bool(getattr(self, "_online_stream_tail_override_available", False))
        changed = committed is not None and int(self.online_stream_tail_start_spinbox.value()) != int(committed)
        self.online_stream_tail_apply_button.setEnabled(bool(available and changed))
        self.online_stream_tail_reset_button.setEnabled(bool(committed is not None and changed))

    def _sync_online_stream_tail_override_controls(self, tail_plot: dict | None):
        plot = dict(tail_plot or {})
        committed = self._online_stream_tail_start_int(plot.get("tail_start_x_us"))
        available = bool(plot.get("tail_override_available", False))
        self._online_stream_tail_override_available = bool(available and committed is not None)
        if committed is None:
            self._online_stream_tail_committed_start_us = None
            self._online_stream_tail_override_preview_x_us = None
            self.online_stream_tail_override_panel.hide()
            self._set_online_stream_tail_override_buttons()
            return

        self.online_stream_tail_override_panel.show()
        self.online_stream_tail_override_panel.setEnabled(bool(self._online_stream_tail_override_available))
        if self._online_stream_tail_start_int(getattr(self, "_online_stream_tail_committed_start_us", None)) != committed:
            self._online_stream_tail_override_controls_updating = True
            try:
                self.online_stream_tail_start_spinbox.setValue(int(committed))
            finally:
                self._online_stream_tail_override_controls_updating = False
            self._online_stream_tail_override_preview_x_us = None
        self._online_stream_tail_committed_start_us = int(committed)
        if int(self.online_stream_tail_start_spinbox.value()) == int(committed):
            self._online_stream_tail_override_preview_x_us = None
        self._set_online_stream_tail_override_buttons()

    def _on_online_stream_tail_override_spin_changed(self, value):
        if bool(getattr(self, "_online_stream_tail_override_controls_updating", False)):
            return
        committed = self._online_stream_tail_start_int(
            getattr(self, "_online_stream_tail_committed_start_us", None)
        )
        if committed is None:
            self._online_stream_tail_override_preview_x_us = None
        else:
            value = int(value)
            self._online_stream_tail_override_preview_x_us = None if value == int(committed) else int(value)
        self._set_online_stream_tail_override_buttons()
        if getattr(self, "_last_online_stream_tail_plot", None):
            self._update_online_stream_tail_chart(self._last_online_stream_tail_plot)

    def reset_online_stream_tail_start_override(self):
        committed = self._online_stream_tail_start_int(
            getattr(self, "_online_stream_tail_committed_start_us", None)
        )
        if committed is None:
            return
        self._online_stream_tail_override_controls_updating = True
        try:
            self.online_stream_tail_start_spinbox.setValue(int(committed))
        finally:
            self._online_stream_tail_override_controls_updating = False
        self._online_stream_tail_override_preview_x_us = None
        self._set_online_stream_tail_override_buttons()
        if getattr(self, "_last_online_stream_tail_plot", None):
            self._update_online_stream_tail_chart(self._last_online_stream_tail_plot)

    def apply_online_stream_tail_start_override(self):
        apply_fn = getattr(self.controller, "apply_online_stream_tail_start_override", None)
        if not callable(apply_fn):
            self.update_stage_and_log("Online stream tail override unavailable", "red")
            return
        tail_start_us = int(self.online_stream_tail_start_spinbox.value())
        try:
            payload = dict(apply_fn(tail_start_us) or {})
        except Exception as exc:
            self.update_stage_and_log(f"Tail override failed: {exc}", "red")
            return
        result = dict(payload.get("result") or {})
        tail_phase = dict(result.get("tail_phase") or {})
        committed = self._online_stream_tail_start_int(
            tail_phase.get("tail_start_delay_from_emergence_us")
        )
        if committed is None:
            committed = int(tail_start_us)
        self._online_stream_tail_committed_start_us = int(committed)
        self._online_stream_tail_override_preview_x_us = None
        self._online_stream_tail_override_controls_updating = True
        try:
            self.online_stream_tail_start_spinbox.setValue(int(committed))
        finally:
            self._online_stream_tail_override_controls_updating = False
        cached_plot = dict(getattr(self, "_last_online_stream_tail_plot", {}) or {})
        cached_plot["tail_start_x_us"] = int(committed)
        cached_plot["tail_override_available"] = True
        self._last_online_stream_tail_plot = cached_plot
        self._set_online_stream_tail_override_buttons()
        self._update_online_stream_tail_chart(cached_plot)
        volume = result.get("predicted_volume_nl")
        if volume is None:
            self.update_stage_and_log(f"Applied tail start override: {committed} us", "blue")
        else:
            self.update_stage_and_log(
                f"Applied tail start override: {committed} us, volume {float(volume):.4g} nL",
                "blue",
            )

    def on_online_stream_debug_updated(self, payload):
        data = dict(payload or {})
        if str(data.get("phase_name") or "") != "online_stream_calibration":
            return
        self._online_stream_debug_active = True
        self._set_online_stream_debug_layout_active(True)
        if str(data.get("subphase") or "") == "prepare":
            self._clear_online_stream_chart_bundle(self._online_stream_flow_chart_bundle)
            self._clear_online_stream_chart_bundle(self._online_stream_tail_chart_bundle)
        self._update_online_stream_flow_chart(data.get("flow_plot"))
        self._last_online_stream_tail_plot = dict(data.get("tail_plot") or {})
        self._sync_online_stream_tail_override_controls(self._last_online_stream_tail_plot)
        self._update_online_stream_tail_chart(self._last_online_stream_tail_plot)

    def _maybe_hide_online_stream_debug_for_nonstream_preview(self):
        if getattr(self, "_online_stream_debug_active", False) and not self._is_online_stream_calibration_active():
            self._reset_online_stream_debug_view(hide=True)
    
    def numpy_to_qimage(self,image):
        """
        Converts a numpy array (captured image) to a QImage.
        """
        if image is None:
            return QImage()  # return a null QImage if no frame

        arr = np.asarray(image)
        if arr.ndim == 2:
            height, width = arr.shape
            return QImage(arr.data, width, height, width, QImage.Format_Grayscale8).copy()
        if arr.ndim != 3:
            print("Warning: expected image with 2 or 3 dimensions, but got", getattr(arr, "shape", None))
            return QImage()

        height, width, channels = arr.shape
        if channels == 4:
            bytes_per_line = channels * width
            return QImage(arr.data, width, height, bytes_per_line, QImage.Format_RGBA8888).copy()
        if channels != 3:
            print("Warning: expected 3 or 4 channels, but got", channels)
            return QImage()

        bytes_per_line = channels * width
        qimage = QImage(
            arr.data,              # the actual data (byte array)
            width,
            height,
            bytes_per_line,
            QImage.Format_RGB888  # We assume the data is truly RGB
        )
        return qimage.copy()

    def toggle_repeat_capture(self):
        """
        Starts or stops capturing images based on the button toggle.
        """
        if self.capturing:
            self.camera_timer.stop()
            self.repeat_capture_button.setText("Start Repeated Capture")
        else:
            self.enter_repeat_capture_mode()
            self.camera_timer.start(100)  # Capture every 100 milliseconds
            self.repeat_capture_button.setText("Stop Repeated Capture")
        self.capturing = not self.capturing

    def enter_repeat_capture_mode(self):
        """
        Enters the repeat capture mode.
        """
        DropletImagingDialog._sync_manual_spinbox_value(self, self.exposure_time_spinbox, 16500, force=True)
        self.set_exposure_time(16500)
        DropletImagingDialog._sync_manual_spinbox_value(self, self.num_droplets_spinbox, 0, force=True)
        self.set_imaging_droplets(0)

    def apply_benchmark_capture_profile(self):
        """
        Apply a fixed, fast capture profile for throughput benchmarking.
        """
        if DropletImagingDialog._is_calibration_busy(self):
            return
        self.controller.set_droplet_capture_profile("throughput")
        self.controller.set_command_dispatch_interval(20)
        DropletImagingDialog._sync_manual_spinbox_value(self, self.flash_delay_spinbox, 5000, force=True)
        self.set_flash_delay(5000)
        DropletImagingDialog._sync_manual_spinbox_value(self, self.flash_duration_spinbox, 1000, force=True)
        self.set_flash_duration(1000)
        DropletImagingDialog._sync_manual_spinbox_value(self, self.exposure_time_spinbox, 16500, force=True)
        self.set_exposure_time(16500)
        DropletImagingDialog._sync_manual_spinbox_value(self, self.num_droplets_spinbox, 1, force=True)
        self.set_imaging_droplets(1)

    def toggle_flash(self):
        """
        Triggers a flash for the droplet imaging.
        """
        ui_sequence = int(getattr(self, "_droplet_capture_perf_ui_sequence", 0)) + 1
        self._droplet_capture_perf_ui_sequence = ui_sequence
        self._record_droplet_capture_performance_marker(
            "ui_trigger_received",
            {"ui_sequence": ui_sequence, "source": "manual_trigger"},
        )
        if DropletImagingDialog._is_calibration_busy(self):
            self._record_droplet_capture_performance_marker(
                "ui_trigger_ignored",
                {"ui_sequence": ui_sequence, "ignored_reason": "calibration_busy"},
            )
            return
        if self._capture_pending_for_ui():
            self._record_droplet_capture_performance_marker(
                "ui_trigger_ignored",
                {"ui_sequence": ui_sequence, "ignored_reason": "pending_capture"},
            )
            return
        if self._imager_dirty_shutdown_active():
            self._record_droplet_capture_performance_marker(
                "ui_trigger_ignored",
                {"ui_sequence": ui_sequence, "ignored_reason": "dirty_shutdown"},
            )
            self._show_imager_dirty_shutdown_warning()
            return
        if self._is_flash_fault_latched():
            self._record_droplet_capture_performance_marker(
                "ui_trigger_ignored",
                {"ui_sequence": ui_sequence, "ignored_reason": "flash_fault_latched"},
            )
            return
        ok = self.controller.capture_droplet_image()
        state = self._get_droplet_capture_ui_state()
        request_id = state.get("pending_request_id")
        rejection_reason = str(getattr(self.controller, "last_capture_queue_rejection_reason", "") or "")
        self._record_droplet_capture_performance_marker(
            "ui_request_returned",
            {
                "ui_sequence": ui_sequence,
                "request_id": request_id,
                "accepted": ok is not False,
                "reason": rejection_reason,
            },
        )
        if ok is False:
            if self._last_capture_rejection_indicates_flash_disarmed():
                self._show_flash_session_not_armed_warning()
            return
        self._droplet_capture_perf_last_request_id = request_id
        self._set_capture_request_pending(True)
        self._record_droplet_capture_performance_marker(
            "ui_pending_set",
            {"ui_sequence": ui_sequence, "request_id": request_id},
        )

    def toggle_saving(self):
        if self.saving_active:
            self.model.droplet_camera_model.stop_saving()
            self.saving_active = False
            self.save_button.setText('Save Images')
        else:
            self.model.droplet_camera_model.start_saving()
            self.saving_active = True
            self.save_button.setText('Saving')

    def toggle_analyzing(self):
        """
        Toggles whether the model should analyze the captured images.
        """
        if self.analysis_active:
            self.model.droplet_camera_model.stop_analyzing()
            self.analysis_active = False
            self.analyze_button.setText('Analyze Images')
        else:
            self.model.droplet_camera_model.start_analyzing()
            self.analysis_active = True
            self.analyze_button.setText('Analyzing')

    def update_analysis_parameters(self):
        """
        Updates the analysis parameters.
        """
        intensity_threshold = self.intensity_threshold_spinbox.value()
        circularity_threshold = self.circularity_threshold_spinbox.value()
        min_area = self.min_area_spinbox.value()
        edge_margin = self.edge_margin_spinbox.value()
        self.model.droplet_camera_model.set_analysis_parameters(intensity_threshold, circularity_threshold, min_area, edge_margin)


    def set_flash_duration(self, duration):
        """
        Sets the duration of the flash.
        """
        self.controller.set_flash_duration(duration)

    def set_flash_delay(self, delay):
        """
        Sets the delay before the flash.
        """
        self.controller.set_flash_delay(delay)
    
    def set_imaging_droplets(self, num_droplets):
        """
        Sets the number of droplets to print before imaging.
        """
        self.controller.set_imaging_droplets(num_droplets)

    def handle_print_pulse_width_change(self, value):
        """
        Handles changes to the print pulse width.
        """
        if not self._dispatch_printing_setting(
            "set_print_pulse_width",
            int(value),
        ):
            return
        self.refresh_calibration_memory_recommendation()

    def handle_refuel_pulse_width_change(self, value):
        self._dispatch_printing_setting("set_refuel_pulse_width", int(value))

    def handle_target_print_pressure_change(self, value):
        if not self._dispatch_printing_setting(
            "set_absolute_print_pressure",
            float(value),
        ):
            return
        self.refresh_calibration_memory_recommendation()

    def handle_target_refuel_pressure_change(self, value):
        self._dispatch_printing_setting(
            "set_absolute_refuel_pressure",
            float(value),
        )

    def _dispatch_printing_setting(self, setter_name, value):
        if not self._printing_controls_base_available() or self._print_profile_apply_pending:
            self._sync_printing_controls_from_model(force=True)
            return False
        setter = getattr(self.controller, str(setter_name), None)
        if not callable(setter):
            self._sync_printing_controls_from_model(force=True)
            return False
        result = setter(value, manual=True)
        if result is False:
            self._sync_printing_controls_from_model(force=True)
            return False
        self._update_print_profile_button_state()
        return True

    def set_exposure_time(self, exposure_time):
        """
        Sets the exposure time for the camera.
        """
        self.controller.set_exposure_time(exposure_time)

    def set_start_pressure(self, pressure):
        """
        Sets the starting pressure for calibration.
        """
        self.controller.set_start_pressure(pressure)

    def set_num_pressure_tests(self, num_tests):
        """
        Sets the number of pressure tests for characterization.
        """
        self.controller.set_num_pressure_tests(num_tests)

    def set_record_mode_enabled(self, enabled: bool):
        mgr = self.model.calibration_manager
        try:
            mgr.set_record_mode_enabled(bool(enabled))
        except Exception:
            mgr.record_mode_enabled = bool(enabled)
        self._sync_stream_capture_panel_state()

    def set_capture_retention_policy(self, _index=None):
        combo = getattr(self, "capture_retention_combo", None)
        if combo is None:
            return False
        policy = str(combo.currentData() or "full")
        manager = self.model.calibration_manager
        accepted = bool(manager.set_capture_retention_policy(policy))
        if not accepted:
            current = str(manager.get_capture_retention_policy())
            current_index = combo.findData(current)
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, current_index))
            combo.blockSignals(False)
        self._sync_stream_capture_panel_state()
        return accepted

    @staticmethod
    def _format_export_file_size(byte_count):
        try:
            size = float(byte_count)
        except Exception:
            return "unknown size"
        units = ("B", "KB", "MB", "GB")
        unit = units[0]
        for unit in units:
            if size < 1024.0 or unit == units[-1]:
                break
            size /= 1024.0
        if unit == "B":
            return f"{int(size)} {unit}"
        return f"{size:.1f} {unit}"

    def _resolve_current_calibration_export_experiment_dir(self):
        experiment_model = getattr(getattr(self, "model", None), "experiment_model", None)
        experiment_dir = getattr(experiment_model, "experiment_dir_path", None)
        if experiment_dir:
            return Path(experiment_dir).expanduser()

        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        calibration_file_path = getattr(manager, "calibration_file_path", None)
        if calibration_file_path:
            return Path(calibration_file_path).expanduser().parent
        return None

    def _resolve_downloads_dir(self):
        downloads = ""
        try:
            standard_paths = getattr(QtCore, "QStandardPaths", None)
            writable_location = getattr(standard_paths, "writableLocation", None) if standard_paths else None
            download_location = getattr(standard_paths, "DownloadLocation", None) if standard_paths else None
            if callable(writable_location) and download_location is not None:
                downloads = str(writable_location(download_location) or "")
        except Exception:
            downloads = ""
        if not downloads:
            downloads = str(Path.home() / "Downloads")
        path = Path(downloads).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _calibration_record_export_block_reason(self):
        if bool(getattr(self, "_calibration_record_export_in_progress", False)):
            return self.EXPORT_CALIBRATION_RECORDS_ACTIVE_TOOLTIP
        if DropletImagingDialog._is_calibration_busy(self):
            return "Calibration is still running. Stop or finish calibration before exporting records."
        if self._capture_pending_for_ui():
            return "A droplet image capture is still pending. Wait for the capture to finish before exporting records."
        return ""

    def _refresh_calibration_record_export_button_state(self):
        button = getattr(self, "export_calibration_records_button", None)
        if button is None:
            return
        if bool(getattr(self, "_calibration_record_export_in_progress", False)):
            button.setEnabled(False)
            button.setText(self.EXPORT_CALIBRATION_RECORDS_ACTIVE_TEXT)
            button.setToolTip(self.EXPORT_CALIBRATION_RECORDS_ACTIVE_TOOLTIP)
            return

        reason = self._calibration_record_export_block_reason()
        button.setEnabled(not bool(reason))
        button.setText(self.EXPORT_CALIBRATION_RECORDS_TEXT)
        if reason:
            button.setToolTip(reason)
        else:
            button.setToolTip(self.EXPORT_CALIBRATION_RECORDS_DEFAULT_TOOLTIP)

    def _set_calibration_record_export_in_progress(self, in_progress):
        self._calibration_record_export_in_progress = bool(in_progress)
        self._refresh_calibration_record_export_button_state()

    def _clear_calibration_record_export_worker_refs(self):
        self._calibration_record_export_thread = None
        self._calibration_record_export_worker = None
        if bool(getattr(self, "_calibration_record_export_in_progress", False)):
            self._set_calibration_record_export_in_progress(False)

    def _start_calibration_record_export_worker(self, experiment_dir, downloads_dir):
        thread = QtCore.QThread(self)
        worker = _CalibrationRecordExportWorker(experiment_dir, downloads_dir)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.succeeded.connect(self._on_calibration_record_export_succeeded)
        worker.failed.connect(self._on_calibration_record_export_failed)
        worker.succeeded.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.succeeded.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_calibration_record_export_worker_refs)

        self._calibration_record_export_thread = thread
        self._calibration_record_export_worker = worker
        self._set_calibration_record_export_in_progress(True)
        thread.start()

    def export_calibration_records_to_downloads(self):
        reason = self._calibration_record_export_block_reason()
        if reason:
            QtWidgets.QMessageBox.warning(self, "Export Calibration Records", reason)
            self._refresh_calibration_record_export_button_state()
            return

        experiment_dir = self._resolve_current_calibration_export_experiment_dir()
        if experiment_dir is None:
            QtWidgets.QMessageBox.warning(
                self,
                "Export Calibration Records",
                "No current experiment is loaded. Start or load an experiment before exporting calibration records.",
            )
            return

        try:
            downloads_dir = self._resolve_downloads_dir()
        except Exception as exc:
            QtWidgets.QMessageBox.critical(
                self,
                "Export Calibration Records",
                f"Could not prepare calibration record export:\n{exc}",
            )
            return

        self._start_calibration_record_export_worker(experiment_dir, downloads_dir)

    def _on_calibration_record_export_succeeded(self, result):
        self._set_calibration_record_export_in_progress(False)
        result = dict(result or {})
        archive_path = result.get("archive_path", "")
        size_text = self._format_export_file_size(result.get("archive_size_bytes"))
        QtWidgets.QMessageBox.information(
            self,
            "Export Calibration Records",
            f"Calibration records exported to:\n{archive_path}\n\nSize: {size_text}",
        )
        try:
            self.update_stage_and_log(f"Exported calibration records to {archive_path}", "green")
        except Exception:
            pass

    def _on_calibration_record_export_failed(self, message, severity):
        self._set_calibration_record_export_in_progress(False)
        text = str(message or "Could not export calibration records.")
        if str(severity or "").lower() == "warning":
            QtWidgets.QMessageBox.warning(self, "Export Calibration Records", text)
        else:
            QtWidgets.QMessageBox.critical(
                self,
                "Export Calibration Records",
                f"Could not export calibration records:\n{text}",
            )

    def _get_stream_capture_state(self):
        mgr = getattr(self.model, "calibration_manager", None)
        getter = getattr(mgr, "get_stream_gravimetric_capture_state", None)
        if callable(getter):
            try:
                state = getter()
            except Exception:
                state = None
            if isinstance(state, dict):
                return state
        return {
            "status": "idle",
            "status_message": "Ready to begin stream gravimetric capture.",
            "error_message": "",
            "session_id": None,
            "starting_mass_mg": 0.0,
            "starting_flash": None,
            "ending_flash": None,
            "raw_flash_delta": None,
            "background_capture_count": None,
            "printed_capture_count": None,
            "capture_mode": "timecourse",
            "capture_process_name": "DropletTimecourseProcess",
            "timecourse_run_id": None,
            "dataset_run_id": None,
            "dataset_process_name": None,
            "flow_fit_status": "",
            "tail_phase_status": "",
            "flow_rate_nl_per_us": None,
            "tail_start_delay_from_emergence_us": None,
            "predicted_stream_duration_us": None,
            "predicted_volume_nl": None,
            "segmented_tail_start_delay_from_emergence_us": None,
            "segmented_predicted_stream_duration_us": None,
            "segmented_predicted_volume_nl": None,
            "segmented_predicted_volume_delta_from_runtime_nl": None,
            "analysis_warnings": [],
            "rep": int(self.stream_capture_rep_spin.value()) if hasattr(self, "stream_capture_rep_spin") else 1,
            "suggested_rep": int(self.stream_capture_rep_spin.value()) if hasattr(self, "stream_capture_rep_spin") else 1,
            "notes": "",
        }

    @staticmethod
    def _stream_capture_blocks_new_starts(state: dict | None):
        status = str((state or {}).get("status") or "idle")
        return status != "idle"

    def _begin_stream_calibration_sequence_gripper_preamble(self):
        result = self.controller.begin_stream_calibration_sequence_gripper_preamble()
        if isinstance(result, tuple) and result and (result[0] is False):
            return False
        return True

    def _begin_droplet_calibration_sequence_gripper_preamble(self):
        result = self.controller.begin_droplet_calibration_sequence_gripper_preamble()
        if isinstance(result, tuple) and result and (result[0] is False):
            return False
        return True

    def _close_stream_capture_mass_dialog(self):
        dialog = getattr(self, "_stream_capture_mass_dialog", None)
        if dialog is None:
            return
        dialog.blockSignals(True)
        try:
            dialog.close()
        finally:
            dialog.blockSignals(False)
        dialog.deleteLater()
        self._stream_capture_mass_dialog = None

    def _handle_stream_capture_mass_dialog_finished(self, _result):
        self._stream_capture_mass_dialog = None
        if self._stream_capture_dialog_closing:
            return
        state = self._get_stream_capture_state()
        if str(state.get("status") or "") in {
            "awaiting_mass_entry",
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
        }:
            QTimer.singleShot(0, self._ensure_stream_capture_followup_state)

    def _show_stream_capture_mass_dialog(self, state: dict):
        dialog = getattr(self, "_stream_capture_mass_dialog", None)
        if dialog is None:
            dialog = StreamCaptureMassEntryDialog(self, controller=self.controller, model=self.model)
            dialog.finished.connect(self._handle_stream_capture_mass_dialog_finished)
            self._stream_capture_mass_dialog = dialog
        dialog.update_state(
            state,
            rep_value=int(self.stream_capture_rep_spin.value()),
            notes=self.stream_capture_notes_edit.toPlainText().strip(),
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _set_stream_capture_read_camera_enabled(self, enabled: bool):
        desired_enabled = bool(enabled)
        if desired_enabled and getattr(self, "_stream_capture_dialog_closing", False):
            return
        if (
            self._read_camera_stream_reconciled
            and self._read_camera_stream_armed == desired_enabled
        ):
            return
        if desired_enabled:
            self.controller.start_read_camera()
        else:
            self.controller.stop_read_camera()
        self._read_camera_stream_armed = desired_enabled
        self._read_camera_stream_reconciled = True

    def _arm_read_camera_stream_on_open(self):
        try:
            state = self._get_stream_capture_state()
            status = str((state or {}).get("status") or "idle")
            if status in self._STREAM_CAPTURE_READ_CAMERA_DISARM_STATUSES:
                return
            self._set_stream_capture_read_camera_enabled(True)
        except Exception as exc:
            message = f"Could not arm droplet flash/read-camera session on open: {exc}"
            updater = getattr(self, "update_stage_and_log", None)
            if callable(updater):
                try:
                    updater(message, "orange")
                    return
                except Exception:
                    pass
            print(f"[Camera] {message}")

    def _sync_stream_capture_read_camera_state(self, status: str):
        self._set_stream_capture_read_camera_enabled(
            str(status or "idle") not in self._STREAM_CAPTURE_READ_CAMERA_DISARM_STATUSES
        )

    def _begin_stream_capture_loading_move(self):
        result = self.controller.begin_stream_gravimetric_capture_loading_move()
        if isinstance(result, tuple) and result and (result[0] is False):
            return False
        move_ok = self.controller.move_to_location(
            "loading",
            on_complete=self.controller.on_stream_gravimetric_capture_loading_reached,
        )
        if move_ok is False:
            self.controller.report_stream_gravimetric_capture_move_failure(
                "loading",
                "Failed to move printer head to loading position.",
            )
            return False
        return True

    def _begin_stream_capture_camera_return(self):
        result = self.controller.begin_stream_gravimetric_capture_camera_return()
        if isinstance(result, tuple) and result and (result[0] is False):
            return False
        self._set_stream_capture_read_camera_enabled(True)
        move_ok = self.controller.move_to_location(
            "camera",
            on_complete=self.controller.on_stream_gravimetric_capture_camera_reached,
        )
        if move_ok is False:
            self.controller.report_stream_gravimetric_capture_move_failure(
                "camera",
                "Failed to move printer head back to camera position.",
            )
            return False
        return True

    def _ensure_stream_capture_followup_state(self, *_args):
        if getattr(self, "_stream_capture_dialog_closing", False):
            return

        state = self._get_stream_capture_state()
        status = str(state.get("status") or "idle")
        self._sync_stream_capture_read_camera_state(status)

        if status == "pending_starting_loading_move":
            if not self._stream_capture_starting_loading_move_attempted:
                self._stream_capture_starting_loading_move_attempted = True
                self._begin_stream_capture_starting_loading_move()
            self._close_stream_capture_mass_dialog()
            return

        if status == "pending_starting_camera_return":
            if not self._stream_capture_starting_camera_return_attempted:
                self._stream_capture_starting_camera_return_attempted = True
                self._begin_stream_capture_starting_camera_return()
            self._close_stream_capture_mass_dialog()
            return

        if status == "pending_loading_move":
            if not self._stream_capture_loading_move_attempted:
                self._stream_capture_loading_move_attempted = True
                self._begin_stream_capture_loading_move()
            self._close_stream_capture_mass_dialog()
            return

        if status == "pending_camera_return":
            if not self._stream_capture_camera_return_attempted:
                self._stream_capture_camera_return_attempted = True
                self._begin_stream_capture_camera_return()
            self._close_stream_capture_mass_dialog()
            return

        if status in {
            "awaiting_mass_entry",
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
        }:
            self._show_stream_capture_mass_dialog(state)
        else:
            self._close_stream_capture_mass_dialog()

        if status not in {"pending_loading_move", "moving_to_loading"}:
            self._stream_capture_loading_move_attempted = False
        if status not in {"pending_camera_return", "returning_to_camera"}:
            self._stream_capture_camera_return_attempted = False
        if status not in {"pending_starting_loading_move", "moving_to_starting_loading"}:
            self._stream_capture_starting_loading_move_attempted = False
        if status not in {"pending_starting_camera_return", "returning_to_starting_camera"}:
            self._stream_capture_starting_camera_return_attempted = False

    def _ensure_stream_calibration_sequence_followup_state(self, *_args):
        if self._session_state not in {"opening", "active"}:
            return
        state = self._get_stream_calibration_sequence_state()
        status = str(state.get("status") or "idle")

        if status == "pending_gripper_refresh":
            if not self._stream_calibration_sequence_gripper_preamble_attempted:
                self._stream_calibration_sequence_gripper_preamble_attempted = True
                self._begin_stream_calibration_sequence_gripper_preamble()
            return

        if status not in {"pending_gripper_refresh", "refreshing_gripper"}:
            self._stream_calibration_sequence_gripper_preamble_attempted = False

    def _ensure_droplet_calibration_sequence_followup_state(self, *_args):
        if self._session_state not in {"opening", "active"}:
            return
        state = self._get_droplet_calibration_sequence_state()
        status = str(state.get("status") or "idle")

        if status == "pending_gripper_refresh":
            if not self._droplet_calibration_sequence_gripper_preamble_attempted:
                self._droplet_calibration_sequence_gripper_preamble_attempted = True
                self._begin_droplet_calibration_sequence_gripper_preamble()
            return

        if status not in {"pending_gripper_refresh", "refreshing_gripper"}:
            self._droplet_calibration_sequence_gripper_preamble_attempted = False

    def _complete_stream_gravimetric_capture_from_popup(self, ending_mass_mg: float):
        state = self._get_stream_capture_state()
        if str(state.get("status") or "") == "awaiting_ending_balance_confirmation":
            result = self.controller.confirm_stream_gravimetric_ending_mass(
                rep_override=int(self.stream_capture_rep_spin.value()),
                notes=self.stream_capture_notes_edit.toPlainText().strip(),
            )
        else:
            result = self.controller.finalize_stream_gravimetric_capture(
                float(ending_mass_mg),
                rep_override=int(self.stream_capture_rep_spin.value()),
                notes=self.stream_capture_notes_edit.toPlainText().strip(),
            )
        if isinstance(result, tuple) and result and (result[0] is False):
            QtWidgets.QMessageBox.warning(
                self,
                "Stream Capture",
                str(result[1] or "Failed to save stream gravimetric capture row."),
            )
            return False
        self._close_stream_capture_mass_dialog()
        return True

    def _begin_stream_capture_starting_loading_move(self):
        result = self.controller.begin_stream_gravimetric_starting_loading_move()
        if isinstance(result, tuple) and result and result[0] is False:
            return False
        move_ok = self.controller.move_to_location(
            "loading",
            on_complete=self.controller.on_stream_gravimetric_starting_loading_reached,
        )
        if move_ok is False:
            self.controller.report_stream_gravimetric_capture_move_failure(
                "starting_loading",
                "Failed to move to loading for the starting mass measurement.",
            )
            return False
        return True

    def _begin_stream_capture_starting_camera_return(self):
        result = self.controller.begin_stream_gravimetric_starting_camera_return()
        if isinstance(result, tuple) and result and result[0] is False:
            return False
        self._set_stream_capture_read_camera_enabled(True)
        move_ok = self.controller.move_to_location(
            "camera",
            on_complete=self.controller.on_stream_gravimetric_starting_camera_reached,
        )
        if move_ok is False:
            self.controller.report_stream_gravimetric_capture_move_failure(
                "starting_camera",
                "Failed to return to the camera after the starting mass measurement.",
            )
            return False
        return True

    def _run_stream_ending_balance_command(self, method_name, failure_message):
        method = getattr(self.controller, method_name, None)
        if not callable(method):
            result = (False, failure_message)
        else:
            result = method()
        if isinstance(result, tuple) and result and result[0] is False:
            QtWidgets.QMessageBox.warning(
                self,
                "Experimental Balance",
                str(result[1] or failure_message),
            )
            return False
        return True

    def _request_stream_gravimetric_ending_mass(self):
        return self._run_stream_ending_balance_command(
            "start_stream_gravimetric_ending_mass",
            "Failed to start the ending-mass reading.",
        )

    def _retry_stream_gravimetric_ending_mass(self):
        return self._run_stream_ending_balance_command(
            "retry_stream_gravimetric_ending_mass",
            "Failed to retry the ending-mass reading.",
        )

    def _cancel_stream_gravimetric_ending_mass(self):
        return self._run_stream_ending_balance_command(
            "cancel_stream_gravimetric_ending_mass",
            "Failed to cancel the ending-mass reading.",
        )

    def _use_manual_stream_gravimetric_ending_mass(self):
        return self._run_stream_ending_balance_command(
            "use_manual_stream_gravimetric_ending_mass",
            "Failed to return to manual ending-mass entry.",
        )

    def _discard_stream_gravimetric_capture_from_popup(self):
        result = self.controller.discard_stream_gravimetric_capture(
            reason="operator_discarded",
        )
        if isinstance(result, tuple) and result and (result[0] is False):
            QtWidgets.QMessageBox.warning(
                self,
                "Stream Capture",
                str(result[1] or "Failed to discard stream gravimetric capture."),
            )
            return False
        self._close_stream_capture_mass_dialog()
        return True

    def _sync_stream_capture_panel_state(self, state: dict | None = None):
        if not hasattr(self, "stream_capture_group"):
            return
        state = dict(state or self._get_stream_capture_state())
        status = str(state.get("status") or "idle")
        if hasattr(self, "experimental_balance_group"):
            self.experimental_balance_group.update_stream_capture_state(state)
        status_message = str(state.get("status_message") or "Ready to begin stream gravimetric capture.")
        error_message = str(state.get("error_message") or "")
        session_id = str(state.get("session_id") or "-")
        dataset_run_id = str(state.get("dataset_run_id") or state.get("timecourse_run_id") or "-")
        capture_mode = str(state.get("capture_mode") or "timecourse")
        capture_process = str(state.get("dataset_process_name") or state.get("capture_process_name") or "-")
        background_count = state.get("background_capture_count")
        printed_count = state.get("printed_capture_count")
        starting_flash = state.get("starting_flash")
        ending_flash = state.get("ending_flash")
        raw_flash_delta = state.get("raw_flash_delta")
        flow_fit_status = str(state.get("flow_fit_status") or "-")
        tail_phase_status = str(state.get("tail_phase_status") or "-")
        flow_rate = state.get("flow_rate_nl_per_us")
        tail_start = state.get("tail_start_delay_from_emergence_us")
        predicted_duration = state.get("predicted_stream_duration_us")
        predicted_volume = state.get("predicted_volume_nl")
        segmented_tail_start = state.get("segmented_tail_start_delay_from_emergence_us")
        segmented_predicted_duration = state.get("segmented_predicted_stream_duration_us")
        segmented_predicted_volume = state.get("segmented_predicted_volume_nl")
        segmented_volume_delta = state.get("segmented_predicted_volume_delta_from_runtime_nl")
        analysis_warnings = state.get("analysis_warnings") or []
        if isinstance(analysis_warnings, (list, tuple)):
            warning_text = "; ".join(str(item) for item in analysis_warnings if str(item).strip())
        else:
            warning_text = str(analysis_warnings or "")

        self.stream_capture_status_label.setText(status_message)
        if error_message and status in {"error", "stopped", "pending_loading_move", "pending_camera_return"}:
            self.stream_capture_status_label.setStyleSheet("color: darkred; font-weight: 600;")
        elif status in {
            "awaiting_starting_baseline_choice",
            "awaiting_starting_balance_ready",
            "awaiting_starting_balance_mass",
            "awaiting_starting_balance_confirmation",
            "awaiting_starting_camera_return_ready",
            "awaiting_mass",
            "awaiting_mass_entry",
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
            "pending_camera_return",
            "returning_to_camera",
        }:
            self.stream_capture_status_label.setStyleSheet("color: darkgreen; font-weight: 600;")
        elif status in {
            "pending_starting_loading_move",
            "moving_to_starting_loading",
            "pending_starting_camera_return",
            "returning_to_starting_camera",
            "pending_loading_move",
            "moving_to_loading",
        }:
            self.stream_capture_status_label.setStyleSheet("color: darkblue; font-weight: 600;")
        else:
            self.stream_capture_status_label.setStyleSheet("")

        summary_text = (
            "Session: "
            f"{session_id}\n"
            f"Capture Run: {dataset_run_id} | Mode: {capture_mode} | Process: {capture_process}\n"
            f"Start flash: {starting_flash if starting_flash is not None else '-'} | "
            f"End flash: {ending_flash if ending_flash is not None else '-'} | Delta: {raw_flash_delta if raw_flash_delta is not None else '-'}\n"
            f"Background captures: {background_count if background_count is not None else '-'} | "
            f"Num printed: {printed_count if printed_count is not None else '-'}"
        )
        if capture_mode == "online_stream":
            summary_text += (
                "\n"
                f"Flow fit: {flow_fit_status} | Tail: {tail_phase_status} | "
                f"Flow rate: {flow_rate if flow_rate is not None else '-'} nL/us | "
                f"Tail start: {tail_start if tail_start is not None else '-'} us | "
                f"Duration: {predicted_duration if predicted_duration is not None else '-'} us | "
                f"Volume: {predicted_volume if predicted_volume is not None else '-'} nL"
            )
            if any(
                value is not None
                for value in (
                    segmented_tail_start,
                    segmented_predicted_duration,
                    segmented_predicted_volume,
                )
            ):
                summary_text += (
                    "\n"
                    f"Segmented tail: {segmented_tail_start if segmented_tail_start is not None else '-'} us | "
                    f"Segmented duration: {segmented_predicted_duration if segmented_predicted_duration is not None else '-'} us | "
                    f"Segmented volume: {segmented_predicted_volume if segmented_predicted_volume is not None else '-'} nL"
                )
                if segmented_volume_delta is not None:
                    summary_text += f" | Delta: {segmented_volume_delta} nL"
            if warning_text:
                summary_text += f"\nWarnings: {warning_text}"
        self.stream_capture_summary_label.setText(summary_text)

        record_mode_enabled = True
        try:
            manager = self.model.calibration_manager
            if bool(manager.is_calibration_store_authoritative()):
                record_mode_enabled = manager.get_capture_retention_policy() == "full"
            else:
                record_mode_enabled = bool(manager.get_record_mode_enabled())
        except Exception:
            record_mode_enabled = bool(getattr(self.model.calibration_manager, "record_mode_enabled", True))
        experiment_ready = False
        try:
            experiment_ready = bool(getattr(self.model.experiment_model, "experiment_dir_path", None))
        except Exception:
            experiment_ready = False
        flash_fault_latched = self._is_flash_fault_latched()
        stream_busy = False
        busy_getter = getattr(self.model.calibration_manager, "is_stream_gravimetric_capture_busy", None)
        if callable(busy_getter):
            try:
                stream_busy = bool(busy_getter())
            except Exception:
                stream_busy = status in {
                    "awaiting_starting_baseline_choice",
                    "pending_starting_loading_move",
                    "moving_to_starting_loading",
                    "awaiting_starting_balance_ready",
                    "awaiting_starting_balance_mass",
                    "awaiting_starting_balance_confirmation",
                    "awaiting_starting_camera_return_ready",
                    "pending_starting_camera_return",
                    "returning_to_starting_camera",
                    "running",
                    "pending_loading_move",
                    "moving_to_loading",
                    "awaiting_mass_entry",
                    "awaiting_ending_balance_ready",
                    "awaiting_ending_balance_mass",
                    "awaiting_ending_balance_confirmation",
                    "pending_camera_return",
                    "returning_to_camera",
                }
        else:
            stream_busy = status in {
                "awaiting_starting_baseline_choice",
                "pending_starting_loading_move",
                "moving_to_starting_loading",
                "awaiting_starting_balance_ready",
                "awaiting_starting_balance_mass",
                "awaiting_starting_balance_confirmation",
                "awaiting_starting_camera_return_ready",
                "pending_starting_camera_return",
                "returning_to_starting_camera",
                "running",
                "pending_loading_move",
                "moving_to_loading",
                "awaiting_mass_entry",
                "awaiting_ending_balance_ready",
                "awaiting_ending_balance_mass",
                "awaiting_ending_balance_confirmation",
                "pending_camera_return",
                "returning_to_camera",
            }

        if status == "idle":
            if not bool(state.get("preserve_start_inputs")):
                suggested_rep = int(state.get("suggested_rep") or state.get("rep") or 1)
                if not self.stream_capture_rep_spin.hasFocus():
                    self.stream_capture_rep_spin.setValue(max(1, suggested_rep))
                if self._stream_capture_last_status not in (None, "idle"):
                    self.stream_capture_starting_mass_spin.setValue(0.0)
                    self.stream_capture_notes_edit.clear()
        elif status in {
            "awaiting_starting_baseline_choice",
            "pending_starting_loading_move",
            "moving_to_starting_loading",
            "awaiting_starting_balance_ready",
            "awaiting_starting_balance_mass",
            "awaiting_starting_balance_confirmation",
            "awaiting_starting_camera_return_ready",
            "pending_starting_camera_return",
            "returning_to_starting_camera",
            "running",
            "pending_loading_move",
            "moving_to_loading",
            "awaiting_mass_entry",
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
            "pending_camera_return",
            "returning_to_camera",
            "error",
            "stopped",
        }:
            rep_value = int(state.get("rep") or state.get("suggested_rep") or 1)
            if not self.stream_capture_rep_spin.hasFocus():
                self.stream_capture_rep_spin.setValue(max(1, rep_value))
            if (
                state.get("starting_mass_mg") is not None
                and self._stream_capture_last_status
                in (None, "idle", "awaiting_starting_balance_confirmation")
            ):
                self.stream_capture_starting_mass_spin.setValue(float(state.get("starting_mass_mg") or 0.0))

        begin_enabled = (
            status == "idle"
            and record_mode_enabled
            and experiment_ready
            and (not flash_fault_latched)
            and (not DropletImagingDialog._is_calibration_busy(self))
        )
        discard_enabled = status in {
            "awaiting_starting_baseline_choice",
            "awaiting_starting_balance_ready",
            "awaiting_starting_balance_mass",
            "awaiting_starting_balance_confirmation",
            "awaiting_starting_camera_return_ready",
            "pending_loading_move",
            "awaiting_mass_entry",
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
            "error",
            "stopped",
        }

        self.stream_capture_begin_button.setEnabled(begin_enabled)
        self.stream_capture_discard_button.setEnabled(discard_enabled)
        self.stream_capture_starting_mass_spin.setEnabled(status == "idle")
        self.stream_capture_rep_spin.setEnabled(status in {"idle", "awaiting_mass_entry"})
        self.stream_capture_notes_edit.setEnabled(status in {"idle", "awaiting_mass_entry"})
        if hasattr(self, "stream_capture_online_mode_checkbox"):
            self.stream_capture_online_mode_checkbox.setEnabled(status == "idle")

        block_new_starts = self._stream_capture_blocks_new_starts(state)
        for action_key in (
            "head_prime",
            "nozzle_position",
            "nozzle_focus",
            "droplet_emergence",
            "pressure_scan",
            "single_pressure_scan",
            "pressure_trajectory",
            "pressure_sweep_characterization",
            "droplet_characterization",
            "droplet_timecourse",
            "online_stream_calibration",
            "stream_calibrate_all",
            "calibrate_all",
            "pulsewidth_sweep",
        ):
            if block_new_starts:
                self._set_calibration_action_enabled(action_key, False)
        if (not block_new_starts) and (not flash_fault_latched):
            self._enable_non_readiness_calibration_buttons()
            self._apply_cached_calibration_readiness()
        else:
            self._recompute_online_stream_button_state()
            self._recompute_stream_calibration_sequence_button_state()
            self._recompute_droplet_calibration_sequence_button_state()

        if hasattr(self, "capture_retention_combo"):
            self.capture_retention_combo.setEnabled(not stream_busy and not block_new_starts)

        self._stream_capture_last_status = status
        self._refresh_calibration_tab_lock_state()

    def begin_stream_gravimetric_capture(self):
        capture_mode = (
            "online_stream"
            if bool(getattr(self, "stream_capture_online_mode_checkbox", None) and self.stream_capture_online_mode_checkbox.isChecked())
            else "timecourse"
        )
        common = {
            "rep_override": int(self.stream_capture_rep_spin.value()),
            "notes": self.stream_capture_notes_edit.toPlainText().strip(),
            "capture_mode": capture_mode,
        }
        if bool(
            hasattr(self, "experimental_balance_group")
            and getattr(self.controller, "experimental_balance_stream_opt_in", False)
        ):
            result = self.controller.start_stream_gravimetric_capture_with_balance(
                **common
            )
        else:
            result = self.controller.start_stream_gravimetric_capture(
                float(self.stream_capture_starting_mass_spin.value()),
                **common,
            )
        if isinstance(result, tuple) and result and (result[0] is False):
            QtWidgets.QMessageBox.warning(self, "Stream Capture", str(result[1] or "Failed to start stream gravimetric capture."))

    def save_stream_gravimetric_capture(self):
        dialog = getattr(self, "_stream_capture_mass_dialog", None)
        ending_mass = 0.0 if dialog is None else float(dialog.ending_mass_spin.value())
        self._complete_stream_gravimetric_capture_from_popup(ending_mass)

    def discard_stream_gravimetric_capture(self):
        result = self.controller.discard_stream_gravimetric_capture(
            reason="operator_discarded",
        )
        if isinstance(result, tuple) and result and (result[0] is False):
            QtWidgets.QMessageBox.warning(self, "Stream Capture", str(result[1] or "Failed to discard stream gravimetric capture."))

    def set_calibration_memory_enabled(self, enabled: bool):
        mgr = self.model.calibration_manager
        try:
            applied = mgr.set_calibration_memory_enabled(bool(enabled))
        except Exception:
            applied = False
        if not applied:
            self.enable_calibration_memory_checkbox.blockSignals(True)
            try:
                self.enable_calibration_memory_checkbox.setChecked(
                    bool(getattr(mgr, "get_calibration_memory_enabled", lambda: False)())
                )
            finally:
                self.enable_calibration_memory_checkbox.blockSignals(False)
            return
        self.refresh_calibration_memory_recommendation(force_log=False)

    def update_flash_info(self):
        """
        Updates the flash info.
        """
        count = self.model.droplet_camera_model.get_num_flashes()
        self.flash_count_label.setText(f"Flashes: {count}")
        trigger_count = self.model.droplet_camera_model.get_trigger_counter()
        self.trigger_count_label.setText(f"Triggers: {trigger_count}")
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.flash_duration_spinbox,
            self.model.droplet_camera_model.get_flash_duration(),
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.flash_delay_spinbox,
            self.model.droplet_camera_model.get_flash_delay(),
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.num_droplets_spinbox,
            self.model.droplet_camera_model.get_num_droplets(),
        )
        DropletImagingDialog._sync_manual_spinbox_value(
            self,
            self.exposure_time_spinbox,
            self.model.droplet_camera_model.get_exposure_time(),
        )
        self._apply_flash_safety_ui_state()

    def start_droplet_camera(self):
        print('Starting droplet imaging')
        self.controller.start_droplet_camera()

    def capture_image(self):
        if self._capture_pending_for_ui():
            return
        if self._imager_dirty_shutdown_active():
            self._show_imager_dirty_shutdown_warning()
            return
        ok = self.controller.capture_droplet_image(throughput_mode=bool(self.capturing))
        if ok is not False:
            self._set_capture_request_pending(True)

    def stop_droplet_camera(self):
        self.controller.stop_droplet_camera()

    def on_calibration_completed(self):
        """
        Called when the calibration process is completed.
        """
        self.update_stage_and_log("Calibration Completed", "green")
        self.reset_calibration_buttons()
        self._refresh_manual_control_lock_state()
        try:
            if bool(getattr(self.model.calibration_manager, "should_suppress_process_verdict", lambda: False)()):
                self.model.calibration_manager.clear_pending_process_verdict(
                    reason="stream_capture_verdict_suppressed"
                )
                return
        except Exception:
            pass
        QTimer.singleShot(0, lambda: self._prompt_calibration_verdict(default_outcome="success"))

    def on_calibration_queue_completed(self):
        """
        Called when the calibration queue is completed.
        """
        self.update_stage_and_log("Calibration Queue Completed","green")
        self.reset_calibration_buttons()
        self._refresh_manual_control_lock_state()

    def on_calibration_error(self, error_message):
        """
        Called when the calibration process encounters an error.
        """
        display_message = str(error_message)
        if (
            self._last_capture_rejection_indicates_flash_disarmed()
            and "capture" in display_message.lower()
        ):
            display_message = f"{display_message}\n\n{self._flash_session_not_armed_warning()}"
            self._show_flash_session_not_armed_warning(popup=False)
        elif self._is_flash_fault_latched() and "capture" in display_message.lower():
            display_message = (
                f"{display_message}\n\nFirmware flash safety fault: "
                f"{self._flash_fault_reason_text()}. Close and reopen the imager "
                "to clear the fault safely."
            )
        self.update_stage_and_log("Calibration Error", "red")
        self.reset_calibration_buttons()
        self._refresh_manual_control_lock_state()
        QtWidgets.QMessageBox.warning(self, "Calibration Error", display_message)
        try:
            if bool(getattr(self.model.calibration_manager, "should_suppress_process_verdict", lambda: False)()):
                self.model.calibration_manager.clear_pending_process_verdict(
                    reason="stream_capture_verdict_suppressed"
                )
                return
        except Exception:
            pass
        QTimer.singleShot(
            0,
            lambda err=str(display_message): self._prompt_calibration_verdict(
                default_outcome="failed",
                error_message=err,
            ),
        )

    def _prompt_calibration_verdict(self, *, default_outcome: str, error_message: str = ""):
        mgr = self.model.calibration_manager
        if not DropletImagingDialog._is_calibration_verdict_prompt_enabled(self):
            try:
                mgr.clear_pending_process_verdict(reason="ui_prompt_disabled")
            except Exception:
                pass
            return

        pending = None
        try:
            pending = mgr.get_pending_process_verdict()
        except Exception:
            pending = None
        if not pending:
            return

        dlg = CalibrationVerdictDialog(
            self,
            process_name=str(pending.get("process_name") or pending.get("phase_name") or "unknown"),
            default_outcome=str(pending.get("default_outcome") or default_outcome or "unknown"),
            error_message=str(pending.get("error_message") or error_message or ""),
        )
        if dlg.exec():
            verdict = dlg.get_verdict_payload()
            try:
                mgr.submit_pending_process_verdict(
                    outcome=verdict.get("outcome", "unknown"),
                    failure_summary=verdict.get("failure_summary", ""),
                    suspected_cause=verdict.get("suspected_cause", ""),
                    notes=verdict.get("notes", ""),
                    submitted_by="ui",
                )
            except Exception as e:
                print(f"Failed to submit calibration verdict: {e}")
        else:
            try:
                mgr.clear_pending_process_verdict(reason="ui_skipped")
            except Exception:
                pass

    def _get_calibration_mode_preflight(self, requested_mode):
        getter = getattr(self.controller, "get_calibration_mode_preflight", None)
        if callable(getter):
            try:
                result = getter(requested_mode)
                if isinstance(result, dict):
                    return dict(result)
            except Exception as exc:
                return {
                    "ok": False,
                    "code": "preflight_error",
                    "requested_mode": self._normalize_printing_mode(requested_mode),
                    "head_mode": None,
                    "current_print_pulse_width_us": None,
                    "expected_print_pulse_width_us": None,
                    "matching_profiles": [],
                    "message": f"Could not check calibration settings: {exc}",
                }
        return {
            "ok": True,
            "code": "ok",
            "requested_mode": self._normalize_printing_mode(requested_mode),
            "head_mode": self._normalize_printing_mode(requested_mode),
            "current_print_pulse_width_us": None,
            "expected_print_pulse_width_us": None,
            "matching_profiles": [],
            "message": "",
        }

    def _run_calibration_mode_preflight_dialog(self, preflight):
        dialog = CalibrationModePreflightDialog(self, preflight=preflight)
        result = dialog.exec()
        try:
            accepted = int(result) == int(QtWidgets.QDialog.Accepted)
        except Exception:
            accepted = bool(result)
        if not accepted:
            return CalibrationModePreflightDialog.ACTION_CANCEL, None
        return dialog.selected_action(), dialog.selected_profile()

    def _refresh_print_pulse_width_control(self):
        spinbox = getattr(self, "print_pulse_width_spinbox", None)
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        getter = getattr(machine_model, "get_print_pulse_width", None)
        if spinbox is None or not callable(getter):
            return
        try:
            spinbox.blockSignals(True)
            spinbox.setValue(int(getter()))
        except Exception:
            pass
        finally:
            try:
                spinbox.blockSignals(False)
            except Exception:
                pass

    def _review_calibration_mode_settings(self):
        toggle = getattr(self, "printing_controls_toggle", None)
        if toggle is not None:
            try:
                toggle.setChecked(True)
            except Exception:
                self._set_printing_controls_expanded(True)
        else:
            self._set_printing_controls_expanded(True)
        spinbox = getattr(self, "print_pulse_width_spinbox", None)
        if spinbox is not None:
            try:
                spinbox.setFocus(Qt.OtherFocusReason)
                spinbox.selectAll()
            except Exception:
                pass

    def _switch_to_calibration_mode_tab(self, mode):
        tabs = getattr(self, "calibration_tabs", None)
        if tabs is None:
            return
        mode = self._normalize_printing_mode(mode)
        target = self.stream_tab if mode == "stream" else self.droplet_tab
        tabs.setCurrentWidget(target)

    def _emit_calibration_mode_override_warning(self, preflight):
        message = str(
            (preflight or {}).get("message")
            or "Calibration settings do not match the loaded printer head mode."
        )
        warning = f"Continuing calibration despite settings preflight warning: {message}"
        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        signal = getattr(manager, "calibrationStageChanged", None)
        if signal is not None:
            try:
                signal.emit(warning, "orange")
            except Exception:
                pass
        print(warning)

    def _emit_confirmed_calibration_mode_override(self, pending, preflight):
        selected_profile = dict(pending.get("selected_profile") or {})
        requested_mode = str(pending.get("requested_mode") or "").strip().lower()
        declared_mode = str(
            pending.get("authorized_head_mode") or preflight.get("head_mode") or ""
        ).strip().lower()
        confirmed_pulse_width = preflight.get("current_print_pulse_width_us")
        profile_id = selected_profile.get("id")
        profile_name = selected_profile.get("name")
        mode_label = self._printing_mode_label(requested_mode)
        head_label = self._printing_mode_label(declared_mode)
        profile_label = str(profile_name or profile_id or "selected profile")
        pulse_label = self._calibration_mode_confirmation_value(
            confirmed_pulse_width
        )
        warning = (
            f"Continuing {mode_label} calibration for a head declared {head_label} "
            f"after applying {profile_label} and confirming {pulse_label} us print "
            "pulse width."
        )
        manager = getattr(getattr(self, "model", None), "calibration_manager", None)
        recorder = getattr(manager, "record_calibration_mode_override", None)
        if callable(recorder):
            try:
                recorder(
                    declared_head_mode=declared_mode,
                    requested_mode=requested_mode,
                    profile_id=profile_id,
                    profile_name=profile_name,
                    confirmed_print_pulse_width_us=confirmed_pulse_width,
                )
            except Exception:
                pass
        signal = getattr(manager, "calibrationStageChanged", None)
        if signal is not None:
            try:
                signal.emit(warning, "orange")
            except Exception:
                pass
        print(warning)

    def _show_calibration_mode_preflight_error(self, preflight):
        message = str(
            (preflight or {}).get("message")
            or "Calibration settings could not be confirmed."
        )
        popup = getattr(self, "popup_message_signal", None)
        if popup is not None:
            try:
                popup.emit("Calibration Settings Check", message)
                return
            except Exception:
                pass
        try:
            QtWidgets.QMessageBox.warning(self, "Calibration Settings Check", message)
        except Exception:
            print(message)

    def _start_calibration_after_mode_preflight(self, action_key, start_callback):
        print("Starting calibration")
        result = start_callback()
        if result is False:
            self._set_calibration_action_text(action_key, use_default=True)
            self._refresh_manual_control_lock_state()
            return False
        self._set_calibration_action_text(action_key, "Stop Calibration")
        self._refresh_manual_control_lock_state()
        return True

    def _authoritative_execution_plan_is_prepared(self):
        experiment_model = getattr(
            getattr(self, "model", None), "experiment_model", None
        )
        getter = getattr(experiment_model, "get_execution_plan_snapshot", None)
        plan = getter() if callable(getter) else None
        state = getattr(plan, "state", None)
        return (
            str(getattr(state, "value", state) or "").strip().casefold()
            == "prepared"
        )

    def _confirm_first_volume_calibration_lock(self):
        if not self._authoritative_execution_plan_is_prepared():
            return True

        message_box = QtWidgets.QMessageBox(self)
        message_box.setIcon(QtWidgets.QMessageBox.Warning)
        message_box.setWindowTitle("Start volume calibration?")
        message_box.setText(
            "Starting volume calibration will lock this experiment design."
        )
        message_box.setInformativeText(
            "The finalized reagents, targets, wells, and design volumes will become "
            "read-only. A reagent that has not yet dispensed may still receive "
            "execution-time dispensing-mode and effective-ejection-volume calibration "
            "revisions.\n\n"
            "The durable execution-plan lock remains fail-closed if calibration cannot "
            "be applied."
        )
        start_button = message_box.addButton(
            "Start Calibration", QtWidgets.QMessageBox.AcceptRole
        )
        cancel_button = message_box.addButton(
            "Cancel", QtWidgets.QMessageBox.RejectRole
        )
        message_box.setDefaultButton(cancel_button)
        message_box.setEscapeButton(cancel_button)
        message_box.exec()
        return message_box.clickedButton() is start_button

    def _confirm_diagnostic_only_calibration(self):
        eligibility_getter = getattr(
            getattr(self, "model", None),
            "get_calibration_process_start_eligibility",
            None,
        )
        if not callable(eligibility_getter):
            return True, False
        try:
            eligibility = eligibility_getter(result_producing=True)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Calibration unavailable",
                f"Calibration eligibility could not be determined: {exc}",
            )
            return False, False
        if not isinstance(eligibility, dict) or not bool(eligibility.get("ok")):
            QtWidgets.QMessageBox.warning(
                self,
                "Calibration unavailable",
                str(
                    (eligibility or {}).get("message")
                    or "Calibration cannot start in the current experiment state."
                ),
            )
            return False, False
        if not bool(eligibility.get("requires_diagnostic_confirmation")):
            return True, False

        message_box = QtWidgets.QMessageBox(self)
        message_box.setIcon(QtWidgets.QMessageBox.Warning)
        message_box.setWindowTitle("Record diagnostic calibration?")
        message_box.setText(
            "This calibration result can be recorded, but it cannot modify the current design or execution."
        )
        message_box.setInformativeText(
            str(eligibility.get("application_eligibility_message") or eligibility.get("message") or "")
        )
        record_button = message_box.addButton(
            "Record Diagnostic Result",
            QtWidgets.QMessageBox.AcceptRole,
        )
        cancel_button = message_box.addButton(
            "Cancel",
            QtWidgets.QMessageBox.RejectRole,
        )
        message_box.setDefaultButton(cancel_button)
        message_box.setEscapeButton(cancel_button)
        message_box.exec()
        confirmed = message_box.clickedButton() is record_button
        return confirmed, confirmed

    def _start_volume_calibration(
        self,
        requested_mode,
        action_key,
        start_callback,
    ):
        allowed, diagnostic_only_confirmed = self._confirm_diagnostic_only_calibration()
        if not allowed:
            self._set_calibration_action_text(action_key, use_default=True)
            self._refresh_manual_control_lock_state()
            return False

        # This is a UI consent boundary only. The authoritative model continues
        # to perform the durable calibration_started transition when a selected
        # volume calibration is applied.
        if not self._confirm_first_volume_calibration_lock():
            self._set_calibration_action_text(action_key, use_default=True)
            self._refresh_manual_control_lock_state()
            return False
        guarded_callback = start_callback
        if diagnostic_only_confirmed:
            guarded_callback = lambda: start_callback(
                diagnostic_only_confirmed=True
            )
        return self._start_mode_guarded_calibration(
            requested_mode,
            action_key,
            guarded_callback,
        )

    def _sync_pressure_scan_start_pressure_from_profile(self, profile):
        if not isinstance(profile, dict) or "print_pressure" not in profile:
            return False
        try:
            pressure = float(profile.get("print_pressure"))
        except Exception:
            return False

        applied_pressure = pressure
        spinbox = getattr(self, "start_pressure_spin", None)
        if spinbox is not None:
            try:
                pressure = max(float(spinbox.minimum()), min(float(spinbox.maximum()), pressure))
            except Exception:
                pass
            try:
                spinbox.blockSignals(True)
                spinbox.setValue(round(pressure, 2))
                applied_pressure = float(spinbox.value())
            except Exception:
                applied_pressure = pressure
            finally:
                try:
                    spinbox.blockSignals(False)
                except Exception:
                    pass

        setter = getattr(self.controller, "set_start_pressure", None)
        if callable(setter):
            try:
                setter(applied_pressure)
                return True
            except Exception:
                pass
        try:
            self.set_start_pressure(applied_pressure)
            return True
        except Exception:
            return False

    def _calibration_profile_matches_preflight(
        self,
        profile,
        preflight,
        requested_mode,
    ):
        if not isinstance(profile, dict):
            return False, "No compatible print profile was selected."
        requested_mode = self._normalize_printing_mode(requested_mode)
        candidates = [
            dict(candidate)
            for candidate in list((preflight or {}).get("matching_profiles") or [])
            if isinstance(candidate, dict)
        ]
        if not any(dict(profile) == candidate for candidate in candidates):
            return False, "The selected print profile is no longer compatible."
        profile_mode = str(profile.get("mode") or "").strip().lower()
        if profile_mode != requested_mode:
            return (
                False,
                "The selected print profile does not match the requested calibration mode.",
            )
        try:
            profile_pulse_width = int(profile.get("print_pulse_width"))
            expected_pulse_width = int(
                (preflight or {}).get("expected_print_pulse_width_us")
            )
        except (TypeError, ValueError):
            return (
                False,
                "The selected print profile pulse width could not be verified.",
            )
        if profile_pulse_width != expected_pulse_width:
            return (
                False,
                "The selected print profile has an unexpected print pulse width.",
            )
        return True, ""

    def _cancel_calibration_mode_setting_confirmation(self, *, reset_action=False):
        pending = self._pending_calibration_mode_confirmation
        self._pending_calibration_mode_confirmation = None
        self._calibration_mode_confirmation_generation += 1
        self.calibration_mode_confirmation_timer.stop()
        if reset_action and isinstance(pending, dict):
            action_key = pending.get("action_key")
            if action_key:
                self._set_calibration_action_text(action_key, use_default=True)
        return pending is not None

    def _begin_calibration_mode_setting_confirmation(
        self,
        requested_mode,
        action_key,
        start_callback,
        *,
        selected_profile=None,
        authorized_head_mode=None,
        authorized_head=None,
        expected_print_pulse_width_us=None,
    ):
        self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        generation = self._calibration_mode_confirmation_generation
        self._pending_calibration_mode_confirmation = {
            "generation": generation,
            "requested_mode": self._normalize_printing_mode(requested_mode),
            "action_key": str(action_key),
            "start_callback": start_callback,
            "selected_profile": (
                dict(selected_profile) if isinstance(selected_profile, dict) else None
            ),
            "authorized_head_mode": (
                str(authorized_head_mode or "").strip().lower() or None
            ),
            "authorized_head": authorized_head,
            "expected_print_pulse_width_us": expected_print_pulse_width_us,
            "command_complete": False,
            "profile_pressure_synchronized": False,
        }
        return generation

    def _calibration_mode_confirmation_preflight(self, pending):
        requested_mode = pending.get("requested_mode")
        preflight = self._get_calibration_mode_preflight(requested_mode)
        if not self._machine_is_connected_for_printing_controls():
            return {
                **dict(preflight or {}),
                "ok": False,
                "code": "machine_disconnected",
                "requested_mode": requested_mode,
                "message": (
                    "The machine disconnected before the calibration print settings "
                    "could be confirmed."
                ),
            }

        authorized_head = pending.get("authorized_head")
        fresh_head = self._get_loaded_printer_head()
        if (
            authorized_head is not None
            and fresh_head is not None
            and fresh_head is not authorized_head
        ):
            return {
                **dict(preflight or {}),
                "ok": False,
                "code": "printer_head_changed",
                "message": (
                    "The loaded printer head changed while calibration settings were "
                    "being confirmed. Review the settings and try again."
                ),
            }

        selected_profile = pending.get("selected_profile")
        if isinstance(selected_profile, dict):
            profile_ok, profile_error = self._calibration_profile_matches_preflight(
                selected_profile,
                preflight,
                requested_mode,
            )
            if not profile_ok:
                return {
                    **dict(preflight or {}),
                    "ok": False,
                    "code": "profile_no_longer_compatible",
                    "message": profile_error,
                }

        if bool(preflight.get("ok")):
            return preflight

        authorized_head_mode = str(
            pending.get("authorized_head_mode") or ""
        ).strip().lower()
        code = str(preflight.get("code") or "")
        fresh_requested_mode = str(
            preflight.get("requested_mode") or ""
        ).strip().lower()
        fresh_head_mode = str(preflight.get("head_mode") or "").strip().lower()
        if not (
            authorized_head_mode
            and code == "head_mode_mismatch"
            and fresh_requested_mode == str(requested_mode or "").strip().lower()
            and fresh_head_mode == authorized_head_mode
        ):
            return preflight

        try:
            expected_pulse_width = int(
                pending.get("expected_print_pulse_width_us")
            )
            fresh_expected_pulse_width = int(
                preflight.get("expected_print_pulse_width_us")
            )
        except (TypeError, ValueError):
            return {
                **dict(preflight),
                "ok": False,
                "code": "pulse_width_unavailable",
                "message": "Expected print pulse width could not be confirmed.",
            }
        if fresh_expected_pulse_width != expected_pulse_width:
            return {
                **dict(preflight),
                "ok": False,
                "code": "preflight_changed",
                "message": "The expected calibration print pulse width changed during confirmation.",
            }
        try:
            current_pulse_width = int(
                preflight.get("current_print_pulse_width_us")
            )
        except (TypeError, ValueError):
            return {
                **dict(preflight),
                "ok": False,
                "code": "pulse_width_unavailable",
                "message": "Current print pulse width could not be confirmed.",
            }
        if current_pulse_width != expected_pulse_width:
            return {
                **dict(preflight),
                "ok": False,
                "code": "pulse_width_mismatch",
                "message": (
                    f"{self._printing_mode_label(requested_mode)} calibration expects "
                    f"{expected_pulse_width} us print pulse width, but the machine "
                    f"last reported {current_pulse_width} us."
                ),
            }
        return {
            **dict(preflight),
            "ok": True,
            "code": "authorized_head_mode_override",
            "head_mode_override_used": True,
            "message": "",
        }

    def _finish_calibration_mode_setting_correction(self, generation):
        pending = self._pending_calibration_mode_confirmation
        if (
            not isinstance(pending, dict)
            or int(pending.get("generation", -1)) != int(generation)
            or int(generation) != self._calibration_mode_confirmation_generation
            or self._session_state not in {"opening", "active"}
        ):
            return False

        selected_profile = pending.get("selected_profile")
        if (
            isinstance(selected_profile, dict)
            and not bool(pending.get("profile_pressure_synchronized"))
        ):
            self._sync_pressure_scan_start_pressure_from_profile(selected_profile)
            pending["profile_pressure_synchronized"] = True
        pending["command_complete"] = True
        self.calibration_mode_confirmation_timer.start()
        return self._try_finish_calibration_mode_setting_confirmation()

    @staticmethod
    def _calibration_mode_confirmation_value(value):
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return "unavailable"

    def _try_finish_calibration_mode_setting_confirmation(self, *, final=False):
        pending = self._pending_calibration_mode_confirmation
        if not isinstance(pending, dict) or not bool(pending.get("command_complete")):
            return False

        generation = int(pending.get("generation", -1))
        if generation != self._calibration_mode_confirmation_generation:
            return False

        self._refresh_print_pulse_width_control()
        preflight = self._calibration_mode_confirmation_preflight(pending)
        if bool(preflight.get("ok")):
            action_key = pending.get("action_key")
            start_callback = pending.get("start_callback")
            override_used = bool(preflight.get("head_mode_override_used"))
            completed_context = dict(pending)
            self._cancel_calibration_mode_setting_confirmation(reset_action=False)
            if override_used:
                self._emit_confirmed_calibration_mode_override(
                    completed_context,
                    preflight,
                )
            return self._start_calibration_after_mode_preflight(
                action_key,
                start_callback,
            )

        code = str(preflight.get("code") or "")
        if code == "pulse_width_mismatch" and not final:
            return False

        if code == "pulse_width_mismatch":
            expected = self._calibration_mode_confirmation_value(
                preflight.get("expected_print_pulse_width_us")
            )
            observed = self._calibration_mode_confirmation_value(
                preflight.get("current_print_pulse_width_us")
            )
            mode = str(pending.get("requested_mode") or "calibration").title()
            preflight = {
                **dict(preflight),
                "message": (
                    f"Timed out waiting for the machine to confirm the {mode} "
                    "calibration print pulse width. "
                    f"Expected {expected} us; last reported {observed} us."
                ),
            }

        self._cancel_calibration_mode_setting_confirmation(reset_action=True)
        self._refresh_manual_control_lock_state()
        self._show_calibration_mode_preflight_error(preflight)
        return False

    def _on_calibration_mode_confirmation_timeout(self):
        return self._try_finish_calibration_mode_setting_confirmation(final=True)

    def _apply_calibration_mode_profile_then_start(
        self,
        profile,
        requested_mode,
        action_key,
        start_callback,
        *,
        preflight,
    ):
        profile_ok, profile_error = self._calibration_profile_matches_preflight(
            profile,
            preflight,
            requested_mode,
        )
        if not profile_ok:
            self._show_calibration_mode_preflight_error(
                {"message": profile_error}
            )
            return False

        applier = getattr(self.controller, "apply_print_profile", None)
        if not callable(applier):
            self._show_calibration_mode_preflight_error(
                {"message": "Print profiles cannot be applied by this controller."}
            )
            return False

        generation = self._begin_calibration_mode_setting_confirmation(
            requested_mode,
            action_key,
            start_callback,
            selected_profile=profile,
            authorized_head_mode=(
                preflight.get("head_mode")
                if str(preflight.get("code") or "") == "head_mode_mismatch"
                else None
            ),
            authorized_head=self._get_loaded_printer_head(),
            expected_print_pulse_width_us=preflight.get(
                "expected_print_pulse_width_us"
            ),
        )
        self._set_calibration_action_text(action_key, "Applying...")

        def _after_apply(*_args, **_kwargs):
            QTimer.singleShot(
                0,
                lambda token=generation: self._finish_calibration_mode_setting_correction(
                    token
                ),
            )

        try:
            result = applier(profile, callback=_after_apply)
        except Exception:
            if generation == self._calibration_mode_confirmation_generation:
                self._cancel_calibration_mode_setting_confirmation(reset_action=True)
                self._refresh_manual_control_lock_state()
            raise
        if result is False:
            if generation == self._calibration_mode_confirmation_generation:
                self._cancel_calibration_mode_setting_confirmation(reset_action=True)
            self._refresh_manual_control_lock_state()
            return False
        self._refresh_manual_control_lock_state()
        return True

    def _set_calibration_mode_pulse_width_then_start(self, preflight, requested_mode, action_key, start_callback):
        setter = getattr(self.controller, "set_print_pulse_width", None)
        if not callable(setter):
            self._show_calibration_mode_preflight_error(
                {"message": "Print pulse width cannot be changed by this controller."}
            )
            return False
        try:
            expected_pw = int((preflight or {}).get("expected_print_pulse_width_us"))
        except Exception:
            self._show_calibration_mode_preflight_error(
                {"message": "Expected print pulse width could not be determined."}
            )
            return False

        generation = self._begin_calibration_mode_setting_confirmation(
            requested_mode,
            action_key,
            start_callback,
        )
        self._set_calibration_action_text(action_key, "Applying...")

        def _after_set(*_args, **_kwargs):
            QTimer.singleShot(
                0,
                lambda token=generation: self._finish_calibration_mode_setting_correction(
                    token
                ),
            )

        try:
            result = setter(expected_pw, manual=True, handler=_after_set)
        except Exception:
            if generation == self._calibration_mode_confirmation_generation:
                self._cancel_calibration_mode_setting_confirmation(reset_action=True)
                self._refresh_manual_control_lock_state()
            raise
        if result is False:
            if generation == self._calibration_mode_confirmation_generation:
                self._cancel_calibration_mode_setting_confirmation(reset_action=True)
            self._refresh_manual_control_lock_state()
            return False
        self._refresh_manual_control_lock_state()
        return True

    def _start_mode_guarded_calibration(self, requested_mode, action_key, start_callback):
        requested_mode = self._normalize_printing_mode(requested_mode)
        preflight = self._get_calibration_mode_preflight(requested_mode)
        if bool(preflight.get("ok")):
            return self._start_calibration_after_mode_preflight(action_key, start_callback)

        code = str(preflight.get("code") or "")
        if code in {
            "no_printer_head",
            "invalid_requested_mode",
            "head_mode_unavailable",
            "pulse_width_unavailable",
            "preflight_error",
        }:
            self._show_calibration_mode_preflight_error(preflight)
            return False

        action, selected_profile = self._run_calibration_mode_preflight_dialog(preflight)
        if action == CalibrationModePreflightDialog.ACTION_APPLY_PROFILE:
            return self._apply_calibration_mode_profile_then_start(
                selected_profile,
                requested_mode,
                action_key,
                start_callback,
                preflight=preflight,
            )
        if action == CalibrationModePreflightDialog.ACTION_SET_PULSE_WIDTH:
            return self._set_calibration_mode_pulse_width_then_start(
                preflight,
                requested_mode,
                action_key,
                start_callback,
            )
        if action == CalibrationModePreflightDialog.ACTION_CONTINUE_ANYWAY:
            self._emit_calibration_mode_override_warning(preflight)
            return self._start_calibration_after_mode_preflight(action_key, start_callback)
        if action == CalibrationModePreflightDialog.ACTION_REVIEW_SETTINGS:
            self._review_calibration_mode_settings()
            self._refresh_manual_control_lock_state()
            return False
        if action == CalibrationModePreflightDialog.ACTION_SWITCH_TAB:
            self._switch_to_calibration_mode_tab(preflight.get("head_mode") or requested_mode)
            self._refresh_manual_control_lock_state()
            return False

        self._refresh_manual_control_lock_state()
        return False

    def reset_calibration_buttons(self):
        """
        Resets the calibration buttons to their default state.
        """
        for action_key in (
            "head_prime",
            "nozzle_position",
            "nozzle_focus",
            "droplet_emergence",
            "pressure_scan",
            "single_pressure_scan",
            "pressure_trajectory",
            "pressure_sweep_characterization",
            "droplet_characterization",
            "droplet_timecourse",
            "online_stream_calibration",
            "stream_calibrate_all",
            "calibrate_all",
            "pulsewidth_sweep",
        ):
            self._set_calibration_action_text(action_key, use_default=True)

    def toggle_start_head_prime_calibration(self):
        """
        Toggles whether the printer head priming should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("head_prime", use_default=True)
            self.controller.stop_calibration()
        else:
            print('Starting calibration')
            self._set_calibration_action_text("head_prime", "Stop Calibration")
            self.controller.start_head_prime_calibration()
        self._refresh_manual_control_lock_state()

    def toggle_start_nozzle_calibration(self):
        """
        Toggles whether the nozzle calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("nozzle_position", use_default=True)
            self.controller.stop_calibration()
        else:
            print('Starting calibration')
            self._set_calibration_action_text("nozzle_position", "Stop Calibration")
            self.controller.start_nozzle_calibration()
        self._refresh_manual_control_lock_state()

    def toggle_start_focus_calibration(self):
        """
        Toggles whether the focus calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("nozzle_focus", use_default=True)
            self.controller.stop_calibration()
        else:
            print('Starting calibration')
            self._set_calibration_action_text("nozzle_focus", "Stop Calibration")
            self.controller.start_nozzle_focus_calibration()
        self._refresh_manual_control_lock_state()

    def toggle_start_emergence_calibration(self):
        """
        Toggles whether the droplet emergence calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("droplet_emergence", use_default=True)
            self.controller.stop_calibration()
        else:
            print('Starting calibration')
            self._set_calibration_action_text("droplet_emergence", "Stop Calibration")
            self.controller.start_droplet_emergence_calibration()
        self._refresh_manual_control_lock_state()

    # def toggle_start_pressure_calibration(self):
    #     """
    #     Toggles whether the pressure calibration should be started.
    #     """
    #     if self.model.calibration_manager.activeCalibration is not None:
    #         print('Stopping calibration')
    #         self.calibrate_pressure_button.setText("Calibrate Pressure")
    #         self.controller.stop_calibration()
    #     else:
    #         print('Starting calibration')
    #         self.calibrate_pressure_button.setText("Stop Calibration")
    #         self.controller.start_pressure_calibration()

    def toggle_start_pressure_scan_calibration(self):
        """
        Start/stop the pressure scan using UI-provided low/high/step.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            # Stop any running calibration
            self._set_calibration_action_text("pressure_scan", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_mode_guarded_calibration(
                "droplet",
                "pressure_scan",
                self.controller.start_pressure_scan_calibration,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_single_pressure_scan_calibration(self):
        """
        Start/stop the conservative single-pressure discovery scan.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            self._set_calibration_action_text("single_pressure_scan", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_mode_guarded_calibration(
                "droplet",
                "single_pressure_scan",
                self.controller.start_conservative_pressure_scan_calibration,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_pressure_trajectory_calibration(self):
        """
        Toggles whether the pressure trajectory calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("pressure_trajectory", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_mode_guarded_calibration(
                "droplet",
                "pressure_trajectory",
                self.controller.start_pressure_trajectory_calibration,
            )
        self._refresh_manual_control_lock_state()

    # def toggle_start_droplet_search_calibration(self):
    #     """
    #     Toggles whether the droplet search calibration should be started.
    #     """
    #     if self.model.calibration_manager.activeCalibration is not None:
    #         print('Stopping calibration')
    #         self.calibrate_search_button.setText("Search for Droplets")
    #         self.controller.stop_calibration()
    #     else:
    #         print('Starting calibration')
    #         self.calibrate_search_button.setText("Stop Calibration")
    #         self.controller.start_droplet_search_calibration()

    def toggle_start_characterization_calibration(self):
        """
        Toggles whether the droplet characterization calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("droplet_characterization", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_volume_calibration(
                "droplet",
                "droplet_characterization",
                self.controller.start_droplet_characterization_calibration,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_pressure_sweep_calibration(self):
        """
        Toggles whether the pressure sweep characterization calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("pressure_sweep_characterization", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_volume_calibration(
                "droplet",
                "pressure_sweep_characterization",
                self.controller.start_pressure_sweep_characterization,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_timecourse_calibration(self):
        """
        Toggles whether the droplet timecourse imaging calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("droplet_timecourse", use_default=True)
            self.controller.stop_calibration()
        else:
            print('Starting calibration')
            self._set_calibration_action_text("droplet_timecourse", "Stop Calibration")
            self.controller.start_droplet_timecourse_process()
        self._refresh_manual_control_lock_state()

    def toggle_start_online_stream_calibration(self):
        """
        Toggles whether the online stream-volume calibration should be started.
        """
        if self.model.calibration_manager.activeCalibration is not None:
            print('Stopping calibration')
            self._set_calibration_action_text("online_stream_calibration", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_volume_calibration(
                "stream",
                "online_stream_calibration",
                self.controller.start_online_stream_calibration,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_all_stream_calibration(self):
        """
        Toggles whether the stream calibration sequence should be started.
        """
        if bool(getattr(self, "simulation_workflow_mode", False)):
            return self._generate_synthetic_for_target_mode("stream")
        manager = self.model.calibration_manager
        has_open_sequence = bool(
            getattr(manager, "has_open_stream_calibration_sequence", lambda: False)()
        )
        if (
            has_open_sequence
            or manager.activeCalibration is not None
            or len(getattr(manager, "calibration_queue", None) or []) > 0
        ):
            print('Stopping calibration')
            self._set_calibration_action_text("stream_calibrate_all", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_volume_calibration(
                "stream",
                "stream_calibrate_all",
                self.controller.start_stream_calibration_sequence,
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_all_calibration(self):
        """
        Toggles whether all calibrations should be started.
        """
        if bool(getattr(self, "simulation_workflow_mode", False)):
            return self._generate_synthetic_for_target_mode("droplet")
        manager = self.model.calibration_manager
        has_open_sequence = bool(
            getattr(manager, "has_open_droplet_calibration_sequence", lambda: False)()
        )
        if (
            has_open_sequence
            or manager.activeCalibration is not None
            or len(getattr(manager, "calibration_queue", None) or []) > 0
        ):
            print('Stopping calibration')
            self._set_calibration_action_text("calibrate_all", use_default=True)
            self.controller.stop_calibration()
        else:
            self._start_volume_calibration(
                "droplet",
                "calibrate_all",
                lambda diagnostic_only_confirmed=False: self.controller.start_droplet_calibration_sequence(
                    pressure_scan_mode=self._get_calibrate_all_pressure_scan_mode(),
                    **(
                        {"diagnostic_only_confirmed": True}
                        if diagnostic_only_confirmed
                        else {}
                    ),
                ),
            )
        self._refresh_manual_control_lock_state()

    def toggle_start_pw_sweep(self):
        """
        Start/stop running 'Calibrate All' for a sweep of pulse widths.
        Uses CalibrationManager's built-in sweep orchestration.
        """
        mgr = self.model.calibration_manager

        # If a sweep is active, stop it
        if mgr.is_pulsewidth_sweep_active():
            self._set_calibration_action_text("pulsewidth_sweep", use_default=True)
            mgr.stop_pulsewidth_sweep()
            self._refresh_manual_control_lock_state()
            return

        # If a calibration is currently running (single or queue), stop it first
        if mgr.activeCalibration is not None or len(mgr.calibration_queue) > 0:
            # mirror your other toggle patterns (stop via controller)
            try:
                self.controller.stop_calibration()
            except Exception:
                pass  # if controller not available, fall back to manager.stop()
            mgr.stop()
            # After stopping, fall through to start fresh

        # Read and validate PW range
        pw_start = int(self.pw_start_spin.value())
        pw_end   = int(self.pw_end_spin.value())
        pw_step  = int(self.pw_step_spin.value())

        if pw_step <= 0:
            QtWidgets.QMessageBox.warning(self, "Invalid step", "Pulse width step must be > 0.")
            return
        if pw_start == pw_end:
            QtWidgets.QMessageBox.warning(self, "Invalid range", "Start and end pulse widths cannot be equal.")
            return

        allowed, diagnostic_only_confirmed = self._confirm_diagnostic_only_calibration()
        if not allowed:
            self._set_calibration_action_text("pulsewidth_sweep", use_default=True)
            self._refresh_manual_control_lock_state()
            return

        # Update button and kick off sweep
        self._set_calibration_action_text("pulsewidth_sweep", "Stop PW Range")
        mgr.start_pulsewidth_sweep(
            pw_start,
            pw_end,
            pw_step,
            diagnostic_only_confirmed=diagnostic_only_confirmed,
        )
        self._refresh_manual_control_lock_state()

    def on_readiness_changed(self, readiness: dict):
        """
        Updates the UI based on the readiness of each calibration component.
        Applies a clear visual indication for inactive buttons.
        """
        self._last_calibration_readiness = {
            str(key): dict(value or {})
            for key, value in dict(readiness or {}).items()
        }
        self._apply_cached_calibration_readiness()

    def _apply_cached_calibration_readiness(self):
        if bool(getattr(self, "simulation_workflow_mode", False)):
            self._refresh_synthetic_workflow_controls()
            return
        readiness = dict(getattr(self, "_last_calibration_readiness", {}) or {})
        for key, action_key in getattr(self, "_calibration_readiness_button_specs", ()):
            if str(key) == "online_stream_calibration":
                continue
            info = dict(readiness.get(str(key), {}) or {})
            if not info:
                continue
            self._set_calibration_action_state(
                action_key,
                bool(info.get("ready")),
                info.get("missing"),
            )
        self._recompute_online_stream_button_state()
        self._recompute_stream_calibration_sequence_button_state()
        self._recompute_droplet_calibration_sequence_button_state()
        self._render_pending_calibration_mode_confirmation()

    def _enable_non_readiness_calibration_buttons(self):
        for action_key in (
            "head_prime",
            "nozzle_position",
            "nozzle_focus",
            "droplet_emergence",
            "droplet_timecourse",
            "calibrate_all",
            "pulsewidth_sweep",
        ):
            self._set_calibration_action_enabled(action_key, True)

    def _get_start_p(self) -> float:
        return float(self.start_pressure_spin.value())
       
    def _set_btn_state(
        self,
        btn: QtWidgets.QPushButton,
        ready: bool,
        missing: list[str] | None = None,
        *,
        tooltip_override: str | None = None,
    ):
        """
        Uniform visual treatment for inactive buttons:
        - disabled state
        - greyed (opacity ~0.35)
        - forbidden cursor
        - tooltip listing missing prerequisites
        """
        btn.setEnabled(ready)

        # Tooltip + cursor
        if ready:
            btn.setToolTip(str(tooltip_override or ""))
            btn.setCursor(Qt.ArrowCursor)
        else:
            if tooltip_override:
                btn.setToolTip(str(tooltip_override))
            else:
                reason = ", ".join(missing or [])
                btn.setToolTip(f"Unavailable. Missing: {reason}" if reason else "Unavailable.")
            btn.setCursor(Qt.ForbiddenCursor)

        # Opacity effect (more obvious than default disabled styling)
        eff = btn.graphicsEffect()
        if ready:
            if isinstance(eff, QGraphicsOpacityEffect):
                btn.setGraphicsEffect(None)  # remove to restore native look
            # Clear any custom stylesheet if you added some elsewhere
            btn.setStyleSheet("")
        else:
            if not isinstance(eff, QGraphicsOpacityEffect):
                eff = QGraphicsOpacityEffect(btn)
                btn.setGraphicsEffect(eff)
            eff.setOpacity(0.35)  # tweak to taste

    def update_stage_and_log(self, stage: str, color_name: str):
        """Compatibility slot: retain only the current live status."""
        self.stageLabel.setText(f"Status: {stage}")

    def _bridge_get_calibration_manager(self):
        # Prefer the ExperimentModel-attached manager if present.
        return self.model.calibration_manager

    def _bridge_get_current_reagent_name(self) -> str | None:
        # Plan lookups need the design reagent name, not the display stock name.
        cm = self._bridge_get_calibration_manager()
        if cm is not None:
            try:
                identity_getter = getattr(cm, "_build_calibration_stock_identity_snapshot", None)
                if callable(identity_getter):
                    identity = identity_getter()
                    if isinstance(identity, dict):
                        r = identity.get("reagent_name") or (identity.get("stock_identity") or {}).get("reagent_name")
                        if r:
                            return str(r)
            except Exception:
                pass
        try:
            ph = self.model.rack_model.get_gripper_printer_head()
            if ph:
                r = ph.get_reagent_name()
                if r:
                    return str(r)
        except Exception:
            pass
        # Legacy fallback for older/fake managers that only expose a reagent-like string.
        if cm is not None:
            try:
                r = cm._safe_get_stock_solution()
                if r:
                    return str(r)
            except Exception:
                pass
        return None

    @staticmethod
    def _normalize_printing_mode_value(value, *, fallback="droplet") -> str | None:
        mode = str(value or "").strip().lower()
        if mode in ("droplet", "stream"):
            return mode
        if fallback is None:
            return None
        fb = str(fallback or "").strip().lower()
        return fb if fb in ("droplet", "stream") else "droplet"

    @staticmethod
    def _infer_printing_mode_from_volume(volume_nl, *, fallback="droplet") -> str:
        try:
            return "stream" if float(volume_nl) >= 40.0 else "droplet"
        except Exception:
            return DropletImagingDialog._normalize_printing_mode_value(fallback)

    @staticmethod
    def _printing_mode_label(mode: str | None) -> str:
        normalized = DropletImagingDialog._normalize_printing_mode_value(mode)
        return "Stream" if normalized == "stream" else "Droplet"

    def _bridge_resolve_current_printing_mode(self) -> str | None:
        try:
            ph = self.model.rack_model.get_gripper_printer_head()
        except Exception:
            ph = None
        if ph is not None:
            getter = getattr(ph, "get_printing_mode", None)
            if callable(getter):
                try:
                    mode = self._normalize_printing_mode_value(getter(), fallback=None)
                    if mode in ("droplet", "stream"):
                        return mode
                except Exception:
                    pass

        em = getattr(self.model, "experiment_model", None)
        reagent = self._bridge_get_current_reagent_name()
        if em is None or not reagent:
            return None

        try:
            fill_reagent = em.get_fill_reagent_name()
        except Exception:
            fill_reagent = None

        if reagent == fill_reagent:
            fill_volume = None
            try:
                fill_volume = em.metadata.get("fill_droplet_volume_nL")
            except Exception:
                pass
            return self._normalize_printing_mode_value(
                getattr(em, "metadata", {}).get("fill_printing_mode"),
                fallback=self._infer_printing_mode_from_volume(fill_volume),
            )

        try:
            key_opt = em.find_option_by_reagent_name(reagent)
        except Exception:
            key_opt = None
        if key_opt:
            _key, opt = key_opt
            return self._normalize_printing_mode_value(
                getattr(opt, "printing_mode", None),
                fallback=self._infer_printing_mode_from_volume(getattr(opt, "droplet_nL", None)),
            )

        return None

    def _summary_row_printing_mode(self, raw: dict | None) -> str | None:
        if not raw:
            return None
        phase = str(raw.get("phase") or "").strip().lower()
        fallback = "stream" if phase == "stream" else "droplet"
        return self._normalize_printing_mode_value(raw.get("printing_mode"), fallback=fallback)

    def _summary_row_mode_mismatch_message(self, raw: dict | None) -> str | None:
        if not raw:
            return None
        current_mode = self._bridge_resolve_current_printing_mode()
        result_mode = self._summary_row_printing_mode(raw)
        if raw.get("synthetic") is True:
            requested_mode = self._normalize_printing_mode_value(
                raw.get("original_printing_mode"),
                fallback=None,
            )
            if requested_mode == current_mode:
                return None
        if current_mode in (None, "") or result_mode in (None, "") or current_mode == result_mode:
            return None
        return (
            f"Selected result is for {self._printing_mode_label(result_mode).lower()} mode, "
            f"but the current reagent uses {self._printing_mode_label(current_mode).lower()} mode."
        )

    def _bridge_result_mode_pair(self, raw: dict | None):
        current_mode = self._bridge_resolve_current_printing_mode()
        result_mode = self._summary_row_printing_mode(raw)
        applied_mode = result_mode or current_mode
        return current_mode, applied_mode

    def _bridge_mode_switch_text(self, original_mode: str | None, applied_mode: str | None) -> str:
        if original_mode in (None, "") or applied_mode in (None, "") or original_mode == applied_mode:
            return ""
        return (
            f"Mode switch: {self._printing_mode_label(original_mode)} -> "
            f"{self._printing_mode_label(applied_mode)}"
        )

    def _confirm_bridge_mode_switch_if_needed(
        self,
        *,
        original_mode: str | None,
        applied_mode: str | None,
        old_volume_nL=None,
        new_volume_nL=None,
    ) -> bool:
        mode_text = self._bridge_mode_switch_text(original_mode, applied_mode)
        if not mode_text:
            return True

        def _fmt_volume(value):
            try:
                return f"{float(value):.3f} nL"
            except Exception:
                return "-"

        response = QtWidgets.QMessageBox.question(
            self,
            "Apply calibration as mode switch?",
            (
                "Apply this selected calibration by switching this reagent's execution mode?\n\n"
                f"{mode_text}\n"
                f"Ejection volume: {_fmt_volume(old_volume_nL)} -> {_fmt_volume(new_volume_nL)}\n\n"
                "Review the preview table before continuing. The target errors, ejection counts, "
                "and printed volumes may change."
            ),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        return response == QtWidgets.QMessageBox.Yes

    def _bridge_default_fill_droplet_volume_nL(self) -> float:
        em = getattr(self.model, "experiment_model", None)
        default_getter = getattr(em, "_default_fill_droplet_volume_nl", None)
        if callable(default_getter):
            try:
                return float(default_getter())
            except Exception:
                pass
        return 9.0

    def _bridge_fill_droplet_volume_nL(self, em) -> float:
        metadata = getattr(em, "metadata", {}) or {}
        if "fill_droplet_volume_nL" in metadata:
            return float(metadata.get("fill_droplet_volume_nL"))
        return self._bridge_default_fill_droplet_volume_nL()

    def _bridge_get_current_design_droplet_volume_nL(self) -> float | None:
        em = getattr(self.model, "experiment_model", None)
        reagent = self._bridge_get_current_reagent_name()
        if em is None or not reagent:
            return None
        try:
            if reagent == em.get_fill_reagent_name():
                return self._bridge_fill_droplet_volume_nL(em)
        except Exception:
            pass
        try:
            key_opt = em.find_option_by_reagent_name(reagent)
        except Exception:
            key_opt = None
        if not key_opt:
            return None
        _key, opt = key_opt
        try:
            return float(opt.droplet_nL)
        except Exception:
            return None

    def _get_calibration_memory_target_volume_nL(self) -> float | None:
        target = self._bridge_get_current_design_droplet_volume_nL()
        if target is not None:
            return target
        try:
            mean_nL, _source = self._preferred_char_mean_nL()
        except Exception:
            mean_nL = None
        try:
            return float(mean_nL) if mean_nL is not None else None
        except Exception:
            return None

    @staticmethod
    def _calibration_memory_source_label(aggregation_level: str | None) -> str:
        mapping = {
            "exact_pair": "Exact pair",
            "exact_reagent_head_type": "Reagent + head type",
            "reagent_family_head_type": "Reagent family + head type fallback",
            "reagent_only": "Reagent-only fallback",
            "head_type_only": "Head-type fallback",
        }
        return mapping.get(str(aggregation_level or ""), str(aggregation_level or "Unknown"))

    @staticmethod
    def _calibration_memory_mode_description(mode: str | None) -> str:
        mode = str(mode or "advisory")
        if mode == "off":
            return "Mode: off. No automatic prior steering; this panel is manual only."
        if mode == "seed_start":
            return "Mode: seed_start. Runtime may also seed startup internally; this button only preloads dialog controls."
        return "Mode: advisory. Recommendation is visible, but calibration stays manual unless you click apply."

    @staticmethod
    def _format_pressure_band_psi(band) -> str:
        if not isinstance(band, (list, tuple)) or len(band) != 2:
            return "-"
        try:
            lo = float(min(band[0], band[1]))
            hi = float(max(band[0], band[1]))
        except Exception:
            return "-"
        return f"{lo:.3f}-{hi:.3f} psi"

    @staticmethod
    def _calibration_memory_preview_fingerprint(preview: dict | None):
        preview = dict(preview or {})
        prior = dict(preview.get("prior") or {})
        return (
            bool(preview.get("candidate_found")),
            str(prior.get("aggregation_level") or ""),
            prior.get("pulse_width_us"),
            prior.get("recommended_pressure_psi"),
            prior.get("recommendation_confidence_adjusted", prior.get("recommendation_confidence")),
            tuple(prior.get("source_run_ids") or []),
        )

    def _bridge_refresh_design_labels(self):
        em = self.model.experiment_model
        reagent = self._bridge_get_current_reagent_name()
        self.bridge_reagent_label.setText(f"Reagent: {reagent or '—'}")

        # Special case: fill reagent
        if reagent and reagent == em.get_fill_reagent_name():
            dv = self._bridge_fill_droplet_volume_nL(em)
            self.bridge_design_dv_label.setText(f"Design droplet volume (nL): {dv:.3f}  (fill)")
            self.bridge_design_targets_label.setText("Design targets: — (fill top-up)")
            self.bridge_design_stock_label.setText("Stock concentration(s): —")
            self._bridge_clear_preview()
            self.refresh_calibration_memory_recommendation()
            return

        # Normal reagents (unchanged)
        key_opt = em.find_option_by_reagent_name(reagent) if reagent else None
        if not key_opt:
            self.bridge_design_dv_label.setText("Design droplet volume (nL): —")
            self.bridge_design_targets_label.setText("Design targets: —")
            self.bridge_design_stock_label.setText("Stock concentration(s): —")
            return

        key, opt = key_opt
        self.bridge_design_dv_label.setText(f"Design droplet volume (nL): {opt.droplet_nL:.3f}")
        targets = em.get_targets_for_key(key)
        self.bridge_design_targets_label.setText(
            "Design targets: " + (", ".join(f"{t:g}" for t in targets) if targets else "—")
        )
        plan_getter = getattr(
            em,
            "get_calibration_application_plan_for_key",
            em.get_plan_for_key,
        )
        plan = plan_getter(key)
        if not plan:
            self.bridge_design_stock_label.setText("Stock concentration(s): —")
        else:
            if plan["n_stocks"] == 1:
                scs = [plan["stocks"][0]["stock_concentration"]]
            else:
                scs = [plan["stocks"][0]["stock_concentration"], plan["stocks"][1]["stock_concentration"]]
            try:
                units = plan["stocks"][0].get("units", "")
            except Exception:
                units = ""
            scs_txt = ", ".join(f"{float(c):.4g}" for c in scs)
            self.bridge_design_stock_label.setText(f"Stock concentration(s): {scs_txt} {units}")
        self._bridge_clear_preview()
        
    def hideEvent(self, event):
        self._close_recovery_for_parent()
        super().hideEvent(event)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._startup_focus_initialized:
            self._startup_focus_initialized = True
            QTimer.singleShot(0, lambda: self.setFocus(QtCore.Qt.OtherFocusReason))
        # populate the labels when the dialog appears
        self._bridge_refresh_design_labels()
        self.refresh_calibration_memory_recommendation(force_log=True)
        self._set_equal_panel_widths()
        self._refresh_manual_control_lock_state()
        self._request_live_pressure_render()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._set_equal_panel_widths()

    def _render_calibration_memory_recommendation(self, preview: dict | None):
        preview = dict(preview or {})
        prior = dict(preview.get("prior") or {})
        mode = str(preview.get("mode") or "advisory")
        memory_enabled = bool(preview.get("memory_enabled", True))
        if hasattr(self, "enable_calibration_memory_checkbox"):
            self.enable_calibration_memory_checkbox.blockSignals(True)
            try:
                self.enable_calibration_memory_checkbox.setChecked(memory_enabled)
            finally:
                self.enable_calibration_memory_checkbox.blockSignals(False)
        self.memory_recommendation_mode_label.setText(
            "Mode: disabled. Calibration memory writes and prior lookup are off."
            if not memory_enabled
            else self._calibration_memory_mode_description(mode)
        )

        if not memory_enabled:
            self.memory_recommendation_status_label.setText(
                "Calibration memory is disabled. Calibration uses the legacy startup path."
            )
            self.memory_recommendation_seed_label.setText("Seed: -")
            self.memory_recommendation_expected_label.setText("Expected: -")
            self.memory_recommendation_refresh_btn.setEnabled(True)
            self.memory_recommendation_apply_btn.setEnabled(False)
            self.memory_recommendation_apply_btn.setToolTip("Calibration memory is disabled.")
            self.memory_recommendation_ignore_btn.setEnabled(False)
            self.memory_recommendation_ignore_btn.setToolTip("")
            return

        if not prior:
            self.memory_recommendation_status_label.setText(
                preview.get("history_message") or "No prior found for the current reagent / printer-head / pulse-width context."
            )
            self.memory_recommendation_seed_label.setText("Seed: -")
            self.memory_recommendation_expected_label.setText("Expected: -")
            self.memory_recommendation_apply_btn.setEnabled(False)
            self.memory_recommendation_apply_btn.setToolTip("No recommendation is available to preload.")
            self.memory_recommendation_ignore_btn.setEnabled(False)
            self.memory_recommendation_ignore_btn.setToolTip("")
            return

        source_label = self._calibration_memory_source_label(prior.get("aggregation_level"))
        confidence = prior.get("recommendation_confidence_adjusted", prior.get("recommendation_confidence"))
        conf_text = "-"
        try:
            conf_text = f"{float(confidence):.2f}"
        except Exception:
            pass
        source_runs = int(prior.get("contributing_runs") or 0)
        pulse_match = str(prior.get("pulse_match_type") or "")
        pulse_match_text = "exact pulse" if pulse_match == "exact" else ("nearest pulse" if pulse_match else "pulse n/a")
        authority_prefix = "Best prior"
        if str(prior.get("aggregation_level") or "") in {"reagent_family_head_type", "reagent_only", "head_type_only"}:
            authority_prefix = "Fallback prior"
        if not bool(preview.get("manual_apply_allowed")):
            authority_prefix = "Reference prior"
        self.memory_recommendation_status_label.setText(
            f"{authority_prefix}: {source_label} | confidence {conf_text} | {pulse_match_text} | {source_runs} run(s)"
        )

        seed_values = dict(preview.get("seed_values") or {})
        seed_pressure = seed_values.get("start_pressure_psi", prior.get("recommended_pressure_psi"))
        seed_parts = []
        if prior.get("pulse_width_us") is not None:
            try:
                seed_parts.append(f"PW {int(prior.get('pulse_width_us'))} us")
            except Exception:
                pass
        if seed_pressure is not None:
            try:
                seed_parts.append(f"start {float(seed_pressure):.3f} psi")
            except Exception:
                pass
        band = (
            prior.get("stable_single_droplet_band_psi")
            or prior.get("recommended_pressure_band_psi")
            or prior.get("trajectory_pressure_band_psi")
        )
        if band is not None:
            seed_parts.append(f"band {self._format_pressure_band_psi(band)}")
        if prior.get("emergence_time_us") is not None:
            try:
                seed_parts.append(f"emergence {int(prior.get('emergence_time_us'))} us")
            except Exception:
                pass
        self.memory_recommendation_seed_label.setText(
            "Seed: " + ("; ".join(seed_parts) if seed_parts else "-")
        )

        expected_parts = []
        if prior.get("expected_mean_volume_nL") is not None:
            try:
                expected_parts.append(f"volume {float(prior.get('expected_mean_volume_nL')):.3f} nL")
            except Exception:
                pass
        if prior.get("expected_cv_pct") is not None:
            try:
                expected_parts.append(f"CV {float(prior.get('expected_cv_pct')):.2f}%")
            except Exception:
                pass
        if prior.get("run_to_run_volume_cv_pct") is not None:
            try:
                expected_parts.append(f"run-to-run CV {float(prior.get('run_to_run_volume_cv_pct')):.2f}%")
            except Exception:
                pass
        if prior.get("source_run_ids"):
            expected_parts.append(f"sources {len(prior.get('source_run_ids') or [])}")
        if not bool(preview.get("manual_apply_allowed")):
            reason = str(preview.get("manual_apply_reason") or "")
            if reason:
                expected_parts.append(f"manual apply disabled: {reason}")
        self.memory_recommendation_expected_label.setText(
            "Expected: " + ("; ".join(expected_parts) if expected_parts else "-")
        )

        can_apply = bool(preview.get("manual_apply_allowed")) and bool(seed_values)
        self.memory_recommendation_apply_btn.setEnabled(can_apply)
        self.memory_recommendation_apply_btn.setToolTip(
            "" if can_apply else f"Recommendation is reference-only: {preview.get('manual_apply_reason') or 'not qualified'}."
        )
        self.memory_recommendation_ignore_btn.setEnabled(True)
        self.memory_recommendation_ignore_btn.setToolTip("Keep the current manual startup values and ignore this recommendation.")
        if DropletImagingDialog._is_calibration_busy(self):
            self.memory_recommendation_apply_btn.setEnabled(False)
            self.memory_recommendation_apply_btn.setToolTip("Unavailable while calibration is running.")

    def _on_history_ready(self, error):
        if error:
            manager = self._bridge_get_calibration_manager()
            self._memory_recommendation_preview = {
                "history_message": error,
                "memory_enabled": manager.get_calibration_memory_enabled(),
            }
            self._render_calibration_memory_recommendation(self._memory_recommendation_preview)
            return
        self.refresh_calibration_memory_recommendation()

    def refresh_calibration_memory_recommendation(self, *, force_log: bool = False):
        if getattr(self, "_memory_recommendation_refresh_active", False):
            return dict(getattr(self, "_memory_recommendation_preview", {}) or {})

        self._memory_recommendation_refresh_active = True
        try:
            cm = self._bridge_get_calibration_manager()
            if cm is None:
                self._memory_recommendation_preview = None
                self._render_calibration_memory_recommendation({})
                return None
            try:
                target_pulse = int(self.print_pulse_width_spinbox.value())
            except Exception:
                target_pulse = None
            target_volume = self._get_calibration_memory_target_volume_nL()
            try:
                prepare = getattr(cm, "prepare_advisory_index", None)
                if callable(prepare) and prepare():
                    self._memory_recommendation_preview = {"history_message": "Checking calibration history…"}
                    self._render_calibration_memory_recommendation(self._memory_recommendation_preview)
                    return self._memory_recommendation_preview
                preview = cm.preview_calibration_memory_recommendation(
                    target_pulse_width_us=target_pulse,
                    target_volume_nl=target_volume,
                )
            except Exception as e:
                print(f"[CalibrationMemoryUI] preview failed: {e}")
                preview = {
                    "mode": "advisory",
                    "candidate_found": False,
                    "prior": None,
                    "qualification": {},
                    "seed_values": {},
                    "manual_apply_allowed": False,
                    "manual_apply_reason": "preview_error",
                }
            self._memory_recommendation_preview = dict(preview or {})
            self._render_calibration_memory_recommendation(self._memory_recommendation_preview)

            prior = dict(self._memory_recommendation_preview.get("prior") or {})
            fingerprint = self._calibration_memory_preview_fingerprint(self._memory_recommendation_preview)
            should_log = bool(force_log)
            if not should_log:
                try:
                    should_log = bool(self.isVisible())
                except Exception:
                    should_log = True
            if prior and should_log and (force_log or fingerprint != self._memory_recommendation_logged_fingerprint):
                try:
                    cm.record_calibration_memory_ui_interaction(
                        "shown",
                        self._memory_recommendation_preview,
                        extra={"visible_in_dialog": True},
                    )
                except Exception as e:
                    print(f"[CalibrationMemoryUI] show log failed: {e}")
                self._memory_recommendation_logged_fingerprint = fingerprint
            elif not prior:
                self._memory_recommendation_logged_fingerprint = None
            return self._memory_recommendation_preview
        finally:
            self._memory_recommendation_refresh_active = False

    def apply_calibration_memory_recommendation(self):
        if DropletImagingDialog._is_calibration_busy(self):
            return
        preview = dict(getattr(self, "_memory_recommendation_preview", None) or {})
        prior = dict(preview.get("prior") or {})
        if not prior:
            QtWidgets.QMessageBox.information(self, "Recommendation", "No recommendation is available to apply.")
            return
        if not bool(preview.get("manual_apply_allowed")):
            QtWidgets.QMessageBox.information(
                self,
                "Recommendation",
                f"This recommendation is shown for reference only: {preview.get('manual_apply_reason') or 'not qualified for direct apply'}.",
            )
            return

        seed_values = dict(preview.get("seed_values") or {})
        seed_pressure = seed_values.get("start_pressure_psi", prior.get("recommended_pressure_psi"))
        if seed_pressure is None:
            QtWidgets.QMessageBox.warning(self, "Recommendation", "The recommendation does not include a usable start pressure.")
            return
        try:
            seed_pressure = float(seed_pressure)
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Recommendation", "The recommended start pressure is not numeric.")
            return
        seed_pressure = min(max(seed_pressure, float(self.hw_lo)), float(self.hw_hi))

        recommended_pw = prior.get("pulse_width_us")
        try:
            recommended_pw = None if recommended_pw is None else int(round(float(recommended_pw)))
        except Exception:
            recommended_pw = None

        if recommended_pw is not None:
            DropletImagingDialog._sync_manual_spinbox_value(
                self,
                self.print_pulse_width_spinbox,
                recommended_pw,
                force=True,
            )
            self.handle_print_pulse_width_change(recommended_pw)

        self.start_pressure_spin.blockSignals(True)
        self.start_pressure_spin.setValue(seed_pressure)
        self.start_pressure_spin.blockSignals(False)
        self.set_start_pressure(seed_pressure)

        cm = self._bridge_get_calibration_manager()
        if cm is not None:
            try:
                cm.record_calibration_memory_ui_interaction(
                    "applied",
                    preview,
                    extra={
                        "seeded_start_pressure_psi": seed_pressure,
                        "seeded_pulse_width_us": recommended_pw,
                    },
                )
            except Exception as e:
                print(f"[CalibrationMemoryUI] apply log failed: {e}")

        source_label = self._calibration_memory_source_label(prior.get("aggregation_level"))
        if recommended_pw is not None:
            self.stageLabel.setText(
                f"Status: Loaded recommended seed ({source_label}, PW {recommended_pw} us, start {seed_pressure:.3f} psi)"
            )
        else:
            self.stageLabel.setText(
                f"Status: Loaded recommended seed ({source_label}, start {seed_pressure:.3f} psi)"
            )

    def ignore_calibration_memory_recommendation(self):
        preview = dict(getattr(self, "_memory_recommendation_preview", None) or {})
        prior = dict(preview.get("prior") or {})
        if not prior:
            return
        cm = self._bridge_get_calibration_manager()
        if cm is not None:
            try:
                cm.record_calibration_memory_ui_interaction(
                    "ignored",
                    preview,
                    extra={"reason": "user_kept_manual_start"},
                )
            except Exception as e:
                print(f"[CalibrationMemoryUI] ignore log failed: {e}")
        self.stageLabel.setText("Status: Keeping manual calibration start values")

    # def _bridge_preview_from_last_char(self):
    #     cm = self._bridge_get_calibration_manager()
    #     if cm is None:
    #         QtWidgets.QMessageBox.warning(self, "Preview", "No calibration manager available.")
    #         return
    #     mean_nL = cm.get_last_characterization_mean_nL()
    #     if not mean_nL:
    #         QtWidgets.QMessageBox.information(self, "Preview", "No recent characterization found for this stock.")
    #         return

    #     em = self.model.experiment_model
    #     reagent = self._bridge_get_current_reagent_name()
    #     key_opt = em.find_option_by_reagent_name(reagent) if reagent else None
    #     if not key_opt:
    #         QtWidgets.QMessageBox.warning(self, "Preview", "Could not match current reagent to the experiment design.")
    #         return
    #     key, _opt = key_opt

    #     preview = em.preview_requantized_for_option(key, float(mean_nL))
    #     if not preview.get("ok"):
    #         QtWidgets.QMessageBox.warning(self, "Preview", preview.get("reason", "Preview failed."))
    #         return

    #     # Fill table
    #     self._bridge_fill_preview_table(preview)
    #     # In step 1 we still keep apply disabled (we’ll enable in Step 2)
    #     self.bridge_apply_btn.setEnabled(True)

    def _bridge_fill_preview_table(self, preview: dict):
        rows = preview.get("per_well_rows") or preview.get("rows") or []
        nstocks = preview.get("n_stocks", 1)
        self.bridge_table.clearContents()
        self.bridge_table.setRowCount(len(rows))

        if nstocks == 1:
            # columns: Target, Achievable, Error, Drops, Δ/drop, Printed nL (new), Δ printed nL
            for r, row in enumerate(rows):
                self.bridge_table.setItem(r, 0, QtWidgets.QTableWidgetItem(_format_bridge_number(row["target_final"], 2)))
                self.bridge_table.setItem(r, 1, QtWidgets.QTableWidgetItem(_format_bridge_number(row["achieved_final"], 2)))
                self.bridge_table.setItem(r, 2, QtWidgets.QTableWidgetItem(_format_bridge_error_percent(row["error"], row["target_final"])))
                self.bridge_table.setItem(r, 3, QtWidgets.QTableWidgetItem(str(row["drops"])))
                self.bridge_table.setItem(r, 4, QtWidgets.QTableWidgetItem(
                    _format_bridge_number(row["delta_per_drop"], 4, trim=True, suffix=f' {row["units"]}/drop')
                ))
                self.bridge_table.setItem(r, 5, QtWidgets.QTableWidgetItem(_format_bridge_number(row["printed_nL_new"], 2, suffix=" nL")))
                self.bridge_table.setItem(r, 6, QtWidgets.QTableWidgetItem(_format_bridge_number(row["printed_nL_shift"], 2, signed=True, suffix=" nL")))
        else:
            # For two-stock, show a+b and indicate tuple in 'Drops'; Δ/drop shows "d1 | d2"
            for r, row in enumerate(rows):
                drops = row["drops"]; a, b = drops
                dtxt = (
                    f'{_format_bridge_number(row["delta_per_drop_leg1"], 4, trim=True)} | '
                    f'{_format_bridge_number(row["delta_per_drop_leg2"], 4, trim=True)} {row["units"]}/drop'
                )
                self.bridge_table.setItem(r, 0, QtWidgets.QTableWidgetItem(_format_bridge_number(row["target_final"], 2)))
                self.bridge_table.setItem(r, 1, QtWidgets.QTableWidgetItem(_format_bridge_number(row["achieved_final"], 2)))
                self.bridge_table.setItem(r, 2, QtWidgets.QTableWidgetItem(_format_bridge_error_percent(row["error"], row["target_final"])))
                self.bridge_table.setItem(r, 3, QtWidgets.QTableWidgetItem(f'({a},{b}) = {a+b}'))
                self.bridge_table.setItem(r, 4, QtWidgets.QTableWidgetItem(dtxt))
                self.bridge_table.setItem(r, 5, QtWidgets.QTableWidgetItem(_format_bridge_number(row["printed_nL_new"], 2, suffix=" nL")))
                self.bridge_table.setItem(r, 6, QtWidgets.QTableWidgetItem(_format_bridge_number(row["printed_nL_shift"], 2, signed=True, suffix=" nL")))

        self._label_execution_preview_rows(rows)
        self.bridge_table.resizeColumnsToContents()
        self.bridge_table.resizeRowsToContents()

    def _bridge_clear_preview(self):
        self._bridge_clear_preview_with_status()

    def _populate_bridge_preview_table(self, preview: dict):
        rows = preview.get("per_well_rows") or preview.get("rows", [])
        self.bridge_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            # small helpers
            def it(v): 
                return QtWidgets.QTableWidgetItem("" if v is None else str(v))
            # columns: "Target", "Achievable", "Error (%)", "Drops", "Δ/drop", "Printed nL (new)", "Δ printed nL"
            self.bridge_table.setItem(i, 0, it(_format_bridge_number(r["target_final"], 2)))
            self.bridge_table.setItem(i, 1, it(_format_bridge_number(r["achieved_final"], 2)))
            self.bridge_table.setItem(i, 2, it(_format_bridge_error_percent(r["error"], r["target_final"])))

            drops = r.get("drops")
            drops_txt = f"{drops[0]}+{drops[1]}" if isinstance(drops, tuple) else str(int(drops))
            self.bridge_table.setItem(i, 3, it(drops_txt))

            if "delta_per_drop" in r:
                d_txt = _format_bridge_number(r["delta_per_drop"], 4, trim=True)
            else:
                d_txt = (
                    f'{_format_bridge_number(r["delta_per_drop_leg1"], 4, trim=True)} | '
                    f'{_format_bridge_number(r["delta_per_drop_leg2"], 4, trim=True)}'
                )
            self.bridge_table.setItem(i, 4, it(d_txt))

            self.bridge_table.setItem(i, 5, it(_format_bridge_number(r["printed_nL_new"], 2)))
            self.bridge_table.setItem(i, 6, it(_format_bridge_number(r["printed_nL_shift"], 2, signed=True)))

        self._label_execution_preview_rows(rows)

    def _label_execution_preview_rows(self, rows):
        self.bridge_table.setVerticalHeaderLabels([
            str(row.get("well_id") or i + 1) for i, row in enumerate(rows)])
        for i, row in enumerate(rows):
            if "projected_final_volume_nL" not in row:
                continue
            tooltip = (f"Well {row['well_id']}: projected final volume "
                       f"{row['projected_final_volume_nL']:.6g} nL. "
                       "Concentrations use planned calibrated drops plus configured nonprinted liquid.")
            for column in (1, 2, 4):
                item = self.bridge_table.item(i, column)
                if item is not None:
                    item.setToolTip(tooltip)
                    if not row.get("concentration_defined", True):
                        item.setText("—")

    def _bridge_preview_from_last_char(self):
        _, raw = self._selected_summary_row()
        if not raw:
            QtWidgets.QMessageBox.information(
                self,
                "Preview",
                "Select a characterization result to preview.",
            )
            return

        self._refresh_bridge_preview_from_selection()
        if self._bridge_preview_payload is None:
            QtWidgets.QMessageBox.information(
                self,
                "Preview",
                str(self.bridge_status_label.text() or "Preview unavailable."),
            )
            return

        mean_nL = self._selected_summary_mean_nL()
        if mean_nL is not None:
            self.stageLabel.setText(f"Status: Preview using selected result ({mean_nL:.3f} nL)")
        return

        cm = self._bridge_get_calibration_manager()
        if cm is None:
            QtWidgets.QMessageBox.warning(self, "Preview", "No calibration manager available.")
            return

        mean_nL, source = self._preferred_char_mean_nL()
        if mean_nL is None:
            QtWidgets.QMessageBox.information(
                self, "Preview",
                "No characterization found (selected row has no mean and no recent result exists)."
            )
            return

        try:
            mean_nL = float(mean_nL)
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Preview", "Characterization mean is not numeric.")
            return
        if mean_nL <= 0:
            QtWidgets.QMessageBox.warning(self, "Preview", "Characterization mean must be > 0.")
            return

        em = self.model.experiment_model
        reagent = self._bridge_get_current_reagent_name()
        if not reagent:
            QtWidgets.QMessageBox.warning(self, "Preview", "No current reagent detected.")
            return

        # Optional: warn if selected row was flagged invalid (still allow preview)
        if source == "selected":
            _, raw = self._selected_summary_row()
            if raw and raw.get("valid") is False:
                QtWidgets.QMessageBox.information(
                    self, "Using flagged condition",
                    "The selected row was flagged invalid; preview will still use its mean volume."
                )

        # --- Special case: fill reagent ---
        if reagent == em.get_fill_reagent_name():
            preview = em.preview_fill_requantized(mean_nL)
            if not preview.get("ok"):
                QtWidgets.QMessageBox.warning(self, "Preview", preview.get("reason", "Preview failed."))
                return

            # Reuse the existing single-row table fill
            self.bridge_table.clearContents()
            self.bridge_table.setRowCount(1)
            row = preview["rows"][0]

            def _it(txt):
                return QtWidgets.QTableWidgetItem("" if txt is None else str(txt))

            self.bridge_table.setItem(0, 0, _it("—"))
            self.bridge_table.setItem(0, 1, _it("—"))
            self.bridge_table.setItem(0, 2, _it("—"))
            self.bridge_table.setItem(0, 3, _it(preview["total_drops_new"]))
            self.bridge_table.setItem(0, 4, _it(_format_bridge_number(mean_nL, 4, trim=True, suffix=" nL/drop")))
            self.bridge_table.setItem(0, 5, _it(_format_bridge_number(row["printed_nL_new"], 2, suffix=" nL")))
            self.bridge_table.setItem(0, 6, _it(_format_bridge_number(row["printed_nL_shift"], 2, signed=True, suffix=" nL")))
            self.bridge_table.resizeColumnsToContents()
            self.bridge_table.resizeRowsToContents()

            # Stash payload and enable Apply
            self._bridge_preview_payload = {
                "is_fill": True,
                "new_fill_nL": float(mean_nL),
                "execution_context": copy.deepcopy(preview.get("execution_context")),
                "target_counts_by_well": preview.get("target_counts_by_well"),
            }
            self.bridge_apply_btn.setEnabled(True)
            self.bridge_apply_btn.setToolTip("")
            return

        # --- Normal reagents ---
        try:
            key = em.find_key_for_reagent(reagent)  # -> (factor_name, option_or_None)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Preview", str(e))
            return

        eligibility = self._get_bridge_apply_eligibility()
        try:
            preview = em.preview_requantized_for_option(
                key,
                float(mean_nL),
                quantum=0.1,
                calibrated_stock_id=eligibility.get("stock_id"),
            )
        except TypeError as exc:
            if "calibrated_stock_id" not in str(exc):
                raise
            preview = em.preview_requantized_for_option(
                key,
                float(mean_nL),
                quantum=0.1,
            )
        if not preview.get("ok"):
            QtWidgets.QMessageBox.warning(self, "Preview", preview.get("reason", "Preview failed."))
            return

        self._populate_bridge_preview_table(preview)
        self._bridge_preview_payload = {
            "factor_name": key[0],
            "option_name": key[1],
            "new_droplet_nL": float(preview.get("new_droplet_nL", mean_nL)),
            "n_stocks": int(preview.get("n_stocks", 1)),
            "allocation_policy": preview.get("allocation_policy"),
            "stock_id": eligibility.get("stock_id"),
            "execution_context": copy.deepcopy(preview.get("execution_context")),
            "target_counts_by_well": preview.get("target_counts_by_well"),
        }
        can_apply = bool(eligibility.get("ok")) and self._bridge_preview_payload["n_stocks"] in (1, 2)
        self.bridge_apply_btn.setEnabled(can_apply)
        self.bridge_apply_btn.setToolTip(
            ""
            if can_apply
            else str(
                eligibility.get("message")
                or preview.get("reason")
                or "Calibration application is unavailable."
            )
        )
        self.stageLabel.setText(f"Status: Preview using {'selected row' if source=='selected' else 'latest'} ({mean_nL:.3f} nL)")

    @staticmethod
    def _bridge_shortfall_text(shortfall):
        if not shortfall:
            return ""
        prefix = "No fill stock is present. " if not shortfall["fill_available"] else ""
        return (f"{prefix}{len(shortfall['affected_rows'])} well(s) remain below the planned "
                f"printed volume; maximum shortfall {shortfall['max_shortfall_nL']:.3f} nL. "
                "The measurement can still be applied.")

    def _calibration_recovery_idle(self):
        state = getattr(self.controller, "get_array_run_state", lambda: "unknown")()
        checker = getattr(self.controller, "check_if_all_completed", None)
        if not callable(checker):
            checker = getattr(getattr(self.controller, "machine", None), "check_if_all_completed", None)
        return state in {"idle", "resume_ready"} and callable(checker) and bool(checker())

    def _recover_calibration_application(self):
        """Refresh presentation or explicitly activate saved state; never actuate."""
        blocked = self._selected_result_action_block_state()
        if blocked:
            self._set_bridge_status_message(blocked["preview_message"] +
                " The selected measurement is retained. Use Refresh / recover after this operation finishes.")
            return
        em = self.model.experiment_model
        eligibility = self._get_bridge_apply_eligibility()
        resume = em.get_execution_resume_eligibility() or {}
        can_activate = (em.get_execution_plan_source() == "persisted_execution_plan"
                        and not em.is_authoritative_execution_runtime_active()
                        and resume.get("can_activate_runtime"))
        if can_activate:
            if not self._calibration_recovery_idle():
                self._set_bridge_status_message("Waiting for the array to be idle and its command queue to finish. "
                                               "The measurement is retained; then use Refresh / recover.")
                return
            activate = getattr(self.main_window, "activate_authoritative_execution", None)
            if not callable(activate):
                self._set_bridge_status_message("Saved execution activation is unavailable in this window.")
                return
            expected_plan = em.get_execution_plan_snapshot()
            try:
                expected_context = em.calibration_activation_context()
            except Exception as exc:
                self._set_bridge_status_message(f"Saved execution needs investigation: {exc}")
                return
            answer = QtWidgets.QMessageBox.question(self, "Activate saved execution?",
                "Validate and activate this saved execution so calibration can continue? "
                "Saved counts and progress will be preserved. This does not start printing.",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
            if answer != QtWidgets.QMessageBox.Yes:
                return
            # The confirmation dialog runs the event loop: recheck before publication.
            if not self._calibration_recovery_idle():
                self._set_bridge_status_message("Execution became busy. Activation was not performed; try again when idle.")
                return
            if self.model.experiment_model is not em or em.get_execution_plan_snapshot() != expected_plan:
                self._set_bridge_status_message("The experiment changed. Review the current execution before activating it.")
                return
            try:
                if em.calibration_activation_context() != expected_context:
                    self._set_bridge_status_message("Execution files or progress changed during confirmation. "
                                                   "Activation was not performed; use Refresh / recover again.")
                    return
                activate()
            except Exception as exc:
                self._set_bridge_status_message(f"Saved execution could not be activated: {exc}")
                return
        self._invalidate_selected_characterization_readiness_cache()
        # Resolve the selected result again without resetting table filters or
        # losing the operator's selection during a runtime recovery.
        self._refresh_bridge_preview_from_selection()

    def _apply_calibration_with_retry(self, callback, *, source_experiment):
        """Offer one retry for I/O failure after guarded rollback; never loop."""
        if self.model.experiment_model is not source_experiment:
            raise RuntimeError("The experiment changed. Review its preview before applying.")
        _, selected = self._selected_summary_row()
        fingerprint = self._summary_row_fingerprint(selected) if selected else None
        try:
            return callback()
        except Exception as exc:
            cause = exc
            io_failure = False
            while cause is not None:
                io_failure |= isinstance(cause, OSError)
                cause = cause.__cause__
            em = self.model.experiment_model
            if (not io_failure or not getattr(em, "_calibration_retry_safe", False)
                    or em.get_execution_plan_snapshot() is None
                    or em.get_execution_plan_sync_error()):
                raise
            answer = QtWidgets.QMessageBox.question(self, "Retry calibration save?",
                f"Calibration could not be saved: {exc}\n\n"
                "The attempted revision was rolled back. Retry this measurement once?",
                QtWidgets.QMessageBox.Retry | QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Cancel)
            if answer != QtWidgets.QMessageBox.Retry:
                raise
            if self.model.experiment_model is not source_experiment:
                raise RuntimeError("The experiment changed. Review its preview before applying.") from exc
            _, current = self._selected_summary_row()
            if not current or self._summary_row_fingerprint(current) != fingerprint:
                raise RuntimeError("The selected measurement changed. Review its preview before applying.") from exc
            validation = self._validate_selected_characterization_candidate(current, require_idle=True)
            if not validation.get("ok"):
                raise RuntimeError(validation.get("message") or "The selected result is unavailable.") from exc
            return callback()

    def _handle_calibration_apply_error(self, exc, payload):
        em = self.model.experiment_model
        checker = getattr(em, "calibration_preview_needs_refresh", None)
        try:
            stale = callable(checker) and checker(payload.get("execution_context"))
        except Exception:
            stale = False
        if stale:
            self._refresh_bridge_preview_from_selection()
            self.bridge_status_label.setText(self.bridge_status_label.text() +
                " Execution changed after calibration preview. Preview refreshed; review the counts and click Apply again.")
            return
        self._set_bridge_status_message(f"Calibration not applied: {exc}\n"
            "The selected measurement is retained. Use Refresh / recover calibration to check again.")

    def _apply_previewed_droplet_volume(self):
        payload = getattr(self, "_bridge_preview_payload", None)
        if not payload:
            QtWidgets.QMessageBox.information(self, "Apply", "Nothing to apply.")
            return

        em = self.model.experiment_model
        raw = None
        selected_row_getter = getattr(self, "_selected_summary_row", None)
        if callable(selected_row_getter):
            try:
                _, raw = selected_row_getter()
            except Exception:
                raw = None
        candidate_validation = DropletImagingDialog._validate_selected_characterization_candidate(
            self,
            raw,
            require_idle=True,
        )
        if not candidate_validation.get("ok"):
            QtWidgets.QMessageBox.warning(
                self,
                "Apply failed",
                candidate_validation.get("message") or "The selected calibration candidate is unavailable.",
            )
            return
        resolved_row = candidate_validation.get("row")
        if isinstance(resolved_row, dict):
            raw = dict(resolved_row)

        eligibility_getter = getattr(self, "_get_bridge_apply_eligibility", None)
        eligibility = (
            eligibility_getter()
            if callable(eligibility_getter)
            else DropletImagingDialog._get_bridge_apply_eligibility(self)
        )
        if not eligibility.get("ok"):
            reason = str(
                eligibility.get("message")
                or "This calibration result cannot be applied to the experiment."
            )
            self._set_bridge_apply_button_state("unavailable", reason)
            self.bridge_status_label.setText(
                self._bridge_status_with_apply_eligibility(
                    self.bridge_status_label.text(),
                    eligibility,
                )
            )
            QtWidgets.QMessageBox.information(
                self,
                "Apply unavailable",
                reason,
            )
            return
        if int(payload.get("n_stocks", 1) or 1) == 2:
            preview_stock_id = str(payload.get("stock_id") or "")
            current_stock_id = str(eligibility.get("stock_id") or "")
            if not preview_stock_id or preview_stock_id != current_stock_id:
                reason = (
                    "The loaded printer head no longer matches the stock leg used for "
                    "this preview. Select the calibration result again before applying it."
                )
                self._set_bridge_apply_button_state("unavailable", reason)
                self.bridge_status_label.setText(reason)
                QtWidgets.QMessageBox.information(
                    self,
                    "Apply unavailable",
                    reason,
                )
                return

        mode_pair_getter = getattr(self, "_bridge_result_mode_pair", None)
        if callable(mode_pair_getter):
            current_mode, result_mode = mode_pair_getter(raw)
        else:
            current_mode, result_mode = None, None
        original_mode = (
            DropletImagingDialog._normalize_printing_mode_value(
                payload.get("original_printing_mode"),
                fallback=None,
            )
            or current_mode
        )
        applied_mode = (
            DropletImagingDialog._normalize_printing_mode_value(
                payload.get("applied_printing_mode"),
                fallback=None,
            )
            or result_mode
            or original_mode
        )

        def _prompt_manual_refuel_if_available(applied_calibration, completion_message, settings_result):
            prompt = getattr(self, "_prompt_post_apply_manual_refuel_check", None)
            if not callable(prompt):
                return False
            return bool(
                prompt(
                    applied_calibration,
                    completion_message,
                    settings_result=settings_result,
                )
            )

        def _audit_pending_text(result):
            if not isinstance(result, dict):
                return ""
            if result.get("volume_warning_audit_status") != "pending":
                return ""
            return (
                "Calibration was applied and its warning evidence was saved; "
                "audit timeline synchronization is pending."
            )

        # --- Special case: fill reagent
        if payload.get("is_fill"):
            try:
                old_fill_nL = self._bridge_get_current_design_droplet_volume_nL()
            except Exception:
                old_fill_nL = None
            new_fill_nL = float(payload["new_fill_nL"])
            confirmer = getattr(self, "_confirm_bridge_mode_switch_if_needed", None)
            if callable(confirmer):
                if not confirmer(
                    original_mode=original_mode,
                    applied_mode=applied_mode,
                    old_volume_nL=old_fill_nL,
                    new_volume_nL=new_fill_nL,
                ):
                    return

            applied_calibration = self._build_applied_imaging_calibration_payload(
                raw,
                new_fill_nL,
                source_row_fingerprint=payload.get("source_row_fingerprint"),
            )
            applied_calibration["original_printing_mode"] = original_mode
            applied_calibration["applied_printing_mode"] = applied_mode
            applied_calibration["printing_mode"] = applied_mode
            applied_calibration["execution_context"] = payload.get("execution_context")
            try:
                if eligibility.get("code") == "recalibration_review" and not review_recalibration(
                        self, em, payload, applied_calibration, eligibility["stock_id"]):
                    return
                out = self._apply_calibration_with_retry(lambda: em.apply_fill_droplet_volume(
                    new_fill_nL,
                    write_keys_if_assigned=True,
                    applied_calibration=applied_calibration,
                    printing_mode=applied_mode,
                ), source_experiment=em)
            except Exception as e:
                self._handle_calibration_apply_error(e, payload)
                return
            sync_mode = getattr(self, "_sync_loaded_printer_head_printing_mode", None)
            if callable(sync_mode):
                sync_mode(applied_mode)

            # Refresh UI tables that show the per-stock + fill totals
            if hasattr(self.main_window, "refresh_stock_table"):
                try:
                    self.main_window.refresh_stock_table()
                except Exception:
                    pass

            self._set_saved_applied_summary_row_fingerprint(payload.get("source_row_fingerprint"))
            self._sync_applied_summary_row_highlight()
            settings_result = self._apply_print_settings_for_applied_calibration(
                applied_calibration,
                run_label=applied_calibration.get("run_id") or (raw or {}).get("run_no") or "-",
            )
            self._bridge_clear_preview()
            self._bridge_refresh_design_labels()
            self.refresh_calibration_memory_recommendation()
            if not bool(settings_result.get("ok")):
                destination = (
                    "execution plan"
                    if callable(getattr(em, "get_execution_plan_snapshot", None))
                    and em.get_execution_plan_snapshot() is not None
                    else "design"
                )
                QtWidgets.QMessageBox.warning(
                    self,
                    "Settings not changed",
                    (
                        f"Calibration was applied to the {destination}, but the machine settings "
                        f"could not be changed.\n\n{settings_result.get('message', '')}"
                    ),
                )
            fill_message = (
                f"Updated fill ejection volume to {out['new_fill_nL']:.3f} nL."
                f"\nTotal fill drops: {out['total_drops_old']} -> {out['total_drops_new']} "
                f"({out['total_drops_delta']:+d})"
            )
            volume_warning = (out or {}).get("volume_warning")
            shortfall_text = self._bridge_shortfall_text((out or {}).get("volume_shortfall"))
            warning_text = DropletImagingDialog._bridge_volume_warning_text(volume_warning)
            if shortfall_text:
                warning_text = (warning_text + "\n" + shortfall_text).strip()
            if warning_text:
                fill_message = f"{fill_message}\n\n{warning_text}"
            audit_pending_text = _audit_pending_text(out)
            if audit_pending_text:
                fill_message = f"{fill_message}\n\n{audit_pending_text}"
            if _prompt_manual_refuel_if_available(
                applied_calibration,
                fill_message,
                settings_result,
            ):
                return
            message_box = (
                QtWidgets.QMessageBox.warning
                if volume_warning
                else QtWidgets.QMessageBox.information
            )
            message_box(
                self,
                "Applied (Fill)",
                (
                    ("Applied with volume warning.\n\n" if volume_warning else "")
                    + f"Updated fill ejection volume to {out['new_fill_nL']:.3f} nL."
                    f"\nTotal fill drops: {out['total_drops_old']} → {out['total_drops_new']} "
                    f"({out['total_drops_delta']:+d})"
                )
                    + (f"\n\n{warning_text}" if warning_text else "")
                    + (f"\n\n{audit_pending_text}" if audit_pending_text else "")
            )
            return

        # --- Normal reagents (existing logic) ---
        if payload.get("n_stocks", 1) not in (1, 2):
            QtWidgets.QMessageBox.warning(self, "Apply", "Two-stock plans aren’t supported for auto-apply yet.")
            return

        key = (payload["factor_name"], payload["option_name"])
        plan_getter = getattr(em, "_calibration_plan_with_stock_ids", None)
        if not callable(plan_getter):
            plan_getter = getattr(
                em,
                "get_calibration_application_plan_for_key",
                em.get_plan_for_key,
            )
        plan = plan_getter(key)
        if not plan:
            QtWidgets.QMessageBox.warning(self, "Apply", "No stock plan found; optimize first.")
            return

        try:
            plan_stocks = list(plan.get("stocks") or [])
            selected_stock_id = payload.get("stock_id") or eligibility.get("stock_id")
            selected_stock = next(
                (
                    stock
                    for stock in plan_stocks
                    if str(stock.get("stock_id") or "") == str(selected_stock_id or "")
                ),
                plan_stocks[0] if len(plan_stocks) == 1 else None,
            )
            if selected_stock is None:
                raise ValueError("The calibrated stock leg is unavailable.")
            cur_dv = float(selected_stock["droplet_volume_nL"])
        except Exception:
            cur_dv = None
        new_dv = float(payload["new_droplet_nL"])
        volume_unchanged = cur_dv is not None and abs(new_dv - cur_dv) < 1e-9
        confirmer = getattr(self, "_confirm_bridge_mode_switch_if_needed", None)
        if callable(confirmer):
            if not confirmer(
                original_mode=original_mode,
                applied_mode=applied_mode,
                old_volume_nL=cur_dv,
                new_volume_nL=new_dv,
            ):
                return

        applied_calibration = self._build_applied_imaging_calibration_payload(
            raw,
            new_dv,
            source_row_fingerprint=payload.get("source_row_fingerprint"),
        )
        applied_calibration["original_printing_mode"] = original_mode
        applied_calibration["applied_printing_mode"] = applied_mode
        applied_calibration["printing_mode"] = applied_mode
        applied_calibration["execution_context"] = payload.get("execution_context")
        applied_calibration["stock_id"] = (
            payload.get("stock_id") or eligibility.get("stock_id")
        )
        try:
            if eligibility.get("code") == "recalibration_review" and not review_recalibration(
                    self, em, payload, applied_calibration, eligibility["stock_id"]):
                return
            apply_result = self._apply_calibration_with_retry(lambda: em.apply_droplet_volume_for_option(
                payload["factor_name"],
                payload["option_name"],
                new_dv,
                write_keys_if_assigned=True,
                applied_calibration=applied_calibration,
                printing_mode=applied_mode,
            ), source_experiment=em)
        except NotImplementedError as e:
            QtWidgets.QMessageBox.warning(self, "Apply failed", str(e))
            return
        except Exception as e:
            self._handle_calibration_apply_error(e, payload)
            return
        sync_mode = getattr(self, "_sync_loaded_printer_head_printing_mode", None)
        if callable(sync_mode):
            sync_mode(applied_mode)

        self._set_saved_applied_summary_row_fingerprint(payload.get("source_row_fingerprint"))
        self._sync_applied_summary_row_highlight()
        settings_result = self._apply_print_settings_for_applied_calibration(
            applied_calibration,
            run_label=applied_calibration.get("run_id") or (raw or {}).get("run_no") or "-",
        )
        self._bridge_clear_preview()
        self._bridge_refresh_design_labels()
        self.refresh_calibration_memory_recommendation()
        if not bool(settings_result.get("ok")):
            destination = (
                "execution plan"
                if callable(getattr(em, "get_execution_plan_snapshot", None))
                and em.get_execution_plan_snapshot() is not None
                else "design"
            )
            QtWidgets.QMessageBox.warning(
                self,
                "Settings not changed",
                (
                    f"Calibration was applied to the {destination}, but the machine settings "
                    f"could not be changed.\n\n{settings_result.get('message', '')}"
                ),
            )
        reagent_label = f"{payload['factor_name']}{('/' + payload['option_name']) if payload['option_name'] else ''}"
        if volume_unchanged:
            message = f"Recorded applied imaging calibration for {reagent_label} at {new_dv:.3f} nL ejection volume."
        else:
            message = f"Updated {reagent_label} to {new_dv:.3f} nL ejection volume."
        if int((apply_result or {}).get("n_stocks", 1) or 1) == 2:
            companion_stock_id = str(
                (apply_result or {}).get("companion_stock_id") or "the companion stock"
            )
            changed_target_count = (apply_result or {}).get("changed_target_count")
            changed_text = (
                f" across {int(changed_target_count)} target level(s)"
                if changed_target_count is not None
                else ""
            )
            if (apply_result or {}).get("requantization_mode") == "constrained":
                message = (f"{message}\nRe-quantized the calibrated stock{changed_text}; "
                           f"{companion_stock_id} kept its committed counts and progress.")
            else:
                message = (
                    f"{message}\nJointly re-quantized both stock legs{changed_text}; "
                    f"{companion_stock_id} kept its existing ejection volume."
                )
        mode_switch_formatter = getattr(self, "_bridge_mode_switch_text", None)
        mode_switch_text = (
            mode_switch_formatter(original_mode, applied_mode)
            if callable(mode_switch_formatter)
            else ""
        )
        if mode_switch_text:
            message = f"{message}\n{mode_switch_text}."
        volume_warning = (apply_result or {}).get("volume_warning")
        shortfall_text = self._bridge_shortfall_text((apply_result or {}).get("volume_shortfall"))
        if shortfall_text:
            message += "\n\n" + shortfall_text
        warning_text = DropletImagingDialog._bridge_volume_warning_text(volume_warning)
        if warning_text:
            message = (
                f"Applied with volume warning.\n\n{message}"
                f"\n\n{warning_text}"
            )
        audit_pending_text = _audit_pending_text(apply_result)
        if audit_pending_text:
            message = f"{message}\n\n{audit_pending_text}"
        if _prompt_manual_refuel_if_available(
            applied_calibration,
            message,
            settings_result,
        ):
            return
        message_box = (
            QtWidgets.QMessageBox.warning
            if volume_warning
            else QtWidgets.QMessageBox.information
        )
        message_box(
            self,
            "Applied",
            message
        )
        
    def _selected_summary_row(self):
        """Return (row_index, dict_of_raw_values) from the selected table row or (None, None)."""
        selection_model = self.summary_table.selectionModel()
        if selection_model is None:
            return None, None
        sel = selection_model.selectedRows()
        if not sel:
            return None, None
        index = sel[0]
        row = index.row()

        try:
            raw = index.data(SUMMARY_RAW_ROW_ROLE)
            if isinstance(raw, dict):
                raw = dict(raw)
                raw["_row"] = row
                return row, raw
        except Exception:
            pass

        try:
            proxy_model = getattr(self, "summary_table_proxy_model", None)
            source_model = getattr(self, "summary_table_model", None)
            if proxy_model is not None and source_model is not None:
                source_index = proxy_model.mapToSource(index)
                getter = getattr(source_model, "raw_row_at", None)
                if callable(getter):
                    raw = getter(source_index.row())
                    if isinstance(raw, dict):
                        raw = dict(raw)
                        raw["_row"] = row
                        return row, raw
        except Exception:
            pass

        def _raw(col):
            item_getter = getattr(self.summary_table, "item", None)
            if not callable(item_getter):
                return None
            it = item_getter(row, col)
            return None if it is None else it.data(Qt.UserRole)

        # Columns: 0=Run #, 1=PW, 2=Pressure, 3=Mean, 4=CV, 5=Valid
        raw = {
            "run_no":       _raw(0),
            "pw_us":        _raw(1),
            "pressure_psi": _raw(2),
            "mean_nL":      _raw(3),
            "cv_pct":       _raw(4),
            "valid":        _raw(5),
            # optional: also keep display text for messages
            "_row": row,
        }
        return row, raw

    def _update_load_button_state(self):
        """Enable the Load button only when we have a usable selection."""
        _, raw = self._selected_summary_row()
        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        ok = bool(
            raw
            and mismatch_message is None
            and raw.get("pw_us") is not None
            and raw.get("pressure_psi") is not None
            and not DropletImagingDialog._is_calibration_busy(self)
        )
        self.load_selected_button.setEnabled(ok)
        if mismatch_message:
            self.load_selected_button.setToolTip(mismatch_message)
        else:
            self.load_selected_button.setToolTip(
                "Select a row above, then click to apply its PW and pressure."
            )
        self._update_recheck_button_state(raw=raw, mismatch_message=mismatch_message)

    def _summary_row_recheck_missing(self, raw):
        if not raw:
            return ["Selected characterization result"]
        if str(raw.get("row_state") or "") == "in_progress":
            return ["Calibration process completion"]
        mgr = getattr(getattr(self, "model", None), "calibration_manager", None)
        getter = getattr(mgr, "get_droplet_recheck_missing_requirements", None)
        if callable(getter):
            try:
                return list(getter(raw) or [])
            except Exception as exc:
                return [f"Recheck context unavailable ({exc})"]
        return ["Recheck support is unavailable"]

    def _update_recheck_button_state(
        self,
        *,
        raw=None,
        mismatch_message=None,
        readiness=None,
        blocked_state=None,
    ):
        if not hasattr(self, "recheck_selected_button"):
            return
        if blocked_state is None:
            blocked_state = self._selected_result_action_block_state()
        if blocked_state is not None:
            self.recheck_selected_button.setEnabled(False)
            self.recheck_selected_button.setToolTip(blocked_state["recheck_message"])
            return
        if raw is None:
            _, raw = self._selected_summary_row()
        if mismatch_message is None:
            mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if readiness is None:
            readiness = self._selected_characterization_readiness(
                raw,
                mismatch_message=mismatch_message,
            )
        missing = tuple(readiness.get("recheck_missing") or ())
        candidate_ok = bool(readiness.get("candidate_ok"))
        ok = bool(raw and candidate_ok and mismatch_message is None and not missing)
        self.recheck_selected_button.setEnabled(ok)
        if not candidate_ok:
            self.recheck_selected_button.setToolTip(
                readiness.get("candidate_message") or "Candidate unavailable."
            )
        elif mismatch_message:
            self.recheck_selected_button.setToolTip(mismatch_message)
        elif missing:
            self.recheck_selected_button.setToolTip("Recheck unavailable: " + ", ".join(str(item) for item in missing))
        else:
            self.recheck_selected_button.setToolTip(
                "Image this selected condition again using its original delay, position, and trajectory."
            )

    def _handle_summary_double_click(self, _item):
        """Double-click loads immediately (same as pressing the button)."""
        self.load_selected_summary_row()

    # NEW: return the selected row's mean droplet volume (nL) or None
    def _selected_summary_mean_nL(self) -> float | None:
        _, raw = self._selected_summary_row()
        if not raw:
            return None
        val = raw.get("mean_nL")
        try:
            v = float(val) if val is not None else None
            return v if (v is not None and v > 0) else None
        except Exception:
            return None

    # NEW: choose selected-row mean if available; else fall back to latest
    def _preferred_char_mean_nL(self):
        """
        Returns (mean_nL, source) where source ∈ {"selected", "latest"} or (None, None)
        """
        sel = self._selected_summary_mean_nL()
        if sel is not None:
            return sel, "selected"
        cm = self._bridge_get_calibration_manager()
        if cm is None:
            return None, None
        m = cm.get_last_characterization_mean_nL()
        try:
            return (float(m) if m is not None else None), "latest"
        except Exception:
            return None, None
        
    # NEW: keep preview button label/tooltips in sync with selection
    def _update_preview_button_label(self):
        if self._selected_summary_mean_nL() is not None:
            self.bridge_preview_btn.setText("Preview from selected row")
            self.bridge_preview_btn.setToolTip("Uses the selected table row’s mean droplet volume.")
        else:
            self.bridge_preview_btn.setText("Preview from last characterization")
            self.bridge_preview_btn.setToolTip("Uses the most recent valid characterization for this stock.")

    # NEW: one slot to update both controls when selection changes
    def _on_summary_selection_changed(self):
        self._update_load_button_state()
        self._update_preview_button_label()

    def load_selected_summary_row(self):
        """Apply the selected row's PW & pressure to the machine (atomically if possible)."""
        if DropletImagingDialog._is_calibration_busy(self):
            return
        _, raw = self._selected_summary_row()
        if not raw:
            return

        candidate_validation = self._validate_selected_characterization_candidate(raw)
        if not candidate_validation.get("ok"):
            QtWidgets.QMessageBox.warning(
                self,
                "Nothing to load",
                candidate_validation.get("message") or "Selected candidate is unavailable.",
            )
            return
        raw = dict(candidate_validation.get("row") or raw)

        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if mismatch_message:
            QtWidgets.QMessageBox.information(self, "Nothing to load", mismatch_message)
            return

        pw = raw.get("pw_us")
        pres = raw.get("pressure_psi")
        valid = raw.get("valid")
        result_set_no = raw.get("result_set_no")

        if pw is None or pres is None:
            QtWidgets.QMessageBox.information(self, "Nothing to load", "Selected row is missing PW or Pressure.")
            return

        # Clamp pressure to hardware bounds
        try:
            pres = float(pres)
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Invalid pressure", "Could not parse pressure value.")
            return
        pres = min(max(pres, self.hw_lo), self.hw_hi)

        try:
            pw = int(round(float(pw)))
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Invalid pulse width", "Could not parse pulse width value.")
            return

        # Optional confirm if the row was flagged invalid
        if valid is False:
            reason = "This condition was flagged invalid."
            QtWidgets.QMessageBox.information(self, "Loading flagged condition", reason)

        # Prefer the same atomic path your calibration uses:
        # ask the CalibrationManager to apply *both* settings in one go and wait for ack.
        mgr = self.model.calibration_manager
        self.stageLabel.setText(f"Status: Applying PW {pw} µs, Pressure {pres:.3f} psi (Set {result_set_no or '—'})…")

        def _after_apply(*_):
            # Reflect values into UI spinboxes without re-triggering handlers
            DropletImagingDialog._sync_manual_spinbox_value(
                self,
                self.print_pulse_width_spinbox,
                pw,
                force=True,
            )
            self.refresh_calibration_memory_recommendation()

            # We don't have a dedicated "live print pressure" spinbox in this panel;
            # if you add one later, mirror pres into it here.
            self.update_stage_and_log(f"Loaded PW {pw} µs & {pres:.3f} psi from Set {result_set_no or '—'}", "blue")

        try:
            # Use the existing manager→controller pathway for consistency/ack
            mgr.changeSettingsRequested.emit({"print_pulse_width": pw, "print_pressure": pres}, _after_apply)
        except Exception:
            # Fallback: call controller methods if direct setters exist
            applied_ok = False
            try:
                if hasattr(self.controller, "set_print_pulse_width"):
                    self.controller.set_print_pulse_width(pw, manual=True)
                    applied_ok = True
            except Exception:
                pass
            try:
                # If your controller exposes set_print_pressure(value, manual=...), use it.
                if hasattr(self.controller, "set_print_pressure"):
                    self.controller.set_print_pressure(pres, manual=True)
                    applied_ok = True
            except Exception:
                pass

            if applied_ok:
                _after_apply()
            else:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Apply failed",
                    "Could not apply settings via manager or controller."
                )

    def recheck_selected_summary_row(self):
        """Start a one-condition recheck from the selected characterization result."""
        if DropletImagingDialog._is_calibration_busy(self):
            return
        _, raw = self._selected_summary_row()
        if not raw:
            return

        candidate_validation = self._validate_selected_characterization_candidate(raw)
        if not candidate_validation.get("ok"):
            QtWidgets.QMessageBox.warning(
                self,
                "Cannot recheck",
                candidate_validation.get("message") or "Selected candidate is unavailable.",
            )
            return
        raw = dict(candidate_validation.get("row") or raw)

        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if mismatch_message:
            QtWidgets.QMessageBox.information(self, "Cannot recheck", mismatch_message)
            return

        missing = self._summary_row_recheck_missing(raw)
        if missing:
            QtWidgets.QMessageBox.information(
                self,
                "Cannot recheck",
                "Selected result is missing: " + ", ".join(str(item) for item in missing),
            )
            self._update_recheck_button_state(raw=raw, mismatch_message=mismatch_message)
            return


        allowed, diagnostic_only_confirmed = self._confirm_diagnostic_only_calibration()
        if not allowed:
            self._update_recheck_button_state(raw=raw, mismatch_message=mismatch_message)
            return

        result_set_no = raw.get("result_set_no")
        pw = raw.get("pw_us")
        pres = raw.get("pressure_psi")
        self.stageLabel.setText(
            f"Status: Starting recheck for PW {pw or '-'} us, Pressure {pres or '-'} psi "
            f"(Set {result_set_no or '-'})..."
        )

        starter = getattr(self.controller, "start_droplet_recheck_characterization", None)
        diagnostic_kwargs = (
            {"diagnostic_only_confirmed": True}
            if diagnostic_only_confirmed
            else {}
        )
        if callable(starter):
            started = starter(dict(raw), **diagnostic_kwargs)
        else:
            mgr = getattr(getattr(self, "model", None), "calibration_manager", None)
            starter = getattr(mgr, "start_droplet_recheck_characterization", None)
            started = (
                starter(dict(raw), **diagnostic_kwargs)
                if callable(starter)
                else False
            )
        if started is False:
            QtWidgets.QMessageBox.warning(
                self,
                "Recheck not started",
                "The selected result could not be rechecked. Check the status log for details.",
            )
        else:
            self.update_stage_and_log("Started droplet recheck characterization.", "blue")

    def populate_summary_table(self):
        mgr = self.model.calibration_manager
        rows = mgr.get_pressure_sweep_summary_rows()

        # Keep the manager-provided multi-key order (PW → Pressure → Run #)
        self.summary_table.setSortingEnabled(False)
        self.summary_table.setRowCount(0)

        # Subtle, readable “muted” text for invalid rows.
        # Try theme value first; fall back to semi-transparent light text for dark themes.
        muted_hex = (self.color_dict.get("muted_text")
                    or self.color_dict.get("light_gray")
                    or self.color_dict.get("gray")
                    or None)
        if muted_hex:
            muted_brush = QBrush(QColor(muted_hex))
        else:
            muted_brush = QBrush(QColor(255, 255, 255, 150))  # 150/255 alpha = ~60% opacity on dark bg

        def _mk(text):
            it = QtWidgets.QTableWidgetItem(text)
            it.setTextAlignment(Qt.AlignCenter)
            return it

        def _fmt(x, ndigits=2):
            return "" if x is None else f"{x:.{ndigits}f}"

        for r in rows:
            i = self.summary_table.rowCount()
            self.summary_table.insertRow(i)

            run_item  = _mk("" if r.get("run_no") is None else str(r["run_no"]))
            pw_item   = _mk(_fmt(r["pw_us"], 0))
            p_item    = _mk(_fmt(r["pressure_psi"], 3))
            mean_item = _mk(_fmt(r["mean_nL"], 3))
            cv_item   = _mk(_fmt(r["cv_pct"], 2))

            valid = r.get("valid")
            valid_text = "✓" if valid is True else ("✗" if valid is False else "")
            valid_item = _mk(valid_text)

            # NEW: subtle styling — valid rows use default dark theme;
            # invalid rows get muted (faded) text and optional italic to de-emphasize.
            if valid is False:
                for it in (run_item, pw_item, p_item, mean_item, cv_item, valid_item):
                    it.setForeground(muted_brush)
                    f = it.font()
                    f.setItalic(True)
                    it.setFont(f)
                reason = r.get("invalid_reason")
                if reason:
                    tip = f"Invalid: {reason}"
                    for it in (run_item, pw_item, p_item, mean_item, cv_item, valid_item):
                        it.setToolTip(tip)

            # Keep raw numbers accessible even if display text is formatted
            pw_item.setData(Qt.UserRole, r.get("pw_us"))
            p_item.setData(Qt.UserRole, r.get("pressure_psi"))
            valid_item.setData(Qt.UserRole, r.get("valid"))
            # (optional) keep invalid reason for tooltips/confirm
            run_item.setData(Qt.UserRole, r.get("run_no"))
            mean_item.setData(Qt.UserRole, r.get("mean_nL"))
            cv_item.setData(Qt.UserRole, r.get("cv_pct"))
            
            # No extra styling for valid rows (keeps your dark theme + alternating row colors)

            self.summary_table.setItem(i, 0, run_item)
            self.summary_table.setItem(i, 1, pw_item)
            self.summary_table.setItem(i, 2, p_item)
            self.summary_table.setItem(i, 3, mean_item)
            self.summary_table.setItem(i, 4, cv_item)
            self.summary_table.setItem(i, 5, valid_item)
        self.refresh_calibration_memory_recommendation()

    def _update_summary_count_label(self):
        visible = self.summary_table_proxy_model.rowCount()
        total = self.summary_table_model.rowCount()
        noun = "result" if total == 1 else "results"
        self.summary_count_label.setText(f"Showing {visible} of {total} {noun}")

    def _refresh_summary_detail_strip(self):
        _, raw = self._selected_summary_row()
        if not raw:
            self.summary_detail_meta_label.setText("Select a result to see set details.")
            self.summary_detail_status_label.setText("No result selected.")
            return

        set_text = raw.get("result_set_no")
        source_text = CharacterizationSummaryTableModel._display_source(raw) or "Unknown"
        recorded_text = raw.get("timestamp_display") or "Unknown"
        self.summary_detail_meta_label.setText(
            f"Set {set_text if set_text is not None else '-'} | Source {source_text} | Recorded {recorded_text}"
        )
        status_lines = []
        if raw.get("valid") is False:
            reason = raw.get("invalid_reason") or "flagged"
            status_lines.append(f"Invalid: {reason}")
        else:
            status_lines.append("Valid result")
        if str(raw.get("row_state") or "") == "in_progress":
            status_lines.insert(
                0,
                "In-progress result — saved, but unavailable until calibration completes",
            )

        if raw.get("synthetic") is True:
            record_state_label = _synthetic_record_state_label(raw)
            if record_state_label:
                status_lines.append(f"Record state: {record_state_label}")
            original_mode = self._normalize_printing_mode_value(
                raw.get("original_printing_mode"),
                fallback=self._summary_row_printing_mode(raw),
            )
            applied_mode = self._normalize_printing_mode_value(
                raw.get("applied_printing_mode"),
                fallback=self._summary_row_printing_mode(raw),
            )
            mode_text = self._bridge_mode_switch_text(original_mode, applied_mode)
            if not mode_text:
                mode_text = f"Mode: {self._printing_mode_label(applied_mode)}"
            status_lines.append(mode_text)
            fingerprint = str(raw.get("synthetic_result_fingerprint") or "")
            if fingerprint:
                status_lines.append(f"Synthetic result fingerprint: {fingerprint}")
            limitations = [
                str(item) for item in raw.get("synthetic_limitations") or []
            ]
            if limitations:
                status_lines.append(f"Limitations: {', '.join(limitations)}")

        if str(raw.get("phase") or "").strip().lower() == "stream":
            stream_parts = []
            duration_us = raw.get("predicted_stream_duration_us")
            if duration_us not in (None, ""):
                stream_parts.append(f"Predicted duration {duration_us} us")
            flow_fit_status = raw.get("flow_fit_status")
            if flow_fit_status not in (None, ""):
                stream_parts.append(f"Flow fit {flow_fit_status}")
            tail_phase_status = raw.get("tail_phase_status")
            if tail_phase_status not in (None, ""):
                stream_parts.append(f"Tail {tail_phase_status}")
            warnings = raw.get("warnings") or []
            if warnings:
                stream_parts.append(f"Warnings: {', '.join(str(item) for item in warnings)}")
            if stream_parts:
                status_lines.append(" | ".join(stream_parts))
        elif str(raw.get("phase") or "").strip().lower() == "recheck":
            recheck_parts = []
            source = raw.get("recheck_source") or {}
            if isinstance(source, dict) and source.get("run_id"):
                recheck_parts.append(f"Source run {source.get('run_id')}")
            delta = raw.get("volume_delta_nL")
            try:
                if delta is not None:
                    recheck_parts.append(f"Delta {float(delta):+.3f} nL")
            except Exception:
                pass
            warnings = list(raw.get("quality_warnings") or [])
            quality_warning = raw.get("quality_warning")
            if quality_warning and quality_warning not in warnings:
                warnings.insert(0, quality_warning)
            if warnings:
                recheck_parts.append(f"Warnings: {', '.join(str(item) for item in warnings)}")
            if recheck_parts:
                status_lines.append(" | ".join(recheck_parts))

        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if mismatch_message:
            status_lines.append(mismatch_message)

        rollup = characterization_candidate_rollup(
            self.summary_table_model.rows_snapshot(),
            raw.get("candidate_key"),
        )
        if rollup.get("recheck_count", 0):
            recheck_values = []
            for value in rollup.get("recheck_volumes_nL") or []:
                try:
                    recheck_values.append(f"{float(value):.3f}")
                except (TypeError, ValueError):
                    recheck_values.append("flagged")
            status_lines.append(
                "Confirmation rounds: original "
                f"{_format_bridge_number(rollup.get('candidate_volume_nL'), 3)} nL; "
                f"rechecks {', '.join(recheck_values)} nL"
            )
            if rollup.get("usable_round_count"):
                summary = (
                    f"Valid-round mean {_format_bridge_number(rollup.get('mean_volume_nL'), 3)} nL | "
                    f"Range {_format_bridge_number(rollup.get('range_nL'), 3)} nL"
                )
                if rollup.get("maximum_absolute_delta_nL") is not None:
                    summary += (
                        " | Maximum deviation "
                        f"{_format_bridge_number(rollup.get('maximum_absolute_delta_nL'), 3)} nL"
                    )
                    if rollup.get("maximum_absolute_delta_percent") is not None:
                        summary += (
                            " ("
                            f"{_format_bridge_number(rollup.get('maximum_absolute_delta_percent'), 1)}%"
                            ")"
                        )
                status_lines.append(summary)
            if rollup.get("excluded_round_count"):
                status_lines.append(
                    f"Excluded flagged or nonnumeric rounds: {rollup.get('excluded_round_count')}"
                )

        self.summary_detail_status_label.setText("\n".join(status_lines))

    def _select_summary_result_set(self, selection):
        if not hasattr(self, "summary_result_set_combo"):
            return
        index = self.summary_result_set_combo.findData(selection)
        if index >= 0:
            self.summary_result_set_combo.setCurrentIndex(index)

    def _refresh_summary_filters(self):
        self.summary_result_set_combo.setToolTip(
            self.summary_result_set_combo.currentText()
        )
        self.summary_table_proxy_model.setResultSetFilter(
            self.summary_result_set_combo.currentData()
        )
        self.summary_table_proxy_model.setValidOnly(self.summary_valid_only_checkbox.isChecked())
        self.summary_table_proxy_model.setSourceFilter(self.summary_source_combo.currentData())
        self._update_summary_count_label()
        self._update_load_button_state()
        self._refresh_summary_detail_strip()
        self._refresh_bridge_preview_for_current_state()

    def _apply_summary_sort(self, column, order):
        self._summary_sort_column = column
        self._summary_sort_order = order
        header = self.summary_table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(column, order)
        self.summary_table_proxy_model.sort(column, order)

    def _handle_summary_header_click(self, section):
        if self._summary_sort_column == section:
            order = Qt.DescendingOrder if self._summary_sort_order == Qt.AscendingOrder else Qt.AscendingOrder
        else:
            order = Qt.AscendingOrder
        self._apply_summary_sort(section, order)

    def open_characterization_history_dialog(self):
        mgr = self.model.calibration_manager
        history_getter = getattr(mgr, "get_characterization_history_snapshot", None)
        if callable(history_getter):
            rows = list((history_getter() or {}).get("rows") or [])
        else:
            getter = getattr(mgr, "get_characterization_summary_rows", None)
            rows = getter() if callable(getter) else mgr.get_pressure_sweep_summary_rows()
        dialog = CharacterizationHistoryDialog(
            self,
            rows=rows,
            muted_brush=getattr(self, "_summary_muted_brush", None),
        )
        dialog.show()
        try:
            dialog.raise_()
            dialog.activateWindow()
        except Exception:
            pass
        self.summary_history_dialog = dialog
        return dialog

    def _selected_summary_row(self):
        """Return (proxy_row_index, raw_row_dict) from the selected visible table row."""
        selection_model = self.summary_table.selectionModel()
        if selection_model is None:
            return None, None
        sel = selection_model.selectedRows()
        if not sel:
            return None, None
        proxy_index = sel[0]
        source_index = self.summary_table_proxy_model.mapToSource(proxy_index)
        if not source_index.isValid():
            return None, None
        raw = self.summary_table_model.raw_row_at(source_index.row())
        if raw is None:
            return None, None
        raw["_row"] = proxy_index.row()
        raw["_source_row"] = source_index.row()
        return proxy_index.row(), raw

    def _validate_selected_characterization_candidate(self, raw, *, require_idle=False):
        raw = dict(raw or {})
        manager = getattr(self.model, "calibration_manager", None)
        validator = getattr(
            manager,
            "resolve_characterization_selection",
            None,
        )
        if not callable(validator):
            validator = getattr(
                manager,
                "validate_characterization_candidate_for_application",
                None,
            )
        if callable(validator):
            try:
                result = dict(validator(raw) or {})
            except Exception as exc:
                result = {
                    "ok": False,
                    "code": "candidate_validation_failed",
                    "message": f"Could not validate the selected candidate: {exc}",
                }
            if not result.get("ok"):
                return result
        if require_idle and raw.get("synthetic") is True and (
            raw.get("_transient_candidate_id")
            or raw.get("_historical_candidate_id")
        ):
            state_getter = getattr(self.controller, "get_array_run_state", None)
            state = str(state_getter() if callable(state_getter) else "idle")
            queue_getter = getattr(getattr(self.controller, "machine", None), "check_if_all_completed", None)
            queue_drained = bool(queue_getter()) if callable(queue_getter) else False
            if state != "idle" or not queue_drained:
                return {
                    "ok": False,
                    "code": "application_busy",
                    "message": "Synthetic calibration Apply requires an idle array and empty simulator queue.",
                }
        return {"ok": True, "code": "ok", "message": "", "row": raw}

    def _invalidate_selected_characterization_readiness_cache(self):
        """Discard presentation-only readiness state for the selected result."""
        self._selected_characterization_readiness_cache = None

    def _selected_characterization_readiness_cache_key(self, raw):
        raw = dict(raw or {})
        row_identity = str(
            raw.get("row_identity_key")
            or raw.get("display_row_id")
            or raw.get("candidate_key")
            or ""
        )
        canonical_identity = tuple(
            str(raw.get(field) or "")
            for field in (
                "result_id",
                "result_sha256",
                "process_run_id",
                "update_id",
                "update_payload_sha256",
                "reader_state",
                "row_state",
            )
        )
        return (
            row_identity,
            canonical_identity,
            self._summary_row_fingerprint(raw),
        )

    def _selected_result_action_block_state(
        self,
        *,
        busy=None,
        capture_pending=None,
        flash_fault_latched=None,
        dirty_shutdown=None,
    ):
        """Return cheap UI-only blocking state without consulting storage readers."""
        if busy is None:
            busy = DropletImagingDialog._is_calibration_busy(self)
        if capture_pending is None:
            capture_pending = self._capture_pending_for_ui()
        if flash_fault_latched is None:
            flash_fault_latched = self._is_flash_fault_latched()
        if dirty_shutdown is None:
            dirty_shutdown = self._imager_dirty_shutdown_active()

        if busy:
            return {
                "code": "calibration_busy",
                "load_message": "Wait for the current calibration to finish.",
                "recheck_message": "Wait for the current calibration to finish before rechecking.",
                "preview_message": "Calibration results are unavailable while calibration is running.",
            }
        if capture_pending:
            return {
                "code": "capture_pending",
                "load_message": "Wait for the current camera capture to finish.",
                "recheck_message": "Wait for the current camera capture to finish before rechecking.",
                "preview_message": "Calibration results are unavailable while a camera capture is pending.",
            }
        if flash_fault_latched:
            message = "Unavailable while flash safety fault is latched."
            return {
                "code": "flash_fault_latched",
                "load_message": message,
                "recheck_message": message,
                "preview_message": message,
            }
        if dirty_shutdown:
            message = "Unavailable while camera recovery is required."
            return {
                "code": "dirty_shutdown",
                "load_message": message,
                "recheck_message": message,
                "preview_message": message,
            }
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        connected = None
        connected_getter = getattr(machine_model, "is_connected", None)
        try:
            if callable(connected_getter):
                connected = bool(connected_getter())
            elif hasattr(machine_model, "machine_connected"):
                connected = bool(machine_model.machine_connected)
        except Exception:
            connected = False
        if connected is False:
            return {
                "code": "machine_disconnected",
                "load_message": (
                    "Reconnect to the machine before loading calibration settings."
                ),
                "recheck_message": (
                    "Reconnect to the machine before rechecking this calibration result."
                ),
                "preview_message": (
                    "Calibration results are unavailable while the machine is disconnected."
                ),
            }
        return None

    def _render_selected_result_actions_blocked(self, blocked_state):
        """Render blocked action controls without resolving the selected bundle."""
        blocked_state = dict(blocked_state or {})
        if hasattr(self, "load_selected_button"):
            self.load_selected_button.setEnabled(False)
            self.load_selected_button.setToolTip(
                blocked_state.get("load_message") or "Candidate unavailable."
            )
        if hasattr(self, "recheck_selected_button"):
            self.recheck_selected_button.setEnabled(False)
            self.recheck_selected_button.setToolTip(
                blocked_state.get("recheck_message") or "Recheck unavailable."
            )

    def _selected_characterization_readiness(self, raw, *, mismatch_message=None):
        """Evaluate and cache bounded presentation state for one idle selection."""
        raw = dict(raw or {})
        cache_key = self._selected_characterization_readiness_cache_key(raw)
        cached = getattr(self, "_selected_characterization_readiness_cache", None)
        if isinstance(cached, dict) and cached.get("cache_key") == cache_key:
            return dict(cached)

        if mismatch_message is None:
            mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if raw:
            validation = self._validate_selected_characterization_candidate(raw)
        else:
            validation = {
                "ok": False,
                "code": "no_selection",
                "message": "Select a calibration result.",
            }
        candidate_ok = bool(validation.get("ok"))
        if candidate_ok and mismatch_message is None:
            recheck_missing = tuple(
                str(item) for item in self._summary_row_recheck_missing(raw)
            )
        else:
            recheck_missing = ()
        readiness = {
            "cache_key": cache_key,
            "candidate_ok": candidate_ok,
            "candidate_code": str(validation.get("code") or ""),
            "candidate_message": str(validation.get("message") or ""),
            "mode_mismatch": None if mismatch_message is None else str(mismatch_message),
            "recheck_missing": recheck_missing,
        }
        self._selected_characterization_readiness_cache = dict(readiness)
        return readiness

    def _update_load_button_state(self):
        """Enable the Load button only when we have a usable selection."""
        blocked_state = self._selected_result_action_block_state()
        if blocked_state is not None:
            self._render_selected_result_actions_blocked(blocked_state)
            return
        _, raw = self._selected_summary_row()
        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        readiness = self._selected_characterization_readiness(
            raw,
            mismatch_message=mismatch_message,
        )
        ok = bool(
            raw
            and readiness.get("candidate_ok")
            and mismatch_message is None
            and raw.get("pw_us") is not None
            and raw.get("pressure_psi") is not None
        )
        self.load_selected_button.setEnabled(ok)
        if not readiness.get("candidate_ok"):
            self.load_selected_button.setToolTip(
                readiness.get("candidate_message") or "Candidate unavailable."
            )
        elif mismatch_message:
            self.load_selected_button.setToolTip(mismatch_message)
        else:
            self.load_selected_button.setToolTip(
                "Select a row above, then click to apply its PW and pressure."
            )
        self._update_recheck_button_state(
            raw=raw,
            mismatch_message=mismatch_message,
            readiness=readiness,
        )

    def _handle_summary_double_click(self, _index):
        """Double-click loads immediately (same as pressing the button)."""
        self.load_selected_summary_row()

    def _selected_summary_mean_nL(self) -> float | None:
        _, raw = self._selected_summary_row()
        if not raw:
            return None
        val = raw.get("mean_nL")
        try:
            v = float(val) if val is not None else None
            return v if (v is not None and v > 0) else None
        except Exception:
            return None

    def _preferred_char_mean_nL(self):
        """
        Returns (mean_nL, source) where source is "selected" or (None, None)
        """
        sel = self._selected_summary_mean_nL()
        if sel is not None:
            return sel, "selected"
        return None, None

    def _update_preview_button_label(self):
        return None

    def _on_summary_selection_changed(self, *_args):
        self._invalidate_selected_characterization_readiness_cache()
        self._update_load_button_state()
        self._refresh_summary_detail_strip()
        self._refresh_bridge_preview_for_current_state()

    def load_selected_summary_row(self):
        """Apply the selected row's PW & pressure to the machine (atomically if possible)."""
        if DropletImagingDialog._is_calibration_busy(self):
            return
        _, raw = self._selected_summary_row()
        if not raw:
            return

        candidate_validation = self._validate_selected_characterization_candidate(raw)
        if not candidate_validation.get("ok"):
            QtWidgets.QMessageBox.warning(
                self,
                "Nothing to load",
                candidate_validation.get("message") or "Selected candidate is unavailable.",
            )
            return
        raw = dict(candidate_validation.get("row") or raw)

        mismatch_message = self._summary_row_mode_mismatch_message(raw)
        if mismatch_message:
            QtWidgets.QMessageBox.information(self, "Nothing to load", mismatch_message)
            return

        pw = raw.get("pw_us")
        pres = raw.get("pressure_psi")
        valid = raw.get("valid")
        result_set_no = raw.get("result_set_no")

        if pw is None or pres is None:
            QtWidgets.QMessageBox.information(self, "Nothing to load", "Selected row is missing PW or Pressure.")
            return

        try:
            pres = float(pres)
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Invalid pressure", "Could not parse pressure value.")
            return
        pres = min(max(pres, self.hw_lo), self.hw_hi)

        try:
            pw = int(round(float(pw)))
        except Exception:
            QtWidgets.QMessageBox.warning(self, "Invalid pulse width", "Could not parse pulse width value.")
            return

        if valid is False:
            reason = raw.get("invalid_reason") or "This condition was flagged invalid."
            QtWidgets.QMessageBox.information(self, "Loading flagged condition", reason)

        mgr = self.model.calibration_manager
        self.stageLabel.setText(f"Status: Applying PW {pw} us, Pressure {pres:.3f} psi (Set {result_set_no or '-'})...")

        def _after_apply(*_):
            DropletImagingDialog._sync_manual_spinbox_value(
                self,
                self.print_pulse_width_spinbox,
                pw,
                force=True,
            )
            self.refresh_calibration_memory_recommendation()
            self.update_stage_and_log(f"Loaded PW {pw} us and {pres:.3f} psi from Set {result_set_no or '-'}", "blue")

        try:
            mgr.changeSettingsRequested.emit({"print_pulse_width": pw, "print_pressure": pres}, _after_apply)
        except Exception:
            applied_ok = False
            try:
                if hasattr(self.controller, "set_print_pulse_width"):
                    self.controller.set_print_pulse_width(pw, manual=True)
                    applied_ok = True
            except Exception:
                pass
            try:
                if hasattr(self.controller, "set_print_pressure"):
                    self.controller.set_print_pressure(pres, manual=True)
                    applied_ok = True
            except Exception:
                pass

            if applied_ok:
                _after_apply()
            else:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Apply failed",
                    "Could not apply settings via manager or controller."
                )

    def populate_summary_table(self):
        diagnostics_enabled = self._droplet_capture_performance_diagnostics_enabled()
        refresh_started_ns = time.monotonic_ns() if diagnostics_enabled else None
        self._invalidate_selected_characterization_readiness_cache()
        _, selected_before = self._selected_summary_row()
        selected_identity = str((selected_before or {}).get("row_identity_key") or "")
        selected_fingerprint = (
            self._summary_row_fingerprint(selected_before)
            if selected_before
            else None
        )
        mgr = self.model.calibration_manager
        getter = getattr(mgr, "get_characterization_summary_rows", None)
        if callable(getter):
            rows = getter()
        else:
            rows = mgr.get_pressure_sweep_summary_rows()
        rows = enrich_characterization_result_sets(rows)
        self.summary_table_model.set_rows(rows)
        _populate_result_set_selector(
            self.summary_result_set_combo,
            rows,
            default_selection="latest",
        )
        self._sync_applied_summary_row_highlight()
        self._refresh_summary_filters()
        if self._summary_sort_column is not None:
            self._apply_summary_sort(self._summary_sort_column, self._summary_sort_order)
        if selected_identity or selected_fingerprint is not None:
            for proxy_row in range(self.summary_table_proxy_model.rowCount()):
                proxy_index = self.summary_table_proxy_model.index(proxy_row, 0)
                source_index = self.summary_table_proxy_model.mapToSource(proxy_index)
                candidate = self.summary_table_model.raw_row_at(source_index.row()) or {}
                same_identity = bool(
                    selected_identity
                    and str(candidate.get("row_identity_key") or "") == selected_identity
                )
                same_fingerprint = bool(
                    selected_fingerprint is not None
                    and self._summary_row_fingerprint(candidate) == selected_fingerprint
                )
                if same_identity or same_fingerprint:
                    self.summary_table.selectRow(proxy_row)
                    break
        self.refresh_calibration_memory_recommendation()
        if diagnostics_enabled:
            self._record_droplet_capture_performance_marker(
                "characterization_summary_refreshed",
                {
                    "duration_ms": (time.monotonic_ns() - refresh_started_ns) / 1_000_000.0,
                    "row_count": len(rows),
                },
            )

    def _bridge_clear_preview_with_status(self, status_text=None):
        self._bridge_preview_payload = None
        self._set_bridge_apply_button_state(
            "unavailable",
            "Select a usable characterization result to preview a new ejection volume.",
        )
        self.bridge_table.clearContents()
        self.bridge_table.setRowCount(0)
        if hasattr(self, "bridge_status_label"):
            self._set_bridge_status_message(
                str(status_text or "Select a characterization result to preview design impact.")
            )

    def _bridge_refresh_design_labels(self):
        em = getattr(self.model, "experiment_model", None)
        reagent = self._bridge_get_current_reagent_name()
        if hasattr(self, "reagent_title_label"):
            self.reagent_title_label.setText(reagent or "No reagent selected")
        if hasattr(self, "reagent_stock_label"):
            self.reagent_stock_label.setText("Stock concentration(s): —")
        if hasattr(self, "bridge_design_dv_label"):
            self.bridge_design_dv_label.setText("Design ejection volume (nL): —")

        if em is None or not reagent:
            self._sync_applied_summary_row_highlight()
            self._refresh_bridge_preview_from_selection()
            return

        try:
            fill_reagent = em.get_fill_reagent_name()
        except Exception:
            fill_reagent = None

        if reagent == fill_reagent:
            try:
                dv = self._bridge_fill_droplet_volume_nL(em)
                self.bridge_design_dv_label.setText(f"Design ejection volume (nL): {dv:.3f}  (fill)")
            except Exception:
                self.bridge_design_dv_label.setText("Design ejection volume (nL): —")
            self._sync_applied_summary_row_highlight()
            self._refresh_bridge_preview_from_selection()
            self.refresh_calibration_memory_recommendation()
            return

        try:
            key_opt = em.find_option_by_reagent_name(reagent)
        except Exception:
            key_opt = None
        if not key_opt:
            self._sync_applied_summary_row_highlight()
            self._refresh_bridge_preview_from_selection()
            return

        key, opt = key_opt
        try:
            self.bridge_design_dv_label.setText(f"Design ejection volume (nL): {float(opt.droplet_nL):.3f}")
        except Exception:
            self.bridge_design_dv_label.setText("Design ejection volume (nL): —")

        plan = None
        try:
            plan_getter = getattr(
                em,
                "get_calibration_application_plan_for_key",
                em.get_plan_for_key,
            )
            plan = plan_getter(key)
        except Exception:
            plan = None
        if plan and hasattr(self, "reagent_stock_label"):
            try:
                if plan["n_stocks"] == 1:
                    scs = [plan["stocks"][0]["stock_concentration"]]
                else:
                    scs = [plan["stocks"][0]["stock_concentration"], plan["stocks"][1]["stock_concentration"]]
                units = str(plan["stocks"][0].get("units", "") or "")
                scs_txt = ", ".join(f"{float(c):.4g}" for c in scs)
                suffix = f" {units}" if units else ""
                self.reagent_stock_label.setText(f"Stock concentration(s): {scs_txt}{suffix}")
            except Exception:
                self.reagent_stock_label.setText("Stock concentration(s): —")

        self._sync_applied_summary_row_highlight()
        self._refresh_bridge_preview_from_selection()

    def _refresh_bridge_preview_for_current_state(self):
        """Refresh automatic preview only when result actions are not runtime-blocked."""
        blocked_state = self._selected_result_action_block_state()
        if blocked_state is not None:
            self._bridge_clear_preview_with_status(blocked_state["preview_message"])
            return
        self._refresh_bridge_preview_from_selection()

    def _refresh_bridge_preview_from_selection(self):
        _, raw = self._selected_summary_row()
        if not raw:
            self._bridge_clear_preview_with_status()
            return

        candidate_validation = self._validate_selected_characterization_candidate(raw)
        if not candidate_validation.get("ok"):
            self._bridge_clear_preview_with_status(
                candidate_validation.get("message") or "Selected candidate is unavailable."
            )
            return
        raw = dict(candidate_validation.get("row") or raw)

        mean_nL = raw.get("mean_nL")
        try:
            mean_nL = float(mean_nL) if mean_nL is not None else None
        except Exception:
            mean_nL = None
        if mean_nL is None or mean_nL <= 0:
            self._bridge_clear_preview_with_status(
                "Selected result does not contain a usable ejection volume."
            )
            return

        em = getattr(self.model, "experiment_model", None)
        reagent = self._bridge_get_current_reagent_name()
        if em is None or not reagent:
            self._bridge_clear_preview_with_status(
                "No current reagent is available for bridge preview."
            )
            return

        original_mode, applied_mode = self._bridge_result_mode_pair(raw)
        mode_switch_text = self._bridge_mode_switch_text(original_mode, applied_mode)
        mode_switch_suffix = (
            f" {mode_switch_text}. Review target errors before applying."
            if mode_switch_text
            else ""
        )

        selected_fingerprint = self._summary_row_fingerprint(raw)
        invalid_reason = raw.get("invalid_reason")
        status_prefix = (
            f"Selected result is flagged invalid ({invalid_reason or 'flagged'}); "
            if raw.get("valid") is False
            else ""
        )

        try:
            fill_reagent = em.get_fill_reagent_name()
        except Exception:
            fill_reagent = None

        if reagent == fill_reagent:
            try:
                preview = em.preview_fill_requantized(mean_nL)
            except Exception as exc:
                self._bridge_clear_preview_with_status(f"Bridge preview failed: {exc}")
                return
            if not preview.get("ok"):
                self._bridge_clear_preview_with_status(
                    str(preview.get("reason") or "Bridge preview failed.")
                )
                return

            self.bridge_table.clearContents()
            self.bridge_table.setRowCount(1)
            row = preview["rows"][0]

            def _it(txt):
                return QtWidgets.QTableWidgetItem("" if txt is None else str(txt))

            self.bridge_table.setItem(0, 0, _it("—"))
            self.bridge_table.setItem(0, 1, _it("—"))
            self.bridge_table.setItem(0, 2, _it("—"))
            self.bridge_table.setItem(0, 3, _it(preview.get("total_drops_new")))
            self.bridge_table.setItem(0, 4, _it(_format_bridge_number(mean_nL, 4, trim=True, suffix=" nL/drop")))
            self.bridge_table.setItem(0, 5, _it(_format_bridge_number(row["printed_nL_new"], 2, suffix=" nL")))
            self.bridge_table.setItem(0, 6, _it(_format_bridge_number(row["printed_nL_shift"], 2, signed=True, suffix=" nL")))
            self.bridge_table.resizeColumnsToContents()
            self.bridge_table.resizeRowsToContents()
            self._bridge_preview_payload = {
                "is_fill": True,
                "new_fill_nL": float(mean_nL),
                "execution_context": copy.deepcopy(preview.get("execution_context")),
                "target_counts_by_well": preview.get("target_counts_by_well"),
                "source_row_fingerprint": selected_fingerprint,
                "original_printing_mode": original_mode,
                "applied_printing_mode": applied_mode,
                "volume_warning": copy.deepcopy(preview.get("volume_warning")),
            }
            eligibility = self._get_bridge_apply_eligibility()
            if not eligibility.get("ok"):
                self._set_bridge_apply_button_state(
                    "unavailable",
                    eligibility.get("message"),
                )
            elif self._selected_summary_row_matches_applied(raw):
                self._set_bridge_apply_button_state("applied")
            else:
                self._set_bridge_apply_button_state("ready")
            status = (
                f"{status_prefix}Preview uses the selected result ejection volume of {mean_nL:.3f} nL."
                f"{mode_switch_suffix}"
            )
            shortfall_text = self._bridge_shortfall_text(preview.get("volume_shortfall"))
            if shortfall_text:
                status += " " + shortfall_text
            self._set_bridge_status_message(
                self._bridge_status_with_apply_eligibility(status, eligibility),
                preview.get("volume_warning"),
            )
            return

        try:
            key = em.find_key_for_reagent(reagent)
        except Exception as exc:
            self._bridge_clear_preview_with_status(f"Bridge preview unavailable: {exc}")
            return

        eligibility = self._get_bridge_apply_eligibility()
        try:
            try:
                preview = em.preview_requantized_for_option(
                    key,
                    float(mean_nL),
                    quantum=0.1,
                    calibrated_stock_id=eligibility.get("stock_id"),
                    printing_mode=applied_mode,
                )
            except TypeError as exc:
                if "calibrated_stock_id" not in str(exc):
                    raise
                preview = em.preview_requantized_for_option(
                    key,
                    float(mean_nL),
                    quantum=0.1,
                )
        except Exception as exc:
            self._bridge_clear_preview_with_status(f"Bridge preview failed: {exc}")
            return
        if not preview.get("ok"):
            self._bridge_clear_preview_with_status(
                str(preview.get("reason") or "Bridge preview failed.")
            )
            return

        self._populate_bridge_preview_table(preview)
        self._bridge_preview_payload = {
            "factor_name": key[0],
            "option_name": key[1],
            "new_droplet_nL": float(preview.get("new_droplet_nL", mean_nL)),
            "n_stocks": int(preview.get("n_stocks", 1)),
            "allocation_policy": preview.get("allocation_policy"),
            "source_row_fingerprint": selected_fingerprint,
            "original_printing_mode": original_mode,
            "applied_printing_mode": applied_mode,
            "stock_id": eligibility.get("stock_id"),
            "execution_context": copy.deepcopy(preview.get("execution_context")),
            "target_counts_by_well": preview.get("target_counts_by_well"),
            "volume_warning": copy.deepcopy(preview.get("volume_warning")),
        }
        can_apply = self._bridge_preview_payload["n_stocks"] in (1, 2)
        if can_apply and not eligibility.get("ok"):
            self._set_bridge_apply_button_state(
                "unavailable",
                eligibility.get("message"),
            )
        elif can_apply and self._selected_summary_row_matches_applied(raw):
            self._set_bridge_apply_button_state("applied")
        elif can_apply:
            self._set_bridge_apply_button_state("ready")
        else:
            self._set_bridge_apply_button_state(
                "unavailable",
                "Calibration application requires one or two identified stock solutions.",
            )
        if can_apply:
            status = (
                f"{status_prefix}Preview uses the selected result ejection volume of {mean_nL:.3f} nL."
                f"{mode_switch_suffix}"
            )
            shortfall_text = self._bridge_shortfall_text(preview.get("volume_shortfall"))
            if shortfall_text:
                status += " " + shortfall_text
            self._set_bridge_status_message(
                self._bridge_status_with_apply_eligibility(status, eligibility),
                preview.get("volume_warning"),
            )
        else:
            self._set_bridge_status_message(
                f"{status_prefix}Preview is shown, but the stock plan cannot be applied safely.",
                preview.get("volume_warning"),
            )

    def center_nozzle(self):
        self.controller.center_nozzle_in_camera(position='top')

    def update_position_diffs(self, current_dict, position_diff_dict):
        """
        Updates the current position and position difference labels.
        """
        for motor, positions in self.diff_labels.items():
            positions['current'].setText(str(current_dict[motor]))
            positions['diff'].setText(str(position_diff_dict[motor]))


    def update_image(self):
        diagnostics_enabled = self._droplet_capture_performance_diagnostics_enabled()
        render_started_ns = time.monotonic_ns() if diagnostics_enabled else None
        # 1) Get the full-resolution image from the model
        image = self.model.droplet_camera_model.get_original_image()
        if image is None:
            # Optionally clear the label or show a placeholder
            self.image_label.clear()
            self.image_label.setText("No image captured yet.")
            if diagnostics_enabled:
                self._record_droplet_capture_performance_marker(
                    "image_rendered",
                    {
                        "duration_ms": (time.monotonic_ns() - render_started_ns) / 1_000_000.0,
                        "frame_present": False,
                    },
                )
            return

        self._maybe_hide_online_stream_debug_for_nonstream_preview()

        # 2) Convert it to QImage
        qimage = self.numpy_to_qimage(image)

        # 3) Convert QImage -> QPixmap
        pixmap = QPixmap.fromImage(qimage)

        # 4) Scale the pixmap to fit inside the label (640x480), preserving aspect ratio
        scaled_pixmap = pixmap.scaled(
            self.image_label.width(),
            self.image_label.height(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation  # for smoother resizing
        )

        # 5) Set the scaled pixmap
        self.image_label.setPixmap(scaled_pixmap)
        if diagnostics_enabled:
            self._record_droplet_capture_performance_marker(
                "image_rendered",
                {
                    "duration_ms": (time.monotonic_ns() - render_started_ns) / 1_000_000.0,
                    "frame_present": True,
                    "image_width": int(image.shape[1]) if getattr(image, "ndim", 0) >= 2 else None,
                    "image_height": int(image.shape[0]) if getattr(image, "ndim", 0) >= 2 else None,
                },
            )

    def display_analyzed_image(self, image):
        """
        Display the analyzed image.
        """
        self._maybe_hide_online_stream_debug_for_nonstream_preview()
        qimage = self.numpy_to_qimage(image)
        pixmap = QPixmap.fromImage(qimage)
        scaled_pixmap = pixmap.scaled(
            self.image_label.width(),
            self.image_label.height(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation
        )
        self.image_label.setPixmap(scaled_pixmap)

    def _imager_close_blocked_by_capture_or_calibration(self):
        if self._capture_pending_for_close():
            return True
        manager = getattr(self.model, "calibration_manager", None)
        if manager is None:
            return False
        if getattr(manager, "activeCalibration", None) is not None:
            return True
        try:
            if len(getattr(manager, "calibration_queue", None) or []) > 0:
                return True
        except Exception:
            pass
        return False

    def _reset_imager_deferred_close_state(self):
        self._imager_close_after_stop_requested = False
        self._imager_close_after_stop_started_monotonic = None
        self._imager_close_retry_count = 0
        self._stream_capture_dialog_closing = False
        self._imager_force_close_prompt_active = False
        if getattr(self, "_session_state", None) == "closing":
            self._session_state = "active"

    def _force_close_imager_prompt_message(self):
        return (
            "The droplet imager is still waiting for calibration/camera cleanup. "
            "Force close the imager window anyway?\n\n"
            "Force closing skips camera cleanup and may leave the imager backend in a dirty state. "
            "Close and reopen the app before using the droplet imager again."
        )

    def _ask_force_close_imager_after_timeout(self):
        message_box = QtWidgets.QMessageBox(self)
        message_box.setIcon(QtWidgets.QMessageBox.Warning)
        message_box.setWindowTitle("Force close droplet imager?")
        message_box.setText(self._force_close_imager_prompt_message())
        keep_waiting_button = message_box.addButton("Keep Waiting", QtWidgets.QMessageBox.RejectRole)
        force_close_button = message_box.addButton("Force Close", QtWidgets.QMessageBox.DestructiveRole)
        message_box.setDefaultButton(keep_waiting_button)
        message_box.exec()
        return message_box.clickedButton() is force_close_button

    def _stop_imager_ui_timers_for_force_close(self):
        for timer_name in ("camera_timer", "refuel_monitor_timer", "refuel_panel_refresh_timer"):
            timer = getattr(self, timer_name, None)
            if timer is None:
                continue
            try:
                timer.stop()
            except Exception:
                pass

    def _request_imager_force_close(self):
        self._imager_force_close_requested = True
        self._close_recovery_for_parent()
        self._imager_close_after_stop_requested = False
        self._imager_close_after_stop_started_monotonic = None
        self._imager_close_retry_count = 0
        self._imager_force_close_prompt_active = False
        self._stream_capture_dialog_closing = True
        controller = getattr(self, "controller", None)
        marker = getattr(controller, "mark_droplet_imager_force_close", None)
        if callable(marker):
            try:
                marker("imager_force_close")
            except Exception as exc:
                print(f"[Camera] imager force-close dirty marker failed: {exc}")
        self._stop_imager_ui_timers_for_force_close()
        try:
            self._set_capture_request_pending(False)
        except Exception:
            self._capture_request_pending = False
        self.capturing = False
        try:
            self.close()
        except Exception:
            self._imager_force_close_requested = False

    def _imager_close_monotonic(self):
        try:
            return float(time.monotonic())
        except Exception:
            return 0.0

    def _schedule_imager_close_retry(self, delay_ms=100):
        if not bool(getattr(self, "_imager_close_after_stop_requested", False)):
            return
        try:
            self._imager_close_retry_count = int(getattr(self, "_imager_close_retry_count", 0) or 0) + 1
        except Exception:
            self._imager_close_retry_count = 1
        try:
            QTimer.singleShot(max(0, int(delay_ms)), self._retry_imager_close_after_stop)
        except Exception:
            pass

    def _retry_imager_close_after_stop(self, *_args):
        if not bool(getattr(self, "_imager_close_after_stop_requested", False)):
            return
        if self._imager_close_blocked_by_capture_or_calibration():
            started = getattr(self, "_imager_close_after_stop_started_monotonic", None)
            if started is None:
                started = self._imager_close_monotonic()
                self._imager_close_after_stop_started_monotonic = started
            try:
                elapsed_s = max(0.0, self._imager_close_monotonic() - float(started))
            except Exception:
                elapsed_s = 0.0
            timeout_s = float(getattr(self, "IMAGER_CLOSE_STOP_TIMEOUT_S", 10.0) or 10.0)
            if elapsed_s >= timeout_s:
                if bool(getattr(self, "_imager_force_close_prompt_active", False)):
                    return
                self._imager_force_close_prompt_active = True
                force_close = False
                try:
                    force_close = bool(self._ask_force_close_imager_after_timeout())
                finally:
                    self._imager_force_close_prompt_active = False
                if force_close:
                    self._request_imager_force_close()
                    return
                self._imager_close_after_stop_started_monotonic = self._imager_close_monotonic()
                self._imager_close_retry_count = 0
                updater = getattr(self, "update_stage_and_log", None)
                if callable(updater):
                    try:
                        updater("Still waiting for calibration/camera cleanup before closing.", "orange")
                    except Exception:
                        pass
                self._schedule_imager_close_retry(100)
                return
            self._schedule_imager_close_retry(100)
            return
        try:
            self.close()
        except Exception:
            self._reset_imager_deferred_close_state()

    def _request_imager_close_after_capture_stop(self, event):
        try:
            event.ignore()
        except Exception:
            pass

        self._session_state = "closing"
        capture_pending = self._capture_pending_for_close()
        first_request = not bool(getattr(self, "_imager_close_after_stop_requested", False))
        self._imager_close_after_stop_requested = True
        self._stream_capture_dialog_closing = True
        if first_request:
            self._imager_close_after_stop_started_monotonic = self._imager_close_monotonic()
            self._imager_close_retry_count = 0
            updater = getattr(self, "update_stage_and_log", None)
            if callable(updater):
                try:
                    updater("Stopping calibration before closing imager...", "orange")
                except Exception:
                    pass
            timer = getattr(self, "camera_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
            canceller = getattr(self.controller, "cancel_pending_droplet_capture", None)
            if capture_pending and callable(canceller):
                try:
                    canceller("imager_close", emit_capture_failed=True, recover=True)
                except Exception as exc:
                    print(f"[Camera] imager close capture cancellation failed: {exc}")
            manager = getattr(self.model, "calibration_manager", None)
            calibration_active = getattr(manager, "activeCalibration", None) is not None
            try:
                queue_active = len(getattr(manager, "calibration_queue", None) or []) > 0
            except Exception:
                queue_active = False
            if calibration_active or queue_active:
                stopper = getattr(self.controller, "stop_calibration", None)
                if callable(stopper):
                    try:
                        stopper()
                    except Exception as exc:
                        print(f"[Camera] imager close calibration stop failed: {exc}")
            try:
                self._set_capture_request_pending(False)
            except Exception:
                self._capture_request_pending = False
        self._schedule_imager_close_retry(100)

    def done(self, result):
        if self._session_state not in {"inactive", "shutdown"}:
            if self._imager_close_blocked_by_capture_or_calibration():
                self.close()
                return
            self.deactivate_session(reason="done")
        super().done(result)

    def reject(self):
        """Route Escape and programmatic rejection through the close contract."""
        if self._session_state not in {"inactive", "shutdown"}:
            if self._imager_close_blocked_by_capture_or_calibration():
                self.close()
                return
            self.deactivate_session(reason="reject")
        super().reject()

    def closeEvent(self, event):
        """Handle the closing of the dialog."""
        # Camera cancellation and the confirmation prompt can process Qt
        # events before deactivate_session runs, including queued completions.
        if getattr(self, "_session_state", None) == "active":
            self._session_state = "closing"
        self._close_recovery_for_parent()
        if bool(getattr(self, "_imager_force_close_requested", False)):
            self._imager_force_close_requested = False
            self._imager_close_after_stop_requested = False
            self._imager_close_after_stop_started_monotonic = None
            self._imager_close_retry_count = 0
            self._imager_force_close_prompt_active = False
            self._stream_capture_dialog_closing = True
            self.deactivate_session(reason="force_close")
            event.accept()
            return

        try:
            stream_state = self._get_stream_capture_state()
        except Exception:
            stream_state = {}
        if (
            str(stream_state.get("status") or "") == "awaiting_starting_balance_mass"
            and str(stream_state.get("balance_request_status") or "")
            in {"requesting", "waiting", "cancelling"}
        ):
            cancel_starting = getattr(
                self.controller,
                "cancel_stream_gravimetric_starting_mass",
                None,
            )
            if callable(cancel_starting):
                cancel_starting()
        elif (
            str(stream_state.get("status") or "")
            == "awaiting_ending_balance_mass"
            and str(stream_state.get("balance_request_status") or "")
            in {"requesting", "waiting", "cancelling"}
        ):
            cancel_ending = getattr(
                self.controller,
                "cancel_stream_gravimetric_ending_mass",
                None,
            )
            if callable(cancel_ending):
                cancel_ending()

        deferred_close_requested = bool(getattr(self, "_imager_close_after_stop_requested", False))
        if self._should_confirm_close_without_applied_calibration():
            response = QtWidgets.QMessageBox.question(
                self,
                "Exit without applied calibration?",
                self._close_without_applied_calibration_message(),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No,
            )
            if response != QtWidgets.QMessageBox.Yes:
                if deferred_close_requested:
                    self._reset_imager_deferred_close_state()
                    updater = getattr(self, "update_stage_and_log", None)
                    if callable(updater):
                        try:
                            updater("Close cancelled; calibration stop completed.", "orange")
                        except Exception:
                            pass
                elif getattr(self, "_session_state", None) == "closing":
                    self._session_state = "active"
                event.ignore()
                return

        if bool(getattr(self, "camera_free_mode", False)):
            self.deactivate_session(reason="close")
            super().closeEvent(event)
            return

        if self._imager_close_blocked_by_capture_or_calibration():
            self._request_imager_close_after_capture_stop(event)
            return

        self._imager_close_after_stop_requested = False
        self._imager_close_after_stop_started_monotonic = None
        self._imager_close_retry_count = 0
        self.deactivate_session(reason="close")
        event.accept()


class NozzlePositionDatasetCaptureWindow(QtWidgets.QDialog):
    PROCESS_NAME = "NozzlePositionCalibrationProcess"
    _ALREADY_CONNECTED_HINTS = (
        "already connected",
        "already started",
        "already running",
        "device or resource busy",
        "resource busy",
    )

    def __init__(self, main_window, model, controller):
        super().__init__()
        self.main_window = main_window
        self.color_dict = getattr(main_window, "color_dict", {})
        self.model = model
        self.controller = controller
        self.droplet_camera_model = model.droplet_camera_model
        self.shortcut_manager = ShortcutManager(self)

        self.store = NozzlePositionChecklistStore(self.model, process_name=self.PROCESS_NAME)
        self.store.begin_session()

        self._rows = self.store.get_rows()
        self._capture_inflight = False
        self._cleanup_done = False
        self._camera_reused = False
        self._camera_start_error = None

        self._build_ui()
        self._configure_focus_behavior()
        self.setup_shortcuts()
        self._connect_signals()
        self._populate_checklist()
        self._sync_setting_controls_from_model()
        camera_ready = self._start_camera_session()
        if camera_ready:
            self._set_status(self._session_ready_text(), color="darkgreen")
        else:
            self._set_status(
                f"{self._session_ready_text()} (camera unavailable: {self._camera_start_error})",
                color="red",
            )
        self._apply_flash_safety_state()

    def _session_ready_text(self):
        msg = f"Session created: {self.store.session_id}"
        if self._camera_reused:
            msg += " (reused existing camera session)"
        return msg

    @staticmethod
    def _is_already_connected_error(exc: Exception) -> bool:
        msg = str(exc).strip().lower()
        return any(hint in msg for hint in NozzlePositionDatasetCaptureWindow._ALREADY_CONNECTED_HINTS)

    def _start_camera_session(self):
        try:
            self.controller.start_droplet_camera()
        except Exception as exc:
            if self._is_already_connected_error(exc):
                self._camera_reused = True
                print(f"[NozzleDataset] Reusing existing droplet camera session: {exc}")
            else:
                self._camera_start_error = str(exc)
                return False

        try:
            self.controller.start_read_camera()
        except Exception as exc:
            if self._is_already_connected_error(exc):
                self._camera_reused = True
                print(f"[NozzleDataset] Reusing existing read-camera stream: {exc}")
            else:
                self._camera_start_error = str(exc)
                return False
        return True

    def _configure_focus_behavior(self):
        self.setFocusPolicy(Qt.StrongFocus)
        no_focus_widgets = (
            self.checklist_table,
            self.flash_duration_spin,
            self.flash_delay_spin,
            self.exposure_spin,
            self.num_droplets_spin,
            self.print_pw_spin,
            self.print_pressure_spin,
            self.capture_preview_btn,
            self.capture_pair_btn,
            self.reject_last_btn,
        )
        for widget in no_focus_widgets:
            widget.setFocusPolicy(Qt.NoFocus)

    def _build_ui(self):
        self.setWindowTitle("Nozzle Position Dataset Capture")
        self.resize(1300, 900)

        root = QtWidgets.QHBoxLayout(self)

        left = QtWidgets.QWidget()
        left_v = QtWidgets.QVBoxLayout(left)
        left_v.setContentsMargins(6, 6, 6, 6)
        left_v.setSpacing(8)

        session_group = QtWidgets.QGroupBox("Dataset Session")
        session_form = QtWidgets.QFormLayout(session_group)
        self.root_path_value = QtWidgets.QLabel(self.store.base_dir)
        self.root_path_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.manifest_path_value = QtWidgets.QLabel(self.store.manifest_path)
        self.manifest_path_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.session_path_value = QtWidgets.QLabel(self.store.session_dir)
        self.session_path_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        session_form.addRow("Root:", self.root_path_value)
        session_form.addRow("Manifest:", self.manifest_path_value)
        session_form.addRow("Session:", self.session_path_value)
        left_v.addWidget(session_group)

        checklist_group = QtWidgets.QGroupBox("Image Checklist")
        checklist_v = QtWidgets.QVBoxLayout(checklist_group)
        self.checklist_table = QtWidgets.QTableWidget(0, 6)
        self.checklist_table.setHorizontalHeaderLabels(
            ["Status", "Case", "Step", "Expected", "Required", "Captured"]
        )
        self.checklist_table.verticalHeader().setVisible(False)
        self.checklist_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.checklist_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.checklist_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.checklist_table.setAlternatingRowColors(True)
        self.checklist_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.checklist_table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.checklist_table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.checklist_table.horizontalHeader().setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        self.checklist_table.horizontalHeader().setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
        self.checklist_table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeToContents)
        checklist_v.addWidget(self.checklist_table)

        self.selected_label_value = QtWidgets.QLabel("Selected: -")
        self.selected_label_value.setWordWrap(True)
        checklist_v.addWidget(self.selected_label_value)
        left_v.addWidget(checklist_group, 1)

        settings_group = QtWidgets.QGroupBox("Imaging Conditions")
        settings_grid = QtWidgets.QGridLayout(settings_group)
        r = 0
        self.flash_duration_spin = QtWidgets.QSpinBox()
        self.flash_duration_spin.setRange(0, 10000)
        self.flash_duration_spin.setSingleStep(100)
        settings_grid.addWidget(QtWidgets.QLabel("Flash Duration (us):"), r, 0)
        settings_grid.addWidget(self.flash_duration_spin, r, 1)
        r += 1

        self.flash_delay_spin = QtWidgets.QSpinBox()
        self.flash_delay_spin.setRange(0, 50000)
        self.flash_delay_spin.setSingleStep(100)
        settings_grid.addWidget(QtWidgets.QLabel("Flash Delay (us):"), r, 0)
        settings_grid.addWidget(self.flash_delay_spin, r, 1)
        r += 1

        self.exposure_spin = QtWidgets.QSpinBox()
        self.exposure_spin.setRange(0, 1_000_000)
        self.exposure_spin.setSingleStep(1000)
        settings_grid.addWidget(QtWidgets.QLabel("Exposure (us):"), r, 0)
        settings_grid.addWidget(self.exposure_spin, r, 1)
        r += 1

        self.num_droplets_spin = QtWidgets.QSpinBox()
        self.num_droplets_spin.setRange(0, 20)
        self.num_droplets_spin.setValue(1)
        settings_grid.addWidget(QtWidgets.QLabel("Droplets per image:"), r, 0)
        settings_grid.addWidget(self.num_droplets_spin, r, 1)
        r += 1

        self.print_pw_spin = QtWidgets.QSpinBox()
        self.print_pw_spin.setRange(0, 10000)
        self.print_pw_spin.setSingleStep(50)
        settings_grid.addWidget(QtWidgets.QLabel("Print Pulse Width (us):"), r, 0)
        settings_grid.addWidget(self.print_pw_spin, r, 1)
        r += 1

        self.print_pressure_spin = QtWidgets.QDoubleSpinBox()
        self.print_pressure_spin.setDecimals(3)
        self.print_pressure_spin.setSingleStep(0.01)
        try:
            p_lo, p_hi = self.model.machine_model.get_print_pressure_bounds()
        except Exception:
            p_lo, p_hi = 0.1, 5.0
        self.print_pressure_spin.setRange(float(p_lo), float(p_hi))
        settings_grid.addWidget(QtWidgets.QLabel("Print Pressure (psi):"), r, 0)
        settings_grid.addWidget(self.print_pressure_spin, r, 1)
        r += 1

        left_v.addWidget(settings_group)

        capture_group = QtWidgets.QGroupBox("Capture")
        capture_v = QtWidgets.QVBoxLayout(capture_group)
        self.capture_preview_btn = QtWidgets.QPushButton("Capture Preview (No Save)")
        self.capture_pair_btn = QtWidgets.QPushButton("Capture Background + Droplet")
        self.reject_last_btn = QtWidgets.QPushButton("Reject Last Image")
        capture_v.addWidget(self.capture_preview_btn)
        capture_v.addWidget(self.capture_pair_btn)
        capture_v.addWidget(self.reject_last_btn)

        self.status_label = QtWidgets.QLabel("Idle")
        self.status_label.setWordWrap(True)
        capture_v.addWidget(self.status_label)
        self.flash_safety_label = QtWidgets.QLabel("Flash session disarmed.")
        self.flash_safety_label.setWordWrap(True)
        capture_v.addWidget(self.flash_safety_label)
        left_v.addWidget(capture_group)

        right = QtWidgets.QWidget()
        right_v = QtWidgets.QVBoxLayout(right)
        right_v.setContentsMargins(6, 6, 6, 6)
        right_v.setSpacing(8)

        self.preview_label = QtWidgets.QLabel("No image captured yet.")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumSize(640, 640)
        self.preview_label.setStyleSheet("border: 1px solid #555;")
        right_v.addWidget(self.preview_label, 1)

        self.last_record_label = QtWidgets.QLabel("Last record: -")
        self.last_record_label.setWordWrap(True)
        right_v.addWidget(self.last_record_label)

        root.addWidget(left, 0)
        root.addWidget(right, 1)
        root.setStretchFactor(left, 0)
        root.setStretchFactor(right, 1)

    def _connect_signals(self):
        self.checklist_table.itemSelectionChanged.connect(self._on_selection_changed)
        self.capture_preview_btn.clicked.connect(self._capture_preview_only)
        self.capture_pair_btn.clicked.connect(self._capture_background_then_droplet)
        self.reject_last_btn.clicked.connect(self._reject_last_image)
        self.model.droplet_camera_model.flash_signal.connect(self._apply_flash_safety_state)

        self.flash_duration_spin.valueChanged.connect(
            lambda v: self.controller.set_flash_duration(int(v))
        )
        self.flash_delay_spin.valueChanged.connect(
            lambda v: self.controller.set_flash_delay(int(v))
        )
        self.exposure_spin.valueChanged.connect(
            lambda v: self.controller.set_exposure_time(int(v))
        )
        self.print_pw_spin.valueChanged.connect(
            lambda v: self.controller.set_print_pulse_width(int(v), manual=True)
        )
        self.print_pressure_spin.valueChanged.connect(
            lambda v: self.controller.set_absolute_print_pressure(float(v), manual=True)
        )

    def _sync_setting_controls_from_model(self):
        try:
            self.flash_duration_spin.setValue(int(self.model.droplet_camera_model.get_flash_duration()))
        except Exception:
            pass
        try:
            self.flash_delay_spin.setValue(int(self.model.droplet_camera_model.get_flash_delay()))
        except Exception:
            pass
        try:
            self.exposure_spin.setValue(int(self.model.droplet_camera_model.get_exposure_time()))
        except Exception:
            pass
        try:
            self.print_pw_spin.setValue(int(self.model.machine_model.get_print_pulse_width()))
        except Exception:
            pass
        try:
            self.print_pressure_spin.setValue(float(self.model.machine_model.get_current_print_pressure()))
        except Exception:
            pass

    def _populate_checklist(self):
        statuses = self.store.get_all_status()
        rows = self.store.get_rows()
        self.checklist_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            st = statuses[row["row_key"]]
            bg = int(st["accepted_background"])
            dr = int(st["accepted_droplet"])
            bg_req = int(st["required_background"])
            dr_req = int(st["required_droplet"])
            if st["complete"]:
                status_text = "Complete"
            elif (bg > 0) or (dr > 0):
                status_text = "In Progress"
            else:
                status_text = "Missing"

            expected = f"{row.get('expected_status','')}/{row.get('expected_decision','')}".strip("/")
            required = f"bg>={bg_req}, dr>={dr_req}"
            captured = f"bg {bg}/{bg_req}, dr {dr}/{dr_req}"

            status_item = QtWidgets.QTableWidgetItem(status_text)
            status_item.setData(Qt.UserRole, row["row_key"])
            case_item = QtWidgets.QTableWidgetItem(row["case_id"])
            step_item = QtWidgets.QTableWidgetItem(row["step_label"])
            exp_item = QtWidgets.QTableWidgetItem(expected)
            req_item = QtWidgets.QTableWidgetItem(required)
            cap_item = QtWidgets.QTableWidgetItem(captured)

            tip = row.get("tooltip", "") or row["step_label"]
            for it in (status_item, case_item, step_item, exp_item, req_item, cap_item):
                it.setToolTip(tip)

            if st["complete"]:
                brush = QtGui.QBrush(QtGui.QColor(110, 200, 120))
                status_item.setForeground(brush)
            elif status_text == "In Progress":
                brush = QtGui.QBrush(QtGui.QColor(240, 200, 120))
                status_item.setForeground(brush)
            else:
                brush = QtGui.QBrush(QtGui.QColor(220, 120, 120))
                status_item.setForeground(brush)

            self.checklist_table.setItem(i, 0, status_item)
            self.checklist_table.setItem(i, 1, case_item)
            self.checklist_table.setItem(i, 2, step_item)
            self.checklist_table.setItem(i, 3, exp_item)
            self.checklist_table.setItem(i, 4, req_item)
            self.checklist_table.setItem(i, 5, cap_item)

        if rows and self.checklist_table.currentRow() < 0:
            self.checklist_table.selectRow(0)
        self._update_selection_label()

    def _on_selection_changed(self):
        self._update_selection_label()

    def _selected_row(self):
        ridx = self.checklist_table.currentRow()
        if ridx < 0:
            return None
        item = self.checklist_table.item(ridx, 0)
        if item is None:
            return None
        row_key = item.data(Qt.UserRole)
        if not row_key:
            return None
        return self.store.get_row(row_key)

    def _update_selection_label(self):
        row = self._selected_row()
        if not row:
            self.selected_label_value.setText("Selected: -")
            return
        txt = f"Selected: {row['case_id']} / {row['step_label']}\n{row.get('tooltip','')}"
        self.selected_label_value.setText(txt)

    def _set_buttons_enabled(self, enabled: bool):
        enabled = bool(enabled) and not self._is_flash_fault_latched()
        self.capture_preview_btn.setEnabled(enabled)
        self.capture_pair_btn.setEnabled(enabled)
        self.reject_last_btn.setEnabled(enabled)

    def _is_flash_fault_latched(self):
        getter = getattr(self.model.droplet_camera_model, "get_flash_fault_latched", None)
        if callable(getter):
            try:
                return bool(getter())
            except Exception:
                return False
        return bool(getattr(self.model.droplet_camera_model, "flash_fault_latched", False))

    def _flash_fault_reason_text(self):
        getter = getattr(self.model.droplet_camera_model, "get_flash_fault_reason_display", None)
        if callable(getter):
            try:
                return str(getter())
            except Exception:
                pass
        raw = str(getattr(self.model.droplet_camera_model, "flash_fault_reason", "") or "").strip()
        return raw.replace("_", " ") if raw else "None"

    def _apply_flash_safety_state(self):
        armed_getter = getattr(self.model.droplet_camera_model, "get_flash_session_armed", None)
        session_armed = bool(armed_getter()) if callable(armed_getter) else bool(
            getattr(self.model.droplet_camera_model, "flash_session_armed", False)
        )
        if self._is_flash_fault_latched():
            self._set_buttons_enabled(False)
            self.flash_safety_label.setText(
                "Flash safety fault latched: "
                f"{self._flash_fault_reason_text()}. Close and reopen the dataset window after PE8 is low."
            )
            self.flash_safety_label.setStyleSheet("color: darkred; font-weight: 600;")
        elif session_armed:
            self.flash_safety_label.setText("Flash session armed.")
            self.flash_safety_label.setStyleSheet("color: darkgreen;")
            if not self._capture_inflight:
                self._set_buttons_enabled(True)
        else:
            self.flash_safety_label.setText("Flash session disarmed.")
            self.flash_safety_label.setStyleSheet("color: #555555;")

    def setup_shortcuts(self):
        """
        Match movement shortcuts from the standard droplet imaging window.
        """
        self._movement_shortcuts = []

        def _add_move_shortcut(seq, description, callback):
            shortcut = self.shortcut_manager.add_shortcut(seq, description, callback)
            shortcut.setContext(Qt.ApplicationShortcut)
            self._movement_shortcuts.append(shortcut)

        _add_move_shortcut('Left', 'Move left', lambda: self.move_fraction_of_frame(-0.1, 0))
        _add_move_shortcut('Right', 'Move right', lambda: self.move_fraction_of_frame(0.1, 0))
        _add_move_shortcut('Up', 'Move up', lambda: self.move_fraction_of_frame(0, -0.1))
        _add_move_shortcut('Down', 'Move down', lambda: self.move_fraction_of_frame(0, 0.1))
        _add_move_shortcut('Ctrl+Left', 'Move left', lambda: self.move_fraction_of_frame(-1, 0))
        _add_move_shortcut('Ctrl+Right', 'Move right', lambda: self.move_fraction_of_frame(1, 0))
        _add_move_shortcut('Ctrl+Up', 'Move up', lambda: self.move_fraction_of_frame(0, -1))
        _add_move_shortcut('Ctrl+Down', 'Move down', lambda: self.move_fraction_of_frame(0, 1))
        _add_move_shortcut('k', 'Move forward', lambda: self.controller.set_relative_Y(5, manual=True))
        _add_move_shortcut('j', 'Move backward', lambda: self.controller.set_relative_Y(-5, manual=True))
        _add_move_shortcut('Ctrl+k', 'Move forward', lambda: self.controller.set_relative_Y(25, manual=True))
        _add_move_shortcut('Ctrl+j', 'Move backward', lambda: self.controller.set_relative_Y(-25, manual=True))

    def move_fraction_of_frame(self, x_fraction, y_fraction):
        dX, dY, dZ = self.model.droplet_camera_model.compute_move_by_fraction(x_fraction, y_fraction)
        self.controller.set_relative_coordinates(dX, dY, dZ, manual=False)

    def _set_status(self, text: str, *, color: str = "black"):
        self.status_label.setText(str(text))
        self.status_label.setStyleSheet(f"color: {color};")

    def _machine_state_snapshot(self):
        mm = self.model.machine_model
        try:
            pos = mm.get_current_position_dict() or {}
        except Exception:
            pos = {}
        out = {
            "X": int(pos.get("X", 0)) if isinstance(pos, dict) else 0,
            "Y": int(pos.get("Y", 0)) if isinstance(pos, dict) else 0,
            "Z": int(pos.get("Z", 0)) if isinstance(pos, dict) else 0,
        }
        try:
            out["print_pressure"] = float(mm.get_current_print_pressure())
        except Exception:
            out["print_pressure"] = None
        try:
            out["print_pulse_width_us"] = int(mm.get_print_pulse_width())
        except Exception:
            out["print_pulse_width_us"] = None
        return out

    def _camera_settings_snapshot(self):
        out = {}
        try:
            nf, fdur, fdelay, ndrop, exp = self.model.droplet_camera_model.get_image_metadata()
            out.update(
                {
                    "num_flashes": int(nf),
                    "flash_duration_us": int(fdur),
                    "flash_delay_us": int(fdelay),
                    "num_droplets": int(ndrop),
                    "exposure_time_us": int(exp),
                }
            )
        except Exception:
            pass
        return out

    def _store_capture_record(
        self,
        row,
        role: str,
        frame,
        *,
        pair_id: str | None = None,
        pair_role: str | None = None,
        pair_order: int | None = None,
        pair_capture_mode: str | None = None,
        subtract_background_record_id: str | None = None,
        subtract_background_image_relpath: str | None = None,
    ):
        selected_label = f"{row['case_label']} / {row['step_label']}"
        rec = self.store.capture_for_row(
            row["row_key"],
            role,
            frame,
            selected_label=selected_label,
            machine_state=self._machine_state_snapshot(),
            camera_settings=self._camera_settings_snapshot(),
            reagent_name=self.store.resolve_reagent_name(),
            pair_id=pair_id,
            pair_role=pair_role,
            pair_order=pair_order,
            pair_capture_mode=pair_capture_mode,
            subtract_background_record_id=subtract_background_record_id,
            subtract_background_image_relpath=subtract_background_image_relpath,
        )
        self._show_preview(frame)
        self.last_record_label.setText(
            f"Last record: {rec['record_id']} | {rec['capture_role']} | {rec['case_id']}:{rec['step_id']}\n"
            f"{rec['image_relpath']}"
        )
        return rec

    def _capture_background_then_droplet(self):
        if self._capture_inflight:
            return
        row = self._selected_row()
        if row is None:
            QtWidgets.QMessageBox.warning(self, "No selection", "Select a checklist row before capturing.")
            return

        target_droplets = int(max(1, self.num_droplets_spin.value()))
        pair_id = str(uuid.uuid4())
        pair_capture_mode = "background_then_droplet"
        self._capture_inflight = True
        self._set_buttons_enabled(False)
        self._set_status(
            f"Capturing background + droplet for {row['case_id']} / {row['step_id']}...",
            color="darkblue",
        )

        def _fail(message: str, *, critical: bool = False, dialog_message: str | None = None):
            self._capture_inflight = False
            self._set_buttons_enabled(True)
            self._set_status(message, color="red")
            if dialog_message:
                if critical:
                    QtWidgets.QMessageBox.critical(self, "Capture failed", dialog_message)
                else:
                    QtWidgets.QMessageBox.warning(self, "Capture failed", dialog_message)

        def _finish_success():
            self._capture_inflight = False
            self._set_buttons_enabled(True)
            self._populate_checklist()
            if self.store.is_complete():
                self._set_status("Checklist complete (minimum required replicates met).", color="darkgreen")
            else:
                self._set_status("Background + droplet capture stored.", color="darkgreen")

        def _on_background_frame(frame):
            if frame is None:
                _fail("Background capture failed.", dialog_message="Camera did not return a background frame.")
                return
            try:
                background_record = self._store_capture_record(
                    row,
                    "background",
                    frame,
                    pair_id=pair_id,
                    pair_role="background",
                    pair_order=1,
                    pair_capture_mode=pair_capture_mode,
                )
            except Exception as e:
                _fail(f"Background save failed: {e}", critical=True, dialog_message=str(e))
                return

            bg_rec_id = background_record.get("record_id")
            bg_relpath = background_record.get("image_relpath")

            def _start_paired_droplet_phase():
                self._set_status(
                    f"Capturing droplet for {row['case_id']} / {row['step_id']}...",
                    color="darkblue",
                )

                def _on_droplet_frame(frame):
                    if frame is None:
                        _fail("Droplet capture failed.", dialog_message="Camera did not return a droplet frame.")
                        return
                    try:
                        self._store_capture_record(
                            row,
                            "droplet",
                            frame,
                            pair_id=pair_id,
                            pair_role="droplet",
                            pair_order=2,
                            pair_capture_mode=pair_capture_mode,
                            subtract_background_record_id=bg_rec_id,
                            subtract_background_image_relpath=bg_relpath,
                        )
                    except Exception as e:
                        _fail(f"Droplet save failed: {e}", critical=True, dialog_message=str(e))
                        return
                    _finish_success()

                def _after_set_droplets():
                    ok = self.controller.capture_droplet_image(callback=_on_droplet_frame)
                    if ok is False:
                        _fail("Droplet capture request was dropped (capture already pending).")

                try:
                    self.controller.set_imaging_droplets(target_droplets, callback=_after_set_droplets)
                except Exception as e:
                    _fail(f"Unable to set imaging droplets for droplet capture: {e}")

            _start_paired_droplet_phase()

        def _after_set_background_droplets():
            ok = self.controller.capture_droplet_image(callback=_on_background_frame)
            if ok is False:
                _fail("Background capture request was dropped (capture already pending).")

        try:
            self.controller.set_imaging_droplets(0, callback=_after_set_background_droplets)
        except Exception as e:
            _fail(f"Unable to set imaging droplets for background capture: {e}")

    def _capture_preview_only(self):
        """
        Capture an image using current conditions but do not persist it to checklist storage.
        """
        if self._capture_inflight:
            return

        target_droplets = int(max(0, self.num_droplets_spin.value()))
        self._capture_inflight = True
        self._set_buttons_enabled(False)
        self._set_status(f"Capturing preview (droplets={target_droplets})...", color="darkblue")

        def _on_frame(frame):
            self._capture_inflight = False
            self._set_buttons_enabled(True)
            if frame is None:
                self._set_status("Preview capture failed.", color="red")
                QtWidgets.QMessageBox.warning(self, "Capture failed", "Camera did not return a frame.")
                return
            self._show_preview(frame)
            self._set_status("Preview captured (not saved).", color="darkgreen")

        def _after_set_droplets():
            ok = self.controller.capture_droplet_image(callback=_on_frame)
            if ok is False:
                self._capture_inflight = False
                self._set_buttons_enabled(True)
                self._set_status("Preview capture request was dropped (capture already pending).", color="red")

        try:
            self.controller.set_imaging_droplets(int(target_droplets), callback=_after_set_droplets)
        except Exception as e:
            self._capture_inflight = False
            self._set_buttons_enabled(True)
            self._set_status(f"Unable to set imaging droplets for preview: {e}", color="red")

    def _reject_last_image(self):
        reason, ok = QtWidgets.QInputDialog.getText(
            self,
            "Reject Last Image",
            "Reason (optional):",
            QtWidgets.QLineEdit.Normal,
            "",
        )
        if not ok:
            return
        evt = self.store.reject_last_capture(reason=reason)
        if evt is None:
            QtWidgets.QMessageBox.information(self, "Nothing to reject", "No previous capture to reject.")
            return
        self._populate_checklist()
        self._set_status("Last capture marked as rejected.", color="darkorange")

    def _numpy_to_qimage(self, image):
        if image is None:
            return QImage()
        if image.ndim == 2:
            h, w = image.shape
            return QImage(image.data, w, h, w, QImage.Format_Grayscale8).copy()
        if image.ndim == 3 and image.shape[2] == 3:
            h, w, c = image.shape
            return QImage(image.data, w, h, c * w, QImage.Format_RGB888).copy()
        if image.ndim == 3 and image.shape[2] == 4:
            h, w, c = image.shape
            return QImage(image.data, w, h, c * w, QImage.Format_RGBA8888).copy()
        return QImage()

    def _show_preview(self, image):
        q = self._numpy_to_qimage(image)
        pm = QPixmap.fromImage(q)
        pm = pm.scaled(
            self.preview_label.width(),
            self.preview_label.height(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.preview_label.setPixmap(pm)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)

    def _shutdown_camera_resources(self):
        if self._cleanup_done:
            return
        self._cleanup_done = True
        try:
            self.controller.stop_read_camera()
        except Exception as exc:
            print(f"[NozzleDataset] stop_read_camera failed: {exc}")
        try:
            self.controller.stop_droplet_camera()
        except Exception as exc:
            print(f"[NozzleDataset] stop_droplet_camera failed: {exc}")

    def done(self, r):
        self._shutdown_camera_resources()
        super().done(r)

    def closeEvent(self, event):
        self._shutdown_camera_resources()
        event.accept()


class RefuelCameraWindow(QtWidgets.QDialog):
    def __init__(self, main_window, model, controller):
        super().__init__()
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict

        self.model = model
        self.refuel_camera_model = self.model.refuel_camera_model
        self.refuel_camera_model.attach_owner_model(self.model)
        self.controller = controller
        self._camera_ready = False
        self._camera_failure_shown = False
        self._borrowed_refuel_monitor_camera = False
        self._dataset_sequence_state = None
        self._capture_interval_ms = 500
        self._save_dir = Path(__file__).resolve().parents[2] / "artifacts" / "refuel_camera_frames"
        self.refuel_camera_model.set_capture_interval_ms(self._capture_interval_ms)

        self.shortcut_manager = ShortcutManager(self)
        self.setup_shortcuts()
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle("Refuel Camera")
        self.resize(1320, 860)

        root = QHBoxLayout(self)

        control_container = QtWidgets.QWidget()
        control_layout = QVBoxLayout(control_container)
        control_layout.setContentsMargins(0, 0, 0, 0)

        capture_group = QtWidgets.QGroupBox("Capture")
        capture_form = QtWidgets.QFormLayout(capture_group)
        self.capture_button = QPushButton("Start Capturing Images")
        self.capture_button.clicked.connect(self.toggle_capture)
        self.save_button = QPushButton("Save Snapshot")
        self.save_button.clicked.connect(self.save_frame)

        self.level_label = QLabel("Current Level: N/A")
        self.level_label.setAlignment(Qt.AlignCenter)
        self.level_label.setStyleSheet("background-color: lightgray; border: 1px solid black; padding: 4px;")

        self.snapshot_folder_label = QLabel(str(self._save_dir))
        self.snapshot_folder_label.setWordWrap(True)
        self.snapshot_folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.last_snapshot_label = QLabel("-")
        self.last_snapshot_label.setWordWrap(True)
        self.last_snapshot_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.capture_help_label = QLabel(
            "Use Save Snapshot for ad hoc raw images. Use Dataset Capture below for training data."
        )
        self.capture_help_label.setWordWrap(True)

        capture_form.addRow(self.capture_button)
        capture_form.addRow(self.save_button)
        capture_form.addRow("Current Level", self.level_label)
        capture_form.addRow("Snapshot Folder", self.snapshot_folder_label)
        capture_form.addRow("Last Snapshot", self.last_snapshot_label)
        capture_form.addRow(self.capture_help_label)
        control_layout.addWidget(capture_group)

        analysis_group = QtWidgets.QGroupBox("Analysis")
        analysis_form = QtWidgets.QFormLayout(analysis_group)

        self.offset_spinbox = QSpinBox()
        self.offset_spinbox.setRange(0, 100)
        self.offset_spinbox.setValue(40)
        self.offset_spinbox.setSingleStep(2)
        self.offset_spinbox.valueChanged.connect(self.update_analysis)

        self.width_spinbox = QSpinBox()
        self.width_spinbox.setRange(0, 200)
        self.width_spinbox.setValue(20)
        self.width_spinbox.setSingleStep(2)
        self.width_spinbox.valueChanged.connect(self.update_analysis)

        self.threshold_spinbox = QSpinBox()
        self.threshold_spinbox.setRange(5, 250)
        self.threshold_spinbox.setValue(60)
        self.threshold_spinbox.setSingleStep(5)
        self.threshold_spinbox.valueChanged.connect(self.update_analysis)

        self.prom_spinbox = QSpinBox()
        self.prom_spinbox.setRange(2, 20)
        self.prom_spinbox.setValue(4)
        self.prom_spinbox.setSingleStep(1)
        self.prom_spinbox.valueChanged.connect(self.update_analysis)

        self.empty_cutoff = QDoubleSpinBox()
        self.empty_cutoff.setDecimals(2)
        self.empty_cutoff.setRange(0.0, 2.0)
        self.empty_cutoff.setValue(0.25)
        self.empty_cutoff.setSingleStep(0.05)
        self.empty_cutoff.valueChanged.connect(self.update_analysis)

        analysis_form.addRow("Left Offset", self.offset_spinbox)
        analysis_form.addRow("Channel Width", self.width_spinbox)
        analysis_form.addRow("Threshold", self.threshold_spinbox)
        analysis_form.addRow("Prominence", self.prom_spinbox)
        analysis_form.addRow("Empty Cutoff", self.empty_cutoff)
        control_layout.addWidget(analysis_group)

        dataset_group = QtWidgets.QGroupBox("Dataset Capture")
        dataset_form = QtWidgets.QFormLayout(dataset_group)

        dataset_button_row = QtWidgets.QGridLayout()
        self.dataset_start_button = QPushButton("Start Dataset Session")
        self.dataset_start_button.clicked.connect(self.start_dataset_session)
        self.dataset_end_button = QPushButton("End Dataset Session")
        self.dataset_end_button.clicked.connect(self.end_dataset_session)
        self.dataset_scene_button = QPushButton("Start New Scene")
        self.dataset_scene_button.clicked.connect(self.start_dataset_scene)
        self.dataset_capture_single_button = QPushButton("Capture Single")
        self.dataset_capture_single_button.clicked.connect(self.capture_dataset_single)
        self.dataset_capture_sequence_button = QPushButton("Capture Sequence")
        self.dataset_capture_sequence_button.clicked.connect(self.capture_dataset_sequence)
        self.dataset_reject_last_button = QPushButton("Reject Last Capture")
        self.dataset_reject_last_button.clicked.connect(self.reject_last_dataset_capture)

        dataset_button_row.addWidget(self.dataset_start_button, 0, 0)
        dataset_button_row.addWidget(self.dataset_end_button, 0, 1)
        dataset_button_row.addWidget(self.dataset_scene_button, 1, 0)
        dataset_button_row.addWidget(self.dataset_capture_single_button, 1, 1)
        dataset_button_row.addWidget(self.dataset_capture_sequence_button, 2, 0)
        dataset_button_row.addWidget(self.dataset_reject_last_button, 2, 1)
        dataset_form.addRow(dataset_button_row)

        self.dataset_session_path_label = QLabel("-")
        self.dataset_session_path_label.setWordWrap(True)
        self.dataset_session_path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.dataset_scene_label = QLabel("Scene: N/A")
        self.dataset_scene_label.setWordWrap(True)
        self.dataset_status_label = QLabel("Dataset idle.")
        self.dataset_status_label.setWordWrap(True)

        self.dataset_help_label = QLabel(
            "Workflow: start dataset session, start a scene, capture singles or sequences, then annotate offline."
        )
        self.dataset_help_label.setWordWrap(True)

        self.dataset_purpose_combo = QComboBox()
        self.dataset_purpose_combo.addItems(["nominal_static", "stress", "temporal"])

        self.dataset_scene_tags_edit = QLineEdit()
        self.dataset_scene_tags_edit.setPlaceholderText("comma-separated scene tags")
        self.dataset_frame_tags_edit = QLineEdit()
        self.dataset_frame_tags_edit.setPlaceholderText("comma-separated frame tags")

        self.dataset_sequence_length_spin = QSpinBox()
        self.dataset_sequence_length_spin.setRange(1, 1000)
        self.dataset_sequence_length_spin.setValue(10)

        self.dataset_sequence_interval_spin = QSpinBox()
        self.dataset_sequence_interval_spin.setRange(1, 60000)
        self.dataset_sequence_interval_spin.setValue(self._capture_interval_ms)
        self.dataset_sequence_interval_spin.setSuffix(" ms")

        self.dataset_notes_edit = QtWidgets.QPlainTextEdit()
        self.dataset_notes_edit.setPlaceholderText("Optional notes for the current dataset session/scene/frame.")
        self.dataset_notes_edit.setFixedHeight(80)

        dataset_form.addRow("Session Path", self.dataset_session_path_label)
        dataset_form.addRow("Current Scene", self.dataset_scene_label)
        dataset_form.addRow(self.dataset_help_label)
        dataset_form.addRow("Scene Purpose", self.dataset_purpose_combo)
        dataset_form.addRow("Scene Tags", self.dataset_scene_tags_edit)
        dataset_form.addRow("Frame Tags", self.dataset_frame_tags_edit)
        dataset_form.addRow("Sequence Length", self.dataset_sequence_length_spin)
        dataset_form.addRow("Sequence Interval", self.dataset_sequence_interval_spin)
        dataset_form.addRow("Notes", self.dataset_notes_edit)
        dataset_form.addRow("Status", self.dataset_status_label)
        control_layout.addWidget(dataset_group)
        control_layout.addStretch(1)

        control_scroll = QtWidgets.QScrollArea()
        control_scroll.setWidgetResizable(True)
        control_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        control_scroll.setMinimumWidth(380)
        control_scroll.setWidget(control_container)

        preview_container = QtWidgets.QWidget()
        preview_layout = QtWidgets.QVBoxLayout(preview_container)
        preview_layout.setContentsMargins(0, 0, 0, 0)

        preview_title = QLabel("Live Preview")
        preview_title.setAlignment(Qt.AlignCenter)
        preview_title.setStyleSheet("font-size: 16px; font-weight: 600;")

        self.image_label = QLabel("No image captured yet.")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setMinimumSize(760, 560)
        self.image_label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.image_label.setStyleSheet("background-color: black; border: 1px solid #444; padding: 8px;")
        self._preview_pixmap = None

        preview_layout.addWidget(preview_title)
        preview_layout.addWidget(self.image_label, 1)

        root.addWidget(control_scroll, 0)
        root.addWidget(preview_container, 1)

        self.analysis_control_widgets = (
            self.offset_spinbox,
            self.width_spinbox,
            self.threshold_spinbox,
            self.prom_spinbox,
            self.empty_cutoff,
        )
        self.dataset_control_widgets = (
            self.dataset_end_button,
            self.dataset_scene_button,
            self.dataset_capture_single_button,
            self.dataset_capture_sequence_button,
            self.dataset_reject_last_button,
            self.dataset_purpose_combo,
            self.dataset_scene_tags_edit,
            self.dataset_frame_tags_edit,
            self.dataset_sequence_length_spin,
            self.dataset_sequence_interval_spin,
            self.dataset_notes_edit,
        )

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.capture_image)
        self.capturing = False

        self.refuel_camera_model.update_level_ui_signal.connect(self.update_refuel_ui)
        self.start_camera()
        self.update_analysis()
        self.update_refuel_ui()

    def setup_shortcuts(self):
        """Set up keyboard shortcuts using the shortcut manager."""
        self.shortcut_manager.add_shortcut('Left', 'Move left', lambda: self.controller.set_relative_coordinates(0, -self.model.machine_model.step_size, 0, manual=True,override=True))
        self.shortcut_manager.add_shortcut('Right', 'Move right', lambda: self.controller.set_relative_coordinates(0, self.model.machine_model.step_size, 0, manual=True,override=True))
        self.shortcut_manager.add_shortcut('Up', 'Move forward', lambda: self.controller.set_relative_coordinates(self.model.machine_model.step_size, 0, 0, manual=True,override=True))
        self.shortcut_manager.add_shortcut('Down', 'Move backward', lambda: self.controller.set_relative_coordinates(-self.model.machine_model.step_size, 0, 0, manual=True,override=True))
        self.shortcut_manager.add_shortcut('k', 'Move up', lambda: self.controller.set_relative_coordinates(0, 0, -self.model.machine_model.step_size, manual=True,override=True))
        self.shortcut_manager.add_shortcut('m', 'Move down', lambda: self.controller.set_relative_coordinates(0, 0, self.model.machine_model.step_size, manual=True,override=True))
        self.shortcut_manager.add_shortcut('Ctrl+Up', 'Increase step size', self.model.machine_model.increase_step_size)
        self.shortcut_manager.add_shortcut('Ctrl+Down', 'Decrease step size', self.model.machine_model.decrease_step_size)

        self.shortcut_manager.add_shortcut('1','Large refuel pressure decrease', lambda: self.controller.set_relative_refuel_pressure(-1,manual=True))
        self.shortcut_manager.add_shortcut('2','Small refuel pressure decrease', lambda: self.controller.set_relative_refuel_pressure(-0.1,manual=True))
        self.shortcut_manager.add_shortcut('3','Small refuel pressure increase', lambda: self.controller.set_relative_refuel_pressure(0.1,manual=True))
        self.shortcut_manager.add_shortcut('4','Large refuel pressure increase', lambda: self.controller.set_relative_refuel_pressure(1,manual=True))
        
        self.shortcut_manager.add_shortcut('6','Large print pressure decrease', lambda: self.controller.set_relative_print_pressure(-1,manual=True))
        self.shortcut_manager.add_shortcut('7','Small print pressure decrease', lambda: self.controller.set_relative_print_pressure(-0.1,manual=True))
        self.shortcut_manager.add_shortcut('8','Small print pressure increase', lambda: self.controller.set_relative_print_pressure(0.1,manual=True))
        self.shortcut_manager.add_shortcut('9','Large print pressure increase', lambda: self.controller.set_relative_print_pressure(1,manual=True))
  
        self.shortcut_manager.add_shortcut('z','Refuel only 20', lambda: self.controller.refuel_only(20))  
        self.shortcut_manager.add_shortcut('x','Refuel only 5', lambda: self.controller.refuel_only(5))  
        self.shortcut_manager.add_shortcut('c','Print only 5', lambda: self.controller.print_only(5))
        self.shortcut_manager.add_shortcut('v','Print only 20', lambda: self.controller.print_only(20))
        self.shortcut_manager.add_shortcut('t','Print 20 droplets', lambda: self.controller.print_droplets(20))

    @staticmethod
    def _format_value(value, suffix=""):
        if value is None:
            return "-"
        try:
            return f"{float(value):.1f}{suffix}"
        except Exception:
            return f"{value}{suffix}"

    @staticmethod
    def _parse_tag_text(text):
        parts = []
        seen = set()
        for raw in str(text or "").split(","):
            value = raw.strip()
            if not value:
                continue
            lowered = value.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            parts.append(value)
        return parts

    def _dataset_camera_profile_name(self):
        machine = getattr(self.controller, "machine", None)
        refuel_camera = getattr(machine, "refuel_camera", None) if machine is not None else None
        if refuel_camera is None:
            return "refuel_camera_default"
        return str(refuel_camera.__class__.__name__ or "refuel_camera_default")

    def _build_dataset_machine_context(self, base_context=None):
        payload = dict(base_context or {})
        machine_model = getattr(self.model, "machine_model", None)
        if machine_model is None:
            return payload
        payload.setdefault("regulating_print_pressure", bool(getattr(machine_model, "regulating_print_pressure", False)))
        payload.setdefault("regulating_refuel_pressure", bool(getattr(machine_model, "regulating_refuel_pressure", False)))
        for key, getter_name in (
            ("print_pressure", "get_current_print_pressure"),
            ("refuel_pressure", "get_current_refuel_pressure"),
            ("print_pulse_width", "get_print_pulse_width"),
            ("refuel_pulse_width", "get_refuel_pulse_width"),
            ("location", "get_current_location"),
        ):
            getter = getattr(machine_model, getter_name, None)
            if callable(getter):
                try:
                    payload[key] = getter()
                except Exception:
                    pass
        return payload

    def _build_dataset_camera_context(self):
        return {
            "camera_profile_name": self._dataset_camera_profile_name(),
            "capture_interval_ms": int(self._capture_interval_ms),
            "analysis_parameters": {
                "left_offset": int(self.offset_spinbox.value()),
                "channel_width": int(self.width_spinbox.value()),
                "threshold": int(self.threshold_spinbox.value()),
                "prominence": int(self.prom_spinbox.value()),
                "empty_cutoff": float(self.empty_cutoff.value()),
            },
        }

    def _capture_refuel_frame_with_context(self):
        capture_with_context = getattr(self.controller, "capture_refuel_image_with_context", None)
        if callable(capture_with_context):
            return capture_with_context(analyze=True)
        frame = self.controller.capture_refuel_image()
        context_getter = getattr(self.controller, "get_refuel_capture_context", None)
        context = context_getter() if callable(context_getter) else {}
        return frame, context

    def _set_analysis_controls_enabled(self, enabled):
        for widget in self.analysis_control_widgets:
            widget.setEnabled(enabled)

    def _set_dataset_controls_enabled(self, enabled):
        for widget in self.dataset_control_widgets:
            widget.setEnabled(enabled)

    def _sync_dataset_labels(self):
        run_dir = self.refuel_camera_model.get_dataset_run_dir()
        self.dataset_session_path_label.setText(str(run_dir or "-"))
        scene = self.refuel_camera_model.get_dataset_current_scene()
        if scene:
            self.dataset_scene_label.setText(
                f"Scene: {scene.get('scene_id', 'N/A')} ({scene.get('purpose', 'unknown')})"
            )
        else:
            self.dataset_scene_label.setText("Scene: N/A")

    def _sync_session_controls(self):
        session_active = self.refuel_camera_model.is_session_active()
        burst_active = self.refuel_camera_model.is_burst_in_progress()
        dataset_active = self.refuel_camera_model.is_dataset_session_active()
        dataset_scene_active = self.refuel_camera_model.get_dataset_current_scene() is not None
        dataset_sequence_active = self._dataset_sequence_state is not None
        analysis_locked = session_active or burst_active

        self.capture_button.setEnabled(self._camera_ready)
        self.save_button.setEnabled(self.refuel_camera_model.get_raw_capture_image() is not None)
        self._set_analysis_controls_enabled(self._camera_ready and not analysis_locked)
        self.dataset_start_button.setEnabled(self._camera_ready and not dataset_active and not dataset_sequence_active)
        self.dataset_end_button.setEnabled(dataset_active and not dataset_sequence_active)
        self._set_dataset_controls_enabled(dataset_active and not dataset_sequence_active)
        if not dataset_scene_active:
            self.dataset_capture_single_button.setEnabled(False)
            self.dataset_capture_sequence_button.setEnabled(False)
        if not dataset_active:
            self.dataset_scene_button.setEnabled(False)
            self.dataset_capture_single_button.setEnabled(False)
            self.dataset_capture_sequence_button.setEnabled(False)
            self.dataset_reject_last_button.setEnabled(False)
        if not self._camera_ready:
            self.dataset_capture_single_button.setEnabled(False)
            self.dataset_capture_sequence_button.setEnabled(False)
        self.dataset_reject_last_button.setEnabled(
            dataset_active
            and not dataset_sequence_active
            and bool(self.refuel_camera_model.get_dataset_frame_records())
        )
        self._sync_dataset_labels()

    def start_dataset_session(self):
        if not self._camera_ready:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Refuel camera is not ready.")
            return
        run_dir = self.refuel_camera_model.start_dataset_session(
            operator_id=os.getenv("USERNAME") or "unknown",
            notes=self.dataset_notes_edit.toPlainText().strip(),
            camera_profile_name=self._dataset_camera_profile_name(),
            default_sequence_length=self.dataset_sequence_length_spin.value(),
            default_sequence_interval_ms=self.dataset_sequence_interval_spin.value(),
        )
        if not run_dir:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Unable to start a refuel dataset session.")
            return
        self.dataset_status_label.setText("Dataset session started. Create a scene before capturing frames.")
        self._sync_session_controls()

    def end_dataset_session(self):
        if not self.refuel_camera_model.is_dataset_session_active():
            return
        self._dataset_sequence_state = None
        run_dir = self.refuel_camera_model.end_dataset_session()
        self.dataset_status_label.setText(f"Dataset session ended. Last run: {run_dir or '-'}")
        self._sync_session_controls()

    def start_dataset_scene(self):
        if not self.refuel_camera_model.is_dataset_session_active():
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Start a dataset session before creating a scene.")
            return
        machine_context = self._build_dataset_machine_context(
            getattr(self.controller, "get_refuel_capture_context", lambda: {})()
        )
        scene = self.refuel_camera_model.start_dataset_scene(
            purpose=self.dataset_purpose_combo.currentText(),
            scene_tags=self._parse_tag_text(self.dataset_scene_tags_edit.text()),
            notes=self.dataset_notes_edit.toPlainText().strip(),
            geometry_expected_static=True,
            machine_context=machine_context,
            camera_context=self._build_dataset_camera_context(),
        )
        self.dataset_status_label.setText(f"Active scene: {scene.get('scene_id', 'N/A')}")
        self._sync_session_controls()

    def _capture_dataset_frame(self, *, frame_kind, sequence_id="", sequence_index=1, sequence_length=1):
        if not self.refuel_camera_model.is_dataset_session_active():
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Start a dataset session before capturing frames.")
            return False
        if self.refuel_camera_model.get_dataset_current_scene() is None:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Start a scene before capturing frames.")
            return False
        if not self._camera_ready:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Refuel camera is not ready.")
            return False

        frame, context = self._capture_refuel_frame_with_context()
        if frame is None:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Camera did not return a frame.")
            self.dataset_status_label.setText("Dataset capture failed: no frame returned.")
            return False

        record = self.refuel_camera_model.capture_dataset_frame(
            frame,
            frame_kind=frame_kind,
            sequence_id=sequence_id,
            sequence_index=sequence_index,
            sequence_length=sequence_length,
            frame_tags=self._parse_tag_text(self.dataset_frame_tags_edit.text()),
            notes=self.dataset_notes_edit.toPlainText().strip(),
            machine_context=self._build_dataset_machine_context(context),
            camera_context=self._build_dataset_camera_context(),
        )
        if record is None:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Failed to persist the dataset frame.")
            self.dataset_status_label.setText("Dataset capture failed while writing the frame.")
            return False
        self.dataset_status_label.setText(
            f"Captured {record.get('frame_id', '')} ({record.get('frame_kind', 'single')})."
        )
        self._sync_session_controls()
        return True

    def capture_dataset_single(self):
        self._capture_dataset_frame(frame_kind="single", sequence_index=1, sequence_length=1)

    def capture_dataset_sequence(self):
        if self._dataset_sequence_state is not None:
            return
        sequence_length = int(self.dataset_sequence_length_spin.value())
        if sequence_length <= 0:
            QtWidgets.QMessageBox.warning(self, "Dataset Capture", "Sequence length must be at least 1.")
            return
        sequence_id = self.refuel_camera_model.next_dataset_sequence_id()
        self._dataset_sequence_state = {
            "sequence_id": sequence_id,
            "sequence_length": sequence_length,
            "next_index": 1,
            "interval_ms": int(self.dataset_sequence_interval_spin.value()),
        }
        self.dataset_status_label.setText(f"Capturing sequence {sequence_id}...")
        self._sync_session_controls()
        QtCore.QTimer.singleShot(0, self._capture_next_dataset_sequence_frame)

    def _capture_next_dataset_sequence_frame(self):
        state = self._dataset_sequence_state
        if state is None:
            return

        ok = self._capture_dataset_frame(
            frame_kind="sequence",
            sequence_id=state["sequence_id"],
            sequence_index=state["next_index"],
            sequence_length=state["sequence_length"],
        )
        if not ok:
            self._dataset_sequence_state = None
            self.dataset_status_label.setText("Sequence capture stopped due to capture failure.")
            self._sync_session_controls()
            return

        if state["next_index"] >= state["sequence_length"]:
            self.dataset_status_label.setText(f"Sequence {state['sequence_id']} complete.")
            self._dataset_sequence_state = None
            self._sync_session_controls()
            return

        state["next_index"] += 1
        QtCore.QTimer.singleShot(int(state["interval_ms"]), self._capture_next_dataset_sequence_frame)

    def reject_last_dataset_capture(self):
        if not self.refuel_camera_model.get_dataset_frame_records():
            QtWidgets.QMessageBox.information(self, "Nothing to reject", "No dataset capture is available to reject.")
            return
        reason, ok = QtWidgets.QInputDialog.getText(
            self,
            "Reject Last Dataset Capture",
            "Reason (optional):",
            QtWidgets.QLineEdit.Normal,
            "",
        )
        if not ok:
            return
        evt = self.refuel_camera_model.reject_last_dataset_capture(reason=reason)
        if evt is None:
            QtWidgets.QMessageBox.information(self, "Nothing to reject", "No dataset capture is available to reject.")
            return
        self.dataset_status_label.setText("Last dataset capture marked as rejected.")
        self._sync_session_controls()

    def toggle_capture(self):
        """Starts or stops capturing images based on the button toggle."""
        if not self._camera_ready:
            return
        if self.capturing:
            self.timer.stop()
            self.capture_button.setText("Start Capturing Images")
            try:
                self.refuel_camera_model.set_refuel_diagnostic_capture_active(False)
            except Exception:
                pass
        else:
            self.timer.start(self._capture_interval_ms)
            self.capture_button.setText("Stop Capturing Images")
            try:
                self.refuel_camera_model.set_refuel_diagnostic_capture_active(True)
            except Exception:
                pass
        self.capturing = not self.capturing

    def _set_capture_idle(self):
        self.timer.stop()
        self.capturing = False
        self.capture_button.setText("Start Capturing Images")
        try:
            self.refuel_camera_model.set_refuel_diagnostic_capture_active(False)
        except Exception:
            pass

    def _handle_camera_failure(self, message, *, popup=False):
        self._camera_ready = False
        self._set_capture_idle()
        self._dataset_sequence_state = None
        self.capture_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self._preview_pixmap = None
        self.image_label.clear()
        self.image_label.setText(message)
        self.level_label.setText("Current Level: N/A")
        self.dataset_status_label.setText(message)
        if popup and not self._camera_failure_shown:
            self._camera_failure_shown = True
            QtWidgets.QMessageBox.warning(self, "Refuel Camera Unavailable", message)
        self._sync_session_controls()

    def start_camera(self):
        self._borrowed_refuel_monitor_camera = False
        try:
            self._borrowed_refuel_monitor_camera = bool(
                self.refuel_camera_model.is_refuel_monitor_camera_active()
            )
        except Exception:
            self._borrowed_refuel_monitor_camera = False
        try:
            self.controller.start_refuel_camera()
            machine = getattr(self.controller, "machine", None)
            refuel_camera = getattr(machine, "refuel_camera", None) if machine is not None else None
            if isinstance(refuel_camera, NullCamera):
                raise RuntimeError("Refuel camera is unavailable on this system.")
        except Exception as exc:
            self._handle_camera_failure(str(exc), popup=True)
            return False

        self._camera_ready = True
        self.capture_button.setEnabled(True)
        self._sync_session_controls()
        return True

    def capture_image(self):
        if not self._camera_ready:
            return
        try:
            frame = self.controller.capture_refuel_image()
        except Exception as exc:
            self._handle_camera_failure(f"Refuel capture failed: {exc}", popup=True)
            return
        if frame is None:
            self._handle_camera_failure("Camera did not return a frame.", popup=True)

    def stop_camera(self):
        try:
            if (
                self._borrowed_refuel_monitor_camera
                and self.refuel_camera_model.is_refuel_monitor_camera_active()
            ):
                self._borrowed_refuel_monitor_camera = False
                return
        except Exception:
            pass
        try:
            self.controller.stop_refuel_camera()
        except Exception as exc:
            print(f"[RefuelCamera] stop_camera failed: {exc}")
        self._borrowed_refuel_monitor_camera = False

    def save_frame(self):
        """Save the latest raw frame to the snapshot directory."""
        raw_image = self.refuel_camera_model.get_raw_capture_image()
        if raw_image is None:
            QtWidgets.QMessageBox.information(
                self,
                "No Snapshot Available",
                "Capture an image before saving a snapshot.",
            )
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._save_dir.mkdir(parents=True, exist_ok=True)
        filename = self._save_dir / f"refuel_frame_{timestamp}.png"
        ok = cv2.imwrite(str(filename), raw_image)
        if not ok:
            QtWidgets.QMessageBox.warning(
                self,
                "Snapshot Failed",
                f"Unable to write snapshot to:\n{filename}",
            )
            return

        self.refuel_camera_model.record_manual_frame()
        self.last_snapshot_label.setText(str(filename.resolve()))
        self._sync_session_controls()

    def numpy_to_qimage(self, image):
        """Converts a numpy array (captured image) to a QImage."""
        height, width, channels = image.shape
        bytes_per_line = channels * width
        qimage = QImage(image.data, width, height, bytes_per_line, QImage.Format_RGB888)
        return qimage.rgbSwapped()

    def numpy_to_qimage_grayscale(self, image):
        """Converts a grayscale numpy array to a QImage."""
        height, width = image.shape
        bytes_per_line = width
        qimage = QImage(image.data, width, height, bytes_per_line, QImage.Format_Grayscale8)
        return qimage

    def _update_preview_pixmap(self):
        if self._preview_pixmap is None:
            return
        scaled = self._preview_pixmap.scaled(
            self.image_label.size(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.image_label.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_preview_pixmap()

    @staticmethod
    def _prepare_refuel_preview_image(raw_image, annotated_image):
        if annotated_image is not None:
            return annotated_image
        if raw_image is not None:
            return cv2.rotate(raw_image, cv2.ROTATE_90_COUNTERCLOCKWISE)
        return None

    def update_refuel_ui(self):
        raw_image = self.refuel_camera_model.get_raw_capture_image()
        annotated_image = self.refuel_camera_model.get_annotated_image()
        preview_image = self._prepare_refuel_preview_image(raw_image, annotated_image)

        if preview_image is not None:
            qimage = self.numpy_to_qimage(preview_image)
            self._preview_pixmap = QPixmap.fromImage(qimage)
            self._update_preview_pixmap()

        level = self.refuel_camera_model.get_current_level()
        if level is not None:
            self.level_label.setText(f"Current Level: {level:.1f}")
        else:
            self.level_label.setText("Current Level: N/A")

        self._sync_session_controls()

    def update_analysis(self):
        """Update the analysis parameters based on the spinbox values."""
        offset = self.offset_spinbox.value()
        width = self.width_spinbox.value()
        threshold = self.threshold_spinbox.value()
        prom = self.prom_spinbox.value()
        empty_cutoff = self.empty_cutoff.value()
        self.refuel_camera_model.update_analysis_parameters(offset, width, threshold, prom, empty_cutoff)

    def closeEvent(self, event):
        """Handle the closing of the dialog."""
        self._dataset_sequence_state = None
        try:
            self.refuel_camera_model.close_session()
        except Exception as exc:
            print(f"[RefuelCamera] close_session failed: {exc}")
        try:
            self.refuel_camera_model.end_dataset_session()
        except Exception as exc:
            print(f"[RefuelCamera] end_dataset_session failed: {exc}")
        self._set_capture_idle()
        self.stop_camera()
        event.accept()
        super().closeEvent(event)


