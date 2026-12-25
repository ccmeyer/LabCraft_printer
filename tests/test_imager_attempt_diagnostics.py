"""Attended imager observations on memory GPIO, independent of the guard receipt."""

import json
from types import SimpleNamespace

import pytest

from Machine_FreeRTOS import StaleCaptureBackend
from tools import operator_print
from test_droplet_camera_trigger_cleanup import (
    _EdgeAlwaysReady, _EdgeNeverReady, _EdgeNoStaleThenFired, _EdgeNoStaleThenFiredWithCallback,
    _EdgeRaisesOnConsume, _make_async_camera,
)
from test_pickup_transport import at_imager, launch, machine, missing_edge, request_capture, rig, start_capture


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_timeout_snapshot_precedes_guard_failure_and_outlives_camera(at_imager):
    b = at_imager.b
    camera = b.droplet_camera
    assert b.pickup_imager_diagnostic() == {}
    observed = []
    original = camera._pickup_trigger_failed

    def sample(*args):
        observed.append(b.pickup_imager_diagnostic())
        original(*args)

    camera._pickup_trigger_failed = sample
    edge = _EdgeNeverReady()
    result = missing_edge(at_imager, edge)
    assert result["reason"] == "edge_timeout"
    assert edge.wait_calls == [0, 1.0] and edge.consume_count == 0
    assert camera._trig_line.values == [1, 0]
    diagnostic, = observed
    row, = diagnostic["attempts"]
    assert row["request_id"] == 3 and row["generation"] == row["attempt_index"] == 1
    assert row["requested_droplet_count"] == 1 and row["reason"] == "edge_timeout"
    assert row["started_ns"] <= row["trigger_high_ns"] <= row["trigger_low_ns"]
    assert row["trigger_low_ns"] <= row["edge_wait_started_ns"] <= row["edge_wait_ended_ns"]
    assert row["ack_seen_ns"] is row["ack_consumed_ns"] is row["ack_level"] is None
    assert row["frame_reason"] is None and row["drained_edges"] == 0
    assert row["calibration_process"] == "PressureSweepCharacterizationProcess"
    assert row["calibration_phase"] == "pressure_sweep_characterization"
    assert row["current_command_num"] == at_imager.mm.current_command_num
    assert row["print_pressure_psi"] == at_imager.mm.current_print_pressure
    assert json.loads(json.dumps(diagnostic, allow_nan=False)) == diagnostic
    assert b.pickup_evidence()["recovery"] == "available" and "attempts" not in b.pickup_evidence()
    at_imager.status(at_imager.last, print_active=1, refuel_active=1)
    camera.stop_camera()
    assert b.pickup_imager_diagnostic() == diagnostic
    receipt = operator_print.imager_observation(b)
    assert receipt["attempts"] == [row] and receipt["transport_epoch"] == b._transport_epoch
    queue, optics = receipt["status"][-2:]
    assert queue["cmd_depth"] == 0 and "Flashes" not in queue
    assert optics["Flashes"] == optics["Ext_counter"] == 0 and optics["print_active"] == 1
    assert "cmd_depth" not in optics
    row.clear()
    assert b.pickup_imager_diagnostic()["attempts"][-1]["reason"] == "edge_timeout"


def capture(camera):
    queued = camera.capture_with_retry_async.call_args.kwargs
    return camera.capture_non_blocking(
        request_id=queued["request_id"], generation=camera._capture_generation,
        requested_droplet_count=queued["requested_droplet_count"], transport_epoch=queued["transport_epoch"])


@pytest.mark.parametrize("fault", ["edge_consume_error", "edge_wait_error", "trigger_high_error",
                                  "trigger_low_error", "stale_backend", "edge_drain_stuck"])
