from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDialogButtonBox

from tests.calibration_test_utils import SignalStub, ensure_calibration_import_stubs


ensure_calibration_import_stubs()

import CalibrationClasses.View as calibration_view
from CalibrationClasses.Model import CalibrationManager
from CalibrationClasses.View import DropletImagingDialog
from CalibrationResultGrouping import (
    build_characterization_source_reference,
    enrich_characterization_result_sets,
)


DARK_BLUE = "#063f99"
DARK_RED = "#8a0303"


def _assert_plain_colored_surface(style, color):
    assert f"background-color: {color}" in style
    assert "color: white" in style
    assert "border:" not in style
    assert "font-weight" not in style


def _make_run(
    run_id,
    *,
    stock="Water",
    sweep_entries=None,
    search_entries=None,
    recheck_entries=None,
    stream_entries=None,
    trajectory_result=None,
):
    steps = {
        "pressure_trajectory": [],
        "pressure_sweep_characterization": [],
        "droplet_recheck": [],
        "droplet_search": [],
        "online_stream_calibration": [],
    }
    if trajectory_result is not None:
        steps["pressure_trajectory"].append(
            {
                "timestamp": "2026-03-17T10:59:00Z",
                "result": dict(trajectory_result),
            }
        )

    for entry in sweep_entries or []:
        steps["pressure_sweep_characterization"].append(
            {
                "timestamp": entry.get("timestamp"),
                "settings": {"print_width": entry.get("pw_us")},
                "result": {
                    "nozzle_center_px": entry.get("nozzle_center_px"),
                    "nozzle_center_machine": entry.get("nozzle_center_machine"),
                    "emergence_time_us": entry.get("emergence_time_us"),
                    "pressures": [
                        {
                            "pressure": entry.get("pressure_psi"),
                            "delay_us": entry.get("delay_us"),
                            "mean_position_machine": entry.get("mean_position_machine"),
                            "nominal_delay_us": entry.get("nominal_delay_us"),
                            "nominal_target_xyz": entry.get("nominal_target_xyz"),
                            "vec_steps_per_s": entry.get("vec_steps_per_s"),
                            "vx_px_per_us": entry.get("vx_px_per_us"),
                            "vy_px_per_us": entry.get("vy_px_per_us"),
                            "mean_volume": entry.get("mean_nL"),
                            "cv_volume_percent": entry.get("cv_pct"),
                            "valid": entry.get("valid", True),
                            "invalid_reason": entry.get("invalid_reason"),
                        }
                    ]
                },
            }
        )

    for entry in recheck_entries or []:
        steps["droplet_recheck"].append(
            {
                "timestamp": entry.get("timestamp"),
                "settings": {"print_width": entry.get("pw_us")},
                "result": {
                    "recheck": True,
                    "recheck_source": entry.get("recheck_source"),
                    "recheck_root_source": entry.get("recheck_root_source"),
                    "nozzle_center_px": entry.get("nozzle_center_px"),
                    "nozzle_center_machine": entry.get("nozzle_center_machine"),
                    "emergence_time_us": entry.get("emergence_time_us"),
                    "pressures": [
                        {
                            "pressure": entry.get("pressure_psi"),
                            "print_pulse_width_us": entry.get("pw_us"),
                            "delay_us": entry.get("delay_us"),
                            "mean_position_machine": entry.get("mean_position_machine"),
                            "nominal_delay_us": entry.get("nominal_delay_us"),
                            "nominal_target_xyz": entry.get("nominal_target_xyz"),
                            "vec_steps_per_s": entry.get("vec_steps_per_s"),
                            "vx_px_per_us": entry.get("vx_px_per_us"),
                            "vy_px_per_us": entry.get("vy_px_per_us"),
                            "mean_volume": entry.get("mean_nL"),
                            "cv_volume_percent": entry.get("cv_pct"),
                            "valid": entry.get("valid", True),
                            "invalid_reason": entry.get("invalid_reason"),
                            "recheck_source": entry.get("recheck_source"),
                            "recheck_root_source": entry.get("recheck_root_source"),
                            "reference_mean_volume_nL": entry.get("reference_mean_volume_nL"),
                            "volume_delta_nL": entry.get("volume_delta_nL"),
                            "volume_delta_percent": entry.get("volume_delta_percent"),
                            "quality_warning": entry.get("quality_warning"),
                            "quality_warnings": list(entry.get("quality_warnings") or []),
                            "circularity_warning": entry.get("circularity_warning"),
                            "circularity_min": entry.get("circularity_min"),
                            "circularity_mean": entry.get("circularity_mean"),
                            "circularity_warning_threshold": entry.get("circularity_warning_threshold"),
                        }
                    ],
                },
            }
        )

    for entry in search_entries or []:
        steps["droplet_search"].append(
            {
                "timestamp": entry.get("timestamp"),
                "settings": {
                    "print_width": entry.get("pw_us"),
                    "print_pressure": entry.get("pressure_psi"),
                },
                "result": {
                    "pressure": entry.get("pressure_psi"),
                    "mean_volume": entry.get("mean_nL"),
                    "cv_volume_percent": entry.get("cv_pct"),
                    "valid": entry.get("valid", True),
                    "invalid_reason": entry.get("invalid_reason"),
                    "print_pulse_width_us": entry.get("pw_us"),
                },
            }
        )

    for entry in stream_entries or []:
        tail_phase = {
            "status": entry.get("tail_phase_status", "captured"),
        }
        if entry.get("termination_reason") is not None:
            tail_phase["termination_reason"] = entry.get("termination_reason")
        steps["online_stream_calibration"].append(
            {
                "timestamp": entry.get("timestamp"),
                "settings": {
                    "print_width": entry.get("pw_us"),
                    "print_pressure": entry.get("pressure_psi"),
                },
                "result": {
                    "condition": {
                        "print_pressure_psi": entry.get("pressure_psi"),
                        "print_pulse_width_us": entry.get("pw_us"),
                    },
                    "flow_phase": {
                        "fit_status": entry.get("flow_fit_status"),
                    },
                    "tail_phase": tail_phase,
                    "predicted_stream_duration_us": entry.get("predicted_stream_duration_us"),
                    "predicted_volume_nl": entry.get(
                        "predicted_volume_nl",
                        entry.get("mean_nL"),
                    ),
                    "warnings": list(entry.get("warnings") or []),
                },
            }
        )

    return {
        "run_id": run_id,
        "stock_solution": stock,
        "steps": steps,
    }


def _build_experiment_model(current_stock, *, current_mode="droplet"):
    default_volume = 60.0 if str(current_mode or "").lower() == "stream" else 9.0
    state = {
        "droplet_nL": float(default_volume),
        "fill_droplet_nL": float(default_volume),
        "printing_mode": str(current_mode),
        "stock_concentration": 2.5,
        "units": "mg/mL",
        "applied_record": None,
        "metadata": {
            "fill_droplet_volume_nL": float(default_volume),
            "fill_printing_mode": str(current_mode),
        },
    }

    def _find_option_by_reagent_name(reagent):
        if not reagent:
            return None
        return (
            (str(reagent).lower(), None),
            SimpleNamespace(
                droplet_nL=float(state["droplet_nL"]),
                printing_mode=str(state["printing_mode"]),
            ),
        )

    def _find_key_for_reagent(reagent):
        if not reagent:
            raise ValueError("missing reagent")
        return (str(reagent).lower(), None)

    def _get_plan_for_key(_key):
        return {
            "n_stocks": 1,
            "stocks": [
                {
                    "stock_concentration": float(state["stock_concentration"]),
                    "units": str(state["units"]),
                    "droplet_volume_nL": float(state["droplet_nL"]),
                    "printing_mode": str(state["printing_mode"]),
                }
            ],
        }

    def _preview_requantized_for_option(_key, new_droplet_nL, *, quantum=0.1):
        new_droplet_nL = float(new_droplet_nL)
        return {
            "ok": True,
            "n_stocks": 1,
            "new_droplet_nL": new_droplet_nL,
            "rows": [
                {
                    "target_final": 1.0,
                    "achieved_final": 1.0,
                    "error": 0.0,
                    "drops": 1,
                    "delta_per_drop": quantum,
                    "printed_nL_new": new_droplet_nL,
                    "printed_nL_shift": new_droplet_nL - float(state["droplet_nL"]),
                    "units": str(state["units"]),
                }
            ],
        }

    def _store_applied_record(new_volume_nL, kwargs, *, is_fill=False):
        applied = dict(kwargs.get("applied_calibration") or {})
        if not applied:
            return
        mode = str(
            kwargs.get("printing_mode")
            or applied.get("printing_mode")
            or state["printing_mode"]
        )
        state["applied_record"] = {
            "stock_id": str(current_stock),
            "printer_head_id": "head-1",
            "printing_mode": mode,
            "original_printing_mode": str(applied.get("original_printing_mode") or current_mode),
            "applied_printing_mode": str(applied.get("applied_printing_mode") or mode),
            "factor_name": "Fill" if is_fill else str(current_stock).lower(),
            "option_name": "",
            "is_fill": bool(is_fill),
            "measured_volume_nL": float(applied.get("measured_volume_nL", new_volume_nL)),
            "applied_design_volume_nL": float(new_volume_nL),
            "pw_us": applied.get("pw_us"),
            "pressure_psi": applied.get("pressure_psi"),
            "run_id": applied.get("run_id"),
            "phase": applied.get("phase"),
            "timestamp": applied.get("timestamp"),
            "source_row_fingerprint": applied.get("source_row_fingerprint"),
            "recorded_at": "2026-03-18T09:05:00Z",
        }

    def _apply_droplet_volume_for_option(_factor_name, _option_name, new_droplet_nL, **_kwargs):
        state["droplet_nL"] = float(new_droplet_nL)
        state["printing_mode"] = str(_kwargs.get("printing_mode") or state["printing_mode"])
        _store_applied_record(new_droplet_nL, _kwargs, is_fill=False)
        return {"new_droplet_nL": float(new_droplet_nL)}

    def _preview_fill_requantized(new_fill_droplet_nL):
        new_fill_droplet_nL = float(new_fill_droplet_nL)
        return {
            "ok": True,
            "is_fill": True,
            "rows": [
                {
                    "printed_nL_new": new_fill_droplet_nL,
                    "printed_nL_shift": new_fill_droplet_nL - float(state["fill_droplet_nL"]),
                }
            ],
            "total_drops_old": 1,
            "total_drops_new": 1,
            "total_drops_delta": 0,
            "new_fill_droplet_nL": new_fill_droplet_nL,
        }

    def _apply_fill_droplet_volume(new_fill_droplet_nL, **_kwargs):
        state["fill_droplet_nL"] = float(new_fill_droplet_nL)
        state["metadata"]["fill_droplet_volume_nL"] = float(new_fill_droplet_nL)
        state["printing_mode"] = str(_kwargs.get("printing_mode") or state["printing_mode"])
        state["metadata"]["fill_printing_mode"] = state["printing_mode"]
        _store_applied_record(new_fill_droplet_nL, _kwargs, is_fill=True)
        return {
            "new_fill_nL": float(new_fill_droplet_nL),
            "total_drops_old": 1,
            "total_drops_new": 1,
            "total_drops_delta": 0,
        }

    def _get_applied_imaging_calibration(**_kwargs):
        record = state.get("applied_record")
        return dict(record) if isinstance(record, dict) else None

    return SimpleNamespace(
        metadata=state["metadata"],
        get_fill_reagent_name=lambda: "Fill",
        find_option_by_reagent_name=_find_option_by_reagent_name,
        find_key_for_reagent=_find_key_for_reagent,
        get_execution_plan_snapshot=lambda: None,
        get_calibration_application_eligibility=lambda **_kwargs: {
            "ok": True,
            "code": "mutable_design",
            "message": "This calibration result may be applied to the experiment design.",
            "stock_id": str(current_stock),
        },
        get_plan_for_key=_get_plan_for_key,
        preview_requantized_for_option=_preview_requantized_for_option,
        apply_droplet_volume_for_option=_apply_droplet_volume_for_option,
        preview_fill_requantized=_preview_fill_requantized,
        apply_fill_droplet_volume=_apply_fill_droplet_volume,
        get_applied_imaging_calibration=_get_applied_imaging_calibration,
    )

