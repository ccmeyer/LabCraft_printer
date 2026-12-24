from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDoubleSpinBox, QLabel, QPushButton, QSpinBox

from tests.calibration_test_utils import SignalStub, ensure_calibration_import_stubs


ensure_calibration_import_stubs()

import CalibrationClasses.View as calibration_view
from CalibrationClasses.View import DropletImagingDialog


class _RecommendationManager:
    def __init__(self, preview):
        self.preview = dict(preview or {})
        self.preview_requests = []
        self.records = []
        self.memory_enabled = True

    def clear_calibration_memory_ui_recommendation_state(self):
        return None

    def get_calibration_memory_enabled(self):
        return bool(self.memory_enabled)

    def set_calibration_memory_enabled(self, enabled):
        self.memory_enabled = bool(enabled)
        return True

    def preview_calibration_memory_recommendation(self, **kwargs):
        self.preview_requests.append(dict(kwargs))
        preview = dict(self.preview)
        preview.setdefault("memory_enabled", bool(self.memory_enabled))
        return preview

    def record_calibration_memory_ui_interaction(self, action, preview, *, extra=None):
        payload = {
            "action": str(action),
            "preview": dict(preview or {}),
            "extra": dict(extra or {}),
        }
        self.records.append(payload)
        return payload


def _make_preview(
    *,
    aggregation_level="exact_pair",
    manual_apply_allowed=True,
    manual_apply_reason="qualified",
    candidate_found=True,
    memory_enabled=True,
):
    prior = None
    seed_values = {}
    if candidate_found:
        prior = {
            "aggregation_level": aggregation_level,
            "pulse_width_us": 1500,
            "recommended_pressure_psi": 1.62,
            "stable_single_droplet_band_psi": [1.52, 1.70],
            "emergence_time_us": 4300,
            "expected_mean_volume_nL": 9.95,
            "expected_cv_pct": 4.1,
            "contributing_runs": 4,
            "source_run_ids": ["run-a", "run-b", "run-c", "run-d"],
            "recommendation_confidence_adjusted": 0.84,
            "pulse_match_type": "exact",
        }
        seed_values = {
            "start_pressure_psi": 1.62,
            "seed_source": "recommended_pressure_psi",
        }
    return {
        "memory_enabled": bool(memory_enabled),
        "capture_level": "compact",
        "mode": "advisory",
        "candidate_found": bool(candidate_found),
        "prior": prior,
        "qualification": {
            "qualified": bool(manual_apply_allowed),
            "reason": manual_apply_reason,
        },
        "seed_values": seed_values,
        "manual_apply_allowed": bool(manual_apply_allowed),
        "manual_apply_reason": manual_apply_reason,
        "target_pulse_width_us": 1400,
        "target_volume_nl": 10.0,
    }


def _make_dialog_stub(preview, qapp):
    manager = _RecommendationManager(preview)
    dialog = SimpleNamespace()
    dialog.model = SimpleNamespace(calibration_manager=manager)
    dialog.hw_lo = 0.10
    dialog.hw_hi = 5.00
    dialog.stageLabel = QLabel("Status: Idle")
    dialog.memory_recommendation_status_label = QLabel("")
    dialog.memory_recommendation_seed_label = QLabel("")
    dialog.memory_recommendation_expected_label = QLabel("")
    dialog.memory_recommendation_mode_label = QLabel("")
    dialog.memory_recommendation_refresh_btn = QPushButton("Refresh Recommendation")
    dialog.memory_recommendation_apply_btn = QPushButton("Use Recommended Seed")
    dialog.memory_recommendation_ignore_btn = QPushButton("Keep Manual Start")
    dialog.print_pulse_width_spinbox = QSpinBox()
    dialog.print_pulse_width_spinbox.setRange(0, 5000)
    dialog.print_pulse_width_spinbox.setValue(1400)
    dialog.start_pressure_spin = QDoubleSpinBox()
    dialog.start_pressure_spin.setRange(0.10, 5.00)
    dialog.start_pressure_spin.setDecimals(2)
    dialog.start_pressure_spin.setValue(0.80)
    dialog._memory_recommendation_preview = None
    dialog._memory_recommendation_logged_fingerprint = None
    dialog._memory_recommendation_refresh_active = False
    dialog.print_pulse_width_changes = []
    dialog.start_pressure_changes = []
    dialog._bridge_get_calibration_manager = lambda: manager
    dialog._get_calibration_memory_target_volume_nL = lambda: 10.0
    dialog.handle_print_pulse_width_change = lambda value: dialog.print_pulse_width_changes.append(value)
    dialog.set_start_pressure = lambda value: dialog.start_pressure_changes.append(value)
    dialog.isVisible = lambda: True

    dialog._calibration_memory_source_label = DropletImagingDialog._calibration_memory_source_label
    dialog._calibration_memory_mode_description = DropletImagingDialog._calibration_memory_mode_description
    dialog._format_pressure_band_psi = DropletImagingDialog._format_pressure_band_psi
    dialog._calibration_memory_preview_fingerprint = DropletImagingDialog._calibration_memory_preview_fingerprint
    dialog._render_calibration_memory_recommendation = (
        DropletImagingDialog._render_calibration_memory_recommendation.__get__(dialog, DropletImagingDialog)
    )
    dialog.refresh_calibration_memory_recommendation = (
        DropletImagingDialog.refresh_calibration_memory_recommendation.__get__(dialog, DropletImagingDialog)
    )
    dialog.apply_calibration_memory_recommendation = (
        DropletImagingDialog.apply_calibration_memory_recommendation.__get__(dialog, DropletImagingDialog)
    )
    dialog.ignore_calibration_memory_recommendation = (
        DropletImagingDialog.ignore_calibration_memory_recommendation.__get__(dialog, DropletImagingDialog)
    )
    return dialog, manager


