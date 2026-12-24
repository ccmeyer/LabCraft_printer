from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import CaptureDiagnostics
from Controller import Controller, DropletCapturePerformanceDiagnostics


def test_capture_diagnostics_runs_standalone_and_controller_reexports_it(tmp_path):
    assert (
        DropletCapturePerformanceDiagnostics
        is CaptureDiagnostics.DropletCapturePerformanceDiagnostics
    )
    source = Path(CaptureDiagnostics.__file__)
    (tmp_path / source.name).write_bytes(source.read_bytes())
    probe = """
import json
import sys

sys.path.insert(0, ".")
from CaptureDiagnostics import DropletCapturePerformanceDiagnostics

diagnostics = DropletCapturePerformanceDiagnostics()
diagnostics.set_enabled(True)
diagnostics.record("controller_completion_received", {
    "request_id": "r1",
    "capture_context": "{'capture_diag_id': 'capture-1'}",
    "status": "success",
})
snapshot = json.loads(json.dumps(diagnostics.build_snapshot()))
assert snapshot["calibration_capture_summaries"][0]["capture_diag_id"] == "capture-1"
assert snapshot["request_summaries"][0]["status"] == "success"
"""
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", probe],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )


def test_droplet_capture_perf_disabled_recording_is_noop():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=3)

    assert diagnostics.record("ui_trigger_received", {"request_id": "a"}) is None
    assert diagnostics.build_snapshot()["event_count"] == 0


def test_droplet_capture_perf_default_buffer_is_large_enough_for_calibration_runs():
    diagnostics = DropletCapturePerformanceDiagnostics()

    assert diagnostics.max_events == 20000


def test_droplet_capture_perf_enabled_events_are_bounded_and_json_safe():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=2)
    diagnostics.set_enabled(True)

    diagnostics.record("ui_trigger_received", {"request_id": "old"})
    diagnostics.record("ui_request_returned", {"request_id": "new", "accepted": True})
    diagnostics.record("controller_completion_received", {"request_id": "new", "status": "success"})
    snapshot = diagnostics.build_snapshot(reason="unit_test")

    assert snapshot["kind"] == "droplet_capture_performance_snapshot"
    assert snapshot["schema_version"] == 11
    assert snapshot["reason"] == "unit_test"
    assert snapshot["event_count"] == 2
    assert snapshot["event_counts"]["controller_completion_received"] == 1
    assert [row["request_id"] for row in snapshot["event_log_tail"]] == ["new", "new"]
    json.dumps(snapshot)