def _install_volume_warning_result(experiment_model, volume_warning, *, audit_status=None):
    normal_preview = experiment_model.preview_requantized_for_option
    normal_apply = experiment_model.apply_droplet_volume_for_option
    fill_preview = experiment_model.preview_fill_requantized
    fill_apply = experiment_model.apply_fill_droplet_volume

    def _normal_preview(key, new_volume_nL, **kwargs):
        result = normal_preview(
            key,
            new_volume_nL,
            quantum=kwargs.get("quantum", 0.1),
        )
        result["volume_warning"] = volume_warning
        return result

    def _normal_apply(*args, **kwargs):
        result = normal_apply(*args, **kwargs)
        result["volume_warning"] = volume_warning
        if audit_status is not None:
            result["volume_warning_audit_status"] = audit_status
        return result

    def _fill_preview(*args, **kwargs):
        result = fill_preview(*args, **kwargs)
        result["volume_warning"] = volume_warning
        return result

    def _fill_apply(*args, **kwargs):
        result = fill_apply(*args, **kwargs)
        result["volume_warning"] = volume_warning
        if audit_status is not None:
            result["volume_warning_audit_status"] = audit_status
        return result

    experiment_model.preview_requantized_for_option = _normal_preview
    experiment_model.apply_droplet_volume_for_option = _normal_apply
    experiment_model.preview_fill_requantized = _fill_preview
    experiment_model.apply_fill_droplet_volume = _fill_apply
    return experiment_model


def _volume_warning_fixture():
    return {
        "code": "calibration_volume_tolerance_exceeded",
        "target_printed_volume_nL": 240.0,
        "design_optimization_tolerance_nL": 0.0,
        "warning_threshold_nL": 240.0,
        "final_reaction_volume_nL": 5000.0,
        "affected_row_count": 2,
        "max_total_volume_nL": 4000.0,
        "max_excess_nL": 3760.0,
        "affected_rows": [
            {
                "row_id": "A1",
                "well_id": "A1",
                "reaction_id": "R1",
                "total_volume_nL": 1000.0,
                "excess_nL": 760.0,
                "exceeds_final_reaction_volume": False,
            },
            {
                "row_id": "B2",
                "well_id": "B2",
                "reaction_id": "R2",
                "total_volume_nL": 4000.0,
                "excess_nL": 3760.0,
                "exceeds_final_reaction_volume": False,
            },
        ],
    }



def _build_model_and_manager(
    tmp_path,
    runs,
    *,
    current_stock="Water",
    current_mode="droplet",
    active_run_id=None,
    experiment_model=None,
):
    if experiment_model is None:
        experiment_model = _build_experiment_model(current_stock, current_mode=current_mode)
    experiment_model.calibration_file_path = str(tmp_path / "calibration.json")
    experiment_model.get_calibration_file_path = lambda: str(tmp_path / "calibration.json")
    printer_head_mode = {"value": str(current_mode)}

    def _set_printer_head_mode(mode):
        printer_head_mode["value"] = str(mode)

    printer_head = SimpleNamespace(
        get_stock_solution=lambda: current_stock,
        get_reagent_name=lambda: current_stock,
        get_printing_mode=lambda: printer_head_mode["value"],
        set_printing_mode=_set_printer_head_mode,
        printing_mode=str(current_mode),
        serial="head-1",
    )
    rack_model = SimpleNamespace(get_gripper_printer_head=lambda: printer_head)
    model = SimpleNamespace(
        machine_state_updated=SignalStub(),
        experiment_model=experiment_model,
        rack_model=rack_model,
    )
    manager = CalibrationManager(model)
    manager.ensure_loaded = lambda: None
    manager._emit_readiness = lambda: None
    manager.data = {"runs": list(runs)}
    manager._run_id = active_run_id
    model.calibration_manager = manager
    return model, manager


def _build_dialog(
    monkeypatch,
    qapp,
    tmp_path,
    runs,
    *,
    current_stock="Water",
    current_mode="droplet",
    active_run_id=None,
    main_window=None,
    experiment_model=None,
    post_apply_manual_refuel_check_callback=None,
    refuel_preflight=None,
):
    for method_name in (
        "setup_shortcuts",
        "start_droplet_camera",
        "set_exposure_time",
        "set_flash_delay",
        "set_flash_duration",
        "set_imaging_droplets",
        "set_start_pressure",
        "set_num_pressure_tests",
        "refresh_calibration_memory_recommendation",
        "_refresh_manual_control_lock_state",
    ):
        monkeypatch.setattr(DropletImagingDialog, method_name, lambda self, *args, **kwargs: None)

    model, manager = _build_model_and_manager(
        tmp_path,
        runs,
        current_stock=current_stock,
        current_mode=current_mode,
        active_run_id=active_run_id,
        experiment_model=experiment_model,
    )
    model.droplet_camera_model = SimpleNamespace(
        flash_duration=1000,
        flash_delay=2000,
        num_droplets=1,
        exposure_time=5000,
        droplet_image_updated=SignalStub(),
        flash_signal=SignalStub(),
    )
    model.machine_model = SimpleNamespace(
        get_print_pressure_bounds=lambda: (0.10, 5.00),
        get_print_pulse_width=lambda: 1400,
        get_current_print_pressure=lambda: 0.80,
    )

    controller = SimpleNamespace(
        start_read_camera=lambda: None,
        stop_read_camera=lambda: None,
        stop_droplet_camera=lambda: None,
        set_droplet_capture_profile=lambda *args, **kwargs: None,
        set_command_dispatch_interval=lambda *args, **kwargs: None,
        disable_print_profile=lambda: None,
        get_print_array_refuel_check_preflight=Mock(
            return_value=refuel_preflight or {"ok": True, "code": "not_required", "message": ""}
        ),
    )
    if main_window is None:
        main_window = SimpleNamespace(color_dict={})
    dialog = DropletImagingDialog(
        main_window,
        model,
        controller,
        post_apply_manual_refuel_check_callback=post_apply_manual_refuel_check_callback,
    )
    dialog.activate_session()
    qapp.processEvents()
    dialog._bridge_refresh_design_labels()
    return dialog, manager


def _visible_summary_rows(dialog):
    rows = []
    proxy = dialog.summary_table_proxy_model
    for row in range(proxy.rowCount()):
        source_index = proxy.mapToSource(proxy.index(row, 0))
        rows.append(dialog.summary_table_model.raw_row_at(source_index.row()))
    return rows


def _select_visible_row(dialog, row):
    dialog.summary_table.selectRow(row)


def test_in_progress_result_is_visible_but_all_actions_remain_blocked(
    monkeypatch, qapp, tmp_path
):
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        [],
        active_run_id="run_live",
    )
    live_row = {
        "calibration_session_id": "run_live",
        "source_run_id": "run_live",
        "run_id": "run_live",
        "run_no": 1,
        "is_focus_run": True,
        "phase": "sweep",
        "phase_label": "Sweep",
        "timestamp": "2026-08-16T10:00:00Z",
        "timestamp_display": "2026-08-16 10:00:00",
        "pw_us": 1400,
        "pressure_psi": 1.25,
        "mean_nL": 9.75,
        "cv_pct": 3.5,
        "valid": True,
        "row_state": "in_progress",
        "application_eligible": False,
        "process_run_id": "process-live",
        "update_id": "update-live",
        "update_index": 1,
        "display_row_id": "process-live:update-live:0",
    }
    manager.get_characterization_summary_rows = lambda: [dict(live_row)]
    manager.get_characterization_history_snapshot = lambda: {
        "rows": [],
        "issues": [],
        "diagnostics": {},
    }

    dialog.populate_summary_table()
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    status_column = dialog.summary_table_model.column_index("status_label")
    status_index = dialog.summary_table_proxy_model.index(0, status_column)
    assert status_index.data(Qt.DisplayRole) == "In progress — Valid"
    assert "canonical update" in status_index.data(Qt.ToolTipRole)
    assert dialog.load_selected_button.isEnabled() is False
    assert "still in progress" in dialog.load_selected_button.toolTip()
    assert dialog.recheck_selected_button.isEnabled() is False
    assert dialog.bridge_table.rowCount() == 0
    assert "still in progress" in dialog.bridge_status_label.text()
    assert "In-progress result" in dialog.summary_detail_status_label.text()

    history = dialog.open_characterization_history_dialog()
    assert history.history_table_model.rowCount() == 0
    history.close()
    dialog.deleteLater()


class _FakeCloseEvent:
    def __init__(self):
        self.accepted = False
        self.ignored = False

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.ignored = True


def test_pressure_sweep_summary_rows_enrich_metadata_and_format_timestamps(tmp_path):
    runs = [
        _make_run(
            "run_a",
            sweep_entries=[
                {
                    "timestamp": "2026-03-17T11:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 9.8,
                    "cv_pct": 4.2,
                    "valid": True,
                }
            ],
        ),
        _make_run(
            "run_b",
            search_entries=[
                {
                    "timestamp": "bad-ts",
                    "pw_us": 1500,
                    "pressure_psi": 1.55,
                    "mean_nL": 10.4,
                    "cv_pct": 6.1,
                    "valid": False,
                    "invalid_reason": "ratio_limit",
                }
            ],
        ),
        _make_run(
            "run_c",
            sweep_entries=[
                {
                    "timestamp": None,
                    "pw_us": 1600,
                    "pressure_psi": 1.80,
                    "mean_nL": 11.0,
                    "cv_pct": 3.5,
                    "valid": True,
                }
            ],
        ),
    ]
    _model, manager = _build_model_and_manager(tmp_path, runs, active_run_id="run_b")

    rows = manager.get_pressure_sweep_summary_rows()
    by_run = {row["run_id"]: row for row in rows}

    assert by_run["run_a"]["phase"] == "sweep"
    assert by_run["run_a"]["phase_label"] == "Sweep"
    assert by_run["run_a"]["timestamp_display"] == "2026-03-17 11:00:00"
    assert by_run["run_b"]["phase"] == "search"
    assert by_run["run_b"]["phase_label"] == "Search"
    assert by_run["run_b"]["timestamp_display"] == "bad-ts"
    assert by_run["run_b"]["invalid_reason"] == "ratio_limit"
    assert by_run["run_b"]["is_focus_run"] is True
    assert by_run["run_c"]["timestamp_display"] == "Unknown"


def test_pressure_sweep_summary_rows_carry_recheck_context_and_recover_trajectory(tmp_path):
    trajectory_result = {
        "pressures": [
            {"pressure": 1.0, "fit": {"vx_px_per_us": 0.01, "vy_px_per_us": 0.03}},
            {"pressure": 1.4, "fit": {"vx_px_per_us": 0.03, "vy_px_per_us": 0.07}},
        ],
        "valid_fit_pressures": [1.0, 1.4],
        "nozzle_center_px": [100, 100],
        "emergence_time_us": 4000,
    }
    runs = [
        _make_run(
            "run_a",
            trajectory_result=trajectory_result,
            sweep_entries=[
                {
                    "timestamp": "2026-03-17T11:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "delay_us": 9000,
                    "mean_position_machine": {"X": 1234, "Y": 2000, "Z": 7654},
                    "nominal_target_xyz": [1200, 2000, 7600],
                    "nozzle_center_px": [100, 100],
                    "nozzle_center_machine": {"X": 1000, "Y": 2000, "Z": 9000},
                    "emergence_time_us": 4000,
                    "mean_nL": 9.8,
                    "cv_pct": 4.2,
                    "valid": True,
                }
            ],
        )
    ]
    _model, manager = _build_model_and_manager(tmp_path, runs, active_run_id="run_a")

    row = manager.get_characterization_summary_rows()[0]
    assert row["source_phase_key"] == "pressure_sweep_characterization"
    assert row["delay_us"] == 9000
    assert row["target_xyz"] == [1234, 2000, 7654]

    context, missing = manager.build_droplet_recheck_context(row)

    assert missing == []
    assert context["print_pulse_width_us"] == 1400
    assert context["pressure_psi"] == 1.2
    assert context["target_xyz"] == [1234, 2000, 7654]
    assert context["vx_px_per_us"] == pytest.approx(0.02)
    assert context["vy_px_per_us"] == pytest.approx(0.05)