def _bind_real_target_volume_helpers(dialog):
    dialog._bridge_get_current_reagent_name = (
        DropletImagingDialog._bridge_get_current_reagent_name.__get__(dialog, DropletImagingDialog)
    )
    dialog._bridge_default_fill_droplet_volume_nL = (
        DropletImagingDialog._bridge_default_fill_droplet_volume_nL.__get__(dialog, DropletImagingDialog)
    )
    dialog._bridge_fill_droplet_volume_nL = (
        DropletImagingDialog._bridge_fill_droplet_volume_nL.__get__(dialog, DropletImagingDialog)
    )
    dialog._bridge_get_current_design_droplet_volume_nL = (
        DropletImagingDialog._bridge_get_current_design_droplet_volume_nL.__get__(dialog, DropletImagingDialog)
    )
    dialog._get_calibration_memory_target_volume_nL = (
        DropletImagingDialog._get_calibration_memory_target_volume_nL.__get__(dialog, DropletImagingDialog)
    )
    return dialog


def test_recommendation_panel_shows_exact_pair_prior(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(), qapp)

    preview = dialog.refresh_calibration_memory_recommendation()

    assert preview["candidate_found"] is True
    assert "Exact pair" in dialog.memory_recommendation_status_label.text()
    assert "confidence 0.84" in dialog.memory_recommendation_status_label.text()
    assert "PW 1500 us" in dialog.memory_recommendation_seed_label.text()
    assert "start 1.620 psi" in dialog.memory_recommendation_seed_label.text()
    assert "volume 9.950 nL" in dialog.memory_recommendation_expected_label.text()
    assert dialog.memory_recommendation_apply_btn.isEnabled() is True
    assert dialog.memory_recommendation_ignore_btn.isEnabled() is True
    assert manager.records[0]["action"] == "shown"
    assert manager.preview_requests[0]["target_pulse_width_us"] == 1400
    assert manager.preview_requests[0]["target_volume_nl"] == pytest.approx(10.0)


def test_pending_history_disables_previous_seed_and_refreshes_current_target(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(), qapp)
    dialog.refresh_calibration_memory_recommendation()
    assert dialog.memory_recommendation_apply_btn.isEnabled()
    manager.prepare_advisory_index = lambda: True
    dialog.refresh_calibration_memory_recommendation()
    assert "Checking" in dialog.memory_recommendation_status_label.text()
    assert not dialog.memory_recommendation_apply_btn.isEnabled()
    assert len(manager.preview_requests) == 1
    DropletImagingDialog._on_history_ready(dialog, "History changed. Refresh to retry.")
    assert "retry" in dialog.memory_recommendation_status_label.text()
    assert not dialog.memory_recommendation_apply_btn.isEnabled()
    manager.prepare_advisory_index = lambda: False
    dialog.print_pulse_width_spinbox.setValue(1580)
    DropletImagingDialog._on_history_ready(dialog, "")
    assert manager.preview_requests[-1]["target_pulse_width_us"] == 1580
    assert dialog.memory_recommendation_apply_btn.isEnabled()
    assert not dialog.print_pulse_width_changes and not dialog.start_pressure_changes
    manager.memory_enabled = False
    DropletImagingDialog._on_history_ready(dialog, "History changed. Refresh to retry.")
    assert "disabled" in dialog.memory_recommendation_status_label.text()
    assert not dialog.memory_recommendation_apply_btn.isEnabled()


def test_recommendation_panel_shows_no_prior_state_without_changing_controls(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)

    dialog.refresh_calibration_memory_recommendation()

    assert "No prior found" in dialog.memory_recommendation_status_label.text()
    assert dialog.memory_recommendation_apply_btn.isEnabled() is False
    assert dialog.memory_recommendation_ignore_btn.isEnabled() is False
    assert dialog.print_pulse_width_spinbox.value() == 1400
    assert dialog.start_pressure_spin.value() == pytest.approx(0.80)
    assert dialog.print_pulse_width_changes == []
    assert dialog.start_pressure_changes == []
    assert manager.records == []


def test_recommendation_panel_shows_disabled_state_when_memory_is_off(qapp):
    dialog, manager = _make_dialog_stub(
        _make_preview(candidate_found=False, manual_apply_allowed=False, manual_apply_reason="memory_disabled", memory_enabled=False),
        qapp,
    )
    dialog.enable_calibration_memory_checkbox = QPushButton()
    dialog.enable_calibration_memory_checkbox.setCheckable(True)

    dialog.refresh_calibration_memory_recommendation()

    assert "disabled" in dialog.memory_recommendation_status_label.text().lower()
    assert dialog.memory_recommendation_apply_btn.isEnabled() is False
    assert dialog.memory_recommendation_ignore_btn.isEnabled() is False
    assert "disabled" in dialog.memory_recommendation_mode_label.text().lower()
    assert manager.records == []


def test_reference_only_grouped_prior_disables_apply_and_surfaces_reason(qapp):
    dialog, _manager = _make_dialog_stub(
        _make_preview(
            aggregation_level="head_type_only",
            manual_apply_allowed=False,
            manual_apply_reason="aggregation_level_not_allowed",
        ),
        qapp,
    )

    dialog.refresh_calibration_memory_recommendation()

    assert "Reference prior" in dialog.memory_recommendation_status_label.text()
    assert "Head-type fallback" in dialog.memory_recommendation_status_label.text()
    assert dialog.memory_recommendation_apply_btn.isEnabled() is False
    assert "aggregation_level_not_allowed" in dialog.memory_recommendation_expected_label.text()


