from types import SimpleNamespace

import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from tests.calibration_test_utils import SignalStub, ensure_calibration_import_stubs


ensure_calibration_import_stubs()

from CalibrationClasses.View import CalibrationModePreflightDialog, DropletImagingDialog


_PRINT_PROFILES = [
    {
        "id": "water_droplet",
        "name": "Water - droplet",
        "mode": "droplet",
        "material": "water",
        "print_pressure": 0.6,
        "refuel_pressure": 0.3,
        "print_pulse_width": 1300,
        "refuel_pulse_width": 3000,
    },
    {
        "id": "water_stream",
        "name": "Water - stream",
        "mode": "stream",
        "material": "water",
        "print_pressure": 0.8,
        "refuel_pressure": 0.8,
        "print_pulse_width": 2500,
        "refuel_pulse_width": 6000,
    },
]


class _DropletCameraModelStub:
    def __init__(self, *, droplet_image_updated=None):
        self.flash_duration = 1000
        self.flash_delay = 2000
        self.num_droplets = 1
        self.exposure_time = 5000
        self.num_flashes = 0
        self.ext_counter = 0
        self.flash_session_armed = False
        self.flash_fault_latched = False
        self.flash_fault_reason = ""
        self.droplet_image_updated = (
            droplet_image_updated
            if droplet_image_updated is not None
            else SignalStub()
        )
        self.flash_signal = SignalStub()

    def get_flash_duration(self):
        return self.flash_duration

    def get_flash_delay(self):
        return self.flash_delay

    def get_num_droplets(self):
        return self.num_droplets

    def get_exposure_time(self):
        return self.exposure_time

    def get_num_flashes(self):
        return self.num_flashes

    def get_trigger_counter(self):
        return self.ext_counter

    def get_flash_session_armed(self):
        return self.flash_session_armed

    def get_flash_fault_latched(self):
        return self.flash_fault_latched

    def get_flash_fault_reason_display(self):
        return "None"

    def get_original_image(self):
        return np.full((120, 80), 180, dtype=np.uint8)


class _CalibrationManagerStub:
    def __init__(self):
        self.analyzedImageUpdated = SignalStub()
        self.onlineStreamDebugUpdated = SignalStub()
        self.calibrationStageChanged = SignalStub()
        self.calibrationCompleted = SignalStub()
        self.calibrationQueueCompleted = SignalStub()
        self.calibrationError = SignalStub()
        self.position_diff_dict_signal = SignalStub()
        self.characterizationSummaryUpdated = SignalStub()
        self.readinessChanged = SignalStub()
        self.streamCaptureStateChanged = SignalStub()
        self.streamCalibrationSequenceStateChanged = SignalStub()
        self.dropletCalibrationSequenceStateChanged = SignalStub()
        self.activeCalibration = None
        self.calibration_queue = []
        self.state = {"status": "idle"}
        self.sequence_state = {"status": "idle"}
        self.droplet_sequence_state = {"status": "idle"}
        self.start_pressure = 0.80
        self.mode_override_audit_calls = []

    def clear_calibration_memory_ui_recommendation_state(self):
        return None

    def get_record_mode_enabled(self):
        return True

    def get_calibration_memory_enabled(self):
        return True

    def _emit_readiness(self):
        return None

    def is_pulsewidth_sweep_active(self):
        return False

    def is_stream_gravimetric_capture_busy(self):
        return str(self.state.get("status") or "idle") != "idle"

    def get_stream_gravimetric_capture_state(self):
        return dict(self.state)

    def is_stream_calibration_sequence_busy(self):
        return str(self.sequence_state.get("status") or "idle") in {
            "pending_gripper_refresh",
            "refreshing_gripper",
            "running",
        }

    def has_open_stream_calibration_sequence(self):
        return str(self.sequence_state.get("status") or "idle") != "idle"

    def get_stream_calibration_sequence_state(self):
        return dict(self.sequence_state)

    def is_droplet_calibration_sequence_busy(self):
        return str(self.droplet_sequence_state.get("status") or "idle") in {
            "pending_gripper_refresh",
            "refreshing_gripper",
            "running",
        }

    def has_open_droplet_calibration_sequence(self):
        return str(self.droplet_sequence_state.get("status") or "idle") != "idle"

    def get_droplet_calibration_sequence_state(self):
        return dict(self.droplet_sequence_state)

    def set_start_pressure(self, pressure):
        self.start_pressure = float(pressure)

    def get_start_pressure(self):
        return float(self.start_pressure)

    def record_calibration_mode_override(self, **details):
        self.mode_override_audit_calls.append(dict(details))
        return {"event_type": "calibration_mode_override_authorized"}


class _MachineModelStub:
    def __init__(self, *, print_pulse_width=1400, print_pressure=0.80):
        self.machine_connected = True
        self.machine_state_updated = SignalStub()
        self.pressure_updated = SignalStub()
        self.printing_parameters_updated = SignalStub()
        self.print_pulse_width = int(print_pulse_width)
        self.refuel_pulse_width = 3000
        self.print_pressure = float(print_pressure)
        self.refuel_pressure = 0.30

    def is_connected(self):
        return bool(self.machine_connected)

    def get_print_pressure_bounds(self):
        return (0.10, 5.00)

    def get_print_pulse_width(self):
        return int(self.print_pulse_width)

    def get_refuel_pulse_width(self):
        return int(self.refuel_pulse_width)

    def get_current_print_pressure(self):
        return float(self.print_pressure)

    def get_current_refuel_pressure(self):
        return float(self.refuel_pressure)

    def get_target_print_pressure(self):
        return float(self.print_pressure)

    def get_target_refuel_pressure(self):
        return float(self.refuel_pressure)


