"""HIL-6B Resume and CLEAR checks using real status callbacks and mock serial."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Controller import Controller
import Machine_FreeRTOS as mfr
from test_controller_queue_clear_guards import _controller
from test_regulator_motion_recovery import _terminal, machine


def hello(board):
    board.command_queue.clear_queue(reset_counter=True)
    board.begin_log_thread = Mock(return_value=True)
    board._on_hello_ack({"capabilities": board._transport_capabilities | mfr.TRANSPORT_CAP_DISPENSE_RESULT})


@pytest.mark.parametrize("state", ["hello", "backlog", "failed", "fault", "clear", "paused"])
def test_direct_resume_and_protective_pause(machine, state):
    ctrl = SimpleNamespace(machine=machine, model=SimpleNamespace(machine_model=Mock()))
    hello(machine)
    idle = _terminal(seq=0, completed=0)
    if state != "hello":
        machine.update_status(idle)
    if state == "fault":
        machine.update_status(dict(idle, Regulator_motion=None))
    elif state == "clear":
        assert machine.clear_command_queue()
    elif state in ("backlog", "failed"):
        machine.reader = mfr.SerialReader(machine.ser)
        machine.reader.stamp_frame(dict(idle), "status")
        if state == "failed":
            machine.reader.fail_delivery()
    machine._write_frame.reset_mock()
    assert machine.pause_commands()
    if state == "paused":
        machine.update_status(dict(idle, Transport_paused=1))
        assert Controller.resume_commands(ctrl)
        ctrl.model.machine_model.resume_commands.assert_called_once_with()
        assert [call.args[0][2] for call in machine._write_frame.call_args_list] == [
            mfr.CMD_MAP["PAUSE"], mfr.CMD_MAP["RESUME"]]
    else:
        assert not Controller.resume_commands(ctrl)
        ctrl.model.machine_model.resume_commands.assert_not_called()
        machine._write_frame.assert_called_once_with(mfr.Command(0, "PAUSE", 0, 0, 0).frame)


@pytest.mark.parametrize("recover", ["retry", "reconnect"])
def test_lost_clear_does_not_release_wait(machine, recover):
    hello(machine)
    idle = _terminal(seq=0, completed=0)
    machine.update_status(idle)
    for seq in (1, 2):
        assert machine.wait_ms(5000).status == "Sent"
        machine._on_queue_ack(seq, {"ack_result": "accepted"})
    busy = _terminal(seq=1, completed=0, cmd_depth=1, Last_accepted=2)
    machine.update_status(busy)
    ctrl, _ = _controller()
    ctrl.machine = machine
    assert ctrl.clear_command_queue(confirmed=True)
    stale = machine._start_ack_wait.call_args.kwargs["on_ok"]
    machine._on_clear_ack(timed_out=True)
    machine._wait_for_clear_status_deadline = 0
    machine.update_status(busy)
    assert ctrl.get_queue_clear_state()["state"] == "uncertain"
    ctrl.model.machine_model.clear_command_queue.assert_not_called()
    machine._write_frame.reset_mock()
    stale()
    machine.update_status(idle)
    assert not machine.wait_ms(10) and not machine.resume_commands()
    machine.pump_send_queue()
    machine._write_frame.assert_not_called()
    if recover == "retry":
        assert machine.clear_command_queue()
        stale()
        assert not machine._waiting_for_post_clear_status
        machine._on_clear_ack()
        machine.update_status(dict(idle, __host_rx_monotonic_ns=1))
        machine.update_status(dict(idle, Last_accepted=2))
        machine.update_status(idle)
        assert machine._tx_paused and not machine.resume_commands()
        idle = _terminal(seq=2, completed=0, Last_retired=2)
    else:
        hello(machine)
        assert not machine.resume_commands()
    machine.update_status(idle)
    assert machine.wait_ms(10).status == "Sent"
