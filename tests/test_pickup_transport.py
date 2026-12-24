"""Exercise the restricted Qt actions against the real queue and a memory-only port."""

from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from test_machine_reset_report import _benign_startup_report
from test_rack_transfers import launch, machine, rig
from test_regulator_motion_recovery import _terminal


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