class _ControllerStub:
    def __init__(self, manager=None, *, preflight_enabled=False):
        self.manager = manager
        self.model = None
        self.preflight_enabled = bool(preflight_enabled)
        self.start_online_stream_calls = 0
        self.start_stream_calibration_sequence_calls = 0
        self.start_droplet_calibration_sequence_calls = 0
        self.start_droplet_calibration_sequence_modes = []
        self.start_nozzle_calls = 0
        self.stop_calibration_calls = 0
        self.apply_print_profile_calls = []
        self.set_print_pulse_width_calls = []
        self.start_pressure_values = []
        self.tail_start_override_calls = []

    def start_read_camera(self):
        return None

    def capture_droplet_image(self, throughput_mode=False):
        return None

    def start_nozzle_calibration(self):
        self.start_nozzle_calls += 1

    def start_online_stream_calibration(self):
        self.start_online_stream_calls += 1

    def start_stream_calibration_sequence(self):
        self.start_stream_calibration_sequence_calls += 1
        if self.manager is not None:
            self.manager.sequence_state["status"] = "pending_gripper_refresh"
            self.manager.streamCalibrationSequenceStateChanged.emit(
                dict(self.manager.sequence_state)
            )

    def begin_stream_calibration_sequence_gripper_preamble(self):
        if self.manager is not None:
            self.manager.sequence_state["status"] = "running"
            self.manager.streamCalibrationSequenceStateChanged.emit(
                dict(self.manager.sequence_state)
            )
        return True, ""

    def start_droplet_calibration_sequence(self, *, pressure_scan_mode="band"):
        self.start_droplet_calibration_sequence_calls += 1
        self.start_droplet_calibration_sequence_modes.append(str(pressure_scan_mode))
        if self.manager is not None:
            self.manager.droplet_sequence_state["status"] = "pending_gripper_refresh"
            self.manager.droplet_sequence_state["pressure_scan_mode"] = str(pressure_scan_mode)
            self.manager.dropletCalibrationSequenceStateChanged.emit(
                dict(self.manager.droplet_sequence_state)
            )

    def begin_droplet_calibration_sequence_gripper_preamble(self):
        if self.manager is not None:
            self.manager.droplet_sequence_state["status"] = "running"
            self.manager.dropletCalibrationSequenceStateChanged.emit(
                dict(self.manager.droplet_sequence_state)
            )
        return True, ""

    def stop_calibration(self):
        self.stop_calibration_calls += 1

    def get_calibration_mode_preflight(self, requested_mode):
        if not self.preflight_enabled:
            return {
                "ok": True,
                "code": "ok",
                "requested_mode": str(requested_mode or "droplet"),
                "head_mode": str(requested_mode or "droplet"),
                "current_print_pulse_width_us": None,
                "expected_print_pulse_width_us": None,
                "matching_profiles": [],
                "message": "",
            }
        requested_mode = str(requested_mode or "droplet").strip().lower()
        expected = 2500 if requested_mode == "stream" else 1300
        current = self.model.machine_model.get_print_pulse_width()
        printer_head = self.model.rack_model.get_gripper_printer_head()
        matching_profiles = [
            dict(profile)
            for profile in list(getattr(self.model, "print_profiles", []) or [])
            if str(profile.get("mode") or "").strip().lower() == requested_mode
            and int(profile.get("print_pulse_width") or 0) == expected
        ]
        if printer_head is None:
            return {
                "ok": False,
                "code": "no_printer_head",
                "requested_mode": requested_mode,
                "head_mode": None,
                "current_print_pulse_width_us": current,
                "expected_print_pulse_width_us": expected,
                "matching_profiles": matching_profiles,
                "message": "No printer head is loaded.",
            }
        head_mode = str(printer_head.get_printing_mode()).strip().lower()
        if head_mode != requested_mode:
            return {
                "ok": False,
                "code": "head_mode_mismatch",
                "requested_mode": requested_mode,
                "head_mode": head_mode,
                "current_print_pulse_width_us": current,
                "expected_print_pulse_width_us": expected,
                "matching_profiles": matching_profiles,
                "message": "Head mode does not match.",
            }
        if current != expected:
            return {
                "ok": False,
                "code": "pulse_width_mismatch",
                "requested_mode": requested_mode,
                "head_mode": head_mode,
                "current_print_pulse_width_us": current,
                "expected_print_pulse_width_us": expected,
                "matching_profiles": matching_profiles,
                "message": "Pulse width does not match.",
            }
        return {
            "ok": True,
            "code": "ok",
            "requested_mode": requested_mode,
            "head_mode": head_mode,
            "current_print_pulse_width_us": current,
            "expected_print_pulse_width_us": expected,
            "matching_profiles": matching_profiles,
            "message": "",
        }

    def apply_print_profile(self, profile, callback=None):
        profile = dict(profile)
        self.apply_print_profile_calls.append(profile)
        self.model.machine_model.print_pulse_width = int(profile["print_pulse_width"])
        self.model.machine_model.print_pressure = float(profile["print_pressure"])
        if callback is not None:
            callback()
        return True

    def set_start_pressure(self, pressure):
        pressure = float(pressure)
        self.start_pressure_values.append(pressure)
        if self.manager is not None:
            self.manager.set_start_pressure(pressure)

    def set_print_pulse_width(self, pulse_width, *, manual=False, handler=None):
        self.set_print_pulse_width_calls.append(
            {"pulse_width": int(pulse_width), "manual": bool(manual)}
        )
        self.model.machine_model.print_pulse_width = int(pulse_width)
        if handler is not None:
            handler()
        return True

    def apply_online_stream_tail_start_override(self, tail_start_delay_from_emergence_us):
        tail_start_us = int(tail_start_delay_from_emergence_us)
        self.tail_start_override_calls.append(tail_start_us)
        return {
            "measurements": [],
            "result": {
                "tail_phase": {
                    "status": "captured",
                    "tail_start_delay_from_emergence_us": tail_start_us,
                    "tail_start_selection_method": "manual_override",
                },
                "predicted_stream_duration_us": tail_start_us,
                "predicted_volume_nl": 0.01 * float(tail_start_us),
                "learned_tail_start_offset_us": tail_start_us,
            },
        }


def _build_dialog(
    monkeypatch,
    qapp,
    *,
    printing_mode=None,
    print_pulse_width=1400,
    print_pressure=0.80,
    preflight_enabled=False,
    print_profiles=None,
    droplet_camera_model=None,
    **dialog_kwargs,
):
    monkeypatch.setattr(DropletImagingDialog, "_quick_controls_expanded_default", False, raising=False)
    for method_name in (
        "setup_shortcuts",
        "start_droplet_camera",
        "set_exposure_time",
        "set_flash_delay",
        "set_flash_duration",
        "set_imaging_droplets",
        "set_start_pressure",
        "set_num_pressure_tests",
        "populate_summary_table",
        "refresh_calibration_memory_recommendation",
    ):
        monkeypatch.setattr(DropletImagingDialog, method_name, lambda self, *args, **kwargs: None)

    manager = _CalibrationManagerStub()
    controller = _ControllerStub(manager, preflight_enabled=preflight_enabled)
    printer_head = (
        SimpleNamespace(get_printing_mode=lambda mode=printing_mode: mode)
        if printing_mode is not None
        else None
    )
    machine_model = _MachineModelStub(
        print_pulse_width=print_pulse_width,
        print_pressure=print_pressure,
    )
    model = SimpleNamespace(
        droplet_camera_model=(
            droplet_camera_model
            if droplet_camera_model is not None
            else _DropletCameraModelStub()
        ),
        calibration_manager=manager,
        machine_model=machine_model,
        rack_model=SimpleNamespace(get_gripper_printer_head=lambda: printer_head),
        print_profiles=list(print_profiles if print_profiles is not None else _PRINT_PROFILES),
    )
    controller.model = model
    dialog = DropletImagingDialog(SimpleNamespace(color_dict={}, model=model), model, controller, **dialog_kwargs)
    dialog.activate_session(
        mode="optics" if dialog_kwargs.get("service_mode") else "calibration"
    )
    qapp.processEvents()
    return dialog, manager, controller


class _DropletImageSignalEmitter(QtCore.QObject):
    image_updated = QtCore.Signal()


def _authoritative_capture_ui_state(controller):
    return {
        "pending_active": bool(getattr(controller, "pending_capture_active", False)),
        "pending_request_id": getattr(controller, "pending_capture_request_id", None),
        "dirty_shutdown": False,
        "last_result_dirty_shutdown": False,
    }


def _build_signal_ordering_dialog(monkeypatch, qapp):
    emitter = _DropletImageSignalEmitter()
    camera_model = _DropletCameraModelStub(
        droplet_image_updated=emitter.image_updated,
    )
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        service_mode=True,
        initial_tab="optics",
        droplet_camera_model=camera_model,
    )
    controller.pending_capture_active = False
    controller.pending_capture_request_id = None
    controller.get_droplet_capture_ui_state = lambda: _authoritative_capture_ui_state(controller)
    dialog._optics_session_active = True
    dialog._refresh_optics_controls()
    return dialog, manager, controller, emitter


def test_queued_capture_completion_refreshes_optics_after_controller_clears(monkeypatch, qapp):
    dialog, _manager, controller, emitter = _build_signal_ordering_dialog(monkeypatch, qapp)
    controller.pending_capture_active = True
    controller.pending_capture_request_id = "old-request"
    dialog._set_capture_request_pending(True)

    emitter.image_updated.emit()

    assert dialog.optics_capture_frame_button.isEnabled() is False
    assert dialog.optics_reject_last_button.isEnabled() is False
    assert dialog.optics_analyze_button.isEnabled() is False

    controller.pending_capture_active = False
    controller.pending_capture_request_id = None
    qapp.processEvents()

    assert dialog._capture_request_pending is False
    assert dialog.optics_capture_frame_button.isEnabled() is True
    assert dialog.optics_reject_last_button.isEnabled() is True
    assert dialog.optics_analyze_button.isEnabled() is True

    dialog.deleteLater()


def test_queued_old_completion_does_not_unlock_a_new_pending_capture(monkeypatch, qapp):
    dialog, _manager, controller, emitter = _build_signal_ordering_dialog(monkeypatch, qapp)
    controller.pending_capture_active = True
    controller.pending_capture_request_id = "old-request"
    dialog._set_capture_request_pending(True)

    emitter.image_updated.emit()
    controller.pending_capture_request_id = "new-request"
    qapp.processEvents()

    assert dialog._capture_request_pending is True
    assert dialog.optics_capture_frame_button.isEnabled() is False
    assert dialog.optics_reject_last_button.isEnabled() is False
    assert dialog.optics_analyze_button.isEnabled() is False
    assert dialog.flash_button.isEnabled() is False

    dialog.deleteLater()


def test_queued_capture_completion_preserves_active_calibration_lock(monkeypatch, qapp):
    dialog, manager, controller, emitter = _build_signal_ordering_dialog(monkeypatch, qapp)
    controller.pending_capture_active = True
    controller.pending_capture_request_id = "calibration-request"
    dialog._set_capture_request_pending(True)
    manager.activeCalibration = object()
    dialog._refresh_manual_control_lock_state()

    emitter.image_updated.emit()
    controller.pending_capture_active = False
    controller.pending_capture_request_id = None
    qapp.processEvents()

    assert dialog._capture_request_pending is False
    assert dialog.flash_button.isEnabled() is False
    assert dialog.flash_delay_spinbox.isEnabled() is False

    dialog.deleteLater()


