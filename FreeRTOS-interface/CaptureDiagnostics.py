"""In-memory droplet capture events and timing summaries."""

import ast
import time
import uuid
from collections import Counter, deque
from datetime import datetime, timezone


class DropletCapturePerformanceDiagnostics:
    """Small in-memory event buffer for droplet-capture timing diagnostics."""

    def __init__(self, max_events=20000):
        self.max_events = int(max(1, max_events))
        self.enabled = False
        self.events = deque(maxlen=self.max_events)
        self.next_event_index = 1
        self.session_id = None
        self.last_snapshot_path = None

    @staticmethod
    def _now_utc():
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    @classmethod
    def _json_safe(cls, value):
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, dict):
            return {str(k): cls._json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls._json_safe(v) for v in value]
        if hasattr(value, "item"):
            try:
                return cls._json_safe(value.item())
            except Exception:
                pass
        return str(value)

    @staticmethod
    def _coerce_ns(value):
        try:
            if value is None:
                return None
            return int(value)
        except Exception:
            return None

    @staticmethod
    def _delta_ms(start_ns, end_ns):
        start = DropletCapturePerformanceDiagnostics._coerce_ns(start_ns)
        end = DropletCapturePerformanceDiagnostics._coerce_ns(end_ns)
        if start is None or end is None:
            return None
        return max(0.0, float(end - start) / 1_000_000.0)

    @classmethod
    def _context_dict(cls, value):
        if isinstance(value, dict):
            return dict(value)
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("{") and text.endswith("}") and len(text) <= 10000:
                try:
                    parsed = ast.literal_eval(text)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    return dict(parsed)
        return {}

    @classmethod
    def _event_capture_context(cls, row, context_by_request=None):
        out = {}
        request_id = row.get("request_id") if isinstance(row, dict) else None
        if request_id and isinstance(context_by_request, dict):
            out.update(context_by_request.get(str(request_id)) or {})
        out.update(cls._context_dict(row.get("capture_context") if isinstance(row, dict) else None))
        for key in (
            "calibration_run_id",
            "calibration_run_index",
            "calibration_process_instance_id",
            "calibration_process_instance_index",
            "calibration_process",
            "calibration_phase",
            "stage_text",
            "set_attr",
            "capture_role",
            "capture_diag_id",
            "attempt",
            "attempts_total",
        ):
            if isinstance(row, dict) and row.get(key) not in (None, ""):
                out[key] = row.get(key)
        return out

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled and not self.enabled:
            self.events.clear()
            self.next_event_index = 1
            self.session_id = (
                f"droplet_capture_perf_"
                f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
            )
        self.enabled = enabled
        return self.enabled

    def record(self, event_kind, payload=None):
        if not self.enabled:
            return None
        record = {
            "event_index": int(self.next_event_index),
            "event_kind": str(event_kind or "event"),
            "timestamp_utc": self._now_utc(),
            "monotonic_ns": int(time.monotonic_ns()),
            "session_id": self.session_id,
        }
        if isinstance(payload, dict):
            for key, value in payload.items():
                if key not in record:
                    record[str(key)] = value
        record = self._json_safe(record)
        self.next_event_index += 1
        self.events.append(record)
        return dict(record)

    def build_snapshot(self, *, reason="manual_export", runtime_summaries=None):
        events = list(self.events)
        event_counts = Counter(str(row.get("event_kind") or "") for row in events)
        rejection_counts = Counter(
            str(row.get("reason") or row.get("rejection_reason") or row.get("ignored_reason") or "")
            for row in events
            if row.get("reason") or row.get("rejection_reason") or row.get("ignored_reason")
        )

        by_request = {}
        by_ui_sequence = {}
        context_by_request = {}
        for row in events:
            request_id = row.get("request_id")
            if request_id:
                by_request.setdefault(str(request_id), []).append(row)
                context = self._event_capture_context(row)
                if context:
                    context_by_request.setdefault(str(request_id), {}).update(context)
            ui_sequence = row.get("ui_sequence")
            if ui_sequence is not None:
                by_ui_sequence.setdefault(str(ui_sequence), []).append(row)

        def _first_by_kind(rows):
            first = {}
            for item in rows:
                first.setdefault(str(item.get("event_kind") or ""), item)
            return first

        def _last_by_kind(rows, event_kind):
            wanted = str(event_kind)
            for item in reversed(rows):
                if str(item.get("event_kind") or "") == wanted:
                    return item
            return {}

        def _first_nonempty(*values):
            for value in values:
                if value not in (None, ""):
                    return value
            return None

        def _float_or_none(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _int_or_none(value):
            try:
                if value in (None, ""):
                    return None
                return int(value)
            except (TypeError, ValueError):
                return None

        def _command_completed_ms(command):
            return _float_or_none((command or {}).get("completed_ms"))

        def _camera_phase_rows(rows):
            return [row for row in rows if str(row.get("event_kind") or "") == "camera_phase"]

        def _camera_summary_row(rows):
            return _last_by_kind(rows, "camera_capture_summary")

        def _last_camera_phase(camera_rows, phase):
            wanted = str(phase)
            for row in reversed(camera_rows):
                if str(row.get("phase") or "") == wanted:
                    return row
            return {}

        def _phase_elapsed_delta(camera_rows, start_phase, end_phase):
            start = _float_or_none(_last_camera_phase(camera_rows, start_phase).get("elapsed_ms"))
            end = _float_or_none(_last_camera_phase(camera_rows, end_phase).get("elapsed_ms"))
            if start is None or end is None:
                return None
            return max(0.0, end - start)

        def _worker_timing_fields(rows):
            compact = _camera_summary_row(rows)
            if compact:
                field_names = (
                    "edge_wait_duration_ms", "post_ack_to_result_ms", "arm_to_result_ms",
                    "make_array_ms", "signal_mean_ms", "rotate_ms", "frame_select_reason",
                    "selected_frame_mean", "selected_frame_threshold", "cap_seen", "cap_max_new",
                    "capture_profile", "requested_profile", "effective_profile",
                    "capture_profile_fallback_active", "capture_profile_fallback_reason",
                    "capture_profile_fallback_error", "signal_stride", "signal_channel",
                    "cap_emit_rotate", "detection_stream", "lores_size", "lores_format",
                    "lores_make_array_ms", "lores_signal_mean_ms", "main_make_array_ms",
                    "main_converted_for_selected_frame", "capture_arm_timing_mode", "early_arm_mark",
                    "early_arm_to_ack_ms", "early_arm_to_result_ms", "buffered_post_arm_frames",
                    "buffered_threshold_selected", "selected_frame_index", "selected_frame_interval_ms",
                    "selected_frame_index_after_ack", "selected_frame_done_after_ack_ms",
                    "stream_main_size", "stream_main_format", "stream_buffer_count",
                    "configured_exposure_time_us", "configured_frame_duration_us",
                    "selected_metadata_exposure_time_us", "selected_metadata_frame_duration_us",
                    "selected_metadata_sensor_timestamp_ns",
                )
                return {name: compact.get(name) for name in field_names}
            camera_rows = _camera_phase_rows(rows)
            retry_result = _last_camera_phase(camera_rows, "retry_attempt_result")
            early_arm_row = _last_camera_phase(camera_rows, "early_arm_mark")
            fields = {
                "edge_wait_duration_ms": _phase_elapsed_delta(
                    camera_rows,
                    "edge_wait_start",
                    "edge_wait_done",
                ),
                "post_ack_to_result_ms": _phase_elapsed_delta(
                    camera_rows,
                    "edge_wait_done",
                    "retry_attempt_result",
                ),
                "arm_to_result_ms": _phase_elapsed_delta(
                    camera_rows,
                    "arm_start",
                    "retry_attempt_result",
                ),
                "make_array_ms": _float_or_none(retry_result.get("make_array_ms")),
                "signal_mean_ms": _float_or_none(retry_result.get("signal_mean_ms")),
                "rotate_ms": _float_or_none(retry_result.get("rotate_ms")),
                "frame_select_reason": retry_result.get("frame_select_reason"),
                "selected_frame_mean": _float_or_none(retry_result.get("mean")),
                "selected_frame_threshold": _float_or_none(retry_result.get("threshold")),
                "cap_seen": _int_or_none(retry_result.get("cap_seen")),
                "cap_max_new": _int_or_none(retry_result.get("cap_max_new")),
                "capture_profile": retry_result.get("capture_profile"),
                "requested_profile": retry_result.get("requested_profile"),
                "effective_profile": retry_result.get("effective_profile"),
                "capture_profile_fallback_active": retry_result.get("fallback_active"),
                "capture_profile_fallback_reason": retry_result.get("fallback_reason"),
                "capture_profile_fallback_error": retry_result.get("fallback_error"),
                "signal_stride": _int_or_none(retry_result.get("signal_stride")),
                "signal_channel": retry_result.get("signal_channel"),
                "cap_emit_rotate": retry_result.get("cap_emit_rotate"),
                "detection_stream": retry_result.get("detection_stream"),
                "lores_size": retry_result.get("lores_size"),
                "lores_format": retry_result.get("lores_format"),
                "lores_make_array_ms": _float_or_none(retry_result.get("lores_make_array_ms")),
                "lores_signal_mean_ms": _float_or_none(retry_result.get("lores_signal_mean_ms")),
                "main_make_array_ms": _float_or_none(retry_result.get("main_make_array_ms")),
                "main_converted_for_selected_frame": retry_result.get("main_converted_for_selected_frame"),
                "capture_arm_timing_mode": retry_result.get("capture_arm_timing_mode"),
                "early_arm_mark": bool(retry_result.get("early_arm_mark") or early_arm_row),
                "early_arm_to_ack_ms": _float_or_none(
                    retry_result.get("early_arm_to_ack_ms")
                ) or _phase_elapsed_delta(camera_rows, "early_arm_mark", "edge_wait_done"),
                "early_arm_to_result_ms": _float_or_none(
                    retry_result.get("early_arm_to_result_ms")
                ) or _phase_elapsed_delta(camera_rows, "early_arm_mark", "retry_attempt_result"),
                "buffered_post_arm_frames": _int_or_none(retry_result.get("buffered_post_arm_frames")),
                "buffered_threshold_selected": retry_result.get("buffered_threshold_selected"),
                "selected_frame_index": _int_or_none(retry_result.get("selected_frame_index")),
                "selected_frame_interval_ms": _float_or_none(
                    retry_result.get("selected_frame_interval_ms")
                ),
                "selected_frame_index_after_ack": _int_or_none(
                    retry_result.get("selected_frame_index_after_ack")
                ),
                "selected_frame_done_after_ack_ms": _float_or_none(
                    retry_result.get("selected_frame_done_after_ack_ms")
                ),
                "stream_main_size": retry_result.get("stream_main_size"),
                "stream_main_format": retry_result.get("stream_main_format"),
                "stream_buffer_count": _int_or_none(retry_result.get("stream_buffer_count")),
                "configured_exposure_time_us": _int_or_none(
                    retry_result.get("configured_exposure_time_us")
                ),
                "configured_frame_duration_us": _int_or_none(
                    retry_result.get("configured_frame_duration_us")
                ),
                "selected_metadata_exposure_time_us": _int_or_none(
                    retry_result.get("selected_metadata_exposure_time_us")
                ),
                "selected_metadata_frame_duration_us": _int_or_none(
                    retry_result.get("selected_metadata_frame_duration_us")
                ),
                "selected_metadata_sensor_timestamp_ns": _int_or_none(
                    retry_result.get("selected_metadata_sensor_timestamp_ns")
                ),
            }
            return fields

        request_summaries = []
        for request_id, rows in by_request.items():
            first_by_kind = _first_by_kind(rows)
            completion = first_by_kind.get("controller_completion_received") or {}
            summary = {
                "request_id": request_id,
                "event_count": len(rows),
                "status": completion.get("status"),
                "cap_id": completion.get("cap_id"),
                "generation": completion.get("generation"),
                "backend_id": completion.get("backend_id"),
                "queue_to_worker_start_ms": completion.get("queue_to_worker_start_ms"),
                "worker_duration_ms": completion.get("worker_duration_ms"),
                "worker_complete_to_controller_ms": completion.get("worker_complete_to_controller_ms"),
                "controller_completion_to_pending_clear_ms": self._delta_ms(
                    (first_by_kind.get("controller_completion_received") or {}).get("monotonic_ns"),
                    (first_by_kind.get("controller_pending_cleared") or {}).get("monotonic_ns"),
                ),
                "controller_completion_to_ui_clear_ms": self._delta_ms(
                    (first_by_kind.get("controller_completion_received") or {}).get("monotonic_ns"),
                    (first_by_kind.get("ui_pending_cleared") or {}).get("monotonic_ns"),
                ),
            }
            summary.update(_worker_timing_fields(rows))
            request_summaries.append(self._json_safe(summary))

        ui_sequence_summaries = []
        for ui_sequence, rows in by_ui_sequence.items():
            first_by_kind = _first_by_kind(rows)
            received = first_by_kind.get("ui_trigger_received") or {}
            returned = first_by_kind.get("ui_request_returned") or {}
            ignored = next((row for row in rows if str(row.get("event_kind") or "").startswith("ui_trigger_ignored")), {})
            ui_sequence_summaries.append(
                self._json_safe(
                    {
                        "ui_sequence": ui_sequence,
                        "request_id": returned.get("request_id"),
                        "accepted": returned.get("accepted"),
                        "ignored_reason": ignored.get("ignored_reason"),
                        "trigger_to_return_ms": self._delta_ms(
                            received.get("monotonic_ns"),
                            returned.get("monotonic_ns"),
                        ),
                    }
                )
            )

        by_calibration_process = {}
        by_capture_diag = {}
        by_settings_request = {}
        for row in events:
            context = self._event_capture_context(row, context_by_request)
            process = context.get("calibration_process")
            phase = context.get("calibration_phase")
            process_instance_id = context.get("calibration_process_instance_id")
            if process or phase or process_instance_id:
                if process_instance_id:
                    key = ("instance", str(process_instance_id))
                else:
                    key = (
                        "legacy",
                        str(context.get("calibration_run_id") or ""),
                        str(context.get("calibration_run_index") if context.get("calibration_run_index") is not None else ""),
                        str(process or ""),
                        str(phase or ""),
                    )
                by_calibration_process.setdefault(key, []).append(row)
            capture_diag_id = context.get("capture_diag_id")
            if capture_diag_id:
                by_capture_diag.setdefault(str(capture_diag_id), []).append(row)
            settings_request_id = row.get("settings_request_id")
            if settings_request_id:
                by_settings_request.setdefault(str(settings_request_id), []).append(row)

        calibration_process_summaries = []
        for key, rows in by_calibration_process.items():
            first_by_kind = _first_by_kind(rows)
            started = first_by_kind.get("calibration_process_started") or rows[0]
            terminal = (
                _last_by_kind(rows, "calibration_process_completed")
                or _last_by_kind(rows, "calibration_process_failed")
                or _last_by_kind(rows, "calibration_process_stopped")
                or _last_by_kind(rows, "calibration_session_ended")
                or rows[-1]
            )
            context = {}
            capture_diag_ids = set()
            settings_request_ids = set()
            for row in rows:
                context.update(self._event_capture_context(row, context_by_request))
                capture_diag_id = self._event_capture_context(row, context_by_request).get("capture_diag_id")
                if capture_diag_id:
                    capture_diag_ids.add(str(capture_diag_id))
                settings_request_id = row.get("settings_request_id")
                if settings_request_id:
                    settings_request_ids.add(str(settings_request_id))
            if key and key[0] == "legacy":
                _tag, run_id, run_index, process, phase = key
                context.setdefault("calibration_run_id", run_id or None)
                context.setdefault("calibration_run_index", _int_or_none(run_index))
                context.setdefault("calibration_process", process or None)
                context.setdefault("calibration_phase", phase or None)
            calibration_process_summaries.append(
                self._json_safe(
                    {
                        "calibration_run_id": context.get("calibration_run_id"),
                        "calibration_run_index": _int_or_none(context.get("calibration_run_index")),
                        "calibration_process_instance_id": context.get("calibration_process_instance_id"),
                        "calibration_process_instance_index": _int_or_none(
                            context.get("calibration_process_instance_index")
                        ),
                        "calibration_process": context.get("calibration_process"),
                        "calibration_phase": context.get("calibration_phase"),
                        "event_count": len(rows),
                        "capture_count": len(capture_diag_ids),
                        "settings_count": len(settings_request_ids),
                        "started_event_index": started.get("event_index"),
                        "terminal_event_kind": terminal.get("event_kind"),
                        "duration_ms": self._delta_ms(
                            started.get("monotonic_ns"),
                            terminal.get("monotonic_ns"),
                        ),
                    }
                )
            )

        calibration_capture_summaries = []
        for capture_diag_id, rows in by_capture_diag.items():
            first_by_kind = _first_by_kind(rows)
            attempt = first_by_kind.get("calibration_capture_attempt_started") or rows[0]
            callback = first_by_kind.get("calibration_capture_callback_received") or {}
            result = _last_by_kind(rows, "calibration_capture_result") or rows[-1]
            completed = _last_by_kind(rows, "calibration_capture_completed_emitted")
            completion = _last_by_kind(rows, "controller_completion_received")
            context = {}
            for row in rows:
                context.update(self._event_capture_context(row, context_by_request))
            attempts = sorted(
                {
                    int(row.get("attempt"))
                    for row in rows
                    if row.get("attempt") is not None and str(row.get("attempt")).lstrip("-").isdigit()
                }
            )
            camera_rows = _camera_phase_rows(rows)
            compact_camera_summary = _camera_summary_row(rows)
            trigger_count = sum(1 for row in camera_rows if str(row.get("phase") or "") == "trigger_high")
            edge_done_rows = [row for row in camera_rows if str(row.get("phase") or "") == "edge_wait_done"]
            edge_timeout_count = sum(1 for row in edge_done_rows if row.get("fired") is False)
            edge_wait_values = [
                value
                for row in edge_done_rows
                for value in [_float_or_none(row.get("elapsed_ms"))]
                if value is not None
            ]
            delayed_ack_threshold_ms = 100.0
            delayed_ack_count = sum(
                1 for value in edge_wait_values
                if value > delayed_ack_threshold_ms
            )
            retry_result_rows = [
                row for row in camera_rows
                if str(row.get("phase") or "") == "retry_attempt_result"
            ]
            retry_reasons = [
                str(row.get("reason") or "")
                for row in retry_result_rows
                if row.get("reason")
            ]
            if compact_camera_summary:
                trigger_count = int(compact_camera_summary.get("trigger_count") or 0)
                edge_done_count = int(compact_camera_summary.get("edge_wait_done_count") or 0)
                edge_timeout_count = int(compact_camera_summary.get("edge_timeout_count") or 0)
                max_edge_wait_elapsed_ms = _float_or_none(
                    compact_camera_summary.get("max_edge_wait_elapsed_ms")
                )
                retry_reasons = list(compact_camera_summary.get("retry_reasons") or [])
                delayed_ack_count = int(
                    max_edge_wait_elapsed_ms is not None
                    and max_edge_wait_elapsed_ms > delayed_ack_threshold_ms
                )
            else:
                edge_done_count = len(edge_done_rows)
                max_edge_wait_elapsed_ms = max(edge_wait_values) if edge_wait_values else None
            capture_summary = {
                "capture_diag_id": capture_diag_id,
                "request_id": _first_nonempty(
                    callback.get("request_id"),
                    result.get("request_id"),
                    completion.get("request_id"),
                ),
                "calibration_run_id": _first_nonempty(
                    context.get("calibration_run_id"),
                    attempt.get("calibration_run_id"),
                ),
                "calibration_run_index": _first_nonempty(
                    context.get("calibration_run_index"),
                    attempt.get("calibration_run_index"),
                ),
                "calibration_process_instance_id": _first_nonempty(
                    context.get("calibration_process_instance_id"),
                    attempt.get("calibration_process_instance_id"),
                ),
                "calibration_process_instance_index": _first_nonempty(
                    context.get("calibration_process_instance_index"),
                    attempt.get("calibration_process_instance_index"),
                ),
                "calibration_process": _first_nonempty(
                    context.get("calibration_process"),
                    attempt.get("calibration_process"),
                ),
                "calibration_phase": _first_nonempty(
                    context.get("calibration_phase"),
                    attempt.get("calibration_phase"),
                ),
                "stage_text": _first_nonempty(
                    context.get("stage_text"),
                    attempt.get("stage_text"),
                ),
                "set_attr": _first_nonempty(
                    context.get("set_attr"),
                    attempt.get("set_attr"),
                ),
                "capture_role": _first_nonempty(
                    context.get("capture_role"),
                    attempt.get("capture_role"),
                ),
                "attempts": attempts,
                "attempts_total": _first_nonempty(
                    context.get("attempts_total"),
                    attempt.get("attempts_total"),
                ),
                "status": _first_nonempty(
                    result.get("capture_status"),
                    result.get("status"),
                    completion.get("status"),
                ),
                "worker_duration_ms": completion.get("worker_duration_ms"),
                "queue_to_worker_start_ms": completion.get("queue_to_worker_start_ms"),
                "worker_complete_to_controller_ms": completion.get("worker_complete_to_controller_ms"),
                "trigger_count": trigger_count,
                "worker_retry_count": int(
                    compact_camera_summary.get("worker_retry_count")
                    if compact_camera_summary and compact_camera_summary.get("worker_retry_count") is not None
                    else max(0, trigger_count - 1)
                ),
                "edge_wait_done_count": edge_done_count,
                "edge_timeout_count": edge_timeout_count,
                "delayed_ack_threshold_ms": delayed_ack_threshold_ms,
                "delayed_ack_count": delayed_ack_count,
                "max_edge_wait_elapsed_ms": max_edge_wait_elapsed_ms,
                "retry_reasons": retry_reasons,
                "attempt_to_callback_ms": self._delta_ms(
                    attempt.get("monotonic_ns"),
                    callback.get("monotonic_ns"),
                ),
                "attempt_to_result_ms": self._delta_ms(
                    attempt.get("monotonic_ns"),
                    result.get("monotonic_ns"),
                ),
                "attempt_to_capture_completed_emit_ms": self._delta_ms(
                    attempt.get("monotonic_ns"),
                    completed.get("monotonic_ns"),
                ),
            }
            capture_summary.update(_worker_timing_fields(rows))
            calibration_capture_summaries.append(self._json_safe(capture_summary))

        settings_request_summaries = []
        for settings_request_id, rows in by_settings_request.items():
            first_by_kind = _first_by_kind(rows)
            requested = first_by_kind.get("calibration_settings_requested") or rows[0]
            bound = first_by_kind.get("calibration_settings_bound") or {}
            terminal = (
                _last_by_kind(rows, "calibration_settings_completed")
                or _last_by_kind(rows, "calibration_settings_timeout")
                or _last_by_kind(rows, "calibration_settings_cancelled")
                or _last_by_kind(rows, "calibration_settings_completed_ignored")
                or rows[-1]
            )
            context = {}
            for row in rows:
                context.update(self._event_capture_context(row, context_by_request))
            commands = list(terminal.get("commands") or bound.get("commands") or [])
            command_status_counts = Counter(
                str(command.get("status") or "")
                for command in commands
                if command.get("status")
            )
            completed_values = [
                value
                for command in commands
                for value in [_command_completed_ms(command)]
                if value is not None
            ]
            slowest_command = None
            if completed_values:
                slowest_command = max(
                    commands,
                    key=lambda command: _command_completed_ms(command) if _command_completed_ms(command) is not None else -1.0,
                )
            completion_command_number = bound.get("completion_command_number")
            completion_command_completed_ms = None
            for command in commands:
                if _int_or_none(command.get("command_number")) == _int_or_none(completion_command_number):
                    completion_command_completed_ms = _command_completed_ms(command)
                    break
            settings_request_summaries.append(
                self._json_safe(
                    {
                        "settings_request_id": settings_request_id,
                        "calibration_run_id": _first_nonempty(
                            context.get("calibration_run_id"),
                            requested.get("calibration_run_id"),
                        ),
                        "calibration_run_index": _first_nonempty(
                            context.get("calibration_run_index"),
                            requested.get("calibration_run_index"),
                        ),
                        "calibration_process_instance_id": _first_nonempty(
                            context.get("calibration_process_instance_id"),
                            requested.get("calibration_process_instance_id"),
                        ),
                        "calibration_process_instance_index": _first_nonempty(
                            context.get("calibration_process_instance_index"),
                            requested.get("calibration_process_instance_index"),
                        ),
                        "calibration_process": _first_nonempty(
                            context.get("calibration_process"),
                            requested.get("calibration_process"),
                        ),
                        "calibration_phase": _first_nonempty(
                            context.get("calibration_phase"),
                            requested.get("calibration_phase"),
                        ),
                        "context": requested.get("context"),
                        "requested_settings": requested.get("requested_settings"),
                        "command_count": len(commands),
                        "completion_command_number": completion_command_number,
                        "commands": commands,
                        "command_status_counts": dict(command_status_counts),
                        "slowest_command": slowest_command,
                        "max_command_completed_ms": max(completed_values) if completed_values else None,
                        "completion_command_completed_ms": completion_command_completed_ms,
                        "stall_hint": terminal.get("stall_hint"),
                        "terminal_event_kind": terminal.get("event_kind"),
                        "request_to_bound_ms": self._delta_ms(
                            requested.get("monotonic_ns"),
                            bound.get("monotonic_ns"),
                        ),
                        "request_to_terminal_ms": self._delta_ms(
                            requested.get("monotonic_ns"),
                            terminal.get("monotonic_ns"),
                        ),
                    }
                )
            )

        def _distribution(values):
            ordered = sorted(float(value) for value in values if value is not None)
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

        ui_metric_sources = {
            "model_ui_image_update": ("model_image_updated", "duration_ms"),
            "calibration_callback_handling": ("calibration_callback_handled", "duration_ms"),
            "image_rendering": ("image_rendered", "duration_ms"),
            "characterization_summary_refresh": ("characterization_summary_refreshed", "duration_ms"),
        }
        ui_work_summaries = {
            name: _distribution(
                _float_or_none(row.get(field_name))
                for row in events
                if str(row.get("event_kind") or "") == event_kind
            )
            for name, (event_kind, field_name) in ui_metric_sources.items()
        }

        snapshot = {
            "kind": "droplet_capture_performance_snapshot",
            "schema_version": 11,
            "reason": str(reason or "manual_export"),
            "generated_at_utc": self._now_utc(),
            "generated_monotonic_ns": int(time.monotonic_ns()),
            "enabled": bool(self.enabled),
            "session_id": self.session_id,
            "event_count": len(events),
            "max_events": int(self.max_events),
            "event_counts": dict(event_counts),
            "rejection_counts": dict(rejection_counts),
            "request_summaries": request_summaries,
            "ui_sequence_summaries": ui_sequence_summaries,
            "calibration_process_summaries": calibration_process_summaries,
            "calibration_capture_summaries": calibration_capture_summaries,
            "settings_request_summaries": settings_request_summaries,
            "ui_work_summaries": ui_work_summaries,
            "runtime_summaries": self._json_safe(dict(runtime_summaries or {})),
            "event_log_tail": events,
            "last_snapshot_path": self.last_snapshot_path,
        }
        return self._json_safe(snapshot)
