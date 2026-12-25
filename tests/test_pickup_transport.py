"""Exercise the restricted Qt actions against the real queue and a memory-only port."""

from threading import Event, Thread
from time import sleep
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

import Machine_FreeRTOS as mfr
from test_array_positioning import assert_unprinted
from test_machine_reset_report import _benign_startup_report
from test_rack_transfers import launch, machine, rig
from test_regulator_motion_recovery import _outcome, _terminal
from test_recovery_reader_boundaries import _connect_fake_reader, _status, _frame, _tlv
from rack_transfer_helpers import PARK, CAMERA, rack_app
from test_droplet_camera_trigger_cleanup import (
    _make_async_camera, _EdgeNoStaleThenFired, _EdgeNeverReady, _EdgeRaisesOnConsume,
)


@pytest.fixture
def pickup(rig):
    # Install at the pre-connection boundary. The fixture supplies a ready
    # session and status through fake serial in place of the physical HELLO.
    board = rig.b
    board.ser, board._transport_ready = None, False
    rig.revoked = False
    board.restrict_to_pickup(lambda: rig.revoked)
    board.ser, board._transport_ready = rig.s, True
    return rig


def home(t):
    t.b.pickup_click("enable", t.b.enable_motors)
    t.drain()
    t.b.pickup_click("home", t.b.home_motors)
    t.drain()


def split_status(t, request):
    """Feed the two Comm.cpp chunks through the existing memory-only UART."""
    deliver = _connect_fake_reader(t.b)
    request.addfinalizer(t.b._cancel_pending_acks)
    t.s = t.b.ser

    def status(seq, raw=None, *, print_active=0, refuel_active=0, chunks=(0, 1), session=123):
        assert raw is None
        for chunk in chunks:
            frame = _status(_outcome(session=session, seq=seq), chunk, completed=seq, receipt_field=b"",
                            position=tuple(t.pos[k] for k in "XYZ"))
            if chunk == 1:
                tags = mfr.parse_tlvs(frame[3:-2])
                tags[mfr.TAG_ACTIVE_P] = print_active.to_bytes(2, "little")
                tags[mfr.TAG_ACTIVE_R] = refuel_active.to_bytes(2, "little")
                frame = _frame(frame[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))
            assert deliver(frame) == 0

    t.status = status


def run_grabber(camera, request):
    """Use the actual grabber, trigger and shutdown with only a memory camera and GPIO."""
    del camera._trigger_low, camera.stop_camera, camera.start_camera
    camera.camera = Mock(spec=["capture_request", "stop", "close"])
    camera.camera.capture_request.side_effect = lambda: sleep(0.005)
    grabber = camera._grab_thread = Thread(target=camera._grabber, daemon=True)
    grabber.start()

    def terminate():
        camera._grab_running = False
        grabber.join(timeout=2.0)
        assert not grabber.is_alive()
    request.addfinalizer(terminate)


@pytest.fixture
def at_imager(rig, monkeypatch, request):
    return position_imager(rig, monkeypatch, request, printing=getattr(request, "param", False))


def position_imager(t, monkeypatch, request, *, printing):
    b = t.b
    b.ser, b._transport_ready = None, False
    t.revoked = False
    b.droplet_camera = _make_async_camera()
    b.droplet_camera.capture_with_retry_async = Mock(return_value=True)
    b.restrict_to_pickup(lambda: t.revoked, calibration=True, printing=printing)
    b.ser, b._transport_ready = t.s, True
    if printing:
        split_status(t, request)
        run_grabber(b.droplet_camera, request)
    monkeypatch.setattr(mfr.secrets, "randbits", lambda bits: 123)
    b.command_queue.clear_queue(reset_counter=True)
    t.last = 0
    b._send_hello()
    b.begin_log_thread = Mock(return_value=True)
    b._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION
                        | (mfr.TRANSPORT_CAP_DISPENSE_RESULT if printing else 0)})
    t.status(t.last)
    home(t)
    t.head.current_volume = 200.0
    t.assignment = dict(plan_id=t.c.model.experiment_model.get_execution_plan_snapshot().plan_id,
                        head_id=t.head.printer_head_id, slot=1, volume_ul=200.0)
    t.rows = [dict(stage="homed", guard=b.pickup_evidence())]
    for stage in ("prepared", "pickup_requested"):
        t.rows.append(dict(stage=stage, guard=b.pickup_evidence(), **t.assignment))
    b.pickup_click("load", t.click)
    t.drain()
    t.rows.append(dict(stage="held", guard=b.pickup_evidence(), **t.assignment))
    b.pickup_click("camera", lambda: t.c.move_to_location("camera", manual=True))
    t.drain()
    assert t.pos == CAMERA
    b.begin_pickup_calibration()
    return t


@pytest.mark.parametrize("kind,value", [
    ("DISPENSE", 1), ("DISPENSE_PRINT", 1), ("DISPENSE_REFUEL", 1), ("SET_IMAGE_DROPLETS", 2),
    ("OPEN_GRIPPER", 0), ("ABSOLUTE_XY", 500), ("RELATIVE_X", 50), ("HOME_XY", 0),
    ("REFUEL_VACUUM_ENTER", 1), ("SET_WIDTH_P", 50000), ("ABSOLUTE_PRESSURE_P", 20000),
])
def test_imager_rejects_unrelated_commands(at_imager, kind, value):
    b = at_imager.b
    before = len(at_imager.s.writes)
    assert b.add_command_to_queue(kind, value, 0, 0) is False
    assert kind in b.pickup_evidence()["failure"]
    assert len(at_imager.s.writes) == before


def test_early_park_forbidden(at_imager):
    with pytest.raises(ValueError, match="pickup"):
        at_imager.b.pickup_click("park", lambda: pytest.fail("parked with a head"))


def test_ready_for_imaging_only_during_calibration(at_imager):
    b, c = at_imager.b, at_imager.c
    assert c._reject_physical_action("droplet camera capture") is None
    assert c._reject_physical_action("machine qualification")
    assert b.capture_droplet_image(capture_request_id=2, capture_context={"kind": "manual"}) is False
    b.droplet_camera.capture_with_retry_async.assert_not_called()
    assert b.pickup_evidence()["failure"]


def start_capture(t, *, sweep_run=None):
    b = t.b
    for action in (b.regulate_print_pressure, b.regulate_refuel_pressure, b.enable_print_profile,
                   b.start_read_camera, lambda: b.set_imaging_droplets(1)):
        assert action()
    t.drain()
    return request_capture(b, 3, sweep_run)


def request_capture(b, request_id, sweep_run):
    camera = b.droplet_camera
    camera._buf, camera.k_sigma, camera.min_delta = [], 4.0, 25.0
    assert b.capture_droplet_image(capture_request_id=request_id, capture_context={
        "kind": "calibration_capture", "calibration_process": "PressureSweepCharacterizationProcess",
        "calibration_phase": "pressure_sweep_characterization", "set_attr": "droplet_image",
        "calibration_run_id": sweep_run})
    queued = camera.capture_with_retry_async.call_args.kwargs
    def trigger():
        camera._capture_backend.edge_line = _EdgeNoStaleThenFired()
        camera.capture_non_blocking(request_id=queued["request_id"],
                                    requested_droplet_count=queued["requested_droplet_count"],
                                    transport_epoch=queued["transport_epoch"])
    return trigger