def test_droplet_imaging_dialog_defaults_to_droplet_tab_without_stream_head(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    assert dialog.calibration_tabs.currentWidget() is dialog.droplet_tab

    dialog.deleteLater()


def test_droplet_imaging_dialog_defaults_to_stream_tab_for_stream_head(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp, printing_mode="stream")

    assert dialog.calibration_tabs.currentWidget() is dialog.stream_tab

    dialog.deleteLater()


def test_droplet_imaging_dialog_opens_optics_tab_in_service_mode(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(
        monkeypatch,
        qapp,
        service_mode=True,
        initial_tab="optics",
    )

    assert dialog.calibration_tabs.currentWidget() is dialog.optics_tab

    dialog.deleteLater()


def test_online_stream_button_is_created_and_reset_label_is_stable(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    assert dialog.calibrate_online_stream_button.text() == "Calibrate Stream Volume"

    dialog.calibrate_online_stream_button.setText("Stop Calibration")
    dialog.reset_calibration_buttons()

    assert dialog.calibrate_online_stream_button.text() == "Calibrate Stream Volume"

    dialog.deleteLater()


def test_stream_calibrate_all_button_is_created_and_reset_label_is_stable(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.calibrate_all_stream_button.setText("Stop Calibration")
    dialog.reset_calibration_buttons()

    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.deleteLater()


def test_online_stream_toggle_starts_and_stops_via_controller(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.calibrate_online_stream_button.click()
    qapp.processEvents()

    assert controller.start_online_stream_calls == 1
    assert dialog.calibrate_online_stream_button.text() == "Stop Calibration"

    manager.activeCalibration = object()
    dialog.calibrate_online_stream_button.click()
    qapp.processEvents()

    assert controller.stop_calibration_calls == 1
    assert dialog.calibrate_online_stream_button.text() == "Calibrate Stream Volume"

    dialog.deleteLater()


def _click_preflight(qapp, start_button, choice, *, profile_name=None):
    results = []

    def respond():
        dialog = qapp.activeModalWidget()
        try:
            assert isinstance(dialog, CalibrationModePreflightDialog)
            if profile_name is not None:
                dialog.findChild(QtWidgets.QComboBox).setCurrentText(profile_name)
            buttons = {button.text(): button for button in dialog.findChildren(QtWidgets.QPushButton)}
            buttons[choice].click()
            assert not dialog.isVisible()
            results.append(dialog.result())
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()

    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(respond)
    timer.start(0)
    try:
        start_button.click()
    finally:
        timer.stop()
    expected = QtWidgets.QDialog.Rejected if choice == "Cancel" else QtWidgets.QDialog.Accepted
    assert results == [expected]


def test_stream_preflight_ok_starts_without_dialog(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=2500,
        preflight_enabled=True,
    )
    dialog_calls = []
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: dialog_calls.append(dict(preflight))
        or (CalibrationModePreflightDialog.ACTION_CANCEL, None),
    )

    dialog.calibrate_online_stream_button.click()
    qapp.processEvents()

    assert dialog_calls == []
    assert controller.start_online_stream_calls == 1
    assert dialog.calibrate_online_stream_button.text() == "Stop Calibration"

    dialog.deleteLater()


def test_head_mode_mismatch_dialog_offers_requested_mode_profile(qapp):
    preflight = {
        "ok": False,
        "code": "head_mode_mismatch",
        "requested_mode": "stream",
        "head_mode": "droplet",
        "current_print_pulse_width_us": 1300,
        "expected_print_pulse_width_us": 2500,
        "matching_profiles": [_PRINT_PROFILES[1]],
        "message": "Head mode does not match.",
    }
    dialog = CalibrationModePreflightDialog(preflight=preflight)

    assert dialog._profile_combo is not None
    assert dialog._profile_combo.count() == 1
    assert dialog._profile_combo.currentData() == _PRINT_PROFILES[1]
    button_texts = {
        button.text() for button in dialog.findChildren(QtWidgets.QPushButton)
    }
    assert (
        "Apply Selected Stream Profile and Calibrate in Stream Mode"
        in button_texts
    )
    assert "Switch to Droplet Tab" in button_texts
    assert "Continue with Current Settings" in button_texts
    assert "Cancel" in button_texts

    dialog.deleteLater()


def test_head_mode_mismatch_without_profiles_keeps_non_profile_choices(qapp):
    dialog = CalibrationModePreflightDialog(
        preflight={
            "ok": False,
            "code": "head_mode_mismatch",
            "requested_mode": "stream",
            "head_mode": "droplet",
            "current_print_pulse_width_us": 1300,
            "expected_print_pulse_width_us": 2500,
            "matching_profiles": [],
            "message": "Head mode does not match.",
        }
    )

    assert dialog._profile_combo is None
    button_texts = {
        button.text() for button in dialog.findChildren(QtWidgets.QPushButton)
    }
    assert not any(text.startswith("Apply Selected") for text in button_texts)
    assert button_texts == {
        "Switch to Droplet Tab",
        "Continue with Current Settings",
        "Cancel",
    }

    dialog.deleteLater()


def test_stream_preflight_applies_matching_profile_then_starts(monkeypatch, qapp):
    alternate = {**_PRINT_PROFILES[1], "id": "alternate", "name": "Alternate", "print_pressure": 0.9}
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
        print_profiles=[_PRINT_PROFILES[1], alternate],
    )

    _click_preflight(
        qapp,
        dialog.calibrate_online_stream_button,
        "Apply Selected Profile and Continue",
        profile_name=alternate["name"],
    )
    qapp.processEvents()
    qapp.processEvents()

    assert controller.apply_print_profile_calls == [alternate]
    assert dialog.model.machine_model.print_pressure == alternate["print_pressure"]
    assert dialog.model.machine_model.get_print_pulse_width() == 2500
    assert controller.start_online_stream_calls == 1
    assert dialog.calibrate_online_stream_button.text() == "Stop Calibration"

    dialog.deleteLater()


def test_droplet_head_can_apply_stream_profile_and_start_after_confirmation(
    monkeypatch,
    qapp,
):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    dialog.calibration_tabs.setCurrentWidget(dialog.stream_tab)
    pending = {}
    errors = []

    def apply_profile_later(profile, callback=None):
        controller.apply_print_profile_calls.append(dict(profile))
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    _click_preflight(
        qapp,
        dialog.calibrate_all_stream_button,
        "Apply Selected Stream Profile and Calibrate in Stream Mode",
    )
    qapp.processEvents()
    assert dialog.calibrate_all_stream_button.text() == "Applying..."
    assert controller.start_stream_calibration_sequence_calls == 0

    pending["callback"]()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog.calibration_mode_confirmation_timer.isActive() is True
    assert controller.start_pressure_values == [0.80]

    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0
    assert manager.mode_override_audit_calls == []

    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert errors == []
    assert controller.apply_print_profile_calls == [_PRINT_PROFILES[1]]
    assert controller.start_stream_calibration_sequence_calls == 1
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert manager.mode_override_audit_calls == [
        {
            "declared_head_mode": "droplet",
            "requested_mode": "stream",
            "profile_id": "water_stream",
            "profile_name": "Water - stream",
            "confirmed_print_pulse_width_us": 2500,
        }
    ]
    assert len(manager.calibrationStageChanged.calls) == 1
    warning = manager.calibrationStageChanged.calls[0][0][0]
    assert "Stream calibration" in warning
    assert "head declared Droplet" in warning
    assert "Water - stream" in warning
    assert "2500 us" in warning

    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 1
    assert len(manager.mode_override_audit_calls) == 1
    assert len(manager.calibrationStageChanged.calls) == 1

    dialog.deleteLater()


def test_stream_head_can_apply_droplet_profile_and_start(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=2500,
        preflight_enabled=True,
    )
    dialog.calibration_tabs.setCurrentWidget(dialog.droplet_tab)
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    dialog.calibrate_all_button.click()
    qapp.processEvents()
    qapp.processEvents()

    assert controller.apply_print_profile_calls == [_PRINT_PROFILES[0]]
    assert dialog.model.machine_model.get_print_pulse_width() == 1300
    assert controller.start_droplet_calibration_sequence_calls == 1
    assert manager.mode_override_audit_calls == [
        {
            "declared_head_mode": "stream",
            "requested_mode": "droplet",
            "profile_id": "water_droplet",
            "profile_name": "Water - droplet",
            "confirmed_print_pulse_width_us": 1300,
        }
    ]

    dialog.deleteLater()


def test_head_mode_mismatch_rejects_profile_not_in_preflight(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    errors = []
    incompatible_profile = {**_PRINT_PROFILES[1], "name": "Modified profile"}
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            incompatible_profile,
        ),
    )
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    dialog.calibrate_all_stream_button.click()
    qapp.processEvents()

    assert controller.apply_print_profile_calls == []
    assert controller.start_stream_calibration_sequence_calls == 0
    assert manager.mode_override_audit_calls == []
    assert errors and "no longer compatible" in errors[0]["message"]

    dialog.deleteLater()


def test_head_mode_change_to_requested_mode_needs_no_override_audit(
    monkeypatch,
    qapp,
):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    def apply_profile_later(_profile, callback=None):
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)

    dialog.calibrate_all_stream_button.click()
    pending["callback"]()
    qapp.processEvents()
    assert dialog.calibration_mode_confirmation_timer.isActive() is True

    loaded_head = dialog.model.rack_model.get_gripper_printer_head()
    loaded_head.get_printing_mode = lambda: "stream"
    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 1
    assert manager.mode_override_audit_calls == []
    assert manager.calibrationStageChanged.calls == []

    dialog.deleteLater()


def test_printer_head_swap_during_cross_mode_confirmation_fails_closed(
    monkeypatch,
    qapp,
):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    errors = []
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    def apply_profile_later(_profile, callback=None):
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    dialog.calibrate_all_stream_button.click()
    pending["callback"]()
    qapp.processEvents()
    replacement_head = SimpleNamespace(get_printing_mode=lambda: "droplet")
    dialog.model.rack_model.get_gripper_printer_head = lambda: replacement_head
    assert (
        dialog.model.rack_model.get_gripper_printer_head()
        is not dialog._pending_calibration_mode_confirmation["authorized_head"]
    )
    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog._pending_calibration_mode_confirmation is None
    assert manager.mode_override_audit_calls == []
    assert errors and errors[0]["code"] == "printer_head_changed"

    dialog.deleteLater()


def test_head_removed_during_cross_mode_confirmation_fails_closed(
    monkeypatch,
    qapp,
):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    errors = []
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    def apply_profile_later(_profile, callback=None):
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    dialog.calibrate_all_stream_button.click()
    pending["callback"]()
    qapp.processEvents()
    dialog.model.rack_model.get_gripper_printer_head = lambda: None
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert manager.mode_override_audit_calls == []
    assert errors and errors[0]["code"] == "no_printer_head"

    dialog.deleteLater()


def test_stream_calibrate_all_waits_for_reported_profile_pulse_width(
    monkeypatch,
    qapp,
):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    errors = []

    def choose_profile(self, preflight):
        return (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        )

    def apply_profile_later(profile, callback=None):
        controller.apply_print_profile_calls.append(dict(profile))
        pending["callback"] = callback
        return True

    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        choose_profile,
    )
    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    dialog.calibrate_all_stream_button.click()
    qapp.processEvents()
    assert dialog.calibrate_all_stream_button.text() == "Applying..."
    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog.calibration_mode_confirmation_timer.isActive() is False

    pending["callback"]()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0
    assert errors == []
    assert dialog.calibration_mode_confirmation_timer.isActive() is True

    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0
    assert errors == []

    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 1
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert dialog.calibrate_all_stream_button.text() == "Stop Calibration"
    assert errors == []

    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 1

    dialog.deleteLater()