def test_droplet_capture_perf_snapshot_summarizes_timings():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=10)
    diagnostics.set_enabled(True)

    diagnostics.record("ui_trigger_received", {"ui_sequence": 1})
    diagnostics.record("ui_request_returned", {"ui_sequence": 1, "request_id": "r1", "accepted": True})
    diagnostics.record(
        "controller_completion_received",
        {
            "request_id": "r1",
            "status": "success",
            "cap_id": 12,
            "generation": 44,
            "backend_id": 1,
            "queue_to_worker_start_ms": 1.5,
            "worker_duration_ms": 8.0,
            "worker_complete_to_controller_ms": 0.25,
        },
    )
    diagnostics.record("camera_phase", {"request_id": "r1", "phase": "edge_wait_start", "elapsed_ms": 6.0})
    diagnostics.record("camera_phase", {"request_id": "r1", "phase": "early_arm_mark", "elapsed_ms": 5.0})
    diagnostics.record("camera_phase", {"request_id": "r1", "phase": "edge_wait_done", "elapsed_ms": 12.5})
    diagnostics.record("camera_phase", {"request_id": "r1", "phase": "arm_start", "elapsed_ms": 13.0})
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "r1",
            "phase": "retry_attempt_result",
            "elapsed_ms": 61.0,
            "reason": "threshold",
            "mean": 180.0,
            "threshold": 29.0,
            "make_array_ms": 4.5,
            "signal_mean_ms": 1.25,
            "rotate_ms": 2.0,
            "frame_select_reason": "threshold",
            "cap_seen": 1,
            "cap_max_new": 10,
            "capture_profile": "single_stream_detection",
            "requested_profile": "default",
            "effective_profile": "single_stream_detection",
            "fallback_active": True,
            "fallback_reason": "dual_stream_lores_failed",
            "fallback_error": "lores unavailable",
            "signal_stride": 4,
            "signal_channel": 1,
            "cap_emit_rotate": True,
            "detection_stream": "lores",
            "lores_size": [320, 240],
            "lores_format": "YUV420",
            "lores_make_array_ms": 0.12,
            "lores_signal_mean_ms": 0.15,
            "main_make_array_ms": 4.5,
            "main_converted_for_selected_frame": True,
            "capture_arm_timing_mode": "early_after_trigger_pulse",
            "early_arm_mark": True,
            "early_arm_to_ack_ms": 7.5,
            "early_arm_to_result_ms": 56.0,
            "buffered_post_arm_frames": 2,
            "buffered_threshold_selected": True,
            "selected_frame_index": 42,
            "selected_frame_interval_ms": 19.8,
            "selected_frame_index_after_ack": 1,
            "selected_frame_done_after_ack_ms": 20.4,
            "stream_main_size": [1456, 1088],
            "stream_main_format": "RGB888",
            "stream_buffer_count": 3,
            "configured_exposure_time_us": 20000,
            "configured_frame_duration_us": 20000,
            "selected_metadata_exposure_time_us": 19984,
            "selected_metadata_frame_duration_us": 20000,
            "selected_metadata_sensor_timestamp_ns": 123456789,
        },
    )
    diagnostics.record("controller_pending_cleared", {"request_id": "r1"})
    diagnostics.record("ui_pending_cleared", {"request_id": "r1"})

    snapshot = diagnostics.build_snapshot()

    request_summary = snapshot["request_summaries"][0]
    assert request_summary["request_id"] == "r1"
    assert request_summary["status"] == "success"
    assert request_summary["queue_to_worker_start_ms"] == 1.5
    assert request_summary["worker_duration_ms"] == 8.0
    assert request_summary["worker_complete_to_controller_ms"] == 0.25
    assert request_summary["edge_wait_duration_ms"] == 6.5
    assert request_summary["post_ack_to_result_ms"] == 48.5
    assert request_summary["arm_to_result_ms"] == 48.0
    assert request_summary["make_array_ms"] == 4.5
    assert request_summary["signal_mean_ms"] == 1.25
    assert request_summary["rotate_ms"] == 2.0
    assert request_summary["frame_select_reason"] == "threshold"
    assert request_summary["selected_frame_mean"] == 180.0
    assert request_summary["selected_frame_threshold"] == 29.0
    assert request_summary["cap_seen"] == 1
    assert request_summary["cap_max_new"] == 10
    assert request_summary["capture_profile"] == "single_stream_detection"
    assert request_summary["requested_profile"] == "default"
    assert request_summary["effective_profile"] == "single_stream_detection"
    assert request_summary["capture_profile_fallback_active"] is True
    assert request_summary["capture_profile_fallback_reason"] == "dual_stream_lores_failed"
    assert request_summary["capture_profile_fallback_error"] == "lores unavailable"
    assert request_summary["signal_stride"] == 4
    assert request_summary["signal_channel"] == 1
    assert request_summary["cap_emit_rotate"] is True
    assert request_summary["detection_stream"] == "lores"
    assert request_summary["lores_size"] == [320, 240]
    assert request_summary["lores_format"] == "YUV420"
    assert request_summary["lores_make_array_ms"] == 0.12
    assert request_summary["lores_signal_mean_ms"] == 0.15
    assert request_summary["main_make_array_ms"] == 4.5
    assert request_summary["main_converted_for_selected_frame"] is True
    assert request_summary["capture_arm_timing_mode"] == "early_after_trigger_pulse"
    assert request_summary["early_arm_mark"] is True
    assert request_summary["early_arm_to_ack_ms"] == 7.5
    assert request_summary["early_arm_to_result_ms"] == 56.0
    assert request_summary["buffered_post_arm_frames"] == 2
    assert request_summary["buffered_threshold_selected"] is True
    assert request_summary["selected_frame_index"] == 42
    assert request_summary["selected_frame_interval_ms"] == 19.8
    assert request_summary["selected_frame_index_after_ack"] == 1
    assert request_summary["selected_frame_done_after_ack_ms"] == 20.4
    assert request_summary["stream_main_size"] == [1456, 1088]
    assert request_summary["stream_main_format"] == "RGB888"
    assert request_summary["stream_buffer_count"] == 3
    assert request_summary["configured_exposure_time_us"] == 20000
    assert request_summary["configured_frame_duration_us"] == 20000
    assert request_summary["selected_metadata_exposure_time_us"] == 19984
    assert request_summary["selected_metadata_frame_duration_us"] == 20000
    assert request_summary["selected_metadata_sensor_timestamp_ns"] == 123456789
    assert request_summary["controller_completion_to_pending_clear_ms"] is not None
    assert snapshot["ui_sequence_summaries"][0]["accepted"] is True