def test_revocation_between_camera_attempts_blocks_gpio(at_imager):
    trigger = start_capture(at_imager)
    trigger()
    at_imager.revoked = True
    with pytest.raises(RuntimeError, match="session closed"):
        trigger()
    assert at_imager.b.droplet_camera._trig_line.values == [1, 0]
    assert at_imager.b.pickup_evidence()["calibration"]["droplets"] == 1


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_imager_drains_duplicate_edges_before_waiting_for_delayed_ack(at_imager, qtbot):
    t = at_imager
    start_capture(t)
    camera = t.b.droplet_camera
    edge = camera._capture_backend.edge_line = _EdgeNeverReady()
    waiting, release, finished = Event(), Event(), Event()
    events, results = [], []

    def wait(timeout):
        if timeout == 0:
            return edge.consume_count < 2  # Two stale notifications before the new pulse.
        waiting.set()
        return release.wait(timeout)

    edge.event_wait = wait
    camera.imaging_ejection_event.connect(events.append)
    camera.capture_completed_signal.connect(lambda payload: results.append(payload) or finished.set())
    assert mfr.DropletCamera.capture_with_retry_async(camera, **camera.capture_with_retry_async.call_args.kwargs)
    try:
        assert waiting.wait(2)
        assert edge.consume_count == 2 and camera._trig_line.values == [1, 0]
        assert [e.lifecycle for e in events] == [mfr.ImagingEjectionLifecycle.TRIGGERED]
        assert not camera._cap_active and not results
    finally:
        release.set()
    qtbot.waitUntil(lambda: camera._cap_active)
    # Supply the optical result only once the delayed edge has armed selection.
    with camera._cv:
        camera._cap_emit_rotate = False
        camera._complete_capture_locked(camera.latest_frame, {}, 88.0, "threshold")
    assert finished.wait(2)
    result, = results
    assert result["status"] == "success" and result["request_id"] == 3
    assert edge.consume_count == 3 and camera._trig_line.values.count(1) == 1
    assert [e.lifecycle for e in events] == [
        mfr.ImagingEjectionLifecycle.TRIGGERED, mfr.ImagingEjectionLifecycle.ACKNOWLEDGED]
    assert all(e.request_id == str(result["request_id"]) and e.attempt_index == 1 for e in events)
    guard = t.b.pickup_evidence()
    assert not guard["failure"] and guard["calibration"] == dict(triggers=1, droplets=1, finished=False)
    assert not t.wells and set(guard["writes"]).isdisjoint(mfr.DISPENSE_COMMAND_TYPES)
    assert_unprinted(t.c)


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("interruption", ["timeout", "imager_close"])
def test_restricted_pending_capture_cannot_recover_while_waiting_for_ack(at_imager, interruption):
    t = at_imager
    b, c = t.b, t.c
    start_capture(t)
    camera = b.droplet_camera
    queued = camera.capture_with_retry_async.call_args.kwargs
    waiting, release, finished = Event(), Event(), Event()
    events, results = [], []

    def wait(timeout):
        if timeout:
            waiting.set()
            assert release.wait(5)
        return False

    camera._capture_backend.edge_line.event_wait = wait
    camera.imaging_ejection_event.connect(events.append)
    camera.capture_completed_signal.connect(results.append)
    camera.capture_failed_signal.connect(lambda *_: finished.set())
    c.model.droplet_camera_model = SimpleNamespace(flash_session_armed=True, flash_fault_latched=False)
    b.on_flash_state_changed({"flash_session_armed": True})
    b.recover_droplet_capture = Mock(return_value=dict(ok=True, ready_for_retry=True, worker_alive_after_join=True))
    c._queue_capture_request = Mock(wraps=c._queue_capture_request)
    c.pending_capture_active = True
    c.pending_capture_request_id = queued["request_id"]
    c.pending_capture_context = queued["capture_context"]
    callback = c.pending_capture_callback = Mock()
    assert mfr.DropletCamera.capture_with_retry_async(camera, **queued)
    try:
        assert waiting.wait(2) and camera._trig_line.values == [1, 0]
        assert not b.pickup_evidence()["failure"]
        if interruption == "timeout":
            c._on_pending_capture_timeout()
        else:
            c.cancel_pending_droplet_capture("imager_close", recover=True)
        assert camera._capture_worker_active.is_set()
        assert not c._pending_capture_active()
        first = b.pickup_evidence()
    finally:
        release.set()
        assert finished.wait(2)
    b.recover_droplet_capture.assert_not_called()
    c._queue_capture_request.assert_not_called()
    camera.capture_with_retry_async.assert_called_once()
    assert first["failure"] and not first.get("recovery")
    result, = results
    assert result["reason"] == "edge_timeout"
    c._on_capture_completed_payload(result)
    assert not c._pending_capture_active()
    callback.assert_called_once_with(None)
    assert callback._capture_result_status == "cancelled"
    assert [event.lifecycle for event in events] == [
        mfr.ImagingEjectionLifecycle.TRIGGERED, mfr.ImagingEjectionLifecycle.UNCERTAIN]
    assert camera._trig_line.values == [1, 0]
    assert b.pickup_evidence() == first and not b.pickup_cleanup_ready()
    assert_unprinted(c)


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_restricted_capture_timeout_and_close_ignore_empty_request(at_imager):
    b, c = at_imager.b, at_imager.c
    b.recover_droplet_capture = Mock()
    c._on_pending_capture_timeout()
    assert not c.cancel_pending_droplet_capture("imager_close", recover=True)["cancelled"]
    b.recover_droplet_capture.assert_not_called()
    assert b.pickup_calibrating and not b.pickup_evidence()["failure"]


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_serial_loss_cancels_pending_imager_commands_and_blocks_trigger(at_imager):
    t = at_imager
    b = t.b
    trigger = start_capture(t)
    assert b.set_imaging_droplets(1) and b.command_queue.queue
    before = len(t.s.writes)
    b._on_serial_reader_stopped(b.reader._reader_stop_info("exception", OSError("lost link")))
    assert b.ser is None and not b._transport_ready
    assert not b.command_queue.queue and not b._pending_acks
    with pytest.raises(RuntimeError, match="unapproved imager trigger"):
        trigger()
    b.pump_send_queue()
    guard = b.pickup_evidence()
    assert guard["failure"] and not guard.get("recovery") and not b.pickup_cleanup_ready()
    assert not b.droplet_camera._trig_line.values and not guard["calibration"]["triggers"]
    assert guard["settled"] == ["load"] and t.r.gripper_printer_head is t.head
    assert len(t.s.writes) == before and not t.wells
    assert_unprinted(t.c)


def missing_edge(t, edge=None, *, hold_worker=None):
    start_capture(t)
    camera = t.b.droplet_camera
    events = []
    camera.imaging_ejection_event.connect(events.append)
    camera._capture_backend.edge_line = edge or _EdgeNeverReady()
    finished, results = Event(), []
    camera.capture_completed_signal.connect(results.append)
    camera.capture_failed_signal.connect(lambda *_: finished.set())
    if hold_worker is not None:
        camera.capture_failed_signal.connect(lambda *_: hold_worker.wait(4.0))
    assert mfr.DropletCamera.capture_with_retry_async(
        camera, **camera.capture_with_retry_async.call_args.kwargs)
    assert finished.wait(2)
    assert camera._trig_line.values == [1, 0]
    result, = results
    assert result["status"] == "failed"
    assert not camera._capture_worker_active.is_set()
    assert [event.lifecycle for event in events] == [
        mfr.ImagingEjectionLifecycle.TRIGGERED, mfr.ImagingEjectionLifecycle.UNCERTAIN]
    return result


def stop_sweep(t):
    t.c.model.calibration_manager = Mock()
    t.c.stop_calibration()
    t.c.model.calibration_manager.interrupt_machine_workflow.assert_called_once_with("calibration_stop")


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_imager_uncertain_high_write_is_fenced(at_imager):
    from tools.hil_pilot_contract import check_pickup

    t = at_imager
    trigger = start_capture(t)
    b = t.b
    camera = b.droplet_camera
    backend = camera._capture_backend
    high = backend.trigger_high

    def uncertain_high():
        high()
        raise OSError("unknown GPIO write outcome")

    backend.trigger_high = uncertain_high
    done, results, events = Event(), [], []
    camera.imaging_ejection_event.connect(events.append)
    camera.capture_completed_signal.connect(results.append)
    camera.capture_failed_signal.connect(lambda *_: done.set())
    assert mfr.DropletCamera.capture_with_retry_async(camera, **camera.capture_with_retry_async.call_args.kwargs)
    assert done.wait(2)
    result, = results
    assert result["status"] == "failed" and not camera._capture_worker_active.is_set()
    guard = b.pickup_evidence()
    assert backend.trigger_line.values == [1, 0]
    assert events[-1].lifecycle == mfr.ImagingEjectionLifecycle.UNCERTAIN
    assert not any(event.lifecycle == mfr.ImagingEjectionLifecycle.ACKNOWLEDGED for event in events)
    assert guard["failure"] and not guard.get("recovery")
    # The closed-session inspection path first verifies this exact prefix.
    # A GPIO exception must never look like a legacy timeout without a recovery flag.
    steps = t.rows + [dict(stage="failed", guard=guard, reason=guard["failure"])]
    with pytest.raises(ValueError, match="Unrecognized Water96 recovery boundary"):
        check_pickup(steps, calibration=True, printing=True, complete=False)
    assert not b.capture_droplet_image(capture_request_id=4, capture_context=result["capture_context"])
    with pytest.raises(RuntimeError):
        trigger()
    assert backend.trigger_line.values == [1, 0]
    assert b.pickup_evidence()["failure"] == guard["failure"] and not b.pickup_cleanup_ready()