def test_apply_recommendation_updates_start_controls_only_on_user_action(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(), qapp)
    dialog.refresh_calibration_memory_recommendation()

    assert dialog.print_pulse_width_changes == []
    assert dialog.start_pressure_changes == []

    dialog.apply_calibration_memory_recommendation()

    assert dialog.print_pulse_width_spinbox.value() == 1500
    assert dialog.start_pressure_spin.value() == pytest.approx(1.62)
    assert dialog.print_pulse_width_changes == [1500]
    assert dialog.start_pressure_changes == [pytest.approx(1.62)]
    assert manager.records[-1]["action"] == "applied"
    assert "Loaded recommended seed" in dialog.stageLabel.text()


def test_ignore_recommendation_logs_manual_choice(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(), qapp)
    dialog.refresh_calibration_memory_recommendation()

    dialog.ignore_calibration_memory_recommendation()

    assert manager.records[-1]["action"] == "ignored"
    assert manager.records[-1]["extra"]["reason"] == "user_kept_manual_start"
    assert "Keeping manual calibration start values" in dialog.stageLabel.text()


def test_design_droplet_volume_getter_is_side_effect_free_for_design_reagent(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)
    dialog.model.experiment_model = SimpleNamespace(
        metadata={"fill_droplet_volume_nL": 10.0},
        get_fill_reagent_name=lambda: "Water",
        find_option_by_reagent_name=lambda reagent: (
            (("glycerol", None), SimpleNamespace(droplet_nL=12.5))
            if reagent == "50% Glycerol"
            else None
        ),
    )
    dialog.model.rack_model = SimpleNamespace(get_gripper_printer_head=lambda: None)
    manager._safe_get_stock_solution = lambda: "50% Glycerol"
    _bind_real_target_volume_helpers(dialog)
    dialog.refresh_calibration_memory_recommendation = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("design droplet-volume getter should not trigger recommendation refresh")
    )

    target = dialog._bridge_get_current_design_droplet_volume_nL()

    assert target == pytest.approx(12.5)


@pytest.mark.parametrize("is_fill, expected", [(False, 12.5), (True, 9.0)])
def test_water_volume_follows_loaded_stock_when_fill_name_matches(qapp, is_fill, expected):
    dialog, manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)
    head = SimpleNamespace(get_reagent_name=lambda: "Water")
    dialog.model.rack_model = SimpleNamespace(get_gripper_printer_head=lambda: head)
    dialog._get_loaded_printer_head = DropletImagingDialog._get_loaded_printer_head.__get__(dialog)
    dialog.model.experiment_model = SimpleNamespace(
        metadata={"fill_droplet_volume_nL": 9.0},
        get_fill_reagent_name=lambda: "Water",
        _resolve_applied_imaging_context=lambda *, printer_head: {"is_fill": is_fill} if printer_head is head else None,
        find_option_by_reagent_name=lambda name: (("Water", None), SimpleNamespace(droplet_nL=12.5)),
    )
    _bind_real_target_volume_helpers(dialog)
    assert dialog._bridge_get_current_design_droplet_volume_nL() == expected


def test_design_droplet_volume_uses_nine_nl_fill_default_when_metadata_missing(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)
    dialog.model.experiment_model = SimpleNamespace(
        metadata={},
        get_fill_reagent_name=lambda: "Water",
        find_option_by_reagent_name=lambda _reagent: None,
    )
    dialog.model.rack_model = SimpleNamespace(get_gripper_printer_head=lambda: None)
    manager._safe_get_stock_solution = lambda: "Water"
    _bind_real_target_volume_helpers(dialog)

    assert dialog._bridge_get_current_design_droplet_volume_nL() == pytest.approx(9.0)


def test_design_droplet_volume_uses_reagent_identity_not_stock_display(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)
    dialog.model.experiment_model = SimpleNamespace(
        metadata={"fill_droplet_volume_nL": 10.0},
        get_fill_reagent_name=lambda: "Water",
        find_option_by_reagent_name=lambda reagent: (
            (("Glycerol", None), SimpleNamespace(droplet_nL=12.5))
            if reagent == "Glycerol"
            else None
        ),
    )
    dialog.model.rack_model = SimpleNamespace(get_gripper_printer_head=lambda: None)
    manager._build_calibration_stock_identity_snapshot = lambda: {
        "reagent_name": "Glycerol",
        "stock_solution": "Glycerol - 10 mM",
        "stock_identity": {
            "reagent_name": "Glycerol",
            "stock_solution": "Glycerol - 10 mM",
        },
    }
    manager._safe_get_stock_solution = lambda: "Glycerol - 10 mM"
    _bind_real_target_volume_helpers(dialog)

    assert dialog._bridge_get_current_reagent_name() == "Glycerol"
    assert dialog._bridge_get_current_design_droplet_volume_nL() == pytest.approx(12.5)


def test_refresh_recommendation_uses_real_design_droplet_volume_without_recursing(qapp):
    dialog, manager = _make_dialog_stub(_make_preview(), qapp)
    dialog.model.experiment_model = SimpleNamespace(
        metadata={"fill_droplet_volume_nL": 10.0},
        get_fill_reagent_name=lambda: "Water",
        find_option_by_reagent_name=lambda reagent: (
            (("glycerol", None), SimpleNamespace(droplet_nL=12.5))
            if reagent == "50% Glycerol"
            else None
        ),
    )
    dialog.model.rack_model = SimpleNamespace(get_gripper_printer_head=lambda: None)
    manager._safe_get_stock_solution = lambda: "50% Glycerol"
    _bind_real_target_volume_helpers(dialog)

    preview = dialog.refresh_calibration_memory_recommendation()

    assert preview["candidate_found"] is True
    assert manager.preview_requests[0]["target_volume_nl"] == pytest.approx(12.5)