def test_stream_profile_confirmation_times_out_fail_closed(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    errors = []
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    def apply_profile_later(profile, callback=None):
        controller.apply_print_profile_calls.append(dict(profile))
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)
    monkeypatch.setattr(
        dialog,
        "_show_calibration_mode_preflight_error",
        lambda preflight: errors.append(dict(preflight)),
    )

    dialog.calibrate_all_stream_button.click()
    pending["callback"]()
    qapp.processEvents()
    dialog._on_calibration_mode_confirmation_timeout()

    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"
    assert len(errors) == 1
    assert "Expected 2500 us" in errors[0]["message"]
    assert "last reported 1300 us" in errors[0]["message"]

    dialog.deleteLater()


def test_stream_pulse_width_only_waits_for_reported_value(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
        print_profiles=[],
    )
    pending = {}

    def set_pulse_width_later(pulse_width, *, manual=False, handler=None):
        controller.set_print_pulse_width_calls.append(
            {"pulse_width": int(pulse_width), "manual": bool(manual)}
        )
        pending["callback"] = handler
        return True

    monkeypatch.setattr(controller, "set_print_pulse_width", set_pulse_width_later)

    _click_preflight(qapp, dialog.calibrate_all_stream_button, "Set Pulse Width Only and Continue")
    pending["callback"]()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog.calibration_mode_confirmation_timer.isActive() is True

    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()

    assert controller.set_print_pulse_width_calls == [
        {"pulse_width": 2500, "manual": True}
    ]
    assert controller.start_stream_calibration_sequence_calls == 1
    assert dialog._pending_calibration_mode_confirmation is None

    dialog.deleteLater()


def test_rejected_profile_correction_clears_confirmation_state(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )
    def reject_after_callback(_profile, callback=None):
        if callback is not None:
            callback()
        return False

    monkeypatch.setattr(controller, "apply_print_profile", reject_after_callback)

    dialog.calibrate_all_stream_button.click()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 0
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.deleteLater()


def test_disconnection_cancels_profile_confirmation_and_ignores_late_status(
    monkeypatch,
    qapp,
):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    pending = {}
    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        lambda self, preflight: (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        ),
    )

    def apply_profile_later(_profile, callback=None):
        pending["callback"] = callback
        return True

    monkeypatch.setattr(controller, "apply_print_profile", apply_profile_later)

    dialog.calibrate_all_stream_button.click()
    pending["callback"]()
    qapp.processEvents()
    assert dialog.calibration_mode_confirmation_timer.isActive() is True

    dialog.model.machine_model.machine_connected = False
    dialog.model.machine_model.machine_state_updated.emit(False)
    qapp.processEvents()

    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibration_mode_confirmation_timer.isActive() is False
    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.model.machine_model.print_pulse_width = 2500
    dialog.model.machine_model.printing_parameters_updated.emit()
    qapp.processEvents()
    assert controller.start_stream_calibration_sequence_calls == 0

    dialog.deleteLater()


def test_droplet_preflight_profile_apply_updates_pressure_scan_start(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="droplet",
        print_pulse_width=2500,
        print_pressure=0.80,
        preflight_enabled=True,
    )

    def choose_profile(self, preflight):
        return (
            CalibrationModePreflightDialog.ACTION_APPLY_PROFILE,
            preflight["matching_profiles"][0],
        )

    monkeypatch.setattr(
        DropletImagingDialog,
        "_run_calibration_mode_preflight_dialog",
        choose_profile,
    )

    dialog.calibrate_all_button.click()
    qapp.processEvents()
    qapp.processEvents()

    assert controller.apply_print_profile_calls == [_PRINT_PROFILES[0]]
    assert dialog.model.machine_model.get_print_pulse_width() == 1300
    assert abs(dialog.start_pressure_spin.value() - 0.60) < 1e-9
    assert controller.start_pressure_values == [0.60]
    assert abs(manager.get_start_pressure() - 0.60) < 1e-9
    assert controller.start_droplet_calibration_sequence_calls == 1
    assert controller.start_droplet_calibration_sequence_modes == ["band"]

    dialog.deleteLater()


def test_stream_preflight_cancel_keeps_settings_and_does_not_start(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )

    _click_preflight(qapp, dialog.calibrate_online_stream_button, "Cancel")
    qapp.processEvents()

    assert controller.start_online_stream_calls == 0
    assert controller.apply_print_profile_calls == []
    assert controller.set_print_pulse_width_calls == []
    assert dialog.model.machine_model.get_print_pulse_width() == 1300
    assert dialog._pending_calibration_mode_confirmation is None
    assert dialog.calibrate_online_stream_button.text() == "Calibrate Stream Volume"
    dialog.deleteLater()


def test_stream_preflight_review_settings_does_not_start(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )

    _click_preflight(qapp, dialog.calibrate_online_stream_button, "Review Settings")
    qapp.processEvents()

    assert controller.start_online_stream_calls == 0
    assert controller.apply_print_profile_calls == []
    assert dialog.acquisition_controls_toggle.isChecked() is False
    assert dialog.printing_controls_toggle.isChecked() is True
    assert dialog.calibrate_online_stream_button.text() == "Calibrate Stream Volume"

    dialog.deleteLater()