def test_compact_camera_summary_matches_legacy_phase_projection():
    completion = {
        "request_id": "r-parity",
        "status": "success",
        "queue_to_worker_start_ms": 1.0,
        "worker_duration_ms": 10.0,
        "worker_complete_to_controller_ms": 0.5,
    }
    legacy = DropletCapturePerformanceDiagnostics(max_events=20)
    legacy.set_enabled(True)
    legacy.record("controller_completion_received", completion)
    legacy.record("camera_phase", {"request_id": "r-parity", "phase": "edge_wait_start", "elapsed_ms": 2.0})
    legacy.record("camera_phase", {"request_id": "r-parity", "phase": "edge_wait_done", "elapsed_ms": 8.0})
    legacy.record("camera_phase", {"request_id": "r-parity", "phase": "arm_start", "elapsed_ms": 9.0})
    legacy.record(
        "camera_phase",
        {
            "request_id": "r-parity",
            "phase": "retry_attempt_result",
            "elapsed_ms": 20.0,
            "mean": 100.0,
            "threshold": 25.0,
            "make_array_ms": 3.0,
            "signal_mean_ms": 0.5,
            "rotate_ms": 1.0,
            "frame_select_reason": "threshold",
            "cap_seen": 2,
            "cap_max_new": 10,
        },
    )

    compact = DropletCapturePerformanceDiagnostics(max_events=20)
    compact.set_enabled(True)
    compact.record("controller_completion_received", completion)
    compact.record(
        "camera_capture_summary",
        {
            "request_id": "r-parity",
            "edge_wait_duration_ms": 6.0,
            "post_ack_to_result_ms": 12.0,
            "arm_to_result_ms": 11.0,
            "selected_frame_mean": 100.0,
            "selected_frame_threshold": 25.0,
            "make_array_ms": 3.0,
            "signal_mean_ms": 0.5,
            "rotate_ms": 1.0,
            "frame_select_reason": "threshold",
            "cap_seen": 2,
            "cap_max_new": 10,
        },
    )

    legacy_summary = legacy.build_snapshot()["request_summaries"][0]
    compact_summary = compact.build_snapshot()["request_summaries"][0]
    fields = (
        "edge_wait_duration_ms",
        "post_ack_to_result_ms",
        "arm_to_result_ms",
        "selected_frame_mean",
        "selected_frame_threshold",
        "make_array_ms",
        "signal_mean_ms",
        "rotate_ms",
        "frame_select_reason",
        "cap_seen",
        "cap_max_new",
    )
    assert {field: compact_summary[field] for field in fields} == {
        field: legacy_summary[field] for field in fields
    }


