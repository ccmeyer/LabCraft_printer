"""Exercise the actual Start boundary with a memory-only serial reader."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Machine_FreeRTOS import SerialReader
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