def test_manual_current_pressure_sweep_search_row_can_be_rechecked(tmp_path):
    runs = [
        {
            "run_id": "run_manual",
            "stock_solution": "Water",
            "steps": {
                "droplet_search": [
                    {
                        "timestamp": "2026-03-17T11:00:00Z",
                        "settings": {"print_width": 1450, "print_pressure": 1.2},
                        "result": {
                            "manual_current": True,
                            "targeting_mode": "manual_current_position",
                            "pressures": [
                                {
                                    "pressure": 1.2,
                                    "print_pulse_width_us": 1450,
                                    "delay_us": 9000,
                                    "mean_position_machine": {"X": 1234, "Y": 2000, "Z": 7654},
                                    "nominal_delay_us": 9000,
                                    "nominal_target_xyz": [1234, 2000, 7654],
                                    "targeting_mode": "manual_current_position",
                                    "mean_volume": 9.8,
                                    "cv_volume_percent": 4.2,
                                    "valid": True,
                                    "manual_current": True,
                                }
                            ],
                        },
                    },
                    {
                        "timestamp": "2026-03-17T11:01:00Z",
                        "settings": {"print_width": 1450, "print_pressure": 1.2},
                        "result": {
                            "manual_current": True,
                            "targeting_mode": "manual_current_position",
                            "pressures": [],
                        },
                    },
                ],
            },
        }
    ]
    _model, manager = _build_model_and_manager(tmp_path, runs, active_run_id="run_manual")

    rows = manager.get_characterization_summary_rows()

    assert len(rows) == 1
    row = rows[0]
    assert row["phase"] == "search"
    assert row["source_phase_key"] == "droplet_search"
    assert row["source_pressure_index"] == 0
    assert row["target_xyz"] == [1234, 2000, 7654]
    assert row["manual_current"] is True
    assert row["targeting_mode"] == "manual_current_position"

    context, missing = manager.build_droplet_recheck_context(row)

    assert missing == []
    assert context["target_xyz"] == [1234, 2000, 7654]
    assert context["print_pulse_width_us"] == 1450
    assert context["pressure_psi"] == 1.2
    assert context["delay_us"] == 9000
    assert context["static_target_context"] is True
    assert context["targeting_mode"] == "manual_current_position"
    assert context["vec_steps_per_s"] is None


def test_recheck_of_recheck_keeps_direct_canonical_audit_and_original_reference_volume(tmp_path):
    _model, manager = _build_model_and_manager(tmp_path, [])
    original = {
        "result_id": "result-sweep",
        "result_sha256": "sha-result-sweep",
        "process_run_id": "process-sweep",
        "update_id": "update-sweep",
        "update_index": 3,
        "update_payload_sha256": "sha-update-sweep",
        "row_ordinal": 2,
        "run_id": "session-1",
        "phase_key": "pressure_sweep_characterization",
        "step_index": 4,
        "pressure_index": 2,
        "mean_volume_nL": 10.0,
        "cv_pct": 2.5,
    }
    selected_recheck = {
        "result_id": "result-recheck-1",
        "result_sha256": "sha-result-recheck-1",
        "process_run_id": "process-recheck-1",
        "update_id": "update-recheck-1",
        "update_index": 0,
        "update_payload_sha256": "sha-update-recheck-1",
        "row_ordinal": 0,
        "source_run_id": "session-1",
        "source_phase_key": "droplet_recheck",
        "source_step_index": 5,
        "source_pressure_index": 0,
        "phase": "recheck",
        "timestamp": "2026-08-17T10:05:00Z",
        "pw_us": 1400,
        "pressure_psi": 0.62,
        "delay_us": 9000,
        "target_xyz": [100, 200, 300],
        "targeting_mode": "manual_current_position",
        "mean_nL": 9.8,
        "cv_pct": 3.0,
        "valid": True,
        "recheck_source": dict(original),
        "recheck_root_source": dict(original),
    }
    manager.resolve_characterization_selection = lambda row: {
        "ok": True,
        "row": dict(row),
        "bundle": {},
    }

    context, missing = manager.build_droplet_recheck_context(selected_recheck)

    assert missing == []
    assert context["source_result"]["result_id"] == "result-recheck-1"
    assert context["source_result"]["process_run_id"] == "process-recheck-1"
    assert context["root_source_result"]["result_id"] == "result-sweep"
    assert context["reference_mean_volume_nL"] == pytest.approx(10.0)


def test_recheck_summary_rows_and_source_filter(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_a",
            sweep_entries=[
                {
                    "timestamp": "2026-03-17T11:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 9.8,
                    "cv_pct": 4.2,
                    "valid": True,
                }
            ],
            recheck_entries=[
                {
                    "timestamp": "2026-03-17T12:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "delay_us": 9200,
                    "mean_position_machine": {"X": 1240, "Y": 2000, "Z": 7600},
                    "nominal_target_xyz": [1240, 2000, 7600],
                    "vec_steps_per_s": [1000.0, 0.0, -5000.0],
                    "nozzle_center_px": [100, 100],
                    "nozzle_center_machine": {"X": 1000, "Y": 2000, "Z": 9000},
                    "emergence_time_us": 4000,
                    "mean_nL": 9.9,
                    "cv_pct": 3.9,
                    "valid": True,
                    "recheck_source": {
                        "run_id": "run_a",
                        "phase_key": "pressure_sweep_characterization",
                        "step_index": 0,
                        "pressure_index": 0,
                    },
                    "recheck_root_source": {
                        "run_id": "run_a",
                        "phase_key": "pressure_sweep_characterization",
                        "step_index": 0,
                        "pressure_index": 0,
                    },
                    "reference_mean_volume_nL": 9.8,
                    "volume_delta_nL": 0.1,
                    "quality_warning": "Recheck droplet circularity was below the recommended threshold; volume was quantified with a low-circularity warning.",
                    "quality_warnings": [
                        "Recheck droplet circularity was below the recommended threshold; volume was quantified with a low-circularity warning."
                    ],
                    "circularity_warning": True,
                    "circularity_min": 0.84,
                    "circularity_mean": 0.86,
                    "circularity_warning_threshold": 0.95,
                }
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_a")

    idx = dialog.summary_source_combo.findData("recheck")
    assert idx >= 0
    dialog.summary_source_combo.setCurrentIndex(idx)
    dialog._refresh_summary_filters()

    visible = _visible_summary_rows(dialog)
    assert len(visible) == 2
    assert visible[0]["row_role"] == "candidate"
    assert visible[1]["phase"] == "recheck"
    assert visible[1]["row_role"] == "recheck"
    assert visible[1]["phase_label"] == "Recheck"
    assert visible[1]["volume_delta_nL"] == 0.1
    assert visible[1]["circularity_warning"] is True
    assert visible[1]["quality_warning"].startswith("Recheck droplet circularity")

    _select_visible_row(dialog, 1)
    qapp.processEvents()
    dialog._refresh_summary_detail_strip()

    assert "Source run run_a" in dialog.summary_detail_status_label.text()
    assert "Delta +0.100 nL" in dialog.summary_detail_status_label.text()
    assert "Warnings: Recheck droplet circularity" in dialog.summary_detail_status_label.text()
    assert "Valid-round mean" in dialog.summary_detail_status_label.text()


def test_recheck_selected_button_enables_and_dispatches_selected_row(monkeypatch, qapp, tmp_path):
    trajectory_result = {
        "pressures": [
            {"pressure": 1.2, "fit": {"vx_px_per_us": 0.02, "vy_px_per_us": 0.05}},
        ],
        "valid_fit_pressures": [1.2],
        "nozzle_center_px": [100, 100],
        "emergence_time_us": 4000,
    }
    runs = [
        _make_run(
            "run_a",
            trajectory_result=trajectory_result,
            sweep_entries=[
                {
                    "timestamp": "2026-03-17T11:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "delay_us": 9000,
                    "mean_position_machine": {"X": 1234, "Y": 2000, "Z": 7654},
                    "nominal_target_xyz": [1200, 2000, 7600],
                    "nozzle_center_px": [100, 100],
                    "nozzle_center_machine": {"X": 1000, "Y": 2000, "Z": 9000},
                    "emergence_time_us": 4000,
                    "mean_nL": 9.8,
                    "cv_pct": 4.2,
                    "valid": True,
                }
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_a")
    calls = []
    dialog.controller.start_droplet_recheck_characterization = lambda row: calls.append(dict(row)) or True

    _select_visible_row(dialog, 0)
    qapp.processEvents()
    dialog._update_load_button_state()

    assert dialog.recheck_selected_button.isEnabled()
    dialog.recheck_selected_button.click()

    assert calls
    assert calls[0]["source_phase_key"] == "pressure_sweep_characterization"
    assert calls[0]["delay_us"] == 9000


def test_completed_execution_keeps_diagnostics_available_but_disables_apply(
    monkeypatch,
    qapp,
    tmp_path,
):
    completion_message = (
        "This experiment is complete. Rechecks and calibrations can still be recorded, "
        "but this result cannot modify the completed execution."
    )
    trajectory_result = {
        "pressures": [
            {"pressure": 1.2, "fit": {"vx_px_per_us": 0.02, "vy_px_per_us": 0.05}},
        ],
        "valid_fit_pressures": [1.2],
        "nozzle_center_px": [100, 100],
        "emergence_time_us": 4000,
    }
    runs = [
        _make_run(
            "run_complete",
            trajectory_result=trajectory_result,
            sweep_entries=[
                {
                    "timestamp": "2026-03-17T11:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "delay_us": 9000,
                    "mean_position_machine": {"X": 1234, "Y": 2000, "Z": 7654},
                    "nominal_target_xyz": [1200, 2000, 7600],
                    "nozzle_center_px": [100, 100],
                    "nozzle_center_machine": {"X": 1000, "Y": 2000, "Z": 9000},
                    "emergence_time_us": 4000,
                    "mean_nL": 9.8,
                    "cv_pct": 4.2,
                    "valid": True,
                }
            ],
        )
    ]
    experiment_model = _build_experiment_model("Water")
    experiment_model.get_execution_plan_snapshot = lambda: SimpleNamespace()
    experiment_model.get_calibration_application_eligibility = Mock(
        return_value={
            "ok": False,
            "code": "terminal_execution",
            "message": completion_message,
            "stock_id": "Water",
        }
    )
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_complete",
        experiment_model=experiment_model,
    )
    recheck_calls = []
    stream_calls = []
    dialog.controller.start_droplet_recheck_characterization = (
        lambda row: recheck_calls.append(dict(row)) or True
    )
    dialog.controller.start_online_stream_calibration = (
        lambda: stream_calls.append("started") or True
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()
    dialog._update_load_button_state()
    dialog._update_recheck_button_state()

    assert dialog.bridge_table.rowCount() == 1
    assert not dialog.bridge_apply_btn.isEnabled()
    assert completion_message in dialog.bridge_apply_btn.toolTip()
    assert completion_message in dialog.bridge_status_label.text()
    assert dialog.load_selected_button.isEnabled()
    assert dialog.recheck_selected_button.isEnabled()

    dialog.toggle_start_online_stream_calibration()
    assert stream_calls == ["started"]
    assert dialog.calibrate_online_stream_button.text() == "Stop Calibration"

    dialog.recheck_selected_button.click()
    assert recheck_calls

    dialog.deleteLater()


def test_apply_rechecks_eligibility_before_mutating_stale_preview(
    monkeypatch,
    qapp,
    tmp_path,
):
    runs = [
        _make_run(
            "run_stale",
            sweep_entries=[
                {
                    "timestamp": "2026-03-18T09:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 10.0,
                    "cv_pct": 4.0,
                    "valid": True,
                },
            ],
        )
    ]
    completion_message = (
        "This experiment is complete. Rechecks and calibrations can still be recorded, "
        "but this result cannot modify the completed execution."
    )
    state = {"complete": False}
    experiment_model = _build_experiment_model("Water")
    experiment_model.get_execution_plan_snapshot = lambda: SimpleNamespace()
    experiment_model.get_calibration_application_eligibility = lambda **_kwargs: {
        "ok": not state["complete"],
        "code": "terminal_execution" if state["complete"] else "execution_stock_eligible",
        "message": completion_message if state["complete"] else "",
        "stock_id": "Water",
    }
    apply_mock = Mock(wraps=experiment_model.apply_droplet_volume_for_option)
    experiment_model.apply_droplet_volume_for_option = apply_mock
    info_calls = []
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "information",
        lambda *args, **kwargs: info_calls.append((args, kwargs)),
    )
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_stale",
        experiment_model=experiment_model,
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()
    assert dialog.bridge_apply_btn.isEnabled()

    state["complete"] = True
    dialog._apply_previewed_droplet_volume()

    apply_mock.assert_not_called()
    assert not dialog.bridge_apply_btn.isEnabled()
    assert completion_message in dialog.bridge_apply_btn.toolTip()
    assert completion_message in dialog.bridge_status_label.text()
    assert info_calls
    assert info_calls[-1][0][1] == "Apply unavailable"
    assert info_calls[-1][0][2] == completion_message

    dialog.deleteLater()


def test_two_stock_preview_and_apply_use_the_loaded_stock_identity(
    monkeypatch,
    qapp,
    tmp_path,
):
    runs = [
        _make_run(
            "run_two_stock",
            stock="Signal_high",
            sweep_entries=[
                {
                    "timestamp": "2026-03-18T09:00:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 12.0,
                    "cv_pct": 4.0,
                    "valid": True,
                },
            ],
        )
    ]
    experiment_model = _build_experiment_model("Signal_high")
    experiment_model.get_plan_for_key = lambda _key: {
        "n_stocks": 2,
        "stocks": [
            {
                "stock_id": "Signal_high",
                "stock_concentration": 2000.0,
                "units": "mM",
                "droplet_volume_nL": 10.0,
                "printing_mode": "droplet",
            },
            {
                "stock_id": "Signal_low",
                "stock_concentration": 25.0,
                "units": "mM",
                "droplet_volume_nL": 10.0,
                "printing_mode": "droplet",
            },
        ],
    }
    preview = Mock(
        return_value={
            "ok": True,
            "n_stocks": 2,
            "new_droplet_nL": 12.0,
            "rows": [
                {
                    "target_final": 5.0,
                    "achieved_final": 5.0,
                    "error": 0.0,
                    "drops": (1, 4),
                    "delta_per_drop_leg1": 4.8,
                    "delta_per_drop_leg2": 0.05,
                    "printed_nL_new": 52.0,
                    "printed_nL_shift": -158.0,
                    "units": "mM",
                }
            ],
        }
    )
    apply = Mock(
        return_value={
            "n_stocks": 2,
            "companion_stock_id": "Signal_low",
            "changed_target_count": 2,
        }
    )
    experiment_model.preview_requantized_for_option = preview
    experiment_model.apply_droplet_volume_for_option = apply
    information_calls = []
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "information",
        lambda *args, **kwargs: information_calls.append((args, kwargs)),
    )
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_stock="Signal_high",
        active_run_id="run_two_stock",
        experiment_model=experiment_model,
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.bridge_apply_btn.isEnabled()
    assert preview.call_args.kwargs["calibrated_stock_id"] == "Signal_high"
    experiment_model.get_calibration_application_eligibility = lambda **_kwargs: {
        "ok": True,
        "code": "mutable_design",
        "message": "",
        "stock_id": "Signal_low",
    }
    dialog._apply_previewed_droplet_volume()
    apply.assert_not_called()
    assert "no longer matches the stock leg" in information_calls[-1][0][2]

    experiment_model.get_calibration_application_eligibility = lambda **_kwargs: {
        "ok": True,
        "code": "mutable_design",
        "message": "",
        "stock_id": "Signal_high",
    }
    dialog._apply_previewed_droplet_volume()
    assert apply.call_args.kwargs["applied_calibration"]["stock_id"] == "Signal_high"
    assert "Jointly re-quantized both stock legs across 2 target level(s)" in (
        information_calls[-1][0][2]
    )
    assert "Signal_low kept its existing ejection volume" in information_calls[-1][0][2]

    dialog.deleteLater()


def test_characterization_summary_rows_include_latest_stream_result_once_and_flag_invalid_streams(tmp_path):
    runs = [
        _make_run(
            "run_stream_valid",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:00:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": None,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "not_run",
                },
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                    "warnings": ["tail_prior_used"],
                },
            ],
        ),
        _make_run(
            "run_stream_invalid",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:02:00Z",
                    "pw_us": 1700,
                    "pressure_psi": 1.65,
                    "predicted_volume_nl": None,
                    "flow_fit_status": "unresolved",
                    "tail_phase_status": "skipped",
                    "termination_reason": "tail_not_captured",
                }
            ],
        ),
    ]
    _model, manager = _build_model_and_manager(
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_stream_valid",
    )

    rows = manager.get_characterization_summary_rows()
    stream_rows = [row for row in rows if row["phase"] == "stream"]

    assert len(stream_rows) == 2
    valid_row = next(row for row in stream_rows if row["run_id"] == "run_stream_valid")
    invalid_row = next(row for row in stream_rows if row["run_id"] == "run_stream_invalid")

    assert valid_row["phase_label"] == "Stream"
    assert valid_row["printing_mode"] == "stream"
    assert valid_row["mean_nL"] == pytest.approx(72.6)
    assert valid_row["cv_pct"] is None
    assert valid_row["predicted_stream_duration_us"] == 3950
    assert valid_row["flow_fit_status"] == "ok"
    assert valid_row["tail_phase_status"] == "captured"
    assert valid_row["warnings"] == ["tail_prior_used"]
    assert valid_row["valid"] is True
    assert valid_row["is_focus_run"] is False
    assert invalid_row["is_latest_result_set"] is True

    assert invalid_row["valid"] is False
    assert invalid_row["invalid_reason"] == "tail_not_captured"
    assert invalid_row["mean_nL"] is None

    assert manager.get_pressure_sweep_summary_rows() == rows