def test_refresh_recommendation_reentrancy_guard_returns_cached_preview(qapp):
    dialog, _manager = _make_dialog_stub(_make_preview(candidate_found=False), qapp)
    dialog._memory_recommendation_preview = {"candidate_found": False, "prior": None}
    dialog._memory_recommendation_refresh_active = True

    preview = dialog.refresh_calibration_memory_recommendation()

    assert preview == {"candidate_found": False, "prior": None}


def test_apply_previewed_droplet_volume_refreshes_recommendation(monkeypatch, qapp):
    refresh_calls = []
    applied = []
    source_row_fingerprint = ("run-a", "sweep", "2026-03-18T09:00:00Z", 1400.0, 1.2, 12.0)
    dialog = SimpleNamespace()
    dialog._bridge_preview_payload = {
        "factor_name": "glycerol",
        "option_name": None,
        "new_droplet_nL": 12.0,
        "n_stocks": 1,
        "source_row_fingerprint": source_row_fingerprint,
    }
    dialog.model = SimpleNamespace(
        experiment_model=SimpleNamespace(
            get_plan_for_key=lambda _key: {"stocks": [{"droplet_volume_nL": 10.0}]},
            apply_droplet_volume_for_option=lambda *args, **kwargs: applied.append((args, kwargs)),
        )
    )

    def _build_applied_imaging_calibration_payload(_raw, measured_volume_nL, *, source_row_fingerprint=None):
        return {
            "measured_volume_nL": float(measured_volume_nL),
            "source_row_fingerprint": source_row_fingerprint,
        }

    dialog._build_applied_imaging_calibration_payload = _build_applied_imaging_calibration_payload
    dialog._bridge_clear_preview = lambda: None
    dialog._bridge_refresh_design_labels = lambda: None
    dialog.refresh_calibration_memory_recommendation = lambda: refresh_calls.append(True)
    dialog._set_saved_applied_summary_row_fingerprint = lambda fingerprint: None
    dialog._sync_applied_summary_row_highlight = lambda: None
    dialog._apply_print_settings_for_applied_calibration = lambda *args, **kwargs: {"ok": True, "message": ""}
    dialog._selected_summary_row = lambda: (None, None)
    dialog._bridge_shortfall_text = DropletImagingDialog._bridge_shortfall_text
    dialog._apply_calibration_with_retry = (
        DropletImagingDialog._apply_calibration_with_retry.__get__(dialog, DropletImagingDialog)
    )
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    dialog._apply_previewed_droplet_volume = (
        DropletImagingDialog._apply_previewed_droplet_volume.__get__(dialog, DropletImagingDialog)
    )

    dialog._apply_previewed_droplet_volume()

    assert applied
    args, kwargs = applied[0]
    assert args == ("glycerol", None, 12.0)
    assert kwargs["write_keys_if_assigned"] is True
    applied_calibration = kwargs["applied_calibration"]
    assert applied_calibration["measured_volume_nL"] == pytest.approx(12.0)
    assert applied_calibration["source_row_fingerprint"] == source_row_fingerprint
    assert refresh_calls == [True]


def _build_real_dialog_for_layout(monkeypatch, qapp, *, reset_quick_controls=True, main_window=None):
    if reset_quick_controls:
        monkeypatch.setattr(DropletImagingDialog, "_quick_controls_expanded_default", False, raising=False)
        monkeypatch.setattr(
            DropletImagingDialog,
            "_printing_controls_expanded_default",
            True,
            raising=False,
        )
        monkeypatch.setattr(
            DropletImagingDialog,
            "_live_pressure_expanded_default",
            True,
            raising=False,
        )
        if main_window is not None:
            if hasattr(main_window, "_droplet_imaging_quick_controls_expanded"):
                delattr(main_window, "_droplet_imaging_quick_controls_expanded")
            if hasattr(main_window, "_droplet_imaging_info_panel_sections_expanded"):
                delattr(main_window, "_droplet_imaging_info_panel_sections_expanded")
            if hasattr(main_window, "_droplet_imaging_printing_controls_expanded"):
                delattr(main_window, "_droplet_imaging_printing_controls_expanded")
            if hasattr(main_window, "_droplet_imaging_live_pressure_expanded"):
                delattr(main_window, "_droplet_imaging_live_pressure_expanded")
            if hasattr(main_window, "_droplet_imaging_applied_summary_rows"):
                delattr(main_window, "_droplet_imaging_applied_summary_rows")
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
    ):
        monkeypatch.setattr(DropletImagingDialog, method_name, lambda self, *args, **kwargs: None)

    droplet_camera_model = SimpleNamespace(
        flash_duration=1000,
        flash_delay=2000,
        num_droplets=1,
        exposure_time=5000,
        droplet_image_updated=SignalStub(),
        flash_signal=SignalStub(),
    )
    calibration_manager = SimpleNamespace(
        analyzedImageUpdated=SignalStub(),
        onlineStreamDebugUpdated=SignalStub(),
        calibrationStageChanged=SignalStub(),
        calibrationCompleted=SignalStub(),
        calibrationQueueCompleted=SignalStub(),
        calibrationError=SignalStub(),
        position_diff_dict_signal=SignalStub(),
        characterizationSummaryUpdated=SignalStub(),
        readinessChanged=SignalStub(),
        clear_calibration_memory_ui_recommendation_state=lambda: None,
        get_record_mode_enabled=lambda: True,
        get_calibration_memory_enabled=lambda: True,
        _emit_readiness=lambda: None,
    )
    machine_model = SimpleNamespace(
        machine_connected=True,
        machine_state_updated=SignalStub(),
        pressure_updated=SignalStub(),
        printing_parameters_updated=SignalStub(),
        get_print_pressure_bounds=lambda: (0.10, 5.00),
        get_print_pulse_width=lambda: 1400,
        get_refuel_pulse_width=lambda: 3000,
        get_current_print_pressure=lambda: 0.80,
        get_current_refuel_pressure=lambda: 0.30,
        get_target_print_pressure=lambda: 0.60,
        get_target_refuel_pressure=lambda: 0.30,
        get_print_pressure_readings=lambda: [0.55, 0.60],
        get_refuel_pressure_readings=lambda: [0.28, 0.30],
        is_connected=lambda: True,
    )
    model = SimpleNamespace(
        droplet_camera_model=droplet_camera_model,
        calibration_manager=calibration_manager,
        machine_model=machine_model,
    )
    controller = SimpleNamespace(start_read_camera=lambda: None)
    if main_window is None:
        main_window = SimpleNamespace(color_dict={})
    dialog = DropletImagingDialog(main_window, model, controller)
    dialog.activate_session()
    return dialog


