import threading
import math
from copy import deepcopy
import time
import struct
import secrets
import uuid
import weakref
from functools import wraps
from dataclasses import dataclass
from PySide6 import QtCore, QtWidgets, QtGui
from PySide6.QtCore import QObject, Signal, Slot, QTimer, QThread, QMutex, QMutexLocker
from PySide6.QtWidgets import QApplication

from dfu_update import reset_board, update_firmware
from dfu_update_worker import DfuUpdateWorker

from collections import deque

import serial
import re
import json
import logging
import cv2
import numpy as np
import pandas as pd
import os
import joblib
import shutil
import subprocess
import glob
import select

from DispenseResult import DispenseResult, MAX_ARRAY_PAIRS, observe_dispense, observe_telemetry
from OperatorPause import OperatorPause as _OperatorPause, regulator_queue_empty
from hardware.profile import CURRENT_PROFILE, HardwareProfile
from hardware.null_devices import NullCamera
from hardware.serial_ports import (
    MCU_LOG_EXPECTED_VID_PID,
    SerialPortValidationError,
    SerialPortValidationReason,
    resolve_preferred_usb_serial_port,
)
from itertools import islice
from IncidentEvidence import ConnectionEvidence, bounded_tail, execution_evidence, stamp
from HostBlackBoxLog import HostBlackBoxRecorder, SCHEMA_VERSION as HOST_BLACK_BOX_SCHEMA_VERSION
from GravimetricLedger import (
    EJECTION_COMMAND_TYPES,
    EjectionCommandEvent,
    EjectionCommandLifecycle,
    ImagingEjectionEvent,
    ImagingEjectionLifecycle,
)

logger = logging.getLogger(__name__)


def _reader_callback(handler):
    """Reject old connections and acknowledge reception only after handling it."""
    @wraps(handler)
    def delivered(self, frame):
        generation = frame.get("__host_rx_generation") if isinstance(frame, dict) else None
        if generation is None:  # Direct calls in simulated compositions.
            return handler(self, frame)
        reader = getattr(self, "reader", None)
        if (reader is None or getattr(reader, "generation", None) != generation
                or reader.ser is not self.ser):
            return
        try:
            result = handler(self, frame)
        except BaseException:
            reader.fail_delivery()
            raise
        # Exceptions deliberately leave a gap: unhandled frames cannot authorize TX.
        if reader is self.reader and reader.ser is self.ser:
            sequence = frame.get("__host_rx_sequence")
            if sequence is not None:
                reader.complete_frame(sequence)
                self.pump_send_queue()
        return result
    return delivered

LOG_READER_SERIAL_TIMEOUT_S = 0.1
SERIAL_READER_STOP_WAIT_MS = 250
LOG_READER_STOP_WAIT_MS = 250
READER_STOP_FALLBACK_WAIT_MS = 1000

try:
    from picamera2 import Picamera2
    import gpiod
except ImportError:
    print("Running on a non-Raspberry Pi system or missing required libraries. Camera and GPIO functionality will be unavailable.")
    Picamera2 = None
    gpiod = None

def _gpiofind(line_name: str):
    """
    Resolve a GPIO line name like "GPIO17" to (chip_path, offset).

    Prefer the legacy gpiofind CLI when present, but fall back to scanning the
    available gpiochips via the Python gpiod binding. Newer Raspberry Pi /
    Debian images may ship gpioinfo/gpiodetect without the standalone gpiofind
    binary.
    """
    gpiofind_bin = shutil.which("gpiofind")
    if gpiofind_bin is not None:
        out = subprocess.check_output([gpiofind_bin, line_name], text=True).strip()
        chip_path, off = out.split()
        return chip_path, int(off)

    try:
        import gpiod
    except Exception as e:
        raise RuntimeError(
            "gpiofind is not available and python gpiod could not be imported. "
            "Install python3-libgpiod, or configure GPIO using chip+offset."
        ) from e

    chip_paths = sorted(glob.glob("/dev/gpiochip*"))
    lookup_errors = []
    for chip_path in chip_paths:
        chip = None
        try:
            chip = gpiod.Chip(chip_path)

            if hasattr(chip, "line_offset_from_id"):
                try:
                    return chip_path, int(chip.line_offset_from_id(line_name))
                except Exception:
                    pass

            get_line_info = getattr(chip, "get_line_info", None)
            if callable(get_line_info):
                try:
                    info = get_line_info(line_name)
                except Exception:
                    info = None
                if info is not None:
                    offset = getattr(info, "offset", getattr(info, "line_offset", None))
                    if offset is not None:
                        return chip_path, int(offset)
        except Exception as e:
            lookup_errors.append(f"{chip_path}: {e}")
        finally:
            close = getattr(chip, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    available = " ".join(chip_paths) or "<none>"
    detail = f" Lookup errors: {'; '.join(lookup_errors)}" if lookup_errors else ""
    raise FileNotFoundError(
        f"GPIO line {line_name!r} was not found. Available chips: {available}.{detail}"
    )

def _open_chip(chip_name: str):
    """Open a gpiod.Chip allowing 'gpiochipX' or '/dev/gpiochipX'."""
    import gpiod
    tried = []
    for name in (chip_name, f"/dev/{chip_name}" if not chip_name.startswith("/dev/") else None):
        if not name: continue
        tried.append(name)
        try:
            return gpiod.Chip(name)
        except FileNotFoundError:
            pass
    available = " ".join(sorted(glob.glob("/dev/gpiochip*"))) or "<none>"
    raise FileNotFoundError(f"Could not open GPIO chip {chip_name!r}. Tried {tried}. "
                            f"Available chips: {available}")
    
def _make_output_line(chip_name, offset, initial=0, consumer="gpio_out"):
    """
    Return an object with .set_value(v:int) and .release()
    that works across libgpiod v1 and v2.
    """
    try:
        import gpiod
    except Exception as e:
        # No GPIO available: return a no-op stub
        class _Null:
            def set_value(self, v): pass
            def release(self): pass
        return _Null()

    is_v2 = hasattr(gpiod, "line")  # v2 has the 'line' namespace

    if is_v2:
        print("Using gpiod v2 API, making output line")
        chip = _open_chip(chip_name)
        ls = gpiod.LineSettings()
        Direction = gpiod.line.Direction
        Value     = gpiod.line.Value
        ls.direction    = Direction.OUTPUT
        ls.output_value = Value.ACTIVE if initial else Value.INACTIVE
        req = chip.request_lines(consumer=consumer, config={offset: ls})
        class OutV2:
            def set_value(self, v: int):
                req.set_values({offset: Value.ACTIVE if v else Value.INACTIVE})
            def release(self):
                req.release()
        return OutV2()

    else:
        print("Using gpiod v1 API, making output line")
        chip = _open_chip(chip_name)
        line = chip.get_line(offset)
        line.request(consumer=consumer, type=gpiod.LINE_REQ_DIR_OUT, default_vals=[initial])
        class OutV1:
            def set_value(self, v: int):
                line.set_value(1 if v else 0)
            def release(self):
                line.release()
        return OutV1()

def _wait_edge_events_compat(wait_fn, timeout):
    """
    Call a libgpiod wait function across API/version differences.
    Some builds accept float seconds, others require timedelta, integers, or
    sec/nsec pairs.
    """
    errs = []
    try:
        t = max(0.0, float(timeout))
    except Exception:
        t = 0.0

    # 1) Common one-arg forms.
    candidates = [timeout]
    try:
        import datetime as _dt
        candidates.append(_dt.timedelta(seconds=t))
    except Exception:
        pass
    # Integer fallbacks (common in some C-extension signatures)
    candidates.extend([
        int(round(t * 1_000_000_000)),  # ns
        int(round(t * 1_000_000)),      # us
        int(round(t * 1_000)),          # ms
        int(max(0, round(t))),          # s
    ])

    for arg in candidates:
        try:
            return bool(wait_fn(arg))
        except TypeError as e:
            errs.append(str(e))
        except Exception as e:
            # Unexpected runtime failure should propagate.
            raise

    # 2) Two-arg / keyword sec+nsec forms used by some v1 bindings.
    sec = int(t)
    nsec = int(round((t - sec) * 1_000_000_000))
    for args, kwargs in (
        ((sec, nsec), {}),
        ((), {"sec": sec, "nsec": nsec}),
        ((), {"seconds": sec, "nanoseconds": nsec}),
    ):
        try:
            return bool(wait_fn(*args, **kwargs))
        except TypeError as e:
            errs.append(str(e))
        except Exception:
            raise

    # 3) If every signature probe failed, keep behavior explicit.
    detail = errs[-1] if errs else "unsupported timeout signature"
    raise TypeError(f"Unable to call edge wait with timeout={timeout!r}: {detail}")

def _make_rising_edge_input(chip_name, offset, consumer="gpio_in"):
    """
    Returns an object with:
      .event_wait(timeout_s: float) -> bool
      .event_consume() -> None
      .release() -> None
    Works with libgpiod v1 and v2.
    """
    try:
        import gpiod
    except Exception:
        # No GPIO available: return a no-op stub that always times out
        class _NullIn:
            def event_wait(self, timeout): return False
            def event_consume(self): pass
            def release(self): pass
        return _NullIn()

    is_v2 = hasattr(gpiod, "line")

    if is_v2:
        print("Using gpiod v2 API, making rising edge input line")
        chip = _open_chip(chip_name)
        ls = gpiod.LineSettings()
        Direction = gpiod.line.Direction
        Edge      = gpiod.line.Edge
        Bias      = getattr(gpiod.line, "Bias", None)

        ls.direction      = Direction.INPUT
        ls.edge_detection = Edge.RISING
        if Bias is not None:
            try: ls.bias = Bias.PULL_DOWN
            except Exception: pass

        req = chip.request_lines(consumer=consumer, config={offset: ls})

        class InV2:
            def event_wait(self, timeout):
                return _wait_edge_events_compat(req.wait_edge_events, timeout)
            def event_consume(self):
                _ = req.read_edge_events()
            def release(self):
                req.release()
        return InV2()

    else:
        print("Using gpiod v1 API, making rising edge input line")
        chip = _open_chip(chip_name)
        line = chip.get_line(offset)
        flags = 0
        if hasattr(gpiod, "LINE_REQ_FLAG_BIAS_PULL_DOWN"):
            flags |= gpiod.LINE_REQ_FLAG_BIAS_PULL_DOWN
        line.request(consumer=consumer, type=gpiod.LINE_REQ_EV_RISING_EDGE, flags=flags)
        event_get_fd = getattr(line, "event_get_fd", None)
        if not callable(event_get_fd):
            try:
                line.release()
            except Exception:
                pass
            raise RuntimeError(
                f"gpio_edge_fd_unavailable: libgpiod v1 edge line {chip_name}:{offset} "
                "does not expose event_get_fd(); refusing unbounded event_wait."
            )
        try:
            event_fd = int(event_get_fd())
        except Exception as exc:
            try:
                line.release()
            except Exception:
                pass
            raise RuntimeError(
                f"gpio_edge_fd_unavailable: could not get event fd for {chip_name}:{offset}: {exc}"
            ) from exc

        class InV1:
            def event_wait(self, timeout):
                try:
                    timeout_s = max(0.0, float(timeout))
                except Exception:
                    timeout_s = 0.0
                ready, _w, _x = select.select([event_fd], [], [], timeout_s)
                return bool(ready)
            def event_consume(self):
                _ = line.event_read()
            def release(self):
                line.release()
        return InV1()

# ---------- DropletCamera: grabber-driven flash detection with time gating ----------

class StaleCaptureBackend(RuntimeError):
    """Raised when an old capture worker touches a backend after recovery replaced it."""


def _attempt_value(value):
    """Keep only small JSON scalars, never a frame, object or exception."""
    if type(value) is str:
        return value[:80]
    if ((type(value) is int and value.bit_length() <= 64)
            or (type(value) is float and math.isfinite(value))):
        return value
    return None


class _DropletCaptureBackend:
    def __init__(self, backend_id, trigger_line, edge_line):
        self.backend_id = str(backend_id)
        self.trigger_line = trigger_line
        self.edge_line = edge_line
        self._released = False
        self._lock = threading.Lock()

    @property
    def is_open(self):
        with self._lock:
            return not self._released

    def _line_or_stale(self, attr_name, action):
        with self._lock:
            if self._released:
                raise StaleCaptureBackend(
                    f"capture backend {self.backend_id} is stale during {action}"
                )
            return getattr(self, attr_name)

    def _raise_if_released_after(self, action):
        with self._lock:
            if self._released:
                raise StaleCaptureBackend(
                    f"capture backend {self.backend_id} was released during {action}"
                )

    def trigger_high(self):
        line = self._line_or_stale("trigger_line", "trigger_high")
        line.set_value(1)
        self._raise_if_released_after("trigger_high")

    def trigger_low(self):
        line = self._line_or_stale("trigger_line", "trigger_low")
        line.set_value(0)
        self._raise_if_released_after("trigger_low")

    def event_wait(self, timeout):
        edge = self._line_or_stale("edge_line", "event_wait")
        try:
            fired = edge.event_wait(timeout)
        except Exception as exc:
            with self._lock:
                released = self._released
            if released:
                raise StaleCaptureBackend(
                    f"capture backend {self.backend_id} released while waiting for edge"
                ) from exc
            raise
        self._raise_if_released_after("event_wait")
        return fired

    def event_consume(self):
        edge = self._line_or_stale("edge_line", "event_consume")
        try:
            edge.event_consume()
        except Exception as exc:
            with self._lock:
                released = self._released
            if released:
                raise StaleCaptureBackend(
                    f"capture backend {self.backend_id} released while consuming edge"
                ) from exc
            raise
        self._raise_if_released_after("event_consume")

    def release(self):
        with self._lock:
            if self._released:
                return False
            self._released = True
            trigger_line = self.trigger_line
            edge_line = self.edge_line

        try:
            trigger_line.set_value(0)
        except Exception:
            pass
        for line in (edge_line, trigger_line):
            release = getattr(line, "release", None)
            if callable(release):
                try:
                    release()
                except Exception:
                    pass
        return True


class _OwnerCaptureBackendAdapter:
    """Compatibility backend for tests or legacy instances built without __init__."""

    backend_id = "legacy-owner"

    @property
    def is_open(self):
        return True

    def __init__(self, owner):
        self._owner = owner

    def trigger_high(self):
        self._owner._trigger_high()

    def trigger_low(self):
        self._owner._trigger_low()

    def event_wait(self, timeout):
        return self._owner._edge_in.event_wait(timeout)

    def event_consume(self):
        return self._owner._edge_in.event_consume()

    def release(self):
        return False

class DropletCamera(QObject):
    image_captured_signal = Signal()
    capture_completed_signal = Signal(object)
    capture_failed_signal = Signal(str)  # emits error message on failure
    capture_phase_signal = Signal(object)
    imaging_ejection_event = Signal(object)
    DEFAULT_TRIGGER_PULSE_S = 0.005
    MIN_TRIGGER_PULSE_S = 0.001
    MAX_TRIGGER_PULSE_S = 0.100
    DUAL_STREAM_LORES_SIZE = (320, 240)
    DUAL_STREAM_LORES_FORMAT = "YUV420"
    DEFAULT_EXPOSURE_US = 16_500

    def __init__(self):
        super().__init__()
        # >>> wiring <<<
        self.trigger_pin_out_bcm = 17   # Pi -> MCU trigger
        self.flash_fired_in_bcm  = 22   # MCU -> Pi flash-ack
        self.droplet_trigger_pulse_s = self.DEFAULT_TRIGGER_PULSE_S

        # self._chip_name = "gpiochip4"
        self._trig_chip_name, self._trig_offset = _gpiofind("GPIO"+str(self.trigger_pin_out_bcm))
        self._flash_chip_name, self._flash_offset = _gpiofind("GPIO"+str(self.flash_fired_in_bcm))
        self._backend_lock = threading.Lock()
        self._capture_backend_seq = 0
        self._capture_backend = None
        self._trig_line = None
        self._edge_in = None
        self._last_backend_error = None
        self._last_backend_create_step = None
        self._replace_capture_backend(reason="init")

        # camera
        self.camera = None
        self.exposure_time = self.DEFAULT_EXPOSURE_US  # us
        self._configured_frame_duration_us = self.exposure_time
        self._stream_main_size = None
        self._stream_main_format = None
        self._stream_lores_size = None
        self._stream_lores_format = None
        self._stream_buffer_count = None
        self.latest_frame = None

        # Ring buffer of recent detection frames. Default mode stores
        # (arr, md, t_done_ns, mean, frame_timing); dual-stream mode stores
        # dict entries without retaining released camera requests.
        self._buf = deque(maxlen=16)
        self._grabber_frame_index = 0
        self._last_grabber_frame_done_ns = None

        # grabber thread + state
        self._lock = threading.Lock()
        self._cv   = threading.Condition(self._lock)
        self._grab_thread = None
        self._grab_running = False

        # capture state (all under _lock)
        self._cap_active      = False
        self._cap_id          = 0
        self._cap_deadline    = 0.0
        self._cap_max_new     = 6     # allow up to 6 post-arm frames
        self._cap_seen        = 0
        self._cap_threshold   = 9999.0
        self._cap_brightest   = None  # among post-arm frames
        self._cap_emit_rotate = True
        self._cap_arm_ns      = 0     # <<< time gate: frames with t_done_ns > arm_ns are "new"
        self._cap_ack_ns = None
        self._cap_ack_frame_index = None
        self._cap_ack_frame_done_ns = None
        self._signal_stride   = 1
        self._signal_channel  = 0     # None => full RGB mean, else BGR channel index
        self._requested_capture_profile = "default"
        self._capture_profile = "dual_stream_detection"
        self._capture_profile_fallback_active = False
        self._capture_profile_fallback_reason = None
        self._capture_profile_fallback_error = None
        
        self._cap_done = threading.Event()      # set when _complete_capture_locked runs
        self._cap_result = None                 # dict with mean/threshold/reason, and the image
        self._emit_on_complete = True           # gate emitting during retries
        self._capture_worker_active = threading.Event()
        self._capture_worker_thread = None
        self._capture_generation = 0
        self._cap_request_id = None
        self._capture_performance_diagnostics_enabled = False
        self._capture_performance_trace_lock = threading.Lock()
        self._capture_performance_traces = {}
        self._capture_debug_logging_enabled = False
        
        # threshold tuning
        self.k_sigma   = 4.0
        self.min_delta = 25.0
        self.max_wait_s = 1.0

    @staticmethod
    def _normalize_capture_profile(profile_name: str):
        p = str(profile_name or "default").strip().lower()
        if p in {
            "legacy_full_rgb",
            "throughput",
            "dual_stream_detection",
            "single_stream_detection",
            "fast_detection",
        }:
            return p
        return "default"

    def _apply_capture_profile_settings(self, profile_name: str):
        p = self._normalize_capture_profile(profile_name)
        if p == "legacy_full_rgb":
            self._capture_profile = "legacy_full_rgb"
            self._signal_stride = 1
            self._signal_channel = None
            self._cap_emit_rotate = True
        elif p == "throughput":
            self._capture_profile = "throughput"
            self._signal_stride = 4
            self._signal_channel = 1  # green channel
            self._cap_emit_rotate = False
        elif p in {"default", "dual_stream_detection"}:
            self._capture_profile = "dual_stream_detection"
            self._signal_stride = 1
            self._signal_channel = 0
            self._cap_emit_rotate = True
        else:
            self._capture_profile = "single_stream_detection"
            self._signal_stride = 4
            self._signal_channel = 1  # green channel
            self._cap_emit_rotate = True
        return self._capture_profile

    def _clear_capture_profile_fallback(self):
        self._capture_profile_fallback_active = False
        self._capture_profile_fallback_reason = None
        self._capture_profile_fallback_error = None

    def _activate_capture_profile_fallback(self, reason: str, error=None):
        self._capture_profile_fallback_active = True
        self._capture_profile_fallback_reason = str(reason or "capture_profile_fallback")
        self._capture_profile_fallback_error = None if error is None else str(error)
        self._apply_capture_profile_settings("single_stream_detection")
        return self.get_capture_profile()

    def set_capture_profile(self, profile_name: str):
        """
        Set capture behavior profile.
        - default: optimized dual-stream detection with full-resolution selected output
        - single_stream_detection: previous default, main-stream green-channel detection
        - fast_detection: compatibility alias for single_stream_detection
        - legacy_full_rgb: historical full-frame RGB mean, rotate output
        - dual_stream_detection: lores Y/luma detection, full-res selected output
        - throughput: reduce per-frame CPU work and skip rotate
        """
        p = self._normalize_capture_profile(profile_name)
        old_stream_mode = self._capture_stream_mode()
        self._requested_capture_profile = p
        self._clear_capture_profile_fallback()
        self._apply_capture_profile_settings(p)
        if (
            getattr(self, "camera", None) is not None
            and bool(getattr(self, "_grab_running", False))
            and self._capture_stream_mode() != old_stream_mode
        ):
            self.stop_camera()
            self.start_camera()
        return self._capture_profile

    def get_capture_profile(self):
        return str(getattr(self, "_capture_profile", "default") or "default")

    def get_capture_profile_state(self):
        return {
            "requested_profile": str(
                getattr(self, "_requested_capture_profile", self.get_capture_profile()) or "default"
            ),
            "effective_profile": self.get_capture_profile(),
            "fallback_active": bool(getattr(self, "_capture_profile_fallback_active", False)),
            "fallback_reason": getattr(self, "_capture_profile_fallback_reason", None),
            "fallback_error": getattr(self, "_capture_profile_fallback_error", None),
        }

    def _dual_stream_detection_enabled(self):
        return self.get_capture_profile() == "dual_stream_detection"

    def _capture_stream_mode(self):
        return "dual" if self._dual_stream_detection_enabled() else "main"

    def _capture_profile_metadata(self):
        detection_stream = "lores" if self._dual_stream_detection_enabled() else "main"
        return {
            **self.get_capture_profile_state(),
            "capture_profile": self.get_capture_profile(),
            "signal_stride": int(getattr(self, "_signal_stride", 1) or 1),
            "signal_channel": getattr(self, "_signal_channel", None),
            "cap_emit_rotate": bool(getattr(self, "_cap_emit_rotate", True)),
            "detection_stream": detection_stream,
        }

    def _camera_config_metadata(self):
        main_size = getattr(self, "_stream_main_size", None)
        if isinstance(main_size, tuple):
            main_size = list(main_size)
        lores_size = getattr(self, "_stream_lores_size", None)
        if isinstance(lores_size, tuple):
            lores_size = list(lores_size)
        return {
            "stream_main_size": main_size,
            "stream_main_format": getattr(self, "_stream_main_format", None),
            "lores_size": lores_size,
            "lores_format": getattr(self, "_stream_lores_format", None),
            "stream_buffer_count": getattr(self, "_stream_buffer_count", None),
            "configured_exposure_time_us": getattr(self, "exposure_time", None),
            "configured_frame_duration_us": getattr(
                self,
                "_configured_frame_duration_us",
                getattr(self, "exposure_time", None),
            ),
        }

    @staticmethod
    def _metadata_int(md, key):
        try:
            if not md:
                return None
            value = md.get(key)
            if value is None:
                return None
            return int(value)
        except Exception:
            return None

    def _selected_frame_metadata(self, md):
        return {
            "selected_metadata_exposure_time_us": self._metadata_int(md, "ExposureTime"),
            "selected_metadata_frame_duration_us": self._metadata_int(md, "FrameDuration"),
            "selected_metadata_sensor_timestamp_ns": self._metadata_int(md, "SensorTimestamp"),
        }

    @staticmethod
    def _frame_timing_delta_ms(start_ns, end_ns):
        try:
            if start_ns is None or end_ns is None:
                return None
            return float(int(end_ns) - int(start_ns)) / 1_000_000.0
        except Exception:
            return None

    @staticmethod
    def _frame_buffer_entry_parts(entry):
        if isinstance(entry, dict):
            return (
                entry.get("arr"),
                entry.get("md"),
                entry.get("t_done_ns"),
                entry.get("mean"),
                entry.get("frame_timing"),
            )
        arr, md, t_done_ns, mean = entry[:4]
        frame_timing = entry[4] if len(entry) > 4 else None
        return arr, md, t_done_ns, mean, frame_timing

    def _lores_signal_mean(self, arr) -> float:
        if arr is None:
            return 0.0
        try:
            width, height = tuple(getattr(self, "_stream_lores_size", None) or self.DUAL_STREAM_LORES_SIZE)
            if getattr(arr, "ndim", 0) == 2:
                plane = arr[: int(height), : int(width)]
            elif getattr(arr, "ndim", 0) >= 3:
                plane = arr[: int(height), : int(width), 0]
            else:
                plane = arr
            return float(np.mean(plane))
        except Exception:
            return float(np.mean(arr))

    @staticmethod
    def _is_valid_lores_detection(arr, mean) -> bool:
        try:
            if arr is None:
                return False
            if int(getattr(arr, "size", 0) or 0) <= 0:
                return False
            return bool(np.isfinite(float(mean)))
        except Exception:
            return False

    def _handle_dual_stream_runtime_failure(self, exc, *, request_id=None, generation=None):
        error_text = str(exc)
        self._activate_capture_profile_fallback("dual_stream_lores_failed", error_text)
        self._grab_running = False
        self._log_capture_phase(
            "capture_profile_fallback",
            request_id=request_id,
            generation=generation,
            reason="dual_stream_lores_failed",
            requested_profile=getattr(self, "_requested_capture_profile", None),
            effective_profile=self.get_capture_profile(),
            fallback_error=error_text,
            level="warning",
        )
        with self._cv:
            capture_active = bool(getattr(self, "_cap_active", False))
            active_request_id = request_id or getattr(self, "_cap_request_id", None)
        if capture_active:
            self._set_capture_failure_result(
                "dual_stream_lores_failed",
                request_id=active_request_id,
                generation=generation,
                from_grabber=True,
                error=error_text,
                fallback_reason="dual_stream_lores_failed",
            )

    def _capture_video_configuration_kwargs(self, sensor_resolution):
        main_size = tuple(sensor_resolution)
        main_format = "RGB888"
        kwargs = {
            "main": {"size": main_size, "format": main_format},
            "buffer_count": 3,
        }
        if self._dual_stream_detection_enabled():
            kwargs["lores"] = {
                "size": tuple(self.DUAL_STREAM_LORES_SIZE),
                "format": self.DUAL_STREAM_LORES_FORMAT,
            }
        return kwargs

    @staticmethod
    def _close_camera_object(camera):
        if camera is None:
            return False
        try:
            stopped = camera.stop() is not False
        except Exception:
            stopped = False
        try:
            closed = camera.close() is not False
        except Exception:
            closed = False
        return stopped and closed

    def set_capture_performance_diagnostics_enabled(self, enabled):
        self._capture_performance_diagnostics_enabled = bool(enabled)
        if not self._capture_performance_diagnostics_enabled:
            self._clear_capture_performance_traces()
        return self._capture_performance_diagnostics_enabled

    def is_capture_performance_diagnostics_enabled(self):
        return bool(getattr(self, "_capture_performance_diagnostics_enabled", False))

    def set_capture_debug_logging_enabled(self, enabled):
        self._capture_debug_logging_enabled = bool(enabled)
        return self._capture_debug_logging_enabled

    def is_capture_debug_logging_enabled(self):
        return bool(getattr(self, "_capture_debug_logging_enabled", False))

    @staticmethod
    def _capture_phase_is_warning_or_error(level):
        text = str(level or "info").strip().lower()
        return text in {"warning", "warn", "error", "critical", "exception"}

    def _should_emit_capture_phase(self, level="info"):
        return self._capture_phase_is_warning_or_error(level)

    def _capture_performance_trace_state(self):
        lock = getattr(self, "_capture_performance_trace_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._capture_performance_trace_lock = lock
        traces = getattr(self, "_capture_performance_traces", None)
        if not isinstance(traces, dict):
            traces = {}
            self._capture_performance_traces = traces
        return lock, traces

    @staticmethod
    def _capture_performance_trace_key(request_id, generation):
        return (str(request_id or ""), int(generation or 0))

    def _start_capture_performance_trace(self, request_id, generation):
        if not self.is_capture_performance_diagnostics_enabled():
            return
        lock, traces = self._capture_performance_trace_state()
        key = self._capture_performance_trace_key(request_id, generation)
        with lock:
            traces[key] = {
                "phases": [],
                "dropped_phase_count": 0,
                "phase_counts": {},
                "retry_reasons": [],
                "edge_timeout_count": 0,
                "max_edge_wait_elapsed_ms": None,
            }

    def _append_capture_performance_phase(self, payload):
        if not self.is_capture_performance_diagnostics_enabled():
            return
        request_id = payload.get("request_id")
        generation = payload.get("generation")
        if request_id in (None, ""):
            return
        lock, traces = self._capture_performance_trace_state()
        key = self._capture_performance_trace_key(request_id, generation)
        with lock:
            trace = traces.setdefault(
                key,
                {
                    "phases": [],
                    "dropped_phase_count": 0,
                    "phase_counts": {},
                    "retry_reasons": [],
                    "edge_timeout_count": 0,
                    "max_edge_wait_elapsed_ms": None,
                },
            )
            phase_name = str(payload.get("phase") or "")
            phase_counts = trace.setdefault("phase_counts", {})
            phase_counts[phase_name] = int(phase_counts.get(phase_name, 0)) + 1
            if phase_name == "retry_attempt_result" and payload.get("reason") not in (None, ""):
                trace.setdefault("retry_reasons", []).append(str(payload.get("reason")))
                if str(payload.get("reason")) == "attempt_timeout":
                    trace["edge_timeout_count"] = int(trace.get("edge_timeout_count", 0)) + 1
            if phase_name == "edge_wait_done":
                if payload.get("fired") is False:
                    trace["edge_timeout_count"] = int(trace.get("edge_timeout_count", 0)) + 1
                try:
                    edge_elapsed = float(payload.get("elapsed_ms"))
                except (TypeError, ValueError):
                    edge_elapsed = None
                if edge_elapsed is not None:
                    current_max = trace.get("max_edge_wait_elapsed_ms")
                    trace["max_edge_wait_elapsed_ms"] = (
                        edge_elapsed if current_max is None else max(float(current_max), edge_elapsed)
                    )
            phases = trace["phases"]
            if len(phases) < 32:
                phases.append(dict(payload))
            else:
                phases.pop(0)
                phases.append(dict(payload))
                trace["dropped_phase_count"] = int(trace.get("dropped_phase_count", 0)) + 1

    def _pop_capture_performance_trace(self, request_id, generation):
        lock, traces = self._capture_performance_trace_state()
        key = self._capture_performance_trace_key(request_id, generation)
        with lock:
            return traces.pop(key, None)

    def _clear_capture_performance_traces(self):
        lock, traces = self._capture_performance_trace_state()
        with lock:
            traces.clear()

    @staticmethod
    def _build_capture_performance_summary(trace, *, request_id=None, generation=None, backend_id=None, cap_id=None):
        if not isinstance(trace, dict):
            return None
        phases = [dict(row) for row in trace.get("phases", ()) if isinstance(row, dict)]
        retained_phase_counts = {}
        phase_sequence = []
        for row in phases:
            name = str(row.get("phase") or "")
            if not name:
                continue
            phase_sequence.append(name)
            retained_phase_counts[name] = int(retained_phase_counts.get(name, 0)) + 1
        phase_counts = dict(trace.get("phase_counts") or retained_phase_counts)

        def _last(name):
            for row in reversed(phases):
                if str(row.get("phase") or "") == name:
                    return row
            return {}

        def _float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _delta(start_name, end_name):
            start = _float(_last(start_name).get("elapsed_ms"))
            end = _float(_last(end_name).get("elapsed_ms"))
            if start is None or end is None:
                return None
            return max(0.0, end - start)

        retry_result = _last("retry_attempt_result")
        edge_done = [row for row in phases if str(row.get("phase") or "") == "edge_wait_done"]
        retry_results = [row for row in phases if str(row.get("phase") or "") == "retry_attempt_result"]
        retry_reasons = list(trace.get("retry_reasons") or [
            str(row.get("reason")) for row in retry_results if row.get("reason") not in (None, "")
        ])
        edge_elapsed = [value for value in (_float(row.get("elapsed_ms")) for row in edge_done) if value is not None]
        edge_timeout_count = int(trace.get("edge_timeout_count", 0) or 0)
        if "edge_timeout_count" not in trace:
            edge_timeout_count = sum(1 for row in edge_done if row.get("fired") is False)
            edge_timeout_count += sum(1 for reason in retry_reasons if reason == "attempt_timeout")

        summary = {
            "schema_version": 1,
            "request_id": request_id,
            "generation": generation,
            "backend_id": backend_id,
            "cap_id": cap_id,
            "phase_count": sum(int(count) for count in phase_counts.values()),
            "retained_phase_count": len(phase_sequence),
            "phase_counts": phase_counts,
            "phase_sequence": phase_sequence,
            "dropped_phase_count": int(trace.get("dropped_phase_count", 0) or 0),
            "trigger_count": int(phase_counts.get("trigger_high", 0)),
            "retry_attempt_count": int(phase_counts.get("retry_attempt_start", 0)),
            "worker_retry_count": int(phase_counts.get("retrying", 0)),
            "edge_wait_done_count": int(phase_counts.get("edge_wait_done", 0)),
            "edge_timeout_count": int(edge_timeout_count),
            "max_edge_wait_elapsed_ms": trace.get("max_edge_wait_elapsed_ms") if trace.get(
                "max_edge_wait_elapsed_ms"
            ) is not None else (max(edge_elapsed) if edge_elapsed else None),
            "retry_reasons": retry_reasons,
            "edge_wait_duration_ms": _delta("edge_wait_start", "edge_wait_done"),
            "post_ack_to_result_ms": _delta("edge_wait_done", "retry_attempt_result"),
            "arm_to_result_ms": _delta("arm_start", "retry_attempt_result"),
        }
        copy_fields = (
            "make_array_ms", "signal_mean_ms", "rotate_ms", "frame_select_reason", "mean", "threshold",
            "cap_seen", "cap_max_new", "capture_profile", "requested_profile", "effective_profile",
            "fallback_active", "fallback_reason", "fallback_error", "signal_stride", "signal_channel",
            "cap_emit_rotate", "detection_stream", "lores_size", "lores_format", "lores_make_array_ms",
            "lores_signal_mean_ms", "main_make_array_ms", "main_converted_for_selected_frame",
            "capture_arm_timing_mode", "early_arm_mark", "early_arm_to_ack_ms", "early_arm_to_result_ms",
            "buffered_post_arm_frames", "buffered_threshold_selected", "selected_frame_index",
            "selected_frame_interval_ms", "selected_frame_index_after_ack", "selected_frame_done_after_ack_ms",
            "stream_main_size", "stream_main_format", "stream_buffer_count", "configured_exposure_time_us",
            "configured_frame_duration_us", "selected_metadata_exposure_time_us",
            "selected_metadata_frame_duration_us", "selected_metadata_sensor_timestamp_ns",
        )
        for field in copy_fields:
            if field in retry_result:
                summary[field] = retry_result.get(field)
        if "mean" in summary:
            summary["selected_frame_mean"] = summary.pop("mean")
        if "threshold" in summary:
            summary["selected_frame_threshold"] = summary.pop("threshold")
        if "fallback_active" in summary:
            summary["capture_profile_fallback_active"] = summary.pop("fallback_active")
        if "fallback_reason" in summary:
            summary["capture_profile_fallback_reason"] = summary.pop("fallback_reason")
        if "fallback_error" in summary:
            summary["capture_profile_fallback_error"] = summary.pop("fallback_error")
        return summary

    def _should_print_capture_debug(self, level="info"):
        return self.is_capture_debug_logging_enabled() or self._capture_phase_is_warning_or_error(level)

    def _print_capture_debug(self, message, *, level="info"):
        if self._should_print_capture_debug(level):
            print(message)

    def _signal_mean(self, arr) -> float:
        if arr is None:
            return 0.0
        try:
            if self._signal_channel is None:
                if self._signal_stride <= 1:
                    return float(np.mean(arr))
                return float(np.mean(arr[:: self._signal_stride, :: self._signal_stride, :]))
            chan = int(self._signal_channel)
            if self._signal_stride <= 1:
                return float(np.mean(arr[:, :, chan]))
            return float(np.mean(arr[:: self._signal_stride, :: self._signal_stride, chan]))
        except Exception:
            return float(np.mean(arr))

    # --- GPIO ---
    def _trigger_high(self):
        # print("[Pi] trigger HIGH")
        backend = self._get_current_capture_backend()
        if backend is not None:
            backend.trigger_high()
            return
        self._trig_line.set_value(1)
    def _trigger_low(self):
        # print("[Pi] trigger LOW")
        backend = self._get_current_capture_backend()
        if backend is not None:
            return backend.trigger_low() is not False
        if self._trig_line is not None:
            return self._trig_line.set_value(0) is not False
        return False

    def _trigger_pulse_duration_s(self):
        try:
            value = float(getattr(self, "droplet_trigger_pulse_s", self.DEFAULT_TRIGGER_PULSE_S))
        except Exception:
            value = self.DEFAULT_TRIGGER_PULSE_S
        if value != value:  # NaN
            value = self.DEFAULT_TRIGGER_PULSE_S
        if value < self.MIN_TRIGGER_PULSE_S:
            return float(self.MIN_TRIGGER_PULSE_S)
        if value > self.MAX_TRIGGER_PULSE_S:
            return float(self.MAX_TRIGGER_PULSE_S)
        return float(value)

    def _make_capture_backend(self, *, reason=""):
        self._capture_backend_seq = int(getattr(self, "_capture_backend_seq", 0)) + 1
        backend_id = self._capture_backend_seq
        trigger_line = None
        edge_line = None
        step = "edge_input"
        try:
            edge_line = _make_rising_edge_input(
                self._flash_chip_name,
                self._flash_offset,
                consumer="droplet_flash_edge",
            )
            step = "trigger_output"
            trigger_line = _make_output_line(
                self._trig_chip_name,
                self._trig_offset,
                initial=0,
                consumer="droplet_trigger",
            )
            backend = _DropletCaptureBackend(backend_id, trigger_line, edge_line)
            self._last_backend_error = None
            self._last_backend_create_step = None
            self._log_capture_phase("backend_created", backend=backend, reason=str(reason or ""))
            return backend
        except Exception as exc:
            self._last_backend_error = str(exc)
            self._last_backend_create_step = step
            self._log_capture_phase(
                "backend_create_failed",
                backend_id=backend_id,
                reason=str(reason or ""),
                step=step,
                trigger_chip=self._trig_chip_name,
                trigger_offset=self._trig_offset,
                edge_chip=self._flash_chip_name,
                edge_offset=self._flash_offset,
                error=str(exc),
                level="warning",
            )
            for line in (trigger_line, edge_line):
                if line is None:
                    continue
                try:
                    if line is trigger_line:
                        line.set_value(0)
                except Exception:
                    pass
                release = getattr(line, "release", None)
                if callable(release):
                    try:
                        release()
                    except Exception:
                        pass
            raise

    def _replace_capture_backend(self, *, reason=""):
        old_backend = None
        lock = getattr(self, "_backend_lock", None)
        if lock is None:
            self._backend_lock = threading.Lock()
            lock = self._backend_lock
        with lock:
            old_backend = getattr(self, "_capture_backend", None)
            self._capture_backend = None
            self._trig_line = None
            self._edge_in = None

        if old_backend is not None:
            released = False
            try:
                released = bool(old_backend.release())
            finally:
                self._log_capture_phase(
                    "backend_released",
                    backend=old_backend,
                    reason=str(reason or ""),
                    released=released,
                )

        backend = self._make_capture_backend(reason=reason)
        with lock:
            self._capture_backend = backend
            self._trig_line = backend.trigger_line
            self._edge_in = backend.edge_line
        return backend

    def _get_current_capture_backend(self):
        lock = getattr(self, "_backend_lock", None)
        if lock is None:
            return getattr(self, "_capture_backend", None)
        with lock:
            return getattr(self, "_capture_backend", None)

    def _resolve_capture_backend(self, backend=None):
        if backend is not None:
            return backend
        current = self._get_current_capture_backend()
        if current is not None:
            return current
        if getattr(self, "_edge_in", None) is not None:
            return _OwnerCaptureBackendAdapter(self)
        return None

    def _capture_backend_id(self, backend=None):
        backend = self._resolve_capture_backend(backend)
        return getattr(backend, "backend_id", None)

    def _is_worker_context_stale(self, *, backend=None, generation=None):
        if generation is not None and hasattr(self, "_capture_generation"):
            try:
                if int(generation) != int(getattr(self, "_capture_generation", 0)):
                    return True
            except Exception:
                return True
        current = self._get_current_capture_backend()
        if backend is not None and current is not None:
            return getattr(backend, "backend_id", None) != getattr(current, "backend_id", None)
        return False

    def _raise_if_worker_context_stale(self, *, backend=None, generation=None, action="capture"):
        if self._is_worker_context_stale(backend=backend, generation=generation):
            raise StaleCaptureBackend(f"capture worker context is stale during {action}")

    def _camera_ready_for_capture(self):
        if self.camera is None:
            return False
        if hasattr(self, "_grab_running") and not bool(getattr(self, "_grab_running", False)):
            return False
        thread = getattr(self, "_grab_thread", None)
        if thread is not None:
            try:
                return bool(thread.is_alive())
            except Exception:
                return False
        return True

    def _capture_backend_ready(self):
        backend = self._get_current_capture_backend()
        return backend is not None and bool(getattr(backend, "is_open", False))

    # --- camera lifecycle ---
    def start_camera(self):
        # Idempotent start: if this camera instance is already running, keep it.
        if self.camera is not None and self._grab_running and self._grab_thread and self._grab_thread.is_alive():
            return

        # Clean stale partial state before reopening.
        self._grab_running = False
        if self._grab_thread:
            self._grab_thread.join(timeout=1.0)
            self._grab_thread = None
        if self.camera:
            self._close_camera_object(self.camera)
            self.camera = None

        attempted_dual_fallback = False
        while True:
            camera = None
            try:
                camera = Picamera2(1)
                config_kwargs = self._capture_video_configuration_kwargs(camera.sensor_resolution)
                vid_cfg = camera.create_video_configuration(**config_kwargs)
                main_config = config_kwargs.get("main") or {}
                lores_config = config_kwargs.get("lores") or {}
                self._stream_main_size = tuple(main_config.get("size") or camera.sensor_resolution)
                self._stream_main_format = main_config.get("format")
                self._stream_lores_size = tuple(lores_config.get("size")) if lores_config.get("size") else None
                self._stream_lores_format = lores_config.get("format")
                self._stream_buffer_count = int(config_kwargs.get("buffer_count") or 0)
                self._configured_frame_duration_us = int(self.exposure_time)
                self._grabber_frame_index = 0
                self._last_grabber_frame_done_ns = None
                camera.configure(vid_cfg)
                camera.set_controls({
                    "FrameDurationLimits": (self.exposure_time, self.exposure_time),
                    "ExposureTime": self.exposure_time,
                    "AeEnable": False,
                    "AwbEnable": False,
                    "AnalogueGain": 1.0,
                })
                camera.start()
                self.camera = camera
                break
            except Exception as exc:
                self._close_camera_object(camera)
                self.camera = None
                if self._dual_stream_detection_enabled() and not attempted_dual_fallback:
                    attempted_dual_fallback = True
                    self._activate_capture_profile_fallback("dual_stream_config_failed", exc)
                    self._log_capture_phase(
                        "capture_profile_fallback",
                        reason="dual_stream_config_failed",
                        requested_profile=getattr(self, "_requested_capture_profile", None),
                        effective_profile=self.get_capture_profile(),
                        fallback_error=str(exc),
                        level="warning",
                    )
                    continue
                raise

        self._grab_running = True
        self._grab_thread = threading.Thread(target=self._grabber, daemon=True)
        self._grab_thread.start()

    def stop_camera(self, *, verify=False):
        self._grab_running = False
        joined = closed = False
        if self._grab_thread:
            self._grab_thread.join(timeout=1.0)
            if not verify or not self._grab_thread.is_alive():
                self._grab_thread = None
                joined = True
        if self.camera:
            closed = self._close_camera_object(self.camera)
            self.camera = None
        lowered = self._trigger_low()
        worker_active = getattr(self, "_capture_worker_active", None)
        if worker_active is None or not bool(worker_active.is_set()):
            self._clear_capture_performance_traces()
        if verify:
            worker = self._capture_worker_thread
            return (joined and closed and lowered is True and not self._cap_active
                    and self.camera is None and not self._grab_running and self._grab_thread is None
                    and not worker_active.is_set() and (worker is None or not worker.is_alive()))

    def get_last_capture_result(self) -> dict | None:
        """
        Returns the last capture result dict produced by _complete_capture_locked.
        Safe to call from Qt thread.
        """
        with self._cv:  # uses the same lock as the grabber
            if isinstance(self._cap_result, dict):
                return dict(self._cap_result)
            return None

    def get_capture_state(self) -> dict:
        worker = getattr(self, "_capture_worker_thread", None)
        backend = self._get_current_capture_backend()
        with self._cv:
            return {
                "cap_active": bool(self._cap_active),
                "worker_active": bool(self._capture_worker_active.is_set()),
                "worker_thread_alive": bool(worker is not None and worker.is_alive()),
                "generation": int(getattr(self, "_capture_generation", 0)),
                "cap_id": int(getattr(self, "_cap_id", 0)),
                "request_id": getattr(self, "_cap_request_id", None),
                "cap_done": bool(self._cap_done.is_set()),
                "camera_started": self.camera is not None,
                "backend_id": getattr(backend, "backend_id", None),
                "backend_open": bool(getattr(backend, "is_open", False)) if backend is not None else False,
                "backend_available": backend is not None and bool(getattr(backend, "is_open", False)),
                "backend_error": getattr(self, "_last_backend_error", None),
                "backend_create_step": getattr(self, "_last_backend_create_step", None),
                "grabber_running": bool(getattr(self, "_grab_running", False)),
            }

    def _log_capture_phase(
        self,
        phase: str,
        *,
        request_id=None,
        generation=None,
        started_ns=None,
        backend=None,
        backend_id=None,
        level="info",
        print_phase=True,
        **fields,
    ):
        level_text = str(level or "info")
        warning_or_error = self._capture_phase_is_warning_or_error(level_text)
        should_emit = self._should_emit_capture_phase(level_text)
        should_accumulate = self.is_capture_performance_diagnostics_enabled() and not warning_or_error
        should_print = bool(print_phase) and self._should_print_capture_debug(level_text)
        if not should_emit and not should_accumulate and not should_print:
            return None
        elapsed_ms = 0.0
        if started_ns is not None:
            try:
                elapsed_ms = (time.monotonic_ns() - int(started_ns)) / 1_000_000.0
            except Exception:
                elapsed_ms = 0.0
        if backend_id is None and backend is not None:
            backend_id = getattr(backend, "backend_id", None)
        details = {
            "request_id": request_id,
            "gen": generation,
            "cap_id": int(getattr(self, "_cap_id", 0)),
            "backend_id": backend_id,
            "elapsed_ms": f"{elapsed_ms:.1f}",
        }
        details.update(fields)
        if should_print:
            print("[CameraPhase] " + str(phase) + " " + " ".join(f"{k}={v}" for k, v in details.items()))
        payload = {
            "phase": str(phase),
            "request_id": request_id,
            "generation": generation,
            "cap_id": int(getattr(self, "_cap_id", 0)),
            "backend_id": backend_id,
            "elapsed_ms": float(elapsed_ms),
            "level": level_text,
        }
        payload.update(fields)
        if should_accumulate:
            self._append_capture_performance_phase(payload)
        if not should_emit:
            return payload
        try:
            self.capture_phase_signal.emit(payload)
        except Exception as exc:
            if str(phase) != "capture_phase_signal_error":
                print(f"[Camera] capture phase signal failed phase={phase}: {exc}")

    def _set_capture_failure_result(self, reason: str, *, request_id=None, generation=None, error=None,
                                    from_grabber=False, **extra):
        self._note_pickup_result(request_id, generation, reason, from_grabber=from_grabber)
        with self._cv:
            self._cap_active = False
            self._cap_result = {
                "arr": None,
                "md": None,
                "mean": 0.0,
                "reason": str(reason),
                "threshold": 0.0,
                "cap_id": int(getattr(self, "_cap_id", 0)),
                "request_id": request_id,
                "generation": generation,
            }
            if error is not None:
                self._cap_result["error"] = str(error)
            self._cap_result.update(extra)
            if self.is_capture_performance_diagnostics_enabled():
                self._cap_result.update(self._capture_profile_metadata())
            self._cap_done.set()
            self._cv.notify_all()

    def recover_stale_capture(self, reason: str = "") -> dict:
        reason = str(reason or "stale_capture_recovery")
        restarted = False
        backend_reopened = False
        backend_error = None
        ready_for_retry = False
        worker_alive_after_join = False
        old_backend = self._get_current_capture_backend()
        self._log_capture_phase(
            "recovery_start",
            backend=old_backend,
            reason=reason,
            level="warning",
        )
        try:
            if old_backend is not None:
                old_backend.trigger_low()
            else:
                self._trigger_low()
        except StaleCaptureBackend:
            pass
        except Exception as exc:
            print(f"[Camera] recovery trigger-low failed: {exc}")
        with self._cv:
            self._capture_generation += 1
            generation = int(self._capture_generation)
            self._cap_active = False
            self._emit_on_complete = False
            self._cap_request_id = None
            self._cap_result = {
                "arr": None,
                "md": None,
                "mean": 0.0,
                "reason": "recovered_stale_capture",
                "error": reason,
                "threshold": 0.0,
                "cap_id": int(getattr(self, "_cap_id", 0)),
                "generation": generation,
                "backend_id": getattr(old_backend, "backend_id", None),
            }
            self._cap_done.set()
            self._cv.notify_all()
        worker = getattr(self, "_capture_worker_thread", None)
        if worker is not None and worker is not threading.current_thread():
            try:
                worker.join(timeout=0.25)
                worker_alive_after_join = bool(worker.is_alive())
            except Exception:
                worker_alive_after_join = True

        self._capture_worker_active.clear()

        try:
            self._replace_capture_backend(reason=reason)
            backend_reopened = True
        except Exception as exc:
            backend_error = str(exc)
            print(f"[Camera] recovery backend reopen failed: {exc}")

        if worker_alive_after_join and self.camera is not None:
            try:
                self.stop_camera()
                self.start_camera()
                restarted = True
            except Exception as exc:
                print(f"[Camera] recovery camera restart failed: {exc}")
        backend_ready = backend_reopened and self._capture_backend_ready()
        camera_ready = self._camera_ready_for_capture()
        if worker_alive_after_join and self.camera is not None and not restarted:
            camera_ready = False
        ready_for_retry = bool(backend_ready and camera_ready)

        result = {
            "ok": True,
            "ready_for_retry": bool(ready_for_retry),
            "reason": reason,
            "generation": generation,
            "worker_alive_after_join": worker_alive_after_join,
            "camera_restarted": restarted,
            "backend_reopened": backend_reopened,
            "backend_id": self._capture_backend_id(),
            "backend_ready": bool(backend_ready),
            "camera_ready": bool(camera_ready),
        }
        if backend_error:
            result["backend_error"] = backend_error
            result["ok"] = False
        self._log_capture_phase(
            "recovery_end",
            backend=self._get_current_capture_backend(),
            generation=generation,
            reason=reason,
            ready_for_retry=bool(ready_for_retry),
            worker_alive_after_join=worker_alive_after_join,
            camera_restarted=restarted,
            backend_reopened=backend_reopened,
            backend_ready=bool(backend_ready),
            camera_ready=bool(camera_ready),
            level="warning",
        )
        return result

    def change_exposure_time(self, exposure_time_us, handler=None):
        self.exposure_time = int(exposure_time_us)
        self._configured_frame_duration_us = int(self.exposure_time)
        if self.camera:
            self.camera.set_controls({
                "FrameDurationLimits": (self.exposure_time, self.exposure_time),
                "ExposureTime": self.exposure_time,
                "AeEnable": False,
                "AwbEnable": False,
            })
        if handler:
            handler()

    # --- grabber (sole consumer of capture_request) ---
    def _grabber(self):
        while self._grab_running and self.camera:
            req = self.camera.capture_request()
            if req is None:
                continue
            t_done_ns = time.monotonic_ns()  # completion time (local monotonic)
            diagnostics_enabled = self.is_capture_performance_diagnostics_enabled()
            dual_stream = self._dual_stream_detection_enabled()
            main_arr = None
            md = None
            mean = 0.0
            frame_timing = None
            try:
                md  = req.get_metadata()
                if dual_stream:
                    try:
                        lores_started_ns = time.monotonic_ns() if diagnostics_enabled else None
                        lores_done_ns = None
                        lores = req.make_array("lores")
                        lores_done_ns = time.monotonic_ns() if diagnostics_enabled else None
                        mean_started_ns = time.monotonic_ns() if diagnostics_enabled else None
                        mean = self._lores_signal_mean(lores)
                        mean_done_ns = time.monotonic_ns() if diagnostics_enabled else None
                        if not self._is_valid_lores_detection(lores, mean):
                            raise RuntimeError("invalid lores detection frame")
                    except Exception as exc:
                        self._handle_dual_stream_runtime_failure(
                            exc,
                            request_id=getattr(self, "_cap_request_id", None),
                            generation=getattr(self, "_capture_generation", None),
                        )
                        continue
                    if diagnostics_enabled:
                        frame_timing = {
                            "detection_stream": "lores",
                            "lores_make_array_ms": (
                                float(lores_done_ns - lores_started_ns) / 1_000_000.0
                                if lores_started_ns is not None and lores_done_ns is not None
                                else None
                            ),
                            "lores_signal_mean_ms": (
                                float(mean_done_ns - mean_started_ns) / 1_000_000.0
                                if mean_started_ns is not None and mean_done_ns is not None
                                else None
                            ),
                            "signal_mean_ms": (
                                float(mean_done_ns - mean_started_ns) / 1_000_000.0
                                if mean_started_ns is not None and mean_done_ns is not None
                                else None
                            ),
                            "main_converted_for_selected_frame": False,
                        }
                else:
                    make_array_started_ns = time.monotonic_ns() if diagnostics_enabled else None
                    make_array_done_ns = None
                    main_arr = req.make_array("main")
                    make_array_done_ns = time.monotonic_ns() if diagnostics_enabled else None
                    mean_started_ns = time.monotonic_ns() if diagnostics_enabled else None
                    mean = self._signal_mean(main_arr)
                    mean_done_ns = time.monotonic_ns() if diagnostics_enabled else None
                    if diagnostics_enabled:
                        main_make_array_ms = (
                            float(make_array_done_ns - make_array_started_ns) / 1_000_000.0
                            if make_array_started_ns is not None and make_array_done_ns is not None
                            else None
                        )
                        frame_timing = {
                            "detection_stream": "main",
                            "make_array_ms": main_make_array_ms,
                            "main_make_array_ms": main_make_array_ms,
                            "signal_mean_ms": (
                                float(mean_done_ns - mean_started_ns) / 1_000_000.0
                                if mean_started_ns is not None and mean_done_ns is not None
                                else None
                            ),
                            "main_converted_for_selected_frame": True,
                        }
                # print(f"{mean}")  # your debug

                with self._cv:
                    previous_frame_done_ns = getattr(self, "_last_grabber_frame_done_ns", None)
                    frame_index = int(getattr(self, "_grabber_frame_index", 0) or 0) + 1
                    self._grabber_frame_index = frame_index
                    self._last_grabber_frame_done_ns = t_done_ns
                    if diagnostics_enabled:
                        if frame_timing is None:
                            frame_timing = {}
                        frame_timing.update(
                            {
                                "frame_index": frame_index,
                                "frame_done_ns": int(t_done_ns),
                                "selected_frame_interval_ms": self._frame_timing_delta_ms(
                                    previous_frame_done_ns,
                                    t_done_ns,
                                ),
                            }
                        )
                    if dual_stream:
                        entry = {
                            "arr": None,
                            "md": md,
                            "t_done_ns": t_done_ns,
                            "mean": mean,
                            "frame_timing": frame_timing,
                        }
                    else:
                        entry = (main_arr, md, t_done_ns, mean, frame_timing)
                    self._buf.append(entry)

                    if self._cap_active:
                        # time-gated: only evaluate frames strictly after arming time
                        if t_done_ns > self._cap_arm_ns:
                            self._cap_seen += 1

                            # track brightest among post-arm frames
                            brightest_mean = None
                            if self._cap_brightest is not None:
                                try:
                                    brightest_mean = self._frame_buffer_entry_parts(self._cap_brightest)[3]
                                except Exception:
                                    brightest_mean = None
                            if (self._cap_brightest is None) or (brightest_mean is None) or (mean > brightest_mean):
                                self._cap_brightest = entry

                            selected_arr = None if dual_stream else main_arr
                            selected_md = md
                            selected_mean = mean
                            selected_timing = frame_timing
                            selected_reason = None

                            # first above-threshold wins
                            if mean >= self._cap_threshold:
                                selected_reason = "threshold"
                            elif (self._cap_seen >= self._cap_max_new) or (time.monotonic() > self._cap_deadline):
                                selected_reason = "fallback"
                                if not dual_stream and self._cap_brightest is not None:
                                    selected_arr, selected_md, _b_t, selected_mean, selected_timing = (
                                        self._frame_buffer_entry_parts(self._cap_brightest)
                                    )

                            if selected_reason is not None:
                                if dual_stream:
                                    main_started_ns = time.monotonic_ns() if diagnostics_enabled else None
                                    main_done_ns = None
                                    main_arr = req.make_array("main")
                                    main_done_ns = time.monotonic_ns() if diagnostics_enabled else None
                                    selected_arr = main_arr
                                    if isinstance(entry, dict):
                                        entry["arr"] = main_arr
                                    if diagnostics_enabled:
                                        if selected_timing is None:
                                            selected_timing = {}
                                        main_make_array_ms = (
                                            float(main_done_ns - main_started_ns) / 1_000_000.0
                                            if main_started_ns is not None and main_done_ns is not None
                                            else None
                                        )
                                        selected_timing["make_array_ms"] = main_make_array_ms
                                        selected_timing["main_make_array_ms"] = main_make_array_ms
                                        selected_timing["main_converted_for_selected_frame"] = True
                                self._print_capture_debug(
                                    f"[Capture] request_id={getattr(self, '_cap_request_id', None)} "
                                    f"gen={getattr(self, '_capture_generation', 0)} "
                                    f"cap_id={self._cap_id} mean={selected_mean:.1f} "
                                    f"thr={self._cap_threshold:.1f}"
                                )
                                self._complete_capture_locked(
                                    selected_arr,
                                    selected_md,
                                    selected_mean,
                                    reason=selected_reason,
                                    frame_timing=selected_timing,
                                )

                    self._cv.notify_all()
            finally:
                req.release()

    # --- finalize one capture ---
    def _complete_capture_locked(self, arr, md, mean, reason, *, frame_timing=None, selection_metadata=None):
        self._cap_active = False
        self._trigger_low()  # drop trigger now that we have a frame

        diagnostics_enabled = self.is_capture_performance_diagnostics_enabled()
        result_ns = None
        rotate_ms = None
        if self._cap_emit_rotate:
            rotate_started_ns = time.monotonic_ns() if diagnostics_enabled else None
            arr = cv2.rotate(arr, cv2.ROTATE_90_CLOCKWISE)
            rotate_done_ns = time.monotonic_ns() if diagnostics_enabled else None
            if diagnostics_enabled and rotate_started_ns is not None and rotate_done_ns is not None:
                rotate_ms = float(rotate_done_ns - rotate_started_ns) / 1_000_000.0
        elif diagnostics_enabled:
            rotate_ms = 0.0

        self.latest_frame = arr
        backend = self._get_current_capture_backend()
        result = {
            "arr": arr,
            "md": md,
            "mean": float(mean),
            "reason": str(reason),
            "threshold": float(self._cap_threshold),
            "cap_id": int(self._cap_id),
            "request_id": getattr(self, "_cap_request_id", None),
            "generation": int(getattr(self, "_capture_generation", 0)),
            "backend_id": getattr(backend, "backend_id", None),
        }
        if diagnostics_enabled:
            if isinstance(frame_timing, dict):
                for key in (
                    "make_array_ms",
                    "signal_mean_ms",
                    "lores_make_array_ms",
                    "lores_signal_mean_ms",
                    "main_make_array_ms",
                    "detection_stream",
                    "main_converted_for_selected_frame",
                ):
                    if key in frame_timing:
                        result[key] = frame_timing.get(key)
                selected_frame_index = frame_timing.get("frame_index")
                selected_frame_done_ns = frame_timing.get("frame_done_ns")
                result["selected_frame_index"] = selected_frame_index
                result["selected_frame_interval_ms"] = frame_timing.get("selected_frame_interval_ms")
                ack_frame_index = getattr(self, "_cap_ack_frame_index", None)
                ack_ns = getattr(self, "_cap_ack_ns", None)
                if selected_frame_index is not None and ack_frame_index is not None:
                    try:
                        result["selected_frame_index_after_ack"] = int(selected_frame_index) - int(ack_frame_index)
                    except Exception:
                        result["selected_frame_index_after_ack"] = None
                else:
                    result["selected_frame_index_after_ack"] = None
                result["selected_frame_done_after_ack_ms"] = self._frame_timing_delta_ms(
                    ack_ns,
                    selected_frame_done_ns,
                )
            result_ns = time.monotonic_ns()
            result.update(
                {
                    "rotate_ms": rotate_ms,
                    "frame_select_reason": str(reason),
                    "cap_seen": int(getattr(self, "_cap_seen", 0)),
                    "cap_max_new": int(getattr(self, "_cap_max_new", 0)),
                    **self._capture_profile_metadata(),
                    **self._camera_config_metadata(),
                    **self._selected_frame_metadata(md),
                }
            )
            if isinstance(selection_metadata, dict):
                result.update(selection_metadata)
        self._cap_result = result
        self._note_pickup_result(result["request_id"], result["generation"], reason, from_grabber=True)
        self._cap_done.set()
        # print(f"[Chosen] mean={mean:.1f} reason={reason} "
        #       f"Exp(us)={md.get('ExposureTime') if md else None} "
        #       f"FrameDur(us)={md.get('FrameDuration') if md else None}")

        # Only emit if allowed (wrappers will re-emit after a successful retry)
        if self._emit_on_complete:
            self.image_captured_signal.emit()
        # # Emit from grabber thread (Qt will deliver safely)
        # self.image_captured_signal.emit()

    # --- helpers ---
    def _baseline_before_ns_locked(self, cutoff_ns, N=4):
        """Compute baseline mean/std from the last up-to-N frames with t_done_ns < cutoff_ns."""
        vals = []
        for entry in reversed(self._buf):
            _arr, _md, t_done_ns, mean, _frame_timing = self._frame_buffer_entry_parts(entry)
            if t_done_ns < cutoff_ns:
                vals.append(mean)
                if len(vals) >= N:
                    break
        if len(vals) < 2:
            tail = []
            for entry in list(self._buf)[-N:]:
                _arr, _md, t_done_ns, mean, _frame_timing = self._frame_buffer_entry_parts(entry)
                if t_done_ns < cutoff_ns:
                    tail.append(mean)
            vals = tail if tail else [0.0, 0.0]
        vals = np.array(vals, dtype=float)
        return float(np.mean(vals)), float(np.std(vals))

    # --- public API ---
    def get_latest_frame(self):
        return self.latest_frame

    def _emit_imaging_ejection_event(
        self,
        lifecycle,
        *,
        transport_epoch,
        generation,
        request_id,
        attempt_index,
        requested_droplet_count,
        detail="",
    ):
        try:
            self.imaging_ejection_event.emit(
                ImagingEjectionEvent(
                    transport_epoch=int(transport_epoch),
                    capture_generation=int(generation or 0),
                    request_id=request_id,
                    attempt_index=int(attempt_index),
                    requested_droplet_count=(
                        None
                        if requested_droplet_count is None
                        else int(requested_droplet_count)
                    ),
                    lifecycle=lifecycle,
                    monotonic_ns=int(time.monotonic_ns()),
                    detail=str(detail or ""),
                )
            )
        except Exception:
            # Accounting instrumentation must never interfere with GPIO cleanup
            # or the established capture result path.
            logger.exception("Failed to emit imaging ejection lifecycle event")

    def _raise_if_pickup_stopped(self):
        # Cancellation can arrive after the ACK while this worker waits for
        # a frame. Observe the stop without admitting or counting a trigger.
        guard = getattr(self, "_pickup_guard", None)
        if guard is not None and guard.failure:
            raise RuntimeError(guard.failure)

    def _restart_capture_camera(self):
        self._raise_if_pickup_stopped()
        self.stop_camera()
        self._raise_if_pickup_stopped()
        self.start_camera()

    def _note_pickup_result(self, request_id, generation, reason, *, pending_only=False, from_grabber=False):
        attempts = getattr(self, "_pickup_attempts", None)
        if not attempts:
            return
        # Retries reuse the request and generation. The grabber owns the arm
        # it received, even while the next trigger is already in progress.
        row = getattr(self, "_armed_pickup_attempt", None) if from_grabber else attempts[-1]
        if (row and row["generation"] == generation and row["request_id"] == _attempt_value(request_id)
                and (not pending_only or row["reason"] == "pending")):
            reason = reason[:64] if type(reason) is str else "unknown"
            if from_grabber:
                # A timeout recorded by the waiting worker always wins.
                row.setdefault("frame_reason", reason)
            else:
                key = "frame_reason" if row["ack_consumed_ns"] is not None else "reason"
                row[key] = reason

    def _record_pickup_telemetry(self, request_id, generation, attempt_index, transport_epoch):
        source = getattr(self, "_pickup_telemetry_machine", None)
        machine = source() if source is not None else None
        attempts = getattr(self, "_pickup_attempts", None)
        if getattr(machine, "_telemetry_capture", None) is None or not attempts:
            return
        try:
            row = dict(attempts[-1])
        except (IndexError, TypeError, ValueError):
            return
        if (row.get("request_id"), row.get("generation"), row.get("attempt_index")) == (
            _attempt_value(request_id), _attempt_value(generation), attempt_index,
        ):
            observe_telemetry(machine, "imager", {"epoch": transport_epoch, "frame_reason": None, **row})

    def capture_non_blocking(
        self,
        max_new_frames=6,
        timeout_s=1,
        *,
        emit_signal=True,
        request_id=None,
        generation=None,
        backend=None,
        backend_id=None,
        attempt_index=1,
        requested_droplet_count=None,
        transport_epoch=0,
    ):
        """
        Arms a single attempt. The grabber will complete it and either emit
        image_captured_signal (if emit_signal=True) or just set _cap_result/_cap_done.
        """
        self._raise_if_pickup_stopped()
        phase_started_ns = time.monotonic_ns()
        attempt = None
        attempts = getattr(self, "_pickup_attempts", None)
        if attempts is not None:
            # Only guarded cameras have this history. The backend reports edge
            # readiness, not the ACK level. Never sample the line to infer it.
            queued = getattr(self, "_pickup_queued", {})
            attempt = dict(
                request_id=_attempt_value(request_id), generation=_attempt_value(generation),
                attempt_index=_attempt_value(attempt_index),
                requested_droplet_count=_attempt_value(requested_droplet_count), started_ns=phase_started_ns,
                trigger_high_ns=None, trigger_low_ns=None, ack_seen_ns=None, ack_consumed_ns=None,
                edge_wait_started_ns=None, edge_wait_ended_ns=None,
                ack_level=None, drained_edges=0, reason="pending",
            )
            if queued.get("request_id") == attempt["request_id"]:
                attempt.update(queued)
            attempts.append(attempt)
        backend = self._resolve_capture_backend(backend)
        backend_id = backend_id if backend_id is not None else getattr(backend, "backend_id", None)
        if (
            self.camera is not None
            and hasattr(self, "_grab_running")
            and not bool(getattr(self, "_grab_running", False))
        ):
            try:
                self._restart_capture_camera()
            except Exception as exc:
                self._set_capture_failure_result(
                    "camera_restart_failed",
                    request_id=request_id,
                    generation=generation,
                    error=str(exc),
                    backend_id=backend_id,
                )
                return
        if not self.camera:
            print("Camera not started.")
            self._set_capture_failure_result(
                "camera_not_started",
                request_id=request_id,
                generation=generation,
                backend_id=backend_id,
            )
            return
        if backend is None:
            self._set_capture_failure_result(
                "backend_not_available",
                request_id=request_id,
                generation=generation,
                backend_id=backend_id,
            )
            return
        self._raise_if_worker_context_stale(backend=backend, generation=generation, action="capture_non_blocking")

        with self._cv:
            self._cap_done.clear()
            self._cap_result = None
            self._cap_request_id = request_id
            self._cap_ack_ns = None
            self._cap_ack_frame_index = None
            self._cap_ack_frame_done_ns = None

        # Drain stale edges from previous runs
        drain_start_ns = time.monotonic_ns()
        drain_count = 0
        drain_max_edges = int(getattr(self, "prearm_drain_max_edges", 16))
        drain_timeout_s = float(getattr(self, "prearm_drain_timeout_s", 0.050))
        ack_ns = None
        self._log_capture_phase(
            "drain_start",
            request_id=request_id,
            generation=generation,
            started_ns=phase_started_ns,
            backend=backend,
            drain_max_edges=drain_max_edges,
            drain_timeout_ms=f"{drain_timeout_s * 1000.0:.1f}",
        )
        self._raise_if_pickup_stopped()
        while backend.event_wait(0):
            self._raise_if_worker_context_stale(backend=backend, generation=generation, action="stale_edge_drain")
            self._raise_if_pickup_stopped()
            backend.event_consume()
            drain_count += 1
            if attempt is not None:
                attempt["drained_edges"] = drain_count
            elapsed_s = (time.monotonic_ns() - drain_start_ns) / 1_000_000_000.0
            if drain_count >= drain_max_edges or elapsed_s >= drain_timeout_s:
                try:
                    backend.trigger_low()
                except StaleCaptureBackend:
                    pass
                self._log_capture_phase(
                    "drain_stuck",
                    request_id=request_id,
                    generation=generation,
                    started_ns=phase_started_ns,
                    backend=backend,
                    drained_edges=drain_count,
                    elapsed_drain_ms=f"{elapsed_s * 1000.0:.1f}",
                )
                self._set_capture_failure_result(
                    "edge_drain_stuck",
                    request_id=request_id,
                    generation=generation,
                    backend_id=backend_id,
                    drained_edges=drain_count,
                    drain_elapsed_ms=float(elapsed_s * 1000.0),
                )
                return
        self._log_capture_phase(
            "drain_done",
            request_id=request_id,
            generation=generation,
            started_ns=phase_started_ns,
            backend=backend,
            drained_edges=drain_count,
        )

        trigger_asserted = False
        ejection_triggered = False
        ejection_acknowledged = False
        edge_timed_out = False
        ejection_failure_detail = "trigger was not acknowledged"
        failure = "trigger_refused"
        try:
            self._raise_if_worker_context_stale(backend=backend, generation=generation, action="trigger_high")
            # Pulse the MCU trigger, then wait for the flash-fired ACK with the
            # line low so delayed flash work cannot trip firmware line-high safety.
            trigger_pulse_s = self._trigger_pulse_duration_s()
            guard = getattr(self, "_pickup_trigger", None)
            if guard is not None:
                # Retries run on the capture thread and can outlive their original grant.
                guard(request_id, requested_droplet_count, transport_epoch)
            failure = "trigger_high_error"
            try:
                backend.trigger_high()
            except Exception:
                if guard is not None:
                    # The write may have reached GPIO before the exception.
                    # Deassert in finally and report uncertainty, never an ACK.
                    trigger_asserted = ejection_triggered = True
                    ejection_failure_detail = "trigger-high write outcome unknown"
                raise
            trigger_asserted = True
            ejection_triggered = True
            if attempt is not None:
                attempt["trigger_high_ns"] = time.monotonic_ns()
            failure = "trigger_pulse_error"
            self._emit_imaging_ejection_event(
                ImagingEjectionLifecycle.TRIGGERED,
                transport_epoch=transport_epoch,
                generation=generation,
                request_id=request_id,
                attempt_index=attempt_index,
                requested_droplet_count=requested_droplet_count,
            )
            self._log_capture_phase(
                "trigger_high",
                request_id=request_id,
                generation=generation,
                started_ns=phase_started_ns,
                backend=backend,
                drained_edges=drain_count,
                trigger_pulse_ms=f"{trigger_pulse_s * 1000.0:.1f}",
            )
            time.sleep(trigger_pulse_s)
            failure = "trigger_low_error"
            backend.trigger_low()
            trigger_asserted = False
            if attempt is not None:
                attempt["trigger_low_ns"] = time.monotonic_ns()
            self._log_capture_phase(
                "trigger_low",
                request_id=request_id,
                generation=generation,
                started_ns=phase_started_ns,
                backend=backend,
                drained_edges=drain_count,
                trigger_pulse_ms=f"{trigger_pulse_s * 1000.0:.1f}",
            )
            self._log_capture_phase(
                "trigger_pulse_done",
                request_id=request_id,
                generation=generation,
                started_ns=phase_started_ns,
                backend=backend,
                drained_edges=drain_count,
                trigger_pulse_ms=f"{trigger_pulse_s * 1000.0:.1f}",
            )
            # Wait for MCU "flash fired" ACK
            try:
                self._log_capture_phase(
                    "edge_wait_start",
                    request_id=request_id,
                    generation=generation,
                    started_ns=phase_started_ns,
                    backend=backend,
                    timeout_s=timeout_s,
                    drained_edges=drain_count,
                )
                if attempt is not None:
                    attempt["edge_wait_started_ns"] = time.monotonic_ns()
                fired = backend.event_wait(timeout_s)
                if attempt is not None:
                    attempt["edge_wait_ended_ns"] = time.monotonic_ns()
                    if fired:
                        attempt["ack_seen_ns"] = attempt["edge_wait_ended_ns"]
                self._raise_if_worker_context_stale(backend=backend, generation=generation, action="edge_wait")
                self._log_capture_phase(
                    "edge_wait_done",
                    request_id=request_id,
                    generation=generation,
                    started_ns=phase_started_ns,
                    backend=backend,
                    fired=bool(fired),
                    drained_edges=drain_count,
                )
            except StaleCaptureBackend:
                raise
            except Exception as e:
                if attempt is not None:
                    attempt["reason"] = "edge_wait_error"
                ejection_failure_detail = f"flash acknowledgement wait failed: {type(e).__name__}"
                print(f"Error while waiting for flash-fired edge: {e}")
                self._log_capture_phase(
                    "backend_error",
                    request_id=request_id,
                    generation=generation,
                    started_ns=phase_started_ns,
                    backend=backend,
                    error=str(e),
                    level="warning",
                )
                self._set_capture_failure_result(
                    "edge_wait_error",
                    request_id=request_id,
                    generation=generation,
                    error=str(e),
                    backend_id=backend_id,
                    drained_edges=drain_count,
                )
                return

            if not fired:
                edge_timed_out = True
                ejection_failure_detail = "flash acknowledgement timed out"
                print("Timed out waiting for flash-fired edge.")
                self._set_capture_failure_result(
                    "edge_timeout",
                    request_id=request_id,
                    generation=generation,
                    backend_id=backend_id,
                    drained_edges=drain_count,
                )
                return
            ack_ns = time.monotonic_ns()
            with self._cv:
                self._cap_ack_ns = ack_ns
                self._cap_ack_frame_index = getattr(self, "_grabber_frame_index", None)
                self._cap_ack_frame_done_ns = getattr(self, "_last_grabber_frame_done_ns", None)
            failure = "edge_consume_error"
            backend.event_consume()
            ejection_acknowledged = True
            if attempt is not None:
                attempt.update(ack_consumed_ns=time.monotonic_ns(), reason="acknowledged")
            self._emit_imaging_ejection_event(
                ImagingEjectionLifecycle.ACKNOWLEDGED,
                transport_epoch=transport_epoch,
                generation=generation,
                request_id=request_id,
                attempt_index=attempt_index,
                requested_droplet_count=requested_droplet_count,
            )
            self._log_capture_phase(
                "edge_consume_done",
                request_id=request_id,
                generation=generation,
                started_ns=phase_started_ns,
                backend=backend,
                drained_edges=drain_count,
            )
        except Exception as exc:
            if attempt is not None:
                attempt["reason"] = "stale_backend" if isinstance(exc, StaleCaptureBackend) else failure
            raise
        finally:
            try:
                if trigger_asserted:
                    try:
                        backend.trigger_low()
                    except Exception:
                        if guard is None:
                            raise
                        # Keep the original failure and both pieces of evidence.
                        ejection_failure_detail += ", trigger-low cleanup failed"
                        if attempt is not None:
                            attempt["cleanup_low_failed"] = True
                    else:
                        if attempt is not None:
                            attempt["trigger_low_ns"] = time.monotonic_ns()
            finally:
                if ejection_triggered and not ejection_acknowledged:
                    if guard is not None:
                        # The worker may have been superseded during failure reporting.
                        current = (edge_timed_out and backend is self._get_current_capture_backend()
                                   and generation is not None and generation == self._capture_generation)
                        self._pickup_trigger_failed(
                            (request_id, requested_droplet_count, transport_epoch), current,
                            (self, self.camera, self._grab_thread, backend, generation))
                    self._emit_imaging_ejection_event(
                        ImagingEjectionLifecycle.UNCERTAIN,
                        transport_epoch=transport_epoch,
                        generation=generation,
                        request_id=request_id,
                        attempt_index=attempt_index,
                        requested_droplet_count=requested_droplet_count,
                        detail=ejection_failure_detail,
                    )

        self._raise_if_worker_context_stale(backend=backend, generation=generation, action="arm_start")
        arm_ns = time.monotonic_ns()
        self._log_capture_phase(
            "arm_start",
            request_id=request_id,
            generation=generation,
            started_ns=phase_started_ns,
            backend=backend,
            drained_edges=drain_count,
        )
        with self._cv:
            base_mean, base_std = self._baseline_before_ns_locked(arm_ns, N=4)
            threshold = base_mean + self.k_sigma * max(base_std, 1.0) + self.min_delta
            threshold = min(threshold, 150.0)

            self._cap_id         += 1
            self._armed_pickup_attempt = attempt
            self._cap_active      = True
            self._cap_arm_ns      = arm_ns
            self._cap_deadline    = time.monotonic() + timeout_s
            self._cap_max_new     = max_new_frames
            self._cap_seen        = 0
            self._cap_threshold   = threshold
            self._cap_brightest   = None
            self._emit_on_complete = bool(emit_signal)
            self._cap_request_id = request_id
            self._cap_ack_ns = ack_ns
            self._cap_ack_frame_index = getattr(self, "_cap_ack_frame_index", None)
            self._cap_ack_frame_done_ns = getattr(self, "_cap_ack_frame_done_ns", None)

            self._cap_done.clear()
            self._cap_result = None

            self._print_capture_debug(
                f"[Arm] request_id={request_id} gen={generation} cap_id={self._cap_id} "
                f"backend_id={backend_id} "
                f"base_mean={base_mean:.1f} base_std={base_std:.1f} "
                f"threshold={threshold:.1f} arm_ns={arm_ns}"
            )
            
    def capture_with_retry_sync(
        self,
        attempts=3,
        *,
        max_new_frames=6,
        attempt_timeout_s=1,
        small_sleep_between=0.02,
        success_reasons=("threshold",),
        request_id=None,
        generation=None,
        backend=None,
        backend_id=None,
        requested_droplet_count=None,
        transport_epoch=0,
    ) -> dict:
        """
        Block until we get a 'threshold' capture or exhaust attempts.
        Returns a completion payload on success.
        Raises RuntimeError on failure.
        """
        last_reason = None
        backend = self._resolve_capture_backend(backend)
        backend_id = backend_id if backend_id is not None else getattr(backend, "backend_id", None)
        retry_started_ns = time.monotonic_ns()
        attempt_started_ns = retry_started_ns

        def _retry_total_elapsed_ms():
            try:
                return (time.monotonic_ns() - int(retry_started_ns)) / 1_000_000.0
            except Exception:
                return 0.0

        for i in range(attempts):
            self._raise_if_worker_context_stale(backend=backend, generation=generation, action="retry_attempt")
            attempt_index = i + 1
            attempt_started_ns = time.monotonic_ns()
            self._log_capture_phase(
                "retry_attempt_start",
                request_id=request_id,
                generation=generation,
                started_ns=attempt_started_ns,
                backend=backend,
                retry_attempt=attempt_index,
                retry_attempts=int(attempts),
                retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                max_new_frames=int(max_new_frames),
                attempt_timeout_s=float(attempt_timeout_s),
                print_phase=False,
            )
            # For each attempt, suppress automatic emission; we'll emit once on success.
            try:
                self.capture_non_blocking(max_new_frames=max_new_frames,
                                        timeout_s=attempt_timeout_s,
                                        emit_signal=False,
                                        request_id=request_id,
                                        generation=generation,
                                        backend=backend,
                                        backend_id=backend_id,
                                        attempt_index=attempt_index,
                                        requested_droplet_count=requested_droplet_count,
                                        transport_epoch=transport_epoch)
            except StaleCaptureBackend as exc:
                self._log_capture_phase(
                    "stale_worker_exit",
                    request_id=request_id,
                    generation=generation,
                    started_ns=attempt_started_ns,
                    backend=backend,
                    retry_attempt=attempt_index,
                    retry_attempts=int(attempts),
                    retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                    error=str(exc),
                    level="warning",
                )
                self._set_capture_failure_result(
                    "stale_backend",
                    request_id=request_id,
                    generation=generation,
                    error=str(exc),
                    backend_id=backend_id,
                )
                self._record_pickup_telemetry(request_id, generation, attempt_index, transport_epoch)
                raise
            except Exception:
                # A drain or setup error can escape before the trigger block.
                self._note_pickup_result(request_id, generation, "prearm_error", pending_only=True)
                self._record_pickup_telemetry(request_id, generation, attempt_index, transport_epoch)
                raise

            # Wait for the grabber to select a frame or report edge timeout.
            # Allow a tiny grace beyond attempt_timeout_s to cover scheduling jitter.
            waited = self._cap_done.wait(attempt_timeout_s + 0.2)
            if not waited:
                last_reason = "attempt_timeout"
                self._note_pickup_result(request_id, generation, last_reason)
                self._record_pickup_telemetry(request_id, generation, attempt_index, transport_epoch)
                self._log_capture_phase(
                    "retry_attempt_result",
                    request_id=request_id,
                    generation=generation,
                    started_ns=attempt_started_ns,
                    backend=backend,
                    retry_attempt=attempt_index,
                    retry_attempts=int(attempts),
                    retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                    waited=False,
                    reason=last_reason,
                    will_retry=i < attempts - 1,
                    print_phase=False,
                )
                self._print_capture_debug(
                    f"[Retry] attempt {i+1}/{attempts} timed out waiting for completion",
                    level="warning",
                )
            else:
                res = self._cap_result or {}
                last_reason = res.get("reason", "unknown")
                self._record_pickup_telemetry(request_id, generation, attempt_index, transport_epoch)
                if last_reason == "stale_backend":
                    raise StaleCaptureBackend(str(res.get("error") or "stale_backend"))
                if last_reason in ("edge_timeout", "edge_wait_error") and getattr(self, "_pickup_trigger", None):
                    # The guarded trigger may have ejected. Preserve this attempt's
                    # uncertain result before another drain can consume a late edge.
                    raise RuntimeError(f"Unacknowledged imager trigger ({last_reason})")
                self._print_capture_debug(
                    f"[Retry] attempt {i+1}/{attempts} result reason={last_reason} "
                    f"mean={res.get('mean')} thr={res.get('threshold')}"
                )
                attempt_success = (last_reason in set(success_reasons)) and self.latest_frame is not None
                self._log_capture_phase(
                    "retry_attempt_result",
                    request_id=request_id,
                    generation=generation,
                    started_ns=attempt_started_ns,
                    backend=backend,
                    retry_attempt=attempt_index,
                    retry_attempts=int(attempts),
                    retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                    waited=True,
                    reason=str(last_reason),
                    mean=res.get("mean"),
                    threshold=res.get("threshold"),
                    cap_id=res.get("cap_id"),
                    make_array_ms=res.get("make_array_ms"),
                    signal_mean_ms=res.get("signal_mean_ms"),
                    rotate_ms=res.get("rotate_ms"),
                    frame_select_reason=res.get("frame_select_reason"),
                    cap_seen=res.get("cap_seen"),
                    cap_max_new=res.get("cap_max_new"),
                    capture_profile=res.get("capture_profile"),
                    requested_profile=res.get("requested_profile"),
                    effective_profile=res.get("effective_profile"),
                    fallback_active=res.get("fallback_active"),
                    fallback_reason=res.get("fallback_reason"),
                    fallback_error=res.get("fallback_error"),
                    signal_stride=res.get("signal_stride"),
                    signal_channel=res.get("signal_channel"),
                    cap_emit_rotate=res.get("cap_emit_rotate"),
                    detection_stream=res.get("detection_stream"),
                    lores_size=res.get("lores_size"),
                    lores_format=res.get("lores_format"),
                    lores_make_array_ms=res.get("lores_make_array_ms"),
                    lores_signal_mean_ms=res.get("lores_signal_mean_ms"),
                    main_make_array_ms=res.get("main_make_array_ms"),
                    main_converted_for_selected_frame=res.get("main_converted_for_selected_frame"),
                    selected_frame_index=res.get("selected_frame_index"),
                    selected_frame_interval_ms=res.get("selected_frame_interval_ms"),
                    selected_frame_index_after_ack=res.get("selected_frame_index_after_ack"),
                    selected_frame_done_after_ack_ms=res.get("selected_frame_done_after_ack_ms"),
                    stream_main_size=res.get("stream_main_size"),
                    stream_main_format=res.get("stream_main_format"),
                    stream_buffer_count=res.get("stream_buffer_count"),
                    configured_exposure_time_us=res.get("configured_exposure_time_us"),
                    configured_frame_duration_us=res.get("configured_frame_duration_us"),
                    selected_metadata_exposure_time_us=res.get("selected_metadata_exposure_time_us"),
                    selected_metadata_frame_duration_us=res.get("selected_metadata_frame_duration_us"),
                    selected_metadata_sensor_timestamp_ns=res.get("selected_metadata_sensor_timestamp_ns"),
                    success=bool(attempt_success),
                    will_retry=(not attempt_success) and i < attempts - 1,
                    print_phase=False,
                )

                # success criterion: first frame that *crossed* threshold
                if attempt_success:
                    capture_info = dict(res)
                    capture_info.pop("arr", None)
                    self._log_capture_phase(
                        "retry_success",
                        request_id=request_id,
                        generation=generation,
                        started_ns=attempt_started_ns,
                        backend=backend,
                        retry_attempt=attempt_index,
                        retry_attempts=int(attempts),
                        retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                        reason=str(last_reason),
                        mean=res.get("mean"),
                        threshold=res.get("threshold"),
                        cap_id=res.get("cap_id"),
                        print_phase=False,
                    )
                    return {
                        "status": "success",
                        "request_id": request_id,
                        "generation": generation,
                        "backend_id": backend_id,
                        "cap_id": int(res.get("cap_id") or 0),
                        "frame": self.latest_frame,
                        "capture_info": capture_info,
                        "reason": str(last_reason),
                    }

            # not acceptable → try again unless we’re out of attempts
            if i < attempts - 1:
                self._raise_if_pickup_stopped()
                if last_reason == "dual_stream_lores_failed":
                    try:
                        self._restart_capture_camera()
                    except Exception as exc:
                        self._log_capture_phase(
                            "capture_profile_fallback_restart_failed",
                            request_id=request_id,
                            generation=generation,
                            started_ns=attempt_started_ns,
                            backend=backend,
                            retry_attempt=attempt_index,
                            retry_attempts=int(attempts),
                            retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                            reason=str(last_reason or ""),
                            error=str(exc),
                            level="warning",
                        )
                        raise
                self._log_capture_phase(
                    "retrying",
                    request_id=request_id,
                    generation=generation,
                    started_ns=attempt_started_ns,
                    backend=backend,
                    retry_attempt=attempt_index,
                    retry_attempts=int(attempts),
                    retry_total_elapsed_ms=_retry_total_elapsed_ms(),
                    next_retry_attempt=attempt_index + 1,
                    reason=str(last_reason or ""),
                    sleep_s=float(small_sleep_between),
                    print_phase=False,
                )
                time.sleep(small_sleep_between)

        msg = f"Flash capture failed after {attempts} attempts (last_reason={last_reason})"
        self._log_capture_phase(
            "retry_exhausted",
            request_id=request_id,
            generation=generation,
            started_ns=attempt_started_ns,
            backend=backend,
            retry_attempts=int(attempts),
            retry_total_elapsed_ms=_retry_total_elapsed_ms(),
            reason=str(last_reason or ""),
            level="warning",
            print_phase=False,
        )
        raise RuntimeError(msg)
    
    def capture_with_retry_async(
        self,
        attempts=5,
        *,
        max_new_frames=10,
        attempt_timeout_s=1.0,
        small_sleep_between=0.05,
        success_reasons=("threshold",),
        request_id=None,
        capture_context=None,
        requested_droplet_count=None,
        transport_epoch=0,
    ):
        """
        Start a capture with internal retries. On success, emits capture_completed_signal once.
        On failure, emits capture_failed_signal(str). Returns immediately.
        """
        if self._capture_worker_active.is_set():
            state = self.get_capture_state()
            print(f"[Camera] capture rejected request_id={request_id} reason=worker_active state={state}")
            return False
        if not self.camera:
            print(f"[Camera] capture rejected request_id={request_id} reason=camera_not_started state={self.get_capture_state()}")
            return False
        backend = self._get_current_capture_backend()
        if backend is None and hasattr(self, "_trig_chip_name"):
            try:
                backend = self._replace_capture_backend(reason="capture_queue_missing_backend")
            except Exception as exc:
                print(
                    f"[Camera] capture rejected request_id={request_id} "
                    f"reason=backend_unavailable error={exc} state={self.get_capture_state()}"
                )
                return False
        if backend is not None and not bool(getattr(backend, "is_open", False)):
            print(f"[Camera] capture rejected request_id={request_id} reason=backend_closed state={self.get_capture_state()}")
            return False
        backend_id = getattr(backend, "backend_id", None)
        queued_monotonic_ns = time.monotonic_ns()

        self._capture_worker_active.set()
        with self._cv:
            self._capture_generation += 1
            generation = int(self._capture_generation)
        self._start_capture_performance_trace(request_id, generation)

        def _runner():
            worker_started_monotonic_ns = time.monotonic_ns()
            payload = None
            try:
                payload = self.capture_with_retry_sync(
                    attempts=attempts,
                    max_new_frames=max_new_frames,
                    attempt_timeout_s=attempt_timeout_s,
                    small_sleep_between=small_sleep_between,
                    success_reasons=success_reasons,
                    request_id=request_id,
                    generation=generation,
                    backend=backend,
                    backend_id=backend_id,
                    requested_droplet_count=requested_droplet_count,
                    transport_epoch=transport_epoch,
                )
            except StaleCaptureBackend as e:
                capture_info = self.get_last_capture_result() or {}
                capture_info.pop("arr", None)
                payload = {
                    "status": "stale",
                    "stale": True,
                    "request_id": request_id,
                    "generation": generation,
                    "backend_id": backend_id,
                    "cap_id": int(capture_info.get("cap_id") or 0),
                    "frame": None,
                    "capture_info": capture_info,
                    "reason": str(capture_info.get("reason") or "stale_backend"),
                    "error": str(e),
                }
            except Exception as e:
                capture_info = self.get_last_capture_result() or {}
                capture_info.pop("arr", None)
                payload = {
                    "status": "failed",
                    "request_id": request_id,
                    "generation": generation,
                    "backend_id": backend_id,
                    "cap_id": int(capture_info.get("cap_id") or 0),
                    "frame": None,
                    "capture_info": capture_info,
                    "reason": str(capture_info.get("reason") or "retry_failed"),
                    "error": str(e),
                }
            finally:
                worker_completed_monotonic_ns = time.monotonic_ns()
                # Release the worker latch before any Qt signal delivery. A stranded
                # completion signal must not make every later capture look busy.
                self._capture_worker_active.clear()
                if getattr(self, "_capture_worker_thread", None) is threading.current_thread():
                    self._capture_worker_thread = None

            if not isinstance(payload, dict):
                payload = {
                    "status": "failed",
                    "request_id": request_id,
                    "generation": generation,
                    "backend_id": backend_id,
                    "cap_id": 0,
                    "frame": None,
                    "capture_info": {},
                    "reason": "missing_payload",
                    "error": "Capture worker produced no payload.",
                }

            payload = dict(payload)
            payload.setdefault("request_id", request_id)
            payload.setdefault("generation", generation)
            payload.setdefault("backend_id", backend_id)
            payload["capture_context"] = capture_context
            payload["queued_monotonic_ns"] = int(queued_monotonic_ns)
            payload["worker_started_monotonic_ns"] = int(worker_started_monotonic_ns)
            payload["worker_completed_monotonic_ns"] = int(worker_completed_monotonic_ns)

            trace = self._pop_capture_performance_trace(request_id, generation)
            capture_performance_summary = self._build_capture_performance_summary(
                trace,
                request_id=request_id,
                generation=generation,
                backend_id=backend_id,
                cap_id=payload.get("cap_id"),
            )
            if capture_performance_summary is not None:
                payload["capture_performance_summary"] = capture_performance_summary

            current_generation = int(getattr(self, "_capture_generation", 0))
            current_backend = self._get_current_capture_backend()
            current_backend_id = getattr(current_backend, "backend_id", None)
            if backend_id is not None and current_backend_id is not None and backend_id != current_backend_id:
                payload = dict(payload)
                payload["status"] = "stale"
                payload["stale"] = True
                payload["stale_reason"] = "worker_backend_superseded"
                payload["current_backend_id"] = current_backend_id
            if int(payload.get("generation") or -1) != current_generation:
                payload = dict(payload)
                payload["status"] = "stale"
                payload["stale"] = True
                payload.setdefault("stale_reason", "worker_generation_superseded")
                payload["current_generation"] = current_generation

            payload["worker_active"] = bool(self._capture_worker_active.is_set())
            self._print_capture_debug(
                f"[Camera] capture complete request_id={request_id} "
                f"status={payload.get('status')} cap_id={payload.get('cap_id')} "
                f"gen={payload.get('generation')} current_gen={current_generation} "
                f"backend_id={payload.get('backend_id')} current_backend_id={current_backend_id} "
                f"worker_active={payload.get('worker_active')}"
            )

            try:
                self.capture_completed_signal.emit(payload)
            except Exception as exc:
                print(f"[Camera] capture completion signal failed request_id={request_id}: {exc}")

            status = str(payload.get("status") or "")
            if status == "success":
                try:
                    self.image_captured_signal.emit()
                except Exception as exc:
                    print(f"[Camera] legacy image_captured_signal failed request_id={request_id}: {exc}")
            elif status == "failed":
                err = str(payload.get("error") or payload.get("reason") or "Capture failed.")
                try:
                    self.capture_failed_signal.emit(err)
                except Exception as exc:
                    print(f"[Camera] legacy capture_failed_signal failed request_id={request_id}: {exc}")

        t = threading.Thread(target=_runner, daemon=True)
        self._capture_worker_thread = t
        self._print_capture_debug(
            f"[Camera] capture queued request_id={request_id} gen={generation} "
            f"backend_id={backend_id} "
            f"attempts={attempts} max_new_frames={max_new_frames} timeout_s={attempt_timeout_s}"
        )
        t.start()
        return True

class RefuelCamera(QObject):
    def __init__(self):
        super().__init__()
        self.camera = None
        self.exposure_time = 20_000  # us
        self.frame_duration_us = self.exposure_time
        self.analogue_gain = 1.0
        self.led_pin = 27
        # self._chip_name = "gpiochip4"  # adjust if needed on your Pi
        self._chip_name, off = _gpiofind("GPIO"+str(self.led_pin))
        # v1/v2 compatible output line
        self._led = _make_output_line(self._chip_name, off,
                                             initial=0, consumer="refuel_led")

    def get_camera_control_defaults(self):
        exposure_time = int(self.exposure_time)
        frame_duration = int(getattr(self, "frame_duration_us", exposure_time))
        return {
            "FrameDurationLimits": (frame_duration, frame_duration),
            "ExposureTime": exposure_time,
            "AeEnable": False,
            "AwbEnable": False,
            "AnalogueGain": float(self.analogue_gain),
        }

    def start_camera(self):
        if self.camera is not None:
            return

        from picamera2 import Picamera2
        camera = Picamera2(0)
        try:
            camera.configure(camera.create_still_configuration(
                main={"size": camera.sensor_resolution, "format": "RGB888"}
            ))
            camera.set_controls(self.get_camera_control_defaults())
            camera.start()
        except Exception:
            try:
                camera.close()
            except Exception:
                pass
            raise
        self.camera = camera

    def capture_image(self):
        return self.camera.capture_array() if self.camera else None

    def stop_camera(self):
        camera_error = None
        led_error = None
        if self.camera:
            try:
                self.camera.stop()
            except Exception as exc:
                camera_error = exc
            try:
                self.camera.close()
            except Exception as exc:
                if camera_error is None:
                    camera_error = exc
            self.camera = None
        # ensure LED off on stop
        try:
            self._led.set_value(0)
        except Exception as exc:
            led_error = exc
        if led_error is not None:
            raise led_error
        if camera_error is not None:
            raise camera_error

    def led_on(self):
        print("---LED ON")
        self._led.set_value(1)

    def led_off(self):
        print("---LED OFF")
        self._led.set_value(0)

    def __del__(self):
        try:
            self._led.set_value(0)
            self._led.release()
        except Exception:
            pass


START_BYTE = 0xAA
CMD_STATUS = 0x02
CLEAR_QUEUE = 0xF2
GET_DIAGNOSTICS = 0x70
RESET_DIAGNOSTICS = 0x71
DIAGNOSTICS_ACK = 0x72
TRANSPORT_CAP_DIAGNOSTICS = 1 << 6
HELLO       = 0xF3
HELLO_ACK   = 0xF4
GOODBYE     = 0xF5
BYE_ACK     = 0xF6
CLEAR_ACK   = 0xF7
BYE_DONE    = 0xF8
RESET_REPORT = 0xF9
CMD_QUEUE_ACK = 0xFE
PAUSE_AFTER_SEQ32 = 0xFF
RECOVER_REGULATORS = 0x45

# TLV tag constants; must match firmware
TAG_LED_TOTAL     = 0x10
TAG_LED_REMAIN    = 0x11
TAG_PRINT_P       = 0x12
TAG_REFUEL_P      = 0x13
TAG_TAR_PRINT_P   = 0x14
TAG_TAR_REFUEL_P  = 0x15
TAG_X_POS         = 0x20
TAG_Y_POS         = 0x21
TAG_Z_POS         = 0x22
TAG_P_POS         = 0x23
TAG_R_POS         = 0x24
TAG_TAR_X_POS      = 0x25
TAG_TAR_Y_POS      = 0x26
TAG_TAR_Z_POS      = 0x27
TAG_TAR_P_POS      = 0x28
TAG_TAR_R_POS      = 0x29
TAG_DROP_TOTAL    = 0x30
TAG_DROP_REMAIN   = 0x31
TAG_PRINT_PW     = 0x32
TAG_REFUEL_PW    = 0x33
TAG_DISP_FREQ     = 0x34
TAG_ACTIVE_P      = 0x40
TAG_ACTIVE_R      = 0x41
TAG_CMD_DEPTH     = 0x50
TAG_LAST_CMD      = 0x51
TAG_CURR_CMD     = 0x52
TAG_LAST_ACCEPTED_CMD = 0x53
TAG_LAST_RETIRED_CMD = 0x54
TAG_PAUSE_AFTER_CMD = 0x55
TAG_PAUSE_WATERMARK_REACHED = 0x56
TAG_TRANSPORT_PAUSED = 0x57
TAG_REGULATOR_MOTION = 0x58
TAG_DISPENSE_RESULT = 0x59
TAG_FLASH_NUM	   = 0x60
TAG_FLASH_WIDTH   = 0x61
TAG_FLASH_DELAY   = 0x62
TAG_FLASH_DROPS   = 0x63
TAG_EXT_COUNTER   = 0x64
TAG_X_MAX_HZ      = 0x70
TAG_Y_MAX_HZ      = 0x71
TAG_Z_MAX_HZ      = 0x72
TAG_X_ACCEL       = 0x73
TAG_Y_ACCEL       = 0x74
TAG_Z_ACCEL       = 0x75
TAG_GRIP_PULSE    = 0x80
TAG_GRIP_REFRESH  = 0x81
TAG_ORCH_STACK_HWM = 0x90
TAG_ORCH_STACK_PHASE = 0x91
TAG_ORCH_STACK_CMD = 0x92

TAG_RESET_SEQ32             = 0x10
TAG_RESET_CAUSE             = 0x11
TAG_RESET_FLAGS             = 0x12
TAG_RESET_LAST_FAULT        = 0x13
TAG_RESET_LAST_TASK         = 0x14
TAG_RESET_BOOT_COUNT        = 0x15
TAG_RESET_FAULT_COUNT       = 0x16
TAG_RESET_WATCHDOG_COUNT    = 0x17
TAG_RESET_WATCHDOG_STICKY_CT = 0x18
TAG_RESET_WATCHDOG_RAW_SR   = 0x19
TAG_RESET_UPTIME_MS         = 0x1A
TAG_RESET_BOOT_STAGE        = 0x1B
TAG_RESET_RECOVERY_BOOT     = 0x1C
TAG_RESET_FAULT_STAGE       = 0x1D
TAG_RESET_WATCHDOG_LATE_TASK = 0x1E
TAG_RESET_ACTIVE_COMMAND    = 0x1F
TAG_RESET_RCC_FLAGS         = 0x20
TAG_RESET_TASK_NAME4        = 0x21
TAG_RESET_REG_CONTEXT       = 0x22
TAG_RESET_FAULT_CONTEXT     = 0x23
TAG_RESET_XY_MOTION_CONTEXT = 0x24

ACK_TLV_SEQ32 = 0x10
ACK_TLV_RESULT = 0x11
ACK_TLV_EXPECTED_SEQ32 = 0x12
ACK_TLV_CAPABILITIES = 0x13

ACK_RESULT_ACCEPTED = 1
ACK_RESULT_DUPLICATE = 2
ACK_RESULT_GAP = 3
ACK_RESULT_BUSY = 4
ACK_RESULT_WATERMARK_SET = 5
ACK_RESULT_WATERMARK_REJECTED = 6

ACK_RESULT_NAMES = {
    ACK_RESULT_ACCEPTED: "accepted",
    ACK_RESULT_DUPLICATE: "duplicate",
    ACK_RESULT_GAP: "gap",
    ACK_RESULT_BUSY: "busy",
    ACK_RESULT_WATERMARK_SET: "watermark_set",
    ACK_RESULT_WATERMARK_REJECTED: "watermark_rejected",
}

TRANSPORT_CAP_QUEUE_ACK = 1 << 0
TRANSPORT_CAP_STATUS_FRONTIERS = 1 << 1
TRANSPORT_CAP_PAUSE_AFTER_SEQ32 = 1 << 2
TRANSPORT_CAP_SESSION_SEQ_PERSIST = 1 << 3
TRANSPORT_CAP_REGULATOR_MOTION = 1 << 4
TRANSPORT_CAP_DISPENSE_RESULT = 1 << 5
REGULATOR_HELLO_V1 = 0x52454701
REGULATOR_STATUS_V1 = struct.Struct("<7B6I")
REQUIRED_TRANSPORT_CAPS = (
    TRANSPORT_CAP_QUEUE_ACK
    | TRANSPORT_CAP_STATUS_FRONTIERS
    | TRANSPORT_CAP_PAUSE_AFTER_SEQ32
    | TRANSPORT_CAP_SESSION_SEQ_PERSIST
)

# Map tags → (field name, length_in_bytes, signed?)
TAG_MAP = {
    TAG_LED_TOTAL:    ("led_total",    2, False),
    TAG_LED_REMAIN:   ("led_remain",   2, False),
    TAG_PRINT_P:      ("Pressure_P",2, False),
    TAG_REFUEL_P:     ("Pressure_R",2,False),
    TAG_TAR_PRINT_P:  ("Tar_print",2, False),
    TAG_TAR_REFUEL_P: ("Tar_refuel",2, False),
    TAG_X_POS:        ("X",        4, True),
    TAG_Y_POS:        ("Y",        4, True),
    TAG_Z_POS:        ("Z",        4, True),
    TAG_P_POS:        ("P",        4, True),
    TAG_R_POS:        ("R",        4, True),
    TAG_TAR_X_POS:    ("Tar_X", 4, True),
    TAG_TAR_Y_POS:    ("Tar_Y", 4, True),
    TAG_TAR_Z_POS:    ("Tar_Z", 4, True),
    TAG_TAR_P_POS:    ("Tar_P", 4, True),
    TAG_TAR_R_POS:    ("Tar_R", 4, True),
    TAG_DROP_TOTAL:   ("drop_total",   4, False),
    TAG_DROP_REMAIN:  ("drop_remain",  4, False),
    TAG_PRINT_PW:     ("Print_width",  2, False),
    TAG_REFUEL_PW:    ("Refuel_width", 2, False),
    TAG_DISP_FREQ:    ("Disp_freq",    2, False),
    TAG_ACTIVE_P:     ("print_active", 2, False),
    TAG_ACTIVE_R:     ("refuel_active",2, False),

    TAG_FLASH_NUM:    ("Flashes", 4, False),
    TAG_FLASH_WIDTH:  ("Flash_width", 4, False),
    TAG_FLASH_DELAY:  ("Flash_delay", 4, False),
    TAG_FLASH_DROPS:  ("Flash_droplets", 2, False),
    TAG_EXT_COUNTER:  ("Ext_counter", 4, False),

    TAG_GRIP_PULSE:    ("Grip_pulse", 4, False),
    TAG_GRIP_REFRESH:  ("Grip_refresh", 4, False),

    TAG_ORCH_STACK_HWM: ("Orch_stack_hwm_words", 2, False),
    TAG_ORCH_STACK_PHASE: ("Orch_stack_phase", 1, False),
    TAG_ORCH_STACK_CMD: ("Orch_stack_cmd", 4, False),

    TAG_X_MAX_HZ:     ("X_max_hz", 4, False),
    TAG_Y_MAX_HZ:     ("Y_max_hz", 4, False),
    TAG_Z_MAX_HZ:     ("Z_max_hz", 4, False),
    TAG_X_ACCEL:      ("X_accel", 4, False),
    TAG_Y_ACCEL:      ("Y_accel", 4, False),
    TAG_Z_ACCEL:      ("Z_accel", 4, False),

    TAG_CMD_DEPTH:    ("cmd_depth",  4, False),
    TAG_LAST_CMD:     ("Last_completed", 4, False),
    TAG_CURR_CMD:     ("Current_command", 4, False),
    TAG_LAST_ACCEPTED_CMD: ("Last_accepted", 4, False),
    TAG_LAST_RETIRED_CMD: ("Last_retired", 4, False),
    TAG_PAUSE_AFTER_CMD: ("Pause_after_seq32", 4, False),
    TAG_PAUSE_WATERMARK_REACHED: ("Pause_watermark_reached", 1, False),
    TAG_TRANSPORT_PAUSED: ("Transport_paused", 1, False),
}

CMD_MAP = {
    'RELATIVE_X': 0x02,
    'RELATIVE_Y': 0x03,
    'RELATIVE_Z': 0x04,
    'HOME_X': 0x05,
    'HOME_Y': 0x06,
    'HOME_Z': 0x07,
    'ENABLE_MOTORS': 0x08,
    'DISABLE_MOTORS': 0x09,
    'ABSOLUTE_X': 0x0A,
    'ABSOLUTE_Y': 0x0B,
    'ABSOLUTE_Z': 0x0C,
    'RELATIVE_XY': 0x0D,
    'ABSOLUTE_XY': 0x0E,

    'OPEN_GRIPPER': 0x10,
    'CLOSE_GRIPPER': 0x11,
    'GRIPPER_OFF': 0x12,

    'DISPENSE': 0x22,
    'DISPENSE_PRINT': 0x23,
    'DISPENSE_REFUEL': 0x24,

    'LED_ON': 0x30,
    'LED_OFF': 0x31,

    'SET_AXIS_MAXSPEED': 0x40,
    'SET_AXIS_ACCEL': 0x41,
    'SET_AXIS_PROFILE': 0x42,

    'HOME_XY' : 0x43,
	'HOME_PR_BOTH' : 0x44,

    'WAIT': 0x50,
    'CHANGE_ACCEL': 0x51,

    'ENABLE_PRINT_PROFILE': 0x60,
    'DISABLE_PRINT_PROFILE': 0x61,

    'SET_GRIPPER_PARAMS': 0x62,
    'REFUEL_VACUUM_ENTER': 0x65,
    'REFUEL_VACUUM_SET_TARGET': 0x66,
    'REFUEL_VACUUM_EXIT': 0x67,
    'SET_REG_RECOVERY_PROFILE': 0x68,
    'SET_REG_SLEW_PROFILE': 0x69,
    'SET_REG_READY_PROFILE': 0x6A,
    'RESTORE_REG_PROFILE': 0x6B,
    'QUERY_REG_PROFILE': 0x6C,

    'START_READ_CAMERA': 0xC0,
    'STOP_READ_CAMERA': 0xC1,
    'SET_WIDTH_F' : 0xC2,
    'SET_DELAY_F': 0xC3,
    'SET_IMAGE_DROPLETS': 0xC4,

    'SET_WIDTH_P': 0XD0,
    'SET_WIDTH_R': 0xD1,
    
    'ABSOLUTE_PRESSURE_P': 0xE0,
    'ABSOLUTE_PRESSURE_R': 0xE1,
    'HOME_PRINT': 0xE2,
    'HOME_REFUEL': 0xE3,
    'REGULATE_PRESSURE_P': 0xE8,
    'DEREGULATE_PRESSURE_P': 0xE9,
    'REGULATE_PRESSURE_R': 0xEA,
    'DEREGULATE_PRESSURE_R': 0xEB,
    'RELATIVE_PRESSURE_P': 0xEC,
    'RELATIVE_PRESSURE_R': 0xED,
    'RESET_P': 0xEE,
    'RESET_R': 0xEF,

    'PAUSE': 0xF0,
    'RESUME': 0xF1,
    'CLEAR_QUEUE': 0xF2,
    'HELLO'       : 0xF3,
    'HELLO_ACK'   : 0xF4,
    'GOODBYE'     : 0xF5,
    'BYE_ACK'     : 0xF6,
    'CLEAR_ACK'   : 0xF7,
    'BYE_DONE'    : 0xF8,
    'RESET_REPORT': 0xF9,
    'QUEUE_ACK'   : 0xFE,
    'PAUSE_AFTER_SEQ32': 0xFF,
}

CMD_NAME_BY_CODE = {value: key.lower() for key, value in CMD_MAP.items()}

ABSOLUTE_X_MIN = -500
ABSOLUTE_X_MAX = 80000
ABSOLUTE_Y_MIN = 0
ABSOLUTE_Y_MAX = 60000

REGULATOR_PROFILE_CHANNELS = {
    "print": 0,
    "p": 0,
    0: 0,
    "refuel": 1,
    "r": 1,
    1: 1,
}

REGULATOR_PROFILE_RESTORE_SOURCES = {
    "baseline": 0,
    "defaults": 1,
}

REGULATOR_PROFILE_RECOVERY_BOUNDS = {
    "active_ticks": (0, 20),
    "base_boost_hz": (0, 6000),
    "pulse_coeff_hz_per_us": (0, 4),
    "pressure_coeff_hz_per_raw": (0, 4),
    "max_boost_hz": (0, 12000),
    "recovery_floor_hz": (0, 5000),
    "recovery_exit_error_raw": (1, 30),
    "max_extend_ticks": (0, 10),
}

REGULATOR_PROFILE_RECOVERY_BOOL_FIELDS = (
    "allow_extend_while_undershoot",
    "boost_only_when_undershoot",
    "linear_decay",
)

REGULATOR_PROFILE_SLEW_BOUNDS = {
    "max_hz_delta_up_per_loop": (1, 2500),
    "max_hz_delta_down_per_loop": (1, 2500),
    "recovery_bypass_slew_ticks": (0, 5),
}

REGULATOR_PROFILE_READY_BOUNDS = {
    "ready_tol_raw": (1, 25),
    "consecutive_samples": (1, 5),
}


def _pack_regulator_profile_u16_pair(low, high):
    return (int(high) << 16) | int(low)


def _normalize_regulator_profile_channel(channel):
    if isinstance(channel, bool):
        raise ValueError(f"invalid regulator channel: {channel}")
    if isinstance(channel, str):
        channel = channel.strip().lower()
    if channel not in REGULATOR_PROFILE_CHANNELS:
        raise ValueError(f"invalid regulator channel: {channel}")
    return REGULATOR_PROFILE_CHANNELS[channel]


def _normalize_regulator_profile_restore_source(source):
    if isinstance(source, str):
        source = source.strip().lower()
    if source not in REGULATOR_PROFILE_RESTORE_SOURCES:
        raise ValueError(f"invalid regulator restore source: {source}")
    return REGULATOR_PROFILE_RESTORE_SOURCES[source]


def _normalize_regulator_profile_restore_mask(channels):
    if isinstance(channels, str):
        normalized = channels.strip().lower()
        if normalized == "both":
            return 0x3
        channels = [normalized]
    elif isinstance(channels, int) and not isinstance(channels, bool):
        if channels in (0x1, 0x2, 0x3):
            return channels
        raise ValueError(f"invalid regulator restore channel mask: {channels}")
    else:
        try:
            channels = list(channels)
        except TypeError as exc:
            raise ValueError(f"invalid regulator restore channels: {channels}") from exc

    mask = 0
    for channel in channels:
        code = _normalize_regulator_profile_channel(channel)
        mask |= 0x1 if code == 0 else 0x2
    if mask == 0:
        raise ValueError("regulator restore channels cannot be empty")
    return mask


def _require_regulator_profile_int(config, field, min_value, max_value):
    if field not in config:
        raise ValueError(f"missing regulator profile field: {field}")
    value = config[field]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"regulator profile field {field} must be an integer")
    if value < min_value or value > max_value:
        raise ValueError(
            f"regulator profile field {field} out of range: {value} not in ({min_value},{max_value})"
        )
    return value


def _require_regulator_profile_bool(config, field):
    if field not in config:
        raise ValueError(f"missing regulator profile field: {field}")
    value = config[field]
    if not isinstance(value, bool):
        raise ValueError(f"regulator profile field {field} must be a boolean")
    return value


def _validate_regulator_profile_config(config, bounds, bool_fields=()):
    if not isinstance(config, dict):
        raise ValueError("regulator profile config must be a dictionary")
    validated = {}
    for field, (min_value, max_value) in bounds.items():
        validated[field] = _require_regulator_profile_int(
            config,
            field,
            min_value,
            max_value,
        )
    for field in bool_fields:
        validated[field] = _require_regulator_profile_bool(config, field)
    return validated

CRASHLOG_FLAG_VALID = 0x00000001
CRASHLOG_FLAG_PENDING = 0x00000002
CRASHLOG_FLAG_WDT_ARM_STICKY = 0x00000004

HOST_CONNECTION_PHASE_INITIAL = "initial"
HOST_CONNECTION_PHASE_ESTABLISHED = "established"
HOST_RESET_CLASSIFICATION_BENIGN_STARTUP = "benign_startup_recovery"
HOST_RESET_CLASSIFICATION_ACTIONABLE = "actionable"

RESET_CAUSE_NAMES = {
    0: "unknown",
    1: "power",
    2: "pin_reset",
    3: "software",
    4: "iwdg",
    5: "wwdg",
    6: "low_power",
}

RESET_CAUSE_SUMMARIES = {
    "power": "Board restarted after power/brownout reset.",
    "pin_reset": "Board restarted after external reset pin event.",
    "software": "Board restarted after software reset.",
    "low_power": "Board restarted after low-power reset.",
}

RESET_RCC_FLAG_NAMES = {
    0x80000000: "low_power",
    0x40000000: "wwdg",
    0x20000000: "iwdg",
    0x10000000: "software",
    0x08000000: "por",
    0x04000000: "pin_reset",
    0x02000000: "bor",
}

RESET_RCC_CAUSE_MASK = sum(RESET_RCC_FLAG_NAMES)
BENIGN_STARTUP_RCC_FLAGS = 0x10000000 | 0x04000000
BENIGN_STARTUP_CRASH_FLAGS = CRASHLOG_FLAG_VALID | CRASHLOG_FLAG_WDT_ARM_STICKY


def classify_reset_report_for_host(report, *, connection_phase):
    """Classify reset reports conservatively using host connection context."""
    if connection_phase != HOST_CONNECTION_PHASE_INITIAL or not isinstance(report, dict):
        return HOST_RESET_CLASSIFICATION_ACTIONABLE

    required_fields = {
        "reset_cause",
        "reset_cause_name",
        "flags",
        "reset_flags_raw",
        "pending",
        "sticky",
        "recovery_boot",
        "last_fault",
        "last_fault_name",
        "fault_context",
        "xy_motion_context",
        "active_command",
    }
    if not required_fields.issubset(report):
        return HOST_RESET_CLASSIFICATION_ACTIONABLE

    flags = report.get("flags")
    reset_flags_raw = report.get("reset_flags_raw")
    reset_cause = report.get("reset_cause")
    last_fault = report.get("last_fault")
    active_command = report.get("active_command")
    integer_fields = (flags, reset_flags_raw, reset_cause, last_fault, active_command)
    if any(type(value) is not int for value in integer_fields):
        return HOST_RESET_CLASSIFICATION_ACTIONABLE

    benign = (
        reset_cause == 3
        and report.get("reset_cause_name") == "software"
        and flags == BENIGN_STARTUP_CRASH_FLAGS
        and (reset_flags_raw & RESET_RCC_CAUSE_MASK) == BENIGN_STARTUP_RCC_FLAGS
        and report.get("pending") is False
        and report.get("sticky") is True
        and report.get("recovery_boot") is True
        and last_fault == 0
        and report.get("last_fault_name") == "none"
        and report.get("fault_context") is None
        and report.get("xy_motion_context") is None
        and active_command == 0
    )
    if benign:
        return HOST_RESET_CLASSIFICATION_BENIGN_STARTUP
    return HOST_RESET_CLASSIFICATION_ACTIONABLE


CRASH_FAULT_NAMES = {
    0: "none",
    1: "hardfault",
    2: "memmanage",
    3: "busfault",
    4: "usagefault",
    5: "nmi",
    6: "stack_overflow",
    7: "assert",
    8: "error_handler",
    9: "wdt",
}

CRASH_TASK_NAMES = {
    0: "none",
    1: "boot",
    2: "orchestrator",
    3: "status",
    4: "pressure",
    5: "print_regulator",
    6: "refuel_regulator",
    7: "home_x",
    8: "home_y",
    9: "home_z",
    10: "home_print_regulator",
    11: "home_refuel_regulator",
    12: "printer",
    13: "gripper",
    14: "led",
    15: "led_fade",
    16: "log_stats",
    17: "heartbeat",
    18: "watchdog",
    19: "idle",
    20: "timer",
}

CRASH_BOOT_STAGE_NAMES = {
    0: "reset",
    1: "hal_init",
    2: "crashlog_ready",
    3: "orchestrator_ready",
    4: "logger_ready",
    5: "comm_init",
    6: "comm_rx_armed",
    7: "comm_rx_rearmed",
    8: "comm_ready",
    9: "watchdog_task_ready",
    10: "hello_rx",
    11: "hello_ack",
}

REGULATOR_TELEMETRY_FLAGS = {
    0x0001: ("active", "active"),
    0x0002: ("homing", "homing"),
    0x0004: ("resetting", "resetting"),
    0x0008: ("motion_hold", "motion_hold"),
    0x0010: ("quiet", "quiet"),
    0x0020: ("stepping", "stepping"),
    0x0040: ("inactive_hold", "inactive_hold"),
    0x0080: ("motion_hold_wdg", "motion_hold_wdg"),
    0x0100: ("recovery_hold", "recovery_hold"),
}

REGULATOR_TELEMETRY_EVENTS = {
    0: "none",
    1: "start",
    2: "pause",
    3: "motion_hold_enter",
    4: "motion_hold_exit",
    5: "home_begin",
    6: "home_end_ok",
    7: "home_end_fail",
    8: "reset_begin",
    9: "reset_end_ok",
    10: "reset_end_fail",
    11: "quiet_begin",
    12: "quiet_end",
    13: "inner_limit",
    14: "step_limit",
    15: "safety_home",
}

REGULATOR_TELEMETRY_AGE_UNKNOWN = 0xFFFFFFFF
REGULATOR_RESET_CONTEXT_WIRE_SIZE = 30
FAULT_CONTEXT_V1_VERSION = 1
FAULT_CONTEXT_V1_WIRE_SIZE = 112
FAULT_CONTEXT_VERSION = 2
FAULT_CONTEXT_WIRE_SIZE = 132
XY_MOTION_CONTEXT_VERSION = 1
XY_MOTION_CONTEXT_WIRE_SIZE = 60

XY_MOTION_REASON_NAMES = {
    0: "none",
    1: "start_rejected",
    2: "x_limit",
    3: "y_limit",
    4: "planner_fault",
    5: "endpoint_mismatch",
    6: "resume_terminal_mismatch",
    7: "z_limit",
}

XY_MOTION_START_STATUS_NAMES = {
    0: "started",
    1: "immediate",
    2: "disabled",
    3: "busy",
    4: "invalid_plan",
    5: "position_out_of_range",
    6: "limit_asserted",
    7: "hardware_mismatch",
    8: "unsupported_mixed_axis",
}

XY_MOTION_EXECUTOR_STATE_NAMES = {
    0: "idle",
    1: "armed",
    2: "running",
    3: "paused",
    4: "completed",
    5: "canceled",
    6: "limit_aborted",
    7: "faulted",
}

XY_MOTION_TERMINAL_REASON_NAMES = {
    0: "none",
    1: "completed",
    2: "canceled",
    3: "x_limit",
    4: "y_limit",
    5: "planner_fault",
    6: "z_limit",
}

DIRECT_GANTRY_COMMAND_NAMES = {
    0x02: ("RELATIVE_X", "X"),
    0x03: ("RELATIVE_Y", "Y"),
    0x04: ("RELATIVE_Z", "Z"),
    0x0A: ("ABSOLUTE_X", "X"),
    0x0B: ("ABSOLUTE_Y", "Y"),
    0x0C: ("ABSOLUTE_Z", "Z"),
}

DISPENSE_COMMAND_TYPES = frozenset({"DISPENSE", "DISPENSE_PRINT", "DISPENSE_REFUEL"})
FULL_HOME_STEPS = ("HOME_Z", "HOME_XY", "HOME_PR_BOTH")
RACK_STEPS = frozenset({"ABSOLUTE_X", "ABSOLUTE_Y", "ABSOLUTE_XY", "ABSOLUTE_Z",
                       "OPEN_GRIPPER", "CLOSE_GRIPPER"})
RACK_CONFLICTS = RACK_STEPS | DISPENSE_COMMAND_TYPES | {
    "HOME_X", "HOME_Y", "HOME_Z", "HOME_XY", "RELATIVE_X", "RELATIVE_Y",
    "RELATIVE_Z", "RELATIVE_XY", "GRIPPER_OFF",
}


class _Water96Array:
    """The one calibrated pass between imager shutdown and return to slot 1."""

    def __init__(self, board, plan):
        self.board = board
        self.session = board._regulator_session
        self.rate = board._get_dispense_rate_hz()
        self.capture = getattr(board, "_dispense_capture", None)
        self.plan = plan
        self.stock, = plan.stocks
        self.experiment = board.model.experiment_model
        self.targets = {w.well_id: w.dispenses[0].target_dispenses for w in plan.wells}
        self.issued = set()
        self.setup = set()
        self.moving = False
        self.control = self.pause_ns = self.held_ns = None
        if (not self.capture or self.capture.error or not board.supports_dispense_results
                or self.experiment.get_execution_plan_snapshot() is not plan or plan.state.value != "active"
                or not self.stock.calibration_record_key or self.stock.factor_name != "Water"
                or self.stock.printing_mode != "droplet" or not self.stock.printer_head_id
                or len(plan.wells) != 96 or set(self.targets) != {
                    f"{row}{col}" for row in "ABCDEFGHIJKLMNOP" for col in range(1, 7)}
                or any(len(w.dispenses) != 1 or w.dispenses[0].stock_id != self.stock.stock_id
                       or not 1 <= self.targets[w.well_id] <= MAX_ARRAY_PAIRS for w in plan.wells)):
            raise ValueError("Missing Water96 array binding or recorder")

    def current(self):
        board = self.board
        head = board.model.rack_model.get_gripper_printer_head()
        return (board._regulator_session == self.session and board.model.experiment_model is self.experiment
                and board._dispense_capture is self.capture and not self.capture.error
                and head and head.printer_head_id == self.stock.printer_head_id
                and head.get_stock_id() == self.stock.stock_id)

    def before_start(self):
        return (self.current() and self.experiment.get_execution_plan_snapshot() is self.plan
                and self.setup == {"REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R"}
                and not self.issued and not self.moving and not self.control and not self.pause_ns
                and not self.held_ns)

    def admit(self, kind, p1, p2, p3, kwargs):
        if not self.current():
            return False
        if kind == "DISPENSE":
            args = kwargs or {}
            well = args.get("well_id")
            if (not self.moving or "ENABLE_PRINT_PROFILE" not in self.setup or "DISABLE_PRINT_PROFILE" in self.setup
                    or not args.get("execution_intent_id") or args.get("stock_id") != self.stock.stock_id
                    or well in self.issued or self.targets.get(well) != p1 or args.get("target_droplets") != p1
                    or p2 != self.rate or p3 != self.session):
                return False
            self.issued.add(well)
            return True
        if kind in ("ABSOLUTE_XY", "ABSOLUTE_Z", "ABSOLUTE_X", "ABSOLUTE_Y"):
            return (self.moving and "CLOSE_GRIPPER" in self.setup and "DEREGULATE_PRESSURE_P" not in self.setup
                    and "DEREGULATE_PRESSURE_R" not in self.setup)
        # The standard array route uses the deferred-refresh profile and
        # a single 200 ms departure wait. Never open the gripper on the plate.
        if (kind in self.setup or p2 or p3
                or p1 != {"ENABLE_PRINT_PROFILE": 1, "WAIT": 200}.get(kind, 0)):
            return False
        if kind in ("REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R"):
            allowed = not self.issued
        elif kind == "CLOSE_GRIPPER":
            allowed = {"REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R"} <= self.setup
        elif kind == "ENABLE_PRINT_PROFILE":
            allowed = "CLOSE_GRIPPER" in self.setup
        elif kind == "WAIT":
            allowed = self.moving and "ENABLE_PRINT_PROFILE" in self.setup and not self.issued
        elif kind == "DISABLE_PRINT_PROFILE":
            allowed = self.issued == self.targets.keys()
        elif kind in ("DEREGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_R"):
            allowed = "DISABLE_PRINT_PROFILE" in self.setup
        else:
            return False
        if allowed:
            self.setup.add(kind)
        return allowed

    def bound(self, cmd):
        # At dispatch the controller has durably attached the sequence to the
        # single live intent. Recheck it even for a retransmission.
        bundle = self.experiment.get_authoritative_execution_bundle()
        if not bundle or not bundle.resume or len(bundle.resume.intents) != 1 or bundle.resume.reviews:
            return False
        intent, = bundle.resume.intents
        binding = intent.dispense
        return (bundle.plan == self.plan and binding and not binding.result
                and binding.session == self.session == cmd.param3 and cmd.param2 == self.rate
                and binding.printer_head_id == self.stock.printer_head_id
                and binding.calibration_record_key == self.stock.calibration_record_key
                and binding.effective_volume_nL == self.stock.effective_volume_nL
                and intent.command_seq32 == cmd.command_number and intent.baseline_added == 0
                and intent.intent_id == cmd.kwargs.get("execution_intent_id")
                and intent.stock_id == cmd.kwargs.get("stock_id") == self.stock.stock_id
                and intent.well_id == cmd.kwargs.get("well_id") and intent.well_id in self.issued
                and intent.commanded_droplets == self.targets[intent.well_id] == cmd.param1)


class _PickupGuard:
    """Restrict one attended window to the selected Water96 sequence."""

    shutdown = {
        "STOP_READ_CAMERA": "START_READ_CAMERA",
        "DISABLE_PRINT_PROFILE": "ENABLE_PRINT_PROFILE",
        "DEREGULATE_PRESSURE_P": "REGULATE_PRESSURE_P",
        "DEREGULATE_PRESSURE_R": "REGULATE_PRESSURE_R",
    }

    def __init__(self, must_stop, calibration=False, printing=False):
        if printing and not calibration:
            raise ValueError("Water96 printing requires calibration")
        self.must_stop = must_stop
        self.remaining = deque(("enable", "home", "load"))
        if calibration:
            self.remaining.extend(("camera", "calibration"))
        if printing:
            self.remaining.append("array")
        self.remaining.extend(("unload", "park") if calibration else ("unload",))
        self.array = None
        self.calibration = dict(triggers=0, droplets=0, finished=False) if calibration else None
        self.capture = None
        self.imager_move = False
        self.active = self.route = None
        self.frames = {}
        self.writes = {}
        self.diagnostic_frame = None
        self.settled = []
        self.failure = None
        self.recovery = None
        self.recovery_trusted = None
        self.recovery_park = None
        self._failure_lock = threading.Lock()
        self.calibration_stopped = False
        self.cleanup_frontier = None
        self.cleanup_reports = {}
        self.camera_stopped = None
        self.apply_attempted = self.start_attempted = self.starting = self.preprint_failure = False
        self.start_refusal = None
        self.sweep_point = self.sweep_rejection = None
        self.sweep_captures = set()

    def verify_sweep_rejection(self, manager, proof):
        """Require the same rejected pressures in the sweep, model and UI."""
        run = proof.get("run_id") if isinstance(proof, dict) else None
        if (not isinstance(run, str) or not run.strip() or manager._run_id not in (None, run)
                or not self.sweep_captures or set(proof) != {"run_id", "invalid"}
                or not isinstance(proof["invalid"], list)):
            raise RuntimeError("Missing current sweep rejection")
        rows = [row for row in manager.get_characterization_summary_rows()
                if row.get("run_id") == run and row.get("phase") == "sweep"]
        if (len(rows) != len(self.sweep_captures) or len(rows) != len(proof["invalid"])
                or any(row.get("synthetic") or row.get("printing_mode") != "droplet"
                       or row.get("row_state") == "in_progress" or row.get("valid") is not False
                       for row in rows)):
            raise RuntimeError("Incomplete or mixed sweep results")
        previous = 0
        for item in proof["invalid"]:
            if not isinstance(item, dict) or set(item) != {"pressure_psi", "invalid_reason"}:
                raise RuntimeError("Malformed sweep rejection")
            pressure, reason = item["pressure_psi"], item["invalid_reason"]
            if (type(pressure) not in (float, int) or not math.isfinite(pressure) or pressure <= previous
                    or not isinstance(reason, str) or not reason.strip()
                    or (run, pressure) not in self.sweep_captures
                    or not any(type(row.get("pressure_psi")) in (float, int)
                               and row["pressure_psi"] == pressure and row.get("invalid_reason") == reason
                               for row in rows)):
                raise RuntimeError("Unverified sweep rejection")
            previous = pressure

    def observe_cleanup(self, data, reader, frontier, now_ns):
        """Pair the depth and position reports only at the same idle retirement."""
        if self.recovery == "available":
            return
        if self.recovery != "cleanup" and (data.get("print_active") or data.get("refuel_active")):
            return self.refuse("regulation resumed during recovery")
        reports = self.cleanup_reports
        if self.cleanup_frontier != frontier:
            reports.clear()
            self.cleanup_frontier = frontier
        received = data.get("__host_rx_monotonic_ns")
        if (not isinstance(reader, SerialReader) or data.get("__host_rx_generation") != reader.generation
                or type(received) is not int or not self.failed_at_ns < received <= now_ns
                or received < max(reports.values(), default=0)
                or data.get("Transport_paused") != 0 or data.get("Pause_watermark_reached") != 0
                or data.get("Pause_after_seq32") != 0
                or any(type(data.get(k)) is not int or data[k] != frontier for k in
                       ("Current_command", "Last_completed", "Last_retired", "Last_accepted"))):
            reports.clear()
        elif "cmd_depth" in data:
            if regulator_queue_empty(data) and "print_active" not in data and "refuel_active" not in data:
                reports["depth"] = received
            else:
                reports.clear()
        elif (all(type(data.get(k)) is int for k in "XYZ")
              and data.get("print_active") == data.get("refuel_active") == 0):
            reports["off"] = received
        else:
            reports.clear()

    def trigger_failed(self, capture, edge_timed_out, camera_identity):
        # Trigger-low was attempted. Only an edge timeout reached the wait
        # after successful deassertion, before failure delivery to Qt.
        with self._failure_lock:
            eligible = (edge_timed_out and not self.failure and not self.apply_attempted and self.active == "calibration"
                        and self.recovery_trusted and self.calibration["triggers"] > 0
                        and capture == self.capture and self.settled == ["load"]
                        and tuple(self.remaining) == ("array", "unload", "park")
                        and all(self.writes.get(op, 0) == self.writes.get(close, 0) + 1
                                for close, op in self.shutdown.items()))
            # Only an observed timeout on the current backend can match the
            # historical timeout receipt used for closed-session inspection.
            self.failure = self.failure or (
                "Water96 pickup stopped: unacknowledged imager trigger" if edge_timed_out else
                "Water96 pickup stopped: GPIO or capture fault with unacknowledged imager trigger")
            self.failed_at_ns = time.monotonic_ns()
            if eligible:
                self.camera_identity = camera_identity
                # The worker clears its latch before it delivers Qt signals.
                self.trigger_worker = threading.current_thread()
            self.recovery = "available" if eligible else None

    def refuse(self, reason):
        with self._failure_lock:
            self.failure = self.failure or f"Water96 pickup stopped: {reason}"
            self.recovery = None
        return False

    def live(self):
        if self.failure:
            if self.recovery in (None, "available"):
                return False
            if not self.recovery_trusted():
                return self.refuse("recovery session changed")
        return not self.must_stop() or self.refuse("session closed")

    def click(self, action, click):
        if (not self.live() or self.active or not self.remaining or self.remaining[0] != action
                or action in ("calibration", "array")
                or (action in ("unload", "camera") and self.settled != ["load"])
                or (action == "park" and self.settled != ["load", "unload"])):
            raise ValueError(self.failure or f"Unexpected pickup action: {action}")
        self.active = self.remaining.popleft()
        self.frames.clear()
        self.route = None
        try:
            click()
        finally:
            self.active = None

    def balanced(self, opening, closing):
        return self.writes.get(opening, 0) == self.writes.get(closing, 0)

    def admit(self, kind, rack, home_batch, p1, p2, p3, kwargs=None, manual=False):
        if kind == "DISABLE_MOTORS":
            return True
        if not self.live():
            return False
        if self.active == "cleanup":
            return (self.calibration_stopped and kind in self.shutdown and not (p1 or p2 or p3)
                    and not self.balanced(self.shutdown[kind], kind)
                    and all(cmd.command_type != kind for cmd in self.frames.values()))
        if self.active == "enable":
            return kind == "ENABLE_MOTORS" and not self.frames
        if self.active == "home":
            return (home_batch is not None and len(self.frames) < len(FULL_HOME_STEPS)
                    and kind == FULL_HOME_STEPS[len(self.frames)])
        if self.active in ("camera", "park"):
            if self.recovery and self.recovery_park != "routing":
                return False
            return kind in ("ABSOLUTE_XY", "ABSOLUTE_Z", "ABSOLUTE_X", "ABSOLUTE_Y")
        if self.active == "array":
            # A consumed click can still be waiting for the reader. Only
            # admit the initial close on the controller's Start stack.
            if kind == "CLOSE_GRIPPER" and not self.starting:
                return False
            if not self.start_attempted and kind not in ("REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R"):
                return False
            return not manual and self.array.admit(kind, p1, p2, p3, kwargs)
        if self.active == "calibration":
            if self.imager_move:
                return kind in ("RELATIVE_X", "RELATIVE_Y", "RELATIVE_Z", "ABSOLUTE_XY", "ABSOLUTE_Z")
            if p2 or p3:
                return False
            if kind in ("ABSOLUTE_PRESSURE_P", "ABSOLUTE_PRESSURE_R"):
                # Use the pressure controls' 0–5 psi range in ADC counts.
                return 1638 <= p1 <= 6007
            if kind in ("SET_WIDTH_P", "SET_WIDTH_R"):
                return 100 <= p1 <= 10000
            if kind == "SET_WIDTH_F":
                return 100 <= p1 <= 5000
            if kind == "SET_DELAY_F":
                return p1 >= 100
            if kind == "SET_IMAGE_DROPLETS":
                return p1 in (0, 1)
            if kind == "WAIT":
                return p1 == 3000
            return not p1 and kind in (
                "START_READ_CAMERA", "STOP_READ_CAMERA", "ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE",
                "REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R", "DEREGULATE_PRESSURE_P",
                "DEREGULATE_PRESSURE_R", "CLOSE_GRIPPER",
            )
        if (self.active in ("load", "unload") and kind in RACK_STEPS and rack
                and not rack.homing and not rack.review and not rack.sequence and rack.slot == 0
                and rack.returning == (self.active == "unload") and self.route in (None, rack)):
            self.route = rack
            return True
        return False

    def writing(self, frame):
        if frame[2] in (GET_DIAGNOSTICS, RESET_DIAGNOSTICS) and frame == self.diagnostic_frame:
            self.diagnostic_frame = None
            if self.failure or self.recovery or self.must_stop():
                raise ValueError("Diagnostic session closed")
            return
        kind = CMD_NAME_BY_CODE.get(frame[2], "unknown").upper()
        if (self.array and self.array.control == kind and kind in ("PAUSE", "RESUME")
                and not self.writes.get(kind) and self.live()):
            self.array.control = None
        elif kind in ("PAUSE", "CLEAR_QUEUE", "DISABLE_MOTORS", "GOODBYE"):
            # Always permit protective stops, even after revocation.
            if kind != "GOODBYE" or self.settled != ["load", "unload"] or self.remaining:
                self.refuse(kind)
        elif not self.live() or not (frame in self.frames or kind == "HELLO" and not self.active
                                     and set(self.writes) <= {"HELLO"}):
            self.refuse(kind)
            raise ValueError(self.failure)
        elif self.array and (not self.array.current() or (
                kind == "DISPENSE" and not self.array.bound(self.frames[frame]))):
            self.refuse("array evidence or command binding changed")
            raise ValueError(self.failure)
        if self.recovery:
            # An unconfirmed recovery write is never an invitation to resend.
            self.frames.pop(frame, None)
        self.writes[kind] = self.writes.get(kind, 0) + 1


GANTRY_TERMINAL_COMMAND_TYPES = {
    "RELATIVE_X",
    "RELATIVE_Y",
    "RELATIVE_Z",
    "ABSOLUTE_X",
    "ABSOLUTE_Y",
    "ABSOLUTE_Z",
    "ABSOLUTE_XY",
}

XY_MOTION_FLAG_NAMES = {
    0x01: ("targets_canonical", "targets_canonical"),
    0x02: ("start_accepted", "start_accepted"),
    0x04: ("wait_completed", "wait_completed"),
    0x08: ("control_interrupted", "control_interrupted"),
    0x10: ("endpoint_matches", "endpoint_matches"),
    0x20: ("targets_match", "targets_match"),
    0x40: ("timer_owned", "timer_owned"),
    0x80: ("resume_validation", "resume_validation"),
}

FAULT_CONTEXT_FLAG_NAMES = {
    0x01: "core_frame_valid",
    0x02: "extended_fpu_frame",
    0x04: "task_stack_matched",
    0x08: "mmfar_valid",
    0x10: "bfar_valid",
    0x20: "handler_mode",
    0x40: "stack_pointer_valid",
    0x80: "callee_saved_valid",
    0x100: "fp_status_valid",
    0x200: "pc_executable",
    0x400: "xpsr_thumb",
    0x800: "checkpoints_valid",
}

HOME_PHASE_NAMES = {
    0: "idle",
    1: "initial_check",
    2: "coarse_seek",
    3: "release",
    4: "fine_seek",
    5: "final_backoff",
    6: "succeeded",
    7: "canceled",
    8: "failed",
}

HOME_CHECKPOINT_NAMES = {
    0: "idle",
    1: "phase_entry",
    2: "before_event_clear",
    3: "before_move",
    4: "waiting_for_move",
    5: "after_move",
    6: "before_limit_sample",
    7: "after_limit_sample",
    8: "finishing",
}

def _regulator_age(value):
    if value is None or int(value) == REGULATOR_TELEMETRY_AGE_UNKNOWN:
        return None
    return int(value)

def _decode_regulator_flags(flags):
    flags = int(flags or 0)
    result = {"raw": flags, "names": []}
    for bit, (key, name) in REGULATOR_TELEMETRY_FLAGS.items():
        enabled = bool(flags & bit)
        result[key] = enabled
        if enabled:
            result["names"].append(name)
    return result

def _decode_regulator_channel(flags, watchdog_enabled, watchdog_age_ms, last_event, last_event_age_ms):
    event = int(last_event or 0)
    decoded = _decode_regulator_flags(flags)
    decoded.update(
        {
            "watchdog_enabled": bool(watchdog_enabled),
            "watchdog_age_ms": _regulator_age(watchdog_age_ms),
            "last_event": event,
            "last_event_name": REGULATOR_TELEMETRY_EVENTS.get(event, f"event_{event}"),
            "last_event_age_ms": _regulator_age(last_event_age_ms),
        }
    )
    return decoded

def _decode_regulator_context(raw):
    if raw is None:
        return None
    if len(raw) != REGULATOR_RESET_CONTEXT_WIRE_SIZE:
        return {"valid": False, "error": "bad_length", "raw_length": len(raw)}
    version, valid = raw[0], raw[1]
    p_flags, r_flags = struct.unpack_from("<HH", raw, 2)
    p_wdg_enabled, r_wdg_enabled = raw[6], raw[7]
    p_wdg_age_ms, r_wdg_age_ms = struct.unpack_from("<II", raw, 8)
    p_last_event, r_last_event = raw[16], raw[17]
    p_last_event_age_ms, r_last_event_age_ms, snapshot_tick_ms = struct.unpack_from("<III", raw, 18)
    return {
        "version": version,
        "valid": bool(valid),
        "snapshot_tick_ms": snapshot_tick_ms,
        "print": _decode_regulator_channel(
            p_flags,
            p_wdg_enabled,
            p_wdg_age_ms,
            p_last_event,
            p_last_event_age_ms,
        ),
        "refuel": _decode_regulator_channel(
            r_flags,
            r_wdg_enabled,
            r_wdg_age_ms,
            r_last_event,
            r_last_event_age_ms,
        ),
    }

def _exception_name(ipsr):
    names = {
        0: "thread",
        2: "nmi",
        3: "hardfault",
        4: "memmanage",
        5: "busfault",
        6: "usagefault",
        11: "svcall",
        12: "debug_monitor",
        14: "pendsv",
        15: "systick",
    }
    if ipsr in names:
        return names[ipsr]
    if ipsr >= 16:
        return f"irq_{ipsr - 16}"
    return f"exception_{ipsr}"

def _plausible_fault_pc(pc):
    address = int(pc) & ~1
    return (0x08000000 <= address < 0x08060000) or (0x20000000 <= address < 0x20020000)


def _decode_fault_context_v1(raw):
    header = struct.unpack_from("<10BH", raw, 0)
    version = header[0]
    flags = header[1]
    fault_kind = header[2]
    task_id = header[3]
    active_command = header[4]
    phase_values = header[5:10]
    ipsr = header[10]
    register_names = (
        "exc_return", "active_sp", "msp", "psp", "task_stack_low", "task_stack_high",
        "r0", "r1", "r2", "r3", "r12", "lr", "pc", "xpsr", "cfsr", "hfsr",
        "dfsr", "afsr", "shcsr", "mmfar", "bfar", "control", "basepri", "primask",
        "faultmask",
    )
    values = struct.unpack_from("<25I", raw, 12)
    decoded_flags = {name: bool(flags & bit) for bit, name in FAULT_CONTEXT_FLAG_NAMES.items()}
    phases = {
        axis: {"value": value, "name": HOME_PHASE_NAMES.get(value, f"phase_{value}")}
        for axis, value in zip(("x", "y", "z", "p", "r"), phase_values)
    }
    result = {
        "version": version,
        "flags": flags,
        "flag_names": [name for bit, name in FAULT_CONTEXT_FLAG_NAMES.items() if flags & bit],
        **decoded_flags,
        "fault_kind": fault_kind,
        "fault_kind_name": CRASH_FAULT_NAMES.get(fault_kind, f"fault_{fault_kind}"),
        "task_id": task_id,
        "task_name": CRASH_TASK_NAMES.get(task_id, f"task_{task_id}"),
        "active_command": active_command,
        "active_command_name": CMD_NAME_BY_CODE.get(active_command, f"cmd_0x{active_command:02x}"),
        "home_phases": phases,
        "ipsr": ipsr,
        "active_exception_name": _exception_name(ipsr),
        "home_checkpoints": None,
    }
    result.update(zip(register_names, values))
    result["core_frame_flag_valid"] = result["core_frame_valid"]
    result["pc_executable"] = _plausible_fault_pc(result["pc"])
    result["xpsr_thumb"] = bool(result["xpsr"] & (1 << 24))
    result["core_frame_valid"] = bool(
        result["core_frame_flag_valid"] and result["pc_executable"] and result["xpsr_thumb"]
    )
    return result


def _decode_fault_context_v2(raw):
    version, fault_kind, task_id, active_command = struct.unpack_from("<4B", raw, 0)
    flags = struct.unpack_from("<H", raw, 4)[0]
    phase_values = raw[6:11]
    checkpoint_values = raw[11:16]
    control, basepri, primask, faultmask = raw[16:20]
    register_names = (
        "exc_return", "active_sp", "msp", "psp", "task_stack_low", "task_stack_high",
        "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9",
        "r10", "r11", "r12", "lr", "pc", "xpsr", "cfsr", "hfsr", "mmfar",
        "bfar", "fpccr", "fpcar",
    )
    values = struct.unpack_from("<28I", raw, 20)
    decoded_flags = {name: bool(flags & bit) for bit, name in FAULT_CONTEXT_FLAG_NAMES.items()}
    phases = {
        axis: {"value": value, "name": HOME_PHASE_NAMES.get(value, f"phase_{value}")}
        for axis, value in zip(("x", "y", "z", "p", "r"), phase_values)
    }
    checkpoints = {
        axis: {"value": value, "name": HOME_CHECKPOINT_NAMES.get(value, f"checkpoint_{value}")}
        for axis, value in zip(("x", "y", "z", "p", "r"), checkpoint_values)
    }
    result = {
        "version": version,
        "flags": flags,
        "flag_names": [name for bit, name in FAULT_CONTEXT_FLAG_NAMES.items() if flags & bit],
        **decoded_flags,
        "fault_kind": fault_kind,
        "fault_kind_name": CRASH_FAULT_NAMES.get(fault_kind, f"fault_{fault_kind}"),
        "task_id": task_id,
        "task_name": CRASH_TASK_NAMES.get(task_id, f"task_{task_id}"),
        "active_command": active_command,
        "active_command_name": CMD_NAME_BY_CODE.get(active_command, f"cmd_0x{active_command:02x}"),
        "home_phases": phases,
        "home_checkpoints": checkpoints,
        "control": control,
        "basepri": basepri,
        "primask": primask,
        "faultmask": faultmask,
    }
    result.update(zip(register_names, values))
    result["ipsr"] = result["xpsr"] & 0x1FF
    result["active_exception_name"] = _exception_name(result["ipsr"])
    result["core_frame_flag_valid"] = result["core_frame_valid"]
    result["core_frame_valid"] = bool(
        result["core_frame_flag_valid"]
        and result["pc_executable"]
        and result["xpsr_thumb"]
        and _plausible_fault_pc(result["pc"])
        and bool(result["xpsr"] & (1 << 24))
    )
    return result


def _decode_fault_context(raw):
    if raw is None or not raw:
        return None
    if raw[0] == FAULT_CONTEXT_V1_VERSION and len(raw) == FAULT_CONTEXT_V1_WIRE_SIZE:
        return _decode_fault_context_v1(raw)
    if raw[0] == FAULT_CONTEXT_VERSION and len(raw) == FAULT_CONTEXT_WIRE_SIZE:
        return _decode_fault_context_v2(raw)
    return None

def _fault_context_summary(context):
    if not context:
        return ""
    checkpoints = context.get("home_checkpoints")
    phases = ",".join(
        f"{axis.upper()}={phase['name']}"
        + (f"/{checkpoints[axis]['name']}" if checkpoints else "")
        for axis, phase in context["home_phases"].items()
    )
    parts = []
    if context.get("core_frame_valid"):
        parts.extend((f"PC=0x{context['pc']:08X}", f"LR=0x{context['lr']:08X}"))
    parts.extend(
        (
            f"CFSR=0x{context['cfsr']:08X}",
            f"task={context['task_name']}",
            f"active={context['active_exception_name']}",
            f"phases[{phases}]",
        )
    )
    if context.get("bfar_valid"):
        parts.insert(3 if context.get("core_frame_valid") else 1, f"BFAR=0x{context['bfar']:08X}")
    return " Fault context: " + ", ".join(parts) + "."


def _decode_xy_motion_context(raw):
    if raw is None or len(raw) != XY_MOTION_CONTEXT_WIRE_SIZE:
        return None
    values = struct.unpack("<8BII6i5I", raw)
    (
        version,
        valid,
        reason,
        start_status,
        executor_state,
        terminal_reason,
        flags,
        reserved,
        command_seq32,
        capture_uptime_ms,
        start_x,
        start_y,
        target_x,
        target_y,
        end_x,
        end_y,
        requested_x_edges,
        requested_y_edges,
        emitted_x_edges,
        emitted_y_edges,
        done_bits,
    ) = values
    if version != XY_MOTION_CONTEXT_VERSION or valid == 0:
        return None

    result = {
        "version": version,
        "valid": True,
        "reason": reason,
        "reason_name": XY_MOTION_REASON_NAMES.get(reason, f"reason_{reason}"),
        "start_status": start_status,
        "start_status_name": XY_MOTION_START_STATUS_NAMES.get(
            start_status, f"start_status_{start_status}"
        ),
        "executor_state": executor_state,
        "executor_state_name": XY_MOTION_EXECUTOR_STATE_NAMES.get(
            executor_state, f"state_{executor_state}"
        ),
        "terminal_reason": terminal_reason,
        "terminal_reason_name": XY_MOTION_TERMINAL_REASON_NAMES.get(
            terminal_reason, f"terminal_{terminal_reason}"
        ),
        "flags": flags,
        "reserved": reserved,
        "flag_names": [name for bit, (_key, name) in XY_MOTION_FLAG_NAMES.items() if flags & bit],
        "command_seq32": command_seq32,
        "capture_uptime_ms": capture_uptime_ms,
        "start_x": start_x,
        "start_y": start_y,
        "target_x": target_x,
        "target_y": target_y,
        "end_x": end_x,
        "end_y": end_y,
        "requested_x_edges": requested_x_edges,
        "requested_y_edges": requested_y_edges,
        "emitted_x_edges": emitted_x_edges,
        "emitted_y_edges": emitted_y_edges,
        "done_bits": done_bits,
    }
    direct_command = DIRECT_GANTRY_COMMAND_NAMES.get(reserved)
    if direct_command is not None:
        command_type, axis = direct_command
        result.update(
            {
                "motion_kind": "direct_axis",
                "command_type": command_type,
                "axis": axis,
                "axis_start": start_x,
                "axis_target": target_x,
                "axis_end": end_x,
                "requested_edges": requested_x_edges,
                "emitted_edges": emitted_x_edges,
            }
        )
    else:
        result.update(
            {
                "motion_kind": "coordinated_xy",
                "command_type": "ABSOLUTE_XY",
                "axis": "XY",
            }
        )
    result.update(
        {
            key: bool(flags & bit)
            for bit, (key, _name) in XY_MOTION_FLAG_NAMES.items()
        }
    )
    return result


def _xy_motion_context_summary(context):
    if not context:
        return ""
    if context.get("motion_kind") == "direct_axis":
        return (
            " Gantry motion context: "
            f"reason={context['reason_name']}, seq={context['command_seq32']}, "
            f"command={context['command_type']}, axis={context['axis']}, "
            f"state={context['executor_state_name']}/{context['terminal_reason_name']}, "
            f"start={context['axis_start']}, target={context['axis_target']}, "
            f"end={context['axis_end']}, "
            f"edges={context['emitted_edges']}/{context['requested_edges']}."
        )
    return (
        " Gantry motion context: "
        f"reason={context['reason_name']}, seq={context['command_seq32']}, "
        f"state={context['executor_state_name']}/{context['terminal_reason_name']}, "
        f"start=({context['start_x']},{context['start_y']}), "
        f"target=({context['target_x']},{context['target_y']}), "
        f"end=({context['end_x']},{context['end_y']}), "
        f"edges=X {context['emitted_x_edges']}/{context['requested_x_edges']} "
        f"Y {context['emitted_y_edges']}/{context['requested_y_edges']}."
    )

def _regulator_context_summary(context):
    if not context or not context.get("valid"):
        return ""
    parts = []
    for label, key in (("print", "print"), ("refuel", "refuel")):
        channel = context.get(key) or {}
        flags = ",".join(channel.get("names") or ["none"])
        watchdog = "enabled" if channel.get("watchdog_enabled") else "disabled"
        age = channel.get("watchdog_age_ms")
        age_text = "unknown" if age is None else f"{age}ms"
        parts.append(
            f"{label} flags={flags} event={channel.get('last_event_name', 'unknown')} "
            f"wdg={watchdog}/{age_text}"
        )
    return " Regulator context: " + "; ".join(parts) + "."

def _crc16_entry(value):
    for _ in range(8):
        value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


# Resync may check overlapping candidates. Precompute the original eight
# shifts for each possible low byte. Keep the legacy wire checksum unchanged.
_CRC16_TABLE = tuple(_crc16_entry(n) for n in range(256))


def crc16_x25(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _CRC16_TABLE[(crc ^ b) & 0xFF]
    return crc

def build_frame(cmd, seq32, *, p1=None, p2=None, p3=None):
    TAG_SEQ32 = ACK_TLV_SEQ32
    seq8 = seq32 & 0xFF
    payload = bytearray([cmd & 0xFF, seq8])
    # SEQ32 TLV
    payload += bytes([TAG_SEQ32, 4]) + struct.pack("<I", seq32 & 0xFFFFFFFF)
    for tag, value in (
        (Command.TAG_P1, p1),
        (Command.TAG_P2, p2),
        (Command.TAG_P3, p3),
    ):
        if value is None:
            continue
        payload += bytes([tag, 4]) + struct.pack("<I", int(value) & 0xFFFFFFFF)
    if len(payload) > 255:
        raise ValueError("Payload length exceeds 255 bytes")
    header  = bytes([START_BYTE, len(payload)])
    c       = crc16_x25(payload)
    tail    = struct.pack("<H", c)
    return header + payload + tail

def parse_tlvs(payload: bytes) -> dict[int, bytes]:
    idx = 0
    result = {}
    while idx + 2 <= len(payload):
        tag = payload[idx]
        length = payload[idx + 1]
        idx += 2
        if idx + length > len(payload):
            logger.warning("Malformed TLV payload: tag=0x%02X len=%d exceeds payload", tag, length)
            break
        result[tag] = payload[idx:idx + length]
        idx += length
    return result

_REGULATOR_PHASES = (
    "unknown motion", "initial reference check", "initial switch release", "coarse approach",
    "switch probe", "release before fine approach", "fine approach", "final backoff",
    "syringe reset", "vacuum positioning", "pressure regulation",
)
_REGULATOR_FAILURES = (
    "motion could not be verified", "the move could not start", "the move timed out",
    "stepping ended early", "the endpoint did not match", "the home switch was not detected",
    "the home switch did not release", "the step timer stopped", "step counts stopped advancing",
    "an unexpected limit was detected", "the reference could not be verified",
    "the pressure readings were invalid", "the pressure readings stopped updating",
    "pressure changed too little while the regulator was stepping",
    "pressure moved in the wrong direction",
    "pressure did not stabilize before the time limit",
    "the regulator reached its recovery travel limit",
    "the vent was still open when pressure was required",
    "the overpressure protection tripped",
    "another home was triggered before pressure recovered",
    "pressure control was unavailable",
)


def decode_regulator_motion(raw):
    if len(raw) != REGULATOR_STATUS_V1.size:
        return None
    (version, state, channel, phase, reason, opcode, current, fault_id, interrupted,
     completed, session, clear_seq, attempt) = REGULATOR_STATUS_V1.unpack(raw)
    if version != 1 or state > 3 or current > 1 or not session:
        return None
    if not fault_id:
        if any((state, channel, phase, reason, opcode, current, interrupted, completed, clear_seq, attempt)):
            return None
    elif (
        channel > 2 or not 0 < phase < len(_REGULATOR_PHASES)
        or not 0 < reason < len(_REGULATOR_FAILURES)
        or (reason >= 11 and (phase != 10 or channel > 1))
        or bool(opcode) != bool(interrupted)
        or (interrupted and completed >= interrupted)
        or (state == 1 and clear_seq)
        or (state != 1 and not clear_seq)
        or (state in (0, 3) and (not attempt or attempt == clear_seq))
    ):
        return None
    return {
        "state": state, "session": session, "fault_id": fault_id,
        "regulator": ("print", "refuel", "pressure")[channel],
        "phase": _REGULATOR_PHASES[phase], "failure_reason": _REGULATOR_FAILURES[reason],
        "opcode": opcode, "current_session": bool(current),
        "failed_command_number": interrupted, "last_completed": completed,
        "clear_seq": clear_seq, "attempt": attempt,
    }


def parse_tlv_payload(payload: bytes, *, keep_dispense_raw=False) -> dict:
    """
    Walk the payload as tag‐len‐value, return a dict name->value.
    Unknown tags are skipped.
    """
    idx = 0
    result = {}
    ambiguous = False
    while idx + 2 <= len(payload):
        tag = payload[idx]
        length = payload[idx + 1]
        if idx + 2 + length > len(payload):
            logger.warning("Malformed TLV payload: tag=0x%02X len=%d exceeds payload", tag, length)
            ambiguous = True
            break  # malformed/truncated
        idx += 2
        raw = payload[idx:idx+length]
        idx += length

        if tag == TAG_DISPENSE_RESULT:
            if keep_dispense_raw:
                result["__host_dispense_raw"] = raw.hex()
            receipt = DispenseResult.decode(raw)
            result["Dispense_result"] = (
                receipt.to_dict() if receipt and "Dispense_result" not in result else None
            )
            continue
        if tag == TAG_REGULATOR_MOTION:
            result["Regulator_motion"] = (
                None if "Regulator_motion" in result else decode_regulator_motion(raw)
            )
            continue
        entry = TAG_MAP.get(tag)
        if not entry:
            logger.warning("Unknown TLV tag: 0x%02X", tag)
            continue  # unknown tag
        name, expected_len, signed = entry
        if TAG_CMD_DEPTH <= tag <= TAG_TRANSPORT_PAUSED and (name in result or length != expected_len):
            ambiguous = True
        if expected_len != length:
            # length mismatch; skip or handle as error
            logger.warning(
                "TLV length mismatch for %s: expected=%d got=%d",
                name,
                expected_len,
                length,
            )
            continue

        value = int.from_bytes(raw, byteorder="little", signed=signed)
        result[name] = value

    # The cursor stays at the first incomplete field, even for a lone tag.
    # A truncated receipt must revoke review just like any other unusable result.
    truncated_receipt = idx < len(payload) and payload[idx] == TAG_DISPENSE_RESULT
    if truncated_receipt or ("Dispense_result" in result and (ambiguous or idx != len(payload))):
        result["Dispense_result"] = None
    if "Regulator_motion" in result and (ambiguous or idx != len(payload)):
        # A partial or contradictory frame cannot certify a cleared queue or a home.
        result["Regulator_motion"] = None
    return result


def default_flash_safety_state() -> dict:
    return {
        "flash_session_armed": False,
        "flash_fault_latched": False,
        "flash_fault_reason": "",
    }


def parse_flash_safety_log_event(text: str) -> dict | None:
    message = str(text or "").strip()
    if message == "FLASH_ARMED":
        return {"kind": "armed"}

    m = re.match(r"^FLASH_DISARMED(?:\s+reason=(?P<reason>[a-z_]+))?$", message)
    if m:
        return {"kind": "disarmed", "reason": (m.group("reason") or "").strip().lower()}

    m = re.match(r"^FLASH_FAULT(?:\s+reason=(?P<reason>[a-z_]+))?$", message)
    if m:
        return {"kind": "fault", "reason": (m.group("reason") or "").strip().lower()}

    return None


def apply_flash_safety_log_event(state: dict | None, event: dict | None) -> dict:
    next_state = dict(default_flash_safety_state())
    if isinstance(state, dict):
        next_state.update(
            {
                "flash_session_armed": bool(state.get("flash_session_armed", False)),
                "flash_fault_latched": bool(state.get("flash_fault_latched", False)),
                "flash_fault_reason": str(state.get("flash_fault_reason", "") or ""),
            }
        )

    if not isinstance(event, dict):
        return next_state

    kind = str(event.get("kind", "")).strip().lower()
    reason = str(event.get("reason", "") or "").strip().lower()

    if kind == "armed":
        next_state["flash_session_armed"] = True
        next_state["flash_fault_latched"] = False
        next_state["flash_fault_reason"] = ""
        return next_state

    if kind == "fault":
        next_state["flash_session_armed"] = False
        next_state["flash_fault_latched"] = True
        next_state["flash_fault_reason"] = reason
        return next_state

    if kind == "disarmed":
        next_state["flash_session_armed"] = False
        if reason in ("stop", "shutdown"):
            next_state["flash_fault_latched"] = False
            next_state["flash_fault_reason"] = ""
        elif reason == "fault":
            next_state["flash_fault_latched"] = True
        return next_state

    return next_state


ORCH_STACK_PHASE_NAMES = {
    0: "unknown",
    1: "cmd_start",
    2: "abs_xy_before_move",
    3: "abs_xy_after_move",
    4: "abs_xy_wait_x",
    5: "abs_xy_wait_y",
    6: "cmd_done",
}


def orch_stack_phase_name(phase) -> str:
    try:
        value = int(phase)
    except (TypeError, ValueError):
        return "unknown"
    return ORCH_STACK_PHASE_NAMES.get(value, "unknown")


class _SerialFrameBuffer:
    """Single-reader stream framing. Never look inside a plausible live frame."""

    LIMIT = 2 + 255 + 2  # start, one-byte length, payload and CRC
    IDLE_NS = 100_000_000  # one empty production read (100 ms)

    def __init__(self):
        self.data = bytearray()
        # A bad length can delay validation of a later, already complete frame.
        # Its age must still start when we read its last byte.
        self.arrivals = []
        self.stats = dict(discarded_bytes=0, invalid_lengths=0, crc_errors=0,
                          expired_fragments=0, payload_rejections=0,
                          last_rejection_ns=None, peak_buffered_bytes=0)

    def read_size(self, available):
        # Normally two reads per frame. Drain an already queued burst without
        # waiting for the next frame to fill the buffer.
        n = len(self.data)
        needed = (2 if n < 2 else self.data[1] + 4) - n
        return min(self.LIMIT - n, max(needed, available))

    def feed(self, chunk, now_ns, *, closed=False):
        data = self.data
        if len(data) + len(chunk) > self.LIMIT:
            raise ValueError("Serial read exceeded requested capacity")
        expired = not chunk and data and (closed or now_ns - self.arrivals[-1] >= self.IDLE_NS)
        data.extend(chunk)
        self.arrivals.extend([now_ns] * len(chunk))
        stats = self.stats
        stats["peak_buffered_bytes"] = max(stats["peak_buffered_bytes"], len(data))
        frames = []
        pos = 0
        while pos < len(data):
            start = data.find(START_BYTE, pos)
            if start < 0:
                start = len(data)
            if start != pos:
                stats["discarded_bytes"] += start - pos
                stats["last_rejection_ns"] = now_ns
                pos = start
            if pos == len(data):
                break
            length = data[pos + 1] if pos + 1 < len(data) else None
            end = pos + 4 + (length or 0)
            if length == 0:
                stats["invalid_lengths"] += 1
            elif end > len(data):
                if not expired:
                    break
                stats["expired_fragments"] += 1
            else:
                payload = bytes(data[pos + 2:end - 2])
                if crc16_x25(payload) == struct.unpack_from("<H", data, end - 2)[0]:
                    frames.append((payload, self.arrivals[end - 1]))
                    pos = end
                    continue
                stats["crc_errors"] += 1
            # Only this candidate failed. A missing byte can put the next
            # start marker inside its apparent payload or checksum.
            stats["last_rejection_ns"] = now_ns
            stats["discarded_bytes"] += 1
            pos += 1
        del data[:pos]
        del self.arrivals[:pos]
        return frames


class SerialReader(QThread):
    status_received = Signal(dict)
    ackReceived     = Signal(object)  # dict with ack_cmd, seq8, seq32
    resetReportReceived = Signal(dict)
    readerStopped = Signal(dict)

    def __init__(self, ser, parent=None):
        super().__init__(parent)
        self.ser = ser
        self.keep_dispense_raw = False
        self._stop_requested = False
        # Written by the reader, inspected without waiting for Qt signal delivery.
        # Keep timestamp/kind/count together under a short lock; no I/O under it.
        self._receive_lock = threading.Lock()
        self.generation = uuid.uuid4().hex
        self._completed_frames = set()
        self._decoder = _SerialFrameBuffer()
        self._receive_state = {"monotonic_ns": None, "kind": None, "frame_count": 0,
                               "processed_count": 0, "stopped": False, "delivery_failed": False,
                               "generation": self.generation,
                               "read_started_ns": None, "read_returned_ns": None,
                               "max_read_ns": 0, "max_between_reads_ns": 0,
                               "reads": 0, "empty_reads": 0, "short_reads": 0,
                               "raw_bytes": 0, "last_raw_ns": None, "buffered_bytes": 0,
                               "decoding": False, "read_backlog": 0, **self._decoder.stats}

    def receive_snapshot(self):
        with self._receive_lock:
            return dict(self._receive_state)

    def _record_valid_frame(self, kind, received_ns=None):
        now_ns = time.monotonic_ns() if received_ns is None else received_ns
        with self._receive_lock:
            state = self._receive_state
            state.update(monotonic_ns=now_ns, kind=kind, frame_count=state["frame_count"] + 1)
        return now_ns

    def stamp_frame(self, frame, kind, received_ns=None):
        frame["__host_rx_monotonic_ns"] = self._record_valid_frame(kind, received_ns)
        frame["__host_rx_generation"] = self.generation
        frame["__host_rx_sequence"] = self.receive_snapshot()["frame_count"]

    def complete_frame(self, sequence):
        with self._receive_lock:
            if self._receive_state["delivery_failed"]:
                return
            completed = self._receive_state["processed_count"]
            if sequence <= completed:
                return
            self._completed_frames.add(sequence)
            while completed + 1 in self._completed_frames:
                completed += 1
                self._completed_frames.remove(completed)
            self._receive_state["processed_count"] = completed

    def fail_delivery(self):
        with self._receive_lock:
            self._receive_state["delivery_failed"] = True
            self._completed_frames.clear()

    def _reader_stop_info(self, reason, exc=None):
        info = {
            "__host_rx_generation": self.generation,
            "reason": str(reason or "unknown"),
            "requested_stop": bool(self._stop_requested),
        }
        if exc is not None:
            info["exception_type"] = exc.__class__.__name__
            info["message"] = str(exc)
        return info
        
    @staticmethod
    def _parse_ack(payload: bytes) -> dict | None:
        """
        payload layout: [ack_cmd, seq8, (TLVs...)]
        Parse common ACK metadata and any optional transport-control TLVs.
        """
        if not payload:
            return {
                "ack_cmd": None,
                "seq8": None,
                "seq32": None,
                "ack_result": None,
                "expected_seq32": None,
                "capabilities": None,
            }

        ack_cmd = payload[0]
        if ack_cmd == DIAGNOSTICS_ACK and (
                len(payload) != 11 or payload[1] != payload[4] or not payload[7] & 0x80
                or payload[2:4] != bytes((ACK_TLV_SEQ32, 4))
                or payload[8:10] != bytes((ACK_TLV_RESULT, 1))
                or payload[10] not in (ACK_RESULT_ACCEPTED, ACK_RESULT_BUSY)):
            return None
        seq8 = payload[1] if len(payload) >= 2 else 0
        seq32 = None
        ack_result = None
        expected_seq32 = None
        capabilities = None
        i = 2
        while i + 1 < len(payload):
            tag = payload[i]; ln = payload[i+1]; i += 2
            if i + ln > len(payload):
                break
            if tag == ACK_TLV_SEQ32 and ln == 4:
                seq32 = struct.unpack_from("<I", payload, i)[0]
            elif tag == ACK_TLV_RESULT and ln == 1:
                ack_result = ACK_RESULT_NAMES.get(payload[i], f"result_{payload[i]}")
            elif tag == ACK_TLV_EXPECTED_SEQ32 and ln == 4:
                expected_seq32 = struct.unpack_from("<I", payload, i)[0]
            elif tag == ACK_TLV_CAPABILITIES and ln == 4:
                capabilities = struct.unpack_from("<I", payload, i)[0]
            i += ln
        return {
            "ack_cmd": ack_cmd,
            "seq8": seq8,
            "seq32": seq32,
            "ack_result": ack_result,
            "expected_seq32": expected_seq32,
            "capabilities": capabilities,
        }

    @staticmethod
    def _parse_reset_report(payload: bytes) -> dict | None:
        if len(payload) < 2 or payload[0] != RESET_REPORT:
            return None

        seq8 = payload[1]
        tlvs = parse_tlvs(payload[2:])

        def _u8(tag, default=0):
            raw = tlvs.get(tag)
            if raw is None or len(raw) != 1:
                return default
            return raw[0]

        def _u32(tag, default=0):
            raw = tlvs.get(tag)
            if raw is None or len(raw) != 4:
                return default
            return struct.unpack("<I", raw)[0]

        def _u32_or_none(tag):
            raw = tlvs.get(tag)
            if raw is None or len(raw) != 4:
                return None
            return struct.unpack("<I", raw)[0]

        def _name4_or_none(tag):
            raw = tlvs.get(tag)
            if raw is None or len(raw) != 4:
                return None
            text = raw.split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            return text or None

        reset_cause = _u8(TAG_RESET_CAUSE)
        flags = _u32(TAG_RESET_FLAGS)
        reset_flags_raw = _u32_or_none(TAG_RESET_RCC_FLAGS)
        fault_task_name4 = _name4_or_none(TAG_RESET_TASK_NAME4)
        last_fault = _u8(TAG_RESET_LAST_FAULT)
        last_task = _u8(TAG_RESET_LAST_TASK)
        boot_stage = _u8(TAG_RESET_BOOT_STAGE)
        fault_stage = _u8(TAG_RESET_FAULT_STAGE, boot_stage)
        watchdog_late_task = _u8(TAG_RESET_WATCHDOG_LATE_TASK)
        active_command = _u8(TAG_RESET_ACTIVE_COMMAND)
        regulator_context = _decode_regulator_context(tlvs.get(TAG_RESET_REG_CONTEXT))
        fault_context = _decode_fault_context(tlvs.get(TAG_RESET_FAULT_CONTEXT))
        xy_motion_context = _decode_xy_motion_context(
            tlvs.get(TAG_RESET_XY_MOTION_CONTEXT)
        )
        pending = bool(flags & CRASHLOG_FLAG_PENDING)
        sticky = bool(flags & CRASHLOG_FLAG_WDT_ARM_STICKY)

        reset_cause_name = RESET_CAUSE_NAMES.get(reset_cause, f"reset_{reset_cause}")
        last_fault_name = CRASH_FAULT_NAMES.get(last_fault, f"fault_{last_fault}")
        last_task_name = CRASH_TASK_NAMES.get(last_task, f"task_{last_task}")
        boot_stage_name = CRASH_BOOT_STAGE_NAMES.get(boot_stage, f"stage_{boot_stage}")
        fault_stage_name = CRASH_BOOT_STAGE_NAMES.get(fault_stage, f"stage_{fault_stage}")
        watchdog_late_task_name = CRASH_TASK_NAMES.get(watchdog_late_task, f"task_{watchdog_late_task}")
        active_command_name = CMD_NAME_BY_CODE.get(active_command, f"cmd_0x{active_command:02x}")
        reset_flag_names = [
            name
            for bit, name in RESET_RCC_FLAG_NAMES.items()
            if reset_flags_raw is not None and (reset_flags_raw & bit)
        ]
        reset_flag_summary = ", ".join(reset_flag_names)

        if reset_cause_name == "iwdg":
            summary = "Board restarted after watchdog reset."
        elif reset_cause_name == "wwdg":
            summary = "Board restarted after window watchdog reset."
        elif pending:
            summary = "Board restarted after a retained crash event."
        else:
            summary = RESET_CAUSE_SUMMARIES.get(
                reset_cause_name,
                f"Board restarted after {reset_cause_name} reset.",
            )

        if pending and last_fault_name == "wdt":
            details = []
            if active_command != 0:
                details.append(f"during {active_command_name}")
            if last_task_name != "none":
                details.append(f"{last_task_name} active")
            if watchdog_late_task_name != "none":
                details.append(f"first late task {watchdog_late_task_name}")
            details.append(f"fault stage {fault_stage_name}")
            summary += " Watchdog starvation: " + ", ".join(details) + "."
        elif last_fault_name != "none":
            task_label = f"{last_task_name} task"
            if fault_task_name4:
                task_label = f"{task_label} ({fault_task_name4})"
            summary += f" Last fault: {last_fault_name} in {task_label} at stage {fault_stage_name}."
        elif sticky:
            summary += f" Sticky watchdog state was recorded at stage {boot_stage_name}."
        regulator_summary = _regulator_context_summary(regulator_context)
        if regulator_summary and (reset_cause_name in {"iwdg", "wwdg"} or last_fault_name == "wdt"):
            summary += regulator_summary
        summary += _fault_context_summary(fault_context)
        summary += _xy_motion_context_summary(xy_motion_context)

        return {
            "seq8": seq8,
            "seq32": _u32(TAG_RESET_SEQ32),
            "reset_cause": reset_cause,
            "reset_cause_name": reset_cause_name,
            "flags": flags,
            "reset_flags_raw": reset_flags_raw,
            "reset_flag_names": reset_flag_names,
            "reset_flag_summary": reset_flag_summary,
            "fault_task_name4": fault_task_name4,
            "pending": pending,
            "sticky": sticky,
            "last_fault": last_fault,
            "last_fault_name": last_fault_name,
            "last_task": last_task,
            "last_task_name": last_task_name,
            "watchdog_late_task": watchdog_late_task,
            "watchdog_late_task_name": watchdog_late_task_name,
            "active_command": active_command,
            "active_command_name": active_command_name,
            "boot_count": _u32(TAG_RESET_BOOT_COUNT),
            "fault_count": _u32(TAG_RESET_FAULT_COUNT),
            "watchdog_reset_count": _u32(TAG_RESET_WATCHDOG_COUNT),
            "watchdog_sticky_count": _u32(TAG_RESET_WATCHDOG_STICKY_CT),
            "watchdog_raw_status": _u32(TAG_RESET_WATCHDOG_RAW_SR),
            "uptime_ms": _u32(TAG_RESET_UPTIME_MS),
            "boot_stage": boot_stage,
            "boot_stage_name": boot_stage_name,
            "fault_stage": fault_stage,
            "fault_stage_name": fault_stage_name,
            "recovery_boot": bool(_u8(TAG_RESET_RECOVERY_BOOT)),
            "regulator_context": regulator_context,
            "fault_context": fault_context,
            "xy_motion_context": xy_motion_context,
            "summary": summary,
        }


    def _read_batch(self):
        """Validate and stamp the entire bounded read before publishing its first ACK."""
        decoder = self._decoder
        start = time.monotonic_ns()
        with self._receive_lock:
            state = self._receive_state
            previous = state["read_returned_ns"]
            if previous is not None:
                state["max_between_reads_ns"] = max(state["max_between_reads_ns"], start - previous)
            state["read_started_ns"] = start
        available = getattr(self.ser, "in_waiting", 0)
        if available:
            with self._receive_lock:
                state["read_backlog"] = max(available, state["read_backlog"])
        size = decoder.read_size(available)
        chunk = self.ser.read(size)
        now = time.monotonic_ns()
        with self._receive_lock:
            state["read_returned_ns"] = now
            state["max_read_ns"] = max(state["max_read_ns"], now - start)
            state["reads"] += 1
            # A bounded read can end exactly on a frame boundary even though
            # another frame in this burst is still waiting on the port.
            state["read_backlog"] = max(0, state["read_backlog"] - len(chunk))
            if chunk:
                state["last_raw_ns"] = now
                state["raw_bytes"] += len(chunk)
                state["short_reads"] += int(len(chunk) < size)
            else:
                state["empty_reads"] += 1
            if self._stop_requested or (not chunk and not decoder.data):
                return []
            state["decoding"] = True

        batch = []
        for payload, received_ns in decoder.feed(chunk, now, closed=not self.ser.is_open):
            if payload[0] == CMD_STATUS:
                frame = parse_tlv_payload(payload[1:], keep_dispense_raw=self.keep_dispense_raw)
                kind, signal = "status", self.status_received
            elif payload[0] == RESET_REPORT:
                frame = self._parse_reset_report(payload)
                kind, signal = "reset_report", self.resetReportReceived
            else:
                frame = self._parse_ack(payload)
                kind, signal = "ack", self.ackReceived
            if frame is None:
                decoder.stats["payload_rejections"] += 1
                decoder.stats["last_rejection_ns"] = now
                continue
            self.stamp_frame(frame, kind, received_ns)
            batch.append((signal, frame))
        with self._receive_lock:
            state.update(decoder.stats, buffered_bytes=len(decoder.data), decoding=False)
        return batch

    def run(self):
        stop_info = None
        try:
            while True:
                if self._stop_requested or self.isInterruptionRequested():
                    stop_info = self._reader_stop_info("requested_stop")
                    break
                if not self.ser or not self.ser.is_open:
                    reason = "requested_stop" if self._stop_requested else "serial_closed"
                    stop_info = self._reader_stop_info(reason)
                    break
                for signal, frame in self._read_batch():
                    if self._stop_requested:
                        break
                    signal.emit(frame)

        except (serial.SerialException, OSError, TypeError, ValueError, IndexError) as exc:
            reason = "requested_stop" if self._stop_requested else "exception"
            stop_info = self._reader_stop_info(reason, exc)
        finally:
            if stop_info is None:
                reason = "requested_stop" if self._stop_requested else "completed"
                stop_info = self._reader_stop_info(reason)
            with self._receive_lock:
                self._receive_state.update(stopped=True, decoding=False)
            self.readerStopped.emit(stop_info)

    def request_stop(self):
        if self._stop_requested:
            return

        self._stop_requested = True
        self.requestInterruption()
        try:
            if hasattr(self.ser, "cancel_read"):
                self.ser.cancel_read()
        except Exception:
            pass

    def wait_for_stop(self, timeout_ms):
        try:
            return (not self.isRunning()) or bool(self.wait(timeout_ms))
        except Exception:
            return False

    def stop(self):
        self.request_stop()
        return self.wait_for_stop(READER_STOP_FALLBACK_WAIT_MS)

class LogReader(QThread):
    lineReceived = Signal(str)
    messageReceived = Signal(str)
    flashStateChanged = Signal(object)
    

    def __init__(
        self,
        baud=115200,
        parent=None,
        *,
        log_port,
        serial_factory=serial.Serial,
    ):
        super().__init__(parent)
        if not isinstance(log_port, str) or not log_port.strip():
            raise ValueError("an explicit MCU log serial port is required")
        self.log_port = log_port.strip()
        self.ser = serial_factory(
            self.log_port,
            baud,
            timeout=LOG_READER_SERIAL_TIMEOUT_S,
        )
        self._running = True
        self._stop_requested = False
        self._discarding_legacy_stats = False
        self.session_export = None
        self._export_deadline = 0.0

        self.message_history = deque(maxlen=2000)  # NEW: keep up to 2000 recent messages
        self._level_re = re.compile(r'^\s*\[(DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL)\]\s*(.*)$', re.I)
        self._flash_state = default_flash_safety_state()

        print(f"LogReader initialized on {self.log_port} at {baud} baud")

    # ---------- public helpers for UI/controllers ----------
    def get_recent_messages(self):
        """Return a list of dicts: {'ts': float, 'text': str, 'level': Optional[str]}"""
        return list(self.message_history)

    def clear_messages(self):
        self.message_history.clear()

    # ---------- thread loop ----------
    def run(self):
        """Continuously read lines and suppress legacy runtime-stat blocks."""
        export = self.session_export
        while not self.isInterruptionRequested():
            if not self._running and (not export or export.finished or time.monotonic() >= self._export_deadline):
                break
            try:
                if not self.ser or not self.ser.is_open:
                    break

                line = self.ser.read_until(expected=b'\n', size=1024)
                # line = self.ser.readline()
                if not line:
                    continue
                if export is not None and (b"[Perf]" in line or b"[Diag]" in line):
                    # Preserve framing before the UI's lossy text decoding.
                    export.feed(line)
                if export is not None and not self._running:
                    continue
                text = line.decode('ascii', errors="ignore").rstrip("\r\n")
                # Always emit raw line for anything else listening
                self.lineReceived.emit(text)

                # Older firmware emitted task statistics after this marker. Keep
                # consuming those blocks so they do not flood the visible log.
                if text.strip() == "===LOG===":
                    self._discarding_legacy_stats = True
                    continue

                if self._discarding_legacy_stats:
                    if text.strip() == "":
                        self._discarding_legacy_stats = False
                    continue

                if text.strip():
                    self._record_message(text)

            except (serial.SerialException, OSError, TypeError, ValueError):
                break
        if export is not None:
            export.stopped = True

    def _close_serial_port(self):
        ser = getattr(self, "ser", None)
        try:
            if ser is not None and getattr(ser, "is_open", False):
                ser.close()
        except Exception:
            pass

    def request_stop(self):
        if self._stop_requested:
            return

        self._stop_requested = True
        if self.session_export is not None and self.session_export.goodbye and not self.session_export.finished:
            # Only after a matched BYE_DONE. The existing 250 + 1000 ms
            # reader join covers the MCU's 1 s export and one 100 ms read.
            self._export_deadline = time.monotonic() + 1.0
            self._running = False
            return
        self._running = False

        try:
            self.requestInterruption()
        except Exception:
            pass

        try:
            ser = getattr(self, "ser", None)
            if ser is not None and hasattr(ser, "cancel_read"):
                ser.cancel_read()
        except Exception:
            pass

    def wait_for_stop(self, timeout_ms):
        wait_started = time.monotonic()
        try:
            stopped = (not self.isRunning()) or bool(self.wait(timeout_ms))
        except Exception:
            stopped = False
        wait_elapsed_ms = int((time.monotonic() - wait_started) * 1000)

        if stopped:
            close_started = time.monotonic()
            self._close_serial_port()
            close_elapsed_ms = int((time.monotonic() - close_started) * 1000)
            print(
                "LogReader stop timing: "
                f"wait={wait_elapsed_ms} ms, close={close_elapsed_ms} ms"
            )
        else:
            print(
                "LogReader stop timing: "
                f"wait timed out after {wait_elapsed_ms} ms (budget {timeout_ms} ms)"
            )
        return stopped

    def stop(self):
        self.request_stop()
        return self.wait_for_stop(READER_STOP_FALLBACK_WAIT_MS)

    def _record_message(self, text: str):
        level = None
        m = self._level_re.match(text)
        if m:
            level = m.group(1).upper()
            text  = m.group(2)
        entry = {"ts": time.time(), "monotonic_ns": time.monotonic_ns(), "text": text, "level": level}
        self.message_history.append(entry)
        self.messageReceived.emit(entry["text"])
        flash_event = parse_flash_safety_log_event(entry["text"])
        if flash_event is not None:
            self._flash_state = apply_flash_safety_log_event(self._flash_state, flash_event)
            self.flashStateChanged.emit(dict(self._flash_state))

class Command:
    """
    Represents a command to be sent to the machine.
    
    Attributes:
    command_number (int): The number of the command.
    command_type (str): The type of the command.
    param1: The first parameter of the command.
    param2: The second parameter of the command.
    param3: The third parameter of the command.
    handler (function, optional): The handler function for the command.
    kwargs (dict, optional): Additional keyword arguments for the handler function.
    """

    TAG_P1 = 0x01
    TAG_P2 = 0x02
    TAG_P3 = 0x03
    TAG_SEQ32 = 0x10

    def __init__(self, command_number, command_type, param1, param2, param3,
                 handler=None, kwargs=None, trace_metadata=None):
        self.command_number = int(command_number)
        self.seq8 = self.command_number & 0xFF
        self.command_type   = command_type
        self.command_code   = CMD_MAP[command_type]
        self.param1 = int(param1)
        self.param2 = int(param2)
        self.param3 = int(param3)
        self.tracked_dispense = command_type == "DISPENSE" and self.param3 != 0
        self.dispense_writer = None
        self.dispense_observer = None
        self.close_dispense_observation = None
        self.dispense_owner = None
        self.dispense_reader_generation = None
        self.dispense_received_ns = None
        self.dispense_drain_started_ns = None
        self.dispense_drain_failed = False
        self.dispense_conflict = None
        self.dispense_retired = False
        self.dispense_cleared = False
        self.dispense_result = None
        self.dispense_save_failed = False
        self.dispense_verified = False
        self.missing_receipts = 0

        # — build TLV payload —
        p = bytearray()
        # 1) cmd byte + seq
        p.append(self.command_code & 0xFF)
        p.append(self.seq8 & 0xFF)

        # SEQ32 TLV (little-endian)
        p.append(self.TAG_SEQ32); p.append(4)
        p.extend(struct.pack("<I", self.command_number & 0xFFFFFFFF))

        for tag, val in ((self.TAG_P1, self.param1),
                 (self.TAG_P2, self.param2),
                 (self.TAG_P3, self.param3)):
            p.append(tag)
            p.append(4)
            p.extend(struct.pack("<I", val & 0xFFFFFFFF))

        self.payload = bytes(p)
        if len(self.payload) > 255:
            raise ValueError("Payload length exceeds 255 bytes")

        # 2) wrap in header/CRC/footer
        self.header = bytes([START_BYTE, len(self.payload)])
        self.crc    = crc16_x25(self.payload)
        self.tail   = struct.pack("<H", self.crc)
        self.frame  = self.header + self.payload + self.tail

        # other metadata...
        self.status = "Added"
        self.timestamp = time.time()
        self.handler   = handler
        self.kwargs    = kwargs or {}
        self.trace_metadata = dict(trace_metadata or {})
        self.send_attempts = 0
        self.lifecycle_ns = {
            "queued": int(time.monotonic_ns()),
            "sent": None,
            "accepted": None,
            "executing": None,
            "completed": None,
            "canceled": None,
        }
        self.signal = f'<{command_type} {self.command_number} {param1},{param2},{param3}>'


    def mark_as_sent(self):
        self.status = "Sent"
        if self.lifecycle_ns["sent"] is None:
            self.lifecycle_ns["sent"] = int(time.monotonic_ns())
            return True
        return False

    def mark_as_accepted(self):
        if self.status in ("Completed", "Canceled"):
            return False
        self.status = "Accepted"
        if self.lifecycle_ns["accepted"] is None:
            self.lifecycle_ns["accepted"] = int(time.monotonic_ns())
            return True
        return False

    def mark_as_executing(self):
        if self.status in ("Completed", "Canceled"):
            return False
        self.status = "Executing"
        if self.lifecycle_ns["executing"] is None:
            self.lifecycle_ns["executing"] = int(time.monotonic_ns())
            return True
        return False

    def mark_as_completed(self):
        if self.status == "Canceled" or (self.tracked_dispense and not self.dispense_verified):
            return False
        self.status = "Completed"
        if self.lifecycle_ns["completed"] is None:
            self.lifecycle_ns["completed"] = int(time.monotonic_ns())
            self.execute_handler()
            return True
        return False

    def mark_as_canceled(self):
        self.status = "Canceled"
        if self.lifecycle_ns["canceled"] is None:
            self.lifecycle_ns["canceled"] = int(time.monotonic_ns())
            return True
        return False

    def reset_for_resend(self):
        if self.status in ("Completed", "Canceled"):
            return False
        self.status = "Added"
        self.lifecycle_ns["sent"] = None
        self.lifecycle_ns["accepted"] = None
        self.lifecycle_ns["executing"] = None
        return True

    def get_number(self):
        return self.command_number

    def get_command(self):
        return self.signal

    def get_timestamp(self):
        return self.timestamp

    def execute_handler(self):
        if self.handler is not None:
            self.handler(**self.kwargs)


class CommandQueue(QObject):
    """
    Represents a queue of commands to be sent to the machine.
    Uses deque to store the commands.
    Completed commands are transferred to the completed queue.
    """
    queue_updated = Signal()  # Signal to emit when the queue is updated
    commands_completed = Signal()  # Signal to emit when all commands are completed

    def __init__(self, event_callback=None):
        super().__init__()  # Initialize the QObject
        self.queue = deque()
        self.completed = deque()
        self.command_number = 0
        self.max_inflight_commands = 4  # Sliding-window size for accepted or pending-ack commands
        self._event_callback = event_callback
        self._empty_completion_emitted = True

    def _emit_command_event(self, command, event_name):
        if callable(self._event_callback):
            try:
                self._event_callback(command, str(event_name))
            except Exception:
                pass

    def add_command(self, command_type, param1, param2, param3, handler=None, kwargs=None, trace_metadata=None):
        """Add a command to the queue."""
        
        
        self.command_number += 1
        # print(f'type params: {self.command_number}-{command_type} {type(param1)} {type(param2)} {type(param3)}')
        #print(f'Adding command: {command_type} {param1} {param2} {param3}')
        command = Command(
            self.command_number,
            command_type,
            param1,
            param2,
            param3,
            handler,
            kwargs,
            trace_metadata=trace_metadata,
        )
        self.queue.append(command)
        self._empty_completion_emitted = False
        self._emit_command_event(command, "queued")
        return command

    def get_inflight_command_count(self):
        """Return the number of non-terminal commands currently occupying the transport window."""
        active_statuses = {"Sent", "Accepted", "Executing"}
        return len([command for command in self.queue if command.status in active_statuses])

    def get_next_command(self):
        """Return the next locally queued command if the sliding window has capacity."""
        if self.queue and self.get_inflight_command_count() < self.max_inflight_commands:
            for command in self.queue:
                if command.tracked_dispense and command.status not in ("Completed", "Canceled"):
                    if command.status != "Added" or not command.dispense_writer:
                        return None
                if command.status == "Added":
                    return command
        return None

    def _trim_terminal_commands(self):
        while self.queue and self.queue[0].status in {"Completed", "Canceled"}:
            completed_command = self.queue.popleft()
            self.completed.append(completed_command)
            if len(self.completed) > 100:
                self.completed.popleft()

    def mark_command_accepted(self, command_number):
        target = int(command_number or 0)
        for cmd in self.queue:
            if cmd.command_number == target:
                if cmd.mark_as_accepted():
                    self._emit_command_event(cmd, "accepted")
                break
        self._trim_terminal_commands()
        self.queue_updated.emit()

    def mark_for_resend_from(self, command_number):
        floor = int(command_number or 0)
        for cmd in self.queue:
            if cmd.command_number >= floor and cmd.status in {"Added", "Sent"}:
                if cmd.reset_for_resend():
                    self._emit_command_event(cmd, "requeued")
        self.queue_updated.emit()

    def mark_for_gap_repair(self, command_numbers):
        """Requeue retained nonterminal commands selected for ordered gap repair."""
        targets = {int(command_number) for command_number in command_numbers}
        for cmd in self.queue:
            if cmd.command_number in targets and cmd.status not in {"Completed", "Canceled"}:
                if cmd.reset_for_resend():
                    self._emit_command_event(cmd, "requeued")
        self.queue_updated.emit()

    def update_command_status(
        self,
        current_executing_command,
        last_completed_command,
        last_accepted_command=None,
        last_retired_command=None,
    ):
        if (
            current_executing_command is None
            and last_completed_command is None
            and last_accepted_command is None
            and last_retired_command is None
        ):
            return

        curr = int(current_executing_command or -1)
        last = int(last_completed_command  or -1)
        accepted = int(last_accepted_command if last_accepted_command is not None else last)
        retired = int(last_retired_command if last_retired_command is not None else last)

        for cmd in list(self.queue):
            if cmd.status in {"Added", "Sent"} and cmd.command_number <= accepted:
                if cmd.mark_as_accepted():
                    self._emit_command_event(cmd, "accepted")

        # A counter alone cannot cross an unverified dispense, even if a
        # cached model update or cancellation arrives ahead of its receipt.
        for cmd in self.queue:
            if cmd.tracked_dispense and not cmd.dispense_verified:
                last = min(last, cmd.command_number - 1)
                retired = min(retired, cmd.command_number - 1)
                break

        # 1) Complete everything <= last.
        for cmd in list(self.queue):
            if cmd.status in {"Sent", "Accepted", "Executing"} and cmd.command_number <= last:
                if cmd.mark_as_completed():
                    self._emit_command_event(cmd, "completed")

        # 2) Retire contiguous canceled commands after the completed frontier.
        for cmd in list(self.queue):
            if cmd.status in {"Sent", "Accepted", "Executing"} and last < cmd.command_number <= retired:
                if cmd.mark_as_canceled():
                    self._emit_command_event(cmd, "canceled")

        # 3) Optionally mark one accepted command in (last, curr] as executing.
        if curr >= 0 and curr > last:
            cand = None
            for cmd in self.queue:
                if cmd.status in {"Accepted", "Sent"} and last < cmd.command_number <= curr:
                    cand = cmd
                    break
            if cand:
                if cand.mark_as_executing():
                    self._emit_command_event(cand, "executing")

        self._trim_terminal_commands()

        if not self.queue and not self._empty_completion_emitted:
            self._empty_completion_emitted = True
            self.commands_completed.emit()

        self.queue_updated.emit()

    def clear_queue(self, *, reset_counter=True):
        """Clear queue state; keep the seq counter unless a whole transport session is being reset."""
        self.queue.clear()
        self.completed.clear()
        if reset_counter:
            self.command_number = 0
        self._empty_completion_emitted = True
        self.queue_updated.emit()

    def complete_confirmed_prefix_before_fault(self, through):
        """Reconcile only work actually sent, without announcing a successful drain."""
        for command in list(self.queue):
            if command.tracked_dispense and not command.dispense_verified:
                break
            if command.command_number > through or command.status == "Added":
                break
            if command.status in {"Sent", "Accepted", "Executing"}:
                if command.mark_as_completed():
                    self._emit_command_event(command, "completed")

    def cancel_nonterminal_commands(self):
        """Terminally cancel retained work without running success handlers."""
        canceled = 0
        for command in list(self.queue):
            if command.status in {"Completed", "Canceled"}:
                continue
            if command.mark_as_canceled():
                canceled += 1
                self._emit_command_event(command, "canceled")

        self._trim_terminal_commands()
        if canceled and not self.queue and not self._empty_completion_emitted:
            self._empty_completion_emitted = True
            self.commands_completed.emit()
        if canceled:
            self.queue_updated.emit()
        return canceled

@dataclass
class _DispenseReview:
    """Live proof for one already-held checkpoint. Never reconstructed from disk."""
    command: Command
    generation: str
    since_ns: int
    port: str | None
    phase: str = "active"
    ack_sequence: int | None = None
    ack_frame: int = 0
    idle_confirmed: bool = False


class Machine(QObject):
    """Send and receive board messages and own the command queue."""

    _pickup_guard = None

    @property
    def pickup_restricted(self):
        return self._pickup_guard is not None

    def restrict_to_pickup(self, must_stop, *, calibration=False, printing=False):
        """Bind before Connect. Resetting the connection cannot widen the session."""
        if (self._pickup_guard is not None or self._ever_transport_ready or self.ser is not None
                or self._transport_ready or self.command_queue.queue or must_stop()):
            raise ValueError("Pickup requires a fresh, disconnected app")
        self._pickup_guard = _PickupGuard(must_stop, calibration, printing)
        if self.droplet_camera is not None:
            if calibration:
                self._pickup_attempts = self.droplet_camera._pickup_attempts = deque(maxlen=8)
            self.droplet_camera._pickup_guard = self._pickup_guard
            self.droplet_camera._pickup_trigger = self._pickup_trigger
            self.droplet_camera._pickup_trigger_failed = self._pickup_guard.trigger_failed

    def pickup_imager_diagnostic(self):
        """Snapshot recent GPIO attempts without taking a camera or guard lock."""
        recent = tuple(getattr(self, "_pickup_attempts", ()))
        return {"attempts": [{"frame_reason": None, **row} for row in recent]} if recent else {}

    def pickup_click(self, action, click):
        guard = self._pickup_guard
        if guard.recovery:
            guard.refuse("ordinary action during recovery")
            raise ValueError(guard.failure)
        if action in ("apply", "start"):
            # Latch before entering a button's nested event loop, even on decline.
            if not guard.live():
                raise ValueError(guard.failure)
            if action == "apply" and self.pickup_calibrating and not guard.apply_attempted:
                guard.apply_attempted = True
            elif (action == "start" and guard.active == "array" and guard.array.before_start()
                  and guard.apply_attempted and not guard.start_attempted):
                guard.start_attempted = guard.starting = True
                guard.start_number = self.command_queue.command_number
                guard.start_position = dict(self.model.machine_model.get_current_position_dict_capital())
                try:
                    return click()
                finally:
                    guard.starting = False
            else:
                guard.refuse("unexpected " + action)
                raise ValueError(guard.failure)
            return click()
        if action not in ("pause", "resume"):
            return guard.click(action, click)
        array = guard.array
        if (not guard.live() or not array or array.control or not array.current()
                or not 0 < guard.writes.get("DISPENSE", 0) < 96
                or guard.writes.get(action.upper())
                or (self.operator_pause_held if action == "pause" else not self.pickup_array_paused())):
            guard.refuse("unexpected array control")
            raise ValueError(guard.failure)
        try:
            array.control = action.upper()
            click()
            if array.control or not guard.live():
                guard.refuse("array control not confirmed")
                raise ValueError(guard.failure)
        finally:
            array.control = None

    def begin_pickup_array(self, plan):
        guard = self._pickup_guard
        if (not guard.live() or guard.active or not guard.remaining or guard.remaining[0] != "array"
                or guard.settled != ["load"] or not guard.calibration["finished"] or not self.rack_idle()):
            guard.refuse("unverified array start")
            raise RuntimeError(guard.failure)
        guard.array = _Water96Array(self, plan)
        guard.active = guard.remaining.popleft()
        guard.frames.clear()

    def pickup_array_paused(self):
        guard = self._pickup_guard
        array = guard.array
        return bool(array and guard.live() and self._operator_pause and array.held_ns
                    and not self._operator_pause.resume_ns and array.current()
                    and not self._transport_fault_report and not self.regulator_motion_fault
                    and not self._pending_clear_request and not self._disconnect_in_progress
                    and self._transport_ready and self._reader_dispatch_ready()
                    and 0 <= time.monotonic_ns() - array.held_ns < self._mcu_response_timeout_ms * 1_000_000)

    def end_pickup_array(self):
        guard = self._pickup_guard
        array = guard.array
        if (not array or not guard.live() or not array.current() or not self.rack_idle()
                or not {"DEREGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_R"} <= array.setup
                or guard.writes.get("PAUSE") != 1 or guard.writes.get("RESUME") != 1
                or self.model.experiment_model.get_execution_plan_snapshot().state.value != "completed"):
            guard.refuse("incomplete Water96 array")
            raise RuntimeError(guard.failure)
        guard.active = guard.array = None
        guard.frames.clear()

    @property
    def pickup_calibrating(self):
        guard = self._pickup_guard
        return bool(guard and guard.active == "calibration" and guard.live())

    def begin_pickup_calibration(self):
        guard = self._pickup_guard
        if (not guard.live() or guard.active or not guard.remaining or guard.remaining[0] != "calibration"
                or guard.settled != ["load"] or not guard.frames or not self.rack_idle()):
            guard.refuse("imager position unverified")
            raise RuntimeError(guard.failure)
        guard.active = guard.remaining.popleft()
        guard.frames.clear()
        if guard.remaining[0] == "array":
            identity = self._pickup_session_identity()
            guard.recovery_trusted = lambda: self._pickup_recovery_trusted(identity)
            guard.experiment = self.model.experiment_model
            guard.prepared = guard.experiment.get_execution_plan_snapshot()
            guard.head = self.model.rack_model.get_gripper_printer_head()
            guard.head_id = guard.head.printer_head_id

    def _pickup_session_identity(self):
        return (self._transport_epoch, self._regulator_session, self.ser, self.reader,
                getattr(self.reader, "generation", None), self._rack_interruption,
                self.model.machine_model.get_motion_trust_epoch())

    def _pickup_recovery_trusted(self, identity):
        mm = self.model.machine_model
        return (self._pickup_session_identity() == identity and self._transport_ready
                and mm.is_connected() and mm.motors_are_enabled() and mm.motors_are_homed()
                and self.ser.is_open and not mm.paused and not mm.transport_paused
                and not self._sequence_pause and not self._pending_clear_request
                and not self._waiting_for_post_clear_status and not self._clear_unconfirmed
                and not self._disconnect_in_progress and not self._transport_fault_report
                and not self._flash_state.get("flash_fault_latched") and not self.regulator_motion_fault
                and not self._rack_blocked and not self._pending_dispense and not self._operator_pause
                and not self._queue_gap_repair and not self._command_queue_blocked_reason
                and self.get_xy_motion_recovery_state() == "idle")

    def fail_pickup_sweep(self, controller, sweep_rejection=None):
        """The UI found only invalid rows in this completed, unapplied sweep."""
        return self._fail_before_print(controller, preflight=False, sweep_rejection=sweep_rejection)

    def fail_pickup_preflight(self, controller):
        """The settings check rejected the held, calibrated Water head before Start."""
        return self._fail_before_print(controller, preflight=True)

    def pickup_start_refused(self, controller, blocker):
        """Fence a refused Start in the controller call, before any array dispatch."""
        guard = self._pickup_guard
        if (not guard or not guard.starting or not guard.start_attempted or not guard.live()
                or guard.active != "array" or guard.start_refusal or not guard.array.before_start()
                or controller is not guard.array.capture.controller or controller.machine is not self
                or controller._array_context or not guard.array.capture.unstarted
                or self.command_queue.queue or self.command_queue.command_number != guard.start_number
                or not isinstance(blocker, str) or not blocker.strip()):
            return False
        # Leave no active array command or replayable frame while the app waits
        # for a new idle report. The original Start attempt stays consumed.
        guard.active = "start_refused"
        guard.frames.clear()
        guard.start_refusal = dict(blocker=blocker, command_number=guard.start_number)
        guard.refused_at_ns = time.monotonic_ns()
        return True

    def pickup_start_rejected(self):
        guard = self._pickup_guard
        return bool(guard and guard.start_refusal and guard.active == "start_refused")

    def pickup_start_settled(self):
        return (self.pickup_start_rejected() and self.rack_idle()
                and self._idle_dispense_at_ns > self._pickup_guard.refused_at_ns)

    def fail_pickup_start(self, controller):
        """Recheck the refused click and unchanged execution before permitting cleanup."""
        return self._fail_before_print(controller, preflight=True, rejected_start=True)

    def _fail_before_print(self, controller, *, preflight, sweep_rejection=None, rejected_start=False):
        from AuthoritativeExecutionLoad import inspect_authoritative_execution
        from ExecutionPlanRevision import build_locked_revision
        from PrintHeadPreflight import SETTINGS_MISMATCH_OVERRIDE_CODES

        guard = self._pickup_guard
        try:
            expected = "start_refused" if rejected_start else "array" if preflight else "calibration"
            if (not guard.live() or guard.failure or not guard.recovery_trusted or not guard.recovery_trusted()
                    or guard.active != expected
                    or tuple(guard.remaining) != (("unload", "park") if preflight else ("array", "unload", "park"))
                    or guard.apply_attempted != preflight or guard.start_attempted != rejected_start
                    or guard.calibration["finished"] != preflight or not guard.calibration["droplets"]
                    or guard.settled != ["load"] or guard.imager_move or self._rack_transfer
                    or self._completing_dispense or self._dispense_review
                    or self._last_verified_dispense or self._last_cleared_dispense
                    or set(guard.writes).intersection(DISPENSE_COMMAND_TYPES | {"PAUSE", "RESUME"})
                    or controller.machine is not self or controller.model is not self.model
                    or controller.get_array_run_state() != "idle" or controller._array_context
                    or not controller._array_recovery_boundary() or controller._pending_capture_active()
                    or not self.model.calibration_manager.is_idle()):
                raise RuntimeError("Unsettled Water96 preprint boundary")
            if rejected_start and (guard.starting or not self.pickup_start_settled()
                    or self.command_queue.command_number != guard.start_number
                    or self.model.machine_model.get_current_position_dict_capital() != guard.start_position
                    or controller is not guard.array.capture.controller or not guard.array.capture.unstarted):
                raise RuntimeError("Unverified Water96 Start refusal")
            camera = self.droplet_camera.get_capture_state()
            mm = self.model.machine_model
            if (camera["cap_active"] or camera["worker_active"] or camera["worker_thread_alive"]
                    or guard.trigger_worker.is_alive() or not camera["cap_done"]
                    or not mm.regulating_print_pressure or not mm.regulating_refuel_pressure
                    or any(guard.writes.get(op, 0) - guard.writes.get(close, 0)
                           != int(not preflight or op.startswith("REGULATE_PRESSURE_"))
                           for close, op in guard.shutdown.items())):
                raise RuntimeError("Unverified Water96 camera or pressure state")
            experiment = self.model.experiment_model
            plan = experiment.get_execution_plan_snapshot()
            stock, = plan.stocks
            head = self.model.rack_model.get_gripper_printer_head()
            # Inspect disk without refreshing, activating or revising the live experiment.
            with open(experiment.experiment_file_path, encoding="utf-8") as design:
                saved = inspect_authoritative_execution(experiment.experiment_dir_path, json.load(design))
            resume = saved.resume
            if (experiment is not guard.experiment or experiment.get_execution_plan_sync_error()
                    or plan.plan_id != guard.prepared.plan_id or plan.lock_reason != "calibration_started"
                    or stock.stock_id != guard.prepared.stocks[0].stock_id
                    or stock.factor_name != "Water" or stock.printing_mode != "droplet" or len(plan.wells) != 96
                    or not head or head is not guard.head or head.get_stock_id() != stock.stock_id
                    or head.printer_head_id != guard.head_id or stock.printer_head_id not in (None, guard.head_id)
                    or self.model.rack_model.gripper_slot_number != 0 or head.get_current_volume() != 200
                    or not saved.valid or saved.plan != plan or saved.eligibility.status != "ready_to_start"
                    or not resume or resume.state != "clean" or resume.intents or resume.reviews
                    or resume.last_dispense or resume.active_stock_id or resume.printer_head_id):
                raise RuntimeError("Changed or used Water96 plan")
            if preflight:
                if (not guard.array or not guard.array.before_start() or not guard.camera_stopped
                        or camera["camera_started"] or camera["grabber_running"]):
                    raise RuntimeError("Water96 array already in use")
                progress = controller.get_loaded_array_control_state()
                imaging = controller.get_print_array_imaging_calibration_preflight()
                refuel = controller.get_print_array_refuel_check_preflight()
                record = saved.calibrations.records.get(stock.calibration_record_key)
                code = imaging.get("code")
                if (progress.get("stock_id") != stock.stock_id or progress.get("target_well_count") != 96
                        or progress.get("completed_well_count") != 0 or not record or record.phase != "sweep"
                        or imaging.get("record") != record.to_dict() or refuel.get("ok") is not True
                        or refuel.get("code") != "not_required"):
                    raise RuntimeError("Unexpected Water96 preflight result")
                if rejected_start:
                    if imaging.get("ok") is not True or code != "ok" or progress.get("state") != "not_started":
                        raise RuntimeError("Water96 settings or progress changed after Start refusal")
                    reason, code = "Start Array refused before dispatch", "start_refused"
                else:
                    if imaging.get("ok") is not False or code not in SETTINGS_MISMATCH_OVERRIDE_CODES:
                        raise RuntimeError("Unexpected Water96 preflight result")
                    reason = "array preflight rejected"
            else:
                state = self.model.calibration_manager.get_droplet_calibration_sequence_state()
                if (guard.array or guard.camera_stopped is not None or not camera["camera_started"]
                        or not camera["grabber_running"] or stock.calibration_record_key
                        or state.get("status") != "idle" or state.get("error_message")
                        or state.get("status_message") != "Droplet calibration sequence completed."
                        or plan != build_locked_revision(guard.prepared, reason="calibration_started",
                                                         timestamp_utc=plan.locked_at_utc)):
                    raise RuntimeError("Unexpected Water96 sweep state")
                sweep_rejection = deepcopy(sweep_rejection)
                guard.verify_sweep_rejection(self.model.calibration_manager, sweep_rejection)
                reason, code = "no eligible fresh measurement", "invalid_measurement"
            if not guard.live():
                raise RuntimeError(guard.failure)
        except Exception:
            guard.refuse("unverified preprint failure")
            raise
        with guard._failure_lock:
            if guard.failure:
                guard.recovery = None
                raise RuntimeError(guard.failure)
            guard.array = guard.active = guard.capture = None
            guard.frames.clear()
            trusted = guard.recovery_trusted
            guard.recovery_trusted = lambda: (trusted() and self.model.experiment_model is experiment
                                               and experiment.get_execution_plan_snapshot() is plan)
            guard.calibration_stopped = guard.preprint_failure = True
            guard.sweep_rejection = sweep_rejection
            guard.failure = "Water96 pickup stopped: " + reason
            guard.failed_at_ns = time.monotonic_ns()
            guard.recovery = "available"
        return code

    def pickup_cleanup_ready(self):
        """Require new idle status after the failure and after each cleanup leg."""
        guard = self._pickup_guard
        if not guard or not guard.recovery:
            return False
        if guard.must_stop() or not guard.recovery_trusted():
            return guard.refuse("recovery session changed")
        if (not self.rack_idle() or self._idle_dispense_at_ns <= guard.failed_at_ns
                or self.droplet_camera._capture_worker_active.is_set()):
            return False
        if guard.recovery == "available":
            return True
        if guard.cleanup_frontier != self._idle_dispense_frontier or len(guard.cleanup_reports) != 2:
            return False
        state = self.reader.receive_snapshot()
        oldest = min(guard.cleanup_reports.values())
        return (self._reader_dispatch_ready(require_empty_buffer=True, snapshot=state)
                and (state["last_rejection_ns"] or 0) < oldest
                and 0 <= time.monotonic_ns() - oldest < self._mcu_response_timeout_ms * 1_000_000)

    def begin_pickup_cleanup(self):
        guard = self._pickup_guard
        if guard.recovery != "available" or not self.pickup_cleanup_ready():
            guard.refuse("unverified imager cleanup")
            raise RuntimeError(guard.failure)
        guard.capture = None
        guard.frames.clear()
        if guard.remaining[0] == "array":
            guard.remaining.popleft()  # Forfeit the array permanently.
        guard.active = guard.recovery = "cleanup"

    def end_pickup_cleanup(self):
        guard = self._pickup_guard
        if (guard.recovery != "cleanup" or not guard.camera_stopped or not self.pickup_cleanup_ready()
                or not all(guard.balanced(op, close) for close, op in guard.shutdown.items())):
            guard.refuse("incomplete imager cleanup")
            raise RuntimeError(guard.failure)
        guard.active = None
        guard.recovery = "unload"

    def stop_pickup_calibration(self):
        guard = self._pickup_guard
        if guard.recovery == "cleanup" and not guard.calibration_stopped and guard.live():
            # Trigger and ordinary writes are already fenced. Permit one Stop.
            guard.calibration_stopped = True
        else:
            self.stop_pickup("calibration_stop")

    def pickup_recovery_click(self, action, click):
        """The attended driver authorizes each leg separately via its existing button."""
        guard = self._pickup_guard
        try:
            if (action not in ("unload", "park") or guard.recovery != action
                    or not self.pickup_cleanup_ready()):
                raise ValueError("Recovery leg not authorized")
            before = self.command_queue.command_number
            guard.click(action, click)
            if (not guard.live() or self.command_queue.command_number == before
                    or (action == "park" and guard.recovery_park != "queued")):
                raise RuntimeError("Unconfirmed recovery action")
            guard.recovery = "park" if action == "unload" else "done"
        except Exception:
            guard.refuse("recovery action refused")
            raise

    def _pickup_trigger(self, request_id, count, epoch):
        guard = self._pickup_guard
        if (not self.pickup_calibrating or guard.apply_attempted or request_id is None
                or guard.capture != (request_id, count, epoch)
                or epoch != self._transport_epoch or count != self._confirmed_imaging_droplet_count
                or self._operator_pause or self._tx_paused or self._disconnect_in_progress
                or not self._transport_ready or self._transport_fault_report or self.regulator_motion_fault
                or self._flash_state.get("flash_fault_latched")
                or guard.balanced("START_READ_CAMERA", "STOP_READ_CAMERA")
                or guard.balanced("ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE")
                or guard.balanced("REGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_P")
                or guard.balanced("REGULATE_PRESSURE_R", "DEREGULATE_PRESSURE_R")):
            guard.refuse("unapproved imager trigger")
            raise RuntimeError(guard.failure)
        guard.calibration["triggers"] += 1
        guard.calibration["droplets"] += count
        if guard.sweep_point is not None:
            guard.sweep_captures.add(guard.sweep_point)
        camera = self.droplet_camera
        guard.trigger_worker = threading.current_thread()
        guard.camera_identity = (camera, camera.camera, camera._grab_thread,
                                 camera._get_current_capture_backend(), camera._capture_generation)

    def end_pickup_calibration(self):
        guard = self._pickup_guard
        # The dialog can continue closing after a host camera error. Allow
        # deregulation, but never admit array setup on device counters alone.
        if "array" in guard.remaining and (not guard.apply_attempted or guard.camera_stopped is not True):
            guard.refuse("unverified Apply or host camera shutdown")
            raise RuntimeError(guard.failure)
        if (not self.pickup_calibrating or not self.rack_idle() or not guard.calibration["droplets"]
                or not guard.balanced("START_READ_CAMERA", "STOP_READ_CAMERA")
                or not guard.balanced("ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE")
                or not guard.balanced("REGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_P")
                or not guard.balanced("REGULATE_PRESSURE_R", "DEREGULATE_PRESSURE_R")
                or self._flash_state.get("flash_fault_latched")):
            guard.refuse("incomplete imager calibration")
            raise RuntimeError(guard.failure)
        guard.active = guard.capture = None
        guard.frames.clear()
        guard.calibration["finished"] = True

    def stop_pickup(self, reason):
        """Fence callbacks and any queued suffix before reporting the UI failure."""
        self._pickup_guard.refuse(reason)
        transfer = self._rack_transfer
        if transfer and transfer.published:
            # The caller reports this failure. Avoid a second modal dialog
            # inside the original confirmation while requesting Pause/Clear.
            transfer.abort(reason)
            transfer.controller._stop_rack_prefix(transfer)
        elif (self._transport_ready and not self._disconnect_in_progress
              and (self._pickup_guard.array is not None or not self.operator_pause_held)
              and self.command_queue.queue and (self._pickup_guard.calibration is not None
                  or any(cmd.command_type in FULL_HOME_STEPS for cmd in self.command_queue.queue))):
            # The array's local pause latch also spans lost Pause and pending
            # Resume. Reassert Pause for outstanding work, without assuming standstill.
            if not self.pause_commands():
                raise RuntimeError("Could not request protective Pause")

    def pickup_evidence(self):
        guard = self._pickup_guard
        with guard._failure_lock:
            evidence = dict(failure=guard.failure, writes=dict(guard.writes), settled=list(guard.settled))
            if guard.recovery:
                evidence["recovery"] = guard.recovery
                evidence["camera_stopped"] = guard.camera_stopped is True
            if guard.preprint_failure:
                evidence.update(apply_attempted=guard.apply_attempted, start_attempted=guard.start_attempted)
            if guard.start_refusal:
                evidence["start_refusal"] = dict(guard.start_refusal)
            if guard.sweep_rejection:
                evidence["sweep_rejection"] = deepcopy(guard.sweep_rejection)
        if guard.calibration is not None:
            evidence["calibration"] = dict(guard.calibration)
        return evidence

    status_updated = Signal(dict)  # Signal to emit status updates
    command_sent = Signal(dict)    # Signal to emit when a command is sent
    error_occurred = Signal(str)   # Signal to emit errors
    homing_completed = Signal()    # Signal to emit when homing is completed
    gripper_open = Signal()      # Signal to emit when the gripper is opened
    gripper_closed = Signal()    # Signal to emit when the gripper is closed
    gripper_on_signal = Signal()        # Signal to emit when the gripper is turned on
    gripper_off_signal = Signal()       # Signal to emit when the gripper is turned off
    disconnect_complete_signal = Signal()  # Signal to stop timers
    machine_connected_signal = Signal(bool)  # Signal to emit when the machine is connected
    reset_report_received = Signal(dict)
    serial_connection_lost = Signal(dict)
    transport_faulted = Signal(dict)
    dispense_recovery_changed = Signal()
    regulator_motion_faulted = Signal(dict)
    regulator_recovery_changed = Signal(str)
    xy_motion_faulted = Signal(dict)
    xy_motion_recovery_state_changed = Signal(str)
    all_calibration_droplets_printed = Signal()  # Signal to emit when all calibration droplets are printed
    require_gripper_confirmation = Signal(str)   # "OPEN" or "CLOSE"
    log_message_received = Signal(str)  # Signal to emit when a log message is received
    flash_state_updated = Signal(object)
    ejection_command_event = Signal(object)
    imaging_ejection_event = Signal(object)

    def __init__(
        self,
        model,
        profile: HardwareProfile = CURRENT_PROFILE,
        serial_factory=serial.Serial,
        *,
        black_box_log_dir=None,
        refuel_camera_factory=None,
        droplet_camera_factory=None,
        log_reader_factory=None,
        machine_log_port=None,
        serial_identity_resolver=resolve_preferred_usb_serial_port,
    ):
        super().__init__()
        self.model = model
        self.profile = profile
        self._serial_factory = serial_factory
        self._refuel_camera_factory = refuel_camera_factory or RefuelCamera
        self._droplet_camera_factory = droplet_camera_factory or DropletCamera
        self._log_reader_factory = log_reader_factory
        self._machine_log_port = machine_log_port
        self._machine_log_identity = None
        self._serial_identity_resolver = serial_identity_resolver
        self._last_log_start_error = ""
        self._transport_epoch = 0
        self._confirmed_imaging_droplet_count = None
        self._last_acknowledged_imaging_ejection = None

        self.balance_droplets = []   # <-- for legacy Balance simulation queue

        self.command_queue = CommandQueue(event_callback=self._record_command_event)
        self.baud = 115200  # Default baud rate for serial communication
        # RX ownership invariant: after begin_reader_thread(), SerialReader is the
        # only component allowed to consume or discard bytes from the main port.
        # Machine-side code may write frames, but must not flush the live RX path.
        self.ser = None
        self.port = None
        self.reader = None
        self.black_box_recorder = HostBlackBoxRecorder(log_dir=black_box_log_dir)
        self._last_black_box_log_result = None
        self._pre_reset_mcu_log_history = None
        self.evidence = ConnectionEvidence()
        self._expected_serial_reader_stop_reason = None
        self._handling_unclean_serial_loss = False
        
        self.fss = 13107
        self.psi_offset = 1638
        self.psi_max = 15

        self.execution_timer = None
        self.execution_interval_ms = 90
        self.sent_command = None
        self._last_reset_report = None
        self._flash_state = default_flash_safety_state()
        self.status_history = deque(maxlen=512)
        self._status_sample_count = 0
        self.command_event_history = deque(maxlen=512)
        self._settings_trace_requests = {}
        self._latest_status_sample = None

        # ack_code -> {"timer": QTimer, "ok": callable, "to": callable}
        self._pending_acks = {}
        self._diagnostic_pending = None
        self._control_seq_base = 0x80000000
        self._next_ctl_seq32 = self._control_seq_base
        self._transport_capabilities = 0
        self._transport_ready = False
        self._disconnect_in_progress = False
        self._queue_ack_timeout_ms = 200
        self._queue_ack_max_retries = 3
        self._queue_gap_repair = None
        self._mcu_response_timeout_ms = 2500
        self._mcu_response_check_interval_ms = 250
        self._last_mcu_rx_monotonic_ns = None
        self._last_mcu_rx_kind = None
        self._last_mcu_processed_rx_ns = None
        self._transport_ready_monotonic_ns = None
        self._mcu_unresponsive_reported = False
        self._handling_mcu_unresponsive = False
        self._last_mcu_watchdog_check_ns = None
        self._mcu_delivery_delay_reported = False
        self._command_queue_blocked_reason = None
        self._transport_fault_report = None
        self._xy_motion_fault_report = None
        self._xy_motion_fault_key = None
        self._xy_motion_recovery_state = "idle"
        self.regulator_motion_fault = None
        self.regulator_recovery_state = "idle"
        self._regulator_session = 0
        self._rack_transfer = None
        self._rack_blocked = False
        self._rack_interruption = 0
        self._rack_countdown = False
        self._idle_dispense_frontier = None
        self._idle_dispense_at_ns = 0
        self._pending_dispense = None
        self._completing_dispense = None
        self._last_verified_dispense = None
        self._last_cleared_dispense = None
        self._dispense_review = None
        self._regulator_receipt = None
        self._regulator_clear_counters = None
        self._regulator_request = None
        self._regulator_timer = QTimer(self)
        self._regulator_timer.setSingleShot(True)
        self._regulator_timer.timeout.connect(self._regulator_recovery_timeout)
        self._xy_rehome_batch_queuing = False
        self._xy_rehome_batch_index = 0
        self._xy_rehome_command_numbers = set()
        self._awaiting_first_status_after_hello = False
        self._ever_transport_ready = False
        self._hello_connection_phase = HOST_CONNECTION_PHASE_ESTABLISHED
        self._pause_after_ack_timeout_ms = 1000
        self._pause_after_confirm_timeout_ms = 2500
        self._pending_pause_after_requests = {}
        self._operator_pause = None
        self._deferred_array_stop = None
        self._pending_clear_request = None

        self._connection_attempts = 0
        self._tx_mutex = QMutex()
        self._tx_paused = False
        self._sequence_pause = False  # blocks TX during UI countdowns

        self.execution_timer = QTimer(self)
        self.execution_timer.timeout.connect(self.pump_send_queue)
        self._mcu_response_timer = QTimer(self)
        self._mcu_response_timer.setInterval(self._mcu_response_check_interval_ms)
        self._mcu_response_timer.timeout.connect(self._check_mcu_response_health)
        self._session_recovery_in_progress = False
        self._waiting_for_post_clear_status = False
        self._clear_unconfirmed = False
        self._session_accepted = 0
        self._session_sent = 0

        # --- Gripper confirmation gate ---
        # Start with confirmation required so the very first open/close pops the dialog.
        self._gripper_ack_required = True
        # self._blocked_gripper_command = None

        self._gripper_idle_timer = QTimer(self)
        self._gripper_idle_timer.setSingleShot(True)
        self._gripper_idle_timer.timeout.connect(self._on_gripper_idle_timeout)

        # When the gripper actually moves (command completes), if the gate is *not* set,
        # reset the 10-minute idle timer.
        self.gripper_open.connect(self._on_gripper_moved)
        self.gripper_closed.connect(self._on_gripper_moved)

        # Clean-up when disconnected
        self.disconnect_complete_signal.connect(self._on_disconnect_reset_gripper_timer)

        # Cameras (ONLY if profile supports)
        if self.profile.has_refuel_camera:
            try:
                self.refuel_camera = self._refuel_camera_factory()
            except Exception as e:
                print(f"Error initializing refuel camera: {e}")
                self.refuel_camera = NullCamera()
        else:
            self.refuel_camera = NullCamera()

        if self.profile.has_droplet_camera:
            try:
                self.droplet_camera = self._droplet_camera_factory()
            except Exception as e:
                print(f"Error initializing droplet camera: {e}")
                self.droplet_camera = NullCamera()
        else:
            self.droplet_camera = NullCamera()

        imaging_signal = getattr(self.droplet_camera, "imaging_ejection_event", None)
        if imaging_signal is not None:
            imaging_signal.connect(self._on_camera_imaging_ejection_event)

        self.log_reader = None

        # try:
        #     self.refuel_camera = RefuelCamera()
        # except Exception as e:
        #     print(f'Error initializing refuel camera: {e}')
        #     self.refuel_camera = None

        # try:
        #     self.droplet_camera = DropletCamera()
        # except Exception as e:
        #     print(f'Error initializing droplet camera: {e}')
        #     self.droplet_camera = None

    def _diagnostics_available(self):
        capture = getattr(self, "_telemetry_capture", None)
        export = getattr(capture, "session_export", None)
        if export is None or not self._transport_capabilities & TRANSPORT_CAP_DIAGNOSTICS:
            return False
        from tools.qualification.hil.diagnostic_snapshots import M56_IMAGE

        guard = self._pickup_guard
        return (export.image == M56_IMAGE and callable(getattr(capture, "diagnostics_expired", None))
                and not capture.diagnostics_expired()
                and self._transport_ready and self._regulator_session and not self._disconnect_in_progress
                and not self._transport_fault_report and not self._session_recovery_in_progress
                and not self._pending_clear_request and not self._waiting_for_post_clear_status
                and not self._clear_unconfirmed and not self._awaiting_first_status_after_hello
                and not (guard and (guard.failure or guard.recovery or guard.must_stop())))

    def request_diagnostics(self, stage, *, full=True, reset=False):
        """Send once on the Qt thread. No queue entry, ACK wait or retry."""
        try:
            if self._diagnostic_pending is not None or not self._diagnostics_available():
                return False
        except Exception:
            return False
        mode = "reset" if reset else "full" if full else "light"
        seq = self._alloc_ctl_seq32()
        pending = (self._transport_epoch, seq, time.monotonic() + 0.75)
        self._diagnostic_pending = pending
        observe_telemetry(self, "diagnostic_request", {
            "epoch": pending[0], "sequence": seq, "stage": stage, "mode": mode,
        })
        guard = self._pickup_guard
        try:
            if mode != "light" and not self.rack_idle():
                self._finish_diagnostic(pending, "unavailable")
                return False
            frame = build_frame(RESET_DIAGNOSTICS if reset else GET_DIAGNOSTICS, seq,
                                p1=self._regulator_session, p2=int(mode == "full"))
            if guard:
                guard.diagnostic_frame = frame
            self._write_frame(frame)
            QtCore.QTimer.singleShot(750, lambda: self._finish_diagnostic(pending, "timeout"))
            return True
        except Exception:
            self._finish_diagnostic(pending, "unavailable")
            return False
        finally:
            if guard:
                guard.diagnostic_frame = None

    def _finish_diagnostic(self, pending, result):
        if pending is not self._diagnostic_pending:
            return
        self._diagnostic_pending = None
        epoch, seq, deadline = pending
        try:
            if epoch != self._transport_epoch or not self._diagnostics_available():
                result = "unavailable"
            elif time.monotonic() >= deadline and result in ("accepted", "busy"):
                result = "timeout"
        except Exception:
            result = "unavailable"
        observe_telemetry(self, "diagnostic_ack", {"epoch": epoch, "sequence": seq, "result": result})

    def _alloc_ctl_seq32(self) -> int:
        n = self._next_ctl_seq32
        if self._next_ctl_seq32 >= 0xFFFFFFFF:
            self._next_ctl_seq32 = self._control_seq_base
        else:
            self._next_ctl_seq32 = (self._next_ctl_seq32 + 1) & 0xFFFFFFFF
        return n
    
    @staticmethod
    def _ack_key(ack_code: int, seq32: int | None, seq8: int | None = None):
        """
        Prefer SEQ32 if present; otherwise fall back to seq8.
        Use -1 when missing to keep a stable tuple key type.
        """
        if seq32 is not None:
            return (ack_code, int(seq32), -1)
        if seq8 is not None:
            return (ack_code, -1, int(seq8))
        return (ack_code, -1, -1)  # last-ditch fallback

    def _begin_evidence_generation(self, generation):
        if self.evidence.current["generation"] and self.log_reader is not None:
            old = self._capture_mcu_log_history(self.log_reader, "reader_replaced")
            if old["entries"]:
                self._pre_reset_mcu_log_history = old
        self.evidence.begin(generation)
        self.black_box_recorder.generation = generation
        # No callback, watchdog check or connection grace has occurred yet
        # for this reader. HELLO establishes the usual grace period.
        self._last_mcu_rx_monotonic_ns = None
        self._last_mcu_rx_kind = None
        self._last_mcu_processed_rx_ns = None
        self._transport_ready_monotonic_ns = None
        self._last_mcu_watchdog_check_ns = None
        self._last_black_box_log_result = None
        self._last_reset_report = None

    def _record_black_box_event(self, kind, payload=None):
        # The watchdog records its own primary event before emitting loss.
        reader_loss = (kind == "serial_connection_lost" and isinstance(payload, dict)
                       and payload.get("black_box_reason") == "serial_reader_stopped")
        if getattr(self, "_telemetry_capture", None) is not None and (reader_loss or kind in {
            "transport_fault_reported", "mcu_unresponsive", "mcu_frame_delivery_delayed",
            "reset_report", "gantry_motion_failure_reported", "regulator_motion_failure", "dispense_conflict",
        }):
            source = payload if isinstance(payload, dict) else {}
            fields = {"epoch": self._transport_epoch, "event": kind}
            for key in (
                "fault_code", "reason", "trigger_reason", "failed_command_number", "command_number", "command_type",
                "last_frame_age_ms", "main_thread_frame_age_ms", "timeout_ms", "queue_depth",
                "reset_flags_raw", "reset_cause", "last_fault", "active_command",
            ):
                value = _attempt_value(source.get(key))
                if value is not None:
                    fields[key] = value
            # Delayed receipt can coincide with a UI heartbeat stall. Retain
            # this observation without counting it as a second heartbeat stall.
            observe_telemetry(self, "status_delay" if kind == "mcu_frame_delivery_delayed" else "fault", fields)
        recorder = getattr(self, "black_box_recorder", None)
        if recorder is None:
            return None
        try:
            return recorder.record(kind, payload or {})
        except Exception as exc:
            print(f"Black-box event record failed: {exc}")
            return None

    def _mark_mcu_rx(self, frame_kind, received_ns=None):
        self._last_mcu_rx_monotonic_ns = int(time.monotonic_ns())
        self._last_mcu_rx_kind = str(frame_kind or "frame")
        self._last_mcu_processed_rx_ns = (
            int(received_ns) if received_ns is not None else self._last_mcu_rx_monotonic_ns
        )

    def _last_mcu_rx_age_ms(self, now_ns=None):
        return self._mcu_response_observation(now_ns)["last_frame_age_ms"]

    def _mcu_response_observation(self, now_ns=None):
        """Separate reception from GUI delivery; queued old frames aren't new RX."""
        if now_ns is None:
            now_ns = int(time.monotonic_ns())
        def age(timestamp):
            return (max(0.0, (now_ns - timestamp) / 1_000_000.0)
                    if timestamp is not None else None)
        delivered_ns = getattr(self, "_last_mcu_rx_monotonic_ns", None)
        reader = getattr(self, "reader", None)
        snapshot = None
        if isinstance(reader, SerialReader) and reader.ser is getattr(self, "ser", None):
            snapshot = reader.receive_snapshot()
        if snapshot is not None:
            # The connection grace period is the only fallback for a real reader.
            # Main-thread callbacks may represent stale, buffered traffic.
            last_ns = snapshot["monotonic_ns"]
            ready_ns = getattr(self, "_transport_ready_monotonic_ns", None)
            if ready_ns is not None and (last_ns is None or last_ns < ready_ns):
                last_ns = ready_ns
            kind = snapshot["kind"]
        else:
            last_ns = delivered_ns or getattr(self, "_transport_ready_monotonic_ns", None)
            kind = getattr(self, "_last_mcu_rx_kind", None)
        heartbeat = getattr(QApplication.instance(), "_labcraft_ui_heartbeat", {})
        heartbeat_ns = heartbeat.get("last", None)
        processed_ns = getattr(self, "_last_mcu_processed_rx_ns", None)
        receive = snapshot or {}
        started, returned = receive.get("read_started_ns"), receive.get("read_returned_ns")
        reading = started is not None and (returned is None or started > returned)
        return {
            "reader_last_return_age_ms": age(returned),
            "reader_in_read_ms": age(started) if reading else None,
            "raw_input_age_ms": age(receive.get("last_raw_ns")),
            "validated_frame_age_ms": age(receive.get("monotonic_ns")),
            "decoder_rejection_age_ms": age(receive.get("last_rejection_ns")),
            "pending_callbacks": (snapshot["frame_count"] - snapshot["processed_count"]
                                  if snapshot is not None else None),
            "last_callback_lag_ms": (max(0, delivered_ns - processed_ns) / 1e6
                                     if delivered_ns is not None and processed_ns is not None else None),
            "receive_source": "serial_reader" if snapshot is not None else "callback",
            "reader_receive": snapshot,
            "last_frame_monotonic_ns": last_ns,
            "last_frame_kind": kind,
            "last_frame_age_ms": age(last_ns),
            "main_thread_frame_age_ms": age(delivered_ns),
            "processed_frame_receive_age_ms": age(processed_ns),
            "qt_heartbeat_age_ms": age(int(heartbeat_ns * 1e9)) if heartbeat_ns is not None else None,
            "watchdog_check_gap_ms": age(getattr(self, "_last_mcu_watchdog_check_ns", None)),
        }

    def _start_mcu_response_watchdog(self):
        now_ns = int(time.monotonic_ns())
        self._transport_ready_monotonic_ns = now_ns
        if self._last_mcu_rx_monotonic_ns is None:
            self._last_mcu_rx_monotonic_ns = now_ns
            self._last_mcu_rx_kind = "transport_ready"
        self._mcu_unresponsive_reported = False
        self._last_mcu_watchdog_check_ns = now_ns
        self._mcu_delivery_delay_reported = False
        timer = getattr(self, "_mcu_response_timer", None)
        if timer is not None:
            try:
                timer.start(self._mcu_response_check_interval_ms)
            except TypeError:
                timer.start()

    def _stop_mcu_response_watchdog(self):
        timer = getattr(self, "_mcu_response_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass

    def _check_mcu_response_health(self, now_ns=None):
        if not getattr(self, "_transport_ready", False):
            return
        if getattr(self, "_mcu_unresponsive_reported", False):
            return
        ser = getattr(self, "ser", None)
        if ser is None or not getattr(ser, "is_open", False):
            return

        if now_ns is None:
            now_ns = int(time.monotonic_ns())
        observation = self._mcu_response_observation(now_ns)
        self._last_mcu_watchdog_check_ns = now_ns
        age_ms = observation["last_frame_age_ms"]
        if age_ms is None:
            return
        timeout_ms = int(getattr(self, "_mcu_response_timeout_ms", 2500) or 2500)
        if age_ms < timeout_ms:
            delayed = (observation["main_thread_frame_age_ms"] or 0) >= timeout_ms
            if delayed and not self._mcu_delivery_delay_reported:
                self._record_black_box_event("mcu_frame_delivery_delayed", observation)
            self._mcu_delivery_delay_reported = delayed
            return

        self._handle_mcu_unresponsive(
            "no_mcu_frames",
            {
                **observation,
                "last_frame_age_ms": round(age_ms, 3),
                "timeout_ms": timeout_ms,
            },
        )

    def _ack_key_for_output(self, key):
        try:
            ack_code, seq32, seq8 = key
        except Exception:
            return {"raw": str(key)}

        seq32 = self._coerce_optional_int(seq32)
        seq8 = self._coerce_optional_int(seq8)
        return {
            "ack_cmd": self._coerce_optional_int(ack_code),
            "seq32": None if seq32 == -1 else seq32,
            "seq8": None if seq8 == -1 else seq8,
        }

    def _ack_event_payload(self, ack, *, matched_pending, handler=None, ignored_control_ack=False):
        ack = dict(ack or {})
        payload = {
            "ack_cmd": self._coerce_optional_int(ack.get("ack_cmd")),
            "seq8": self._coerce_optional_int(ack.get("seq8")),
            "seq32": self._coerce_optional_int(ack.get("seq32")),
            "ack_result": ack.get("ack_result"),
            "expected_seq32": self._coerce_optional_int(ack.get("expected_seq32")),
            "capabilities": self._coerce_optional_int(ack.get("capabilities")),
            "matched_pending": bool(matched_pending),
            "ignored_control_ack": bool(ignored_control_ack),
        }
        if handler:
            payload["handler"] = str(handler)
        return payload

    def _compact_command_for_black_box(self, command):
        return {
            "command_number": self._coerce_optional_int(getattr(command, "command_number", None)),
            "command_type": str(getattr(command, "command_type", "") or ""),
            "status": str(getattr(command, "status", "") or ""),
            "param1": self._coerce_optional_int(getattr(command, "param1", None)),
            "param2": self._coerce_optional_int(getattr(command, "param2", None)),
            "param3": self._coerce_optional_int(getattr(command, "param3", None)),
            "send_attempts": self._coerce_optional_int(getattr(command, "send_attempts", None)),
        }

    def _status_sample_for_black_box(self, sample):
        sample = dict(sample or {})
        out = self._status_sample_for_output(sample)
        out["monotonic_ns"] = self._coerce_optional_int(sample.get("monotonic_ns"))
        return out

    def _queue_gap_repair_for_output(self):
        state = getattr(self, "_queue_gap_repair", None)
        if not state:
            return None
        return {
            "origin_seq32": self._coerce_optional_int(state.get("origin_seq32")),
            "cursor_seq32": self._coerce_optional_int(state.get("cursor_seq32")),
            "high_water_seq32": self._coerce_optional_int(state.get("high_water_seq32")),
            "repair_seq32s": [int(seq32) for seq32 in state.get("repair_seq32s", [])],
            "attempts_by_seq32": {
                str(seq32): int(attempts)
                for seq32, attempts in state.get("attempts_by_seq32", {}).items()
            },
        }

    def _black_box_transport_state(self):
        queue = getattr(getattr(self, "command_queue", None), "queue", [])
        completed = getattr(getattr(self, "command_queue", None), "completed", [])
        pending_acks = getattr(self, "_pending_acks", {})
        observation = self._mcu_response_observation()
        last_rx_age = observation["last_frame_age_ms"]
        return {
            "port": getattr(self, "port", None),
            "serial_open": bool(getattr(getattr(self, "ser", None), "is_open", False)),
            "profile": str(getattr(getattr(self, "profile", None), "name", "") or ""),
            "transport_ready": bool(getattr(self, "_transport_ready", False)),
            "tx_paused": bool(getattr(self, "_tx_paused", False)),
            "sequence_pause": bool(getattr(self, "_sequence_pause", False)),
            "session_recovery_in_progress": bool(getattr(self, "_session_recovery_in_progress", False)),
            "waiting_for_post_clear_status": bool(getattr(self, "_waiting_for_post_clear_status", False)),
            "queue_gap_repair": self._queue_gap_repair_for_output(),
            "transport_fault_active": bool(getattr(self, "_transport_fault_report", None)),
            "transport_fault_code": str(
                (getattr(self, "_transport_fault_report", None) or {}).get("fault_code") or ""
            ),
            "xy_motion_recovery_state": self.get_xy_motion_recovery_state(),
            "xy_motion_fault_active": bool(getattr(self, "_xy_motion_fault_report", None)),
            "pending_ack_count": len(pending_acks),
            "pending_ack_keys": [self._ack_key_for_output(key) for key in list(pending_acks.keys())],
            "command_queue_depth": len(queue),
            "completed_command_count": len(completed),
            "latest_status": self._status_sample_for_black_box(getattr(self, "_latest_status_sample", {}) or {}),
            "last_mcu_rx_kind": observation["last_frame_kind"],
            "last_mcu_rx_monotonic_ns": observation["last_frame_monotonic_ns"],
            "last_mcu_rx_age_ms": round(last_rx_age, 3) if last_rx_age is not None else None,
            "mcu_response_timeout_ms": self._coerce_optional_int(getattr(self, "_mcu_response_timeout_ms", None)),
            "mcu_unresponsive_reported": bool(getattr(self, "_mcu_unresponsive_reported", False)),
            "response_observation": observation,
        }

    def _build_black_box_snapshot(self, reason, trigger=None):
        recorder = getattr(self, "black_box_recorder", None)
        queue = getattr(getattr(self, "command_queue", None), "queue", [])
        completed = getattr(getattr(self, "command_queue", None), "completed", [])
        incident = self.evidence.describe(reason)
        start = incident["connection"].get("start", {}).get("monotonic_ns", 0)

        def current(item, field="monotonic_ns"):
            return (item.get(field) or 0) >= start

        stall = dict(getattr(QApplication.instance(), "_labcraft_ui_heartbeat", {}).get("last_stall") or {})
        logs = self._mcu_log_history_for_snapshot(reason)
        retained = dict(self._pre_reset_mcu_log_history or {})
        if retained:
            retained.update(source="pre_reset_log_reader", stale=True)
        transport = self._black_box_transport_state()
        if not current(transport["latest_status"]):
            transport["latest_status"] = None
        try:
            execution = execution_evidence(self)
        except Exception as exc:
            execution = {"error": type(exc).__name__}
        status = getattr(self, "status_history", ())
        commands = getattr(self, "command_event_history", ())
        events = recorder.recent_events() if recorder is not None else []
        fault = dict(getattr(self, "regulator_motion_fault", None) or {})
        incident.update(
            execution=execution, regulator={
                "state": self.regulator_recovery_state, "session": self._regulator_session,
                "fault": fault or None,
                "fault_generation": getattr(self, "_fault_generation", None) if fault else None,
                "retained": bool(fault and (getattr(self, "_fault_generation", None)
                                           != self.evidence.current["generation"]
                                           or fault.get("current_session") is False)),
            },
            gaps={
                "current_log_missing": not bool(logs.get("entries")),
                "current_log_truncated": logs.get("possibly_truncated"),
                "retained_log_missing": not bool(retained.get("entries")),
                "reader_counters_missing": transport["response_observation"].get("reader_receive") is None,
                "validated_traffic_missing": transport["response_observation"].get("validated_frame_age_ms") is None,
                "ui_heartbeat_missing": transport["response_observation"].get("qt_heartbeat_age_ms") is None,
                "reset_report_missing": self._last_reset_report is None,
                "receipt_missing": bool(execution.get("pending") and not execution.get("receipt")),
                "calibration_reference_missing": bool(execution.get("pending") and not execution.get("calibration_ref")),
                "connection_unknown": not incident["connection"]["generation"],
                "status_missing": not bool(transport["latest_status"]),
                "previous_ui_stall_excluded": bool(stall and not current(stall)),
                "command_list_truncated": len(queue) > 64 or len(completed) > 32,
                "history_possibly_truncated": len(status) >= 128 or len(commands) >= 128 or len(events) >= 128,
                "app_version_missing": not self.evidence.identity.get("app_version"),
                "firmware_identity_missing": not self.evidence.identity.get("firmware"),
                "execution_missing": not execution.get("plan"),
            },
        )
        return {
            "schema_version": HOST_BLACK_BOX_SCHEMA_VERSION,
            "incident": incident,
            "reason": str(reason or "snapshot"),
            "session_id": getattr(recorder, "session_id", None),
            "trigger": dict(trigger or {}),
            "transport": transport,
            "flash_state": dict(getattr(self, "_flash_state", default_flash_safety_state()) or default_flash_safety_state()),
            "last_reset_report": dict(self._last_reset_report or {}) if reason == "reset_report" else None,
            "status_history": [
                self._status_sample_for_black_box(sample)
                for sample in bounded_tail(status, 128) if current(sample)
            ],
            "command_events": [
                dict(event)
                for event in bounded_tail(commands, 128) if current(event, "observed_monotonic_ns")
            ],
            "black_box_events": [event for event in events[-128:] if current(event)],
            "last_ui_stall": stall if current(stall) else None,
            "mcu_log_history": logs,
            "retained_mcu_log_history": retained or None,
            "commands": {
                "queued": [self._compact_command_for_black_box(cmd) for cmd in islice(queue, 64)],
                "completed": [self._compact_command_for_black_box(cmd) for cmd in bounded_tail(completed, 32)],
            },
        }

    def _safe_snapshot(self, reason, trigger):
        try:
            return self._write_black_box_snapshot(reason, trigger)
        except Exception as exc:
            self._last_black_box_log_result = {"path": None, "error": type(exc).__name__}
            return self._last_black_box_log_result

    def _write_black_box_snapshot(self, reason, trigger=None):
        recorder = getattr(self, "black_box_recorder", None)
        if recorder is None:
            return {"path": None, "error": "black_box_recorder_missing"}
        try:
            snapshot = self._build_black_box_snapshot(reason, trigger)
            result = recorder.write_snapshot(snapshot)
        except Exception as exc:
            result = {"path": None, "error": str(exc) or exc.__class__.__name__}
        result = dict(result or {"path": None, "error": "black_box_write_returned_empty"})
        self._last_black_box_log_result = dict(result or {})
        if result.get("error"):
            self._record_black_box_event(
                "black_box_log_write_failed",
                {"reason": str(reason or "snapshot"), "error": result.get("error")},
            )
            print(f"Black-box log write failed: {result.get('error')}")
        else:
            self._record_black_box_event(
                "black_box_log_queued",
                {"reason": str(reason or "snapshot"), "path": result.get("path")},
            )
        return result

    def get_debug_bundle_context(self):
        recorder = getattr(self, "black_box_recorder", None)
        recent_snapshots = []
        if recorder is not None and hasattr(recorder, "recent_snapshots"):
            recent_snapshots = recorder.recent_snapshots()
        return {
            "port": getattr(self, "port", None),
            "profile": str(getattr(getattr(self, "profile", None), "name", "") or ""),
            "black_box_log_dir": str(getattr(recorder, "log_dir", "")) if recorder is not None else None,
            "black_box_session_id": getattr(recorder, "session_id", None),
            "black_box_snapshots": recent_snapshots,
            "black_box_last_write_result": dict(getattr(self, "_last_black_box_log_result", {}) or {}),
            "connection": dict(self.evidence.current),
            "reset_observation": (dict(self.evidence.resets[-1]) if self._last_reset_report
                                  and self.evidence.resets else None),
            "identity": dict(self.evidence.identity),
        }

    def get_reset_debug_bundle_context(self):
        return self.get_debug_bundle_context()

    def _expect_serial_reader_stop(self, reason):
        self._expected_serial_reader_stop_reason = str(reason or "expected")
        self._record_black_box_event(
            "expected_serial_reader_stop",
            {
                "reason": self._expected_serial_reader_stop_reason,
                "port": getattr(self, "port", None),
            },
        )

    def _consume_expected_serial_reader_stop(self):
        reason = getattr(self, "_expected_serial_reader_stop_reason", None)
        self._expected_serial_reader_stop_reason = None
        return reason

    def _has_operational_transport_session(self):
        return bool(
            getattr(self, "_transport_ready", False)
            or getattr(self, "_session_recovery_in_progress", False)
        )

    def _is_unclean_serial_reader_stop(self, info, expected_reason):
        if expected_reason:
            return False
        reason = str((info or {}).get("reason") or "")
        if reason == "requested_stop":
            return False
        if reason == "exception":
            return True
        if reason in {"serial_closed", "completed"}:
            return self._has_operational_transport_session()
        return self._has_operational_transport_session()

    def _serial_loss_report(self, info, snapshot_result):
        info = dict(info or {})
        snapshot_result = dict(snapshot_result or {})
        reason = str(info.get("reason") or "unknown")
        port = getattr(self, "port", None)
        detail = reason.replace("_", " ")
        summary = "Machine serial connection ended unexpectedly."
        if info.get("exception_type"):
            message = str(info.get("message") or "")
            detail = f"{info.get('exception_type')}: {message}".rstrip(": ")
            summary = f"Machine serial connection ended unexpectedly ({detail})."
        elif reason:
            summary = f"Machine serial connection ended unexpectedly ({detail})."
        return {
            "reason": reason,
            "requested_stop": bool(info.get("requested_stop", False)),
            "port": port,
            "exception_type": info.get("exception_type"),
            "message": info.get("message"),
            "summary": summary,
            "black_box_reason": "serial_reader_stopped",
            "black_box_log_path": snapshot_result.get("path"),
            "black_box_log_queued": bool(snapshot_result.get("queued")),
            "snapshot_id": snapshot_result.get("snapshot_id"),
            "black_box_log_error": snapshot_result.get("error"),
        }

    def _mcu_unresponsive_report(self, trigger, snapshot_result):
        trigger = dict(trigger or {})
        snapshot_result = dict(snapshot_result or {})
        age_ms = self._coerce_optional_int(trigger.get("last_frame_age_ms"))
        if age_ms is None:
            try:
                age_ms = self._last_mcu_rx_age_ms()
            except Exception:
                pass
        timeout_ms = self._coerce_optional_int(trigger.get("timeout_ms"))
        if timeout_ms is None:
            timeout_ms = self._coerce_optional_int(getattr(self, "_mcu_response_timeout_ms", None))
        trigger_reason = str(trigger.get("trigger_reason") or trigger.get("reason") or "unknown")
        if trigger_reason == "ack_timeout":
            summary = "MCU command transport stopped responding while waiting for a command ACK."
        elif age_ms is not None:
            summary = f"MCU link interrupted, no valid frames received for {int(round(age_ms))} ms."
            if trigger.get("reader_receive"):
                raw_age = trigger.get("raw_input_age_ms")
                read_age = trigger.get("reader_last_return_age_ms")
                if read_age is None or read_age >= timeout_ms:
                    summary += " The serial reader has not returned from a read recently."
                elif raw_age is not None and raw_age < timeout_ms:
                    summary += " Serial data arrived without a valid frame."
                else:
                    summary += " The reader received no recent serial data."
        else:
            summary = "MCU stopped responding; no valid frames are being received."
        return {
            "reason": "mcu_unresponsive",
            "trigger_reason": trigger_reason,
            "requested_stop": False,
            "port": getattr(self, "port", None),
            "summary": summary,
            "last_mcu_rx_kind": getattr(self, "_last_mcu_rx_kind", None),
            "last_mcu_rx_age_ms": round(float(age_ms), 3) if age_ms is not None else None,
            "mcu_response_timeout_ms": timeout_ms,
            "pending_ack_keys": [
                self._ack_key_for_output(key)
                for key in list(getattr(self, "_pending_acks", {}).keys())
            ],
            "black_box_reason": "mcu_unresponsive",
            "black_box_log_path": snapshot_result.get("path"),
            "black_box_log_queued": bool(snapshot_result.get("queued")),
            "snapshot_id": snapshot_result.get("snapshot_id"),
            "black_box_log_error": snapshot_result.get("error"),
        }

    def _clear_transport_after_unclean_serial_loss(self):
        self._invalidate_regulator_session()
        self._clear_transport_fault_latch("serial_connection_lost")
        self._reset_xy_motion_recovery("serial_connection_lost")
        self._clear_queue_gap_repair("serial_connection_lost")
        self.command_queue.clear_queue(reset_counter=True)
        self.sent_command = None
        self._cancel_pending_acks()
        self._cancel_pending_pause_after_requests()
        self._transport_capabilities = 0
        self._transport_ready = False
        self._command_queue_blocked_reason = "serial_connection_lost"
        self._next_ctl_seq32 = self._control_seq_base
        self._tx_paused = True
        self._sequence_pause = False
        self._session_recovery_in_progress = False
        self._waiting_for_post_clear_status = False
        self._pending_clear_request = None
        self._goodbye_seq32 = None
        try:
            if getattr(self, "execution_timer", None):
                self.execution_timer.stop()
        except Exception:
            pass
        try:
            if self.ser is not None and getattr(self.ser, "is_open", False):
                self.ser.close()
        except Exception:
            pass
        self.ser = None
        self.port = None
        self.reader = None
        self._disconnect_in_progress = False
        self._stop_mcu_response_watchdog()

    def _clear_transport_after_mcu_unresponsive(self):
        self._invalidate_regulator_session()
        self._clear_transport_fault_latch("mcu_unresponsive")
        self._reset_xy_motion_recovery("mcu_unresponsive")
        self._clear_queue_gap_repair("mcu_unresponsive")
        self.command_queue.clear_queue(reset_counter=True)
        self.sent_command = None
        self._cancel_pending_acks()
        self._cancel_pending_pause_after_requests()
        self._transport_capabilities = 0
        self._transport_ready = False
        self._command_queue_blocked_reason = "mcu_unresponsive"
        self._next_ctl_seq32 = self._control_seq_base
        self._tx_paused = True
        self._sequence_pause = False
        self._session_recovery_in_progress = False
        self._waiting_for_post_clear_status = False
        self._pending_clear_request = None
        self._goodbye_seq32 = None
        self._stop_mcu_response_watchdog()
        try:
            if getattr(self, "execution_timer", None):
                self.execution_timer.stop()
        except Exception:
            pass

    def _handle_mcu_unresponsive(self, trigger_reason, trigger=None):
        if getattr(self, "_handling_mcu_unresponsive", False):
            return
        if getattr(self, "_mcu_unresponsive_reported", False):
            return

        trigger = dict(trigger or {})
        trigger["trigger_reason"] = str(trigger_reason or trigger.get("trigger_reason") or "unknown")
        trigger.setdefault("port", getattr(self, "port", None))
        trigger.setdefault("last_frame_kind", getattr(self, "_last_mcu_rx_kind", None))
        try:
            age_ms = self._last_mcu_rx_age_ms()
        except Exception:
            age_ms = None
        if age_ms is not None:
            trigger.setdefault("last_frame_age_ms", round(age_ms, 3))
        trigger.setdefault("timeout_ms", getattr(self, "_mcu_response_timeout_ms", None))
        trigger.setdefault(
            "pending_ack_keys",
            [self._ack_key_for_output(key) for key in list(getattr(self, "_pending_acks", {}).keys())],
        )

        self._handling_mcu_unresponsive = True
        self._mcu_unresponsive_reported = True
        self._stop_mcu_response_watchdog()
        try:
            self._tx_paused = True
            self.evidence.end("mcu_unresponsive")
            self._record_black_box_event("mcu_unresponsive", trigger)
            snapshot_result = self._safe_snapshot("mcu_unresponsive", trigger)
            report = self._mcu_unresponsive_report(trigger, snapshot_result)
            self._record_black_box_event("serial_connection_lost", report)
            self._clear_transport_after_mcu_unresponsive()
            self.machine_connected_signal.emit(False)
            self.serial_connection_lost.emit(report)
        finally:
            self._handling_mcu_unresponsive = False

    def _start_ack_wait(self, ack_code: int, seq32: int | None, timeout_ms: int,
                        on_ok: callable, on_timeout: callable, *, seq8: int | None = None):
        """Begin waiting for a specific ack_code with a one-shot timer."""
        # If a previous wait exists for this ack, cancel it
        # self._cancel_ack_wait(ack_code)
        key = self._ack_key(ack_code, seq32, seq8)
        self._cancel_ack_wait_by_key(key)

        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(lambda: self._ack_timeout_by_key(key, t))
        self._pending_acks[key] = {"timer": t, "ok": on_ok, "to": on_timeout}
        t.start(timeout_ms)

    def _invoke_ack_callback(self, callback, ack=None):
        if not callable(callback):
            return
        try:
            callback(ack)
        except TypeError:
            callback()

    def _ack_timeout_by_key(self, key, timer=None):
        if timer is not None and self._pending_acks.get(key, {}).get("timer") is not timer:
            return  # A retry or a new connection has reused this key.
        entry = self._pending_acks.pop(key, None)
        if not entry:
            return
        self._record_black_box_event("ack_timeout", {"key": self._ack_key_for_output(key)})
        if self._pickup_guard and key[0] in (BYE_ACK, BYE_DONE):
            self._pickup_guard.refuse("missing " + CMD_NAME_BY_CODE[key[0]].upper())
        try:
            self._invoke_ack_callback(entry["to"])
        finally:
            entry["timer"].deleteLater()

    def _cancel_ack_wait_by_key(self, key):
        entry = self._pending_acks.pop(key, None)
        if entry:
            entry["timer"].stop()
            entry["timer"].deleteLater()

    @Slot(object)
    @_reader_callback
    def _on_any_ack(self, ack: dict):
        """
        ack = {"ack_cmd": int, "seq8": int, "seq32": int|None}
        """
        if ack.get("ack_cmd") == DIAGNOSTICS_ACK:
            pending = self._diagnostic_pending
            if (pending and ack.get("seq32") == pending[1]
                    and ack.get("ack_result") in ("accepted", "busy")):
                self._finish_diagnostic(pending, ack["ack_result"])
            return
        self._mark_mcu_rx("ack", ack.get("__host_rx_monotonic_ns"))
        ack_code = ack.get("ack_cmd")
        seq32    = ack.get("seq32")
        seq8     = ack.get("seq8")
        if ack_code == CMD_QUEUE_ACK and self._handle_pause_after_queue_ack(ack):
            self._record_black_box_event(
                "ack",
                self._ack_event_payload(ack, matched_pending=True, handler="pause_after"),
            )
            return

        # Try SEQ32 first, then fall back to seq8
        key = self._ack_key(ack_code, seq32, None)
        entry = self._pending_acks.pop(key, None)
        if not entry and seq32 is None:
            key = self._ack_key(ack_code, None, seq8)
            entry = self._pending_acks.pop(key, None)

        if entry:
            entry["timer"].stop()
            if self._dispense_review:
                self._observe_review_ack(ack)
            self._record_black_box_event(
                "ack",
                self._ack_event_payload(ack, matched_pending=True, handler="pending_ack"),
            )
            try:
                self._invoke_ack_callback(entry["ok"], ack)
            finally:
                entry["timer"].deleteLater()
        else:
            if ack_code == CMD_QUEUE_ACK:
                # CLEAR and gap repair can discard the wait before the reader
                # delivers an ACK. Keep its evidence without reviving the work.
                self._remember_queue_acceptance(seq32, ack)
            if ack_code == CMD_QUEUE_ACK and seq32 is not None and int(seq32) >= int(self._control_seq_base):
                self._record_black_box_event(
                    "ack",
                    self._ack_event_payload(
                        ack,
                        matched_pending=False,
                        ignored_control_ack=True,
                    ),
                )
                return
            self._record_black_box_event(
                "ack",
                self._ack_event_payload(ack, matched_pending=False),
            )
            # Optional: log stray ACKs
            print(f"Stray ACK: code=0x{ack_code:02X} seq32={seq32} seq8={seq8}")
            pass

    def connect_board(self, port):
        if self._pickup_guard and self._pickup_guard.writes:
            return self._pickup_guard.refuse("reconnect")
        if self._disconnect_in_progress or self._transport_ready:
            return False
        if getattr(self, "_transport_fault_report", None):
            message = (
                "Command transport is paused after an unrecoverable synchronization fault. "
                "Disconnect the current machine session before reconnecting."
            )
            self._record_black_box_event(
                "transport_fault_reconnect_rejected",
                {"port": str(port or ""), "message": message},
            )
            print(message)
            self.error_occurred.emit(message)
            return False
        try:
            if (
                self.ser is not None
                and getattr(self.ser, "is_open", False)
                and not getattr(self, "_transport_ready", False)
                and str(getattr(self, "port", port)) == str(port)
            ):
                self.port = port
                self._record_black_box_event("connect_board_reuse_open_serial", {"port": self.port})
                self.begin_reader_thread()
                self._send_hello()
                return
            self.port = port
            self._transport_epoch += 1
            self._confirmed_imaging_droplet_count = None
            self._last_acknowledged_imaging_ejection = None
            self.ser = self._serial_factory(
                self.port,
                self.baud,
                timeout=0.1,
                exclusive=True,
            )
            if not self.ser.is_open:
                raise IOError("Port not open")
            self._record_black_box_event(
                "connect_board",
                {"port": self.port, "exclusive": True},
            )
            
            self.begin_reader_thread()
            self._send_hello()

        except Exception as e:
            print(f"Connection error: {e}")
            self.error_occurred.emit(str(f"Connection error: {e}"))
            self.machine_connected_signal.emit(False)

    def _send_hello(self):
        if self._disconnect_in_progress:
            return
        self._hello_connection_phase = (
            HOST_CONNECTION_PHASE_ESTABLISHED
            if self._ever_transport_ready
            else HOST_CONNECTION_PHASE_INITIAL
        )
        self._transport_ready = False
        self._transport_capabilities = 0
        self._awaiting_first_status_after_hello = False
        self._stop_mcu_response_watchdog()
        hello_seq = self._alloc_ctl_seq32()
        review = self._dispense_review
        self._invalidate_regulator_session()
        self._regulator_session = secrets.randbits(32) or 1
        if (review and review.phase == "reconnect" and review.port == self.port
                and isinstance(self.reader, SerialReader) and self.reader.ser is self.ser
                and self.reader.generation != review.generation
                and self._regulator_session != review.command.param3):
            review.phase = "hello"
            review.generation = self.reader.generation
            review.since_ns = time.monotonic_ns()
            review.ack_frame = 0
            self._dispense_review = review
        remembered = (self.regulator_motion_fault or {}).get("fault_id", 0)
        self._write_frame(build_frame(
            HELLO, hello_seq, p1=REGULATOR_HELLO_V1, p2=self._regulator_session, p3=remembered,
        ))
        if getattr(self, "_telemetry_capture", None) is not None:
            observe_telemetry(self, "hello", {
                "epoch": self._transport_epoch, "hello_seq": hello_seq,
                "regulator_session": self._regulator_session,
            })
        self._start_ack_wait(
            HELLO_ACK, hello_seq, 1000,
            on_ok=self._on_hello_ack,
            on_timeout=lambda: self._hello_timeout()
        )

    @Slot()
    def _on_hello_ack(self, ack=None):
        if self._disconnect_in_progress:
            return
        capabilities = int((ack or {}).get("capabilities") or 0)
        missing_caps = REQUIRED_TRANSPORT_CAPS & ~capabilities
        if missing_caps:
            self._transport_capabilities = capabilities
            self._transport_ready = False
            msg = (
                "Connected board does not advertise the required transport capabilities. "
                f"missing=0x{missing_caps:08X} advertised=0x{capabilities:08X}"
            )
            print(msg)
            self.error_occurred.emit(msg)
            self.machine_connected_signal.emit(False)
            return
        if self.profile.has_log_channel and not self.begin_log_thread():
            self._fail_connection_for_log_channel()
            return
        self._clear_transport_fault_latch("clean_hello")
        if getattr(self, "_telemetry_capture", None) is not None:
            observe_telemetry(self, "hello_ack", {
                "epoch": self._transport_epoch, "hello_seq": (ack or {}).get("seq32"),
            })
        self._cancel_all_queue_ack_waits()
        self._session_accepted = 0
        self._session_sent = 0
        self._reset_xy_motion_recovery("clean_hello")
        self._session_recovery_in_progress = False
        self._transport_capabilities = capabilities
        self._transport_ready = True
        if self.regulator_motion_fault and not capabilities & TRANSPORT_CAP_REGULATOR_MOTION:
            self._set_regulator_recovery("unavailable")
            self.error_occurred.emit("The connected firmware cannot verify the pending regulator recovery.")
        self._ever_transport_ready = True
        self.evidence.current.setdefault("ready", stamp())
        self._record_black_box_event("hello_accepted", {
            "session": self._regulator_session, "attempt": self._connection_attempts + 1,
        })
        self._command_queue_blocked_reason = None
        # Firmware HELLO clears ordinary pause state but deliberately retains
        # the XY motion latch. Only the depth-bearing chunk can distinguish it.
        self._awaiting_first_status_after_hello = True
        self._tx_paused = True
        self._sequence_pause = False
        self._waiting_for_post_clear_status = False
        self._start_mcu_response_watchdog()
        self.begin_execution_timer()
        self.machine_connected_signal.emit(True)
        print(f"Connected to {self.ser.name}")
        self._connection_attempts = 0  # reset attempts on success

    def _hello_timeout(self):
        if self._disconnect_in_progress:
            return
        self.machine_connected_signal.emit(False)
        if self._pickup_guard:
            self._pickup_guard.refuse("missing HELLO_ACK")
            self._teardown_transport_for_retry()
            return
        # Retry to connect
        if self._connection_attempts < 3:
            self._connection_attempts += 1
            self._teardown_transport_for_retry()
            print(f"Retrying connection ({self._connection_attempts}/3)…")
            self.connect_board(self.port)
        elif self._connection_attempts < 6:
            self._connection_attempts += 1
            self._teardown_transport_for_retry()
            self._record_black_box_event("handshake_hardware_reset_requested", {
                "attempt": self._connection_attempts,
            })
            self.reset_mcu_board(reason="handshake_retry")
            print(f"Resetting board and retrying connection ({self._connection_attempts}/6)…")
            self.connect_board(self.port)
        else:
            msg = (
                f"No HELLO_ACK from device on {self.port}. "
                "This usually means the wrong COM port (e.g. balance selected instead of MCU) "
                "or the board is not running the expected firmware."
            )
            print(msg)
            self.error_occurred.emit(msg)
            self.machine_connected_signal.emit(False)

    def _teardown_transport_for_retry(self):
        """Close current transport before recursive reconnect attempts."""
        self.evidence.end("connection_retry")
        self._expect_serial_reader_stop("connection_retry")
        self._stop_mcu_response_watchdog()
        self._clear_queue_gap_repair("connection_retry")
        try:
            self.stop_reader_thread()
        except Exception:
            pass
        try:
            if self.ser is not None and self.ser.is_open:
                self.ser.close()
        except Exception:
            pass
        self.ser = None

    def reset_board(self):
        print('Resetting board')
        # Controller.reset_board runs synchronously on disconnect_complete.
        # Keep only the witness left by both matched shutdown ACKs. A reset
        # of an open transport is never a substitute for orderly shutdown.
        review = self._dispense_review
        self._invalidate_regulator_session()
        if review and review.phase == "reconnect" and self.ser is None and self.port is None:
            self._dispense_review = review
        self.evidence.end("reset_board")
        self._expect_serial_reader_stop("reset_board")
        self._stop_mcu_response_watchdog()
        self._clear_transport_fault_latch("reset_board")
        self._reset_xy_motion_recovery("reset_board")
        self._clear_queue_gap_repair("reset_board")
        self.command_queue.clear_queue(reset_counter=True)
        self._transport_capabilities = 0
        self._transport_ready = False
        self._confirmed_imaging_droplet_count = None
        self._last_acknowledged_imaging_ejection = None
        self._next_ctl_seq32 = self._control_seq_base
        # Stop TX timer
        if getattr(self, 'execution_timer', None):
            try:
                self.execution_timer.stop()
                self.execution_timer.deleteLater()
            except Exception:
                pass
            self.execution_timer = None

        # Cancel any pending ack timers
        for entry in list(self._pending_acks.values()):
            try:
                entry["timer"].stop()
                entry["timer"].deleteLater()
            except Exception:
                pass
        self._pending_acks.clear()

        serial_reader = self.reader
        log_reader = self.log_reader
        if log_reader is not None:
            self._disconnect_log_reader_signals(log_reader)

        shutdown_started = time.monotonic()
        serial_shutdown_ms = 0
        log_shutdown_ms = 0
        if serial_reader is not None or log_reader is not None:
            print("Requesting serial and log reader shutdown...")
            self._request_reader_stop(serial_reader, "Serial reader thread")
            self._request_reader_stop(log_reader, "Log reader thread")
            serial_shutdown_ms, _ = self._wait_for_reader_stop(
                serial_reader,
                "reader",
                "Serial reader thread",
                SERIAL_READER_STOP_WAIT_MS,
            )
            log_shutdown_ms, _ = self._wait_for_reader_stop(
                log_reader,
                "log_reader",
                "Log reader thread",
                LOG_READER_STOP_WAIT_MS,
            )
            total_shutdown_ms = int((time.monotonic() - shutdown_started) * 1000)
            print(
                "Reader shutdown finished in "
                f"{total_shutdown_ms} ms (serial={serial_shutdown_ms} ms, log={log_shutdown_ms} ms)"
            )
        history = self._capture_mcu_log_history(log_reader, "reset_board_teardown")
        if history["entries"] or not self._pre_reset_mcu_log_history:
            self._pre_reset_mcu_log_history = history
        self._flash_state = default_flash_safety_state()
        self.flash_state_updated.emit(dict(self._flash_state))

        try: self._gripper_idle_timer.stop()
        except Exception: pass
        self._gripper_ack_required = True
        # self._blocked_gripper_command = None

    def _cancel_pending_acks(self):
        for entry in list(self._pending_acks.values()):
            try:
                entry["timer"].stop()
                entry["timer"].deleteLater()
            except Exception:
                pass
        self._pending_acks.clear()
        self._cancel_pending_pause_after_requests()
        self._pending_clear_request = None

    def _cleanup_timer(self, timer):
        if timer is None:
            return
        try:
            timer.stop()
        except Exception:
            pass
        try:
            timer.deleteLater()
        except Exception:
            pass

    def _clear_pause_after_request(self, seq32):
        request = self._pending_pause_after_requests.pop(int(seq32 or 0), None)
        if request is None:
            return None
        self._cleanup_timer(request.get("ack_timer"))
        self._cleanup_timer(request.get("confirm_timer"))
        return request

    def _cancel_pending_pause_after_requests(self):
        for seq32 in list(self._pending_pause_after_requests.keys()):
            self._clear_pause_after_request(seq32)

    def _complete_pending_clear_request(self, *, status_confirmed, status_timed_out):
        request = self._pending_clear_request
        self._pending_clear_request = None
        if request is None:
            return
        self._clear_unconfirmed = not status_confirmed

        payload = {
            "ack_received": bool(request.get("ack_received", False)),
            "ack_timed_out": bool(request.get("ack_timed_out", False)),
            "status_confirmed": bool(status_confirmed),
            "status_timed_out": bool(status_timed_out),
        }
        self._record_black_box_event(
            "clear_status_confirmed" if status_confirmed else "clear_status_timeout",
            {**payload, "seq32": request.get("seq32")},
        )

        handler = request.get("handler")
        if handler:
            self._invoke_ack_callback(handler, payload)

    def _reset_session_state_for_recovery(self):
        self._invalidate_regulator_session()
        self._clear_transport_fault_latch("session_recovery")
        self._reset_xy_motion_recovery("session_recovery")
        self._clear_queue_gap_repair("session_recovery")
        self.command_queue.clear_queue(reset_counter=True)
        self.sent_command = None
        self._cancel_pending_acks()
        self._cancel_pending_pause_after_requests()
        self._transport_capabilities = 0
        self._transport_ready = False
        self._confirmed_imaging_droplet_count = None
        self._last_acknowledged_imaging_ejection = None
        self._command_queue_blocked_reason = "board_reset_recovery"
        self._next_ctl_seq32 = self._control_seq_base
        self._tx_paused = True
        self._sequence_pause = False
        self._waiting_for_post_clear_status = False
        self._pending_clear_request = None
        self._goodbye_seq32 = None
        self._stop_mcu_response_watchdog()
        if getattr(self, 'execution_timer', None):
            try:
                self.execution_timer.stop()
            except Exception:
                pass
        # The live reader owns RX. Recovery is delimited by RESET_REPORT and the
        # HELLO handshake; flushing here can race its blocking read and discard
        # recovery frames.
        try:
            self._gripper_idle_timer.stop()
        except Exception:
            pass
        self._gripper_ack_required = True

    def _begin_recovery_handshake(self):
        if self._disconnect_in_progress:
            return
        if self.ser is None or not getattr(self.ser, "is_open", False):
            return
        self._session_recovery_in_progress = True
        self._send_hello()

    def reset_mcu_board(self, *, reason="operator_reset"):
        if self._pickup_guard:
            return self._pickup_guard.refuse("MCU reset")
        self.evidence.requested(reason)
        reset_board()
        
    def _block_dispatch_for_disconnect(self, *, error=False):
        self._invalidate_regulator_session()
        # Timer shutdown alone does not block ACK/status-triggered dispatch.
        # Invalidate pending work before GOODBYE, including HELLO retries and
        # CLEAR completion callbacks that could otherwise reopen transport.
        self._disconnect_in_progress = True
        self._transport_ready = False
        self._tx_paused = True
        self._awaiting_first_status_after_hello = False
        self._waiting_for_post_clear_status = False
        self._pending_clear_request = None
        self._session_recovery_in_progress = False
        self._cancel_pending_acks()
        self._cancel_pending_pause_after_requests()
        self._clear_queue_gap_repair("disconnect_requested")
        self.stop_execution_timer()
        self._stop_mcu_response_watchdog()

    def disconnect_handler(self):
        review = self._dispense_review
        self._block_dispatch_for_disconnect()
        if review and review.phase == "reconnect":
            self._dispense_review = review
        # self.reset_board()
        self._expect_serial_reader_stop("disconnect_handler")
        self._stop_mcu_response_watchdog()
        self._clear_transport_fault_latch("disconnect")
        self._reset_xy_motion_recovery("disconnect")
        self._clear_queue_gap_repair("disconnect")
        self._record_black_box_event(
            "disconnect_complete",
            {"port": getattr(self, "port", None)},
        )
        # Now it's safe to close the main serial
        try:
            if self.ser is not None:
                if self.ser.is_open:
                    self.ser.close()
        except Exception:
            pass
        finally:
            self.ser = None
            self.port = None
            self._confirmed_imaging_droplet_count = None
            self._last_acknowledged_imaging_ejection = None

        self.command_queue.clear_queue(reset_counter=True)
        self.sent_command = None
        self._goodbye_seq32 = None
        self._disconnect_in_progress = False
        # _transport_ready stays false until a new successful HELLO handshake.
        self.disconnect_complete_signal.emit()

    def release_serial_for_external_owner(self, reason="external_owner"):
        """
        Temporarily release the COM port without sending GOODBYE.

        This is intentionally narrower than disconnect_board(): it is used by
        regulator calibration to hand the port to the pressure-trace self-test
        runner while leaving MCU runtime state intact.
        """
        ser = self.ser
        if ser is None or not getattr(ser, "is_open", False):
            print(f"Cannot release serial port for {reason}: serial port is not open.")
            return False

        timer_was_active = False
        if getattr(self, "execution_timer", None) is not None:
            try:
                timer_was_active = bool(self.execution_timer.isActive())
                self.stop_execution_timer()
            except Exception:
                timer_was_active = False

        previous_transport_ready = bool(getattr(self, "_transport_ready", False))
        previous_tx_paused = bool(getattr(self, "_tx_paused", False))
        self._stop_mcu_response_watchdog()
        self._cancel_pending_acks()

        serial_reader = self.reader
        log_reader = self.log_reader
        if log_reader is not None:
            self._disconnect_log_reader_signals(log_reader)

        print(f"Releasing serial port for {reason} without GOODBYE...")
        self._expect_serial_reader_stop(f"serial_handoff:{reason}")
        self._request_reader_stop(serial_reader, "Serial reader thread")
        self._request_reader_stop(log_reader, "Log reader thread")
        _serial_ms, serial_stopped = self._wait_for_reader_stop(
            serial_reader,
            "reader",
            "Serial reader thread",
            SERIAL_READER_STOP_WAIT_MS,
        )
        _log_ms, log_stopped = self._wait_for_reader_stop(
            log_reader,
            "log_reader",
            "Log reader thread",
            LOG_READER_STOP_WAIT_MS,
        )
        if not serial_stopped or not log_stopped:
            print(f"Serial release for {reason} failed because a reader thread did not stop cleanly.")
            self._expected_serial_reader_stop_reason = None
            self._transport_ready = previous_transport_ready
            self._tx_paused = previous_tx_paused
            if previous_transport_ready:
                self._start_mcu_response_watchdog()
            if timer_was_active:
                try:
                    self.begin_execution_timer()
                except Exception:
                    pass
            return False

        try:
            if hasattr(ser, "close"):
                ser.close()
        except Exception as exc:
            print(f"Serial release for {reason} failed while closing the port: {exc}")
            self._expected_serial_reader_stop_reason = None
            self._transport_ready = previous_transport_ready
            self._tx_paused = previous_tx_paused
            if previous_transport_ready:
                self._start_mcu_response_watchdog()
            if timer_was_active:
                try:
                    self.begin_execution_timer()
                except Exception:
                    pass
            return False

        self.ser = None
        self.sent_command = None
        self._confirmed_imaging_droplet_count = None
        self._last_acknowledged_imaging_ejection = None
        self._clear_transport_fault_latch(str(reason or "external_owner"))
        self._clear_queue_gap_repair(str(reason or "external_owner"))
        self._transport_ready = False
        self._tx_paused = True
        self._sequence_pause = False
        self._session_recovery_in_progress = False
        print(f"Serial port released for {reason}.")
        return True

    def disconnect_board(self, error=False):
        if self._disconnect_in_progress:
            return
        review = self._dispense_review
        self._block_dispatch_for_disconnect(error=error)
        self.evidence.end("disconnect_requested")
        self._record_black_box_event(
            "disconnect_requested",
            {"error": bool(error), "port": getattr(self, "port", None)},
        )
        self._clear_queue_gap_repair("disconnect_requested")
        if not self.ser:
            self.disconnect_handler()
            return
        # Allocate a unique 32-bit control seq for GOODBYE
        seq = self._alloc_ctl_seq32()
        self._goodbye_seq32 = seq    # keep for BYE_DONE correlation
        if (not error and review and review.phase == "active" and review.port
                and review.port == self.port and self._review_reader_clean(review)):
            review.phase = "bye_ack"
            review.ack_sequence = None
            review.idle_confirmed = False
            review.ack_frame = self.reader.receive_snapshot()["frame_count"]
            self._dispense_review = review

        frame = build_frame(GOODBYE, seq)  # MUST include SEQ32 TLV inside
        try:
            self._write_frame(frame)
        except Exception:
            self.disconnect_handler()
            raise

        # Wait for BYE_ACK with the SAME seq32
        self._start_ack_wait(
            BYE_ACK, seq, 1000,
            on_ok=lambda ack=None, s=seq: self._on_goodbye_ack_and_wait_done(s),
            on_timeout=lambda ack=None, s=seq: self._on_goodbye_ack_and_wait_done(s)  # proceed anyway
        )


    def _on_goodbye_ack_and_wait_done(self, seq32):
        # Second wait: BYE_DONE (shutdown finished). If it never arrives, proceed anyway.
        print('Goodbye acknowledged, waiting for shutdown confirmation...')
        self._start_ack_wait(
            BYE_DONE, seq32, 3000,                   # adjust timeout to your shutdown worst-case
            on_ok=self._on_goodbye_done,
            on_timeout=self._on_goodbye_done  # proceed anyway after timeout
        )

    def _on_goodbye_done(self, ack=None):
        export = getattr(self.log_reader, "session_export", None)
        if (export is not None and ack and ack.get("ack_cmd") == BYE_DONE
                and self._goodbye_seq32 is not None and ack.get("seq32") == self._goodbye_seq32):
            export.goodbye = True
        # Do not flush a port still owned by SerialReader. disconnect_handler()
        # requests reader shutdown before closing the transport.
        print('Goodbye acknowledged, machine disconnected.')
        # stop threads, close, etc.
        self.disconnect_handler()

    def begin_reader_thread(self):
        """
        Start the serial reader thread to read data from the machine.
        """
        reader = self.reader
        if reader is not None:
            try:
                if reader.isRunning():
                    print('Serial reader thread already running')
                    return
            except Exception:
                return
            try:
                reader.stop()
            except Exception:
                pass
            self.reader = None

        if self.reader is None:
            self._expected_serial_reader_stop_reason = None
            self.reader = SerialReader(self.ser)
            if getattr(self, "_dispense_capture", None) is not None:
                self.reader.keep_dispense_raw = True
            self._begin_evidence_generation(getattr(self.reader, "generation", None) or uuid.uuid4().hex)
            self.reader.status_received.connect(self.update_status)
            self.reader.ackReceived.connect(self._on_any_ack)
            self.reader.resetReportReceived.connect(self._on_reset_report)
            reader_stopped = getattr(self.reader, "readerStopped", None)
            if reader_stopped is not None:
                reader_stopped.connect(self._on_serial_reader_stopped)
            self.reader.start()
            self._record_black_box_event(
                "serial_reader_started",
                {"port": getattr(self, "port", None)},
            )
            print('Serial reader thread started')
        else:
            print('Serial reader thread already running')

    @Slot(dict)
    @_reader_callback
    def _on_reset_report(self, report):
        report = dict(report or {})
        connection_phase = getattr(
            self,
            "_hello_connection_phase",
            HOST_CONNECTION_PHASE_ESTABLISHED,
        )
        classification = classify_reset_report_for_host(
            report,
            connection_phase=connection_phase,
        )
        report["host_context"] = {
            "connection_phase": connection_phase,
            "classification": classification,
        }
        self._mark_mcu_rx("reset_report", report.get("__host_rx_monotonic_ns"))
        self._last_reset_report = dict(report)
        self.evidence.observe(report)
        if classification == HOST_RESET_CLASSIFICATION_BENIGN_STARTUP:
            self._record_black_box_event("benign_startup_reset", dict(report))
        else:
            self._tx_paused = True
            self._record_black_box_event("reset_report", dict(report))
            capture = self._safe_snapshot("reset_report", {"report": dict(report)})
            self.evidence.resets[-1]["snapshot_id"] = capture.get("snapshot_id")
        guard = self._pickup_guard
        if guard and (classification != HOST_RESET_CLASSIFICATION_BENIGN_STARTUP
                      or guard.writes != {"HELLO": 1} or not guard.live()):
            guard.refuse("unexpected MCU reset")
        if self._disconnect_in_progress:
            # Preserve shutdown ACK waits; a delayed reset must not send HELLO
            # while firmware is still completing GOODBYE.
            self.detach_dispense_review()
            return
        self._reset_session_state_for_recovery()
        if not guard or not guard.failure:
            self._begin_recovery_handshake()
        self.reset_report_received.emit(dict(report))

    @Slot(dict)
    @_reader_callback
    def _on_serial_reader_stopped(self, info):
        info = dict(info or {})
        self._record_black_box_event("serial_reader_stopped", info)
        expected_reason = self._consume_expected_serial_reader_stop()
        if expected_reason:
            info["expected_stop_reason"] = expected_reason
            self._record_black_box_event("serial_reader_stop_expected", info)
            return
        if info.get("reason") == "requested_stop":
            return

        unclean = self._is_unclean_serial_reader_stop(info, expected_reason)
        if unclean:
            self._tx_paused = True
        self.evidence.end("serial_reader_stopped")
        snapshot_result = self._safe_snapshot("serial_reader_stopped", info)
        if not unclean:
            return
        if self._handling_unclean_serial_loss:
            return

        self._handling_unclean_serial_loss = True
        try:
            report = self._serial_loss_report(info, snapshot_result)
            self._record_black_box_event("serial_connection_lost", report)
            self._clear_transport_after_unclean_serial_loss()
            self.machine_connected_signal.emit(False)
            self.serial_connection_lost.emit(report)
        finally:
            self._handling_unclean_serial_loss = False

    def stop_reader_thread(self):
        """
        Stop the serial reader thread.
        """
        reader = self.reader
        if reader is None:
            print('No serial reader thread to stop')
            return

        self._request_reader_stop(reader, "Serial reader thread")
        self._wait_for_reader_stop(
            reader,
            "reader",
            "Serial reader thread",
            READER_STOP_FALLBACK_WAIT_MS,
            fallback_timeout_ms=None,
        )

    def get_machine_log_port(self):
        return self._machine_log_port

    def get_resolved_machine_log_port(self):
        identity = self._machine_log_identity
        return None if identity is None else identity.system_device

    def get_machine_log_port_identity(self):
        return self._machine_log_identity

    def _record_log_channel_start_failure(self, error):
        configured = self._machine_log_port
        observed = getattr(error, "observed_vid_pid", None)
        reason = getattr(error, "reason", None)
        reason_value = getattr(reason, "value", reason) or "open_failure"
        detail = str(getattr(error, "detail", "") or error)
        message = (
            f"MCU log adapter preference {configured!r} is unavailable or invalid. "
            f"Expected USB identity {MCU_LOG_EXPECTED_VID_PID}"
            + (f", observed {observed}" if observed else "")
            + f". {detail} Verify the CP2102 connection or configure MACHINE_LOG_PORT to disambiguate, then reconnect."
        )
        self._last_log_start_error = message
        self._machine_log_identity = None
        self._flash_state = default_flash_safety_state()
        self.flash_state_updated.emit(dict(self._flash_state))
        self._record_black_box_event(
            "mcu_log_channel_start_failed",
            {
                "reason": str(reason_value),
                "configured_port": (
                    configured if isinstance(configured, str) else None
                ),
                "expected_vid_pid": MCU_LOG_EXPECTED_VID_PID,
                "observed_vid_pid": observed,
                "exception_type": type(error).__name__,
                "detail": detail,
            },
        )
        print(message)
        self.error_occurred.emit(message)

    def _fail_connection_for_log_channel(self):
        self._transport_ready = False
        self._transport_capabilities = 0
        self._command_queue_blocked_reason = "mcu_log_unavailable"
        self._tx_paused = True
        self._sequence_pause = False
        self._session_recovery_in_progress = False
        self._waiting_for_post_clear_status = False
        self._stop_mcu_response_watchdog()
        try:
            if self.execution_timer is not None:
                self.execution_timer.stop()
        except Exception:
            pass
        self._expect_serial_reader_stop("mcu_log_unavailable")
        try:
            self.stop_reader_thread()
        except Exception:
            pass
        try:
            if self.ser is not None and getattr(self.ser, "is_open", False):
                self.ser.close()
        except Exception:
            pass
        self.ser = None
        self.port = None
        self.reader = None
        self.machine_connected_signal.emit(False)

    def begin_log_thread(self):
        """
        Start the log reader thread to read logs from the machine.
        """
        if not self.profile.has_log_channel:
            self.log_reader = None
            return True

        configured_port = self._machine_log_port
        if configured_port is None:
            configured_port = ""
        if not isinstance(configured_port, str):
            error = SerialPortValidationError(
                SerialPortValidationReason.INVALID_PATH,
                "MACHINE_LOG_PORT must be a string when configured.",
                requested_path=(
                    configured_port if isinstance(configured_port, str) else None
                ),
                expected_vid_pid=MCU_LOG_EXPECTED_VID_PID,
            )
            self._record_log_channel_start_failure(error)
            return False

        try:
            identity = self._serial_identity_resolver(
                configured_port.strip(),
                expected_vid_pid=MCU_LOG_EXPECTED_VID_PID,
            )
        except Exception as error:
            self._record_log_channel_start_failure(error)
            return False

        reader = self.log_reader
        if reader is not None:
            try:
                if reader.isRunning():
                    active_port = str(getattr(reader, "log_port", "") or "")
                    if active_port == identity.requested_path:
                        self._machine_log_identity = identity
                        self._last_log_start_error = ""
                        return True
            except Exception:
                pass
            try:
                reader.stop()
            except Exception:
                pass
            self.log_reader = None

        try:
            log_reader_factory = self._log_reader_factory or LogReader
            self.log_reader = log_reader_factory(
                self.baud,
                log_port=identity.requested_path,
                serial_factory=self._serial_factory,
            )
            self.log_reader.lineReceived.connect(self.on_log_line_received)
            self.log_reader.messageReceived.connect(self.on_log_message_received)
            self.log_reader.flashStateChanged.connect(self.on_flash_state_changed)
            export = getattr(getattr(self, "_telemetry_capture", None), "session_export", None)
            if export is not None:
                export.opened(identity)
                self.log_reader.session_export = export
            self.log_reader.start()
            self._machine_log_identity = identity
            self._last_log_start_error = ""
            self._record_black_box_event(
                "mcu_log_channel_started",
                {
                    "configured_port": configured_port.strip() or None,
                    "selected_port": identity.requested_path,
                    "system_device": identity.system_device,
                    "by_id_paths": list(getattr(identity, "by_id_paths", ())),
                    "vid_pid": getattr(identity, "vid_pid", None),
                    "product": getattr(identity, "product", None),
                    "manufacturer": getattr(identity, "manufacturer", None),
                    "serial_number": getattr(identity, "serial_number", None),
                    "selection_method": getattr(
                        getattr(identity, "selection_method", None),
                        "value",
                        getattr(identity, "selection_method", None),
                    ),
                },
            )
            return True
        except Exception as error:
            reader = self.log_reader
            if reader is not None:
                self._disconnect_log_reader_signals(reader)
                try:
                    reader.request_stop()
                except Exception:
                    pass
                try:
                    reader.wait_for_stop(READER_STOP_FALLBACK_WAIT_MS)
                except Exception:
                    try:
                        reader.stop()
                    except Exception:
                        pass
            self.log_reader = None
            self._record_log_channel_start_failure(error)
            return False

    def on_log_message_received(self, message: str):
        if getattr(self, "_telemetry_capture", None) is not None:
            observe_telemetry(self, "log", {"text": message[:2048], "epoch": self._transport_epoch})
        self.log_message_received.emit(message)

    def on_flash_state_changed(self, state: dict):
        previous_fault = bool(
            (getattr(self, "_flash_state", None) or {}).get(
                "flash_fault_latched",
                False,
            )
        )
        next_state = default_flash_safety_state()
        if isinstance(state, dict):
            next_state.update(
                {
                    "flash_session_armed": bool(state.get("flash_session_armed", False)),
                    "flash_fault_latched": bool(state.get("flash_fault_latched", False)),
                    "flash_fault_reason": str(state.get("flash_fault_reason", "") or ""),
                }
            )
        self._flash_state = next_state
        if bool(next_state.get("flash_fault_latched")) and not previous_fault:
            if self._pickup_guard and self._pickup_guard.calibration is not None:
                self._pickup_guard.refuse("imager flash fault")
            last_event = self._last_acknowledged_imaging_ejection
            if isinstance(last_event, ImagingEjectionEvent):
                self.imaging_ejection_event.emit(
                    ImagingEjectionEvent(
                        transport_epoch=last_event.transport_epoch,
                        capture_generation=last_event.capture_generation,
                        request_id=last_event.request_id,
                        attempt_index=last_event.attempt_index,
                        requested_droplet_count=last_event.requested_droplet_count,
                        lifecycle=ImagingEjectionLifecycle.UNCERTAIN,
                        monotonic_ns=int(time.monotonic_ns()),
                        detail=(
                            "Firmware flash fault after acknowledgement: "
                            + str(next_state.get("flash_fault_reason") or "unknown")
                        ),
                    )
                )
        self.flash_state_updated.emit(dict(self._flash_state))

    def _on_camera_imaging_ejection_event(self, event):
        if not isinstance(event, ImagingEjectionEvent):
            return
        acknowledged_nonzero = (
            event.lifecycle is ImagingEjectionLifecycle.ACKNOWLEDGED
            and event.requested_droplet_count not in (None, 0)
        )
        if acknowledged_nonzero:
            self._last_acknowledged_imaging_ejection = event
        self.imaging_ejection_event.emit(event)
        # Camera and log-reader notifications originate on different worker
        # threads. If the firmware fault reached the GUI thread first, attach it
        # when the corresponding acknowledgement arrives rather than losing
        # the uncertainty marker to cross-thread delivery order.
        if acknowledged_nonzero and bool(
            (getattr(self, "_flash_state", None) or {}).get(
                "flash_fault_latched",
                False,
            )
        ):
            self.imaging_ejection_event.emit(
                ImagingEjectionEvent(
                    transport_epoch=event.transport_epoch,
                    capture_generation=event.capture_generation,
                    request_id=event.request_id,
                    attempt_index=event.attempt_index,
                    requested_droplet_count=event.requested_droplet_count,
                    lifecycle=ImagingEjectionLifecycle.UNCERTAIN,
                    monotonic_ns=int(time.monotonic_ns()),
                    detail=(
                        "Firmware flash fault after acknowledgement: "
                        + str(
                            (getattr(self, "_flash_state", None) or {}).get(
                                "flash_fault_reason"
                            )
                            or "unknown"
                        )
                    ),
                )
            )

    def _disconnect_log_reader_signals(self, reader):
        for signal_obj, slot in (
            (getattr(reader, "lineReceived", None), self.on_log_line_received),
            (getattr(reader, "messageReceived", None), self.on_log_message_received),
            (getattr(reader, "flashStateChanged", None), self.on_flash_state_changed),
        ):
            if signal_obj is None:
                continue
            try:
                signal_obj.disconnect(slot)
            except Exception:
                pass

    def _request_reader_stop(self, reader, label):
        if reader is None:
            return
        try:
            reader.request_stop()
        except Exception as exc:
            print(f"{label} stop request raised an error: {exc}")

    def _wait_for_reader_stop(self, reader, attr_name, label, timeout_ms, fallback_timeout_ms=READER_STOP_FALLBACK_WAIT_MS):
        if reader is None:
            return 0, True

        wait_started = time.monotonic()
        try:
            stopped = bool(reader.wait_for_stop(timeout_ms))
        except Exception as exc:
            print(f"{label} stop wait raised an error: {exc}")
            stopped = False
        elapsed_ms = int((time.monotonic() - wait_started) * 1000)

        if not stopped and fallback_timeout_ms is not None:
            print(
                f"{label} fast stop timed out after {elapsed_ms} ms; "
                f"waiting up to {fallback_timeout_ms} ms more"
            )
            wait_started = time.monotonic()
            try:
                stopped = bool(reader.wait_for_stop(fallback_timeout_ms))
            except Exception as exc:
                print(f"{label} fallback stop wait raised an error: {exc}")
                stopped = False
            elapsed_ms += int((time.monotonic() - wait_started) * 1000)

        if stopped:
            if getattr(self, attr_name, None) is reader:
                setattr(self, attr_name, None)
            print(f"{label} stopped in {elapsed_ms} ms")
        else:
            print(f"{label} did not stop cleanly after {elapsed_ms} ms; keeping existing reader reference")

        return elapsed_ms, stopped
        
    def stop_log_thread(self):
        """
        Stop the log reader thread.
        """
        reader = self.log_reader
        if reader is None:
            return

        self._disconnect_log_reader_signals(reader)
        self._request_reader_stop(reader, "Log reader thread")
        self._wait_for_reader_stop(
            reader,
            "log_reader",
            "Log reader thread",
            READER_STOP_FALLBACK_WAIT_MS,
            fallback_timeout_ms=None,
        )

    def begin_execution_timer(self):
        print('Starting execution timer')
        if self.execution_timer is None:
            self.execution_timer = QTimer(self)
            self.execution_timer.timeout.connect(self.pump_send_queue)
        if not self.execution_timer.isActive():
            self.execution_timer.start(max(1, int(self.execution_interval_ms)))

    def set_execution_interval_ms(self, interval_ms: int):
        self.execution_interval_ms = max(1, int(interval_ms))
        if self.execution_timer is not None and self.execution_timer.isActive():
            self.execution_timer.start(self.execution_interval_ms)

    def stop_execution_timer(self):
        print('Stopping execution timer')
        # Reset/teardown removes this timer; HELLO_ACK recreates it on reconnect.
        if self.execution_timer is not None and self.execution_timer.isActive():
            self.execution_timer.stop()

    def _coerce_optional_int(self, value):
        try:
            if value is None:
                return None
            return int(value)
        except Exception:
            return None

    def _relative_ms(self, value_ns, base_ns):
        value = self._coerce_optional_int(value_ns)
        base = self._coerce_optional_int(base_ns)
        if value is None or base is None:
            return None
        return round((value - base) / 1_000_000.0, 3)

    def _status_sample_from_dict(self, data, observed_monotonic_ns):
        data = dict(data or {})
        now_ns = int(observed_monotonic_ns)
        host_rx_ns = self._coerce_optional_int(data.get("__host_rx_monotonic_ns"))
        rx_to_main_thread_ms = None
        if host_rx_ns is not None:
            rx_to_main_thread_ms = round(max(0, now_ns - host_rx_ns) / 1_000_000.0, 3)
        orch_phase = self._coerce_optional_int(data.get("Orch_stack_phase"))
        orch_cmd = self._coerce_optional_int(data.get("Orch_stack_cmd"))
        sample = {
            "monotonic_ns": now_ns,
            "Current_command": self._coerce_optional_int(data.get("Current_command")),
            "Last_completed": self._coerce_optional_int(data.get("Last_completed")),
            "Last_accepted": self._coerce_optional_int(data.get("Last_accepted")),
            "Last_retired": self._coerce_optional_int(data.get("Last_retired")),
            "Pause_after_seq32": self._coerce_optional_int(data.get("Pause_after_seq32")),
            "Pause_watermark_reached": bool(data.get("Pause_watermark_reached", False)),
            "Transport_paused": bool(data.get("Transport_paused", False)),
            "cmd_depth": self._coerce_optional_int(data.get("cmd_depth")),
            "Flash_delay": self._coerce_optional_int(data.get("Flash_delay")),
            "Flash_droplets": self._coerce_optional_int(data.get("Flash_droplets")),
            "Orch_stack_hwm_words": self._coerce_optional_int(data.get("Orch_stack_hwm_words")),
            "Orch_stack_phase": orch_phase,
            "Orch_stack_phase_name": orch_stack_phase_name(orch_phase),
            "Orch_stack_cmd": orch_cmd,
            "Orch_phase": orch_phase,
            "Orch_phase_name": orch_stack_phase_name(orch_phase),
            "Orch_cmd": orch_cmd,
            "rx_to_main_thread_ms": rx_to_main_thread_ms,
        }
        for key in (
            "Pressure_P",
            "Pressure_R",
            "Tar_print",
            "Tar_refuel",
            "X",
            "Y",
            "Z",
            "P",
            "R",
            "Tar_X",
            "Tar_Y",
            "Tar_Z",
            "Tar_P",
            "Tar_R",
            "Print_width",
            "Refuel_width",
            "Disp_freq",
            "drop_total",
            "drop_remain",
            "print_active",
            "refuel_active",
            "Flashes",
            "Flash_width",
            "Ext_counter",
        ):
            if key in data:
                sample[key] = self._coerce_optional_int(data.get(key))
        return sample

    def _status_sample_for_output(self, sample, request_created_monotonic_ns=None):
        sample = dict(sample or {})
        orch_phase = self._coerce_optional_int(sample.get("Orch_stack_phase"))
        orch_cmd = self._coerce_optional_int(sample.get("Orch_stack_cmd"))
        out = {
            "Current_command": self._coerce_optional_int(sample.get("Current_command")),
            "Last_completed": self._coerce_optional_int(sample.get("Last_completed")),
            "Last_accepted": self._coerce_optional_int(sample.get("Last_accepted")),
            "Last_retired": self._coerce_optional_int(sample.get("Last_retired")),
            "Pause_after_seq32": self._coerce_optional_int(sample.get("Pause_after_seq32")),
            "Pause_watermark_reached": bool(sample.get("Pause_watermark_reached", False)),
            "Transport_paused": bool(sample.get("Transport_paused", False)),
            "cmd_depth": self._coerce_optional_int(sample.get("cmd_depth")),
            "Flash_delay": self._coerce_optional_int(sample.get("Flash_delay")),
            "Flash_droplets": self._coerce_optional_int(sample.get("Flash_droplets")),
            "Orch_stack_hwm_words": self._coerce_optional_int(sample.get("Orch_stack_hwm_words")),
            "Orch_stack_phase": orch_phase,
            "Orch_stack_phase_name": orch_stack_phase_name(orch_phase),
            "Orch_stack_cmd": orch_cmd,
            "Orch_phase": orch_phase,
            "Orch_phase_name": orch_stack_phase_name(orch_phase),
            "Orch_cmd": orch_cmd,
            "rx_to_main_thread_ms": sample.get("rx_to_main_thread_ms"),
        }
        for key in (
            "Pressure_P",
            "Pressure_R",
            "Tar_print",
            "Tar_refuel",
            "X",
            "Y",
            "Z",
            "P",
            "R",
            "Tar_X",
            "Tar_Y",
            "Tar_Z",
            "Tar_P",
            "Tar_R",
            "Print_width",
            "Refuel_width",
            "Disp_freq",
            "drop_total",
            "drop_remain",
            "print_active",
            "refuel_active",
            "Flashes",
            "Flash_width",
            "Ext_counter",
        ):
            if key in sample:
                out[key] = self._coerce_optional_int(sample.get(key))
        observed_ms = self._relative_ms(sample.get("monotonic_ns"), request_created_monotonic_ns)
        if observed_ms is not None:
            out["observed_ms"] = observed_ms
        return out

    @staticmethod
    def _status_latency_distribution(values):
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

    def _capture_mcu_log_history(self, reader, capture_reason):
        captured_at_monotonic_ns = int(time.monotonic_ns())
        connection = self.evidence.current
        start = connection.get("start", {}).get("monotonic_ns")
        if reader is None:
            return {
                "source": "unavailable",
                "capture_reason": str(capture_reason or "snapshot"),
                "captured_at_monotonic_ns": captured_at_monotonic_ns,
                "entry_limit": 0,
                "retained_count": 0,
                "possibly_truncated": False,
                "entries": [],
            }

        try:
            entries = reader.get_recent_messages()
            history = getattr(reader, "message_history", None)
            entry_limit = min(int(getattr(history, "maxlen", None) or len(entries)), 256)
            truncated = bool(entry_limit and len(entries) >= entry_limit)
            tail = bounded_tail(entries, entry_limit)
            entries = []
            for entry in tail:
                if start and (entry.get("monotonic_ns") or 0) < start:
                    continue  # A debug reader can outlive multiple serial connections.
                text = str(entry.get("text") or "")
                truncated |= len(text) > 512
                entries.append({**entry, "text": text[:512]})
            return {
                "source": "log_reader",
                "generation": connection.get("generation"),
                "excluded_older_or_undated": len(tail) - len(entries),
                "capture_reason": str(capture_reason or "snapshot"),
                "captured_at_monotonic_ns": captured_at_monotonic_ns,
                "entry_limit": entry_limit,
                "retained_count": len(entries),
                "possibly_truncated": truncated,
                "entries": entries,
            }
        except Exception as exc:
            return {
                "source": "unavailable",
                "capture_reason": str(capture_reason or "snapshot"),
                "captured_at_monotonic_ns": captured_at_monotonic_ns,
                "entry_limit": 0,
                "retained_count": 0,
                "possibly_truncated": False,
                "error": str(exc) or exc.__class__.__name__,
                "entries": [],
            }

    def _mcu_log_history_for_snapshot(self, reason):
        return self._capture_mcu_log_history(
            getattr(self, "log_reader", None),
            f"fault_snapshot:{reason}",
        )

    def get_status_delivery_diagnostics(self):
        """Return bounded main-thread delivery statistics for received status frames."""
        samples = list(self.status_history)
        latencies = [
            sample.get("rx_to_main_thread_ms")
            for sample in samples
            if sample.get("rx_to_main_thread_ms") is not None
        ]
        quartile_size = max(1, len(latencies) // 4) if latencies else 0
        first_quartile = latencies[:quartile_size] if quartile_size else []
        last_quartile = latencies[-quartile_size:] if quartile_size else []
        return {
            "received_count": int(getattr(self, "_status_sample_count", 0)),
            "retained_count": len(samples),
            "history_capacity": int(self.status_history.maxlen or 0),
            "rx_to_main_thread_ms": self._status_latency_distribution(latencies),
            "first_quartile_rx_to_main_thread_ms": self._status_latency_distribution(first_quartile),
            "last_quartile_rx_to_main_thread_ms": self._status_latency_distribution(last_quartile),
        }

    def _find_command_by_number(self, command_number):
        command_number = self._coerce_optional_int(command_number)
        if command_number is None:
            return None
        for command in list(getattr(self.command_queue, "queue", [])):
            if getattr(command, "command_number", None) == command_number:
                return command
        for command in list(getattr(self.command_queue, "completed", [])):
            if getattr(command, "command_number", None) == command_number:
                return command
        return None

    def get_active_command_snapshot(self, command_number):
        """Return retained nonterminal command metadata without machine I/O."""
        command = self._find_command_by_number(command_number)
        if command is None:
            return None
        status = str(getattr(command, "status", "") or "")
        if status not in {"Added", "Sent", "Accepted", "Executing"}:
            return None
        return {
            "command_number": int(getattr(command, "command_number", 0) or 0),
            "command_type": str(getattr(command, "command_type", "") or "").upper(),
            "param1": int(getattr(command, "param1", 0) or 0),
            "param2": int(getattr(command, "param2", 0) or 0),
            "param3": int(getattr(command, "param3", 0) or 0),
            "status": status,
        }

    @staticmethod
    def _confirmed_clear_frontier(status: dict) -> int | None:
        # Only one of the two MCU status chunks carries queue depth.
        depth = status.get("cmd_depth")
        paused = status.get("Transport_paused")
        if type(depth) is not int or depth != 0:
            return None
        if not isinstance(paused, int) or paused != 0:
            return None

        current = status.get("Current_command")
        retired = status.get("Last_retired", status.get("Last_completed"))
        if type(current) is not int or type(retired) is not int:
            return None
        if current != retired or not 0 <= retired <= 0xFFFFFFFF:
            return None
        if status.get("Last_accepted", retired) != retired:
            return None
        return retired

    def _align_command_counter_after_clear(self, last_retired_command):
        last_retired = self._coerce_optional_int(last_retired_command)
        if last_retired is None:
            return
        if len(getattr(self.command_queue, "queue", [])) != 0:
            return
        # The next queued callback can still dispute the receipt carried
        # by the very status that settles CLEAR. Keep it for evidence only.
        cmd = self._pending_dispense
        if cmd and cmd.dispense_observer:
            cmd.dispense_cleared = True
            self._settle_buffered_dispense()
        else:
            self._pending_dispense = None
        self.command_queue.command_number = max(0, int(last_retired))
        self._session_sent = self.command_queue.command_number

    def get_xy_motion_recovery_state(self):
        return str(getattr(self, "_xy_motion_recovery_state", "idle") or "idle")

    def _set_xy_motion_recovery_state(self, state):
        state = str(state or "idle")
        previous_state = self.get_xy_motion_recovery_state()
        self._xy_motion_recovery_state = state
        if state == "idle":
            if str(getattr(self, "_command_queue_blocked_reason", "") or "").startswith("xy_"):
                self._command_queue_blocked_reason = None
            self._xy_rehome_command_numbers.clear()
        elif state == "home_required":
            self._command_queue_blocked_reason = "xy_rehome_required"
        elif state == "home_in_progress":
            self._command_queue_blocked_reason = "xy_rehome_in_progress"
        else:
            self._command_queue_blocked_reason = "xy_motion_failure"
        if state != previous_state:
            self.xy_motion_recovery_state_changed.emit(state)

    def _reset_xy_motion_recovery(self, reason=None):
        report = getattr(self, "_xy_motion_fault_report", None)
        if report:
            self._record_black_box_event(
                "gantry_motion_recovery_reset",
                {
                    "reason": str(reason or "session_reset"),
                    "failed_command_number": report.get("failed_command_number"),
                },
            )
        self._xy_motion_fault_report = None
        self._xy_motion_fault_key = None
        self._xy_rehome_batch_queuing = False
        self._xy_rehome_batch_index = 0
        self._xy_rehome_command_numbers.clear()
        self._awaiting_first_status_after_hello = False
        self._set_xy_motion_recovery_state("idle")

    def _first_local_nonterminal_after(self, completed_frontier):
        completed = int(completed_frontier or 0)
        candidates = [
            command
            for command in list(getattr(self.command_queue, "queue", []))
            if int(getattr(command, "command_number", 0) or 0) > completed
            and str(getattr(command, "status", "")) not in {"Completed", "Canceled"}
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda command: int(command.command_number))

    @staticmethod
    def _has_reconnect_gantry_status(data: dict) -> bool:
        # Decide from one frame. The position chunk omits cmd_depth even when paused.
        for field in ("cmd_depth", "Current_command", "Last_completed", "Last_accepted", "Last_retired"):
            value = data.get(field)
            if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
                return False
        for field in ("Transport_paused", "Pause_watermark_reached"):
            value = data.get(field)
            if not isinstance(value, int) or value not in (0, 1):
                return False
        return True

    def _detect_xy_motion_fault(self, data):
        if getattr(self, "regulator_motion_fault", None):
            return None
        if self.get_xy_motion_recovery_state() != "idle":
            return None
        if getattr(self, "_transport_fault_report", None):
            return None
        if getattr(self, "_session_recovery_in_progress", False):
            return None
        if getattr(self, "_goodbye_seq32", None) is not None:
            return None
        if not bool(data.get("Transport_paused", False)):
            return None
        if bool(data.get("Pause_watermark_reached", False)):
            return None

        depth = self._coerce_optional_int(data.get("cmd_depth"))
        current = self._coerce_optional_int(data.get("Current_command"))
        completed = self._coerce_optional_int(data.get("Last_completed"))
        accepted = self._coerce_optional_int(data.get("Last_accepted"))
        retired = self._coerce_optional_int(data.get("Last_retired"))
        if None in {depth, current, completed, accepted, retired}:
            return None
        if depth != 0:
            return None

        source = None
        failed_command = None
        if (
            getattr(self, "_awaiting_first_status_after_hello", False)
            and current == 0
            and completed == 0
            and accepted == 0
            and retired == 0
        ):
            source = "post_hello_latched_status"
        elif current == retired == accepted and retired > completed:
            if self._waiting_for_post_clear_status or self._pending_clear_request is not None:
                return None
            failed_command = self._first_local_nonterminal_after(completed)
            if (
                failed_command is None
                or failed_command.command_type not in GANTRY_TERMINAL_COMMAND_TYPES
            ):
                return None
            source = "terminal_frontier"
        else:
            return None

        failed_seq32 = (
            int(failed_command.command_number)
            if failed_command is not None
            else None
        )
        fault_key = (
            int(getattr(self, "_transport_epoch", 0)),
            source,
            failed_seq32,
            completed,
            retired,
        )
        if fault_key == getattr(self, "_xy_motion_fault_key", None):
            return None
        failed_command_type = (
            str(failed_command.command_type)
            if failed_command is not None
            else None
        )
        if failed_command_type == "ABSOLUTE_XY":
            failed_axis = "XY"
        elif failed_command_type and failed_command_type[-1:] in {"X", "Y", "Z"}:
            failed_axis = failed_command_type[-1]
        else:
            failed_axis = None
        return {
            "fault_key": fault_key,
            "source": source,
            "failed_command_number": failed_seq32,
            "failed_command_type": failed_command_type,
            "failed_axis": failed_axis,
            "frontiers": {
                "current": current,
                "completed": completed,
                "accepted": accepted,
                "retired": retired,
                "depth": depth,
            },
        }

    def _set_regulator_recovery(self, state):
        if self.regulator_recovery_state != state:
            self.regulator_recovery_state = state
            self.regulator_recovery_changed.emit(state)

    def _invalidate_regulator_session(self):
        if self._diagnostic_pending:
            self._finish_diagnostic(self._diagnostic_pending, "unavailable")
        if self._rack_transfer:
            self._rack_transfer.abort("Transport session ended.")
        self._operator_pause = None
        self._deferred_array_stop = None
        if self._dispense_review:
            self._dispense_review = None
            self.dispense_recovery_changed.emit()
        self._pending_dispense = None
        self._last_verified_dispense = None
        self._last_cleared_dispense = None
        self._regulator_session = 0
        self._idle_dispense_frontier = None
        self._idle_dispense_at_ns = 0
        self.homed = False
        self.location = "Unknown"
        self._regulator_clear_counters = None
        self._regulator_receipt = self._regulator_request = None
        self._regulator_timer.stop()
        if self.regulator_motion_fault:
            self._set_regulator_recovery("unavailable")

    def _regulator_recovery_timeout(self):
        if self.regulator_recovery_state not in ("home_pending", "homing"):
            return
        self._regulator_request = self._regulator_receipt = None
        self._set_regulator_recovery("unavailable")
        self.error_occurred.emit("Regulator recovery was not confirmed. Keep clear and reconnect to check the machine.")

    def regulator_recovery_snapshot(self):
        report = self.regulator_motion_fault
        if not report:
            return {}
        return {
            "state": self.regulator_recovery_state,
            "regulator": report["regulator"], "phase": report["phase"],
            "failure_reason": report["failure_reason"],
            "fault_id": report.get("fault_id"),
            "session": self._regulator_session,
            "receipt": self._regulator_receipt,
        }

    def request_regulator_recovery(self):
        if (
            self.regulator_recovery_state != "home_required" or not self.regulator_motion_fault
            or not self._regulator_receipt or self._regulator_request or not self._regulator_session
            or not self._transport_capabilities & TRANSPORT_CAP_REGULATOR_MOTION
            or self._disconnect_in_progress or self._awaiting_first_status_after_hello
            or not self._transport_ready or self._transport_fault_report or self._pending_clear_request
            or self._waiting_for_post_clear_status or self.command_queue.queue
            or not self._reader_dispatch_ready()
        ):
            return False
        request = self._alloc_ctl_seq32()
        frame = build_frame(
            RECOVER_REGULATORS, request, p1=self.regulator_motion_fault["fault_id"],
            p2=self._regulator_session, p3=self._regulator_receipt,
        )
        self._regulator_request = request
        self._set_regulator_recovery("home_pending")
        self._regulator_timer.start(35000)
        try:
            self._write_frame(frame)
        except Exception:
            self._regulator_timer.stop()
            self._regulator_recovery_timeout()
            return False
        self._record_black_box_event("regulator_recovery_requested", {
            "seq32": request, "fault_id": self.regulator_motion_fault["fault_id"],
        })
        return True

    _regulator_queue_empty = staticmethod(regulator_queue_empty)

    @property
    def supports_dispense_results(self):
        required = TRANSPORT_CAP_REGULATOR_MOTION | TRANSPORT_CAP_DISPENSE_RESULT
        return bool(self._transport_ready and self._regulator_session and
                    self._transport_capabilities & required == required)

    def rack_idle(self, *, review=False):
        """Fresh idle status from this connection. No array receipt capability required."""
        return self.rack_idle_blocker(review=review) is None

    def rack_idle_blocker(self, *, review=False):
        """Describe the first failed check without sampling the receiver a second time."""
        if not self._transport_ready or not self._regulator_session or self._disconnect_in_progress:
            return "The printer connection is not ready."
        if self._awaiting_first_status_after_hello or self._session_recovery_in_progress:
            return "Wait for the printer to confirm its status after connecting."
        if self._transport_fault_report:
            return "A communication fault needs attention."
        if self._pending_clear_request or self._waiting_for_post_clear_status or self._clear_unconfirmed:
            return "The printer has not confirmed Clear Queue."
        if self._operator_pause:
            return "The printer is paused or has not confirmed Resume."
        if self._queue_gap_repair or self._pending_dispense or self.command_queue.queue:
            return "The command queue or a dispense is still pending."
        if self._idle_dispense_frontier != self.command_queue.command_number:
            return "The printer has not confirmed idle after the last command."
        age = time.monotonic_ns() - self._idle_dispense_at_ns
        if not 0 <= age < self._mcu_response_timeout_ms * 1_000_000:
            return "The idle report is stale. Wait for a fresh printer update."
        reason = self._reader_dispatch_blocker(require_empty_buffer=True)
        if reason is not None or review:
            return reason
        if self._tx_paused or self._command_queue_blocked_reason:
            return "The command queue is paused or blocked."
        if self.regulator_motion_fault or self.get_xy_motion_recovery_state() != "idle":
            return "Regulator or gantry recovery is still required."
        return None

    def array_recovery_boundary(self):
        """Return a session-bound idle frontier, never a proof of delivered pulses."""
        self._start_reader_snapshot = None
        self._last_array_recovery_blocker = self._array_recovery_blocker()
        if self._last_array_recovery_blocker:
            return None
        return self._regulator_session, self._idle_dispense_frontier

    def _array_recovery_blocker(self):
        """Capture the first refusal without resampling a changing reader."""
        if not self.supports_dispense_results:
            return "dispense_results_unavailable"
        if self._disconnect_in_progress:
            return "disconnect_in_progress"
        if self._awaiting_first_status_after_hello:
            return "awaiting_first_status"
        if self._session_recovery_in_progress:
            return "session_recovery_in_progress"
        if self.regulator_motion_fault:
            return "regulator_motion_fault"
        if self.get_xy_motion_recovery_state() != "idle":
            return "xy_motion_recovery_active"
        if self._transport_fault_report:
            return "transport_fault"
        if self._pending_clear_request:
            return "pending_clear_request"
        if self._waiting_for_post_clear_status:
            return "waiting_for_post_clear_status"
        if self._pending_dispense:
            return "pending_dispense"
        if self._command_queue_blocked_reason:
            return "command_queue_blocked"
        if self._tx_paused:
            return "tx_paused"
        if self._sequence_pause:
            return "sequence_pause"
        if self._operator_pause:
            return "operator_pause"
        if self.command_queue.queue:
            return "command_queue_not_empty"
        if self._idle_dispense_frontier != self.command_queue.command_number:
            return "idle_frontier_mismatch"
        if time.monotonic_ns() - self._idle_dispense_at_ns >= self._mcu_response_timeout_ms * 1_000_000:
            return "idle_frontier_stale"
        # Preserve the exact observation behind a supervised Start decision.
        # A second sample can miss a fragment, or hide a failed delivery.
        if self._pickup_guard and self._pickup_guard.starting and isinstance(self.reader, SerialReader):
            state = self.reader.receive_snapshot()
            stamp = state["monotonic_ns"]
            age_ns = time.monotonic_ns() - stamp if stamp is not None else -1
            if (self.reader.ser is self.ser and not state["stopped"] and not state["delivery_failed"]
                    and 0 <= age_ns < self._mcu_response_timeout_ms * 1_000_000
                    and (state["last_rejection_ns"] or 0) < self._idle_dispense_at_ns):
                self._start_reader_snapshot = state
            return self._reader_dispatch_blocker(require_empty_buffer=True, snapshot=state)
        return self._reader_dispatch_blocker(require_empty_buffer=True)

    def _dispense_drain_ready(self, cmd):
        """Wait for the observed burst, never for a quiet interval on the line."""
        if cmd.dispense_drain_failed:
            return False
        if cmd.dispense_reader_generation is None:
            return self._reader_dispatch_ready(require_empty_buffer=True)
        reader = self.reader
        if (not isinstance(reader, SerialReader) or reader.ser is not self.ser
                or reader.generation != cmd.dispense_reader_generation):
            return False
        state = reader.receive_snapshot()
        rejected = state["last_rejection_ns"]
        now = time.monotonic_ns()
        expired = (cmd.dispense_drain_started_ns is not None
                   and now - cmd.dispense_drain_started_ns >= self._mcu_response_timeout_ms * 1_000_000)
        if expired or cmd.dispense_received_ns is None or (
                rejected is not None and rejected >= cmd.dispense_received_ns):
            cmd.dispense_drain_failed = True
            self._handle_transport_fault(
                "Incomplete dispense evidence. Hold the plate and preserve its folder.",
                fault_code="dispense_unverified", details={"command_number": cmd.command_number})
            return False
        if not self._reader_dispatch_ready(require_empty_buffer=True, snapshot=state):
            if cmd.dispense_drain_started_ns is None:
                cmd.dispense_drain_started_ns = now
            return False
        cmd.dispense_drain_started_ns = None
        return True

    def _review_reader_clean(self, review, *, finishing=None):
        cmd = review.command
        reader = self.reader
        if (cmd.dispense_conflict or cmd.dispense_save_failed or cmd.dispense_drain_failed
                or not isinstance(reader, SerialReader) or reader.ser is not self.ser
                or review.generation != reader.generation):
            return False
        state = reader.receive_snapshot()
        rejected = state["last_rejection_ns"]
        if rejected is not None and rejected >= review.since_ns:
            return False
        if finishing is not None:
            # BYE_DONE closes the port inside its callback. It has to be
            # the only remaining frame, with no fragment behind it.
            return (state["processed_count"] + 1 == finishing == state["frame_count"]
                    and not state["decoding"] and not state["delivery_failed"] and not state["stopped"]
                    and not state["buffered_bytes"] and not state["read_backlog"]
                    and state["monotonic_ns"] is not None
                    and time.monotonic_ns() - state["monotonic_ns"] < self._mcu_response_timeout_ms * 1_000_000)
        return self._reader_dispatch_ready(require_empty_buffer=True, snapshot=state)

    def _observe_review_ack(self, ack):
        """Only matched ACK waits on the live reader can witness a transition."""
        review = self._dispense_review
        frame = ack.get("__host_rx_sequence")
        seq = ack.get("seq32")
        code = ack.get("ack_cmd")
        if (type(frame) is not int or frame <= review.ack_frame or type(seq) is not int
                or ack.get("__host_rx_generation") != review.generation
                or ack.get("__host_rx_monotonic_ns", 0) < review.since_ns):
            return
        if review.phase == "bye_ack" and code == BYE_ACK and seq == self._goodbye_seq32:
            review.phase = "bye_done"
        elif review.phase == "bye_done" and code == BYE_DONE and seq == self._goodbye_seq32:
            if not self._review_reader_clean(review, finishing=frame):
                return
            review.phase = "reconnect"
        elif review.phase == "hello" and code == HELLO_ACK:
            review.phase = "active"
            review.ack_sequence = 0
        elif review.phase == "active" and code == CMD_QUEUE_ACK:
            command = self._find_command_by_number(seq)
            if (not command or command.command_type in DISPENSE_COMMAND_TYPES or not command.send_attempts
                    or command.lifecycle_ns["sent"] is None
                    or ack.get("ack_result") not in ("accepted", "duplicate")
                    or not review.command.command_number < seq <= self._session_sent
                    or self._regulator_session != review.command.param3
                    or ack["__host_rx_monotonic_ns"] < command.lifecycle_ns["sent"]):
                return
            review.ack_sequence = seq
        else:
            return
        review.ack_frame = frame
        review.idle_confirmed = False

    def _reject_unusable_dispense(self, cmd):
        # Presence without a decoded receipt means the evidence cannot be
        # attributed, even to a particular session. Revoke the live writer
        # before any fault callbacks. The existing durable intent/hold is
        # sufficient even if the entire volume is now unavailable.
        cmd.dispense_drain_failed = True
        cmd.close_dispense_observation = None
        self._dispense_review = None
        self._handle_transport_fault(
            "Malformed or duplicated dispense result. Delivery remains unresolved. "
            "Hold the plate and preserve its folder.",
            fault_code="dispense_unverified", details={"command_number": cmd.command_number})
        self.dispense_recovery_changed.emit()

    def _dispense_blocked(self, command=None):
        if self._dispense_review or self._transport_fault_report:
            return True
        experiment = getattr(self.model, "experiment_model", None)
        check = getattr(experiment, "has_interrupted_dispense", None)
        sending = None
        if (command and command.tracked_dispense and command.dispense_writer
                and not command.dispense_drain_failed):
            sending = (command.kwargs.get("execution_intent_id"), command.param3, command.command_number)
        return callable(check) and check(sending=sending) is True

    def can_verify_interrupted_dispense(self):
        review = self._dispense_review
        if not review:
            return False
        cmd = review.command
        return bool(cmd.close_dispense_observation and cmd.dispense_owner and cmd.dispense_owner())

    def detach_dispense_review(self):
        """An explicit change of live plate must never carry the old writer."""
        if self._dispense_review:
            self._dispense_review.command.close_dispense_observation = None
            self._dispense_review = None
            self.dispense_recovery_changed.emit()

    def _observe_review_status(self, data):
        review = self._dispense_review
        cmd = review.command
        raw = data.get("Dispense_result")
        # Ordinary session handling is disabled during shutdown. A late
        # contradiction is still evidence until the new session is proven.
        if (isinstance(raw, dict)
                and (raw.get("session"), raw.get("sequence")) == (cmd.param3, cmd.command_number)
                and not cmd.dispense_conflict):
            try:
                observed = DispenseResult(**raw)
                if observed != cmd.dispense_result:
                    self._latch_dispense_conflict(cmd, observed)
            except Exception as exc:
                self._dispense_review = None
                self._handle_transport_fault(f"Late dispense conflict. {exc}", fault_code="dispense_unverified")
                self.dispense_recovery_changed.emit()
                return
        seq = review.ack_sequence
        if seq is None:
            return
        if ("Dispense_result" in data or data.get("__host_rx_generation") != review.generation
                or data.get("__host_rx_sequence", 0) <= review.ack_frame
                or (data.get("Regulator_motion") or {}).get("session") != self._regulator_session
                or any(data.get(k) != seq for k in (
                    "Last_accepted", "Current_command", "Last_completed", "Last_retired"))
                or data.get("Transport_paused") != 0 or data.get("Pause_watermark_reached") != 0):
            review.idle_confirmed = False
        elif "cmd_depth" in data:
            review.idle_confirmed = self._regulator_queue_empty(data)

    def _release_dispense_review(self):
        review = self._dispense_review
        if (not review.idle_confirmed or self._queue_gap_repair
                or self.array_recovery_boundary() != (self._regulator_session, review.ack_sequence)
                or not self._review_reader_clean(review)):
            return
        cmd = review.command
        close, cmd.close_dispense_observation = cmd.close_dispense_observation, None
        try:
            close()
        except Exception as exc:
            cmd.dispense_save_failed = True
            self._dispense_review = None
            self._handle_transport_fault(
                "Could not finalize interrupted dispense evidence. "
                f"Keep the plate on hold and preserve its folder. {exc}",
                fault_code="dispense_unverified")
            self.dispense_recovery_changed.emit()
            return
        self._dispense_review = None
        self.dispense_recovery_changed.emit()

    def _latch_dispense_conflict(self, cmd, result):
        # Latch before any I/O. A later repeat of either observation
        # must never release this command, including during CLEAR.
        cmd.dispense_conflict = result
        cmd.dispense_writer = None
        cmd.close_dispense_observation = None
        self._tx_paused = True
        self._record_black_box_event("dispense_conflict", {
            "first": cmd.dispense_result.to_dict(), "second": result.to_dict(),
        })
        if cmd.dispense_observer:
            try:
                cmd.dispense_observer(result)
            except OSError as exc:
                cmd.dispense_save_failed = True
                raise RuntimeError("Conflicting dispense results. Could not save the conflict. "
                                   "Hold the plate and preserve the original folder.") from exc
        raise ValueError("Conflicting terminal dispense results. Hold the plate for investigation.")

    def _finish_dispense_receipt(self, cmd):
        if cmd.dispense_writer:
            cmd.dispense_save_failed = True
            cmd.dispense_writer(cmd.dispense_result)
            cmd.dispense_save_failed = False
            cmd.dispense_writer = None
            if cmd.close_dispense_observation and cmd.dispense_reader_generation is not None:
                self._dispense_review = _DispenseReview(
                    cmd, cmd.dispense_reader_generation, cmd.dispense_received_ns, self.port)
            if not cmd.dispense_result.success:
                self.dispense_recovery_changed.emit()
        # File I/O can release the GIL. A new status or partial frame may
        # have arrived while the checkpoint was being committed.
        if cmd.dispense_result.success and self._dispense_drain_ready(cmd):
            cmd.dispense_verified = True
            self._last_verified_dispense = cmd
            self._pending_dispense = None

    def _settle_buffered_dispense(self):
        """Finish after the reader drains, even if the last callback was an ACK."""
        cmd = self._pending_dispense
        if not cmd or cmd.param3 != self._regulator_session:
            return
        if cmd.dispense_save_failed or cmd.dispense_conflict:
            return
        success = bool(cmd.dispense_result and cmd.dispense_result.success)
        if not cmd.dispense_cleared and not (cmd.dispense_retired and (success or cmd.dispense_writer)):
            return
        if not self._dispense_drain_ready(cmd):
            return
        # CLEAR can collect evidence but must never run the success handler.
        if cmd.dispense_retired and not (success and cmd.dispense_cleared):
            if success and (self._pending_clear_request or self._waiting_for_post_clear_status
                            or self._transport_fault_report or self.regulator_motion_fault
                            or cmd.status == "Canceled"):
                return
            try:
                self._finish_dispense_receipt(cmd)
            except Exception as exc:
                self._handle_transport_fault(f"Could not save dispense evidence. {exc}",
                                             fault_code="dispense_unverified")
                return
        if cmd.dispense_cleared:
            if not self._dispense_drain_ready(cmd):
                return
            # CLEAR retires queue work. It does not stop the MCU reporting
            # the last accepted command. Keep an evidence-only reference.
            if cmd.dispense_result:
                self._last_cleared_dispense = cmd
            self._pending_dispense = None
        elif cmd.dispense_verified:
            # Replay only the four matching counters verified before deferral.
            seq = cmd.command_number
            # A nested Qt event during the credit callback can deliver Resume
            # feedback before the controller registers the continuation.
            self._completing_dispense = cmd
            try:
                self.update_command_numbers(seq, seq, seq, seq)
            finally:
                self._completing_dispense = None

    def _observe_dispense_result(self, data, motion):
        """Process evidence before fault handling can retire the local queue.

        Keep one independent reference through CLEAR_ACK and regulator faults.
        The printer can still be draining an armed timer on the first fault frame.
        """
        cmd = self._pending_dispense
        late = data.get("Dispense_result")
        for prior in (self._last_verified_dispense, self._last_cleared_dispense):
            if (not prior or not isinstance(late, dict) or prior.dispense_conflict
                    or (late.get("session"), late.get("sequence")) != (prior.param3, prior.command_number)
                    or prior.param3 != self._regulator_session):
                continue
            try:
                observed = DispenseResult(**late)
                if observed != prior.dispense_result:
                    self._latch_dispense_conflict(prior, observed)
            except Exception as exc:
                self._handle_transport_fault(f"Late dispense conflict. {exc}", fault_code="dispense_unverified")
                return bool(motion["state"] or self._pending_clear_request)
        if cmd is None:
            return True
        seq = cmd.command_number
        fault = motion["state"] != 0
        clearing = bool(self._pending_clear_request or self._waiting_for_post_clear_status)
        completed = data.get("Last_completed")
        retired = data.get("Last_retired")
        terminal = any(type(x) is int and x >= seq for x in (completed, retired))
        raw = data.get("Dispense_result")
        try:
            if cmd.param3 != self._regulator_session or not self.supports_dispense_results:
                raise ValueError("Dispense session or capability changed")
            if raw is None and "Dispense_result" in data:
                raise ValueError("Malformed or duplicated dispense result")
            result = DispenseResult(**raw) if raw is not None else None
            if result and (result.session != cmd.param3 or result.sequence < seq):
                result = None  # Delayed status. Never use its counters as evidence.
            if result is None:
                if fault or clearing or not terminal:
                    return True
                cmd.missing_receipts += 1
                if cmd.missing_receipts < 3:
                    return False  # Both alternating status frames repeat the result.
                raise ValueError("Missing terminal dispense result")
            if result.sequence != seq or (cmd.dispense_result is None and result.requested != cmd.param1):
                raise ValueError("Wrong dispense command or requested count")
            if (cmd.dispense_save_failed or cmd.dispense_conflict
                    or (cmd.dispense_drain_failed and cmd.dispense_result is None)):
                return fault or clearing
            matching_retirement = (
                (retired, data.get("Current_command"), data.get("Last_accepted")) == (seq,) * 3
                and type(completed) is int and 0 <= completed <= seq
                and (not result.success or completed == seq)
            )
            if cmd.dispense_result is None:
                self._record_black_box_event("dispense_result", {
                    "well_id": cmd.kwargs.get("well_id"), "stock_id": cmd.kwargs.get("stock_id"),
                    "intent_id": cmd.kwargs.get("execution_intent_id"), **result.to_dict(),
                })
                # Never retry a failed transaction from a repeated status frame.
                cmd.dispense_save_failed = True
                # Always stage a reader-delivered interruption. Its retirement
                # can precede a contradiction in another batch. Synchronous
                # simulations can provide a final, completed result directly.
                interrupted = not result.success and ("__host_rx_generation" in data or completed != seq)
                if cmd.dispense_observer and (
                        interrupted or not matching_retirement
                        or not self._reader_dispatch_ready(require_empty_buffer=True)):
                    cmd.dispense_reader_generation = data.get("__host_rx_generation")
                    cmd.dispense_received_ns = data.get("__host_rx_monotonic_ns")
                    cmd.dispense_observer(result)
                else:
                    cmd.dispense_writer(result)
                    cmd.dispense_writer = None
                cmd.dispense_save_failed = False
                cmd.dispense_result = result
            elif result != cmd.dispense_result:
                self._latch_dispense_conflict(cmd, result)
            if not result.success and matching_retirement:
                cmd.dispense_retired = True
                if (cmd.dispense_writer and cmd.dispense_reader_generation is None
                        and self._reader_dispatch_ready(require_empty_buffer=True)):
                    self._finish_dispense_receipt(cmd)
            if fault:
                motion["dispense_result"] = result.to_dict()
                motion["dispense_summary"] = result.summary()
                if self.regulator_motion_fault and self.regulator_motion_fault["fault_id"] == motion["fault_id"]:
                    self.regulator_motion_fault["dispense_result"] = result.to_dict()
                    self.regulator_motion_fault["dispense_summary"] = motion["dispense_summary"]
            if clearing or cmd.dispense_cleared or self._transport_fault_report or cmd.status == "Canceled":
                return True  # Evidence only. Never replay an old success handler.
            if not result.success:
                if fault:
                    return True
                # An earlier failed move may have canceled this unstarted
                # dispense. Keep the existing gantry CLEAR and home path.
                if (not result.print_starts and data.get("Transport_paused") == 1
                        and retired == seq and type(completed) is int and completed < seq - 1):
                    prior = self._first_local_nonterminal_after(completed)
                    if prior and prior.command_type in GANTRY_TERMINAL_COMMAND_TYPES:
                        return True
                raise ValueError(
                    f"Dispense stopped ({result.reason}). {result.summary()} "
                    "Liquid volume is uncertain. Check the machine and clear the queue."
                )
            if not terminal:
                return True  # Printer finished before orchestrator retirement.
            if not matching_retirement:
                raise ValueError("Dispense result and command counters disagree")
            if fault and (not motion.get("current_session") or motion.get("last_completed") != seq
                          or motion.get("failed_command_number") == seq):
                return True
            cmd.dispense_retired = True
            if cmd.dispense_reader_generation is None and self._reader_dispatch_ready(require_empty_buffer=True):
                self._finish_dispense_receipt(cmd)
        except Exception as exc:
            message = f"Could not verify dispense {seq}. {exc}"
            if fault or clearing:
                # The regulator interlock and settled CLEAR must still run.
                if cmd.dispense_conflict:
                    self._handle_transport_fault(message, fault_code="dispense_unverified",
                                                 details={"command_number": seq})
                if not cmd.missing_receipts:
                    self.error_occurred.emit(message)
                    cmd.missing_receipts = 1
                motion["progress_error"] = message
                return True
            self._handle_transport_fault(message, fault_code="dispense_unverified",
                                         details={"command_number": seq})
            return False
        return True

    def _observe_regulator_status(self, data):
        """Return False for frames that must not reach normal queue reconciliation."""
        if not self._transport_capabilities & TRANSPORT_CAP_REGULATOR_MOTION:
            return "Regulator_motion" not in data
        if not self._transport_ready or self._disconnect_in_progress or not self._regulator_session:
            return False
        motion = data.get("Regulator_motion")
        if not motion or not isinstance(motion, dict):
            self._handle_transport_fault(
                "Missing or invalid regulator status. Reconnect before issuing commands.",
                fault_code="invalid_regulator_status",
            )
            return False
        if motion["session"] != self._regulator_session:
            return False
        if not self._observe_dispense_result(data, motion):
            return False
        state = motion["state"]
        if state == 0:
            if not self.regulator_motion_fault:
                return True
            if (
                self.regulator_recovery_state not in ("home_pending", "homing")
                or not self._regulator_request or self._regulator_request != motion["attempt"]
                or self._regulator_receipt != motion["clear_seq"]
                or self.regulator_motion_fault["fault_id"] != motion["fault_id"]
                or self._transport_fault_report or self._pending_clear_request
                or data.get("Transport_paused") != 0 or not self._regulator_queue_empty(data)
                or self._regulator_clear_counters != (data["Last_retired"], data["Last_completed"])
                or self.command_queue.queue
            ):
                return False
            self._regulator_timer.stop()
            self._record_black_box_event("regulator_recovery_verified", motion)
            self._regulator_clear_counters = None
            self._regulator_receipt = self._regulator_request = None
            self.regulator_motion_fault = None
            self._tx_paused = False
            self.begin_execution_timer()
            self._set_regulator_recovery("idle")
            return True

        self._tx_paused = True
        if not self.regulator_motion_fault:
            completed = None
            if motion["current_session"] and motion["last_completed"] == data.get("Last_completed"):
                completed = motion["last_completed"]
            self._latch_regulator_motion_fault(motion, completed_in_session=completed)
        if self.regulator_motion_fault.get("fault_id") != motion["fault_id"]:
            self._set_regulator_recovery("unavailable")
            return False
        self._awaiting_first_status_after_hello = False
        if state == 1:
            if self.regulator_recovery_state != "clear_pending":
                failed = self._regulator_request is not None
                self._regulator_timer.stop()
                self._regulator_request = self._regulator_receipt = None
                self._set_regulator_recovery("clear_required")
                if failed:
                    self.error_occurred.emit(
                        "Regulator recovery stopped or could not be verified. Check both sensors, "
                        "the pressure readings and the syringes before clearing the queue again."
                    )
        elif state == 2:
            pending = self._pending_clear_request or {}
            if (
                self.regulator_recovery_state == "clear_pending"
                and self._waiting_for_post_clear_status
                and pending.get("seq32") == motion["clear_seq"]
                and data.get("Transport_paused") == 1 and self._regulator_queue_empty(data)
                and self._covers_queue_acceptance(data, data["Last_retired"])
            ):
                self._waiting_for_post_clear_status = False
                self._align_command_counter_after_clear(data["Last_retired"])
                self._regulator_clear_counters = (data["Last_retired"], data["Last_completed"])
                self._regulator_receipt = motion["clear_seq"]
                self._complete_pending_clear_request(status_confirmed=True, status_timed_out=False)
                self._set_regulator_recovery("home_required")
        elif self._regulator_request == motion["attempt"] and self._regulator_receipt == motion["clear_seq"]:
            self._set_regulator_recovery("homing")
        return True

    def _latch_regulator_motion_fault(self, report, *, completed_in_session=None):
        """Stop the host queue on explicit regulator evidence, never on a pause alone.

        The retained fault may be from an earlier session. Only a separately
        confirmed frontier for this session may run completion handlers.
        """
        if self.regulator_motion_fault is not None:
            return
        report = dict(report)
        report["fault_code"] = "regulator_motion_failure"
        self.regulator_motion_fault = report
        if self._rack_transfer:
            self._rack_transfer.abort("Regulator fault during rack transfer.")
        self._fault_generation = self.evidence.current["generation"]
        self.homed = False
        self.location = "Unknown"
        self._tx_paused = True
        self._cancel_all_queue_ack_waits()
        self._cancel_pending_pause_after_requests()
        self._clear_queue_gap_repair("regulator_motion_failure")
        self.stop_execution_timer()
        self._record_black_box_event("regulator_motion_failure", report)
        try:
            snapshot = self._write_black_box_snapshot("regulator_motion_failure", report)
            report["black_box_log_path"] = snapshot.get("path")
            report["black_box_log_error"] = snapshot.get("error")
        except Exception as exc:
            report["black_box_log_error"] = str(exc)
        interrupted = report.get("failed_command_number")
        if (
            completed_in_session is not None
            and not self._awaiting_first_status_after_hello
            and not self._waiting_for_post_clear_status
            and not self._pending_clear_request
            and 0 < completed_in_session <= self.command_queue.command_number
            and (not interrupted or completed_in_session < interrupted)
        ):
            try:
                self.command_queue.complete_confirmed_prefix_before_fault(completed_in_session)
            except Exception as exc:
                # A persistence failure must not suppress the stop notification.
                report["progress_error"] = str(exc)
        # Stop the workflow before the queue-drained signal can finish a sequence.
        try:
            self.regulator_motion_faulted.emit(dict(report))
        finally:
            self.command_queue.cancel_nonterminal_commands()

    def _latch_xy_motion_fault(self, candidate):
        candidate = dict(candidate or {})
        self._xy_motion_fault_key = candidate.pop("fault_key", None)
        self._tx_paused = True
        # A CLEAR already on the wire must still lead to rehoming if it succeeds.
        recovery = "clear_pending" if self._pending_clear_request is not None else "clear_required"
        self._set_xy_motion_recovery_state(recovery)
        if self._rack_transfer:
            self._rack_transfer.abort("Gantry fault during rack transfer.")
        self._cancel_all_queue_ack_waits()
        self._cancel_pending_pause_after_requests()
        self._clear_queue_gap_repair("gantry_motion_failure")
        try:
            self.stop_execution_timer()
        except Exception:
            pass

        payload = {
            "fault_code": "gantry_motion_terminal_failure",
            **candidate,
        }
        self._record_black_box_event("gantry_motion_failure", payload)
        snapshot_result = self._safe_snapshot("gantry_motion_failure", payload)
        failed_axis = candidate.get("failed_axis")
        summary = (
            f"{failed_axis} motion stopped before reaching its commanded endpoint."
            if failed_axis
            else "Gantry motion stopped before reaching its commanded endpoint."
        )
        report = {
            "reason": "gantry_motion_failure",
            "fault_code": "gantry_motion_terminal_failure",
            "summary": summary,
            **candidate,
            "requested_stop": False,
            "port": getattr(self, "port", None),
            "requires_clear": True,
            "requires_homing": True,
            "requires_reset": False,
            "black_box_reason": "gantry_motion_failure",
            "black_box_log_path": snapshot_result.get("path"),
            "black_box_log_queued": bool(snapshot_result.get("queued")),
            "snapshot_id": snapshot_result.get("snapshot_id"),
            "black_box_log_error": snapshot_result.get("error"),
        }
        self._xy_motion_fault_report = dict(report)
        self._record_black_box_event("gantry_motion_failure_reported", report)
        self.xy_motion_faulted.emit(dict(report))
        return report

    def _record_command_event(self, command, event_name):
        metadata = dict(getattr(command, "trace_metadata", {}) or {})
        request_id = metadata.get("request_id")
        request_id = str(request_id) if request_id else None
        observed_ns = int(time.monotonic_ns())
        request_created_monotonic_ns = metadata.get("request_created_monotonic_ns")
        event = {
            "request_id": request_id,
            "event": str(event_name),
            "command_number": int(getattr(command, "command_number", 0)),
            "command_type": str(getattr(command, "command_type", "") or ""),
            "setting_key": metadata.get("setting_key"),
            "requested_value": metadata.get("requested_value"),
            "status": str(getattr(command, "status", "") or ""),
            "observed_monotonic_ns": observed_ns,
            "observed_ms": self._relative_ms(observed_ns, request_created_monotonic_ns),
        }
        self.command_event_history.append(event)
        self._record_black_box_event("command_lifecycle", event)
        if getattr(self, "_telemetry_capture", None) is not None:
            fields = {"epoch": self._transport_epoch, **event}
            if event_name == "sent" and event["command_type"] == "DISPENSE":
                fields.update(pairs=getattr(command, "param1", None),
                              tracked=getattr(command, "tracked_dispense", None))
            observe_telemetry(self, "command", fields)
        command_type = str(getattr(command, "command_type", "") or "").upper()
        lifecycle = str(event_name or "").lower()
        if lifecycle == "canceled":
            lifecycle = EjectionCommandLifecycle.CANCELLED.value
        if command_type in EJECTION_COMMAND_TYPES and lifecycle in {
            item.value for item in EjectionCommandLifecycle
        }:
            try:
                self.ejection_command_event.emit(
                    EjectionCommandEvent(
                        transport_epoch=int(getattr(self, "_transport_epoch", 0)),
                        command_number=int(getattr(command, "command_number", 0)),
                        command_type=command_type,
                        requested_droplet_count=int(getattr(command, "param1", 0)),
                        lifecycle=EjectionCommandLifecycle(lifecycle),
                        monotonic_ns=observed_ns,
                    )
                )
            except (TypeError, ValueError):
                logger.exception("Failed to emit ejection command lifecycle event")

    def register_settings_trace_binding(self, payload):
        payload = dict(payload or {})
        request_id = str(payload.get("request_id") or "")
        if not request_id:
            return None
        commands = []
        for command in list(payload.get("commands") or []):
            item = dict(command or {})
            command_number = self._coerce_optional_int(item.get("command_number"))
            commands.append(
                {
                    "command_number": command_number,
                    "command_type": str(item.get("command_type") or ""),
                    "setting_key": str(item.get("setting_key") or ""),
                    "requested_value": item.get("requested_value"),
                }
            )
        record = {
            "request_id": request_id,
            "context": str(payload.get("context") or ""),
            "requested_settings": dict(payload.get("settings") or payload.get("requested_settings") or {}),
            "timeout_ms": self._coerce_optional_int(payload.get("timeout_ms")),
            "request_created_monotonic_ns": self._coerce_optional_int(payload.get("request_created_monotonic_ns")),
            "completion_command_number": self._coerce_optional_int(payload.get("completion_command_number")),
            "commands": commands,
            "bound_monotonic_ns": int(time.monotonic_ns()),
        }
        self._settings_trace_requests[request_id] = record
        return dict(record)

    def _status_matches_requested_settings(self, latest_status, requested_settings):
        latest_status = dict(latest_status or {})
        requested_settings = dict(requested_settings or {})
        status_map = {
            "flash_delay": "Flash_delay",
            "num_droplets": "Flash_droplets",
        }
        matched_any = False
        for setting_key, status_key in status_map.items():
            if setting_key not in requested_settings:
                continue
            matched_any = True
            if self._coerce_optional_int(latest_status.get(status_key)) != self._coerce_optional_int(requested_settings.get(setting_key)):
                return False
        return matched_any

    def _build_command_trace_summary(self, request_id, request_created_monotonic_ns, command_info):
        command_info = dict(command_info or {})
        command_number = self._coerce_optional_int(command_info.get("command_number"))
        command = self._find_command_by_number(command_number)
        lifecycle_ns = {
            "queued": None,
            "sent": None,
            "accepted": None,
            "executing": None,
            "completed": None,
            "canceled": None,
        }
        status = None
        for event in list(self.command_event_history):
            if str(event.get("request_id") or "") != str(request_id):
                continue
            if self._coerce_optional_int(event.get("command_number")) != command_number:
                continue
            event_name = str(event.get("event") or "")
            observed_ns = self._coerce_optional_int(event.get("observed_monotonic_ns"))
            if event_name in lifecycle_ns and lifecycle_ns[event_name] is None:
                lifecycle_ns[event_name] = observed_ns
            if event.get("status"):
                status = str(event.get("status"))
        if command is not None:
            status = str(getattr(command, "status", status or ""))
            for key in lifecycle_ns:
                if lifecycle_ns[key] is None:
                    lifecycle_ns[key] = self._coerce_optional_int(getattr(command, "lifecycle_ns", {}).get(key))
        if not status:
            status = "NotQueued" if command_number is None else "Unknown"
        return {
            "command_number": command_number,
            "command_type": str(command_info.get("command_type") or ""),
            "setting_key": str(command_info.get("setting_key") or ""),
            "requested_value": command_info.get("requested_value"),
            "status": status,
            "queued_ms": self._relative_ms(lifecycle_ns["queued"], request_created_monotonic_ns),
            "sent_ms": self._relative_ms(lifecycle_ns["sent"], request_created_monotonic_ns),
            "accepted_ms": self._relative_ms(lifecycle_ns["accepted"], request_created_monotonic_ns),
            "executing_ms": self._relative_ms(lifecycle_ns["executing"], request_created_monotonic_ns),
            "completed_ms": self._relative_ms(lifecycle_ns["completed"], request_created_monotonic_ns),
            "canceled_ms": self._relative_ms(lifecycle_ns["canceled"], request_created_monotonic_ns),
            "_lifecycle_ns": lifecycle_ns,
        }

    def get_settings_trace_snapshot(self, request_id, timed_out_monotonic_ns=None):
        request_id = str(request_id or "")
        record = dict(self._settings_trace_requests.get(request_id) or {})
        if not record:
            return {
                "request_id": request_id,
                "context": "",
                "requested_settings": {},
                "timeout_ms": None,
                "commands": [],
                "latest_status": {
                    "Current_command": None,
                    "Last_completed": None,
                    "Last_accepted": None,
                    "Last_retired": None,
                    "cmd_depth": None,
                    "Flash_delay": None,
                    "Flash_droplets": None,
                    "rx_to_main_thread_ms": None,
                },
                "recent_status": [],
                "recent_command_events": [],
                "stall_hint": "commands_not_bound",
            }

        request_created_monotonic_ns = self._coerce_optional_int(record.get("request_created_monotonic_ns"))
        completion_command_number = self._coerce_optional_int(record.get("completion_command_number"))
        commands = [
            self._build_command_trace_summary(request_id, request_created_monotonic_ns, info)
            for info in list(record.get("commands") or [])
        ]
        latest_status_sample = dict(self._latest_status_sample or {})
        latest_status = self._status_sample_for_output(latest_status_sample, request_created_monotonic_ns)
        recent_status = []
        for sample in list(self.status_history):
            if request_created_monotonic_ns is not None:
                sample_ns = self._coerce_optional_int(sample.get("monotonic_ns"))
                if sample_ns is not None and sample_ns < request_created_monotonic_ns:
                    continue
            recent_status.append(self._status_sample_for_output(sample, request_created_monotonic_ns))
        recent_status = recent_status[-12:]

        recent_command_events = []
        for event in list(self.command_event_history):
            if str(event.get("request_id") or "") != request_id:
                continue
            recent_command_events.append(
                {
                    "event": str(event.get("event") or ""),
                    "command_number": self._coerce_optional_int(event.get("command_number")),
                    "command_type": str(event.get("command_type") or ""),
                    "setting_key": event.get("setting_key"),
                    "requested_value": event.get("requested_value"),
                    "status": str(event.get("status") or ""),
                    "observed_ms": event.get("observed_ms"),
                }
            )
        recent_command_events = recent_command_events[-16:]

        completion_command = None
        for item in commands:
            if self._coerce_optional_int(item.get("command_number")) == completion_command_number:
                completion_command = item
                break

        timed_out_ns = self._coerce_optional_int(timed_out_monotonic_ns)
        stall_hint = "unknown"
        if not commands or completion_command_number is None or completion_command is None:
            stall_hint = "commands_not_bound"
        elif (
            timed_out_ns is not None
            and self._coerce_optional_int(completion_command.get("_lifecycle_ns", {}).get("completed")) is not None
            and self._coerce_optional_int(completion_command.get("_lifecycle_ns", {}).get("completed")) > timed_out_ns
        ):
            stall_hint = "late_completion_after_timeout"
        elif (
            completion_command.get("completed_ms") is None
            and self._status_matches_requested_settings(latest_status, record.get("requested_settings"))
        ):
            stall_hint = "state_matches_settings_but_completion_missing"
        elif completion_command.get("sent_ms") is None:
            stall_hint = "completion_command_not_sent"
        elif completion_command.get("completed_ms") is None:
            stall_hint = "completion_command_sent_not_retired"

        for item in commands:
            item.pop("_lifecycle_ns", None)

        return {
            "request_id": request_id,
            "context": str(record.get("context") or ""),
            "requested_settings": dict(record.get("requested_settings") or {}),
            "timeout_ms": self._coerce_optional_int(record.get("timeout_ms")),
            "commands": commands,
            "latest_status": latest_status,
            "recent_status": recent_status,
            "recent_command_events": recent_command_events,
            "stall_hint": stall_hint,
        }

    @Slot(object)
    @_reader_callback
    def update_status(self, data):
        """
        Update the status of the machine with the received data.
        """
        if isinstance(data, dict):
            if "Dispense_result" in data:
                observe_dispense(self, "receipt", data)
            # Only the latest status can authorize the next soft-stop step.
            self._deferred_array_stop = None
            # Even a late result proves reader liveness. It cannot release a
            # fault or reconcile the command queue without matching evidence.
            self._mark_mcu_rx("status", data.get("__host_rx_monotonic_ns"))
            # GOODBYE invalidates the regulator session before the MCU stops
            # transmitting. Count in-flight chunks only for offline comparison.
            if (self._disconnect_in_progress and getattr(self, "_goodbye_seq32", None) is not None
                    and getattr(getattr(self, "_telemetry_capture", None), "session_export", None) is not None):
                motion = data.get("Regulator_motion")
                observe_telemetry(self, "status_tail", {
                    "epoch": self._transport_epoch, "cmd_depth": data.get("cmd_depth"), "X": data.get("X"),
                    "regulator_session": motion.get("session") if isinstance(motion, dict) else None,
                })
            # Check before normal session filtering. Status can still carry
            # old evidence during CLEAR, GOODBYE or the next HELLO.
            observed = self._dispense_review.command if self._dispense_review else self._pending_dispense
            if observed and "Dispense_result" in data and not isinstance(data["Dispense_result"], dict):
                self._reject_unusable_dispense(observed)
            elif self._dispense_review:
                self._observe_review_status(data)
            if not self._observe_regulator_status(data):
                return
            # CLEAR retires accepted work without rewinding the session.
            # An old idle frame cannot settle a newer accepted command.
            accepted = data.get("Last_accepted")
            if type(accepted) is int and 0 <= accepted <= 0xFFFFFFFF:
                self._session_accepted = max(self._session_accepted, accepted)
            observed_monotonic_ns = int(time.monotonic_ns())
            self._observe_operator_resume(data, observed_monotonic_ns)
            sample = self._status_sample_from_dict(data, observed_monotonic_ns)
            if getattr(self, "_telemetry_capture", None) is not None:
                # Diagnostic history historically defaults these flags to False.
                # Preserve an omitted flag as unknown in the passive trace.
                fields = {**sample, "epoch": self._transport_epoch}
                for flag in ("Transport_paused", "Pause_watermark_reached"):
                    if data.get(flag) is None:
                        fields[flag] = None
                observe_telemetry(self, "status", fields)
            self._status_sample_count = int(getattr(self, "_status_sample_count", 0)) + 1
            self.status_history.append(sample)
            self._latest_status_sample = dict(sample)
            if self._pending_pause_after_requests and self._current_pause_report(data):
                self._update_pause_after_requests_from_status(sample)
            fault_report = None
            release_after_status = False
            awaiting_reconnect = getattr(self, "_awaiting_first_status_after_hello", False)
            reconnect_status = awaiting_reconnect and self._has_reconnect_gantry_status(data)
            fault_candidate = None
            if not awaiting_reconnect or reconnect_status:
                fault_candidate = self._detect_xy_motion_fault(data)
            if fault_candidate is not None:
                self._awaiting_first_status_after_hello = False
                fault_report = self._latch_xy_motion_fault(fault_candidate)
            elif (reconnect_status and not data["Transport_paused"] and not data["Pause_watermark_reached"]
                  and data.get("Pause_after_seq32", 0) == 0 and all(data[k] == 0 for k in (
                      "cmd_depth", "Last_accepted", "Current_command", "Last_retired", "Last_completed"))):
                self._awaiting_first_status_after_hello = False
                if self._pending_clear_request is None:
                    if self._clear_unconfirmed:
                        self._clear_unconfirmed = False
                        self.begin_execution_timer()
                    self._tx_paused = False
                    release_after_status = True
            if getattr(self, "_waiting_for_post_clear_status", False):
                retired = None if self.regulator_motion_fault else self._confirmed_clear_frontier(data)
                request = self._pending_clear_request or {}
                received = data.get("__host_rx_monotonic_ns")
                if received is not None and received <= request.get("sent_ns", 0):
                    retired = None
                if retired is not None and not self._covers_queue_acceptance(data, retired):
                    retired = None
                if retired is not None:
                    self._waiting_for_post_clear_status = False
                    self._align_command_counter_after_clear(retired)
                    self._tx_paused = bool(self._transport_fault_report)
                    if self.get_xy_motion_recovery_state() == "clear_pending":
                        self._set_xy_motion_recovery_state("home_required")
                    self.begin_execution_timer()
                    release_after_status = True
                    self._complete_pending_clear_request(
                        status_confirmed=True,
                        status_timed_out=False,
                    )
                elif time.time() > getattr(self, "_wait_for_clear_status_deadline", 0):
                    # Expiry reports uncertainty. Only a new confirmed CLEAR or
                    # a synchronized idle reconnect may release ordinary work.
                    self._waiting_for_post_clear_status = False
                    if self.regulator_motion_fault:
                        self._tx_paused = True
                        self._set_regulator_recovery("clear_required")
                    elif self.get_xy_motion_recovery_state() == "clear_pending":
                        self._tx_paused = True
                        self._set_xy_motion_recovery_state("clear_required")
                    else:
                        self._tx_paused = True
                    self._complete_pending_clear_request(
                        status_confirmed=False,
                        status_timed_out=True,
                    )
            if getattr(self, "regulator_motion_fault", None):
                # Transport synchronization cannot establish a regulator reference.
                self._tx_paused = True
                release_after_status = False
            if self._transport_ready and self._regulator_session:
                if self._pickup_guard and self._pickup_guard.recovery:
                    self._pickup_guard.observe_cleanup(
                        data, self.reader, self.command_queue.command_number, observed_monotonic_ns)
                if "cmd_depth" in data:
                    settled = (self._has_reconnect_gantry_status(data) and self._regulator_queue_empty(data)
                               and not data["Transport_paused"] and not self._awaiting_first_status_after_hello)
                    self._idle_dispense_frontier = data["Last_retired"] if settled else None
                    self._idle_dispense_at_ns = data.get("__host_rx_monotonic_ns") or observed_monotonic_ns
                elif (data.get("Transport_paused") or data.get("Pause_watermark_reached")
                      or any(data.get(key) != self._idle_dispense_frontier for key in (
                          "Current_command", "Last_accepted", "Last_retired"))):
                    self._idle_dispense_frontier = None
            self.status_updated.emit(data)
            if fault_report is not None:
                self.command_queue.cancel_nonterminal_commands()
            elif release_after_status:
                self.pump_send_queue()
        else:
            print(f"Received non-dict status data: {data}")
    
    def on_log_line_received(self, line):
        """
        Handle a line received from the log reader.
        """
        # Debug text is never a correlated transport acknowledgement.
        pass

    def update_command_numbers(self,current_command,last_completed,last_accepted=None,last_retired=None):
        if self._awaiting_first_status_after_hello or getattr(self, "regulator_motion_fault", None):
            return
        rack = self._rack_transfer
        if rack and rack.published and last_retired is not None and last_retired > max(
                rack.start, last_completed or 0):
            rack.abort("Rack command cancelled.", stop=True)
        self.command_queue.update_command_status(
            current_command,
            last_completed,
            last_accepted_command=last_accepted,
            last_retired_command=last_retired,
        )
        if getattr(self, "_queue_gap_repair", None):
            frontiers = [
                self._coerce_optional_int(value)
                for value in (current_command, last_completed, last_accepted, last_retired)
            ]
            accepted_frontiers = [value for value in frontiers if value is not None]
            if accepted_frontiers:
                self._advance_queue_gap_repair(max(accepted_frontiers), "status")

    def add_command_to_queue(
        self,
        command_type,
        param1,
        param2,
        param3,
        handler=None,
        kwargs=None,
        manual=False,
        trace_metadata=None,
        _xy_rehome_authorized=False,
        _home_batch=None,
    ):
        """Add a command to the queue."""
        rack = self._rack_transfer
        # A nested Qt event (including an error dialog) cannot join a staged route.
        # Strip the host-only owner before constructing the command or its callback.
        if isinstance(kwargs, dict) and "_rack_owner" in kwargs:
            kwargs = dict(kwargs)
            if kwargs.pop("_rack_owner") is not rack or rack is None:
                return False
        elif rack or self._rack_countdown:
            return False
        if rack:
            if not rack.building:
                return False
            if rack.homing:
                index = len(rack.staged.queue)
                if index >= len(rack.steps) or command_type != rack.steps[index]:
                    return False
            elif command_type not in RACK_STEPS:
                return False
        guard = self._pickup_guard
        if guard and not guard.admit(command_type, rack, _home_batch, param1, param2, param3, kwargs, manual):
            return guard.refuse(command_type)
        if self._rack_blocked and command_type in RACK_CONFLICTS and not (rack and rack.review):
            self.error_occurred.emit("Use Review Rack before moving, operating the gripper or dispensing.")
            return False
        if command_type in DISPENSE_COMMAND_TYPES and self._dispense_blocked():
            self.error_occurred.emit("Interrupted dispense on hold. Verify machine recovery before dispensing.")
            return False
        # if self.board is None:
        #     print('No board connected')
        #     return False
        # if manual:
        #     completed = self.check_if_all_completed()
        #     if not completed:
        #         print('Cannot add manual command while commands are in queue')
        #         return False
        if self._clear_unconfirmed and not self._awaiting_first_status_after_hello:
            self.error_occurred.emit("Clear Queue was not confirmed. Retry Clear Queue or reconnect.")
            return False
        if getattr(self, "regulator_motion_fault", None):
            self.error_occurred.emit("Regulator recovery is required before sending new commands.")
            return False
        blocked_reason = getattr(self, "_command_queue_blocked_reason", None)
        recovery_state = self.get_xy_motion_recovery_state()
        recovery_authorized = bool(
            _xy_rehome_authorized
            and getattr(self, "_xy_rehome_batch_queuing", False)
            and recovery_state == "home_required"
            and int(getattr(self, "_xy_rehome_batch_index", 0)) < len(FULL_HOME_STEPS)
            and command_type == FULL_HOME_STEPS[int(self._xy_rehome_batch_index)]
        )
        reviewed_xy = (rack and rack.homing and rack.xy_recovery and recovery_state == "home_required"
                       and blocked_reason == "xy_rehome_required")
        if blocked_reason and not (recovery_authorized or reviewed_xy):
            if recovery_state in {"clear_required", "clear_pending"}:
                message = (
                    f"Cannot queue {command_type}: {blocked_reason}. "
                    "Use Clear Queue and wait for confirmation before homing."
                )
            elif recovery_state in {"home_required", "home_in_progress"}:
                message = (
                    f"Cannot queue {command_type}: {blocked_reason}. "
                    "Complete the required full Home before sending other commands."
                )
            else:
                message = (
                    f"Cannot queue {command_type}: machine connection is not trusted after "
                    f"{blocked_reason}. Reconnect to the MCU and home the motors before sending commands."
                )
            self._record_black_box_event(
                "command_rejected_untrusted_transport",
                {
                    "command_type": str(command_type or ""),
                    "blocked_reason": str(blocked_reason),
                },
            )
            print(message)
            self.error_occurred.emit(message)
            return False
        target = rack.staged if rack else self.command_queue
        if _home_batch is not None:
            if rack or command_type not in FULL_HOME_STEPS:
                return False
            target = _home_batch
        command = target.add_command(
            command_type,
            param1,
            param2,
            param3,
            handler,
            kwargs,
            trace_metadata=trace_metadata,
        )
        if guard:
            guard.frames[command.frame] = command
        if rack or _home_batch is not None:
            return command
        if recovery_authorized:
            self._xy_rehome_batch_index += 1
        if self._transport_ready and not self._tx_paused and not self._sequence_pause:
            self.pump_send_queue()
        return command
    
    def check_if_all_completed(self):
        """Check if all commands have been completed."""
        if len(self.command_queue.queue) == 0:
            return True
        return False
    
    def get_remaining_commands(self):
        return len(self.command_queue.queue)
    
    def _write_frame(self, frame: bytes):
        if self.ser is None or not getattr(self.ser, "is_open", False):
            raise IOError("Serial port is not open")
        guard = self._pickup_guard
        if guard:
            guard.writing(frame)
        sent = None
        try:
            with QMutexLocker(self._tx_mutex):
                written = self.ser.write(frame)
                self.ser.flush()
                sent = written
                if guard and written != len(frame):
                    raise IOError("Short Water96 pickup write")
        except Exception:
            if guard:
                guard.refuse("serial write failed")
            raise
        finally:
            # Still on the dispatch stack, before any status can advance the intent.
            observe_dispense(self, "write", frame, sent)

    def send_command_to_board(self, command):
        """Send a command to the board."""
        guard = self._pickup_guard
        if guard and command.command_type == "RESUME":
            if not (guard.array and guard.array.control == "RESUME" and self.pickup_array_paused()):
                return guard.refuse("unapproved RESUME")
        elif (guard and command.command_type not in ("PAUSE", "DISABLE_MOTORS")
                and (not guard.live() or guard.frames.get(command.frame) is not command)):
            return guard.refuse(command.command_type)
        rack = self._rack_transfer
        if getattr(command, "rack_aborted", False):
            return False
        if rack and command.command_type not in ("PAUSE", "RESUME"):
            if not rack.published or command not in rack.commands or rack.prompt is not None:
                return False
            if not rack.valid():
                rack.abort("Rack transfer ownership changed.", stop=True)
                return False
        if self._disconnect_in_progress:
            return False
        if command.command_type != "PAUSE" and (
                self._clear_unconfirmed or self._pending_clear_request or self._waiting_for_post_clear_status):
            return False
        if command.command_type == "RESUME" and (
                not self._transport_ready or self._awaiting_first_status_after_hello
                or self._session_recovery_in_progress or self._transport_fault_report
                or self._command_queue_blocked_reason or self._tx_paused or self._queue_gap_repair
                or self.get_xy_motion_recovery_state() != "idle" or not self._reader_dispatch_ready()):
            return False
        if getattr(self, "regulator_motion_fault", None) and command.command_type != "PAUSE":
            return False
        # Also fence the gap-repair path. Retrying the same sequence is
        # safe under the existing MCU duplicate suppression.
        pending = self._pending_dispense
        if command.command_type in DISPENSE_COMMAND_TYPES and self._dispense_blocked(command):
            return False
        if pending and command.command_number > pending.command_number:
            return False
        if getattr(command, "tracked_dispense", False):
            if (not self.supports_dispense_results or self._regulator_session != command.param3
                    or not self._reader_dispatch_ready(require_empty_buffer=True)
                    or not command.dispense_writer or command.dispense_save_failed or command.dispense_result
                    or (pending and pending is not command)):
                return False
            self._pending_dispense = command
        if command.command_type == "PAUSE":
            # Install before the write and any synchronous signal callbacks.
            # A write/flush error cannot prove the MCU didn't receive Pause.
            previous = self._operator_pause
            self._operator_pause = _OperatorPause(
                generation=getattr(self.reader, "generation", None),
                continue_array=previous.continue_array if previous else None,
                tracked_well=previous.tracked_well if previous else None)
        pause = self._operator_pause
        if pause and command.command_type == "RESUME":
            pause.resume_ns = None
            pause.reset_feedback()
        if rack and command in rack.commands:
            command.rack_attempted = True  # A failed flush cannot disprove transmission.
        try:
            self._write_frame(command.frame)
            if guard and guard.array and command.command_type == "PAUSE":
                guard.array.pause_ns = time.monotonic_ns()
            if pause and command.command_type == "RESUME":
                pause.resume_ns = time.monotonic_ns()
                # A frame already split across reads will get the timestamp
                # of its last byte. Wait for a fresh status after that burst.
                pause.drain_before_status = not self._reader_dispatch_ready(require_empty_buffer=True)
            self.command_sent.emit({"command": command.get_command()})
            print(f"Sent command: {command.get_command()}")
            return True
        except Exception as e:
            msg = f"Failed to send command: {e}"
            if rack and command in rack.commands:
                rack.abort(msg, stop=True)
                return False
            print(msg)
            self.error_occurred.emit(msg)
            return False

    def _cancel_queue_ack_waits_for(self, command_numbers):
        targets = {int(command_number) for command_number in command_numbers}
        for key in list(self._pending_acks.keys()):
            ack_code, seq32, _seq8 = key
            if ack_code == CMD_QUEUE_ACK and seq32 in targets:
                self._cancel_ack_wait_by_key(key)

    def _cancel_all_queue_ack_waits(self):
        for key in list(self._pending_acks.keys()):
            ack_code, _seq32, _seq8 = key
            if ack_code == CMD_QUEUE_ACK:
                self._cancel_ack_wait_by_key(key)

    def _clear_transport_fault_latch(self, reason=None):
        report = getattr(self, "_transport_fault_report", None)
        if not report:
            return
        self._record_black_box_event(
            "transport_fault_cleared",
            {
                "fault_code": str(report.get("fault_code") or "transport_fault"),
                "reason": str(reason or "session_teardown"),
            },
        )
        self._transport_fault_report = None
        if getattr(self, "_command_queue_blocked_reason", None) == "transport_fault":
            self._command_queue_blocked_reason = None

    def _clear_queue_gap_repair(self, reason=None):
        state = getattr(self, "_queue_gap_repair", None)
        if not state:
            return
        payload = self._queue_gap_repair_for_output()
        if reason:
            payload["reason"] = str(reason)
            self._record_black_box_event("queue_gap_repair_cleared", payload)
        self._cancel_queue_ack_waits_for(state.get("repair_seq32s", []))
        self._queue_gap_repair = None

    def _queue_gap_repair_fault(self, message, reason):
        payload = self._queue_gap_repair_for_output() or {}
        payload.update({"reason": str(reason), "message": str(message)})
        self._record_black_box_event("queue_gap_repair_failed", payload)
        self._handle_transport_fault(
            message,
            fault_code=str(reason or "queue_gap_repair_failed"),
            details={"queue_gap_repair": self._queue_gap_repair_for_output()},
        )

    def _start_queue_gap_repair(self, origin_seq32, expected_seq32):
        origin_seq32 = int(origin_seq32 or 0)
        if expected_seq32 is None:
            self._queue_gap_repair_fault(
                f"Cannot recover queue gap for command {origin_seq32}: MCU ACK did not include the expected sequence. Clear the queue or reconnect before continuing.",
                "missing_expected_seq32",
            )
            return False

        expected_seq32 = int(expected_seq32)
        if expected_seq32 >= origin_seq32:
            self._queue_gap_repair_fault(
                f"Cannot recover queue gap for command {origin_seq32}: MCU reported inconsistent expected command {expected_seq32}. Clear the queue or reconnect before continuing.",
                "inconsistent_expected_seq32",
            )
            return False

        live_commands = {
            int(command.command_number): command
            for command in self.command_queue.queue
        }
        expected_command = live_commands.get(expected_seq32)
        if expected_command is None or expected_command.status in {"Completed", "Canceled"}:
            lowest_queued = min(live_commands) if live_commands else None
            if lowest_queued is not None and expected_seq32 < lowest_queued:
                message = (
                    f"MCU requested resend from command {expected_seq32}, but earliest local queued command is {lowest_queued}. "
                    "Clear the queue or reconnect before continuing."
                )
            else:
                message = (
                    f"MCU requested resend from command {expected_seq32}, but that command is not retained as an active local command. "
                    "Clear the queue or reconnect before continuing."
                )
            self._queue_gap_repair_fault(message, "expected_command_unavailable")
            return False

        previous_state = getattr(self, "_queue_gap_repair", None)
        if previous_state:
            high_water_seq32 = int(previous_state["high_water_seq32"])
            initial_origin_seq32 = int(previous_state["origin_seq32"])
            attempts_by_seq32 = dict(previous_state.get("attempts_by_seq32", {}))
        else:
            sent_seq32s = [
                command_number
                for command_number, command in live_commands.items()
                if int(getattr(command, "send_attempts", 0) or 0) > 0
                and command.status not in {"Completed", "Canceled"}
            ]
            if origin_seq32 not in sent_seq32s:
                self._queue_gap_repair_fault(
                    f"Cannot recover queue gap for command {origin_seq32}: the originating command is not retained in the sent window.",
                    "origin_command_unavailable",
                )
                return False
            high_water_seq32 = max(sent_seq32s)
            initial_origin_seq32 = origin_seq32
            attempts_by_seq32 = {}

        repair_seq32s = list(range(expected_seq32, high_water_seq32 + 1))
        invalid_seq32s = [
            seq32
            for seq32 in repair_seq32s
            if seq32 not in live_commands
            or live_commands[seq32].status in {"Completed", "Canceled"}
        ]
        if invalid_seq32s:
            self._queue_gap_repair_fault(
                f"Cannot recover queue gap from command {expected_seq32}: local commands through {high_water_seq32} are not contiguous and active. Clear the queue or reconnect before continuing.",
                "noncontiguous_repair_window",
            )
            return False

        sent_window_seq32s = [
            command_number
            for command_number, command in live_commands.items()
            if command_number <= high_water_seq32
            and int(getattr(command, "send_attempts", 0) or 0) > 0
        ]
        self._cancel_queue_ack_waits_for(sent_window_seq32s)
        for command_number, command in live_commands.items():
            if command_number < expected_seq32 and command.status in {"Added", "Sent"}:
                self.command_queue.mark_command_accepted(command_number)

        for seq32 in repair_seq32s:
            attempts_by_seq32.setdefault(seq32, 0)
        self._queue_gap_repair = {
            "origin_seq32": initial_origin_seq32,
            "cursor_seq32": expected_seq32,
            "high_water_seq32": high_water_seq32,
            "repair_seq32s": repair_seq32s,
            "attempts_by_seq32": attempts_by_seq32,
        }
        self.command_queue.mark_for_gap_repair(repair_seq32s)

        event_kind = "queue_gap_repair_rebased" if previous_state else "queue_gap_repair_started"
        payload = self._queue_gap_repair_for_output()
        payload["gap_ack_seq32"] = origin_seq32
        payload["expected_seq32"] = expected_seq32
        self._record_black_box_event(event_kind, payload)
        self.pump_send_queue()
        return True

    def _advance_queue_gap_repair(self, accepted_through_seq32, source):
        state = getattr(self, "_queue_gap_repair", None)
        if not state:
            return
        accepted_through_seq32 = int(accepted_through_seq32 or 0)
        cursor_seq32 = int(state["cursor_seq32"])
        if accepted_through_seq32 < cursor_seq32:
            return
        self._session_accepted = max(self._session_accepted, accepted_through_seq32)

        progressed_seq32s = [
            seq32
            for seq32 in state["repair_seq32s"]
            if cursor_seq32 <= seq32 <= accepted_through_seq32
        ]
        self._cancel_queue_ack_waits_for(progressed_seq32s)
        for seq32 in progressed_seq32s:
            command = self._find_command_by_number(seq32)
            if command is not None and command.status in {"Added", "Sent"}:
                self.command_queue.mark_command_accepted(seq32)
        remaining_seq32s = [
            seq32
            for seq32 in state["repair_seq32s"]
            if seq32 > accepted_through_seq32
        ]
        payload = self._queue_gap_repair_for_output()
        payload.update(
            {
                "source": str(source),
                "accepted_through_seq32": accepted_through_seq32,
                "progressed_seq32s": progressed_seq32s,
            }
        )
        self._record_black_box_event("queue_gap_repair_progress", payload)

        if not remaining_seq32s:
            self._record_black_box_event("queue_gap_repair_completed", payload)
            self._queue_gap_repair = None
            self.pump_send_queue()
            return

        state["cursor_seq32"] = remaining_seq32s[0]
        self.pump_send_queue()

    def _retry_queue_gap_repair_cursor(self, reason, delay_ms=0):
        state = getattr(self, "_queue_gap_repair", None)
        if not state:
            return False
        cursor_seq32 = int(state["cursor_seq32"])
        attempts = int(state["attempts_by_seq32"].get(cursor_seq32, 0) or 0)
        if attempts >= int(self._queue_ack_max_retries):
            self._queue_gap_repair_fault(
                f"Unable to recover queue gap: command {cursor_seq32} failed after {attempts} repair attempts.",
                f"{reason}_retry_exhausted",
            )
            return False

        command = self._find_command_by_number(cursor_seq32)
        if command is None or command.status in {"Completed", "Canceled"}:
            self._queue_gap_repair_fault(
                f"Unable to recover queue gap: repair command {cursor_seq32} is no longer active locally.",
                "repair_cursor_unavailable",
            )
            return False
        self.command_queue.mark_for_gap_repair([cursor_seq32])
        payload = self._queue_gap_repair_for_output()
        payload.update({"reason": str(reason), "delay_ms": int(delay_ms)})
        self._record_black_box_event("queue_gap_repair_retry", payload)
        if delay_ms > 0:
            QtCore.QTimer.singleShot(int(delay_ms), self.pump_send_queue)
        else:
            self.pump_send_queue()
        return True

    def _pump_queue_gap_repair(self):
        state = getattr(self, "_queue_gap_repair", None)
        if not state:
            return
        cursor_seq32 = int(state["cursor_seq32"])
        command = self._find_command_by_number(cursor_seq32)
        if command is None:
            self._queue_gap_repair_fault(
                f"Unable to recover queue gap: repair command {cursor_seq32} is not retained locally.",
                "repair_cursor_missing",
            )
            return
        if command.status in {"Accepted", "Executing", "Completed", "Canceled"}:
            self._advance_queue_gap_repair(cursor_seq32, "local_status")
            return
        if command.status == "Sent":
            return

        attempts = int(state["attempts_by_seq32"].get(cursor_seq32, 0) or 0)
        if attempts >= int(self._queue_ack_max_retries):
            self._queue_gap_repair_fault(
                f"Unable to recover queue gap: command {cursor_seq32} failed after {attempts} repair attempts.",
                "send_retry_exhausted",
            )
            return
        if not self.send_command_to_board(command):
            return

        if command.command_type in ('OPEN_GRIPPER', 'CLOSE_GRIPPER') and not self._gripper_ack_required:
            self._reset_gripper_idle_timer()
        state["attempts_by_seq32"][cursor_seq32] = attempts + 1
        self._mark_command_sent(command)
        self._start_command_ack_wait(command)
        payload = self._queue_gap_repair_for_output()
        payload["sent_seq32"] = cursor_seq32
        self._record_black_box_event("queue_gap_repair_sent", payload)
        print(f"Sent gap-repair command: {command.command_type} {command.param1} {command.param2} {command.param3}")

    def _mark_command_sent(self, command):
        self._session_sent = max(self._session_sent, command.command_number)
        command.send_attempts += 1
        if command.mark_as_sent():
            self._record_command_event(command, "sent")

    def _handle_transport_fault(self, message, *, fault_code="transport_fault", details=None):
        active_report = getattr(self, "_transport_fault_report", None)
        if active_report:
            self._record_black_box_event(
                "transport_fault_suppressed",
                {
                    "active_fault_code": str(active_report.get("fault_code") or "transport_fault"),
                    "suppressed_fault_code": str(fault_code or "transport_fault"),
                    "message": str(message),
                },
            )
            return dict(active_report)

        repair_state = self._queue_gap_repair_for_output()
        payload = {
            "fault_code": str(fault_code or "transport_fault"),
            "message": str(message),
            "details": dict(details or {}),
            "queue_gap_repair": repair_state,
        }
        self._record_black_box_event("transport_fault", payload)
        self._tx_paused = True
        self._command_queue_blocked_reason = "transport_fault"
        if self._rack_transfer:
            self._rack_transfer.abort("Transport fault during rack transfer.")
        snapshot_result = self._safe_snapshot("transport_fault", payload)
        self._cancel_all_queue_ack_waits()
        self._cancel_pending_pause_after_requests()
        self._clear_queue_gap_repair("transport_fault")
        try:
            self.stop_execution_timer()
        except Exception:
            pass
        report = {
            "reason": "transport_fault",
            "fault_code": str(fault_code or "transport_fault"),
            "summary": "Command transport was paused because the host and MCU command queues could not be synchronized.",
            "message": str(message),
            "requested_stop": False,
            "port": getattr(self, "port", None),
            "queue_depth": len(getattr(self.command_queue, "queue", [])),
            "queue_gap_repair": repair_state,
            "details": dict(details or {}),
            "requires_disconnect": True,
            "requires_homing": True,
            "black_box_reason": "transport_fault",
            "black_box_log_path": snapshot_result.get("path"),
            "black_box_log_queued": bool(snapshot_result.get("queued")),
            "snapshot_id": snapshot_result.get("snapshot_id"),
            "black_box_log_error": snapshot_result.get("error"),
        }
        self._transport_fault_report = dict(report)
        self._record_black_box_event("transport_fault_reported", report)
        print(message)
        self.transport_faulted.emit(dict(report))
        return dict(report)

    def _start_command_ack_wait(self, command):
        seq32 = int(getattr(command, "command_number", 0) or 0)
        self._start_ack_wait(
            CMD_QUEUE_ACK,
            seq32,
            self._queue_ack_timeout_ms,
            on_ok=lambda ack: self._on_queue_ack(seq32, ack)
                if self._find_command_by_number(seq32) is command else None,
            on_timeout=lambda _ack=None: self._on_queue_ack_timeout(seq32)
                if self._find_command_by_number(seq32) is command else None,
        )

    def _remember_queue_acceptance(self, seq32, ack):
        # A send only bounds the possible ACKs. GAP proves the contiguous
        # prefix through expected-1, never acceptance of the rejected command.
        if type(seq32) is not int or not 0 < seq32 <= self._session_sent or seq32 >= self._control_seq_base:
            return
        result = ack.get("ack_result")
        expected = ack.get("expected_seq32")
        if result in ("accepted", "duplicate"):
            self._session_accepted = max(self._session_accepted, seq32)
        elif result == "gap" and type(expected) is int and 0 < expected < seq32:
            self._session_accepted = max(self._session_accepted, expected - 1)

    def _covers_queue_acceptance(self, data, retired):
        if retired < self._session_accepted:
            return False
        if retired < self._session_sent and "__host_rx_sequence" in data:
            # Before dropping an unconfirmed send, allow already received
            # ACKs to reach their callbacks. Wait for another idle report.
            rx = self.reader.receive_snapshot()
            return (not rx["delivery_failed"] and not rx["stopped"] and not rx["decoding"]
                    and not rx["buffered_bytes"] and not rx["read_backlog"]
                    and rx["processed_count"] + 1 == data["__host_rx_sequence"] == rx["frame_count"])
        return True

    def _on_queue_ack(self, seq32, ack):
        command = self._find_command_by_number(seq32)
        if command is None:
            return

        ack_result = str((ack or {}).get("ack_result") or "")
        self._remember_queue_acceptance(seq32, ack or {})
        if getattr(command, "rack_aborted", False):
            return
        expected_seq32 = self._coerce_optional_int((ack or {}).get("expected_seq32"))
        repair_state = getattr(self, "_queue_gap_repair", None)

        if repair_state:
            cursor_seq32 = int(repair_state["cursor_seq32"])
            if int(seq32) != cursor_seq32:
                self._record_black_box_event(
                    "queue_gap_repair_ack_ignored",
                    {
                        "ack_seq32": int(seq32),
                        "ack_result": ack_result,
                        "cursor_seq32": cursor_seq32,
                    },
                )
                return
            if ack_result in {"accepted", "duplicate"}:
                self.command_queue.mark_command_accepted(seq32)
                self._advance_queue_gap_repair(seq32, f"ack_{ack_result}")
                return
            if ack_result == "gap":
                self._start_queue_gap_repair(seq32, expected_seq32)
                return
            if ack_result == "busy":
                self._retry_queue_gap_repair_cursor("busy", delay_ms=20)
                return

        if ack_result in {"accepted", "duplicate"}:
            self.command_queue.mark_command_accepted(seq32)
            self.pump_send_queue()
            return

        if ack_result == "gap":
            self._start_queue_gap_repair(seq32, expected_seq32)
            return

        if ack_result == "busy":
            if int(getattr(command, "send_attempts", 0) or 0) >= int(self._queue_ack_max_retries):
                self._handle_transport_fault(
                    f"MCU remained busy for command {seq32} after {command.send_attempts} attempts.",
                    fault_code="queue_busy_retry_exhausted",
                    details={"command_number": int(seq32), "send_attempts": int(command.send_attempts)},
                )
                return
            self.command_queue.mark_for_resend_from(seq32)
            QtCore.QTimer.singleShot(20, self.pump_send_queue)
            return

        if ack_result == "watermark_set":
            return

        if ack_result == "watermark_rejected":
            self._handle_transport_fault(
                f"MCU rejected pause-after watermark for seq32={seq32}.",
                fault_code="pause_watermark_rejected",
                details={"command_number": int(seq32)},
            )
            return

        self._handle_transport_fault(
            f"Unexpected queue ACK result for seq32={seq32}: {ack_result or 'missing'}",
            fault_code="unexpected_queue_ack",
            details={"command_number": int(seq32), "ack_result": ack_result or None},
        )

    def _on_queue_ack_timeout(self, seq32):
        command = self._find_command_by_number(seq32)
        if getattr(command, "rack_aborted", False):
            return
        repair_state = getattr(self, "_queue_gap_repair", None)
        if repair_state:
            cursor_seq32 = int(repair_state["cursor_seq32"])
            if int(seq32) != cursor_seq32:
                return
            attempts = int(repair_state["attempts_by_seq32"].get(cursor_seq32, 0) or 0)
            if attempts >= int(self._queue_ack_max_retries):
                self._record_black_box_event(
                    "queue_gap_repair_failed",
                    {
                        **(self._queue_gap_repair_for_output() or {}),
                        "reason": "ack_timeout_retry_exhausted",
                    },
                )
                self._handle_mcu_unresponsive(
                    "ack_timeout",
                    {
                        "command_number": cursor_seq32,
                        "command_type": str(getattr(command, "command_type", "") or ""),
                        "repair_attempts": attempts,
                        "message": (
                            f"Timed out waiting for queue ACK while repairing command {cursor_seq32} "
                            f"after {attempts} repair attempts."
                        ),
                    },
                )
                return
            self._retry_queue_gap_repair_cursor("ack_timeout")
            return
        if command is None or command.status in {"Completed", "Canceled", "Accepted", "Executing"}:
            return
        if int(getattr(command, "send_attempts", 0) or 0) >= int(self._queue_ack_max_retries):
            self._handle_mcu_unresponsive(
                "ack_timeout",
                {
                    "command_number": int(seq32 or 0),
                    "command_type": str(getattr(command, "command_type", "") or ""),
                    "send_attempts": int(getattr(command, "send_attempts", 0) or 0),
                    "message": (
                        f"Timed out waiting for queue ACK for command {seq32} "
                        f"after {command.send_attempts} attempts."
                    ),
                },
            )
            return
        if command.reset_for_resend():
            self._record_command_event(command, "requeued")
        self.pump_send_queue()

    def _notify_pause_after_failure(self, on_failure, *, reason, barrier_seq32, ack_result=None, error=None):
        payload = {
            "reason": str(reason or "unknown"),
            "barrier_seq32": int(barrier_seq32 or 0),
            "ack_result": ack_result,
            "error": error,
        }
        if callable(on_failure):
            on_failure(payload)
            return

        detail = payload["reason"]
        if ack_result:
            detail = f"{detail}:{ack_result}"
        if error:
            detail = f"{detail}:{error}"
        self.error_occurred.emit(
            f"Pause-after watermark request failed for barrier {payload['barrier_seq32']}: {detail}"
        )

    def _emit_pause_after_success(self, request, payload):
        if request is None or request.get("success_emitted"):
            return
        request["success_emitted"] = True
        callback = request.get("on_success")
        if callable(callback):
            self._invoke_ack_callback(callback, payload)

    def _fail_pause_after_request(self, seq32, *, reason, ack_result=None, error=None):
        request = self._clear_pause_after_request(seq32)
        if request is None:
            return
        self._notify_pause_after_failure(
            request.get("on_failure"),
            reason=reason,
            barrier_seq32=request.get("barrier_seq32"),
            ack_result=ack_result,
            error=error,
        )

    def _handle_pause_after_queue_ack(self, ack):
        seq32 = self._coerce_optional_int((ack or {}).get("seq32"))
        if seq32 is None:
            return False
        request = self._pending_pause_after_requests.get(seq32)
        if request is None:
            return False

        request["last_ack"] = dict(ack or {})
        request["ack_received"] = True
        ack_result = str((ack or {}).get("ack_result") or "")
        if request.get("ack_timer") is not None:
            self._cleanup_timer(request.get("ack_timer"))
            request["ack_timer"] = None

        if ack_result == "watermark_rejected":
            self._fail_pause_after_request(
                seq32,
                reason="ack_rejected",
                ack_result=ack_result,
            )
            return True

        if ack_result in {"watermark_set", "accepted", "duplicate"}:
            request["ack_result"] = ack_result
            if ack_result == "watermark_set":
                request["status_confirmed"] = True
                self._emit_pause_after_success(request, ack)
            return True

        self._fail_pause_after_request(
            seq32,
            reason="ack_rejected",
            ack_result=ack_result or "missing",
        )
        return True

    def _status_confirms_pause_after_request(self, request, sample):
        if request is None or not isinstance(sample, dict):
            return False
        sample_ns = self._coerce_optional_int(sample.get("monotonic_ns"))
        created_ns = self._coerce_optional_int(request.get("created_monotonic_ns"))
        if sample_ns is not None and created_ns is not None and sample_ns < created_ns:
            return False
        barrier_seq32 = int(request.get("barrier_seq32") or 0)
        pause_after_seq32 = self._coerce_optional_int(sample.get("Pause_after_seq32"))
        if pause_after_seq32 == barrier_seq32 and barrier_seq32 > 0:
            return True
        return bool(sample.get("Pause_watermark_reached")) and bool(sample.get("Transport_paused"))

    def _update_pause_after_requests_from_status(self, sample):
        if not self._pending_pause_after_requests:
            return
        status_payload = dict(sample or {})
        for seq32, request in list(self._pending_pause_after_requests.items()):
            if not self._status_confirms_pause_after_request(request, status_payload):
                continue
            request["status_confirmed"] = True
            if request.get("ack_timer") is not None:
                self._cleanup_timer(request.get("ack_timer"))
                request["ack_timer"] = None
            self._emit_pause_after_success(
                request,
                {
                    "ack_result": "status_confirmed",
                    "barrier_seq32": int(request.get("barrier_seq32") or 0),
                    "status": dict(status_payload),
                },
            )

    def _on_pause_after_ack_timeout(self, seq32):
        request = self._pending_pause_after_requests.get(int(seq32 or 0))
        if request is None:
            return
        request["ack_timed_out"] = True
        if request.get("ack_timer") is not None:
            self._cleanup_timer(request.get("ack_timer"))
            request["ack_timer"] = None

    def _on_pause_after_confirm_timeout(self, seq32):
        request = self._pending_pause_after_requests.get(int(seq32 or 0))
        if request is None:
            return
        if request.get("status_confirmed"):
            self._clear_pause_after_request(seq32)
            return
        self._fail_pause_after_request(seq32, reason="not_confirmed")

    def request_pause_after_seq32(self, barrier_seq32, on_success=None, on_failure=None):
        barrier_seq32 = int(barrier_seq32 or 0)
        if barrier_seq32 <= 0:
            self._notify_pause_after_failure(
                on_failure,
                reason="invalid_barrier",
                barrier_seq32=barrier_seq32,
            )
            return False
        seq32 = self._alloc_ctl_seq32()
        frame = build_frame(PAUSE_AFTER_SEQ32, seq32, p1=barrier_seq32)
        try:
            self._write_frame(frame)
        except Exception as exc:
            self._notify_pause_after_failure(
                on_failure,
                reason="write_failed",
                barrier_seq32=barrier_seq32,
                error=str(exc),
            )
            return False

        self._clear_pause_after_request(seq32)
        ack_timer = QTimer(self)
        ack_timer.setSingleShot(True)
        ack_timer.timeout.connect(lambda s=seq32: self._on_pause_after_ack_timeout(s))
        confirm_timer = QTimer(self)
        confirm_timer.setSingleShot(True)
        confirm_timer.timeout.connect(lambda s=seq32: self._on_pause_after_confirm_timeout(s))
        self._pending_pause_after_requests[seq32] = {
            "seq32": seq32,
            "barrier_seq32": barrier_seq32,
            "on_success": on_success,
            "on_failure": on_failure,
            "ack_timer": ack_timer,
            "confirm_timer": confirm_timer,
            "created_monotonic_ns": int(time.monotonic_ns()),
            "ack_received": False,
            "ack_timed_out": False,
            "ack_result": None,
            "status_confirmed": False,
            "success_emitted": False,
            "last_ack": None,
        }
        ack_timer.start(self._pause_after_ack_timeout_ms)
        confirm_timer.start(self._pause_after_confirm_timeout_ms)
        return True

    def _reader_dispatch_ready(self, *, require_empty_buffer=False, snapshot=None):
        return self._reader_dispatch_blocker(require_empty_buffer=require_empty_buffer, snapshot=snapshot) is None

    def _reader_dispatch_blocker(self, *, require_empty_buffer=False, snapshot=None):
        reader = getattr(self, "reader", None)
        if not isinstance(reader, SerialReader):
            return None
        if reader.ser is not self.ser:
            return "The status reader belongs to a different printer connection."
        # Read the age and delivery watermark from the same generation snapshot.
        if snapshot is None:
            observation = self._mcu_response_observation()
            state = observation["reader_receive"]
            age = observation["last_frame_age_ms"]
        else:
            state = snapshot
            age = ((time.monotonic_ns() - state["monotonic_ns"]) / 1_000_000
                   if state["monotonic_ns"] is not None else None)
        if state is None:
            return "No printer status is available."
        if state["decoding"]:
            return "The app is decoding a printer update. Wait for it to finish."
        if state["stopped"] or state["delivery_failed"]:
            return "The app stopped receiving printer updates."
        if require_empty_buffer and state["buffered_bytes"]:
            return (f"The app has a partial printer update ({state['buffered_bytes']} bytes). "
                    "Wait for the full update, then try again.")
        if require_empty_buffer and state["read_backlog"]:
            return "The app is still reading printer updates. Wait for it to finish."
        if state["processed_count"] != state["frame_count"]:
            return "The app is still processing printer updates. Wait for it to finish."
        if not (age is not None and age < self._mcu_response_timeout_ms):
            return "The app has no recent printer update."
        return None

    @property
    def operator_pause_held(self):
        """Planning stays suspended through Resume until the reader confirms release."""
        return self._operator_pause is not None

    def defer_array_until_resumed(self, continuation, *, tracked_well=None):
        """Hold only the next planning step. Receipt settlement must keep running."""
        if not self._operator_pause:
            return False
        self._operator_pause.continue_array = continuation
        self._operator_pause.tracked_well = tracked_well
        return True

    def _current_pause_report(self, status):
        if "__host_rx_generation" not in status:
            return True
        # Both status chunks carry these fields. The model retains older
        # values for absent fields, which cannot confirm a new boundary.
        received = status.get("__host_rx_monotonic_ns")
        return (status.get("Transport_paused") in (0, 1)
                and status.get("Pause_watermark_reached") in (0, 1)
                and "Pause_after_seq32" in status and received is not None
                and all(received >= request["created_monotonic_ns"]
                        for request in self._pending_pause_after_requests.values()))

    def defer_array_stop_until_drained(self, status, continuation):
        """Only a complete pause report may trigger CLEAR or Resume after RX."""
        if "__host_rx_generation" not in status:
            return False
        if not self._current_pause_report(status):
            return True
        if not status["Transport_paused"]:
            return False
        self._deferred_array_stop = (status, continuation)
        return True

    def _observe_operator_resume(self, data, now_ns):
        pause = self._operator_pause
        if not pause:
            return
        # Both chunks carry these fields. Only session-validated status
        # received after Resume can release work, never a delayed Qt callback.
        received = data.get("__host_rx_monotonic_ns")
        if received is None and not isinstance(self.reader, SerialReader):
            received = now_ns  # Direct status delivery in simulated compositions.
        guard = self._pickup_guard
        if guard and guard.array and guard.array.pause_ns and not pause.resume_ns:
            array = guard.array
            if (received and received >= array.pause_ns
                    and data.get("__host_rx_generation") == pause.generation
                    and self._current_pause_report(data)):
                if data.get("Transport_paused") == 1 and data.get("Pause_watermark_reached") == 0:
                    array.held_ns = received
                elif array.held_ns:
                    guard.refuse("lost array pause")
        pause.observe(
            data, received=received, now_ns=now_ns, accepted=self._session_accepted,
            pending=self._pending_dispense or self._completing_dispense,
            verified=self._last_verified_dispense,
        )

    def _operator_resume_ready(self, pause):
        if pause.resume_ns is None:
            return False
        state = self.reader.receive_snapshot() if isinstance(self.reader, SerialReader) else None
        if not self._reader_dispatch_ready(require_empty_buffer=True, snapshot=state):
            return False
        now = time.monotonic_ns()
        if pause.drain_before_status:
            pause.resume_ns = now
            pause.drain_before_status = False
            return False
        # Resume itself bypasses the queue. Let a suspended dispense finish
        # and save its receipt without dropping the hold on its successor.
        if self._pending_dispense or self._completing_dispense:
            return False
        if pause.tracked_well:
            cmd = self._last_verified_dispense
            mm = self.model.machine_model
            if (not cmd or not cmd.dispense_verified or cmd.dispense_conflict
                    or (cmd.command_number, cmd.kwargs.get("execution_intent_id")) != pause.tracked_well
                    or not self.supports_dispense_results or cmd.param3 != self._regulator_session
                    or cmd.command_number != self._session_accepted
                    or not getattr(mm, "regulating_print_pressure", False)
                    or not getattr(mm, "regulating_refuel_pressure", False)):
                return False
        return pause.feedback_is_current(
            state, now_ns=now, timeout_ms=self._mcu_response_timeout_ms,
        )

    def pump_send_queue(self):
        """
        Fill the transport window with locally queued commands.
        """
        # _reader_callback advances its delivery watermark only after update_status
        # returns. A drained rack route must wait for that boundary as well.
        if self._rack_transfer:
            self._rack_transfer.observe()
        self._settle_buffered_dispense()
        if self._dispense_review:
            self._release_dispense_review()
        if self._clear_unconfirmed or self._pending_clear_request or self._waiting_for_post_clear_status:
            return
        if getattr(self, "regulator_motion_fault", None):
            return
        if self._disconnect_in_progress or not self._transport_ready or self._awaiting_first_status_after_hello:
            return
        recovery_state = self.get_xy_motion_recovery_state()
        blocked_reason = getattr(self, "_command_queue_blocked_reason", None)
        if (
            blocked_reason
            and not (
                recovery_state == "home_in_progress"
                and blocked_reason == "xy_rehome_in_progress"
            )
        ):
            return
        if getattr(self, "_tx_paused", False) or getattr(self, "_sequence_pause", False):
            return
        if not self._reader_dispatch_ready():
            return
        if getattr(self, "_queue_gap_repair", None):
            # Resume requires gap repair to finish. Its window is bounded
            # by the previous sends and cannot include a new well.
            self._pump_queue_gap_repair()
            return
        if self._deferred_array_stop:
            if self._completing_dispense or not isinstance(self.reader, SerialReader):
                return
            state = self.reader.receive_snapshot()
            if not self._reader_dispatch_ready(require_empty_buffer=True, snapshot=state):
                return
            status, advance = self._deferred_array_stop
            self._deferred_array_stop = None
            received = status["__host_rx_monotonic_ns"]
            if (status["__host_rx_generation"] == self.reader.generation
                    and (state["last_rejection_ns"] is None or state["last_rejection_ns"] < received)
                    and 0 <= time.monotonic_ns() - received < self._mcu_response_timeout_ms * 1_000_000
                    and not (self._pending_dispense and status.get("Pause_watermark_reached"))):
                advance()
            return
        pause = self._operator_pause
        if pause:
            if not self._operator_resume_ready(pause):
                return
            self._operator_pause = None
            if pause.continue_array:
                # Queuing the next well pumps again, with all guards in force.
                pause.continue_array()
                return

        while True:
            if self._disconnect_in_progress or not self._transport_ready or self._operator_pause:
                return
            if not self._reader_dispatch_ready():
                return
            command = self.command_queue.get_next_command()
            if not command:
                return
            if (
                recovery_state == "home_in_progress"
                and int(command.command_number) not in self._xy_rehome_command_numbers
            ):
                return

            if command.command_type in ('OPEN_GRIPPER', 'CLOSE_GRIPPER') and not self._gripper_ack_required:
                self._reset_gripper_idle_timer()

            if not self.send_command_to_board(command):
                if self._rack_transfer and command in self._rack_transfer.commands:
                    self._rack_transfer.abort("Rack command send refused.", stop=True)
                return
            if getattr(command, "rack_aborted", False):
                return

            self._mark_command_sent(command)
            self._start_command_ack_wait(command)
            print(f"Sent command: {command.command_type} {command.param1} {command.param2} {command.param3}")

            if command.command_type in ('OPEN_GRIPPER', 'CLOSE_GRIPPER') and self._gripper_ack_required:
                self._tx_paused = True
                if self._rack_transfer:
                    self._rack_transfer.prompt = command
                action = 'OPEN' if command.command_type == 'OPEN_GRIPPER' else 'CLOSE'
                self.require_gripper_confirmation.emit(action)
                return

    def send_next_command(self):
        self.pump_send_queue()
    
    def pause_commands(self):
        self._rack_interruption += 1
        print('Pausing commands')
        new_command = Command(0, 'PAUSE', 0, 0, 0)
        if self.sent_command is not None:
            print('Overriding command:',self.sent_command.get_command())
        print('Sending pause command')
        event_payload = {
            "command": "PAUSE",
            "command_code": CMD_MAP["PAUSE"],
            "seq32": 0,
            "port": self.port,
        }
        self._record_black_box_event("control_command_tx_started", event_payload)
        sent = self.send_command_to_board(new_command)
        self._record_black_box_event(
            "control_command_tx_succeeded" if sent else "control_command_tx_failed",
            event_payload,
        )
        return sent
    
    def resume_commands(self):
        if getattr(self, "regulator_motion_fault", None):
            return False
        print('Resuming commands')
        new_command = Command(0, 'RESUME', 0, 0, 0)
        if self.sent_command is not None:
            print('Overriding command:',self.sent_command.get_command())
        print('Sending resume command')
        return self.send_command_to_board(new_command)

    def clear_command_queue(self, handler=None):
        print('Clearing command queue')
        if self._pending_clear_request:
            return False

        if self.regulator_motion_fault and self._regulator_session and (
            self.regulator_recovery_state not in ("clear_required", "home_required")
            or self._pending_clear_request or not self._transport_ready
            or self._transport_fault_report or self._disconnect_in_progress
        ):
            return False
        recovery_state = self.get_xy_motion_recovery_state()
        if recovery_state == "clear_pending":
            self.error_occurred.emit("Clear Queue is already waiting for MCU confirmation.")
            return False

        self._clear_queue_gap_repair("queue_clear_requested")

        if hasattr(self, 'execution_timer') and self.execution_timer:
            try: self.stop_execution_timer()
            except Exception: pass

        # Optionally pause TX for safety while waiting
        self._rack_interruption += 1
        self._tx_paused = True
        self._operator_pause = None
        self._deferred_array_stop = None
        if self._rack_transfer:
            self._rack_transfer.abort("Clear requested during rack transfer.")

        # SerialReader exclusively owns RX while connected. In particular, do
        # not flush here: CLEAR_ACK may arrive while its read is in progress.
        seq = self._alloc_ctl_seq32()
        frame = build_frame(CLEAR_QUEUE, seq)
        sent_ns = time.monotonic_ns()
        event_payload = {
            "command": "CLEAR_QUEUE",
            "command_code": CLEAR_QUEUE,
            "seq32": seq,
            "port": self.port,
        }
        self._record_black_box_event("control_command_tx_started", event_payload)
        try:
            self._write_frame(frame)
        except Exception as exc:
            self._record_black_box_event(
                "control_command_tx_failed",
                {
                    **event_payload,
                    "exception_type": type(exc).__name__,
                    "message": str(exc),
                },
            )
            raise
        self._record_black_box_event("control_command_tx_succeeded", event_payload)
        if self.regulator_motion_fault and self._regulator_session:
            self._regulator_receipt = None
            self._set_regulator_recovery("clear_pending")
        if recovery_state != "idle":
            self._xy_rehome_batch_queuing = False
            self._xy_rehome_batch_index = 0
            self._xy_rehome_command_numbers.clear()
            self._set_xy_motion_recovery_state("clear_pending")
        self._pending_clear_request = {
            "handler": handler,
            "sent_ns": sent_ns,
            "ack_received": False,
            "ack_timed_out": False,
            "seq32": seq,
        }

        self._start_ack_wait(
            CLEAR_ACK, seq, 2000,
            on_ok=lambda: self._on_clear_ack(timed_out=False, seq=seq),
            on_timeout=lambda: self._on_clear_ack(timed_out=True, seq=seq)
        )
        return True

    def set_sequence_pause(self, paused: bool):
        self._sequence_pause = bool(paused)

    def _on_clear_ack(self, timed_out=False, *, seq=None):
        request = self._pending_clear_request
        if not request or (seq is not None and request["seq32"] != seq) or self._waiting_for_post_clear_status:
            return

        if timed_out:
            print("CLEAR_ACK timed out. Waiting for queue status.")
            self._pending_clear_request["ack_timed_out"] = True
            self._record_black_box_event(
                "clear_ack_timeout",
                {
                    "ack_cmd": CLEAR_ACK,
                    "seq32": self._pending_clear_request.get("seq32"),
                },
            )
        else:
            print("CLEAR_ACK received. Waiting for queue status.")
            self._pending_clear_request["ack_received"] = True
            self._record_black_box_event(
                "clear_ack_received",
                {
                    "ack_cmd": CLEAR_ACK,
                    "seq32": self._pending_clear_request.get("seq32"),
                },
            )

        # Clear Python side queue & notify UI
        self._cancel_all_queue_ack_waits()
        self.command_queue.clear_queue(reset_counter=False)

        self._wait_for_clear_status_deadline = time.time() + 0.5  # 500 ms fallback
        self._waiting_for_post_clear_status = True

        # self.begin_execution_timer()

    def _reset_gripper_idle_timer(self):
        # 10 minutes in milliseconds
        self._gripper_idle_timer.start(10 * 60 * 1000)

    @Slot()
    def _on_gripper_idle_timeout(self):
        # After 10 minutes of no gripper activity, require confirmation next time
        self._gripper_ack_required = True

    @Slot()
    def _on_gripper_moved(self):
        # Only reset the timer when we are in the "free running" state
        if not self._gripper_ack_required:
            self._reset_gripper_idle_timer()

    @Slot()
    def confirm_gripper_ready(self):
        """
        Called by UI after the user has manually ensured the gripper is in the requested state.
        This clears the gate, starts the 10-minute timer, and resumes queue transmission.
        """
        if self._pickup_guard and not self._pickup_guard.live():
            self.stop_pickup("Gripper confirmation outside the authorized session")
            return
        if getattr(self, "_transport_fault_report", None):
            self._record_black_box_event(
                "transport_fault_gripper_confirmation_ignored",
                {"fault_code": self._transport_fault_report.get("fault_code")},
            )
            return
        self._gripper_ack_required = False
        self._reset_gripper_idle_timer()
        self._tx_paused = False
        # Nudge the sender so the blocked command can go out immediately
        try:
            self.send_next_command()
        except Exception:
            pass

    @Slot()
    def _on_disconnect_reset_gripper_timer(self):
        try:
            self._gripper_idle_timer.stop()
        except Exception:
            pass
        # On next connection we want the first gripper operation to prompt again
        self._gripper_ack_required = True
        # self._blocked_gripper_command = None

    def check_param_limits(self,param,min_val,max_val):
        if param >= min_val and param <= max_val:
            return True
        else:
            self.error_occurred.emit(f'Parameter out of range: {param} not in ({min_val},{max_val})')
            return False

    def _reject_regulator_profile_command(self, error):
        message = f"Invalid regulator profile command: {error}"
        print(message)
        self.error_occurred.emit(message)
        return False

    def enable_motors(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('ENABLE_MOTORS',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def disable_motors(self,handler=None,kwargs=None,manual=False):
        outcome = self.add_command_to_queue('DISABLE_MOTORS',0,0,0,handler=handler,kwargs=kwargs, manual=manual)
        # During rack review possession is unknown. Never deliberately
        # interrupt grip maintenance or assume this establishes isolation.
        if outcome and not self._rack_blocked:
            self.add_command_to_queue('GRIPPER_OFF',0,0,0)
        return outcome

    def set_axis_maxspeed(self, axis_idx, max_speed):
        return self.add_command_to_queue('SET_AXIS_MAXSPEED', axis_idx, max_speed, 0)

    def set_axis_accel(self, axis_idx, accel, handler=None, kwargs=None, manual=False):
        return self.add_command_to_queue('SET_AXIS_ACCEL', axis_idx, accel, 0, handler=handler, kwargs=kwargs, manual=manual)

    def _unsupported_global_accel_command(self, command_name):
        msg = (
            f"{command_name} is not supported by the current firmware command set. "
            "Use set_axis_accel per axis instead."
        )
        print(msg)
        self.error_occurred.emit(msg)
        return False

    def change_acceleration(self,acceleration,handler=None,kwargs=None,manual=False):
        return self._unsupported_global_accel_command("CHANGE_ACCEL")

    def reset_acceleration(self,handler=None,kwargs=None,manual=False):
        return self._unsupported_global_accel_command("RESET_ACCEL")
    
    def regulate_print_pressure(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('REGULATE_PRESSURE_P',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def regulate_refuel_pressure(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('REGULATE_PRESSURE_R',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
        
    def deregulate_print_pressure(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('DEREGULATE_PRESSURE_P',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def deregulate_refuel_pressure(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('DEREGULATE_PRESSURE_R',0,0,0,handler=handler,kwargs=kwargs,manual=manual)

    def set_regulator_recovery_profile(self, channel, recovery_dict, handler=None, kwargs=None, manual=False):
        try:
            channel_code = _normalize_regulator_profile_channel(channel)
            recovery = _validate_regulator_profile_config(
                recovery_dict,
                REGULATOR_PROFILE_RECOVERY_BOUNDS,
                REGULATOR_PROFILE_RECOVERY_BOOL_FIELDS,
            )
        except ValueError as exc:
            return self._reject_regulator_profile_command(exc)

        flags = (
            (0x1 if recovery["allow_extend_while_undershoot"] else 0)
            | (0x2 if recovery["boost_only_when_undershoot"] else 0)
            | (0x4 if recovery["linear_decay"] else 0)
        )
        chunks = (
            (
                (0 << 8) | channel_code,
                _pack_regulator_profile_u16_pair(
                    recovery["active_ticks"],
                    recovery["base_boost_hz"],
                ),
                _pack_regulator_profile_u16_pair(
                    recovery["pulse_coeff_hz_per_us"],
                    recovery["pressure_coeff_hz_per_raw"],
                ),
            ),
            (
                (1 << 8) | channel_code,
                _pack_regulator_profile_u16_pair(
                    recovery["max_boost_hz"],
                    recovery["recovery_floor_hz"],
                ),
                _pack_regulator_profile_u16_pair(
                    recovery["recovery_exit_error_raw"],
                    recovery["max_extend_ticks"],
                ),
            ),
            (
                (2 << 8) | (1 << 16) | channel_code,
                flags,
                0,
            ),
        )
        commands = []
        for index, (p1, p2, p3) in enumerate(chunks):
            commands.append(
                self.add_command_to_queue(
                    'SET_REG_RECOVERY_PROFILE',
                    p1,
                    p2,
                    p3,
                    handler=handler if index == 2 else None,
                    kwargs=kwargs if index == 2 else None,
                    manual=manual,
                )
            )
        return commands

    def set_regulator_slew_profile(self, channel, slew_dict, handler=None, kwargs=None, manual=False):
        try:
            channel_code = _normalize_regulator_profile_channel(channel)
            slew = _validate_regulator_profile_config(
                slew_dict,
                REGULATOR_PROFILE_SLEW_BOUNDS,
            )
        except ValueError as exc:
            return self._reject_regulator_profile_command(exc)

        return self.add_command_to_queue(
            'SET_REG_SLEW_PROFILE',
            channel_code,
            _pack_regulator_profile_u16_pair(
                slew["max_hz_delta_up_per_loop"],
                slew["max_hz_delta_down_per_loop"],
            ),
            slew["recovery_bypass_slew_ticks"],
            handler=handler,
            kwargs=kwargs,
            manual=manual,
        )

    def set_regulator_ready_profile(self, channel, ready_dict, handler=None, kwargs=None, manual=False):
        try:
            channel_code = _normalize_regulator_profile_channel(channel)
            ready = _validate_regulator_profile_config(
                ready_dict,
                REGULATOR_PROFILE_READY_BOUNDS,
            )
        except ValueError as exc:
            return self._reject_regulator_profile_command(exc)

        return self.add_command_to_queue(
            'SET_REG_READY_PROFILE',
            channel_code,
            ready["ready_tol_raw"],
            ready["consecutive_samples"],
            handler=handler,
            kwargs=kwargs,
            manual=manual,
        )

    def restore_regulator_profile(self, channels, source="baseline", handler=None, kwargs=None, manual=False):
        try:
            channel_mask = _normalize_regulator_profile_restore_mask(channels)
            source_code = _normalize_regulator_profile_restore_source(source)
        except ValueError as exc:
            return self._reject_regulator_profile_command(exc)

        return self.add_command_to_queue(
            'RESTORE_REG_PROFILE',
            channel_mask,
            source_code,
            0,
            handler=handler,
            kwargs=kwargs,
            manual=manual,
        )
    
    def reset_print_syringe(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('RESET_P',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def reset_refuel_syringe(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('RESET_R',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
        
    def set_absolute_XY(self, x, y, handler=None, kwargs=None, manual=False):
        """
        Set absolute X and Y positions.
        """
        if self.check_param_limits(x, ABSOLUTE_X_MIN, ABSOLUTE_X_MAX) and self.check_param_limits(y, ABSOLUTE_Y_MIN, ABSOLUTE_Y_MAX):
            return self.add_command_to_queue('ABSOLUTE_XY', x, y, 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(
                f'Absolute X or Y position out of range: '
                f'X={x} ({ABSOLUTE_X_MIN}, {ABSOLUTE_X_MAX}), '
                f'Y={y} ({ABSOLUTE_Y_MIN}, {ABSOLUTE_Y_MAX})'
            )
            return False
    
    def set_relative_X(self, x, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(x,-80000,80000):
            # calculate direction
            direction = 1 if x >= 0 else 0
            return self.add_command_to_queue('RELATIVE_X', direction, abs(x), 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Relative X position {x} out of range (-80000, 80000)')
            return False
    
    def set_absolute_X(self, x, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(x, ABSOLUTE_X_MIN, ABSOLUTE_X_MAX):
            sign = 1 if x >= 0 else 0
            x = abs(x)
            return self.add_command_to_queue('ABSOLUTE_X', sign, x, 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Absolute X position {x} out of range ({ABSOLUTE_X_MIN}, {ABSOLUTE_X_MAX})')
            return False
    
    def set_relative_Y(self, y, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(y,-60000,60000):
            # calculate direction
            direction = 1 if y >= 0 else 0
            return self.add_command_to_queue('RELATIVE_Y', direction, abs(y), 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Relative Y position {y} out of range (-60000, 60000)')
            return False
    
    def set_absolute_Y(self, y, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(y,0,60000):
            sign = 1 if y >= 0 else 0
            y = abs(y)
            return self.add_command_to_queue('ABSOLUTE_Y', sign, y, 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Absolute Y position {y} out of range (0, 60000)')
            return False
    
    def set_relative_Z(self, z, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(z,-130000,130000):
            direction = 1 if z >= 0 else 0
            return self.add_command_to_queue('RELATIVE_Z', direction, abs(z), 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Relative Z position {z} out of range (-130000, 130000)')
            return False
    
    def set_absolute_Z(self, z, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(z,0,130000):
            sign = 1 if z >= 0 else 0
            z = abs(z)
            return self.add_command_to_queue('ABSOLUTE_Z', sign, z, 30000, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Absolute Z position {z} out of range (0, 130000)')
            return False

    # def set_relative_coordinates(self, x, y, z, handler=None, kwargs=None, manual=False):
    #     if self.check_param_limits(x,-50000,50000) and self.check_param_limits(y,-50000,50000) and self.check_param_limits(z,-50000,50000):
    #         return self.add_command_to_queue('RELATIVE_XYZ', x, y, z, handler=handler, kwargs=kwargs, manual=manual)
        
    # def set_absolute_coordinates(self, x, y, z, handler=None, kwargs=None, manual=False):
    #     if self.check_param_limits(x,-50000,50000) and self.check_param_limits(y,-50000,50000) and self.check_param_limits(z,-50000,50000):
    #         return self.add_command_to_queue('ABSOLUTE_XYZ', x, y, 30000, handler=handler, kwargs=kwargs, manual=manual)
        
    def convert_to_psi(self,pressure):
        return round(((pressure - self.psi_offset) / self.fss) * self.psi_max,4)
    
    def convert_to_raw_pressure(self,psi):
        return int(round((psi / self.psi_max) * self.fss + self.psi_offset, 0))

    def set_relative_print_pressure(self,psi,handler=None,kwargs=None,manual=False):
        pressure = self.convert_to_raw_pressure(psi)
        pressure -= self.psi_offset
        print('Setting relative print pressure:',pressure)
        if self.check_param_limits(pressure,-2185,2185):
            sign = 1 if pressure >= 0 else 0
            pressure = abs(pressure)
            return self.add_command_to_queue('RELATIVE_PRESSURE_P',sign,pressure,0,handler=handler,kwargs=kwargs,manual=manual)
        
    def set_relative_refuel_pressure(self,psi,handler=None,kwargs=None,manual=False):
        pressure = self.convert_to_raw_pressure(psi)
        pressure -= self.psi_offset
        print('Setting relative refuel pressure:',pressure)
        if self.check_param_limits(pressure,-2185,2185):
            sign = 1 if pressure >= 0 else 0
            pressure = abs(pressure)
            return self.add_command_to_queue('RELATIVE_PRESSURE_R',sign, pressure, 0,handler=handler,kwargs=kwargs,manual=manual)

    def set_absolute_print_pressure(self,psi,handler=None,kwargs=None,manual=False,trace_metadata=None):
        pressure = self.convert_to_raw_pressure(psi)
        print('Setting absolute print pressure:',pressure)
        if self.check_param_limits(pressure,0,10376):
            return self.add_command_to_queue(
                'ABSOLUTE_PRESSURE_P',
                pressure,
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
                trace_metadata=trace_metadata,
            )
        
    def set_absolute_refuel_pressure(self,psi,handler=None,kwargs=None,manual=False,trace_metadata=None):
        pressure = self.convert_to_raw_pressure(psi)
        print('Setting absolute refuel pressure:',pressure)
        if self.check_param_limits(pressure,self.psi_offset,10376):
            return self.add_command_to_queue(
                'ABSOLUTE_PRESSURE_R',
                pressure,
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
                trace_metadata=trace_metadata,
            )

    def _validate_refuel_vacuum_pressure(self, psi):
        try:
            psi = float(psi)
        except (TypeError, ValueError):
            print(f'Refuel vacuum pressure is invalid: {psi}')
            return None
        if psi < -1.0 or psi > 0.0:
            print(f'Refuel vacuum pressure out of range (-1.0, 0.0): {psi}')
            return None
        return psi

    def enter_refuel_vacuum_mode(
        self,
        target_psi=-1.0,
        prep_position_steps=20000,
        move_hz=5000,
        handler=None,
        kwargs=None,
        manual=False,
    ):
        target_psi = self._validate_refuel_vacuum_pressure(target_psi)
        if target_psi is None:
            return False
        target_raw = self.convert_to_raw_pressure(target_psi)
        if (
            self.check_param_limits(target_raw, 764, self.psi_offset)
            and self.check_param_limits(int(prep_position_steps), 1, 100000)
            and self.check_param_limits(int(move_hz), 1, 40000)
        ):
            return self.add_command_to_queue(
                'REFUEL_VACUUM_ENTER',
                int(target_raw),
                int(prep_position_steps),
                int(move_hz),
                handler=handler,
                kwargs=kwargs,
                manual=manual,
            )
        return False

    def set_refuel_vacuum_pressure(self, pressure_psi, handler=None, kwargs=None, manual=False):
        pressure_psi = self._validate_refuel_vacuum_pressure(pressure_psi)
        if pressure_psi is None:
            return False
        target_raw = self.convert_to_raw_pressure(pressure_psi)
        if self.check_param_limits(target_raw, 764, self.psi_offset):
            return self.add_command_to_queue(
                'REFUEL_VACUUM_SET_TARGET',
                int(target_raw),
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
            )
        return False

    def exit_refuel_vacuum_mode(self, restore_pressure_psi, handler=None, kwargs=None, manual=False):
        try:
            restore_pressure_psi = float(restore_pressure_psi)
        except (TypeError, ValueError):
            print(f'Refuel vacuum restore pressure is invalid: {restore_pressure_psi}')
            return False
        if restore_pressure_psi < 0:
            restore_pressure_psi = 0.0
        restore_raw = self.convert_to_raw_pressure(restore_pressure_psi)
        if self.check_param_limits(restore_raw, self.psi_offset, 10376):
            return self.add_command_to_queue(
                'REFUEL_VACUUM_EXIT',
                int(restore_raw),
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
            )
        return False

    def set_print_pulse_width(self,pulse_width,handler=None,kwargs=None,manual=False,trace_metadata=None):
        if self.check_param_limits(pulse_width,100,10000):
            return self.add_command_to_queue(
                'SET_WIDTH_P',
                int(pulse_width),
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
                trace_metadata=trace_metadata,
            )
        
    def set_refuel_pulse_width(self,pulse_width,handler=None,kwargs=None,manual=False,trace_metadata=None):
        if self.check_param_limits(pulse_width,100,10000):
            return self.add_command_to_queue(
                'SET_WIDTH_R',
                int(pulse_width),
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
                trace_metadata=trace_metadata,
            )
    
    def enter_print_mode(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('ENABLE_PRINT_PROFILE',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def exit_print_mode(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('DISABLE_PRINT_PROFILE',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def home_motor_handler(self):
        self.homed = True
        self.location = 'Home'
        self.homing_completed.emit()

    def _complete_xy_rehome(self, additional_handler=None, additional_kwargs=None):
        report = dict(getattr(self, "_xy_motion_fault_report", None) or {})
        self._record_black_box_event(
            "xy_motion_recovery_completed",
            {"failed_command_number": report.get("failed_command_number")},
        )
        # homing_completed is delivered synchronously to the Controller, so the
        # model is homed before the View observes recovery returning to idle.
        self.home_motor_handler()
        self._xy_motion_fault_report = None
        self._xy_motion_fault_key = None
        self._set_xy_motion_recovery_state("idle")
        if additional_handler is not None and additional_handler != self.home_motor_handler:
            additional_handler(**dict(additional_kwargs or {}))

    def home_motors(self,handler=None,kwargs=None,manual=False):
        if self._rack_blocked or self._rack_transfer:
            self.error_occurred.emit("Use Review Rack and Home before continuing.")
            return False
        # A new home invalidates the previous coordinate reference immediately.
        # Only the final command handler may mark the machine homed again.
        self.homed = False
        self.location = 'Unknown'
        recovery_state = self.get_xy_motion_recovery_state()
        if recovery_state != "idle":
            if recovery_state != "home_required":
                self.error_occurred.emit(
                    "Cannot home yet. Clear Queue must be confirmed after the XY motion failure."
                )
                return False
            if (
                not self._transport_ready
                or self._tx_paused
                or self._sequence_pause
                or not self.check_if_all_completed()
            ):
                self.error_occurred.emit(
                    "Cannot start XY recovery home until transport is ready and the command queue is empty."
                )
                return False

            self._xy_rehome_batch_queuing = True
            self._xy_rehome_batch_index = 0
            self._sequence_pause = True
            queued = []
            try:
                queued.append(self.add_command_to_queue(
                    'HOME_Z', 10000, 1000, 1000,
                    handler=None, kwargs=None, manual=manual,
                    _xy_rehome_authorized=True,
                ))
                queued.append(self.add_command_to_queue(
                    'HOME_XY', 10000, 1000, 1000,
                    handler=None, kwargs=None, manual=manual,
                    _xy_rehome_authorized=True,
                ))
                queued.append(self.add_command_to_queue(
                    'HOME_PR_BOTH', 10000, 1000, 1000,
                    handler=lambda: self._complete_xy_rehome(handler, kwargs),
                    kwargs=None,
                    manual=manual,
                    _xy_rehome_authorized=True,
                ))
            except Exception as exc:
                self._record_black_box_event(
                    "xy_rehome_batch_queue_failed",
                    {"error": str(exc)},
                )
                queued.append(False)
            finally:
                self._xy_rehome_batch_queuing = False
                self._sequence_pause = False

            if len(queued) != 3 or not all(queued):
                self.command_queue.cancel_nonterminal_commands()
                self._xy_rehome_batch_index = 0
                self._xy_rehome_command_numbers.clear()
                self._set_xy_motion_recovery_state("home_required")
                self.error_occurred.emit(
                    "The full recovery home could not be queued. Clear Queue and try Home again."
                )
                return False

            self._xy_rehome_command_numbers = {
                int(command.command_number) for command in queued
            }
            self._set_xy_motion_recovery_state("home_in_progress")
            self._record_black_box_event(
                "xy_rehome_batch_queued",
                {"command_numbers": sorted(self._xy_rehome_command_numbers)},
            )
            self.begin_execution_timer()
            self.pump_send_queue()
            return True

        if handler is None:
            handler = self.home_motor_handler
        # Admit the entire Home before the first command can be sent. A refused
        # axis must neither leave a queued prefix nor run the success handler.
        queue = self.command_queue
        staged = CommandQueue()
        start = queue.command_number
        staged.command_number = start
        for step in FULL_HOME_STEPS:
            if not self.add_command_to_queue(
                step, 10000, 1000, 1000, handler=handler if step == "HOME_PR_BOTH" else None,
                kwargs=kwargs, manual=manual, _home_batch=staged,
            ):
                return False
        if (self.command_queue is not queue or queue.command_number != start
                or tuple(cmd.command_type for cmd in staged.queue) != FULL_HOME_STEPS):
            return False
        queue.queue.extend(staged.queue)
        queue.command_number = staged.command_number
        queue._empty_completion_emitted = False
        for command in staged.queue:
            queue._emit_command_event(command, "queued")
        if self._transport_ready and not self._tx_paused and not self._sequence_pause:
            self.pump_send_queue()
        return True
    
    def home_regulators(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('HOME_PR_BOTH',10000,1000,1000,handler=handler,kwargs=kwargs,manual=manual)
    
    def open_gripper_handler(self,additional_handler=None):
        if additional_handler is not None:
            additional_handler()
        self.gripper_open.emit()

    def open_gripper(self,handler=None,kwargs=None,manual=False):
        if handler == None:
            new_handler = self.open_gripper_handler
        else:
            new_handler = lambda: self.open_gripper_handler(handler)
        return self.add_command_to_queue('OPEN_GRIPPER',0,0,0,handler=new_handler,kwargs=kwargs,manual=manual)
    
    def close_gripper_handler(self,additional_handler=None):
        if additional_handler is not None:
            additional_handler()
        self.gripper_closed.emit()

    def close_gripper(self,handler=None,kwargs=None,manual=False):
        if handler == None:
            new_handler = self.close_gripper_handler
        else:
            new_handler = lambda: self.close_gripper_handler(handler)
        return self.add_command_to_queue('CLOSE_GRIPPER',0,0,0,handler=new_handler,kwargs=kwargs,manual=manual)
        
    def gripper_off_handler(self):
        self.gripper_off_signal.emit()

    def gripper_off(self,handler=None,kwargs=None,manual=False):
        if handler == None:
            handler = self.gripper_off_handler
        return self.add_command_to_queue('GRIPPER_OFF',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def wait_command(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('WAIT',200,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def wait_ms(self, ms: int, handler=None, kwargs=None, manual=False):
        """Queue a firmware WAIT for ms milliseconds (param1=ms)."""
        ms = int(ms)
        if self.check_param_limits(ms, 1, 600000):  # 1 ms .. 10 min (adjust as you like)
            return self.add_command_to_queue('WAIT', ms, 0, 0, handler=handler, kwargs=kwargs, manual=manual)
        return False

    def _get_dispense_rate_hz(self):
        machine_model = getattr(getattr(self, "model", None), "machine_model", None)
        getter = getattr(machine_model, "get_dispense_frequency_hz", None)
        try:
            value = getter() if callable(getter) else getattr(machine_model, "dispense_frequency_hz", 0)
        except Exception:
            value = 0
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0
    
    def print_droplets(self,droplet_count,handler=None,kwargs=None,manual=False):
        rate_hz = self._get_dispense_rate_hz()
        session = 0
        if kwargs and "execution_intent_id" in kwargs:
            if (not self.supports_dispense_results or not kwargs["execution_intent_id"]
                    or type(droplet_count) is not int or not 1 <= droplet_count <= MAX_ARRAY_PAIRS
                    or not 0 <= rate_hz <= 65535):
                return False
            session = self._regulator_session
        else:
            self.check_param_limits(droplet_count,1,1000)
        return self.add_command_to_queue('DISPENSE',int(droplet_count),rate_hz,session,handler=handler,kwargs=kwargs,manual=manual)

    def LED_on(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('LED_ON',0,0,0,handler=handler,kwargs=kwargs,manual=manual)

    def LED_off(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('LED_OFF',0,0,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def start_refuel_camera(self):
        self.refuel_camera.start_camera()
        return

    def capture_refuel_image(self):
        return self.refuel_camera.capture_image()

    def stop_refuel_camera(self):
        self.refuel_camera.stop_camera()
        return

    def refuel_led_on(self):
        self.refuel_camera.led_on()
        return

    def refuel_led_off(self):
        self.refuel_camera.led_off()
        return
    
    def start_droplet_camera(self):
        if self._pickup_guard and (self._pickup_guard.failure or self._pickup_guard.apply_attempted):
            return self._pickup_guard.refuse("unapproved camera restart")
        self.droplet_camera.start_camera()
        return
    
    def capture_droplet_image(self, *, throughput_mode=False, capture_request_id=None, capture_context=None):
        guard = self._pickup_guard
        if guard:
            context = capture_context or {}
            count = self._confirmed_imaging_droplet_count
            if (not self.pickup_calibrating or guard.apply_attempted or throughput_mode or capture_request_id is None
                    or context.get("kind") != "calibration_capture"
                    or context.get("calibration_process") not in {
                        "NozzlePositionCalibrationProcess", "NozzleFocusCalibrationProcess",
                        "DropletEmergenceCalibrationProcess", "PressureBandCalibrationProcess",
                        "PressureTrajectoryCalibrationProcess", "PressureSweepCharacterizationProcess"}
                    or count not in (0, 1) or self._operator_pause or self._tx_paused
                    or self._disconnect_in_progress or not self._transport_ready
                    or self._transport_fault_report or self.regulator_motion_fault):
                return guard.refuse("unapproved imager capture")
            if getattr(self, "_telemetry_capture", None) is not None:
                try:
                    self.droplet_camera._pickup_telemetry_machine = weakref.ref(self)
                except (AttributeError, TypeError):
                    pass
            guard.capture = (capture_request_id, count, self._transport_epoch)
            # Read the Qt process on the GUI thread. Count the pressure only
            # when this exact request reaches the guarded trigger worker.
            guard.sweep_point = None
            if count and context.get("calibration_process") == "PressureSweepCharacterizationProcess":
                manager = getattr(self.model, "calibration_manager", None)
                process = getattr(manager, "activeCalibration", None)
                run = context.get("calibration_run_id")
                pressure = getattr(process, "cur_pressure", None)
                if (context.get("calibration_phase") == "pressure_sweep_characterization"
                        and getattr(process, "phase_name", None) == context["calibration_phase"]
                        and context.get("set_attr") == "droplet_image"
                        and isinstance(run, str) and run == getattr(manager, "_run_id", None)
                        and type(pressure) in (float, int)):
                    guard.sweep_point = (run, pressure)
                else:
                    guard.sweep_point = (None, None)  # Incomplete provenance blocks sweep recovery.
            # Snapshot only cached scalar values on the GUI thread. Do not
            # retain the full capture context or touch Qt models in the worker.
            mm = self.model.machine_model
            command = getattr(mm, "current_command_num", None)
            pressure = getattr(mm, "current_print_pressure", None)
            setting = guard.sweep_point[1] if guard.sweep_point else None
            phase = context.get("calibration_phase")
            self.droplet_camera._pickup_queued = dict(
                request_id=_attempt_value(capture_request_id), calibration_phase=_attempt_value(phase),
                calibration_process=_attempt_value(context["calibration_process"]),
                current_command_num=_attempt_value(command), print_pressure_psi=_attempt_value(pressure),
                pressure_psi=_attempt_value(setting),
            )
        # Throughput mode is intended for repeated live imaging; keep strict mode for calibration.
        success_reasons = ("threshold", "fallback") if throughput_mode else ("threshold",)
        attempts = 2 if throughput_mode else 5
        attempt_timeout_s = 0.2 if throughput_mode else 1.0
        small_sleep_between = 0.01 if throughput_mode else 0.05
        max_new_frames = 4 if throughput_mode else 10
        return self.droplet_camera.capture_with_retry_async(
            attempts=attempts,
            max_new_frames=max_new_frames,
            attempt_timeout_s=attempt_timeout_s,
            small_sleep_between=small_sleep_between,
            success_reasons=success_reasons,
            request_id=capture_request_id,
            capture_context=capture_context,
            requested_droplet_count=getattr(
                self,
                "_confirmed_imaging_droplet_count",
                None,
            ),
            transport_epoch=int(getattr(self, "_transport_epoch", 0)),
        )

    def recover_droplet_capture(self, reason=""):
        recover = getattr(self.droplet_camera, "recover_stale_capture", None)
        if callable(recover):
            return recover(reason=reason)
        return {"ok": False, "reason": "recovery_not_supported"}

    def get_droplet_capture_state(self):
        getter = getattr(self.droplet_camera, "get_capture_state", None)
        if callable(getter):
            return getter()
        return {}

    def get_flash_safety_state(self):
        state = default_flash_safety_state()
        try:
            state.update(dict(getattr(self, "_flash_state", {}) or {}))
        except Exception:
            pass
        return {
            "flash_session_armed": bool(state.get("flash_session_armed", False)),
            "flash_fault_latched": bool(state.get("flash_fault_latched", False)),
            "flash_fault_reason": str(state.get("flash_fault_reason", "") or ""),
        }
    
    def stop_droplet_camera(self):
        guard = self._pickup_guard
        camera = self.droplet_camera
        applied = guard and guard.recovery_trusted and guard.apply_attempted and guard.active == "calibration"
        if not applied and (not guard or guard.recovery != "cleanup"):
            camera.stop_camera()
            return
        # The imager dialog deliberately continues cleanup on exceptions. Keep
        # deregulation available but never let an unverified close release motion.
        first = guard.camera_stopped is None
        guard.camera_stopped = False
        backend = camera._get_current_capture_backend()
        identity = (camera, camera.camera, camera._grab_thread, backend, camera._capture_generation)
        stopped = camera.stop_camera(verify=True)
        guard.camera_stopped = (first and (applied or guard.calibration_stopped) and stopped is True
                                and backend is camera._get_current_capture_backend()
                                and identity == guard.camera_identity and not guard.trigger_worker.is_alive())
    
    def start_read_camera(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('START_READ_CAMERA',0,0,0,handler=handler,kwargs=kwargs,manual=manual)

    def stop_read_camera(self,handler=None,kwargs=None,manual=False):
        return self.add_command_to_queue('STOP_READ_CAMERA',0,0,0,handler=handler,kwargs=kwargs,manual=manual)

    def set_exposure_time(self, exposure_time, handler=None, trace_metadata=None):
        return self.droplet_camera.change_exposure_time(exposure_time,handler=handler)

    def set_droplet_capture_profile(self, profile_name: str):
        guard = self._pickup_guard
        if guard and (guard.recovery or (guard.recovery_trusted and guard.apply_attempted)):
            # Restoring the default profile on dialog exit can restart the camera.
            return self.get_droplet_capture_profile()
        if hasattr(self.droplet_camera, "set_capture_profile"):
            return self.droplet_camera.set_capture_profile(profile_name)
        return "default"

    def get_droplet_capture_profile(self):
        getter = getattr(self.droplet_camera, "get_capture_profile", None)
        if callable(getter):
            return getter()
        return "default"

    def get_droplet_capture_profile_state(self):
        getter = getattr(self.droplet_camera, "get_capture_profile_state", None)
        if callable(getter):
            return getter()
        return {
            "requested_profile": self.get_droplet_capture_profile(),
            "effective_profile": self.get_droplet_capture_profile(),
            "fallback_active": False,
            "fallback_reason": None,
            "fallback_error": None,
        }

    def set_droplet_capture_performance_diagnostics_enabled(self, enabled):
        setter = getattr(self.droplet_camera, "set_capture_performance_diagnostics_enabled", None)
        if callable(setter):
            return setter(bool(enabled))
        return bool(enabled)

    def set_droplet_capture_debug_logging_enabled(self, enabled):
        setter = getattr(self.droplet_camera, "set_capture_debug_logging_enabled", None)
        if callable(setter):
            return setter(bool(enabled))
        return bool(enabled)
    
    def set_flash_duration(self,duration,handler=None,kwargs=None,manual=False,trace_metadata=None):
        duration = int(duration)
        # Hardware safety limit to protect LED; firmware also enforces this clamp.
        safe_duration = max(100, min(5000, duration))
        if safe_duration != duration:
            print(f"Clamped flash duration from {duration} ns to {safe_duration} ns for LED safety.")
        return self.add_command_to_queue(
            'SET_WIDTH_F',
            safe_duration,
            0,
            0,
            handler=handler,
            kwargs=kwargs,
            manual=manual,
            trace_metadata=trace_metadata,
        )

    def set_flash_delay(self,delay,handler=None,kwargs=None,manual=False,trace_metadata=None):
        delay = int(round(float(delay), 0))
        if delay >= 100:
            return self.add_command_to_queue(
                'SET_DELAY_F',
                delay,
                0,
                0,
                handler=handler,
                kwargs=kwargs,
                manual=manual,
                trace_metadata=trace_metadata,
            )

    def set_imaging_droplets(self,droplets,handler=None,kwargs=None,manual=False,trace_metadata=None):
        confirmed_count = int(droplets)

        def _confirm_then_continue(**completed_kwargs):
            self._confirmed_imaging_droplet_count = confirmed_count
            if handler is not None:
                handler(**completed_kwargs)

        return self.add_command_to_queue(
            'SET_IMAGE_DROPLETS',
            confirmed_count,
            0,
            0,
            handler=_confirm_then_continue,
            kwargs=kwargs,
            manual=manual,
            trace_metadata=trace_metadata,
        )

    def print_only(self,droplet_count,handler=None,kwargs=None,manual=False):
        self.check_param_limits(droplet_count,1,1000)
        rate_hz = self._get_dispense_rate_hz()
        return self.add_command_to_queue('DISPENSE_PRINT',int(droplet_count),rate_hz,0,handler=handler,kwargs=kwargs,manual=manual)

    def refuel_only(self,droplet_count,handler=None,kwargs=None,manual=False):
        self.check_param_limits(droplet_count,1,1000)
        rate_hz = self._get_dispense_rate_hz()
        return self.add_command_to_queue('DISPENSE_REFUEL',int(droplet_count),rate_hz,0,handler=handler,kwargs=kwargs,manual=manual)
    
    def enable_print_profile(
        self,
        handler=None,
        kwargs=None,
        manual=False,
        *,
        deferred_gripper_refresh=False,
    ):
        refresh_mode = 1 if bool(deferred_gripper_refresh) else 0
        return self.add_command_to_queue(
            'ENABLE_PRINT_PROFILE',
            refresh_mode,
            0,
            0,
            handler=handler,
            kwargs=kwargs,
            manual=manual,
        )
    
    def disable_print_profile(self, handler=None, kwargs=None, manual=False):
        return self.add_command_to_queue('DISABLE_PRINT_PROFILE', 0, 0, 0, handler=handler, kwargs=kwargs, manual=manual)

    def set_gripper_params(self, refresh_period, pulse_duration, handler=None, kwargs=None, manual=False):
        if self.check_param_limits(refresh_period, 1000, 1000000) and self.check_param_limits(pulse_duration, 100, 10000):
            return self.add_command_to_queue('SET_GRIPPER_PARAMS', refresh_period, pulse_duration, 0, handler=handler, kwargs=kwargs, manual=manual)
        else:
            print(f'Gripper parameters out of range: refresh_period={refresh_period}, pulse_duration={pulse_duration}')
            return False
        
    def calibrate_pressure_handler(self):
        self.all_calibration_droplets_printed.emit()

    def print_calibration_droplets(self,num_droplets,manual=False,pressure=None,pulse_width=None):
        print('Machine: Printing calibration droplets')
        # if self.balance.simulate:
        #     if pressure is None:
        #         pressure = self.get_current_print_pressure()
        #     self.balance_droplets.append([num_droplets,pressure])
        self.check_param_limits(num_droplets,1,1000)
        self.print_droplets(num_droplets,handler=self.calibrate_pressure_handler,manual=manual)