def test_schema_11_snapshot_aggregates_ui_work_without_raw_samples():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=20)
    diagnostics.set_enabled(True)
    for duration in (1.0, 2.0, 3.0, 4.0):
        diagnostics.record("model_image_updated", {"duration_ms": duration})
    diagnostics.record("calibration_callback_handled", {"duration_ms": 6.0})
    diagnostics.record("image_rendered", {"duration_ms": 8.0})
    diagnostics.record("characterization_summary_refreshed", {"duration_ms": 10.0})

    snapshot = diagnostics.build_snapshot(
        runtime_summaries={
            "calibration_ui_refresh": {
                "request_count": 100,
                "batch_count": 1,
                "max_pending_count": 1,
            }
        }
    )

    assert snapshot["schema_version"] == 11
    assert snapshot["ui_work_summaries"]["model_ui_image_update"] == {
        "count": 4,
        "median_ms": 2.5,
        "p95_ms": 4.0,
        "maximum_ms": 4.0,
    }
    assert snapshot["ui_work_summaries"]["calibration_callback_handling"]["count"] == 1
    assert snapshot["ui_work_summaries"]["image_rendering"]["maximum_ms"] == 8.0
    assert snapshot["ui_work_summaries"]["characterization_summary_refresh"]["p95_ms"] == 10.0
    assert snapshot["runtime_summaries"]["calibration_ui_refresh"] == {
        "request_count": 100,
        "batch_count": 1,
        "max_pending_count": 1,
    }


def test_controller_exposes_droplet_capture_profile_state():
    controller = Controller.__new__(Controller)
    controller.machine = SimpleNamespace(
        get_droplet_capture_profile=Mock(return_value="single_stream_detection"),
        get_droplet_capture_profile_state=Mock(
            return_value={
                "requested_profile": "default",
                "effective_profile": "single_stream_detection",
                "fallback_active": True,
                "fallback_reason": "dual_stream_config_failed",
                "fallback_error": "create failed",
            }
        ),
    )

    state = Controller.get_droplet_capture_profile_state(controller)

    assert state["requested_profile"] == "default"
    assert state["effective_profile"] == "single_stream_detection"
    assert state["fallback_active"] is True
    assert state["fallback_reason"] == "dual_stream_config_failed"