def test_real_dialog_uses_three_column_layout_with_controls_left_and_results_right(monkeypatch, qapp):
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp)

    screen = dialog.screen() or calibration_view.QApplication.primaryScreen()
    available_geometry = screen.availableGeometry() if screen is not None else None
    expected_size = calibration_view._calibration_dialog_target_size(available_geometry)
    assert dialog._initial_window_size_target == expected_size
    assert (dialog.width(), dialog.height()) == expected_size
    assert dialog.layout.count() == 3
    assert dialog.layout.itemAt(0).widget() is dialog.control_panel_scroll
    assert dialog.control_panel_scroll.widget() is dialog.control_panel
    assert dialog.layout.itemAt(1).widget() is dialog.analysis_panel
    assert dialog.layout.itemAt(2).widget() is dialog.info_panel_scroll
    assert dialog.info_panel_scroll.widget() is dialog.info_panel
    assert dialog.info_panel.layout().itemAt(0).widget() is dialog.summary_section
    assert dialog.info_panel.layout().itemAt(1).widget() is dialog.bridge_section
    assert dialog.info_panel.layout().itemAt(2).widget() is dialog.recommendation_section
    assert dialog.info_panel.layout().itemAt(3).widget() is dialog.machine_position_section
    assert dialog.info_panel.layout().itemAt(4).widget() is dialog.status_section
    assert dialog.summary_group.parentWidget() is dialog.summary_section_content
    assert dialog.bridge_group.parentWidget() is dialog.bridge_section_content
    assert dialog.recommendation_group.parentWidget() is dialog.recommendation_section_content
    assert dialog.machine_position_group.parentWidget() is dialog.machine_position_section_content
    assert dialog.status_group.parentWidget() is dialog.status_section_content
    assert dialog.summary_section_toggle.isChecked() is True
    assert dialog.bridge_section_toggle.isChecked() is True
    assert dialog.recommendation_section_toggle.isChecked() is False
    assert dialog.machine_position_section_toggle.isChecked() is False
    assert dialog.status_section_toggle.isChecked() is True
    assert dialog.control_panel.layout().itemAt(0).widget() is dialog.reagent_title_widget
    assert dialog.control_panel.layout().itemAt(1).widget() is dialog.acquisition_controls_section
    assert dialog.calibration_tabs.parentWidget() is dialog.control_panel
    assert dialog.run_options_group.parentWidget() is dialog.control_panel
    assert dialog.control_panel.layout().itemAt(2).widget() is dialog.calibration_tabs
    assert dialog.control_panel.layout().itemAt(3).widget() is dialog.printing_controls_section
    assert dialog.control_panel.layout().itemAt(4).widget() is dialog.live_pressure_section
    assert dialog.control_panel.layout().itemAt(5).widget() is dialog.run_options_group
    assert dialog.reagent_title_label.parentWidget() is dialog.reagent_title_widget
    assert dialog.reagent_stock_label.parentWidget() is dialog.reagent_title_widget
    assert dialog.debug_scroll.parentWidget() is dialog.debug_tab
    assert dialog.debug_scroll.widget() is dialog.debug_tab_content
    assert dialog.manual_group.parentWidget() is dialog.debug_tab_content
    assert dialog.stream_capture_group.parentWidget() is dialog.debug_tab_content
    assert dialog.capture_retention_combo.parentWidget() is dialog.run_options_group
    assert dialog.capture_retention_combo.currentData() == "full"
    assert dialog.enable_calibration_memory_checkbox.parentWidget() is dialog.run_options_group
    assert dialog.calibration_tabs.count() == 4
    assert [dialog.calibration_tabs.tabText(idx) for idx in range(dialog.calibration_tabs.count())] == [
        "Droplet",
        "Stream",
        "Debug / Specialty",
        "Optics",
    ]
    assert dialog.calibration_tabs.currentIndex() == 0
    assert dialog.droplet_tab.layout().contentsMargins().top() > 0
    assert dialog.droplet_tab.layout().contentsMargins().left() > 0
    assert dialog.droplet_tab.layout().contentsMargins().right() > 0
    assert dialog.stream_tab.layout().contentsMargins().top() > 0
    assert dialog.stream_tab.layout().contentsMargins().left() > 0
    assert dialog.stream_tab.layout().contentsMargins().right() > 0
    assert dialog.debug_tab_content.layout().contentsMargins().top() > 0
    assert dialog.debug_tab_content.layout().contentsMargins().left() > 0
    assert dialog.debug_tab_content.layout().contentsMargins().right() > 0
    assert dialog.droplet_tab.isAncestorOf(dialog.start_pressure_spin) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.num_pressure_tests_spin) is True
    assert dialog.droplet_standard_workflow_widget.isAncestorOf(dialog.prime_head_button)
    assert dialog.droplet_standard_workflow_widget.isAncestorOf(dialog.calibrate_all_button)
    assert dialog.droplet_standard_workflow_widget.isAncestorOf(
        dialog.calibrate_all_pressure_mode_combo
    )
    assert dialog.stream_tab.isAncestorOf(dialog.start_pressure_spin) is False
    assert dialog.stream_tab.isAncestorOf(dialog.num_pressure_tests_spin) is False
    assert dialog.stream_standard_workflow_widget.isAncestorOf(
        dialog.prime_head_stream_button
    )
    assert dialog.stream_standard_workflow_widget.isAncestorOf(
        dialog.calibrate_all_stream_button
    )
    assert dialog.stream_tab.isAncestorOf(dialog.calibrate_online_stream_button) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.calibrate_online_stream_button) is False
    assert dialog.acquisition_controls_section.isAncestorOf(dialog.flash_delay_spinbox) is True
    assert dialog.acquisition_controls_section.isAncestorOf(dialog.print_pulse_width_spinbox) is False
    assert dialog.printing_controls_section.isAncestorOf(dialog.print_pulse_width_spinbox) is True
    assert dialog.printing_controls_section.isAncestorOf(dialog.refuel_pulse_width_spinbox) is True
    assert dialog.acquisition_controls_section.isAncestorOf(dialog.flash_button) is True
    assert dialog.debug_tab.isAncestorOf(dialog.flash_button) is False
    assert dialog.debug_tab.isAncestorOf(dialog.flash_duration_spinbox) is True
    assert dialog.debug_tab.isAncestorOf(dialog.calibrate_timecourse_button) is True
    assert dialog.debug_tab.isAncestorOf(dialog.stream_capture_group) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.calib_group) is False
    assert dialog.stream_tab.isAncestorOf(dialog.stream_calib_group) is False
    assert dialog.summary_toolbar.indexOf(dialog.summary_count_label) == -1
    assert dialog.summary_group.isAncestorOf(dialog.summary_count_label) is True
    assert dialog.bridge_group.isAncestorOf(dialog.bridge_preview_btn) is False
    assert dialog.bridge_group.isAncestorOf(dialog.bridge_reagent_label) is False
    assert dialog.bridge_group.isAncestorOf(dialog.bridge_design_targets_label) is False
    assert dialog.bridge_group.isAncestorOf(dialog.bridge_design_stock_label) is False
    assert dialog.bridge_group.isAncestorOf(dialog.bridge_design_dv_label) is True
    droplet_header = dialog.droplet_tab.layout().itemAt(0).widget()
    stream_header = dialog.stream_tab.layout().itemAt(0).widget()
    assert droplet_header.layout().count() == 3
    assert stream_header.layout().count() == 3
    assert droplet_header.layout().itemAt(1).widget().text() == "Standard Workflow"
    assert stream_header.layout().itemAt(1).widget().text() == "Standard Workflow"
    assert dialog.info_panel.sizePolicy().horizontalPolicy() == calibration_view.QtWidgets.QSizePolicy.Fixed
    assert dialog.info_panel_scroll.sizePolicy().horizontalPolicy() == calibration_view.QtWidgets.QSizePolicy.Fixed
    assert dialog.control_panel.sizePolicy().horizontalPolicy() == calibration_view.QtWidgets.QSizePolicy.Ignored
    assert dialog.control_panel_scroll.sizePolicy().horizontalPolicy() == calibration_view.QtWidgets.QSizePolicy.Fixed
    assert dialog.analysis_panel.sizePolicy().horizontalPolicy() == calibration_view.QtWidgets.QSizePolicy.Expanding
    assert dialog.analysis_panel.minimumWidth() >= 560
    assert dialog.control_panel_scroll.maximumWidth() <= 460
    assert dialog.info_panel.maximumWidth() >= dialog.control_panel_scroll.maximumWidth()
    assert dialog.summary_table.minimumHeight() >= 280
    assert dialog.bridge_table.minimumHeight() >= 220
    assert not hasattr(dialog, "stage_table")
    assert dialog.status_group.findChildren(calibration_view.QtWidgets.QTableWidget) == []
    assert dialog.flash_button.minimumHeight() >= 32
    assert dialog.calibrate_all_button.minimumHeight() >= 32
    assert dialog.memory_recommendation_apply_btn.minimumHeight() >= 32
    assert dialog.load_selected_button.minimumHeight() >= 32
    assert not hasattr(dialog, "calibrate_prebreakup_button")
    assert not hasattr(dialog, "acquire_prebreakup_dataset_button")
    assert not hasattr(dialog, "prebreakup_step_spin")
    assert not hasattr(dialog, "prebreakup_dataset_plan_edit")

    dialog.deleteLater()


