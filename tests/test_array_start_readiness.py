"""Exercise the actual Start boundary with a memory-only serial reader."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Machine_FreeRTOS import SerialReader, _PickupGuard
from test_array_positioning import launch, machine, writes
from test_regulator_motion_recovery import _terminal


def test_pending_delivery_refuses_start_even_after_idle(launch):
    ctrl = launch
    board = ctrl.machine
    assert ctrl._array_recovery_boundary()
    reader = board.reader = SerialReader(board.ser)
    status = _terminal(seq=40, completed=40)
    reader.stamp_frame(status, "status")
    before = writes(ctrl)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert ctrl.error_occurred_signal.calls[-1][0] == "Print Array Unavailable"
    assert writes(ctrl) == before and not board.command_queue.queue
    assert "processing printer updates" in ctrl._last_array_recovery_blocker
    board.update_status(status)
    assert ctrl._array_recovery_boundary()
    assert ctrl._last_array_recovery_blocker is None and writes(ctrl) == before


@pytest.mark.parametrize("blocker, accepted", [("machine_busy", True), ("transport_fault", False)])
def test_guard_witness_only_suppresses_handled_refusal(launch, monkeypatch, blocker, accepted):
    ctrl = launch
    board = ctrl.machine
    witness = Mock(return_value=accepted)
    monkeypatch.setattr(board, "pickup_start_refused", witness, raising=False)
    monkeypatch.setattr(board, "_pickup_guard", SimpleNamespace(
        starting=True, live=lambda: True, active="array", array=SimpleNamespace(before_start=lambda: True)))
    if blocker == "machine_busy":
        monkeypatch.setattr(ctrl.model.machine_model, "is_busy", lambda: True)
    else:
        board._transport_fault_report = {"requires_disconnect": True}
    before = writes(ctrl)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    witness.assert_called_once_with(ctrl, blocker)
    assert bool(ctrl.error_occurred_signal.calls) is not accepted
    assert writes(ctrl) == before and not board.command_queue.queue


def install_start_guard(ctrl):
    board = ctrl.machine
    guard = board._pickup_guard = Mock(
        active="array", recovery=None, starting=True, start_attempted=True, start_refusal=None,
        start_number=board.command_queue.command_number, frames={},
        start_position=ctrl.model.machine_model.get_current_position_dict_capital(),
    )
    guard.array.capture.controller = ctrl
    guard.array.moving = False
    guard.live.return_value = guard.array.before_start.return_value = True
    return guard


@pytest.fixture
def split_start(launch):
    from hil_6f_receipts import Port, status

    ctrl = launch
    board = ctrl.machine
    board.ser = Port()
    reader = board.reader = SerialReader(board.ser)
    wire = status(40)

    def feed(data):
        board.ser.append_inbound(data)
        for _, frame in reader._read_batch():
            board.update_status(frame)

    feed(wire)
    guard = install_start_guard(ctrl)
    assert ctrl._array_recovery_boundary()
    feed(wire[:2])
    ctrl.print_array(evap_plate_dock_confirmed=True)
    guard.starting = False
    assert not board.pickup_start_rejected() and not board.command_queue.queue
    assert ctrl.array_start_pending()
    return ctrl, feed, wire


def test_split_status_defers_one_approved_start(split_start):
    ctrl, feed, wire = split_start
    ctrl.print_array(evap_plate_dock_confirmed=True)
    ctrl.advance_pending_array_start()
    assert ctrl.array_start_pending() and not writes(ctrl)
    feed(wire[2:])
    ctrl.advance_pending_array_start()
    assert not ctrl.array_start_pending()
    ctrl.advance_pending_array_start()
    assert [c.command_type for c in ctrl.machine.command_queue.queue].count("CLOSE_GRIPPER") == 1
    assert ctrl.array_start_wait_stats()["wait_count"] == 2


@pytest.mark.parametrize("change", [
    "cancel", "timeout", "reader", "crc", "stopped", "authorization", "plan", "gripper", "fault", "dock",
    "guard_lost", "gripper_ack", "reset", "disabled",
])
def test_deferred_start_cannot_dispatch_after_change(split_start, change):
    ctrl, feed, wire = split_start
    board = ctrl.machine
    guard = board._pickup_guard
    if change == "crc":
        feed(wire[2:-1] + bytes([wire[-1] ^ 1]))
        feed(wire)
    else:
        feed(wire[2:])
    if change == "cancel":
        assert ctrl.cancel_pending_array_start()
    elif change == "timeout":
        now = ctrl._monotonic_fn()
        ctrl._monotonic_fn = lambda: now + board._mcu_response_timeout_ms / 1000
    elif change == "reader":
        board.reader = SerialReader(board.ser)
        frame = _terminal(seq=40, completed=40)
        board.reader.stamp_frame(frame, "status")
        board.update_status(frame)
    elif change == "stopped":
        board.reader._receive_state["stopped"] = True
    elif change == "authorization":
        guard.live.return_value = False
    elif change == "plan":
        guard.array.before_start.return_value = False
    elif change == "gripper":
        ctrl.model.machine_model.gripper_open = True
    elif change == "guard_lost":
        board._pickup_guard = None
    elif change == "gripper_ack":
        board._on_gripper_idle_timeout()
    elif change == "reset":
        ctrl._interrupt_array_after_board_reset()
    elif change == "disabled":
        ctrl.model.machine_model.motors_enabled = False
    elif change == "fault":
        board._transport_fault_report = {"requires_disconnect": True}
    elif change == "dock":
        ctrl.get_evap_plate_dock_check_context = lambda *a, **kw: {"reasons": ["machine_disconnect"]}
    ctrl.advance_pending_array_start()
    assert not ctrl.array_start_pending()
    if change in ("cancel", "authorization", "plan", "dock", "guard_lost", "reset"):
        guard.refuse.assert_called_once()
    else:
        assert board.pickup_start_rejected()
    if change == "timeout":
        assert "timeout" in guard.start_refusal["blocker"]
    ctrl.advance_pending_array_start()
    assert not writes(ctrl) and not board.command_queue.queue


def test_waiting_click_does_not_authorize_a_gripper_command(launch):
    board = launch.machine
    guard = board._pickup_guard = _PickupGuard(lambda: False, calibration=True, printing=True)
    guard.active = "array"
    guard.start_attempted = True
    guard.array = Mock()
    assert board.close_gripper() is False
    assert "CLOSE_GRIPPER" in guard.failure
    guard.array.admit.assert_not_called()
    assert not writes(launch) and not board.command_queue.queue