def test_droplet_capture_perf_snapshot_summarizes_calibration_capture_and_settings():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=20)
    diagnostics.set_enabled(True)

    diagnostics.record(
        "calibration_process_started",
        {
            "calibration_run_id": "run-1",
            "calibration_run_index": 0,
            "calibration_process_instance_id": "proc-1",
            "calibration_process_instance_index": 1,
            "calibration_process": "NozzlePositionCalibrationProcess",
            "calibration_phase": "nozzle_position",
        },
    )
    diagnostics.record(
        "calibration_capture_attempt_started",
        {
            "capture_diag_id": "cap-diag-1",
            "calibration_run_id": "run-1",
            "calibration_run_index": 0,
            "calibration_process_instance_id": "proc-1",
            "calibration_process_instance_index": 1,
            "calibration_process": "NozzlePositionCalibrationProcess",
            "calibration_phase": "nozzle_position",
            "stage_text": "Capturing background image",
            "set_attr": "background_image",
            "capture_role": "background",
            "attempt": 1,
            "attempts_total": 3,
        },
    )
    diagnostics.record(
        "calibration_capture_callback_received",
        {
            "capture_diag_id": "cap-diag-1",
            "request_id": "request-1",
            "capture_status": "success",
            "frame_present": True,
        },
    )
    diagnostics.record(
        "calibration_capture_result",
        {
            "capture_diag_id": "cap-diag-1",
            "request_id": "request-1",
            "status": "success",
            "capture_status": "success",
        },
    )
    diagnostics.record(
        "calibration_settings_requested",
        {
            "settings_request_id": "settings-1",
            "calibration_run_id": "run-1",
            "calibration_process_instance_id": "proc-1",
            "calibration_process_instance_index": 1,
            "calibration_process": "NozzlePositionCalibrationProcess",
            "calibration_phase": "nozzle_position",
            "context": "background",
            "requested_settings": {"flash_delay": 6100},
        },
    )
    diagnostics.record(
        "calibration_settings_bound",
        {
            "settings_request_id": "settings-1",
            "commands": [{"command_number": 44, "command_type": "SET_DELAY_F", "setting_key": "flash_delay"}],
            "completion_command_number": 44,
        },
    )
    diagnostics.record(
        "calibration_settings_completed",
        {
            "settings_request_id": "settings-1",
            "commands": [
                {
                    "command_number": 44,
                    "command_type": "SET_DELAY_F",
                    "setting_key": "flash_delay",
                    "status": "Completed",
                    "queued_ms": 2.0,
                    "sent_ms": 4.0,
                    "accepted_ms": 6.0,
                    "executing_ms": 8.0,
                    "completed_ms": 42.5,
                }
            ],
            "stall_hint": "unknown",
        },
    )
    diagnostics.record(
        "calibration_process_completed",
        {
            "calibration_run_id": "run-1",
            "calibration_run_index": 0,
            "calibration_process_instance_id": "proc-1",
            "calibration_process_instance_index": 1,
            "calibration_process": "NozzlePositionCalibrationProcess",
            "calibration_phase": "nozzle_position",
        },
    )

    snapshot = diagnostics.build_snapshot()

    process_summary = snapshot["calibration_process_summaries"][0]
    assert process_summary["calibration_process"] == "NozzlePositionCalibrationProcess"
    assert process_summary["calibration_process_instance_id"] == "proc-1"
    assert process_summary["calibration_process_instance_index"] == 1
    assert process_summary["capture_count"] == 1
    assert process_summary["settings_count"] == 1
    assert process_summary["terminal_event_kind"] == "calibration_process_completed"

    capture_summary = snapshot["calibration_capture_summaries"][0]
    assert capture_summary["capture_diag_id"] == "cap-diag-1"
    assert capture_summary["request_id"] == "request-1"
    assert capture_summary["calibration_run_index"] == 0
    assert capture_summary["calibration_process_instance_id"] == "proc-1"
    assert capture_summary["calibration_process_instance_index"] == 1
    assert capture_summary["set_attr"] == "background_image"
    assert capture_summary["status"] == "success"

    settings_summary = snapshot["settings_request_summaries"][0]
    assert settings_summary["settings_request_id"] == "settings-1"
    assert settings_summary["command_count"] == 1
    assert settings_summary["completion_command_number"] == 44
    assert settings_summary["calibration_process_instance_id"] == "proc-1"
    assert settings_summary["command_status_counts"] == {"Completed": 1}
    assert settings_summary["max_command_completed_ms"] == 42.5
    assert settings_summary["completion_command_completed_ms"] == 42.5
    assert settings_summary["slowest_command"]["command_number"] == 44
    assert settings_summary["stall_hint"] == "unknown"


def test_droplet_capture_perf_snapshot_separates_repeated_process_instances():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=20)
    diagnostics.set_enabled(True)

    for index in (1, 2):
        instance_id = f"proc-{index}"
        diagnostics.record(
            "calibration_process_started",
            {
                "calibration_run_id": "run-1",
                "calibration_run_index": 0,
                "calibration_process_instance_id": instance_id,
                "calibration_process_instance_index": index,
                "calibration_process": "NozzlePositionCalibrationProcess",
                "calibration_phase": "nozzle_position",
            },
        )
        diagnostics.record(
            "calibration_capture_attempt_started",
            {
                "capture_diag_id": f"cap-{index}",
                "calibration_process_instance_id": instance_id,
                "calibration_process_instance_index": index,
                "calibration_process": "NozzlePositionCalibrationProcess",
                "calibration_phase": "nozzle_position",
                "attempt": 1,
            },
        )
        diagnostics.record(
            "calibration_process_completed",
            {
                "calibration_run_id": "run-1",
                "calibration_run_index": 0,
                "calibration_process_instance_id": instance_id,
                "calibration_process_instance_index": index,
                "calibration_process": "NozzlePositionCalibrationProcess",
                "calibration_phase": "nozzle_position",
            },
        )

    snapshot = diagnostics.build_snapshot()

    summaries = sorted(
        snapshot["calibration_process_summaries"],
        key=lambda item: item["calibration_process_instance_index"],
    )
    assert len(summaries) == 2
    assert [item["calibration_process_instance_id"] for item in summaries] == ["proc-1", "proc-2"]
    assert [item["capture_count"] for item in summaries] == [1, 1]