def test_characterization_summary_rows_keep_multiple_terminal_stream_results_within_one_run(tmp_path):
    runs = [
        _make_run(
            "run_stream_multi",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:00:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": None,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "not_run",
                },
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                },
                {
                    "timestamp": "2026-03-18T10:05:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": None,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "not_run",
                },
                {
                    "timestamp": "2026-03-18T10:06:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 74.1,
                    "predicted_stream_duration_us": 4010,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                },
            ],
        ),
    ]
    _model, manager = _build_model_and_manager(
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_stream_multi",
    )

    rows = manager.get_characterization_summary_rows()
    stream_rows = [row for row in rows if row["phase"] == "stream"]

    assert len(stream_rows) == 2
    assert [row["timestamp"] for row in stream_rows] == [
        "2026-03-18T10:01:00Z",
        "2026-03-18T10:06:00Z",
    ]
    assert [row["mean_nL"] for row in stream_rows] == [
        pytest.approx(72.6),
        pytest.approx(74.1),
    ]
    assert all(row["run_id"] == "run_stream_multi" for row in stream_rows)
    assert all(row["tail_phase_status"] == "captured" for row in stream_rows)


def test_pressure_sweep_focus_run_id_prefers_active_then_newest_matching_run(tmp_path):
    runs = [
        _make_run("run_old", sweep_entries=[{"timestamp": "2026-03-17T10:00:00Z", "pw_us": 1400, "pressure_psi": 1.0, "mean_nL": 8.0, "cv_pct": 5.0}]),
        _make_run("run_new", sweep_entries=[{"timestamp": "2026-03-18T10:00:00Z", "pw_us": 1500, "pressure_psi": 1.5, "mean_nL": 9.5, "cv_pct": 4.0}]),
    ]
    _model, manager = _build_model_and_manager(tmp_path, runs, active_run_id="run_old")

    assert manager.get_pressure_sweep_summary_focus_run_id() == "run_old"

    manager._run_id = None

    assert manager.get_pressure_sweep_summary_focus_run_id() == "run_new"


def test_results_table_defaults_to_latest_set_and_filters_update_count(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_old",
            sweep_entries=[
                {"timestamp": "2026-03-17T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.00, "mean_nL": 8.0, "cv_pct": 5.0, "valid": True}
            ],
        ),
        _make_run(
            "run_new",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
                {"timestamp": "2026-03-18T09:05:00Z", "pw_us": 1400, "pressure_psi": 1.10, "mean_nL": 9.7, "cv_pct": 7.5, "valid": False, "invalid_reason": "stability_limit"},
            ],
            search_entries=[
                {"timestamp": "2026-03-18T09:10:00Z", "pw_us": 1500, "pressure_psi": 1.50, "mean_nL": 11.5, "cv_pct": 6.0, "valid": False, "invalid_reason": "ratio_limit"},
                {"timestamp": "2026-03-18T09:11:00Z", "pw_us": 1500, "pressure_psi": 1.60, "mean_nL": 12.0, "cv_pct": 3.0, "valid": True},
            ],
        ),
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs)

    assert dialog.summary_result_set_combo.currentData() == "latest"
    assert dialog.summary_table_proxy_model.rowCount() == 1
    assert dialog.summary_count_label.text() == "Showing 1 of 5 results"

    dialog.summary_valid_only_checkbox.setChecked(True)
    qapp.processEvents()
    assert dialog.summary_table_proxy_model.rowCount() == 1
    assert dialog.summary_count_label.text() == "Showing 1 of 5 results"

    dialog.summary_valid_only_checkbox.setChecked(False)
    dialog.summary_result_set_combo.setCurrentIndex(
        dialog.summary_result_set_combo.findData("all")
    )
    dialog.summary_source_combo.setCurrentIndex(dialog.summary_source_combo.findData("search"))
    qapp.processEvents()
    assert dialog.summary_table_proxy_model.rowCount() == 2
    assert all(row["phase"] == "search" for row in _visible_summary_rows(dialog))

    dialog.deleteLater()