def test_real_dialog_quick_controls_start_collapsed_and_remember_last_state(monkeypatch, qapp):
    main_window = SimpleNamespace(color_dict={})
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp, main_window=main_window)

    assert dialog.acquisition_controls_toggle.isChecked() is False
    assert dialog.acquisition_controls_content.isHidden() is True

    dialog.acquisition_controls_toggle.click()
    qapp.processEvents()

    assert dialog.acquisition_controls_toggle.isChecked() is True
    assert dialog.acquisition_controls_content.isHidden() is False
    assert getattr(main_window, "_droplet_imaging_quick_controls_expanded") is True

    dialog.deleteLater()
    qapp.processEvents()

    reopened = _build_real_dialog_for_layout(
        monkeypatch,
        qapp,
        reset_quick_controls=False,
        main_window=main_window,
    )

    assert reopened.acquisition_controls_toggle.isChecked() is True
    assert reopened.acquisition_controls_content.isHidden() is False

    reopened.deleteLater()


def test_real_dialog_printing_controls_start_expanded_and_remember_last_state(monkeypatch, qapp):
    main_window = SimpleNamespace(color_dict={})
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp, main_window=main_window)

    assert dialog.printing_controls_toggle.isChecked() is True
    assert dialog.printing_controls_content.isHidden() is False

    dialog.printing_controls_toggle.click()
    qapp.processEvents()

    assert dialog.printing_controls_toggle.isChecked() is False
    assert dialog.printing_controls_content.isHidden() is True
    assert getattr(main_window, "_droplet_imaging_printing_controls_expanded") is False

    dialog.deleteLater()
    qapp.processEvents()

    reopened = _build_real_dialog_for_layout(
        monkeypatch,
        qapp,
        reset_quick_controls=False,
        main_window=main_window,
    )

    assert reopened.printing_controls_toggle.isChecked() is False
    assert reopened.printing_controls_content.isHidden() is True

    reopened.deleteLater()