def test_stream_preflight_continue_anyway_starts_without_profile(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )

    _click_preflight(qapp, dialog.calibrate_online_stream_button, "Continue Anyway")
    qapp.processEvents()

    assert controller.apply_print_profile_calls == []
    assert controller.start_online_stream_calls == 1
    assert manager.calibrationStageChanged.calls
    assert "Continuing calibration despite" in manager.calibrationStageChanged.calls[0][0][0]

    dialog.deleteLater()


def test_droplet_preflight_head_mismatch_switches_to_stream_tab(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(
        monkeypatch,
        qapp,
        printing_mode="stream",
        print_pulse_width=1300,
        preflight_enabled=True,
    )
    dialog.calibration_tabs.setCurrentWidget(dialog.droplet_tab)

    _click_preflight(qapp, dialog.calibrate_all_button, "Switch to Stream Tab")
    qapp.processEvents()

    assert controller.start_droplet_calibration_sequence_calls == 0
    assert dialog.calibration_tabs.currentWidget() is dialog.stream_tab
    assert dialog.calibrate_all_button.text() == "Calibrate All"

    dialog.deleteLater()


def test_stream_calibrate_all_toggle_starts_and_stops_via_controller(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.calibrate_all_stream_button.click()
    qapp.processEvents()

    assert controller.start_stream_calibration_sequence_calls == 1
    assert dialog.calibrate_all_stream_button.text() == "Stop Calibration"

    manager.sequence_state["status"] = "running"
    dialog.calibrate_all_stream_button.click()
    qapp.processEvents()

    assert controller.stop_calibration_calls == 1
    assert dialog.calibrate_all_stream_button.text() == "Stop Calibration"

    manager.sequence_state["status"] = "idle"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.deleteLater()


def test_droplet_calibrate_all_toggle_starts_and_stops_via_controller(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.calibrate_all_button.click()
    qapp.processEvents()

    assert controller.start_droplet_calibration_sequence_calls == 1
    assert controller.start_droplet_calibration_sequence_modes == ["band"]
    assert dialog.calibrate_all_button.text() == "Stop Calibration"
    assert dialog.calibrate_all_pressure_mode_combo.isEnabled() is False

    manager.droplet_sequence_state["status"] = "running"
    dialog.calibrate_all_button.click()
    qapp.processEvents()

    assert controller.stop_calibration_calls == 1
    assert controller.start_droplet_calibration_sequence_calls == 1
    assert dialog.calibrate_all_button.text() == "Stop Calibration"

    manager.droplet_sequence_state["status"] = "idle"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibrate_all_button.text() == "Calibrate All"
    assert dialog.calibrate_all_pressure_mode_combo.isEnabled() is True

    dialog.deleteLater()


def test_droplet_calibrate_all_single_pressure_mode_passes_to_controller(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.calibrate_all_pressure_mode_combo.setCurrentIndex(
        dialog.calibrate_all_pressure_mode_combo.findData("single_candidate")
    )
    dialog.calibrate_all_button.click()
    qapp.processEvents()

    assert controller.start_droplet_calibration_sequence_calls == 1
    assert controller.start_droplet_calibration_sequence_modes == ["single_candidate"]

    dialog.deleteLater()


def test_individual_calibration_expanders_do_not_dispatch_actions(monkeypatch, qapp):
    dialog, _manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.droplet_individual_steps_toggle.click()
    dialog.droplet_individual_steps_toggle.click()
    dialog.calibration_tabs.setCurrentWidget(dialog.stream_tab)
    dialog.stream_individual_steps_toggle.click()
    dialog.stream_individual_steps_toggle.click()
    qapp.processEvents()

    assert controller.start_nozzle_calls == 0
    assert controller.start_online_stream_calls == 0
    assert controller.start_droplet_calibration_sequence_calls == 0
    assert controller.start_stream_calibration_sequence_calls == 0
    assert controller.stop_calibration_calls == 0

    dialog.deleteLater()


def test_shared_nozzle_buttons_mirror_start_and_stop_text(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)

    dialog.calibration_tabs.setCurrentWidget(dialog.stream_tab)
    dialog.stream_individual_steps_toggle.click()
    dialog.calibrate_nozzle_stream_button.click()
    qapp.processEvents()

    assert controller.start_nozzle_calls == 1
    assert dialog.calibrate_nozzle_button.text() == "Stop Calibration"
    assert dialog.calibrate_nozzle_stream_button.text() == "Stop Calibration"

    manager.activeCalibration = object()
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.stream_individual_steps_content.isHidden() is False
    assert dialog.stream_individual_steps_toggle.isEnabled() is False
    assert dialog.calibrate_nozzle_stream_button.isEnabled() is True

    dialog.calibrate_nozzle_stream_button.click()
    qapp.processEvents()

    assert controller.stop_calibration_calls == 1
    assert dialog.calibrate_nozzle_button.text() == "Calibrate Nozzle Position"
    assert dialog.calibrate_nozzle_stream_button.text() == "Calibrate Nozzle Position"

    dialog.deleteLater()


def test_online_stream_readiness_controls_enabled_state_and_tooltip(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": False,
                "missing": ["Emergence time", "Active printer head"],
            }
        }
    )

    assert dialog.calibrate_online_stream_button.isEnabled() is False
    assert "Emergence time" in dialog.calibrate_online_stream_button.toolTip()
    assert "Active printer head" in dialog.calibrate_online_stream_button.toolTip()

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": True,
                "missing": [],
            }
        }
    )

    assert dialog.calibrate_online_stream_button.isEnabled() is True
    assert dialog.calibrate_online_stream_button.toolTip() == ""

    dialog.deleteLater()


def test_stream_calibrate_all_ignores_emergence_only_readiness_blockers(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": False,
                "missing": [
                    "Emergence time",
                    "Emergence-derived nozzle center (image coords)",
                ],
            }
        }
    )
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.isEnabled() is True
    assert dialog.calibrate_all_stream_button.toolTip() == ""

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": False,
                "missing": [
                    "Emergence time",
                    "Active printer head",
                ],
            }
        }
    )
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.isEnabled() is False
    assert "Active printer head" in dialog.calibrate_all_stream_button.toolTip()

    dialog.deleteLater()


def test_online_stream_flash_fault_overrides_ready_and_recovers_without_new_readiness(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    cam = dialog.model.droplet_camera_model

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": True,
                "missing": [],
            }
        }
    )
    assert dialog.calibrate_online_stream_button.isEnabled() is True

    cam.flash_fault_latched = True
    cam.flash_fault_reason = "line_stuck_high"
    dialog.update_flash_info()
    qapp.processEvents()

    assert dialog.calibrate_online_stream_button.isEnabled() is False
    assert "flash safety fault" in dialog.calibrate_online_stream_button.toolTip().lower()
    assert dialog.calibrate_all_stream_button.isEnabled() is False
    assert "flash safety fault" in dialog.calibrate_all_stream_button.toolTip().lower()

    cam.flash_fault_latched = False
    cam.flash_fault_reason = ""
    dialog.update_flash_info()
    qapp.processEvents()

    assert manager.activeCalibration is None
    assert dialog.calibrate_online_stream_button.isEnabled() is True
    assert dialog.calibrate_online_stream_button.toolTip() == ""
    assert dialog.calibrate_all_stream_button.isEnabled() is True
    assert dialog.calibrate_all_stream_button.toolTip() == ""

    dialog.deleteLater()


def test_online_stream_stream_capture_lockout_overrides_ready_state(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": True,
                "missing": [],
            }
        }
    )
    manager.state["status"] = "running"
    dialog._sync_stream_capture_panel_state()
    qapp.processEvents()

    assert dialog.calibrate_online_stream_button.isEnabled() is False
    assert "stream gravimetric capture" in dialog.calibrate_online_stream_button.toolTip().lower()
    assert dialog.calibrate_all_stream_button.isEnabled() is False
    assert "stream gravimetric capture" in dialog.calibrate_all_stream_button.toolTip().lower()

    dialog.deleteLater()