@pytest.fixture
def completed_sweep(rack_app, qtbot, tmp_path, machine, fake_serial_main, request, monkeypatch):
    from test_array_positioning import launch_for_stock
    from test_import_apply_transaction import import_water96
    from test_rack_transfers import Trial
    from tools.qualification.hil.pass_capture import attach_capture

    stock = import_water96(rack_app, qtbot, tmp_path)
    c = launch_for_stock(rack_app[0].model, machine, stock)
    c.machine_data_paths.metadata_root = tmp_path
    request.addfinalizer(machine._gripper_idle_timer.stop)
    t = position_imager(Trial(c, fake_serial_main), monkeypatch, request, printing=True)
    t.stock = stock
    t.em = c.model.experiment_model
    t.em.lock_execution_plan("calibration_started")
    t.capture = attach_capture(c, tmp_path / "pass.jsonl")
    request.addfinalizer(t.capture.close)
    # Simulate the optical results and manager observations. Each pressure
    # reaches the real trigger guard and completes before the next request.
    camera = t.b.droplet_camera
    run = "current-sweep"
    t.proof = dict(run_id=run, invalid=[dict(pressure_psi=p, invalid_reason="insufficient samples")
                                        for p in (0.5, 0.6)])
    t.summary = [dict(row, run_id=run, phase="sweep", valid=False, printing_mode="droplet")
                 for row in reversed(t.proof["invalid"])]
    manager = c.model.calibration_manager = SimpleNamespace(
        _run_id=run, get_characterization_summary_rows=lambda: t.summary,
        activeCalibration=SimpleNamespace(phase_name="pressure_sweep_characterization"),
        is_idle=lambda: True, has_open_droplet_calibration_sequence=lambda: False,
        get_droplet_calibration_sequence_state=lambda: dict(
            status="idle", status_message="Droplet calibration sequence completed."))
    for index, row in enumerate(t.summary):
        manager.activeCalibration.cur_pressure = row["pressure_psi"]
        trigger = start_capture(t, sweep_run=run) if index == 0 else request_capture(t.b, 4, run)
        worker = Thread(target=trigger)
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive() and camera._cap_active
        camera._cap_emit_rotate = False
        with camera._cv:
            camera._complete_capture_locked(camera.latest_frame, {}, 88.0, "threshold")
    manager._run_id = manager.activeCalibration = None
    t.status(t.last, print_active=1, refuel_active=1)
    return t


def before_array(t):
    from test_execution_two_stock_workflow import _apply
    from tools.qualification.hil.water96_calibration import verify_saved

    b = t.b
    b.pickup_click("apply", lambda: _apply(t.em, t.stock, 9.0, phase="sweep", pw_us=1300, pressure_psi=0.6))
    t.c.stop_droplet_camera()
    assert b.stop_read_camera() and b.disable_print_profile()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    b.end_pickup_calibration()
    # The frame is synthetic. Verify the actual plan on disk and UART guard
    # at the same boundary the driver must record before re-regulation.
    measured = verify_saved(t.em.experiment_dir_path, t.assignment["plan_id"], t.assignment["head_id"],
                            t.assignment["volume_ul"], require_sweep=True)
    t.rows.append(dict(stage="calibrated", guard=b.pickup_evidence(), **t.assignment, **measured,
                       simulated=False, image_sha256="b" * 64))
    b.begin_pickup_array(t.em.get_execution_plan_snapshot())
    assert b.regulate_print_pressure() and b.regulate_refuel_pressure()
    t.drain()
    t.status(t.last, print_active=1, refuel_active=1)
    t.mm.print_pulse_width = 1301
    assert t.c.get_print_array_imaging_calibration_preflight()["code"] == "pulse_width_mismatch"


@pytest.mark.sil_lifecycle
def test_missing_sweep_proof_keeps_hold(completed_sweep):
    t = completed_sweep
    with pytest.raises(RuntimeError, match="sweep"):
        t.b.fail_pickup_sweep(t.c)
    assert not t.b.pickup_evidence().get("recovery")


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("case", ["stale", "mixed", "synthetic", "unfinished", "mismatch", "incomplete",
                                  "order", "duplicate", "absent", "pressure"])
def test_rejection_requires_all_actual_sweep_results(completed_sweep, case):
    t = completed_sweep
    invalid = t.proof["invalid"]
    if case == "stale":
        # Even a complete matching historical result lacks current triggers.
        t.proof["run_id"] = "earlier-run"
        for row in t.summary:
            row["run_id"] = "earlier-run"
    elif case == "mixed":
        t.summary[0]["valid"] = True
    elif case == "synthetic":
        t.summary[0]["synthetic"] = True
    elif case == "unfinished":
        t.summary[0]["row_state"] = "in_progress"
    elif case == "mismatch":
        invalid[0]["invalid_reason"] = "different reason"
    elif case == "incomplete":
        invalid.pop()
        t.summary.pop(0)
    elif case == "order":
        invalid.reverse()
    elif case == "duplicate":
        invalid[1] = invalid[0]
    elif case == "absent":
        t.summary.clear()
    elif case == "pressure":
        invalid[0]["pressure_psi"] = t.summary[1]["pressure_psi"] = float("nan")
    before = len(t.s.writes)
    with pytest.raises(RuntimeError, match="sweep"):
        t.b.fail_pickup_sweep(t.c, t.proof)
    fault = t.b.pickup_evidence()
    assert fault["failure"] and "recovery" not in fault and "sweep_rejection" not in fault
    assert t.r.gripper_printer_head is t.head and len(t.s.writes) == before


def refuse_start(t):
    t.mm.print_pulse_width = 1300
    t.mm.current_print_pressure = t.mm.target_print_pressure = 0.6
    assert t.c.get_print_array_imaging_calibration_preflight()["ok"]
    # A status received between dock confirmation and the controller's final
    # check has not yet been delivered to the Qt thread.
    assert t.c._array_recovery_boundary()
    status = _terminal(seq=t.last, completed=t.last)
    t.b.reader.stamp_frame(status, "status")
    t.b.pickup_click("start", lambda: t.c.print_array(evap_plate_dock_confirmed=True))
    assert t.c.array_start_pending() and not t.b.pickup_start_rejected()
    # Only an unresolved delay consumes the Start as a refusal. The real reader
    # and watchdog remain on their own clock for the fresh cleanup evidence.
    expired = t.c._monotonic_fn() + t.b._mcu_response_timeout_ms / 1000
    with patch.object(t.c, "_monotonic_fn", return_value=expired):
        t.c.advance_pending_array_start()
    assert not t.c.array_start_pending() and t.b.pickup_start_rejected()
    assert "timeout" in t.b.pickup_evidence()["start_refusal"]["blocker"]
    assert "processing printer updates" in t.b.pickup_evidence()["start_refusal"]["blocker"]
    assert not t.b.pickup_start_settled()
    t.b.update_status(status)
    t.status(t.last, print_active=1, refuel_active=1)
    # The generic split-status fixture zero-fills the pressure and width fields.
    t.mm.print_pulse_width = 1300
    t.mm.current_print_pressure = t.mm.target_print_pressure = 0.6
    assert t.c.get_print_array_imaging_calibration_preflight()["ok"]


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("reason", ["invalid_measurement", "pressure_mismatch", "pulse_width_mismatch",
                                    "start_refused"])