def test_real_dialog_live_pressure_starts_expanded_and_remembers_last_state(monkeypatch, qapp):
    main_window = SimpleNamespace(color_dict={})
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp, main_window=main_window)

    assert dialog.live_pressure_toggle.isChecked() is True
    assert dialog.live_pressure_content.isHidden() is False

    dialog.live_pressure_toggle.click()
    qapp.processEvents()

    assert dialog.live_pressure_toggle.isChecked() is False
    assert dialog.live_pressure_content.isHidden() is True
    assert getattr(main_window, "_droplet_imaging_live_pressure_expanded") is False

    dialog.deleteLater()
    qapp.processEvents()
    reopened = _build_real_dialog_for_layout(
        monkeypatch,
        qapp,
        reset_quick_controls=False,
        main_window=main_window,
    )
    assert reopened.live_pressure_toggle.isChecked() is False
    assert reopened.live_pressure_content.isHidden() is True
    reopened.deleteLater()


def test_real_dialog_info_panel_sections_remember_last_state(monkeypatch, qapp):
    main_window = SimpleNamespace(color_dict={})
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp, main_window=main_window)

    assert dialog.recommendation_section_toggle.isChecked() is False
    assert dialog.machine_position_section_toggle.isChecked() is False

    dialog.recommendation_section_toggle.click()
    dialog.machine_position_section_toggle.click()
    dialog.summary_section_toggle.click()
    qapp.processEvents()

    stored = getattr(main_window, "_droplet_imaging_info_panel_sections_expanded")
    assert stored["recommendation"] is True
    assert stored["machine_position"] is True
    assert stored["summary"] is False

    dialog.deleteLater()
    qapp.processEvents()

    reopened = _build_real_dialog_for_layout(
        monkeypatch,
        qapp,
        reset_quick_controls=False,
        main_window=main_window,
    )

    assert reopened.recommendation_section_toggle.isChecked() is True
    assert reopened.machine_position_section_toggle.isChecked() is True
    assert reopened.summary_section_toggle.isChecked() is False
    assert reopened.recommendation_section_content.isHidden() is False
    assert reopened.machine_position_section_content.isHidden() is False
    assert reopened.summary_section_content.isHidden() is True

    reopened.deleteLater()


def test_real_dialog_creates_duplicate_shared_buttons_for_droplet_and_stream_tabs(monkeypatch, qapp):
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp)

    assert dialog.droplet_tab.isAncestorOf(dialog.prime_head_button) is True
    assert dialog.stream_tab.isAncestorOf(dialog.prime_head_stream_button) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.calibrate_nozzle_button) is True
    assert dialog.stream_tab.isAncestorOf(dialog.calibrate_nozzle_stream_button) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.calibrate_focus_button) is True
    assert dialog.stream_tab.isAncestorOf(dialog.calibrate_focus_stream_button) is True
    assert dialog.droplet_tab.isAncestorOf(dialog.calibrate_emergence_button) is True
    assert dialog.stream_tab.isAncestorOf(dialog.calibrate_emergence_stream_button) is True
    assert dialog.prime_head_button.text() == dialog.prime_head_stream_button.text()
    assert dialog.calibrate_nozzle_button.text() == dialog.calibrate_nozzle_stream_button.text()
    assert dialog.calibrate_focus_button.text() == dialog.calibrate_focus_stream_button.text()
    assert dialog.calibrate_emergence_button.text() == dialog.calibrate_emergence_stream_button.text()

    dialog.deleteLater()