def test_results_table_sorts_numeric_columns_and_selection_payload_survives_proxy_changes(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
                {"timestamp": "2026-03-18T09:02:00Z", "pw_us": 1450, "pressure_psi": 1.35, "mean_nL": 10.8, "cv_pct": 5.5, "valid": True},
            ],
            search_entries=[
                {"timestamp": "2026-03-18T09:10:00Z", "pw_us": 1500, "pressure_psi": 1.50, "mean_nL": 11.5, "cv_pct": 6.0, "valid": False, "invalid_reason": "ratio_limit"},
                {"timestamp": "2026-03-18T09:11:00Z", "pw_us": 1500, "pressure_psi": 1.60, "mean_nL": 12.0, "cv_pct": 3.0, "valid": True},
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_focus")

    pressure_col = dialog.summary_table_model.column_index("pressure_psi")
    mean_col = dialog.summary_table_model.column_index("mean_nL")
    cv_col = dialog.summary_table_model.column_index("cv_pct")

    dialog._apply_summary_sort(pressure_col, Qt.DescendingOrder)
    qapp.processEvents()
    assert _visible_summary_rows(dialog)[0]["pressure_psi"] == pytest.approx(1.60)

    dialog._apply_summary_sort(mean_col, Qt.DescendingOrder)
    dialog.summary_valid_only_checkbox.setChecked(True)
    qapp.processEvents()
    _select_visible_row(dialog, 0)
    qapp.processEvents()
    _, raw = dialog._selected_summary_row()
    assert raw["mean_nL"] == pytest.approx(12.0)
    selected_mean, source = dialog._preferred_char_mean_nL()
    assert selected_mean == pytest.approx(12.0)
    assert source == "selected"

    dialog._apply_summary_sort(cv_col, Qt.AscendingOrder)
    qapp.processEvents()
    assert _visible_summary_rows(dialog)[0]["cv_pct"] == pytest.approx(3.0)
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "12.000 nL" in dialog.bridge_status_label.text()
    assert dialog.bridge_table.horizontalHeaderItem(0).text() == "Target"
    assert dialog.bridge_table.horizontalHeaderItem(1).text() == "Achievable"
    assert dialog.bridge_table.horizontalHeaderItem(2).text() == "Error (%)"
    assert dialog.bridge_table.item(0, 0).text() == "1.00"
    assert dialog.bridge_table.item(0, 1).text() == "1.00"
    assert dialog.bridge_table.item(0, 2).text() == "+0.00%"
    assert dialog.bridge_table.item(0, 4).text() == "0.1"
    assert dialog.bridge_table.item(0, 5).text() == "12.00"
    assert dialog.bridge_table.item(0, 6).text() == "+3.00"

    dialog.deleteLater()


def test_result_set_table_sort_keeps_rechecks_with_parent_and_source_filter_keeps_context(qapp):
    candidate_a = {
        "process_run_id": "sweep-a",
        "update_id": "update-a",
        "update_index": 0,
        "row_ordinal": 0,
        "phase": "sweep",
        "phase_label": "Sweep",
        "timestamp": "2026-08-17T10:00:00Z",
        "timestamp_display": "2026-08-17 10:00:00",
        "pw_us": 1400,
        "pressure_psi": 0.62,
        "mean_nL": 10.0,
        "cv_pct": 2.0,
        "valid": True,
    }
    candidate_b = {
        **candidate_a,
        "process_run_id": "sweep-b",
        "update_id": "update-b",
        "timestamp": "2026-08-17T11:00:00Z",
        "timestamp_display": "2026-08-17 11:00:00",
        "mean_nL": 8.0,
    }
    source = build_characterization_source_reference(candidate_a)
    recheck_one = {
        **candidate_a,
        "process_run_id": "recheck-a",
        "update_id": "update-r1",
        "phase": "recheck",
        "phase_label": "Recheck",
        "timestamp": "2026-08-17T10:05:00Z",
        "timestamp_display": "2026-08-17 10:05:00",
        "mean_nL": 20.0,
        "volume_delta_nL": 10.0,
        "volume_delta_percent": 100.0,
        "recheck_source": source,
        "recheck_root_source": source,
    }
    recheck_two = {
        **recheck_one,
        "process_run_id": "recheck-b",
        "update_id": "update-r2",
        "timestamp": "2026-08-17T10:10:00Z",
        "timestamp_display": "2026-08-17 10:10:00",
        "mean_nL": 5.0,
        "volume_delta_nL": -5.0,
        "volume_delta_percent": -50.0,
    }
    rows = enrich_characterization_result_sets(
        [candidate_b, recheck_two, candidate_a, recheck_one]
    )
    model = calibration_view.CharacterizationSummaryTableModel(include_recorded=True)
    proxy = calibration_view.CharacterizationSummaryProxyModel()
    proxy.setSourceModel(model)
    model.set_rows(rows)

    assert model.headerData(model.column_index("result_set_no"), Qt.Horizontal) == "Set"
    assert model.headerData(model.column_index("timestamp_display"), Qt.Horizontal) == "Recorded"
    assert model.headerData(model.column_index("volume_difference"), Qt.Horizontal) == "Diff"

    mean_column = model.column_index("mean_nL")
    proxy.sort(mean_column, Qt.DescendingOrder)
    qapp.processEvents()

    def visible_rows():
        return [
            model.raw_row_at(proxy.mapToSource(proxy.index(index, 0)).row())
            for index in range(proxy.rowCount())
        ]

    sorted_rows = visible_rows()
    assert [row["process_run_id"] for row in sorted_rows] == [
        "sweep-a",
        "recheck-a",
        "recheck-b",
        "sweep-b",
    ]

    proxy.sort(mean_column, Qt.AscendingOrder)
    qapp.processEvents()
    assert [row["process_run_id"] for row in visible_rows()] == [
        "sweep-b",
        "sweep-a",
        "recheck-a",
        "recheck-b",
    ]

    proxy.setSourceFilter("recheck")
    qapp.processEvents()
    filtered = visible_rows()
    assert [row["row_role"] for row in filtered] == [
        "candidate",
        "recheck",
        "recheck",
    ]

    with_invalid_parent = [dict(row) for row in rows]
    for row in with_invalid_parent:
        if row["process_run_id"] == "sweep-a":
            row["valid"] = False
    model.set_rows(enrich_characterization_result_sets(with_invalid_parent))
    proxy.setSourceFilter("all")
    proxy.setValidOnly(True)
    qapp.processEvents()
    filtered = visible_rows()
    assert any(
        row["process_run_id"] == "sweep-a" and row["row_role"] == "candidate"
        for row in filtered
    )
    assert sum(row["row_role"] == "recheck" for row in filtered) == 2


def test_characterization_table_prioritizes_columns_and_compacts_main_time(qapp):
    rows = [
        {
            "phase": "sweep",
            "phase_label": "Sweep",
            "timestamp": "2026-08-17T10:05:00Z",
            "timestamp_display": "2026-08-17 10:05:00",
            "pw_us": 1400,
            "pressure_psi": 0.62,
            "mean_nL": 10.0,
            "cv_pct": 2.5,
            "valid": True,
        },
        {
            "phase": "search",
            "phase_label": "Search",
            "timestamp": "bad-ts",
            "timestamp_display": "bad-ts",
            "pw_us": 1500,
            "pressure_psi": 0.72,
            "mean_nL": 11.0,
            "cv_pct": 3.5,
            "valid": True,
        },
    ]
    compact = calibration_view.CharacterizationSummaryTableModel(
        include_recorded=True,
        recorded_display_mode="time",
    )
    compact.set_rows(rows)
    assert [column["key"] for column in compact.columns()] == [
        "applied_marker",
        "phase_label",
        "pressure_psi",
        "cv_pct",
        "mean_nL",
        "volume_difference",
        "pw_us",
        "result_set_no",
        "timestamp_display",
        "status_label",
    ]
    assert compact.headerData(0, Qt.Horizontal) == "✓"
    assert compact.headerData(0, Qt.Horizontal, Qt.ToolTipRole) == "Applied to design"
    assert compact.headerData(compact.column_index("phase_label"), Qt.Horizontal) == "Measurement"
    difference_column = compact.column_index("volume_difference")
    assert compact.headerData(difference_column, Qt.Horizontal) == "Diff"
    assert (
        compact.headerData(difference_column, Qt.Horizontal, Qt.ToolTipRole)
        == "Difference from original candidate (nL)"
    )
    assert compact.data(compact.index(0, difference_column), Qt.DisplayRole) == "\u2014"

    recheck = calibration_view.CharacterizationSummaryTableModel()
    recheck.set_rows(
        [
            {
                "row_role": "recheck",
                "volume_delta_nL": -0.08,
                "volume_delta_percent": -0.8,
            },
            {"row_role": "recheck"},
        ]
    )
    recheck_difference_column = recheck.column_index("volume_difference")
    assert (
        recheck.data(recheck.index(0, recheck_difference_column), Qt.DisplayRole)
        == "-0.080"
    )
    assert (
        recheck.data(recheck.index(0, recheck_difference_column), Qt.ToolTipRole)
        == "Difference from original candidate: -0.080 nL (-0.8%)"
    )
    assert (
        recheck.data(
            recheck.index(0, recheck_difference_column),
            calibration_view.SUMMARY_SORT_ROLE,
        )
        == -0.08
    )
    assert (
        recheck.data(recheck.index(1, recheck_difference_column), Qt.DisplayRole)
        == "\u2014"
    )
    time_column = compact.column_index("timestamp_display")
    assert compact.headerData(time_column, Qt.Horizontal) == "Time"
    assert compact.data(compact.index(0, time_column), Qt.DisplayRole) == "10:05:00"
    assert compact.data(compact.index(0, time_column), Qt.ToolTipRole) == "2026-08-17 10:05:00"
    assert (
        compact.data(compact.index(0, time_column), calibration_view.SUMMARY_SORT_ROLE)
        == "2026-08-17T10:05:00Z"
    )
    assert compact.data(compact.index(1, time_column), Qt.DisplayRole) == "bad-ts"
    assert calibration_view._CHARACTERIZATION_COLUMN_WIDTHS["volume_difference"] == 66
    assert calibration_view._CHARACTERIZATION_COLUMN_WIDTHS["timestamp_display"] == 86

    history = calibration_view.CharacterizationSummaryTableModel(
        include_recorded=True,
        recorded_display_mode="full",
    )
    history.set_rows(rows)
    history_time_column = history.column_index("timestamp_display")
    assert history.headerData(history_time_column, Qt.Horizontal) == "Recorded"
    assert history.data(history.index(0, history_time_column), Qt.DisplayRole) == "2026-08-17 10:05:00"

    history_table = calibration_view.QtWidgets.QTableView()
    history_table.setModel(history)
    calibration_view._configure_characterization_table_view(history_table, history)
    assert history_table.columnWidth(history_time_column) == 150

    table = calibration_view.QtWidgets.QTableView()
    table.setModel(compact)
    calibration_view._configure_characterization_table_view(table, compact)
    header = table.horizontalHeader()
    for index, column in enumerate(compact.columns()):
        mode = header.sectionResizeMode(index)
        assert mode != calibration_view.QtWidgets.QHeaderView.ResizeToContents
        if column["key"] == "applied_marker":
            assert mode == calibration_view.QtWidgets.QHeaderView.Fixed
        elif column["key"] == "status_label":
            assert mode == calibration_view.QtWidgets.QHeaderView.Stretch
        else:
            assert mode == calibration_view.QtWidgets.QHeaderView.Interactive
            assert table.columnWidth(index) == calibration_view._CHARACTERIZATION_COLUMN_WIDTHS[column["key"]]

    reset_count = []
    compact.modelReset.connect(lambda: reset_count.append(1))
    for _ in range(1000):
        compact.set_rows(rows)
    assert len(reset_count) == 1000
    assert compact.rowCount() == 2


@pytest.mark.parametrize("legacy_only", [False, True], ids=["exact-visible", "legacy-only"])
def test_refresh_prefers_exact_selection_before_matching_fingerprint(
    monkeypatch, qapp, tmp_path, legacy_only
):
    dialog, manager = _build_dialog(monkeypatch, qapp, tmp_path, [])
    measurement = {
        "run_id": "run-a",
        "phase": "sweep",
        "timestamp": "2026-08-17T10:00:00Z",
        "pw_us": 1400,
        "pressure_psi": 0.62,
        "mean_nL": 10.0,
        "valid": True,
    }
    rows = [
        {
            **measurement,
            "process_run_id": "sweep-a",
            "update_id": update_id,
            "update_index": index,
            "row_ordinal": 0,
        }
        for index, update_id in enumerate(("update-a", "update-b"))
    ]
    manager.get_characterization_summary_rows = lambda: [dict(row) for row in rows]
    dialog.populate_summary_table()
    dialog._select_summary_result_set("all")
    qapp.processEvents()
    first, second = _visible_summary_rows(dialog)
    assert first["row_identity_key"] != second["row_identity_key"]
    assert dialog._summary_row_fingerprint(first) == dialog._summary_row_fingerprint(second)
    _select_visible_row(dialog, 1)
    qapp.processEvents()
    _, selected = dialog._selected_summary_row()
    assert selected["row_identity_key"] == second["row_identity_key"]

    if legacy_only:
        dialog._apply_summary_sort(dialog.summary_table_model.column_index("mean_nL"), Qt.AscendingOrder)
        rows = [
            {**measurement, "source_step_index": 0, "mean_nL": 9.0},
            {**measurement, "source_step_index": 1},
        ]
    dialog.populate_summary_table()
    qapp.processEvents()

    _, refreshed = dialog._selected_summary_row()
    if legacy_only:
        assert [row["mean_nL"] for row in _visible_summary_rows(dialog)] == [9.0, 10.0]
        assert refreshed["mean_nL"] == selected["mean_nL"]
        assert refreshed["source_step_index"] == 1
        assert refreshed["row_identity_key"] != selected["row_identity_key"]
    else:
        assert refreshed["row_identity_key"] == selected["row_identity_key"]
    dialog.deleteLater()


def test_explicit_set_and_selected_candidate_survive_live_refresh(monkeypatch, qapp, tmp_path):
    dialog, manager = _build_dialog(monkeypatch, qapp, tmp_path, [])

    def candidate(process_run_id, update_id, timestamp, volume):
        return {
            "process_run_id": process_run_id,
            "update_id": update_id,
            "update_index": 0,
            "row_ordinal": 0,
            "phase": "sweep",
            "phase_label": "Sweep",
            "timestamp": timestamp,
            "timestamp_display": timestamp,
            "pw_us": 1400,
            "pressure_psi": 0.62,
            "mean_nL": volume,
            "cv_pct": 2.0,
            "valid": True,
        }

    first = candidate("sweep-a", "update-a", "2026-08-17T10:00:00Z", 10.0)
    second = candidate("sweep-b", "update-b", "2026-08-17T11:00:00Z", 11.0)
    state = {"rows": [first, second]}
    manager.get_characterization_summary_rows = lambda: [dict(row) for row in state["rows"]]
    dialog.populate_summary_table()

    first_set_key = next(
        row["result_set_key"]
        for row in dialog.summary_table_model.rows_snapshot()
        if row["process_run_id"] == "sweep-a"
    )
    dialog.summary_result_set_combo.setCurrentIndex(
        dialog.summary_result_set_combo.findData(first_set_key)
    )
    qapp.processEvents()
    assert (
        dialog.summary_result_set_combo.toolTip()
        == dialog.summary_result_set_combo.currentText()
    )
    _select_visible_row(dialog, 0)
    qapp.processEvents()
    _, selected_before = dialog._selected_summary_row()

    source = build_characterization_source_reference(first)
    recheck = {
        **first,
        "process_run_id": "recheck-a",
        "update_id": "update-r1",
        "phase": "recheck",
        "phase_label": "Recheck",
        "timestamp": "2026-08-17T10:05:00Z",
        "timestamp_display": "2026-08-17T10:05:00Z",
        "mean_nL": 9.9,
        "volume_delta_nL": -0.1,
        "volume_delta_percent": -1.0,
        "recheck_source": source,
        "recheck_root_source": source,
    }
    third = candidate("sweep-c", "update-c", "2026-08-17T12:00:00Z", 12.0)
    state["rows"] = [third, recheck, second, first]
    dialog.populate_summary_table()
    qapp.processEvents()

    assert dialog.summary_result_set_combo.currentData() == first_set_key
    assert dialog.summary_table_proxy_model.rowCount() == 2
    _, selected_after = dialog._selected_summary_row()
    assert selected_after["row_identity_key"] == selected_before["row_identity_key"]

    dialog._select_summary_result_set("latest")
    qapp.processEvents()
    latest = _visible_summary_rows(dialog)
    assert [row["process_run_id"] for row in latest] == ["sweep-c"]
    dialog.deleteLater()


def test_bridge_table_uses_stable_geometry_for_many_design_targets(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_mg",
            sweep_entries=[
                {
                    "timestamp": "2026-04-29T18:03:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 9.5,
                    "cv_pct": 3.0,
                    "valid": True,
                }
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_mg")

    def _preview_eight_targets(_key, new_droplet_nL, *, quantum=0.1):
        new_droplet_nL = float(new_droplet_nL)
        rows = []
        for idx, target in enumerate((5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0, 19.0), start=1):
            rows.append(
                {
                    "target_final": target,
                    "achieved_final": target,
                    "error": 0.0,
                    "drops": idx,
                    "delta_per_drop": quantum,
                    "printed_nL_new": idx * new_droplet_nL,
                    "printed_nL_shift": 0.0,
                    "units": "mM",
                }
            )
        return {
            "ok": True,
            "n_stocks": 1,
            "new_droplet_nL": new_droplet_nL,
            "rows": rows,
        }

    monkeypatch.setattr(
        dialog.model.experiment_model,
        "preview_requantized_for_option",
        _preview_eight_targets,
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.bridge_table.rowCount() == 8
    assert dialog.bridge_table.sizeAdjustPolicy() == calibration_view.QtWidgets.QAbstractScrollArea.AdjustIgnored
    assert dialog.bridge_table.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOn
    assert dialog.bridge_table.sizePolicy().verticalPolicy() == calibration_view.QtWidgets.QSizePolicy.Fixed
    assert dialog.bridge_table.minimumHeight() == 280
    assert dialog.bridge_table.maximumHeight() == 280

    dialog.deleteLater()


def test_stream_results_filter_and_detail_strip_show_stream_metadata(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
            stream_entries=[
                {
                    "timestamp": "2026-03-18T09:10:00Z",
                    "pw_us": 1850,
                    "pressure_psi": 1.85,
                    "predicted_volume_nl": None,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "not_run",
                },
                {
                    "timestamp": "2026-03-18T09:11:00Z",
                    "pw_us": 1850,
                    "pressure_psi": 1.85,
                    "predicted_volume_nl": 74.25,
                    "predicted_stream_duration_us": 4025,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                    "warnings": ["tail_prior_used"],
                },
            ],
        )
    ]
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_focus",
    )

    assert (
        dialog.summary_table_model.headerData(
            dialog.summary_table_model.column_index("mean_nL"),
            Qt.Horizontal,
        )
        == "Volume"
    )

    dialog.summary_source_combo.setCurrentIndex(dialog.summary_source_combo.findData("stream"))
    qapp.processEvents()
    assert dialog.summary_table_proxy_model.rowCount() == 1
    assert _visible_summary_rows(dialog)[0]["phase"] == "stream"

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    cv_col = dialog.summary_table_model.column_index("cv_pct")
    assert dialog.summary_table_proxy_model.index(0, cv_col).data() == ""
    assert "Predicted duration 4025 us" in dialog.summary_detail_status_label.text()
    assert "Flow fit ok" in dialog.summary_detail_status_label.text()
    assert "Tail captured" in dialog.summary_detail_status_label.text()
    assert "Warnings: tail_prior_used" in dialog.summary_detail_status_label.text()

    history = dialog.open_characterization_history_dialog()
    history.history_source_combo.setCurrentIndex(history.history_source_combo.findData("stream"))
    qapp.processEvents()
    assert history.history_table_proxy_model.rowCount() == 1
    history.close()
    dialog.deleteLater()


def test_stream_selection_enables_bridge_for_stream_mode(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T09:11:00Z",
                    "pw_us": 1850,
                    "pressure_psi": 1.85,
                    "predicted_volume_nl": 74.25,
                    "predicted_stream_duration_us": 4025,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                },
            ],
        )
    ]
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_focus",
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.load_selected_button.isEnabled() is True
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "ejection volume of 74.250 nL" in dialog.bridge_status_label.text()

    dialog.deleteLater()