def test_preprint_failure_only_allows_shutdown_then_unload_and_park(completed_sweep, reason):
    from tools.hil_pilot_contract import check_pickup

    t = completed_sweep
    b = t.b
    preflight = reason != "invalid_measurement"
    attempted = reason == "start_refused"
    if preflight:
        before_array(t)
        if attempted:
            refuse_start(t)
        if reason == "pressure_mismatch":
            t.mm.print_pulse_width = 1300
            t.mm.current_print_pressure = 0.8
    before = len(t.s.writes)
    plan = t.em.get_execution_plan_snapshot()
    authority = t.em.get_authoritative_execution_bundle()
    if attempted:
        assert b.fail_pickup_start(t.c) == reason
    elif preflight:
        assert b.fail_pickup_preflight(t.c) == reason
    else:
        assert b.fail_pickup_sweep(t.c, t.proof) == reason
    fault = b.pickup_evidence()
    if preflight:
        assert "sweep_rejection" not in fault
    else:
        assert fault["sweep_rejection"] == t.proof
        t.proof["invalid"].clear()
        b.pickup_evidence()["sweep_rejection"]["invalid"].clear()
        assert b.pickup_evidence()["sweep_rejection"] == fault["sweep_rejection"]
        assert len(fault["sweep_rejection"]["invalid"]) == 2
    assert fault["recovery"] == "available" and fault["start_attempted"] is attempted
    if attempted:
        assert fault["start_refusal"]["command_number"] == t.last
    assert fault["apply_attempted"] is preflight and fault["camera_stopped"] is preflight
    t.rows.append(dict(stage="failed", guard=fault, reason=fault["failure"], reason_code=reason))
    assert not b.pickup_cleanup_ready()
    t.status(t.last, print_active=1, refuel_active=1)
    b.begin_pickup_cleanup()
    if not preflight:
        t.c.stop_droplet_camera()
        assert b.stop_read_camera() and b.disable_print_profile()
        t.drain()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    b.end_pickup_cleanup()
    expected = [] if preflight else ["STOP_READ_CAMERA", "DISABLE_PRINT_PROFILE"]
    expected += ["DEREGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_R"]
    assert [mfr.CMD_NAME_BY_CODE[f[2]].upper() for f in t.s.writes[before:]] == expected
    for stage in ("cleanup_verified", "return_requested"):
        t.rows.append(dict(stage=stage, guard=b.pickup_evidence(), **t.assignment))
    b.pickup_recovery_click("unload", t.click)
    t.drain()
    t.rows.append(dict(stage="returned", guard=b.pickup_evidence(), **t.assignment))
    t.c.model.location_model.get_location_dict.side_effect = lambda name: PARK if name == "home" else None
    b.pickup_recovery_click("park", lambda: t.c.move_to_location("home", manual=True))
    t.drain()
    final = b.pickup_evidence()
    assert final["failure"] == fault["failure"] and final["recovery"] == "done"
    assert t.r.slots[0].printer_head is t.head and t.pos == PARK
    assert t.em.get_execution_plan_snapshot() is plan
    assert t.em.get_authoritative_execution_bundle() is authority
    assert not set(final["writes"]).intersection(mfr.DISPENSE_COMMAND_TYPES)
    assert final["calibration"] == fault["calibration"]
    assert final.get("sweep_rejection") == fault.get("sweep_rejection")
    t.rows.append(dict(stage="parked", guard=final, target_xyz=PARK, reported_xyz=t.pos, **t.assignment))
    for count in range(1, len(t.rows) + 1):
        check_pickup(t.rows[:count], calibration=True, printing=True, complete=False)
    if attempted:
        from copy import deepcopy

        for change in ("missing", "changed", "start", "dispatch"):
            changed = deepcopy(t.rows)
            guard = changed[-2]["guard"]
            if change == "missing":
                del guard["start_refusal"]
            elif change == "changed":
                guard["start_refusal"]["command_number"] += 1
            elif change == "start":
                guard["start_attempted"] = False
            else:
                guard["writes"]["DISPENSE"] = 1
            with pytest.raises(ValueError):
                check_pickup(changed, calibration=True, printing=True, complete=False)
    with pytest.raises(ValueError, match="reordered pickup"):
        check_pickup(t.rows, calibration=True, printing=True)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", ["no_witness", "late", "new_command", "lost_trust", "dispatch", "wrong_plan",
                                  "pass_started", "stale",
                                  "changed_position", "new_start", "blocked", "changed_settings"])
def test_start_refusal_requires_unchanged_proof_before_cleanup(completed_sweep, fault):
    t = completed_sweep
    b = t.b
    before_array(t)
    before = len(t.s.writes)
    if fault in ("no_witness", "late"):
        b.pickup_click("start", lambda: None)
        if fault == "late":
            assert not b.pickup_start_refused(t.c, "Pending reader update")
    else:
        refuse_start(t)
        if fault == "new_command":
            b.command_queue.command_number += 1
        elif fault == "pass_started":
            t.capture.record("initial")
        elif fault == "stale":
            b._idle_dispense_at_ns = b._pickup_guard.refused_at_ns
        elif fault == "lost_trust":
            t.mm._advance_motion_trust_epoch()
        elif fault == "dispatch":
            b._pickup_guard.array.issued.add("A1")
        elif fault == "wrong_plan":
            b._pickup_guard.array.plan = object()
        elif fault == "changed_position":
            t.mm.get_current_position_dict_capital = lambda: dict(X=10, Y=10, Z=10)
        elif fault == "new_start":
            with pytest.raises(ValueError):
                b.pickup_click("start", lambda: pytest.fail("Unexpected second click"))
        elif fault == "blocked":
            b._tx_paused = True
        elif fault == "changed_settings":
            t.mm.print_pulse_width = 1301
    with pytest.raises(RuntimeError):
        b.fail_pickup_start(t.c)
    assert b.pickup_evidence()["failure"] and not b.pickup_evidence().get("recovery")
    assert t.r.gripper_printer_head is t.head and len(t.s.writes) == before


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", ["missing", "close"])
def test_unverified_camera_after_apply_stops_before_array_regulation(completed_sweep, monkeypatch, fault):
    t = completed_sweep
    if fault == "missing":
        monkeypatch.setattr(t.c, "stop_droplet_camera", lambda: None)
    else:
        t.b.droplet_camera.camera.close.side_effect = OSError("camera close failed")
    with pytest.raises(RuntimeError, match="camera shutdown"):
        before_array(t)
    guard = t.b.pickup_evidence()
    assert not guard["calibration"]["finished"] and not guard.get("recovery")
    for port in "PR":
        assert guard["writes"]["REGULATE_PRESSURE_" + port] == guard["writes"]["DEREGULATE_PRESSURE_" + port] == 1
    assert not t.b.regulate_print_pressure() and t.r.gripper_printer_head is t.head
    with pytest.raises(RuntimeError):
        t.b.fail_pickup_preflight(t.c)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", ["apply", "capture", "queued", "trust", "sequence", "pause",
                                  "start", "unexpected", "missing", "pending", "direct"])