def test_partial_gpio_observations_do_not_claim_ack(at_imager, fault):
    b = at_imager.b
    start_capture(at_imager)
    camera = b.droplet_camera
    backend = camera._capture_backend

    def broken():
        raise OSError("detail excluded" * 100)

    if fault == "edge_consume_error":
        backend.edge_line = _EdgeRaisesOnConsume()
    elif fault == "edge_wait_error":
        backend.edge_line = _EdgeNoStaleThenFiredWithCallback(broken)
    elif fault == "trigger_high_error":
        high = backend.trigger_high

        def uncertain_high():
            high()
            broken()

        backend.trigger_high = uncertain_high
    elif fault == "trigger_low_error":
        backend.trigger_low = broken
    elif fault == "stale_backend":
        backend.edge_line = _EdgeNoStaleThenFiredWithCallback(
            lambda: setattr(camera, "_capture_generation", 1))
    else:
        camera.prearm_drain_max_edges = 2
        backend.edge_line = _EdgeAlwaysReady()

    if fault in ("edge_wait_error", "edge_drain_stuck"):
        capture(camera)
    else:
        with pytest.raises((RuntimeError, OSError, StaleCaptureBackend)):
            capture(camera)
    row, = b.pickup_imager_diagnostic()["attempts"]
    assert row["reason"] == fault
    assert row["ack_consumed_ns"] is row["frame_reason"] is None
    assert (row["ack_seen_ns"] is not None) == (fault in ("edge_consume_error", "stale_backend"))
    assert (row["trigger_high_ns"] is None) == (fault in ("trigger_high_error", "edge_drain_stuck"))
    if fault == "edge_drain_stuck":
        assert row["drained_edges"] == backend.edge_line.consume_count == 2
    if fault == "trigger_low_error":
        assert row["trigger_low_ns"] is None
    if fault == "trigger_high_error":
        assert backend.trigger_line.values == [1, 0] and row["trigger_low_ns"] is not None
        assert b.pickup_evidence()["failure"] and "recovery" not in b.pickup_evidence()
    assert "detail excluded" not in json.dumps(row)


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("primary", ["high", "low"])
def test_failed_deassertion_keeps_primary_gpio_fault_and_hold(at_imager, primary):
    b = at_imager.b
    start_capture(at_imager)
    camera = b.droplet_camera
    backend = camera._capture_backend
    events = []
    camera.imaging_ejection_event.connect(events.append)
    high = backend.trigger_high
    lows = []

    def write_high():
        high()
        if primary == "high":
            raise OSError("first high")

    def write_low():
        lows.append(0)
        if primary == "low" and len(lows) == 1:
            raise OSError("first low")
        raise OSError("cleanup failed")

    backend.trigger_high, backend.trigger_low = write_high, write_low
    with pytest.raises(OSError, match="first " + primary):
        capture(camera)
    assert backend.trigger_line.values == [1]
    assert len(lows) == (1 if primary == "high" else 2)
    assert events[-1].lifecycle.name == "UNCERTAIN"
    assert b.pickup_evidence()["failure"] and not b.pickup_cleanup_ready()
    row, = b.pickup_imager_diagnostic()["attempts"]
    assert row["reason"] == f"trigger_{primary}_error" and row["cleanup_low_failed"] is True
    assert row["trigger_low_ns"] is row["ack_seen_ns"] is row["ack_consumed_ns"] is None


def test_bounded_history_has_queued_values_no_images_and_ack_then_frame(at_imager):
    t = at_imager
    b = t.b
    camera = b.droplet_camera
    start_capture(t)
    t.c.model.calibration_manager = SimpleNamespace(
        _run_id="sweep", activeCalibration=SimpleNamespace(
            cur_pressure=0.63, phase_name="pressure_sweep_characterization"))
    for request_id in range(4, 13):
        t.mm.current_print_pressure = 0.62
        request_capture(b, request_id, "sweep")
        t.mm.current_print_pressure = float("nan")
        edge = camera._capture_backend.edge_line = _EdgeNoStaleThenFired()
        capture(camera)
        assert edge.wait_calls == [0, 1] and edge.consume_count == 1
        camera._cap_emit_rotate = False
        with camera._cv:
            camera._complete_capture_locked(camera.latest_frame, {"bytes": b"test"}, 88.0, "threshold")
    rows = b.pickup_imager_diagnostic()["attempts"]
    assert [r["request_id"] for r in rows] == list(range(5, 13))
    assert json.loads(json.dumps(rows, allow_nan=False)) == rows
    for row in rows:
        assert row["print_pressure_psi"] == 0.62 and row["pressure_psi"] == 0.63
        assert row["reason"] == "acknowledged" and row["frame_reason"] == "threshold"
        assert row["trigger_high_ns"] <= row["trigger_low_ns"] <= row["ack_seen_ns"] <= row["ack_consumed_ns"]
        assert all(value is None or type(value) in (str, float, int) for value in row.values())
    assert b.pickup_evidence()["failure"] is None