@pytest.mark.parametrize("current_stock", ["Water", "Fill"])
def test_volume_warning_preview_stays_applicable_and_apply_uses_warning_message(
    monkeypatch,
    qapp,
    tmp_path,
    current_stock,
):
    runs = [
        _make_run(
            "run_volume_warning",
            stock=current_stock,
            sweep_entries=[
                {
                    "timestamp": "2026-03-18T09:01:00Z",
                    "pw_us": 1400,
                    "pressure_psi": 1.20,
                    "mean_nL": 140.0,
                    "cv_pct": 4.0,
                    "valid": True,
                }
            ],
        )
    ]
    experiment_model = _install_volume_warning_result(
        _build_experiment_model(current_stock, current_mode="droplet"),
        _volume_warning_fixture(),
        audit_status="pending",
    )
    warning_calls = []
    info_calls = []
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "warning",
        lambda *args, **kwargs: warning_calls.append(args),
    )
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "information",
        lambda *args, **kwargs: info_calls.append(args),
    )
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "critical",
        lambda *args, **kwargs: None,
    )
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_stock=current_stock,
        current_mode="droplet",
        active_run_id="run_volume_warning",
        experiment_model=experiment_model,
    )
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.bridge_apply_btn.isEnabled() is True
    assert dialog._bridge_preview_payload["volume_warning"] == _volume_warning_fixture()
    assert "Volume warning: 2 reaction rows exceed" in dialog.bridge_status_label.text()
    assert "maximum excess is 3760.000 nL" in dialog.bridge_status_label.text()
    assert "Affected: A1, B2" in dialog.bridge_status_label.text()
    assert "font-weight: 600" in dialog.bridge_status_label.styleSheet()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    expected_title = "Applied (Fill)" if current_stock == "Fill" else "Applied"
    applied_warnings = [
        call for call in warning_calls
        if len(call) >= 3 and call[1] == expected_title
    ]
    assert len(applied_warnings) == 1
    assert applied_warnings[0][2].startswith("Applied with volume warning.")
    assert "Affected: A1, B2" in applied_warnings[0][2]
    assert (
        "warning evidence was saved; audit timeline synchronization is pending"
        in applied_warnings[0][2]
    )
    assert not any(
        len(call) >= 2 and call[1] in {"Applied", "Applied (Fill)"}
        for call in info_calls
    )

    dialog.deleteLater()



def test_stream_selection_previews_mode_switch_but_blocks_load_for_droplet_mode(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T09:11:00Z",
                    "pw_us": 1850,
                    "pressure_psi": 1.85,
                    "predicted_volume_nl": 74.25,
                    "predicted_stream_duration_us": 4025,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                },
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, current_mode="droplet")

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.load_selected_button.isEnabled() is False
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "Mode switch: Droplet -> Stream" in dialog.bridge_status_label.text()

    dialog.deleteLater()