def test_calibration_window_size_and_panel_widths_are_screen_aware_and_cached(
    monkeypatch,
    qapp,
):
    assert calibration_view._calibration_dialog_target_size(
        calibration_view.QtCore.QRect(0, 0, 1920, 1080)
    ) == (1800, 1000)
    assert calibration_view._calibration_dialog_target_size(
        calibration_view.QtCore.QRect(0, 0, 1600, 900)
    ) == (1504, 846)
    assert calibration_view._calibration_dialog_target_size(None) == (1600, 1000)
    assert calibration_view._calibration_panel_widths(1764) == (441, 700)
    assert calibration_view._calibration_panel_widths(1564) == (391, 613)
    assert 1764 - sum(calibration_view._calibration_panel_widths(1764)) == 623

    dialog = _build_real_dialog_for_layout(monkeypatch, qapp)
    dialog.resize(1800, 1000)
    dialog._last_panel_widths = None
    assert dialog._set_equal_panel_widths() is True
    assert dialog.control_panel_scroll.maximumWidth() == 441
    assert dialog.info_panel_scroll.maximumWidth() == 700
    assert dialog.analysis_panel.minimumWidth() == 560
    assert dialog._last_panel_widths == (441, 700)
    assert dialog._set_equal_panel_widths() is False
    assert dialog.summary_result_set_combo.minimumWidth() == 220
    assert (
        dialog.summary_result_set_combo.sizePolicy().horizontalPolicy()
        == calibration_view.QtWidgets.QSizePolicy.Expanding
    )
    result_set_layout_index = dialog.summary_toolbar.indexOf(
        dialog.summary_result_set_combo
    )
    assert dialog.summary_toolbar.stretch(result_set_layout_index) == 1
    assert (
        dialog.summary_result_set_combo.toolTip()
        == dialog.summary_result_set_combo.currentText()
    )
    dialog.show()
    qapp.processEvents()
    assert dialog.summary_table.horizontalScrollBar().isVisible() is False
    dialog.deleteLater()


def test_individual_calibration_steps_start_collapsed_and_expand_independently(
    monkeypatch,
    qapp,
):
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp)

    assert dialog.droplet_individual_steps_toggle.isChecked() is False
    assert dialog.droplet_individual_steps_content.isHidden() is True
    assert dialog.stream_individual_steps_toggle.isChecked() is False
    assert dialog.stream_individual_steps_content.isHidden() is True

    droplet_buttons = (
        dialog.calibrate_nozzle_button,
        dialog.calibrate_focus_button,
        dialog.calibrate_emergence_button,
        dialog.calibrate_pressure_scan_button,
        dialog.find_single_pressure_button,
        dialog.scan_trajectory_button,
        dialog.calibrate_pressure_sweep_button,
        dialog.calibrate_characterization_button,
    )
    stream_buttons = (
        dialog.calibrate_nozzle_stream_button,
        dialog.calibrate_focus_stream_button,
        dialog.calibrate_emergence_stream_button,
        dialog.calibrate_online_stream_button,
    )
    assert all(
        dialog.droplet_individual_steps_content.isAncestorOf(button)
        for button in droplet_buttons
    )
    assert all(
        dialog.stream_individual_steps_content.isAncestorOf(button)
        for button in stream_buttons
    )
    assert [
        dialog.calibrate_all_pressure_mode_combo.itemData(index)
        for index in range(dialog.calibrate_all_pressure_mode_combo.count())
    ] == ["band", "single_candidate"]
    assert dialog.calibrate_all_pressure_mode_combo.currentData() == "band"

    dialog.droplet_individual_steps_toggle.click()
    qapp.processEvents()

    assert dialog.droplet_individual_steps_content.isHidden() is False
    assert dialog.stream_individual_steps_content.isHidden() is True

    dialog.stream_individual_steps_toggle.click()
    qapp.processEvents()

    assert dialog.droplet_individual_steps_content.isHidden() is False
    assert dialog.stream_individual_steps_content.isHidden() is False
    dialog.deleteLater()


def test_compact_workflows_keep_live_pressure_chart_in_initial_viewport(monkeypatch, qapp):
    dialog = _build_real_dialog_for_layout(monkeypatch, qapp)
    dialog.resize(1600, 1000)
    dialog.show()
    for _ in range(3):
        qapp.processEvents()

    scroll = dialog.control_panel_scroll
    viewport = scroll.viewport()
    scroll.verticalScrollBar().setValue(0)

    for tab in (dialog.droplet_tab, dialog.stream_tab):
        dialog.calibration_tabs.setCurrentWidget(tab)
        for _ in range(3):
            qapp.processEvents()
        chart_top = dialog.live_pressure_chart_view.mapTo(
            viewport,
            calibration_view.QtCore.QPoint(0, 0),
        ).y()
        chart_bottom = chart_top + dialog.live_pressure_chart_view.height()
        assert chart_top >= 0
        assert chart_bottom <= viewport.height()

    dialog.calibration_tabs.setCurrentWidget(dialog.droplet_tab)
    qapp.processEvents()
    collapsed_height = dialog.calibration_tabs.height()
    dialog.droplet_individual_steps_toggle.click()
    for _ in range(3):
        qapp.processEvents()
    last_step_bottom = dialog.calibrate_characterization_button.mapTo(
        dialog.droplet_tab,
        calibration_view.QtCore.QPoint(0, 0),
    ).y() + dialog.calibrate_characterization_button.height()
    assert dialog.calibration_tabs.height() > collapsed_height
    assert last_step_bottom <= dialog.droplet_tab.height()

    dialog.droplet_individual_steps_toggle.click()
    for _ in range(3):
        qapp.processEvents()
    assert dialog.droplet_individual_steps_content.isHidden()
    assert dialog.calibration_tabs.height() == collapsed_height

    for tab in (dialog.debug_tab, dialog.optics_tab):
        dialog.calibration_tabs.setCurrentWidget(tab)
        qapp.processEvents()
        assert (
            dialog.calibration_tabs.sizePolicy().verticalPolicy()
            == calibration_view.QtWidgets.QSizePolicy.Expanding
        )
        assert dialog.calibration_tabs.maximumHeight() == 16777215

    dialog.calibration_tabs.setCurrentWidget(dialog.droplet_tab)
    qapp.processEvents()
    assert (
        dialog.calibration_tabs.sizePolicy().verticalPolicy()
        == calibration_view.QtWidgets.QSizePolicy.Fixed
    )

    dialog.close()
    qapp.processEvents()