def test_droplet_capture_perf_snapshot_recovers_nested_capture_context():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=20)
    diagnostics.set_enabled(True)
    capture_context = {
        "kind": "calibration_capture",
        "capture_diag_id": "cap-nested",
        "calibration_run_id": "run-nested",
        "calibration_run_index": 0,
        "calibration_process": "NozzleFocusCalibrationProcess",
        "calibration_phase": "focus",
        "stage_text": "Capturing focus frame",
        "set_attr": "droplet_image",
        "capture_role": "focus_frame",
        "attempt": 2,
        "attempts_total": 7,
    }

    diagnostics.record(
        "controller_request_received",
        {
            "request_id": "request-nested",
            "capture_context": capture_context,
        },
    )
    diagnostics.record("camera_phase", {"request_id": "request-nested", "phase": "trigger_high"})
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "request-nested",
            "phase": "edge_wait_start",
            "elapsed_ms": 6.0,
        },
    )
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "request-nested",
            "phase": "early_arm_mark",
            "elapsed_ms": 5.5,
        },
    )
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "request-nested",
            "phase": "edge_wait_done",
            "fired": True,
            "elapsed_ms": 155.5,
        },
    )
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "request-nested",
            "phase": "arm_start",
            "elapsed_ms": 156.0,
        },
    )
    diagnostics.record(
        "camera_phase",
        {
            "request_id": "request-nested",
            "phase": "retry_attempt_result",
            "elapsed_ms": 190.0,
            "reason": "threshold",
            "mean": 200.0,
            "threshold": 29.0,
            "make_array_ms": 3.0,
            "signal_mean_ms": 0.75,
            "rotate_ms": 1.5,
            "frame_select_reason": "threshold",
            "cap_seen": 1,
            "cap_max_new": 10,
            "capture_profile": "legacy_full_rgb",
            "signal_stride": 1,
            "signal_channel": None,
            "cap_emit_rotate": True,
            "detection_stream": "lores",
            "lores_size": [320, 240],
            "lores_format": "YUV420",
            "lores_make_array_ms": 0.1,
            "lores_signal_mean_ms": 0.14,
            "main_make_array_ms": 3.0,
            "main_converted_for_selected_frame": True,
            "capture_arm_timing_mode": "early_after_trigger_pulse",
            "early_arm_mark": True,
            "early_arm_to_ack_ms": 150.0,
            "early_arm_to_result_ms": 184.5,
            "buffered_post_arm_frames": 3,
            "buffered_threshold_selected": True,
            "selected_frame_index": 84,
            "selected_frame_interval_ms": 18.5,
            "selected_frame_index_after_ack": 2,
            "selected_frame_done_after_ack_ms": 36.0,
            "stream_main_size": [1456, 1088],
            "stream_main_format": "RGB888",
            "stream_buffer_count": 3,
            "configured_exposure_time_us": 12000,
            "configured_frame_duration_us": 12000,
            "selected_metadata_exposure_time_us": 11991,
            "selected_metadata_frame_duration_us": 12000,
            "selected_metadata_sensor_timestamp_ns": 987654321,
        },
    )
    diagnostics.record(
        "controller_completion_received",
        {
            "request_id": "request-nested",
            "status": "success",
            "worker_duration_ms": 40.0,
            "queue_to_worker_start_ms": 1.0,
            "worker_complete_to_controller_ms": 0.5,
        },
    )

    snapshot = diagnostics.build_snapshot()

    capture_summary = snapshot["calibration_capture_summaries"][0]
    assert capture_summary["capture_diag_id"] == "cap-nested"
    assert capture_summary["request_id"] == "request-nested"
    assert capture_summary["calibration_run_index"] == 0
    assert capture_summary["calibration_process"] == "NozzleFocusCalibrationProcess"
    assert capture_summary["stage_text"] == "Capturing focus frame"
    assert capture_summary["capture_role"] == "focus_frame"
    assert capture_summary["attempts_total"] == 7
    assert capture_summary["status"] == "success"
    assert capture_summary["worker_duration_ms"] == 40.0
    assert capture_summary["trigger_count"] == 1
    assert capture_summary["edge_wait_done_count"] == 1
    assert capture_summary["edge_timeout_count"] == 0
    assert capture_summary["delayed_ack_count"] == 1
    assert capture_summary["retry_reasons"] == ["threshold"]
    assert capture_summary["edge_wait_duration_ms"] == 149.5
    assert capture_summary["post_ack_to_result_ms"] == 34.5
    assert capture_summary["arm_to_result_ms"] == 34.0
    assert capture_summary["make_array_ms"] == 3.0
    assert capture_summary["signal_mean_ms"] == 0.75
    assert capture_summary["rotate_ms"] == 1.5
    assert capture_summary["frame_select_reason"] == "threshold"
    assert capture_summary["selected_frame_mean"] == 200.0
    assert capture_summary["selected_frame_threshold"] == 29.0
    assert capture_summary["cap_seen"] == 1
    assert capture_summary["cap_max_new"] == 10
    assert capture_summary["capture_profile"] == "legacy_full_rgb"
    assert capture_summary["signal_stride"] == 1
    assert capture_summary["signal_channel"] is None
    assert capture_summary["cap_emit_rotate"] is True
    assert capture_summary["detection_stream"] == "lores"
    assert capture_summary["lores_size"] == [320, 240]
    assert capture_summary["lores_format"] == "YUV420"
    assert capture_summary["lores_make_array_ms"] == 0.1
    assert capture_summary["lores_signal_mean_ms"] == 0.14
    assert capture_summary["main_make_array_ms"] == 3.0
    assert capture_summary["main_converted_for_selected_frame"] is True
    assert capture_summary["capture_arm_timing_mode"] == "early_after_trigger_pulse"
    assert capture_summary["early_arm_mark"] is True
    assert capture_summary["early_arm_to_ack_ms"] == 150.0
    assert capture_summary["early_arm_to_result_ms"] == 184.5
    assert capture_summary["buffered_post_arm_frames"] == 3
    assert capture_summary["buffered_threshold_selected"] is True
    assert capture_summary["selected_frame_index"] == 84
    assert capture_summary["selected_frame_interval_ms"] == 18.5
    assert capture_summary["selected_frame_index_after_ack"] == 2
    assert capture_summary["selected_frame_done_after_ack_ms"] == 36.0
    assert capture_summary["stream_main_size"] == [1456, 1088]
    assert capture_summary["stream_main_format"] == "RGB888"
    assert capture_summary["stream_buffer_count"] == 3
    assert capture_summary["configured_exposure_time_us"] == 12000
    assert capture_summary["configured_frame_duration_us"] == 12000
    assert capture_summary["selected_metadata_exposure_time_us"] == 11991
    assert capture_summary["selected_metadata_frame_duration_us"] == 12000
    assert capture_summary["selected_metadata_sensor_timestamp_ns"] == 987654321