def test_droplet_selection_previews_mode_switch_but_blocks_load_for_stream_mode(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            search_entries=[
                {
                    "timestamp": "2026-03-18T09:11:00Z",
                    "pw_us": 1500,
                    "pressure_psi": 1.55,
                    "mean_nL": 12.0,
                    "cv_pct": 3.2,
                    "valid": True,
                },
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, current_mode="stream")

    _select_visible_row(dialog, 0)
    qapp.processEvents()

    assert dialog.load_selected_button.isEnabled() is False
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "Mode switch: Stream -> Droplet" in dialog.bridge_status_label.text()

    dialog.deleteLater()


def test_results_detail_strip_and_load_button_reflect_selected_row(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": None, "mean_nL": 7.0, "cv_pct": 8.0, "valid": False, "invalid_reason": "missing_pressure"},
                {"timestamp": "2026-03-18T09:01:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
            search_entries=[
                {"timestamp": "2026-03-18T09:10:00Z", "pw_us": 1500, "pressure_psi": 1.50, "mean_nL": 11.5, "cv_pct": 6.0, "valid": False, "invalid_reason": "ratio_limit"},
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_focus")
    dialog.summary_result_set_combo.setCurrentIndex(
        dialog.summary_result_set_combo.findData("all")
    )
    qapp.processEvents()

    rows = _visible_summary_rows(dialog)
    missing_pressure_row = next(idx for idx, row in enumerate(rows) if row["pressure_psi"] is None)
    _select_visible_row(dialog, missing_pressure_row)
    qapp.processEvents()

    assert "Recorded" in dialog.summary_detail_meta_label.text()
    assert "Invalid: missing_pressure" in dialog.summary_detail_status_label.text()
    assert dialog.load_selected_button.isEnabled() is False
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "flagged invalid" in dialog.bridge_status_label.text()

    flagged_search_row = next(idx for idx, row in enumerate(_visible_summary_rows(dialog)) if row["phase"] == "search")
    _select_visible_row(dialog, flagged_search_row)
    qapp.processEvents()

    assert "Source Search" in dialog.summary_detail_meta_label.text()
    assert "Invalid: ratio_limit" in dialog.summary_detail_status_label.text()
    assert dialog.load_selected_button.isEnabled() is True
    assert dialog.bridge_table.rowCount() == 1
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "flagged invalid" in dialog.bridge_status_label.text()

    dialog.deleteLater()


def test_bridge_requires_explicit_selection_and_starts_empty(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:01:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs, active_run_id="run_focus")

    assert dialog.summary_table.selectionModel().selectedRows() == []
    assert dialog.bridge_table.rowCount() == 0
    assert dialog.bridge_apply_btn.isEnabled() is False
    assert "Select a characterization result" in dialog.bridge_status_label.text()
    assert "No calibration applied" in dialog.summary_applied_calibration_banner.text()
    _assert_plain_colored_surface(dialog.summary_applied_calibration_banner.styleSheet(), DARK_RED)
    summary_layout = dialog.summary_group.layout()
    assert summary_layout.itemAt(0).widget() is dialog.summary_applied_calibration_banner
    assert summary_layout.itemAt(1).layout() is dialog.summary_toolbar
    marker_col = dialog.summary_table_model.column_index("applied_marker")
    assert dialog.summary_table_model.data(dialog.summary_table_model.index(0, marker_col), Qt.DisplayRole) == ""

    dialog.deleteLater()


@pytest.mark.parametrize("retry", [False, True])
def test_apply_previews_the_final_historical_candidate_once(monkeypatch, qapp, tmp_path, retry):
    from test_sil_calibration_ui import _candidate

    candidate = _candidate()
    experiment = _build_experiment_model("Factor A")
    experiment._resolve_applied_imaging_context = lambda **kwargs: vars(candidate)
    experiment._calibration_retry_safe = True
    experiment.get_execution_plan_snapshot = lambda: object()
    experiment.get_execution_plan_sync_error = lambda: None
    dialog, manager = _build_dialog(
        monkeypatch, qapp, tmp_path, [], current_stock="Factor A", experiment_model=experiment
    )
    dialog.controller.machine = SimpleNamespace(check_if_all_completed=lambda: True)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", Mock())
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", Mock())
    manager.set_historical_characterization_candidates([
        _candidate(application_record_state="generated_unapplied")
    ])
    manager.set_transient_characterization_candidate(candidate)
    _select_visible_row(dialog, 0)
    assert dialog._selected_summary_row()[1]["_transient_candidate_id"] == candidate.candidate_id
    assert dialog.bridge_apply_btn.isEnabled()
    apply = experiment.apply_droplet_volume_for_option
    preview = experiment.preview_requantized_for_option
    preview_states = []
    prompts = []
    attempts = []

    def retry_save(*args, **kwargs):
        prompts.append(list(preview_states))
        return calibration_view.QtWidgets.QMessageBox.Retry

    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "question", retry_save)

    def apply_and_publish(*args, **kwargs):
        attempts.append(1)
        if retry and len(attempts) == 1:
            manager.characterizationSummaryUpdated.emit()
            raise OSError("injected save failure")
        result = apply(*args, **kwargs)
        manager.clear_transient_characterization_candidate(candidate.candidate_id)
        manager.set_historical_characterization_candidates([
            _candidate(application_record_state="applied_history")
        ])
        return result

    def record_preview(key, volume, *, quantum, **kwargs):
        preview_states.append(dialog._selected_summary_row()[1]["application_record_state"])
        return preview(key, volume, quantum=quantum)

    experiment.apply_droplet_volume_for_option = apply_and_publish
    experiment.preview_requantized_for_option = record_preview
    dialog.bridge_apply_btn.click()
    assert prompts == ([["pending_apply"]] if retry else [])
    assert preview_states == (["pending_apply", "applied_history"] if retry else ["applied_history"])
    assert dialog._selected_summary_row()[1]["_historical_candidate_id"] == candidate.candidate_id
    assert dialog.bridge_apply_btn.text() == "Selected calibration is applied"
    assert not dialog.bridge_apply_btn.isEnabled()
    manager.clear_historical_characterization_candidates()
    assert dialog._bridge_preview_payload is None
    assert not dialog.bridge_apply_btn.isEnabled()
    dialog.deleteLater()


def test_failure_refresh_cannot_turn_a_rejected_apply_into_an_io_retry(monkeypatch, qapp, tmp_path):
    dialog, manager = _build_dialog(monkeypatch, qapp, tmp_path, [])
    experiment = dialog.model.experiment_model
    experiment._calibration_retry_safe = True
    experiment.get_execution_plan_snapshot = lambda: object()
    experiment.get_execution_plan_sync_error = lambda: None
    question = Mock(return_value=calibration_view.QtWidgets.QMessageBox.Cancel)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "question", question)
    refresh = Mock(side_effect=OSError("preview unavailable"))
    dialog._refresh_bridge_preview_from_selection = refresh

    def reject():
        manager.characterizationSummaryUpdated.emit()
        raise ValueError("changed stock")

    with pytest.raises(ValueError, match="changed stock"):
        dialog._apply_calibration_with_retry(reject, source_experiment=experiment)
    refresh.assert_called_once_with()
    question.assert_not_called()
    dialog.deleteLater()


def test_apply_marks_summary_row_and_persists_across_reopen(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
                {"timestamp": "2026-03-18T09:02:00Z", "pw_us": 1450, "pressure_psi": 1.35, "mean_nL": 10.8, "cv_pct": 5.5, "valid": True},
            ],
        )
    ]
    main_window = SimpleNamespace(color_dict={})
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    info_calls = []
    monkeypatch.setattr(
        DropletImagingDialog,
        "refresh_calibration_memory_recommendation",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        DropletImagingDialog,
        "_refresh_manual_control_lock_state",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: info_calls.append(True))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)

    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        main_window=main_window,
        experiment_model=experiment_model,
    )
    settings_calls = []
    _manager.changeSettingsRequested.connect(
        lambda settings, callback: settings_calls.append(dict(settings)) or (callback() if callable(callback) else None)
    )
    dialog._apply_summary_sort(dialog.summary_table_model.column_index("mean_nL"), Qt.DescendingOrder)
    qapp.processEvents()
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    _, raw = dialog._selected_summary_row()
    source_row = raw["_source_row"]
    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    bg = dialog.summary_table_model.data(dialog.summary_table_model.index(source_row, 0), Qt.BackgroundRole)
    assert bg is not None
    marker_col = dialog.summary_table_model.column_index("applied_marker")
    marker_index = dialog.summary_table_model.index(source_row, marker_col)
    assert dialog.summary_table_model.data(marker_index, Qt.DisplayRole) == "✓"
    assert dialog.summary_table_model.data(marker_index, Qt.ToolTipRole) == "Applied to design"
    applied_record = experiment_model.get_applied_imaging_calibration()
    assert tuple(applied_record["source_row_fingerprint"]) == tuple(dialog._summary_row_fingerprint(raw))
    assert "Applied: Run" in dialog.bridge_applied_calibration_label.text()
    assert "Applied: Run" in dialog.summary_applied_calibration_banner.text()
    assert "Manual refuel:" not in dialog.summary_applied_calibration_banner.text()
    _assert_plain_colored_surface(dialog.summary_applied_calibration_banner.styleSheet(), DARK_BLUE)
    assert dialog.bridge_apply_btn.isEnabled() is False
    assert dialog.bridge_apply_btn.text() == "Selected calibration is applied"
    assert settings_calls[-1] == {"print_pulse_width": 1450, "print_pressure": 1.35}
    assert info_calls

    dialog.summary_valid_only_checkbox.setChecked(True)
    qapp.processEvents()
    assert dialog.summary_table_model.data(dialog.summary_table_model.index(source_row, 0), Qt.BackgroundRole) is not None

    dialog.deleteLater()
    qapp.processEvents()
    if hasattr(main_window, "_droplet_imaging_applied_summary_rows"):
        delattr(main_window, "_droplet_imaging_applied_summary_rows")

    reopened, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        main_window=main_window,
        experiment_model=experiment_model,
    )
    reopened_bg = reopened.summary_table_model.data(reopened.summary_table_model.index(source_row, 0), Qt.BackgroundRole)
    assert reopened_bg is not None
    assert reopened.summary_table_model.data(reopened.summary_table_model.index(source_row, marker_col), Qt.DisplayRole) == "✓"

    reopened.deleteLater()


@pytest.mark.parametrize("retry", [False, True])
def test_cross_mode_apply_confirms_and_switches_design_mode(monkeypatch, qapp, tmp_path, retry):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    info_calls = []
    question_calls = []
    launch_calls = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: info_calls.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)

    def confirm(_parent, _title, _message, buttons, *_args):
        question_calls.append(buttons)
        if buttons & calibration_view.QtWidgets.QMessageBox.Retry:
            return calibration_view.QtWidgets.QMessageBox.Retry
        return calibration_view.QtWidgets.QMessageBox.Yes

    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "question", confirm)
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_stock="Water",
        current_mode="droplet",
        active_run_id="run_stream",
        experiment_model=experiment_model,
        post_apply_manual_refuel_check_callback=lambda: launch_calls.append("launch") or True,
    )
    settings_calls = []
    _manager.changeSettingsRequested.connect(
        lambda settings, callback: settings_calls.append(dict(settings)) or (callback() if callable(callback) else None)
    )
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    _, raw = dialog._selected_summary_row()
    assert raw["phase"] == "stream"
    assert raw["printing_mode"] == "stream"
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert "Mode switch: Droplet -> Stream" in dialog.bridge_status_label.text()
    assert dialog.load_selected_button.isEnabled() is False
    assert dialog.recheck_selected_button.isEnabled() is False

    if retry:
        experiment_model._calibration_retry_safe = True
        experiment_model.get_execution_plan_snapshot = lambda: object()
        experiment_model.get_execution_plan_sync_error = lambda: None
        apply = experiment_model.apply_droplet_volume_for_option
        attempts = []

        def retry_with_summary_update(*args, **kwargs):
            attempts.append(dialog._get_loaded_printer_head().get_printing_mode())
            if len(attempts) == 1:
                _manager.characterizationSummaryUpdated.emit()
                raise OSError("injected save failure")
            result = apply(*args, **kwargs)
            _manager.characterizationSummaryUpdated.emit()
            return result

        experiment_model.apply_droplet_volume_for_option = retry_with_summary_update

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    assert question_calls
    if retry:
        assert attempts == ["droplet", "droplet"]
    assert dialog._bridge_preview_payload["original_printing_mode"] == "stream"
    assert dialog._bridge_preview_payload["applied_printing_mode"] == "stream"
    key_opt = experiment_model.find_option_by_reagent_name("Water")
    assert key_opt[1].droplet_nL == pytest.approx(72.6)
    assert key_opt[1].printing_mode == "stream"
    assert dialog._get_loaded_printer_head().get_printing_mode() == "stream"
    applied_record = experiment_model.get_applied_imaging_calibration()
    assert applied_record["printing_mode"] == "stream"
    assert applied_record["original_printing_mode"] == "droplet"
    assert applied_record["applied_printing_mode"] == "stream"
    assert applied_record["run_id"] == "run_stream"
    assert settings_calls[-1] == {"print_pulse_width": 1800, "print_pressure": 1.80}
    assert launch_calls == ["launch"]
    assert not info_calls

    dialog.deleteLater()


@pytest.mark.parametrize(
    "refuel_preflight, expected_status",
    [
        (
            {
                "ok": False,
                "code": "required_refuel_check",
                "message": "Manual refuel check is required.",
            },
            "Manual refuel check is required.",
        ),
        ({"ok": False, "code": "deferred_refuel_check", "message": ""}, "Deferred"),
        ({"ok": True, "code": "passed_refuel_check", "message": ""}, "Passed"),
    ],
)
def test_stream_applied_calibration_banner_includes_manual_refuel_status(
    monkeypatch,
    qapp,
    tmp_path,
    refuel_preflight,
    expected_status,
):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    main_window = SimpleNamespace(
        color_dict={},
        popup_yes_no=Mock(return_value=calibration_view.QtWidgets.QMessageBox.No),
    )
    experiment_model = _build_experiment_model("Water", current_mode="stream")
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
        refuel_preflight=refuel_preflight,
    )
    dialog.controller.mark_manual_refuel_check_deferred = Mock(return_value={"ok": True})
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    banner_text = dialog.summary_applied_calibration_banner.text()
    assert "Applied: Run run_stream" in banner_text
    assert f"Manual refuel: {expected_status}" in banner_text

    dialog.deleteLater()


def test_stream_applied_calibration_banner_handles_refuel_preflight_unavailable(
    monkeypatch,
    qapp,
    tmp_path,
):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    main_window = SimpleNamespace(
        color_dict={},
        popup_yes_no=Mock(return_value=calibration_view.QtWidgets.QMessageBox.No),
    )
    experiment_model = _build_experiment_model("Water", current_mode="stream")
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="stream",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
    )
    delattr(dialog.controller, "get_print_array_refuel_check_preflight")
    dialog.controller.mark_manual_refuel_check_deferred = Mock(return_value={"ok": True})
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    banner_text = dialog.summary_applied_calibration_banner.text()
    assert "Applied: Run run_stream" in banner_text
    assert "Manual refuel: Status unavailable" in banner_text

    dialog.deleteLater()


def test_stream_apply_yes_schedules_manual_refuel_check_and_closes_imager(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    main_window = SimpleNamespace(
        color_dict={},
        popup_yes_no=Mock(return_value=calibration_view.QtWidgets.QMessageBox.Yes),
    )
    launch = Mock(return_value=True)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: calibration_view.QtWidgets.QMessageBox.Yes,
    )
    experiment_model = _install_volume_warning_result(
        _build_experiment_model("Water", current_mode="droplet"),
        _volume_warning_fixture(),
        audit_status="pending",
    )
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="droplet",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
        post_apply_manual_refuel_check_callback=launch,
    )
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    close_calls = []
    monkeypatch.setattr(dialog, "close", lambda: close_calls.append(True))
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    main_window.popup_yes_no.assert_called_once()
    assert "Manual Refuel Check Required" in main_window.popup_yes_no.call_args.args[0]
    assert "Volume warning: 2 reaction rows exceed" in main_window.popup_yes_no.call_args.args[1]
    assert "Affected: A1, B2" in main_window.popup_yes_no.call_args.args[1]
    assert (
        "warning evidence was saved; audit timeline synchronization is pending"
        in main_window.popup_yes_no.call_args.args[1]
    )
    assert main_window.popup_yes_no.call_args.kwargs["parent"] is dialog
    launch.assert_called_once_with()
    assert close_calls == [True]

    dialog.deleteLater()


def test_stream_apply_no_records_manual_refuel_check_deferred(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    main_window = SimpleNamespace(
        color_dict={},
        popup_yes_no=Mock(return_value=calibration_view.QtWidgets.QMessageBox.No),
    )
    launch = Mock(return_value=True)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: calibration_view.QtWidgets.QMessageBox.Yes,
    )
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="droplet",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
        post_apply_manual_refuel_check_callback=launch,
    )
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    dialog.controller.mark_manual_refuel_check_deferred = Mock(return_value={"ok": True})
    close_calls = []
    monkeypatch.setattr(dialog, "close", lambda: close_calls.append(True))
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    main_window.popup_yes_no.assert_called_once()
    assert main_window.popup_yes_no.call_args.kwargs["parent"] is dialog
    dialog.controller.mark_manual_refuel_check_deferred.assert_called_once_with(source="post_apply_prompt")
    launch.assert_not_called()
    assert close_calls == []

    dialog.deleteLater()