def test_uncertain_preprint_state_forbids_cleanup(completed_sweep, fault):
    t = completed_sweep
    b = t.b
    reject = lambda: b.fail_pickup_sweep(t.c, t.proof)
    if fault == "apply":
        b.pickup_click("apply", lambda: None)
    elif fault == "capture":
        t.c.pending_capture_active = True
    elif fault == "queued":
        b._tx_paused = True
        assert b.set_imaging_droplets(0)
    elif fault == "trust":
        t.mm._advance_motion_trust_epoch()
    elif fault == "sequence":
        t.c.model.calibration_manager.is_idle = lambda: False
    elif fault == "pause":
        t.mm.paused = True
    else:
        reject = lambda: b.fail_pickup_preflight(t.c)
        before_array(t)
        if fault == "start":
            b.pickup_click("start", lambda: None)
        elif fault == "unexpected":
            t.mm.print_pulse_width = 1300
            t.mm.current_print_pressure = t.mm.target_print_pressure = 0.6
            assert t.c.get_print_array_imaging_calibration_preflight()["ok"]
        elif fault == "missing":
            t.c.get_print_array_imaging_calibration_preflight = lambda: dict(ok=False, code="missing_record")
        elif fault == "pending":
            b._pending_dispense = mfr.Command(t.last + 1, "DISPENSE", 10, 50, b._regulator_session)
        elif fault == "direct":
            assert t.c.print_array(evap_plate_dock_confirmed=True) is False
    before = len(t.s.writes)
    with pytest.raises(RuntimeError):
        reject()
    assert b.pickup_evidence()["failure"] and not b.pickup_evidence().get("recovery")
    assert b.add_command_to_queue("SET_WIDTH_P", 1300, 0, 0) is False
    assert t.r.gripper_printer_head is t.head and len(t.s.writes) == before


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("preflight", [False, True])
def test_second_fault_revokes_preprint_recovery_and_preserves_origin(completed_sweep, preflight):
    t = completed_sweep
    b = t.b
    if preflight:
        before_array(t)
        b.fail_pickup_preflight(t.c)
    else:
        b.fail_pickup_sweep(t.c, t.proof)
    fault = b.pickup_evidence()
    before = len(t.s.writes)
    t.status(t.last, print_active=1, refuel_active=1)
    b.begin_pickup_cleanup()
    # No repeat profile shutdown on preflight, no new calibration on sweep.
    assert (b.stop_read_camera() if preflight else b.set_imaging_droplets(0)) is False
    assert not b.pickup_cleanup_ready()
    with pytest.raises(RuntimeError):
        if preflight:
            b.fail_pickup_preflight(t.c)
        else:
            b.fail_pickup_sweep(t.c, t.proof)
    with pytest.raises(ValueError):
        b.pickup_recovery_click("unload", t.click)
    final = b.pickup_evidence()
    assert not final.get("recovery") and final["failure"] == fault["failure"]
    assert final["start_attempted"] is False and final["apply_attempted"] is preflight
    assert t.r.gripper_printer_head is t.head and len(t.s.writes) == before


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_missing_edge_protective_cleanup_unload_park(at_imager):
    from tools.hil_pilot_contract import check_pickup

    t = at_imager
    b = t.b
    result = missing_edge(t)
    assert result["reason"] == "edge_timeout"
    edge = b.droplet_camera._capture_backend.edge_line
    assert edge.wait_calls == [0, 1.0]
    edge.event_wait = Mock(return_value=True)  # A late edge is now pending.
    first = b.pickup_evidence()
    assert "unacknowledged imager trigger" in first["failure"]
    assert first["camera_stopped"] is False
    t.rows.append(dict(stage="failed", guard=first, reason=first["failure"]))
    assert first["recovery"] == "available" and not b.pickup_calibrating
    # Feed the real worker payload to the original capture callback path.
    t.c.pending_capture_active = True
    t.c.pending_capture_request_id = result["request_id"]
    callback = t.c.pending_capture_callback = Mock()
    b.recover_droplet_capture = Mock()
    t.c._on_capture_completed_payload(result)
    # A late success for the cancelled worker must not restore its request.
    t.c._on_capture_completed_payload(dict(result, status="success", frame=b.droplet_camera.latest_frame))
    assert not t.c._pending_capture_active()
    callback.assert_called_once_with(None)
    assert callback._capture_result_status == "cancelled"
    b.recover_droplet_capture.assert_not_called()
    assert b.pickup_evidence()["recovery"] == "available"
    assert not b.pickup_cleanup_ready()
    t.status(t.last, print_active=1, refuel_active=1)
    assert b.pickup_cleanup_ready()
    b.begin_pickup_cleanup()
    before = len(t.s.writes)
    stop_sweep(t)
    camera = b.droplet_camera
    device, grabber = camera.camera, camera._grab_thread
    t.c.stop_droplet_camera()
    device.stop.assert_called_once_with()
    device.close.assert_called_once_with()
    assert not grabber.is_alive() and b.pickup_evidence()["camera_stopped"] is True
    assert b.stop_read_camera() and b.disable_print_profile()
    t.drain()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    assert [mfr.CMD_NAME_BY_CODE[f[2]].upper() for f in t.s.writes[before:]] == [
        "STOP_READ_CAMERA", "DISABLE_PRINT_PROFILE", "DEREGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_R"]
    t.status(t.last, chunks=(1,), refuel_active=1)
    assert not b.pickup_cleanup_ready()
    t.status(t.last, chunks=(0,))
    assert not b.pickup_cleanup_ready()
    t.status(t.last, chunks=(1,), session=124)
    assert not b.pickup_cleanup_ready()
    t.status(t.last, chunks=(1,))
    assert b.pickup_cleanup_ready()
    b.end_pickup_cleanup()
    assert b.pickup_evidence()["recovery"] == "unload"
    for stage in ("cleanup_verified", "return_requested"):
        t.rows.append(dict(stage=stage, guard=b.pickup_evidence(), **t.assignment))
    b._gripper_ack_required = True
    b.pickup_recovery_click("unload", t.click)
    transfer = b._rack_transfer
    while not transfer.prompt:
        t.step()
    assert transfer.prompt.command_type == "OPEN_GRIPPER" and b._tx_paused
    transfer.confirm(transfer.prompt, True)
    t.drain()
    assert t.r.gripper_printer_head is None and t.r.slots[0].printer_head is t.head
    assert b.pickup_evidence()["recovery"] == "park"
    t.rows.append(dict(stage="returned", guard=b.pickup_evidence(), **t.assignment))
    t.status(t.last, print_active=0, refuel_active=0)
    t.c.model.location_model.get_location_dict.side_effect = lambda name: PARK if name == "home" else None
    b.pickup_recovery_click("park", lambda: t.c.move_to_location("home", manual=True))
    t.drain()
    assert t.pos == PARK
    final = b.pickup_evidence()
    t.rows.append(dict(stage="parked", guard=final, target_xyz=PARK, reported_xyz=t.pos, **t.assignment))
    check_pickup(t.rows, calibration=True, printing=True, complete=False)
    with pytest.raises(ValueError):
        check_pickup(t.rows, calibration=True, printing=True)
    assert final["recovery"] == "done" and final["failure"] == first["failure"]
    assert final["camera_stopped"] is True
    assert final["calibration"] == first["calibration"] == dict(finished=False, droplets=1, triggers=1)
    edge.event_wait.assert_not_called()
    assert not edge.consume_count
    assert final["settled"] == ["load", "unload"]
    assert set(final["writes"]).isdisjoint(mfr.DISPENSE_COMMAND_TYPES)
    assert all(final["writes"][k] == 1 for k in mfr.FULL_HOME_STEPS)
    assert b.droplet_camera._trig_line.values == [1, 0, 0]
    b._start_ack_wait = mfr.Machine._start_ack_wait.__get__(b)
    b.disconnect_board()
    for code in (mfr.BYE_ACK, mfr.BYE_DONE):
        b._on_any_ack(dict(ack_cmd=code, seq32=b._goodbye_seq32))
    assert b.ser is None and b.pickup_evidence()["recovery"] == "done"


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("fault", ["print_active", "refuel_active", "write failure"])
def test_failed_pressure_shutdown_preserves_trigger_failure_and_blocks_return(at_imager, fault):
    t = at_imager
    b = t.b
    missing_edge(t)
    primary = b.pickup_evidence()["failure"]
    t.status(t.last, print_active=1, refuel_active=1)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    t.c.stop_droplet_camera()
    assert b.stop_read_camera() and b.disable_print_profile()
    status = t.status
    active = dict(print_active=1, refuel_active=1)
    t.status = lambda seq, raw=None: status(seq, raw, **active)
    t.drain()
    assert b.deregulate_print_pressure()
    active["print_active"] = int(fault == "print_active")
    t.drain()
    if fault == "write failure":
        t.s.write = Mock(side_effect=OSError("failed refuel shutdown"))
        b.deregulate_refuel_pressure()
        b.pump_send_queue()
    else:
        assert b.deregulate_refuel_pressure()
        active["refuel_active"] = int(fault == "refuel_active")
        t.drain()
    assert not b.pickup_cleanup_ready()
    before = len(t.s.writes)
    with pytest.raises(RuntimeError, match="unacknowledged imager trigger"):
        b.end_pickup_cleanup()
    with pytest.raises(ValueError, match="authorized"):
        b.pickup_recovery_click("unload", t.click)
    guard = b.pickup_evidence()
    assert guard["failure"] == primary and not guard.get("recovery")
    assert guard["settled"] == ["load"] and t.r.gripper_printer_head is t.head
    assert not t.wells and set(guard["writes"]).isdisjoint(mfr.DISPENSE_COMMAND_TYPES)
    assert len(t.s.writes) == before and b.droplet_camera._trig_line.values.count(1) == 1
    if fault == "write failure":
        t.s.write.assert_called_once()
        assert mfr.CMD_NAME_BY_CODE[t.s.write.call_args.args[0][2]].upper() == "DEREGULATE_PRESSURE_R"
    assert_unprinted(t.c)


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("fault", ["missing", "stop", "close", "low", "grabber", "worker"])
def test_unverified_camera_shutdown_allows_deregulation_but_blocks_unload(at_imager, fault):
    t = at_imager
    b = t.b
    release = Event()
    missing_edge(t, hold_worker=release if fault == "worker" else None)
    t.status(t.last)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    camera = b.droplet_camera
    device = camera.camera
    if fault in ("stop", "close"):
        getattr(device, fault).side_effect = OSError("failed")
    elif fault == "low":
        camera._capture_backend.trigger_low = Mock(side_effect=OSError("low failed"))
    elif fault == "grabber":
        blocked = Event()
        def blocked_request():
            blocked.set()
            release.wait(4.0)
        device.capture_request.side_effect = blocked_request
        assert blocked.wait(1.0)
    try:
        if fault == "low":
            with pytest.raises(OSError, match="low failed"):
                t.c.stop_droplet_camera()
        elif fault != "missing":
            t.c.stop_droplet_camera()
    finally:
        release.set()
    if fault != "missing":
        device.stop.assert_called_once_with()
        device.close.assert_called_once_with()
    assert b.stop_read_camera() and b.disable_print_profile()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    assert b.pickup_cleanup_ready()
    shutdown = b.pickup_evidence()
    with pytest.raises(RuntimeError, match="unacknowledged imager trigger"):
        b.end_pickup_cleanup()
    assert shutdown["camera_stopped"] is False
    with pytest.raises(ValueError, match="authorized"):
        b.pickup_recovery_click("unload", t.click)
    assert t.r.gripper_printer_head is t.head
    assert b.pickup_evidence()["settled"] == ["load"]


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("change", ["retirement", "age", "reader"])
def test_cleanup_requires_matching_fresh_split_status(at_imager, change, monkeypatch):
    t = at_imager
    b = t.b
    missing_edge(t)
    t.status(t.last)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    t.c.stop_droplet_camera()
    assert b.stop_read_camera() and b.disable_print_profile()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    assert b.pickup_cleanup_ready()
    if change == "reader":
        b.reader = mfr.SerialReader(b.ser)
        assert not b.pickup_cleanup_ready() and not b.pickup_evidence().get("recovery")
        return
    if change == "retirement":
        t.status(t.last - 1, chunks=(1,))
    else:
        later = mfr.time.monotonic_ns() + b._mcu_response_timeout_ms * 1_000_000 + 1
        monkeypatch.setattr(mfr.time, "monotonic_ns", lambda: later)
    t.status(t.last, chunks=(0,))
    assert b.rack_idle() and not b.pickup_cleanup_ready()
    t.status(t.last, chunks=(1,))
    assert b.pickup_cleanup_ready()


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("fault", ["low", "backend", "generation"])
def test_gpio_fault_or_superseded_edge_wait_cannot_recover(at_imager, fault):
    t = at_imager
    start_capture(t)
    camera = t.b.droplet_camera
    backend = camera._capture_backend
    backend.edge_line = _EdgeNeverReady()
    if fault == "low":
        backend.trigger_low = Mock(side_effect=OSError("low failed"))
    else:
        record = camera._set_capture_failure_result
        def supersede(*args, **kwargs):
            record(*args, **kwargs)
            if fault == "generation":
                camera._capture_generation += 1
            else:
                camera._capture_backend = None
        camera._set_capture_failure_result = supersede
    kwargs = dict(camera.capture_with_retry_async.call_args.kwargs)
    kwargs.pop("capture_context")
    with pytest.raises((OSError, RuntimeError), match="low failed|edge_timeout"):
        camera.capture_with_retry_sync(**kwargs, generation=camera._capture_generation)
    assert backend.trigger_line.values.count(1) == 1
    assert "unacknowledged" in t.b.pickup_evidence()["failure"]
    assert not t.b.pickup_evidence().get("recovery")