def test_droplet_capture_perf_snapshot_parses_stringified_capture_context_only_on_export():
    diagnostics = DropletCapturePerformanceDiagnostics(max_events=10)
    diagnostics.set_enabled(True)
    capture_context = {
        "capture_diag_id": "cap-string",
        "calibration_process": "TrajectoryCalibrationProcess",
        "calibration_phase": "trajectory",
        "capture_role": "trajectory_frame",
    }

    diagnostics.record(
        "controller_completion_received",
        {
            "request_id": "request-string",
            "capture_context": str(capture_context),
            "status": "success",
        },
    )

    assert diagnostics.events[0]["capture_context"] == str(capture_context)

    snapshot = diagnostics.build_snapshot()
    capture_summary = snapshot["calibration_capture_summaries"][0]
    assert capture_summary["capture_diag_id"] == "cap-string"
    assert capture_summary["request_id"] == "request-string"
    assert capture_summary["calibration_process"] == "TrajectoryCalibrationProcess"
    assert capture_summary["capture_role"] == "trajectory_frame"


def test_controller_writes_droplet_capture_perf_snapshot(tmp_path):
    controller = Controller.__new__(Controller)
    controller.model = SimpleNamespace(experiment_model=SimpleNamespace(experiment_dir_path=str(tmp_path)))
    controller.set_droplet_capture_performance_diagnostics_enabled(True)
    controller.record_droplet_capture_performance_marker("ui_trigger_received", {"ui_sequence": 1})

    path = controller.write_droplet_capture_performance_snapshot(reason="unit_test")

    assert path.parent == tmp_path / "calibration_recordings" / "droplet_capture_performance"
    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["reason"] == "unit_test"
    assert payload["event_count"] == 3
    assert {
        row["event_kind"] for row in payload["event_log_tail"]
    } == {
        "diagnostics_enabled",
        "calibration_diagnostics_bridge_status",
        "ui_trigger_received",
    }