def test_frame_timeout_preserves_ack_and_attempt_number(at_imager, tmp_path, request):
    from tools.qualification.hil.telemetry_capture import attach_telemetry

    b = at_imager.b
    recorder = attach_telemetry(b, tmp_path / operator_print.TELEMETRY, "imager")
    request.addfinalizer(recorder.close)
    start_capture(at_imager)
    camera = b.droplet_camera
    camera._capture_backend.edge_line.event_wait = lambda timeout: bool(timeout)
    camera._cap_done.wait = lambda *_: False
    with pytest.raises(RuntimeError, match="after 2 attempts"):
        camera.capture_with_retry_sync(
            attempts=2, small_sleep_between=0, request_id=3, generation=camera._capture_generation,
            requested_droplet_count=1, transport_epoch=b._transport_epoch)
    rows = b.pickup_imager_diagnostic()["attempts"]
    assert [r["attempt_index"] for r in rows] == [1, 2]
    assert all(r["reason"] == "acknowledged" and r["frame_reason"] == "attempt_timeout" for r in rows)
    assert camera._trig_line.values == [1, 0, 1, 0]
    assert recorder.close()
    report = operator_print.performance_report(tmp_path, "imager")
    assert report["coverage"] == "complete", report
    imaging = report["imaging"]
    assert imaging["retries"] == 1 and imaging["trigger_failures"] == 0
    assert imaging["trigger_to_ack_ms"]["count"] == 2
    assert imaging["frame_reasons"] == {"attempt_timeout": 2}


@pytest.mark.parametrize("late_phase", ["retrying", "drain_start", "edge_consume_done"])
def test_late_frame_cannot_rewrite_timeout_or_complete_next_attempt(at_imager, late_phase):
    b = at_imager.b
    start_capture(at_imager)
    camera = b.droplet_camera
    camera._cap_emit_rotate = False
    camera._capture_backend.edge_line.event_wait = lambda timeout: bool(timeout)
    waits, observed = [], []
    log_phase = camera._log_capture_phase

    def complete(reason):
        with camera._cv:
            camera._complete_capture_locked(camera.latest_frame, {}, 88.0, reason)

    def deliver_late(phase, **kwargs):
        if phase == late_phase and len(waits) == 1:
            complete("fallback")
            observed.append(b.pickup_imager_diagnostic()["attempts"])
        return log_phase(phase, **kwargs)

    def wait(timeout):
        waits.append(timeout)
        if len(waits) == 1:
            return False
        complete("threshold")
        return True

    camera._log_capture_phase = deliver_late
    camera._cap_done.wait = wait
    result = camera.capture_with_retry_sync(
        attempts=2, small_sleep_between=0, request_id=3, generation=camera._capture_generation,
        requested_droplet_count=1, transport_epoch=b._transport_epoch)
    assert result["status"] == "success"
    during_retry, = observed
    assert during_retry[0]["frame_reason"] == "attempt_timeout"
    if late_phase != "retrying":
        assert during_retry[1]["frame_reason"] is None
        assert during_retry[1]["reason"] != "fallback"
    rows = b.pickup_imager_diagnostic()["attempts"]
    assert [row["frame_reason"] for row in rows] == ["attempt_timeout", "threshold"]
    assert camera._trig_line.values == [1, 0, 1, 0]