def test_droplet_apply_does_not_prompt_for_manual_refuel_check(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    main_window = SimpleNamespace(color_dict={}, popup_yes_no=Mock())
    launch = Mock()
    info_calls = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: info_calls.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        main_window=main_window,
        experiment_model=experiment_model,
        post_apply_manual_refuel_check_callback=launch,
    )
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    dialog.controller.mark_manual_refuel_check_deferred = Mock(return_value={"ok": True})
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    main_window.popup_yes_no.assert_not_called()
    dialog.controller.mark_manual_refuel_check_deferred.assert_not_called()
    launch.assert_not_called()
    assert info_calls

    dialog.deleteLater()


def test_stream_apply_with_settings_failure_skips_immediate_manual_refuel_check(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]

    class FailingSignal:
        def emit(self, *_args, **_kwargs):
            raise RuntimeError("settings unavailable")

    main_window = SimpleNamespace(color_dict={}, popup_yes_no=Mock())
    launch = Mock()
    warnings = []
    info_calls = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: info_calls.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: calibration_view.QtWidgets.QMessageBox.Yes,
    )
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="droplet",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
        post_apply_manual_refuel_check_callback=launch,
    )
    dialog.model.calibration_manager = SimpleNamespace(changeSettingsRequested=FailingSignal())
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    assert any(args[1] == "Settings not changed" for args in warnings)
    main_window.popup_yes_no.assert_not_called()
    launch.assert_not_called()
    assert info_calls

    dialog.deleteLater()


def test_stream_apply_yes_without_launcher_warns_and_keeps_imager_open(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_stream",
            stream_entries=[
                {
                    "timestamp": "2026-03-18T10:01:00Z",
                    "pw_us": 1800,
                    "pressure_psi": 1.80,
                    "predicted_volume_nl": 72.6,
                    "predicted_stream_duration_us": 3950,
                    "flow_fit_status": "ok",
                    "tail_phase_status": "captured",
                }
            ],
        )
    ]
    main_window = SimpleNamespace(
        color_dict={},
        popup_yes_no=Mock(return_value=calibration_view.QtWidgets.QMessageBox.Yes),
    )
    warnings = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: calibration_view.QtWidgets.QMessageBox.Yes,
    )
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_mode="droplet",
        active_run_id="run_stream",
        main_window=main_window,
        experiment_model=experiment_model,
    )
    manager.changeSettingsRequested.connect(
        lambda settings, callback: callback() if callable(callback) else None
    )
    close_calls = []
    monkeypatch.setattr(dialog, "close", lambda: close_calls.append(True))
    stream_row = next(
        idx for idx, row in enumerate(_visible_summary_rows(dialog))
        if row.get("phase") == "stream"
    )
    _select_visible_row(dialog, stream_row)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    assert any(args[1] == "Manual Refuel Check Unavailable" for args in warnings)
    assert close_calls == []

    dialog.deleteLater()


def test_selecting_different_summary_row_keeps_applied_row_highlight(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
                {"timestamp": "2026-03-18T09:02:00Z", "pw_us": 1450, "pressure_psi": 1.35, "mean_nL": 10.8, "cv_pct": 5.5, "valid": True},
            ],
        )
    ]
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        experiment_model=experiment_model,
    )
    dialog.summary_result_set_combo.setCurrentIndex(
        dialog.summary_result_set_combo.findData("all")
    )
    qapp.processEvents()
    dialog._apply_summary_sort(dialog.summary_table_model.column_index("mean_nL"), Qt.DescendingOrder)
    qapp.processEvents()
    _select_visible_row(dialog, 0)
    qapp.processEvents()
    _, applied_raw = dialog._selected_summary_row()
    applied_source_row = applied_raw["_source_row"]

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()
    assert dialog.summary_table_model.data(
        dialog.summary_table_model.index(applied_source_row, 0),
        Qt.BackgroundRole,
    ) is not None

    _select_visible_row(dialog, 1)
    qapp.processEvents()
    _, selected_raw = dialog._selected_summary_row()
    assert selected_raw["_source_row"] != applied_source_row
    assert dialog.summary_table_model.data(
        dialog.summary_table_model.index(applied_source_row, 0),
        Qt.BackgroundRole,
    ) is not None
    assert dialog.bridge_apply_btn.isEnabled() is True
    assert dialog.bridge_apply_btn.text() == "Apply selected calibration to design"
    _assert_plain_colored_surface(dialog.bridge_apply_btn.styleSheet(), DARK_BLUE)

    _select_visible_row(dialog, 0)
    qapp.processEvents()
    assert dialog.bridge_apply_btn.isEnabled() is False
    assert dialog.bridge_apply_btn.text() == "Selected calibration is applied"
    assert DARK_BLUE not in dialog.bridge_apply_btn.styleSheet()

    dialog.deleteLater()


def test_load_selected_summary_row_does_not_create_applied_record(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        experiment_model=experiment_model,
    )
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    dialog.load_selected_summary_row()
    qapp.processEvents()

    assert experiment_model.get_applied_imaging_calibration() is None
    marker_col = dialog.summary_table_model.column_index("applied_marker")
    assert dialog.summary_table_model.data(dialog.summary_table_model.index(0, marker_col), Qt.DisplayRole) == ""
    assert dialog.summary_table_model.data(dialog.summary_table_model.index(0, 0), Qt.BackgroundRole) is None
    assert "No calibration applied" in dialog.summary_applied_calibration_banner.text()

    dialog.deleteLater()


def test_apply_fill_calibration_sets_print_parameters(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "fill_run",
            stock="Fill",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1325, "pressure_psi": 0.95, "mean_nL": 9.5, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    experiment_model = _build_experiment_model("Fill", current_mode="droplet")
    dialog, manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        current_stock="Fill",
        active_run_id="fill_run",
        experiment_model=experiment_model,
    )
    settings_calls = []
    manager.changeSettingsRequested.connect(
        lambda settings, callback: settings_calls.append(dict(settings)) or (callback() if callable(callback) else None)
    )
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    assert experiment_model.get_applied_imaging_calibration()["is_fill"] is True
    assert settings_calls[-1] == {"print_pulse_width": 1325, "print_pressure": 0.95}

    dialog.deleteLater()


def test_apply_calibration_warns_when_settings_cannot_be_changed(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]

    class FailingSignal:
        def emit(self, *_args, **_kwargs):
            raise RuntimeError("settings unavailable")

    warnings = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    experiment_model = _build_experiment_model("Water", current_mode="droplet")
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
        experiment_model=experiment_model,
    )
    dialog.model.calibration_manager = SimpleNamespace(changeSettingsRequested=FailingSignal())
    dialog.controller = SimpleNamespace()
    _select_visible_row(dialog, 0)
    qapp.processEvents()

    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()

    assert experiment_model.get_applied_imaging_calibration() is not None
    assert any(args[1] == "Settings not changed" for args in warnings)

    dialog.deleteLater()


def test_close_without_applied_calibration_prompts_and_cancel_keeps_open(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    prompt_calls = []
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: prompt_calls.append(args) or calibration_view.QtWidgets.QMessageBox.No,
    )
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
    )
    event = _FakeCloseEvent()

    dialog.closeEvent(event)

    assert prompt_calls
    assert event.ignored is True
    assert event.accepted is False
    assert getattr(dialog, "_stream_capture_dialog_closing", False) is False

    dialog.deleteLater()


def test_close_with_applied_calibration_does_not_prompt(monkeypatch, qapp, tmp_path):
    runs = [
        _make_run(
            "run_focus",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True},
            ],
        )
    ]
    prompt_calls = []
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(calibration_view.QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        calibration_view.QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: prompt_calls.append(args) or calibration_view.QtWidgets.QMessageBox.No,
    )
    dialog, _manager = _build_dialog(
        monkeypatch,
        qapp,
        tmp_path,
        runs,
        active_run_id="run_focus",
    )
    _select_visible_row(dialog, 0)
    qapp.processEvents()
    dialog._apply_previewed_droplet_volume()
    qapp.processEvents()
    event = _FakeCloseEvent()

    dialog.closeEvent(event)

    assert prompt_calls == []
    assert event.accepted is True
    assert event.ignored is False

    dialog.deleteLater()


def test_results_history_dialog_is_browse_only_and_defaults_to_all_rows(
    monkeypatch, qapp, qtbot, tmp_path
):
    runs = [
        _make_run(
            "run_old",
            sweep_entries=[
                {"timestamp": "2026-03-17T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.00, "mean_nL": 8.0, "cv_pct": 5.0, "valid": True}
            ],
        ),
        _make_run(
            "run_new",
            sweep_entries=[
                {"timestamp": "2026-03-18T09:00:00Z", "pw_us": 1400, "pressure_psi": 1.20, "mean_nL": 10.0, "cv_pct": 4.0, "valid": True}
            ],
            search_entries=[
                {"timestamp": "2026-03-18T09:10:00Z", "pw_us": 1500, "pressure_psi": 1.50, "mean_nL": 11.5, "cv_pct": 6.0, "valid": False, "invalid_reason": "ratio_limit"},
            ],
        ),
    ]
    dialog, _manager = _build_dialog(monkeypatch, qapp, tmp_path, runs)

    dialog.summary_history_button.click()
    qapp.processEvents()
    history = dialog.summary_history_dialog

    assert history.isVisible()
    assert history.history_result_set_combo.currentData() == "all"
    assert history.history_table_proxy_model.rowCount() == 3
    assert history.history_table_model.column_index("timestamp_display") >= 0
    assert history.history_showing_label.text() == "Showing 3 of 3 results"
    assert not hasattr(history, "load_selected_button")

    table = history.history_table
    proxy = history.history_table_proxy_model
    old_index = next(
        index
        for index in range(proxy.rowCount())
        if proxy.index(index, 0).data(calibration_view.SUMMARY_RAW_ROW_ROLE)["mean_nL"] == 8.0
    )
    table.selectRow(old_index)
    selected = table.currentIndex().data(calibration_view.SUMMARY_RAW_ROW_ROLE)
    header = table.horizontalHeader()
    column = history.history_table_model.column_index("mean_nL")
    center = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
    qtbot.mouseClick(
        header.viewport(), Qt.LeftButton, pos=QPoint(center, header.height() // 2)
    )
    assert table.currentIndex().row() == 0
    after_sort = table.currentIndex().data(calibration_view.SUMMARY_RAW_ROW_ROLE)
    assert after_sort["row_identity_key"] == selected["row_identity_key"]

    history.history_valid_only_checkbox.click()
    assert history.history_showing_label.text() == "Showing 2 of 3 results"
    (remaining,) = table.selectionModel().selectedRows()
    after_filter = remaining.data(calibration_view.SUMMARY_RAW_ROW_ROLE)
    assert after_filter["row_identity_key"] == selected["row_identity_key"]
    assert dialog.summary_result_set_combo.currentData() == "latest"

    history.findChild(QDialogButtonBox).button(QDialogButtonBox.Close).click()
    assert not history.isVisible()
    dialog.deleteLater()


def test_applied_row_fingerprint_context_uses_plan_stock_and_durable_head_id():
    dialog = DropletImagingDialog.__new__(DropletImagingDialog)
    plan = SimpleNamespace(plan_id="plan-1", plan_revision=3)
    current_head = {
        "value": SimpleNamespace(
            printer_head_id="durable-fill-head",
            serial="legacy-serial-a",
            get_stock_id=lambda: "Water_1.00_--",
        )
    }
    experiment_model = SimpleNamespace(
        get_execution_plan_snapshot=lambda: plan,
        _printer_head_identity=lambda head: head.printer_head_id,
    )
    dialog.model = SimpleNamespace(
        experiment_model=experiment_model,
        rack_model=SimpleNamespace(
            get_gripper_printer_head=lambda: current_head["value"]
        ),
    )

    first = dialog._get_current_reagent_context_key()
    current_head["value"] = SimpleNamespace(
        printer_head_id="durable-fill-head",
        serial="legacy-serial-b",
        get_stock_id=lambda: "Water_1.00_--",
    )
    reconstructed = dialog._get_current_reagent_context_key()
    current_head["value"] = SimpleNamespace(
        printer_head_id="different-head",
        serial="legacy-serial-b",
        get_stock_id=lambda: "Water_1.00_--",
    )
    different = dialog._get_current_reagent_context_key()

    assert reconstructed == first
    assert different != first