@pytest.mark.parametrize("at_imager,edge", [(False, _EdgeNeverReady), (True, _EdgeRaisesOnConsume)],
                         indirect=["at_imager"])
def test_cleanup_requires_attended_array_and_actual_edge_timeout(at_imager, edge):
    t = at_imager
    missing_edge(t, edge())
    assert "unacknowledged imager trigger" in t.b.pickup_evidence()["failure"]
    assert not t.b.pickup_evidence().get("recovery")
    t.status(t.last)
    with pytest.raises(RuntimeError, match="unacknowledged imager trigger"):
        t.b.begin_pickup_cleanup()


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("action", [
    "early shutdown", "trigger", "capture", "array", "early unload", "retry stop", "incomplete",
    "SET_IMAGE_DROPLETS", "SET_WIDTH_P", "DISPENSE", "HOME_XY", "REGULATE_PRESSURE_P", "ABSOLUTE_Z",
])
def test_cleanup_never_restarts_calibration_or_proceeds_after_refusal(at_imager, action):
    t = at_imager
    b = t.b
    result = missing_edge(t)
    t.status(t.last)
    b.begin_pickup_cleanup()
    before = len(t.s.writes)
    if action != "early shutdown":
        stop_sweep(t)
    if action == "early shutdown":
        assert b.stop_read_camera() is False
    elif action == "trigger":
        with pytest.raises(RuntimeError, match="unacknowledged"):
            b._pickup_trigger(result["request_id"], 1, b._transport_epoch)
    elif action == "capture":
        assert not b.capture_droplet_image(capture_request_id=4, capture_context=result["capture_context"])
    elif action == "array":
        with pytest.raises(RuntimeError, match="unacknowledged"):
            b.begin_pickup_array(None)
    elif action == "early unload":
        with pytest.raises(ValueError, match="authorized"):
            b.pickup_recovery_click("unload", t.click)
    elif action == "retry stop":
        t.c.stop_calibration()
    elif action == "incomplete":
        t.status(t.last, print_active=0, refuel_active=0)
        with pytest.raises(RuntimeError, match="unacknowledged"):
            b.end_pickup_cleanup()
    else:
        assert b.add_command_to_queue(action, 1, 0, 0) is False
    assert not b.pickup_evidence().get("recovery")
    assert b.stop_read_camera() is False
    assert b.droplet_camera._trig_line.values == [1, 0]
    assert len(t.s.writes) == before


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("fault", ["revoked", "epoch", "flash", "session", "regulator", "wire retry"])
def test_cleanup_fences_queued_suffix_after_second_fault(at_imager, fault):
    t = at_imager
    b = t.b
    missing_edge(t)
    t.status(t.last)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    assert b.stop_read_camera()
    previous = t.s.writes[-1]
    b._tx_paused = True
    assert b.disable_print_profile()
    before = len(t.s.writes)
    if fault == "revoked":
        t.revoked = True
    elif fault == "epoch":
        t.mm._advance_motion_trust_epoch()
    elif fault == "flash":
        b.on_flash_state_changed({"flash_fault_latched": True})
    elif fault == "session":
        b._regulator_session += 1
    elif fault == "regulator":
        b.regulator_motion_fault = {"reason": "test"}
    else:
        with pytest.raises(ValueError, match="unacknowledged"):
            b._write_frame(previous)
    b._tx_paused = False
    b.pump_send_queue()
    assert not b.pickup_cleanup_ready()
    assert not b.pickup_evidence().get("recovery")
    assert "unacknowledged" in b.pickup_evidence()["failure"]
    assert len(t.s.writes) == before


@pytest.mark.parametrize("at_imager", [True], indirect=True)
@pytest.mark.parametrize("attempt", ["ordinary", "park", "expired status", "re-regulated",
                                     "revoked at gripper", "arbitrary move", "wrong destination"])
def test_cleanup_does_not_authorize_motion(at_imager, attempt):
    t = at_imager
    b = t.b
    missing_edge(t)
    t.status(t.last)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    t.c.stop_droplet_camera()
    assert b.stop_read_camera() and b.disable_print_profile()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    t.status(t.last, print_active=0, refuel_active=0)
    b.end_pickup_cleanup()
    before = len(t.s.writes)
    if attempt == "expired status":
        b._idle_dispense_at_ns = 0
    elif attempt == "re-regulated":
        t.status(t.last, chunks=(1,), print_active=1)
        t.status(t.last, print_active=0, refuel_active=0)
    elif attempt in ("arbitrary move", "wrong destination"):
        b.pickup_recovery_click("unload", t.click)
        t.drain()
        t.status(t.last, print_active=0, refuel_active=0)
        before = len(t.s.writes)
        move = (lambda: b.add_command_to_queue("ABSOLUTE_Z", 0, 100, 0)) if attempt == "arbitrary move" else (
            lambda: t.c.move_to_location("camera", manual=True))
        with pytest.raises(RuntimeError, match="Unconfirmed recovery action"):
            b.pickup_recovery_click("park", move)
        assert not b.pickup_evidence().get("recovery") and len(t.s.writes) == before
        return
    elif attempt == "revoked at gripper":
        b._gripper_ack_required = True
        b.pickup_recovery_click("unload", t.click)
        transfer = b._rack_transfer
        while not transfer.prompt:
            t.step()
        before = len(t.s.writes)
        t.revoked = True
        transfer.confirm(transfer.prompt, True)
        b.pump_send_queue()
        assert t.c.rack_recovery_required() and not b.pickup_evidence().get("recovery")
        assert b.pickup_evidence()["settled"] == ["load"]
        assert all(mfr.CMD_NAME_BY_CODE[f[2]].upper() in ("PAUSE", "CLEAR_QUEUE") for f in t.s.writes[before:])
        return
    with pytest.raises(ValueError):
        if attempt == "ordinary":
            b.pickup_click("unload", t.click)
        else:
            b.pickup_recovery_click("park" if attempt == "park" else "unload", t.click)
    assert not b.pickup_evidence().get("recovery")
    assert t.r.gripper_printer_head is t.head and len(t.s.writes) == before