@pytest.mark.parametrize("phase", ["frame_timeout", "dual_stream_failure", "retry_sleep"])
def test_cancelled_capture_never_restarts_camera_or_drains_next_edge(at_imager, phase, monkeypatch):
    b, controller = at_imager.b, at_imager.c
    start_capture(at_imager)
    camera = b.droplet_camera
    edge = camera._capture_backend.edge_line = _EdgeNoStaleThenFired()
    controller.pending_capture_active = True
    controller.pending_capture_request_id = 3
    controller.pending_capture_callback = lambda frame: None
    restarts = []
    monkeypatch.setattr(camera, "start_camera", lambda: restarts.append("start"))
    monkeypatch.setattr(camera, "stop_camera", lambda: restarts.append("stop"))

    def frame_wait(timeout):
        if phase == "retry_sleep":
            return False
        controller._on_pending_capture_timeout()
        if phase == "dual_stream_failure":
            camera._handle_dual_stream_runtime_failure(
                OSError("lost stream"), request_id=3, generation=camera._capture_generation)
            return True
        return False

    def on_phase(name, **kwargs):
        if name == "retrying" and phase == "retry_sleep":
            controller._on_pending_capture_timeout()

    camera._cap_done.wait = frame_wait
    camera._log_capture_phase = on_phase
    with pytest.raises(RuntimeError, match="controller capture timeout"):
        camera.capture_with_retry_sync(
            attempts=2, small_sleep_between=0, request_id=3, generation=camera._capture_generation,
            requested_droplet_count=1, transport_epoch=b._transport_epoch)
    assert restarts == []
    assert edge.wait_calls == [0, 1] and camera._trig_line.values == [1, 0]
    attempt, = b.pickup_imager_diagnostic()["attempts"]
    assert attempt["reason"] == "acknowledged"
    assert attempt["frame_reason"] == ("dual_stream_lores_failed" if phase == "dual_stream_failure"
                                       else "attempt_timeout")
    assert not b.pickup_evidence().get("recovery")


def test_ordinary_camera_has_no_pickup_history(rig):
    camera = rig.b.droplet_camera = _make_async_camera()
    camera._capture_backend.edge_line = _EdgeNeverReady()
    camera.capture_non_blocking(request_id="ordinary")
    assert camera._cap_result["reason"] == "edge_timeout"
    assert rig.b.pickup_imager_diagnostic() == {} and not hasattr(camera, "_pickup_attempts")


def test_failed_drain_has_no_trigger_or_ack(at_imager):
    b = at_imager.b
    start_capture(at_imager)
    camera = b.droplet_camera

    def broken(timeout):
        assert timeout == 0
        raise OSError("drain failed")

    camera._capture_backend.event_wait = broken
    with pytest.raises(OSError, match="drain failed"):
        camera.capture_with_retry_sync(request_id=3, generation=camera._capture_generation,
                                       requested_droplet_count=1, transport_epoch=b._transport_epoch)
    row, = b.pickup_imager_diagnostic()["attempts"]
    assert row["reason"] == "prearm_error"
    assert row["trigger_high_ns"] is row["trigger_low_ns"] is row["ack_seen_ns"] is None
    assert camera._trig_line.values == []


def broken_edge_wait():
    edge = _EdgeNeverReady()

    def wait(timeout):
        edge.wait_calls.append(timeout)
        if timeout:
            raise OSError("edge wait failed")
        # A late edge is available if the worker starts another drain.
        return len(edge.wait_calls) == 3

    edge.event_wait = wait
    return edge


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_guarded_wait_error_keeps_primary_failure_without_redraining(at_imager):
    b = at_imager.b
    edge = broken_edge_wait()
    result = missing_edge(at_imager, edge)
    assert result["reason"] == "edge_wait_error" and "edge_wait_error" in result["error"]
    assert edge.wait_calls == [0, 1.0] and edge.consume_count == 0
    assert result["capture_info"]["error"] == "edge wait failed"
    row, = b.pickup_imager_diagnostic()["attempts"]
    assert row["reason"] == "edge_wait_error" and row["ack_seen_ns"] is None
    assert b.pickup_evidence()["failure"] and "recovery" not in b.pickup_evidence()


def test_ordinary_wait_error_still_retries():
    camera = _make_async_camera()
    edge = camera._capture_backend.edge_line = broken_edge_wait()
    with pytest.raises(RuntimeError, match="after 2 attempts"):
        camera.capture_with_retry_sync(attempts=2, small_sleep_between=0)
    assert edge.wait_calls == [0, 1, 0, 0, 1] and edge.consume_count == 1
    assert camera._trig_line.values == [1, 0, 1, 0]