def test_tabs_lock_during_active_calibration_and_unlock_when_idle(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.calibration_tabs.setCurrentIndex(1)
    dialog.stream_individual_steps_toggle.click()
    qapp.processEvents()

    manager.activeCalibration = object()
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is False
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is False
    assert dialog.flash_delay_spinbox.isEnabled() is False
    assert dialog.print_pulse_width_spinbox.isEnabled() is False
    assert dialog.flash_button.isEnabled() is False
    assert dialog.stream_individual_steps_toggle.isEnabled() is False
    assert dialog.stream_individual_steps_content.isHidden() is False
    assert dialog.droplet_individual_steps_toggle.isEnabled() is False
    assert dialog.droplet_individual_steps_content.isHidden() is True

    manager.activeCalibration = None
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is True
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is True
    assert dialog.flash_delay_spinbox.isEnabled() is True
    assert dialog.print_pulse_width_spinbox.isEnabled() is True
    assert dialog.flash_button.isEnabled() is True
    assert dialog.stream_individual_steps_toggle.isEnabled() is True
    assert dialog.stream_individual_steps_content.isHidden() is False
    assert dialog.droplet_individual_steps_toggle.isEnabled() is True

    dialog.deleteLater()


def test_tabs_lock_during_pulsewidth_sweep_and_unlock_afterwards(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.calibration_tabs.setCurrentIndex(2)
    qapp.processEvents()

    monkeypatch.setattr(manager, "is_pulsewidth_sweep_active", lambda: True)
    dialog._refresh_calibration_tab_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is False
    assert dialog.calibration_tabs.isTabEnabled(1) is False
    assert dialog.calibration_tabs.isTabEnabled(2) is True

    monkeypatch.setattr(manager, "is_pulsewidth_sweep_active", lambda: False)
    dialog._refresh_calibration_tab_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is True
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is True

    dialog.deleteLater()


def test_tabs_lock_during_stream_calibration_sequence_and_unlock_when_idle(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.calibration_tabs.setCurrentIndex(1)
    qapp.processEvents()

    manager.sequence_state["status"] = "refreshing_gripper"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is False
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is False

    manager.sequence_state["status"] = "idle"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is True
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is True

    dialog.deleteLater()


def test_tabs_lock_during_droplet_calibration_sequence_and_unlock_when_idle(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    dialog.calibration_tabs.setCurrentIndex(0)
    qapp.processEvents()

    manager.droplet_sequence_state["status"] = "refreshing_gripper"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is True
    assert dialog.calibration_tabs.isTabEnabled(1) is False
    assert dialog.calibration_tabs.isTabEnabled(2) is False

    manager.droplet_sequence_state["status"] = "idle"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.calibration_tabs.isTabEnabled(0) is True
    assert dialog.calibration_tabs.isTabEnabled(1) is True
    assert dialog.calibration_tabs.isTabEnabled(2) is True

    dialog.deleteLater()


def test_online_stream_running_process_keeps_stop_button_enabled_when_readiness_regresses(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")
    dialog.calibrate_online_stream_button.setText("Stop Calibration")

    dialog.on_readiness_changed(
        {
            "online_stream_calibration": {
                "ready": False,
                "missing": ["Emergence time"],
            }
        }
    )
    qapp.processEvents()

    assert dialog.calibrate_online_stream_button.isEnabled() is True
    assert dialog.calibrate_online_stream_button.text() == "Stop Calibration"

    dialog.deleteLater()


def test_online_stream_debug_widgets_are_created_in_analysis_and_info_panels(monkeypatch, qapp):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    assert dialog.online_stream_plot_container.objectName() == "online_stream_plot_container"
    assert dialog.online_stream_flow_chart_view.objectName() == "online_stream_flow_chart_view"
    assert dialog.online_stream_tail_chart_view.objectName() == "online_stream_tail_chart_view"
    assert dialog.online_stream_plot_container.isHidden() is True
    assert dialog.machine_position_group.objectName() == "machine_position_group"
    assert dialog.machine_position_group.parentWidget() is dialog.machine_position_section_content

    dialog.deleteLater()


def test_online_stream_debug_layout_uses_empty_space_and_restores_image(
    monkeypatch,
    qapp,
):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    dialog.resize(1600, 1000)
    dialog.show()
    for _ in range(3):
        qapp.processEvents()

    layout = dialog.analysis_layout
    bottom_spacer = layout.itemAt(
        dialog._analysis_bottom_spacer_index
    ).spacerItem()
    initial_image_height = dialog.image_label.height()
    initial_spacer_height = bottom_spacer.geometry().height()
    assert 450 <= initial_image_height <= 525
    assert initial_spacer_height > 0

    manager.activeCalibration = SimpleNamespace(
        phase_name="online_stream_calibration"
    )
    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "prepare",
            "flow_plot": {},
            "tail_plot": {},
        }
    )
    for _ in range(3):
        qapp.processEvents()

    plot_height = dialog.online_stream_plot_container.height()
    assert dialog.online_stream_plot_container.isHidden() is False
    assert bottom_spacer.geometry().height() == 0
    assert abs(dialog.image_label.height() - plot_height) <= 2
    assert 450 <= plot_height <= 525
    assert dialog.online_stream_flow_chart_view.height() == plot_height
    assert dialog.online_stream_tail_chart_view.height() == plot_height
    assert abs(
        dialog.online_stream_flow_chart_view.width()
        - dialog.online_stream_tail_chart_view.width()
    ) <= 2
    plot_row = dialog.online_stream_flow_chart_view.parentWidget().layout()
    assert abs(
        dialog.online_stream_flow_chart_view.width()
        + dialog.online_stream_tail_chart_view.width()
        + plot_row.spacing()
        - dialog.online_stream_plot_container.width()
    ) <= 2

    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "completed",
            "flow_plot": {},
            "tail_plot": {
                "tail_start_x_us": 1800,
                "tail_override_available": True,
            },
        }
    )
    for _ in range(3):
        qapp.processEvents()

    assert dialog.online_stream_tail_override_panel.isHidden() is False
    assert dialog.online_stream_plot_container.height() == plot_height
    assert bottom_spacer.geometry().height() == 0
    assert dialog.online_stream_flow_chart_view.height() >= 400
    assert dialog.online_stream_tail_chart_view.height() >= 400

    manager.activeCalibration = None
    dialog.display_analyzed_image(np.full((50, 50), 120, dtype=np.uint8))
    for _ in range(3):
        qapp.processEvents()

    assert dialog.online_stream_plot_container.isHidden() is True
    assert abs(dialog.image_label.height() - initial_image_height) <= 2
    assert abs(bottom_spacer.geometry().height() - initial_spacer_height) <= 2

    dialog.resize(1366, 768)
    manager.activeCalibration = SimpleNamespace(
        phase_name="online_stream_calibration"
    )
    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "prepare",
            "flow_plot": {},
            "tail_plot": {},
        }
    )
    for _ in range(3):
        qapp.processEvents()

    assert dialog.image_label.height() >= 360
    assert dialog.online_stream_plot_container.height() >= 360
    assert dialog.online_stream_flow_chart_view.height() >= 360
    assert dialog.online_stream_tail_chart_view.height() >= 360
    assert bottom_spacer.geometry().height() == 0

    dialog.deleteLater()


