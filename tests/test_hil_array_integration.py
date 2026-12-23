"""Offline integration of Print Array entry, operator Pause and completion.

Use the real app queue and disposable checkpoints. Status and position are
simulated. The separate four-well reader tests cover raw frame boundaries.
"""

from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import deliver_status, report_active_position
from test_array_positioning import build_launch, writes
from test_execution_dispense_recovery import _open
from test_regulator_motion_recovery import _outcome, _terminal, machine
from tools.qualification.hil.array_observer import snapshot


@pytest.fixture
def controller(experiment_model_factory, machine):
    return build_launch(experiment_model_factory, machine, replicates=4)


@pytest.mark.parametrize("pause_at", ["B1", "D1"])
def test_pause_before_next_well_or_park(controller, experiment_model_factory, pause_at):
    board = controller.machine
    em = controller.model.experiment_model
    stock = controller.get_loaded_array_control_state()["stock_id"]
    board.status_updated.connect(lambda s: board.update_command_numbers(
        s["Current_command"], s["Last_completed"], s["Last_accepted"], s["Last_retired"]))
    board.reader = mfr.SerialReader(board.ser)
    deliver_status(board, _terminal(seq=40, completed=40))
    controller.print_array(evap_plate_dock_confirmed=True)
    assert controller.get_array_run_state() == "running"
    wells = []
    expected = [
        "CLOSE_GRIPPER", "ABSOLUTE_Z", "ABSOLUTE_XY", "ABSOLUTE_XY", "ABSOLUTE_Z",
        "ABSOLUTE_Z", "ENABLE_PRINT_PROFILE", "ABSOLUTE_XY", "WAIT", "DISPENSE",
        *(["ABSOLUTE_XY", "DISPENSE"] * 3), "DISABLE_PRINT_PROFILE", "ABSOLUTE_XY", "ABSOLUTE_Z",
    ]
    for kind in expected:
        command = board.command_queue.queue[0]
        assert command.status == "Sent" and command.command_type == kind
        assert em.get_execution_plan_snapshot().state.value == "active"
        seq = command.command_number
        result = None
        hold = False
        if kind == "DISPENSE":
            intent, = snapshot(em).decode()[1].intents
            assert intent.command_seq32 == seq and command.param1 == 10
            wells.append(intent.well_id)
            hold = intent.well_id == pause_at
            result = _outcome(seq=seq)

        board._on_queue_ack(seq, {"ack_result": "accepted"})
        if hold:
            assert controller.pause_commands()
            prefix = writes(controller)
            assert prefix[-1] == mfr.CMD_MAP["PAUSE"]
        deliver_status(board, _terminal(result, seq=seq, completed=seq, Transport_paused=int(hold),
                                        Pause_watermark_reached=0))
        if not hold:
            continue

        # Save the completed well immediately. Neither the next move nor
        # profile disable/park can be released by the Resume write alone.
        saved = snapshot(em)
        plan, checkpoint, progress = saved.decode()
        assert plan.state.value == "active" and not checkpoint.intents
        assert progress[pause_at]["reagents"][stock]["added_droplets"] == 10
        assert writes(controller) == prefix and not board.command_queue.queue
        assert controller.resume_commands()
        board.pump_send_queue()
        assert writes(controller) == prefix + [mfr.CMD_MAP["RESUME"]]
        assert snapshot(em) == saved
        deliver_status(board, _terminal(seq=seq, completed=seq, Transport_paused=0, Pause_watermark_reached=0))
        if pause_at == "B1":
            assert writes(controller) == prefix + [mfr.CMD_MAP["RESUME"]]
            assert snapshot(em) == saved and not board.command_queue.queue
            report_active_position(board, seq, controller.expected_position)
        next_command = "ABSOLUTE_XY" if pause_at == "B1" else "DISABLE_PRINT_PROFILE"
        assert writes(controller)[len(prefix) + 1] == mfr.CMD_MAP[next_command]

    assert wells == ["A1", "B1", "C1", "D1"]
    assert board.check_if_all_completed() and not controller.error_occurred_signal.calls
    assert controller.expected_position == dict(X=6000, Y=1500, Z=5000)
    assert controller.get_array_run_state() == "idle"
    _, reopened = _open(experiment_model_factory, em)
    done = snapshot(reopened).decode()
    assert done == snapshot(em).decode() and done[0].state.value == "completed"
    assert [done[2][name]["reagents"][stock]["added_droplets"] for name in wells] == [10] * 4


@pytest.mark.parametrize("mode", ["pending", "timeout", "refused", "exception"])
def test_uncertain_clear_after_partial_approach(controller, mode):
    board = controller.machine

    def clear(handler):
        if mode == "exception":
            raise OSError("Synthetic Clear failure")
        return mode != "refused"

    board.clear_command_queue = Mock(side_effect=clear)
    move = board.set_absolute_Z
    board.set_absolute_Z = lambda z, **kw: False if z == 10000 else move(z, **kw)
    controller.print_array(evap_plate_dock_confirmed=True)
    board.clear_command_queue.assert_called_once()
    if mode == "timeout":
        callback = board.clear_command_queue.call_args.kwargs["handler"]
        callback(dict(ack_received=True, status_confirmed=False, status_timed_out=True))

    state = "pending" if mode == "pending" else "uncertain"
    assert controller.get_queue_clear_state()["state"] == state
    assert not controller.model.machine_model.motors_are_homed()
    assert controller.expected_location is None
    sent = writes(controller)
    assert mfr.CMD_MAP["DISPENSE"] not in sent and mfr.CMD_MAP["OPEN_GRIPPER"] not in sent
    if mode in ("exception", "refused"):
        assert sent[-1] == mfr.CMD_MAP["PAUSE"]
    em = controller.model.experiment_model
    before = snapshot(em)
    assert not before.decode()[1].intents
    controller.print_array(evap_plate_dock_confirmed=True)
    board.pump_send_queue()
    assert writes(controller) == sent and snapshot(em) == before