def test_stop_during_pressure_band_cancels_remaining_imaging(at_imager, tmp_path, monkeypatch):
    from test_stream_gravimetric_capture import (
        _make_manager, _start_droplet_calibration_sequence_with_gripper_refresh,
    )

    t = at_imager
    trigger = start_capture(t)
    trigger()
    _, manager = _make_manager(tmp_path)
    t.c.model.calibration_manager = manager
    monkeypatch.setattr(manager, "start_calibration_queue", Mock())
    _start_droplet_calibration_sequence_with_gripper_refresh(manager)
    manager.calibration_queue = list(manager.DROPLET_CALIBRATION_SEQUENCE_QUEUE[-2:])
    # A band already found can complete gracefully and advance the queue.
    process = SimpleNamespace(requestGracefulStop=Mock(), stop=Mock())
    manager.activeCalibration = process
    t.c.cancel_pending_droplet_capture = Mock()
    t.c.stop_calibration()
    process.requestGracefulStop.assert_not_called()
    process.stop.assert_called_once()
    assert manager.activeCalibration is None and not manager.calibration_queue
    assert not manager.has_open_droplet_calibration_sequence()
    t.c.cancel_pending_droplet_capture.assert_called_once_with(
        "calibration_stop", emit_capture_failed=False, recover=False)
    with pytest.raises(RuntimeError, match="calibration_stop"):
        trigger()
    assert t.b.droplet_camera._trig_line.values == [1, 0]


def test_cancel_idle_gripper_during_imaging_cannot_resume(at_imager, qapp):
    import View
    t = at_imager
    window = View.QtWidgets.QWidget()
    window.controller = t.c
    t.b._on_gripper_idle_timeout()
    def cancel(action):
        View.QtCore.QTimer.singleShot(0, lambda: qapp.activeModalWidget().reject())
        View.MainWindow.on_require_gripper_confirmation(window, action)
    t.b.require_gripper_confirmation.connect(cancel)
    t.b.close_gripper()
    window.deleteLater()
    assert "declined" in t.b.pickup_evidence()["failure"]
    assert t.b._gripper_ack_required and t.b.operator_pause_held
    assert not t.b.resume_commands()


def test_stale_camera_request_after_flash_fault(at_imager):
    trigger = start_capture(at_imager)
    at_imager.b.on_flash_state_changed({"flash_fault_latched": True})
    with pytest.raises(RuntimeError, match="flash fault"):
        trigger()
    assert at_imager.b.droplet_camera._trig_line.values == []


def test_controlled_imaging_then_unload_and_park_without_rehoming(at_imager):
    from tools.hil_pilot_contract import check_pickup

    t = at_imager
    b = t.b
    trigger = start_capture(t)
    trigger()
    assert b.stop_read_camera()
    assert b.disable_print_profile()
    assert b.deregulate_print_pressure()
    assert b.deregulate_refuel_pressure()
    t.drain()
    b.end_pickup_calibration()
    # Stand in for the optical measurement only. All counts come from the transport.
    t.rows.append(dict(stage="calibrated", guard=b.pickup_evidence(), **t.assignment,
                       measured_nl=9, effective_nl=9, drops_per_well=10, simulated=False,
                       stock_id=t.head.get_stock_id(), calibration_id="sample",
                       image_sha256="b" * 64, plan_sha256="c" * 64))
    b.pickup_click("unload", t.click)
    t.drain()
    t.rows.append(dict(stage="returned", guard=b.pickup_evidence(), **t.assignment))
    assert t.r.gripper_printer_head is None
    t.c.model.location_model.get_location_dict.side_effect = lambda name: PARK if name == "home" else None
    before = len(t.s.writes)
    b.pickup_click("park", lambda: t.c.move_to_location("home", manual=True))
    t.drain()
    assert t.pos == PARK
    assert len(t.s.writes) > before
    assert all(mfr.CMD_NAME_BY_CODE[f[2]].startswith("absolute_") for f in t.s.writes[before:])
    evidence = b.pickup_evidence()
    assert not evidence["failure"] and evidence["settled"] == ["load", "unload"]
    assert evidence["calibration"] == dict(finished=True, droplets=1, triggers=1)
    assert set(evidence["writes"]).isdisjoint(mfr.DISPENSE_COMMAND_TYPES)
    assert all(evidence["writes"][k] == 1 for k in mfr.FULL_HOME_STEPS)
    t.rows.append(dict(stage="parked", guard=evidence, target_xyz=PARK, reported_xyz=t.pos, **t.assignment))
    b._start_ack_wait = mfr.Machine._start_ack_wait.__get__(b)
    b.disconnect_board()
    for code in (mfr.BYE_ACK, mfr.BYE_DONE):
        b._on_any_ack(dict(ack_cmd=code, seq32=b._goodbye_seq32))
    t.rows.append(dict(stage="complete", guard=b.pickup_evidence()))
    check_pickup(t.rows, calibration=True)


def test_pickup_wire_and_verified_withdrawals(pickup):
    t = pickup
    home(t)
    t.b.pickup_click("load", t.click)
    while t.r.gripper_printer_head is None:
        t.step()
    assert t.b.pickup_evidence()["settled"] == []
    t.drain()
    assert t.b.pickup_evidence()["settled"] == ["load"]
    t.b.pickup_click("unload", t.click)
    t.drain()
    assert t.r.slots[0].printer_head is t.head and t.r.gripper_printer_head is None
    sent = [mfr.CMD_NAME_BY_CODE[f[2]].upper() for f in t.s.writes]
    assert sent[:4] == ["ENABLE_MOTORS", *mfr.FULL_HOME_STEPS]
    assert set(sent[4:]) <= mfr.RACK_STEPS
    assert t.b.pickup_evidence() == dict(
        failure=None, settled=["load", "unload"], writes={k: sent.count(k) for k in set(sent)})


@pytest.mark.parametrize("kind", sorted(mfr.DISPENSE_COMMAND_TYPES) + [
    "START_READ_CAMERA", "REGULATE_PRESSURE_P", "REFUEL_VACUUM_ENTER", "ABSOLUTE_XY",
    "OPEN_GRIPPER", "HOME_Z", "ENABLE_MOTORS", "RESUME",
])
@pytest.mark.parametrize("entry", ["queue", "send", "wire"])
def test_refuse_outside_pickup_scope(pickup, kind, entry):
    b = pickup.b
    cmd = mfr.Command(41, kind, 1, 2, 0)
    if entry == "queue":
        assert b.add_command_to_queue(kind, 1, 2, 0, manual=True) is False
    elif entry == "send":
        assert b.send_command_to_board(cmd) is False
    else:
        with pytest.raises(ValueError, match="pickup"):
            b._write_frame(cmd.frame)
    assert kind in b.pickup_evidence()["failure"]
    assert not pickup.s.writes and b.check_if_all_completed()


def test_revoked_after_queue_never_writes_and_still_allows_stop(pickup):
    t = pickup
    t.b._tx_paused = True
    t.b.pickup_click("enable", t.b.enable_motors)
    assert len(t.b.command_queue.queue) == 1
    t.revoked = True
    t.b._tx_paused = False
    t.b.pump_send_queue()
    assert not t.s.writes and t.b.pickup_evidence()["failure"]
    assert t.b.pause_commands()
    t.b.disconnect_board()
    assert [frame[2] for frame in t.s.writes] == [mfr.CMD_MAP["PAUSE"], mfr.GOODBYE]


