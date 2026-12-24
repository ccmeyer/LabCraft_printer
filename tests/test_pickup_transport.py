"""Exercise the restricted Qt actions against the real queue and a memory-only port."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from test_machine_reset_report import _benign_startup_report
from test_rack_transfers import launch, machine, rig
from test_regulator_motion_recovery import _terminal
from rack_transfer_helpers import PARK, CAMERA
from test_droplet_camera_trigger_cleanup import _make_async_camera, _EdgeNoStaleThenFired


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


@pytest.fixture
def at_imager(rig, monkeypatch):
    t = rig
    b = t.b
    b.ser, b._transport_ready = None, False
    t.revoked = False
    b.droplet_camera = _make_async_camera()
    b.droplet_camera.capture_with_retry_async = Mock(return_value=True)
    b.restrict_to_pickup(lambda: t.revoked, calibration=True)
    b.ser, b._transport_ready = t.s, True
    monkeypatch.setattr(mfr.secrets, "randbits", lambda bits: 123)
    b.command_queue.clear_queue(reset_counter=True)
    t.last = 0
    b._send_hello()
    b.begin_log_thread = Mock(return_value=True)
    b._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION})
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


def start_capture(t):
    b = t.b
    for action in (b.regulate_print_pressure, b.regulate_refuel_pressure, b.enable_print_profile,
                   b.start_read_camera, lambda: b.set_imaging_droplets(1)):
        assert action()
    t.drain()
    camera = b.droplet_camera
    camera._buf, camera.k_sigma, camera.min_delta = [], 4.0, 25.0
    assert b.capture_droplet_image(capture_request_id=3, capture_context={
        "kind": "calibration_capture", "calibration_process": "PressureSweepCharacterizationProcess"})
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