class _SignalStub:
    def __init__(self):
        self._slots = []

    def connect(self, slot, *_args):
        self._slots.append(slot)

    def emit(self, *args):
        for slot in list(self._slots):
            slot(*args)


def test_controller_bridges_calibration_performance_markers():
    manager_enabled = {"value": False}

    def _set_manager_enabled(enabled):
        manager_enabled["value"] = bool(enabled)

    manager = SimpleNamespace(
        capturePerformanceDiagnosticEvent=_SignalStub(),
        set_capture_performance_diagnostics_enabled=_set_manager_enabled,
        is_capture_performance_diagnostics_enabled=lambda: manager_enabled["value"],
    )
    controller = Controller.__new__(Controller)
    controller.model = SimpleNamespace(calibration_manager=manager)
    controller._connect_calibration_capture_performance_diagnostics()

    controller.set_droplet_capture_performance_diagnostics_enabled(True)
    controller._connect_calibration_capture_performance_diagnostics()
    manager.capturePerformanceDiagnosticEvent.emit(
        "calibration_stage_changed",
        {"calibration_process": "NozzlePositionCalibrationProcess", "stage_text": "Capturing"},
    )

    snapshot = controller.build_droplet_capture_performance_snapshot()
    assert snapshot["event_count"] == 3
    assert snapshot["event_log_tail"][0]["event_kind"] == "diagnostics_enabled"
    assert snapshot["event_log_tail"][0]["max_events"] == 20000
    assert snapshot["event_log_tail"][0]["bridge_connected"] is True
    assert snapshot["event_log_tail"][0]["calibration_manager_enabled"] is True
    assert snapshot["event_log_tail"][1]["event_kind"] == "calibration_diagnostics_bridge_status"
    assert snapshot["event_log_tail"][2]["event_kind"] == "calibration_stage_changed"
    assert snapshot["event_log_tail"][2]["stage_text"] == "Capturing"


def test_controller_handle_capture_request_passes_calibration_context():
    controller = Controller.__new__(Controller)
    captured = {}
    controller.capture_droplet_image = lambda **kwargs: captured.update(kwargs) or True

    def callback(_frame):
        pass

    callback._capture_diag_id = "diag-1"
    callback._capture_calibration_run_id = "run-1"
    callback._capture_calibration_run_index = 4
    callback._capture_calibration_process_instance_id = "proc-instance-4"
    callback._capture_calibration_process_instance_index = 4
    callback._capture_calibration_process = "NozzlePositionCalibrationProcess"
    callback._capture_calibration_phase = "nozzle_position"
    callback._capture_stage_text = "Capturing background image"
    callback._capture_set_attr = "background_image"
    callback._capture_role = "background"
    callback._capture_attempt = 1
    callback._capture_attempts_total = 3

    controller.handle_capture_request(callback)

    assert captured["callback"] is callback
    context = captured["capture_context"]
    assert context["kind"] == "calibration_capture"
    assert context["capture_diag_id"] == "diag-1"
    assert context["calibration_run_id"] == "run-1"
    assert context["calibration_run_index"] == 4
    assert context["calibration_process_instance_id"] == "proc-instance-4"
    assert context["calibration_process_instance_index"] == 4
    assert context["calibration_process"] == "NozzlePositionCalibrationProcess"
    assert context["set_attr"] == "background_image"