def test_no_reset_or_reconnect_after_missing_hello(pickup, monkeypatch):
    reset, reconnect = Mock(), Mock()
    monkeypatch.setattr(mfr, "reset_board", reset)
    monkeypatch.setattr(pickup.b, "connect_board", reconnect)
    pickup.b._connection_attempts = 3
    pickup.b._hello_timeout()
    pickup.b.reset_mcu_board()
    reset.assert_not_called()
    reconnect.assert_not_called()
    assert "HELLO" in pickup.b.pickup_evidence()["failure"]


def test_fresh_idle_before_enable_and_benign_startup_only(pickup):
    t = pickup
    b = t.b
    b._send_hello()
    b._on_reset_report(_benign_startup_report())
    t.c._pending_reset_print_settings_restore = {"target_print_pressure_psi": 0.5}
    assert not t.c._restore_print_settings_after_board_reset()
    b.begin_log_thread = Mock(return_value=True)
    b._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION})
    assert not b.rack_idle()
    b.update_status(_terminal(seq=0, completed=0, session=b._regulator_session))
    assert b.rack_idle() and not b.pickup_evidence()["failure"], (b.rack_idle_blocker(), b.pickup_evidence())
    assert [w[2] for w in t.s.writes] == [mfr.HELLO, mfr.HELLO]
    b._on_reset_report(_benign_startup_report())
    assert "unexpected MCU reset" in b.pickup_evidence()["failure"]
    assert len(t.s.writes) == 2


@pytest.mark.parametrize("ack", [mfr.BYE_ACK, mfr.BYE_DONE])
def test_shutdown_timeout_fails_evidence_even_when_port_closes(pickup, ack):
    t = pickup
    home(t)
    for leg in ("load", "unload"):
        t.b.pickup_click(leg, t.click)
        t.drain()
    b = t.b
    b._start_ack_wait = mfr.Machine._start_ack_wait.__get__(b)
    b.disconnect_board()
    seq = b._goodbye_seq32
    for code in (mfr.BYE_ACK, mfr.BYE_DONE):
        if code == ack:
            b._ack_timeout_by_key(b._ack_key(code, seq))
        else:
            b._on_any_ack(dict(ack_cmd=code, seq32=seq))
    assert b.ser is None
    assert "missing " + mfr.CMD_NAME_BY_CODE[ack].upper() in b.pickup_evidence()["failure"]


def test_expiry_during_gripper_prompt_does_not_release_withdrawal(pickup):
    t = pickup
    home(t)
    t.b._gripper_ack_required = True
    t.b.pickup_click("load", t.click)
    op = t.b._rack_transfer
    assert op.prompt and op.prompt.command_type == "OPEN_GRIPPER"
    t.revoked = True
    op.confirm(op.prompt, True)
    t.b.pump_send_queue()
    assert t.c.rack_recovery_required() and not t.b.pickup_evidence()["settled"]
    assert set(t.b.pickup_evidence()["writes"]) <= {
        "ENABLE_MOTORS", *mfr.FULL_HOME_STEPS, "OPEN_GRIPPER", "PAUSE", "CLEAR_QUEUE"}


def test_short_write_is_not_success(pickup):
    t = pickup
    t.s.write = lambda frame: len(frame) - 1
    t.b.pickup_click("enable", t.b.enable_motors)
    assert "serial write failed" in t.b.pickup_evidence()["failure"]
    assert not t.b.pickup_evidence()["settled"]


@pytest.mark.parametrize("stopped", [False, True])
def test_no_external_hardware_worker_in_pickup_window(pickup, stopped):
    c = pickup.c
    if stopped:
        pickup.b.stop_pickup("cancelled")
    # Refuse before any worker import, validation or access to a second port.
    c.is_qualification_running = Mock(side_effect=AssertionError("reached qualification worker setup"))
    assert c.start_qualification_run({}) is False
    assert c.start_regulator_calibration_run({}) is False
    assert c.start_regulator_calibration_batch({}) is False
    assert c.start_regulator_calibration_sweep({}) is False
    assert len(c.error_occurred_signal.calls) == 4
    assert all("pickup" in str(message).lower() for message in c.error_occurred_signal.calls)
    assert not pickup.s.writes


def test_stop_during_withdrawal_keeps_the_hold(pickup):
    t = pickup
    home(t)
    t.b.pickup_click("load", t.click)
    while t.r.gripper_printer_head is None:
        t.step()
    t.b.stop_pickup("unexpected dialog")
    assert t.c.rack_recovery_required()
    assert t.b.pickup_evidence()["settled"] == []
    assert "unexpected dialog" in t.b.pickup_evidence()["failure"]
    assert t.s.writes[-1][2] == mfr.CLEAR_QUEUE


def test_stopping_automation_with_home_in_flight_requests_pause(pickup):
    t = pickup
    t.b.pickup_click("enable", t.b.enable_motors)
    t.drain()
    t.b.pickup_click("home", t.b.home_motors)
    assert [cmd.command_type for cmd in t.b.command_queue.queue] == list(mfr.FULL_HOME_STEPS)
    assert [frame[2] for frame in t.s.writes[1:]] == [mfr.CMD_MAP[k] for k in mfr.FULL_HOME_STEPS]
    t.b.stop_pickup("unexpected dialog")
    assert t.s.writes[-1][2] == mfr.CMD_MAP["PAUSE"]
    assert t.b.operator_pause_held and not t.b.resume_commands()
    assert "unexpected dialog" in t.b.pickup_evidence()["failure"]


def test_captured_round_trip_matches_supervisor_evidence(pickup, monkeypatch):
    """Feed actual command counts and both settlements to the Pi/Windows check."""
    from tools.hil_pilot_contract import check_pickup

    t = pickup
    b = t.b
    # Trial reports the fake reader's session 123.
    monkeypatch.setattr(mfr.secrets, "randbits", lambda bits: 123)
    b.command_queue.clear_queue(reset_counter=True)
    t.last = 0
    b._send_hello()
    b.begin_log_thread = Mock(return_value=True)
    b._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION})
    t.status(t.last)
    assert b.rack_idle()
    home(t)
    steps = [dict(stage="homed", guard=b.pickup_evidence())]
    assignment = dict(plan_id=t.c.model.experiment_model.get_execution_plan_snapshot().plan_id,
                      head_id=t.head.printer_head_id, slot=1, volume_ul=t.head.get_current_volume())
    for stage in ("prepared", "pickup_requested", "held", "returned"):
        if stage in ("held", "returned"):
            b.pickup_click("load" if stage == "held" else "unload", t.click)
            t.drain()
        steps.append(dict(stage=stage, guard=b.pickup_evidence(), **assignment))
        check_pickup(steps, complete=False)
    b._start_ack_wait = mfr.Machine._start_ack_wait.__get__(b)
    b.disconnect_board()
    for code in (mfr.BYE_ACK, mfr.BYE_DONE):
        b._on_any_ack(dict(ack_cmd=code, seq32=b._goodbye_seq32))
    assert b.ser is None
    steps.append(dict(stage="complete", guard=b.pickup_evidence()))
    check_pickup(steps)
    steps[-1]["guard"]["writes"]["DISPENSE_PRINT"] = 1
    with pytest.raises(ValueError, match="Unverified pickup commands"):
        check_pickup(steps)


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_dialog_exit_cannot_hide_camera_failure_during_recovery(at_imager, qapp, monkeypatch):
    from tests.test_droplet_imaging_refuel_panel import _build_droplet_dialog

    t = at_imager
    b = t.b
    missing_edge(t)
    t.status(t.last)
    b.begin_pickup_cleanup()
    stop_sweep(t)
    dialog, _, controller = _build_droplet_dialog(monkeypatch, qapp)
    assert not dialog.camera_free_mode and dialog._session_camera_started
    controller.stop_droplet_camera.side_effect = t.c.stop_droplet_camera
    b.droplet_camera._trigger_low = Mock(side_effect=OSError("trigger unavailable on close"))
    assert dialog.deactivate_session()
    controller.stop_droplet_camera.assert_called_once()
    b.droplet_camera._trigger_low.assert_called_once()
    # Even four successful controller shutdowns cannot certify a host camera.
    assert b.stop_read_camera() and b.disable_print_profile()
    t.drain()
    assert b.deregulate_print_pressure() and b.deregulate_refuel_pressure()
    t.drain()
    with pytest.raises(RuntimeError):
        b.end_pickup_cleanup()
    assert not b.pickup_evidence().get("recovery")
    assert b.pickup_evidence()["settled"] == ["load"]