def test_stream_calibration_sequence_keeps_stop_button_enabled_during_refresh(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    manager.sequence_state["status"] = "running"
    manager.streamCalibrationSequenceStateChanged.emit(dict(manager.sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.isEnabled() is True
    assert dialog.calibrate_all_stream_button.text() == "Stop Calibration"

    manager.sequence_state["status"] = "refreshing_gripper"
    manager.streamCalibrationSequenceStateChanged.emit(dict(manager.sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.isEnabled() is True
    assert dialog.calibrate_all_stream_button.text() == "Stop Calibration"

    manager.sequence_state["status"] = "idle"
    manager.streamCalibrationSequenceStateChanged.emit(dict(manager.sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_stream_button.text() == "Calibrate All"

    dialog.deleteLater()


def test_droplet_calibration_sequence_keeps_stop_button_enabled_during_refresh(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    manager.droplet_sequence_state["status"] = "running"
    manager.dropletCalibrationSequenceStateChanged.emit(dict(manager.droplet_sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_button.isEnabled() is True
    assert dialog.calibrate_all_button.text() == "Stop Calibration"

    manager.droplet_sequence_state["status"] = "refreshing_gripper"
    manager.dropletCalibrationSequenceStateChanged.emit(dict(manager.droplet_sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_button.isEnabled() is True
    assert dialog.calibrate_all_button.text() == "Stop Calibration"

    manager.droplet_sequence_state["status"] = "idle"
    manager.dropletCalibrationSequenceStateChanged.emit(dict(manager.droplet_sequence_state))
    qapp.processEvents()

    assert dialog.calibrate_all_button.text() == "Calibrate All"

    dialog.deleteLater()


@pytest.mark.parametrize(
    ("state_name", "signal_name", "button_name"),
    [
        (
            "sequence_state",
            "streamCalibrationSequenceStateChanged",
            "calibrate_all_stream_button",
        ),
        (
            "droplet_sequence_state",
            "dropletCalibrationSequenceStateChanged",
            "calibrate_all_button",
        ),
    ],
)
def test_calibrate_all_gripper_banner_shows_close_phase_for_both_modes(
    monkeypatch,
    qapp,
    state_name,
    signal_name,
    button_name,
):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    state = getattr(manager, state_name)
    signal = getattr(manager, signal_name)
    button = getattr(dialog, button_name)

    state.update(
        {
            "status": "refreshing_gripper",
            "gripper_phase": "closing",
            "gripper_settle_deadline_monotonic_s": None,
        }
    )
    signal.emit(dict(state))
    qapp.processEvents()

    assert dialog.calibration_gripper_status_banner.isHidden() is False
    assert dialog.calibration_gripper_status_banner.text() == "Refreshing gripper pressure…"
    assert dialog.gripper_settle_banner_timer.isActive() is False
    assert button.isEnabled() is True
    assert button.text() == "Stop Calibration"

    state.update(
        {
            "status": "running",
            "gripper_phase": "idle",
            "gripper_settle_deadline_monotonic_s": None,
        }
    )
    signal.emit(dict(state))
    qapp.processEvents()

    assert dialog.calibration_gripper_status_banner.isHidden() is True
    assert dialog.gripper_settle_banner_timer.isActive() is False

    dialog.deleteLater()


def test_calibrate_all_gripper_banner_is_above_direct_image_widget(
    monkeypatch,
    qapp,
):
    dialog, _manager, _controller = _build_dialog(monkeypatch, qapp)

    banner_index = dialog.analysis_layout.indexOf(
        dialog.calibration_gripper_status_banner
    )
    image_index = dialog.analysis_layout.indexOf(dialog.image_label)

    assert banner_index >= 0
    assert image_index == banner_index + 1
    assert image_index == dialog._analysis_image_layout_index
    assert dialog.analysis_layout.itemAt(image_index).widget() is dialog.image_label
    assert dialog.analysis_layout.stretch(banner_index) == 0
    assert dialog.analysis_layout.stretch(image_index) == 1
    assert not hasattr(dialog, "image_viewport")
    assert not hasattr(dialog, "calibration_gripper_banner_overlay")
    assert dialog.calibration_gripper_status_banner.isHidden() is True

    dialog.deleteLater()


def test_calibrate_all_gripper_banner_counts_down_without_starting_calibration(
    monkeypatch,
    qapp,
):
    now = [100.0]
    monkeypatch.setattr("CalibrationClasses.View.time.monotonic", lambda: now[0])
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)
    state = manager.droplet_sequence_state
    state.update(
        {
            "status": "refreshing_gripper",
            "gripper_phase": "settling",
            "gripper_settle_deadline_monotonic_s": 103.0,
        }
    )
    manager.dropletCalibrationSequenceStateChanged.emit(dict(state))
    qapp.processEvents()

    assert dialog.calibration_gripper_status_banner.isHidden() is False
    assert dialog.calibration_gripper_status_banner.text().endswith("3.0 seconds")
    assert dialog.gripper_settle_banner_timer.isActive() is True

    now[0] = 101.01
    dialog._sync_calibration_gripper_status_banner()
    assert dialog.calibration_gripper_status_banner.text().endswith("2.0 seconds")

    now[0] = 103.0
    dialog._sync_calibration_gripper_status_banner()
    assert dialog.calibration_gripper_status_banner.text() == (
        "Gripper pressure settled — starting calibration…"
    )
    assert dialog.gripper_settle_banner_timer.isActive() is False
    assert controller.start_droplet_calibration_sequence_calls == 0

    state["gripper_settle_deadline_monotonic_s"] = None
    manager.dropletCalibrationSequenceStateChanged.emit(dict(state))
    qapp.processEvents()
    assert dialog.calibration_gripper_status_banner.text() == (
        "Waiting for gripper pressure to settle…"
    )
    assert dialog.gripper_settle_banner_timer.isActive() is False

    state.update({"status": "idle", "gripper_phase": "idle"})
    manager.dropletCalibrationSequenceStateChanged.emit(dict(state))
    qapp.processEvents()
    assert dialog.calibration_gripper_status_banner.isHidden() is True

    dialog.deleteLater()


def test_calibrate_all_gripper_banner_repeated_transitions_keep_layout_stable(
    monkeypatch,
    qapp,
):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    initial_layout_count = dialog.analysis_layout.count()
    banner = dialog.calibration_gripper_status_banner
    image_index = dialog._analysis_image_layout_index

    for _ in range(100):
        manager.droplet_sequence_state.update(
            {
                "status": "refreshing_gripper",
                "gripper_phase": "closing",
                "gripper_settle_deadline_monotonic_s": None,
            }
        )
        manager.dropletCalibrationSequenceStateChanged.emit(
            dict(manager.droplet_sequence_state)
        )
        manager.droplet_sequence_state.update(
            {
                "status": "running",
                "gripper_phase": "idle",
                "gripper_settle_deadline_monotonic_s": None,
            }
        )
        manager.dropletCalibrationSequenceStateChanged.emit(
            dict(manager.droplet_sequence_state)
        )

    qapp.processEvents()

    assert dialog.analysis_layout.count() == initial_layout_count
    assert dialog.analysis_layout.indexOf(banner) == image_index - 1
    assert dialog.analysis_layout.itemAt(image_index).widget() is dialog.image_label
    assert banner.isHidden() is True
    assert dialog.gripper_settle_banner_timer.isActive() is False

    dialog.deleteLater()


def test_calibrate_all_gripper_banner_lifecycle_uses_remaining_deadline(
    monkeypatch,
    qapp,
):
    now = [200.0]
    monkeypatch.setattr("CalibrationClasses.View.time.monotonic", lambda: now[0])
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    state = manager.sequence_state
    state.update(
        {
            "status": "refreshing_gripper",
            "gripper_phase": "settling",
            "gripper_settle_deadline_monotonic_s": 203.0,
        }
    )
    manager.streamCalibrationSequenceStateChanged.emit(dict(state))
    qapp.processEvents()
    assert dialog.calibration_gripper_status_banner.text().endswith("3.0 seconds")

    dialog.deactivate_session(reason="test")
    assert dialog.calibration_gripper_status_banner.isHidden() is True
    assert dialog.gripper_settle_banner_timer.isActive() is False

    now[0] = 201.0
    dialog.activate_session(mode="calibration")
    qapp.processEvents()
    assert dialog.calibration_gripper_status_banner.isHidden() is False
    assert dialog.calibration_gripper_status_banner.text().endswith("2.0 seconds")
    assert dialog.gripper_settle_banner_timer.isActive() is True

    state.update(
        {
            "status": "idle",
            "gripper_phase": "idle",
            "gripper_settle_deadline_monotonic_s": None,
        }
    )
    manager.streamCalibrationSequenceStateChanged.emit(
        {
            "status": "refreshing_gripper",
            "gripper_phase": "settling",
            "gripper_settle_deadline_monotonic_s": 203.0,
        }
    )
    qapp.processEvents()
    assert dialog.calibration_gripper_status_banner.isHidden() is True
    assert dialog.gripper_settle_banner_timer.isActive() is False

    dialog.shutdown()
    assert dialog.calibration_gripper_status_banner.isHidden() is True
    assert dialog.gripper_settle_banner_timer.isActive() is False
    dialog.deleteLater()


def test_droplet_calibration_sequence_disables_manual_quick_controls(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)

    manager.droplet_sequence_state["status"] = "running"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.flash_delay_spinbox.isEnabled() is False
    assert dialog.print_pulse_width_spinbox.isEnabled() is False
    assert dialog.flash_button.isEnabled() is False

    manager.droplet_sequence_state["status"] = "idle"
    dialog._refresh_manual_control_lock_state()
    qapp.processEvents()

    assert dialog.flash_delay_spinbox.isEnabled() is True
    assert dialog.print_pulse_width_spinbox.isEnabled() is True
    assert dialog.flash_button.isEnabled() is True

    dialog.deleteLater()


def test_online_stream_debug_payload_shows_plots_and_updates_chart_series(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")

    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "tail_backtrack",
            "flow_plot": {
                "points": [
                    {"x_us": 650, "y_nl": 6.5, "provisional": False},
                    {"x_us": 850, "y_nl": 8.5, "provisional": True},
                ],
                "current_frame_point": {"x_us": 850, "y_nl": 8.5, "accepted": True},
                "fit": {
                    "status": "ok",
                    "slope_nl_per_us": 0.01,
                    "intercept_nl": 0.0,
                    "x_start_us": 650,
                    "x_end_us": 850,
                },
            },
            "tail_plot": {
                "baseline_width_px": 74.0,
                "scout_points": [{"x_us": 1550, "y_px": 73.0, "provisional": False}],
                "backtrack_points": [{"x_us": 1750, "y_px": 61.0, "provisional": True}],
                "current_frame_point": {
                    "x_us": 1750,
                    "y_px": 61.0,
                    "accepted": True,
                    "mode": "backtrack",
                },
                "tail_start_x_us": 1800,
            },
        }
    )
    qapp.processEvents()

    assert dialog.online_stream_plot_container.isHidden() is False
    assert dialog._online_stream_flow_chart_bundle["primary_series"].count() == 1
    assert dialog._online_stream_flow_chart_bundle["secondary_series"].count() == 1
    assert dialog._online_stream_flow_chart_bundle["current_series"].count() == 1
    assert dialog._online_stream_flow_chart_bundle["reference_series"].count() == 2
    assert dialog._online_stream_tail_chart_bundle["primary_series"].count() == 1
    assert dialog._online_stream_tail_chart_bundle["secondary_series"].count() == 1
    assert dialog._online_stream_tail_chart_bundle["reference_series"].count() == 2
    assert dialog._online_stream_tail_chart_bundle["marker_series"].count() == 2

    dialog.deleteLater()


def test_online_stream_tail_override_previews_resets_and_applies(monkeypatch, qapp):
    dialog, manager, controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")

    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "completed",
            "flow_plot": {"points": [], "current_frame_point": None, "fit": None},
            "tail_plot": {
                "baseline_width_px": 74.0,
                "scout_points": [{"x_us": 1550, "y_px": 73.0, "provisional": False}],
                "backtrack_points": [{"x_us": 1750, "y_px": 61.0, "provisional": False}],
                "root_window_points": [
                    {"x_us": 1550, "y_px": 74.0, "provisional": False},
                    {"x_us": 1750, "y_px": 70.0, "provisional": False},
                ],
                "current_frame_point": None,
                "tail_start_x_us": 1800,
                "tail_override_available": True,
            },
        }
    )
    qapp.processEvents()

    bundle = dialog._online_stream_tail_chart_bundle
    assert dialog.online_stream_tail_override_panel.isHidden() is False
    assert dialog.online_stream_tail_start_spinbox.value() == 1800
    assert dialog.online_stream_tail_apply_button.isEnabled() is False
    assert bundle["marker_series"].count() == 2
    assert bundle["root_trace_series"].count() == 2

    dialog.online_stream_tail_start_spinbox.setValue(1850)
    qapp.processEvents()

    assert dialog.online_stream_tail_apply_button.isEnabled() is True
    assert dialog.online_stream_tail_reset_button.isEnabled() is True
    assert bundle["marker_series"].count() == 2
    assert bundle["manual_preview_series"].count() == 2

    dialog.online_stream_tail_reset_button.click()
    qapp.processEvents()

    assert dialog.online_stream_tail_start_spinbox.value() == 1800
    assert bundle["manual_preview_series"].count() == 0
    assert dialog.online_stream_tail_apply_button.isEnabled() is False

    dialog.online_stream_tail_start_spinbox.setValue(1900)
    dialog.online_stream_tail_apply_button.click()
    qapp.processEvents()

    assert controller.tail_start_override_calls == [1900]
    assert dialog.online_stream_tail_start_spinbox.value() == 1900
    assert dialog.online_stream_tail_apply_button.isEnabled() is False
    assert bundle["manual_preview_series"].count() == 0
    assert bundle["marker_series"].count() == 2

    dialog.deleteLater()


def test_online_stream_debug_payload_draws_segmented_tail_overlay(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")

    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "tail_backtrack",
            "flow_plot": {"points": [], "current_frame_point": None, "fit": None},
            "tail_plot": {
                "baseline_width_px": 74.0,
                "scout_points": [{"x_us": 1550, "y_px": 73.0, "provisional": False}],
                "backtrack_points": [{"x_us": 1600, "y_px": 70.0, "provisional": False}],
                "current_frame_point": None,
                "tail_start_x_us": 1650,
                "width_trace_source_window_step_index": 3,
                "segmented_tail": {
                    "status": "ok",
                    "model_name": "three_break_two_break_midpoint",
                    "tail_start_source": "three_two_midpoint",
                    "tail_start_delay_from_emergence_us": 1625,
                    "segmented_tail_source_window_step_index": 3,
                    "predicted_volume_nl": 29.1875,
                    "runtime_predicted_volume_nl": 30.125,
                    "knee_delay_from_emergence_us": 1700,
                    "second_knee_delay_from_emergence_us": 1750,
                    "three_break_tail_start_delay_from_emergence_us": 1600,
                    "two_break_tail_start_delay_from_emergence_us": 1650,
                    "fit_points": [
                        {"delay_from_emergence_us": 1550, "fitted_width_px": 73.5},
                        {"delay_from_emergence_us": 1600, "fitted_width_px": 70.0},
                        {"delay_from_emergence_us": 1650, "fitted_width_px": 66.0},
                    ],
                },
            },
        }
    )
    qapp.processEvents()

    bundle = dialog._online_stream_tail_chart_bundle
    assert bundle["marker_series"].count() == 2
    assert bundle["segmented_fit_series"].count() == 3
    assert bundle["segmented_marker_series"].count() == 2
    assert bundle["segmented_knee_series"].count() == 2
    assert bundle["segmented_second_knee_series"].count() == 2
    assert bundle["segmented_bracket_left_series"].count() == 2
    assert bundle["segmented_bracket_right_series"].count() == 2
    assert "segmented 1625 us" in bundle["chart"].title()
    assert "segmented window step=3" in bundle["chart"].title()
    assert "trace window step=3" in bundle["chart"].title()
    assert "runtime vol 30.12 nL" in bundle["chart"].title()
    assert "segmented vol 29.19 nL" in bundle["chart"].title()

    dialog.deleteLater()


def test_online_stream_debug_payload_shows_segmented_tail_busy_title(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")

    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "tail_segmented_fit",
            "flow_plot": {"points": [], "current_frame_point": None, "fit": None},
            "tail_plot": {
                "baseline_width_px": 74.0,
                "scout_points": [{"x_us": 1550, "y_px": 73.0, "provisional": False}],
                "backtrack_points": [],
                "current_frame_point": None,
                "tail_start_x_us": None,
                "segmented_tail": {
                    "status": "running",
                    "fit_status": "running",
                },
            },
        }
    )
    qapp.processEvents()

    bundle = dialog._online_stream_tail_chart_bundle
    assert "segmented fit running" in bundle["chart"].title()
    assert bundle["segmented_fit_series"].count() == 0
    assert bundle["segmented_marker_series"].count() == 0

    dialog.deleteLater()


def test_online_stream_debug_plots_reset_when_nonstream_preview_replaces_center_image(monkeypatch, qapp):
    dialog, manager, _controller = _build_dialog(monkeypatch, qapp)
    manager.activeCalibration = SimpleNamespace(phase_name="online_stream_calibration")
    manager.onlineStreamDebugUpdated.emit(
        {
            "phase_name": "online_stream_calibration",
            "subphase": "flow_rate",
            "flow_plot": {
                "points": [{"x_us": 650, "y_nl": 6.5, "provisional": False}],
                "current_frame_point": {"x_us": 650, "y_nl": 6.5, "accepted": True},
                "fit": None,
            },
            "tail_plot": {
                "baseline_width_px": None,
                "scout_points": [],
                "backtrack_points": [],
                "current_frame_point": None,
                "tail_start_x_us": None,
            },
        }
    )
    qapp.processEvents()
    assert dialog.online_stream_plot_container.isHidden() is False

    manager.activeCalibration = None
    dialog.display_analyzed_image(np.full((50, 50), 120, dtype=np.uint8))
    qapp.processEvents()

    assert dialog.online_stream_plot_container.isHidden() is True
    assert dialog._online_stream_flow_chart_bundle["primary_series"].count() == 0
    assert dialog._online_stream_tail_chart_bundle["primary_series"].count() == 0

    dialog.deleteLater()
