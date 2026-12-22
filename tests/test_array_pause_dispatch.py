"""Ordinary Pause at the tracked dispense boundary, with real checkpoints and mock UART."""
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
import View
from Controller import Controller
from ExecutionResumeStore import load_execution_resume
from test_command_queue import _deliver_queue_ack
from test_dispense_receipt_conflict import FULL, SIX, trial
from test_recovery_reader_boundaries import _ack, _clear, _idle, _status, feed
from test_regulator_motion_recovery import _outcome, _terminal, machine
from test_view_pause_actions import _make_main_window


@pytest.fixture
def array(trial, feed):
    # A1 has already been accepted. Use real positioning for the next well.
    ctrl = trial.ctrl
    for i, well in enumerate(ctrl.model.well_plate.get_all_wells_with_reactions()):
        well.assign_coordinates(1000 + i * 100, 2000, 300)
    ctrl.expected_position = dict(X=1000, Y=2000, Z=300)
    ctrl.set_absolute_coordinates = Controller.set_absolute_coordinates.__get__(ctrl)
    mm = ctrl.model.machine_model
    mm.pause_commands.side_effect = lambda: setattr(mm, "paused", True)
    mm.resume_commands.side_effect = lambda: setattr(mm, "paused", False)
    trial.board._write_frame.reset_mock()
    return trial


def writes(array):
    return [(call.args[0][2], int.from_bytes(call.args[0][6:10], "little"))
            for call in array.board._write_frame.call_args_list]


def assert_held(array):
    assert array.credits == [("A1", array.sid, 10)]
    saved = load_execution_resume(array.em.execution_resume_file_path)
    assert saved.last_dispense.can_credit and saved.last_dispense.well_id == "A1"
    assert not saved.intents
    assert not array.ctrl._array_context["queued_wells"]
    assert not array.board.command_queue.queue
    assert len(array.sends) == 1


def released(chunk=0):
    return _status(FULL, chunk, receipt_field=b"")


def assert_continued(array):
    assert array.credits == [("A1", array.sid, 10)]
    assert len(array.sends) == 2
    intent, = load_execution_resume(array.em.execution_resume_file_path).intents
    assert intent.command_seq32 == 44 and intent.well_id != "A1"
    assert writes(array)[-2:] == [(mfr.CMD_MAP["ABSOLUTE_XY"], 43), (mfr.CMD_MAP["DISPENSE"], 44)]


@pytest.mark.parametrize("when", ["before_confirmation", "confirmed", "between_chunks", "after_receipt"])
def test_pause_credits_once_and_resumes_at_next_well(array, feed, when):
    ctrl, board = array.ctrl, array.board
    if when == "after_receipt":
        save = ctrl._record_array_progress

        def pause_after_save(**kwargs):
            result = save(**kwargs)
            assert ctrl.pause_commands()
            return result

        ctrl._record_array_progress = pause_after_save
    elif when != "between_chunks":
        assert ctrl.pause_commands()
    a = _status(FULL, 0, paused=when == "confirmed")
    b = _status(FULL, 1, paused=when in ("confirmed", "between_chunks"))
    assert (len(a), len(b)) == (191, 205)
    assert feed(a + b) == 68 and board.ser.in_waiting == 137
    assert not array.credits
    if when == "between_chunks":
        assert ctrl.pause_commands()
    assert feed() == 0
    assert ctrl.model.machine_model.paused
    assert_held(array)
    feed(_status(FULL, 0, paused=True))
    feed(released())  # No operator Resume.
    board.pump_send_queue()
    assert writes(array) == [(mfr.CMD_MAP["PAUSE"], 0)]
    assert ctrl.resume_commands()
    feed(_status(FULL, 1, paused=True))
    assert_held(array)
    assert feed(released() + released(1)) > 0
    assert_held(array)
    assert feed() == 0
    feed(released())
    board.pump_send_queue()
    assert_continued(array)
    assert len(writes(array)) == 4


def test_failed_controls_and_repause_cannot_release_next_well(array, feed):
    board, ctrl = array.board, array.ctrl
    send = board._write_frame.side_effect
    board._write_frame.side_effect = IOError("uncertain write")
    assert not ctrl.pause_commands() and not ctrl.model.machine_model.paused
    feed(_status(FULL, 0))
    assert_held(array)
    board._write_frame.side_effect = send
    assert ctrl.pause_commands()
    board._write_frame.side_effect = IOError("failed resume")
    assert not ctrl.resume_commands() and ctrl.model.machine_model.paused
    feed(released())
    assert_held(array)
    board._write_frame.side_effect = send
    assert ctrl.resume_commands()
    assert ctrl.pause_commands()
    feed(released())
    assert_held(array)
    assert ctrl.resume_commands()
    feed(released())
    assert_continued(array)


def test_resume_cannot_use_a_preexisting_partial_status_or_a_stale_callback(array, feed):
    board, ctrl = array.board, array.ctrl
    assert ctrl.pause_commands()
    feed(_status(FULL, 0, paused=True))
    stale = _terminal(seq=array.seq, completed=array.seq)
    sent_before = mfr.time.monotonic_ns()
    board.ser.append_inbound(released()[:20])
    assert not board.reader._read_batch()
    assert ctrl.resume_commands()
    feed(released()[20:])
    assert_held(array)
    board.reader.stamp_frame(stale, "status", sent_before)
    board.update_status(stale)
    _idle(board, array.seq - 1)
    assert_held(array)
    _idle(board, array.seq, Last_completed=array.seq - 1)
    assert_held(array)
    _idle(board, array.seq, Transport_paused=1)
    assert_held(array)
    assert feed(released() + _status(FULL, 1, paused=True)) > 0
    feed()
    assert_held(array)
    feed(released() + b"\x00")  # Damaged suffix in the same read.
    assert_held(array)
    feed(released(1))
    assert_continued(array)


def test_final_credit_waits_to_park_until_verified_resume(array, feed):
    board, ctrl = array.board, array.ctrl
    feed(_status(FULL, 0))
    assert_continued(array)
    ctrl._enqueue_array_finalize = Mock()
    assert ctrl.pause_commands()
    for chunk in (0, 1):
        feed(_status(_outcome(seq=44), chunk, completed=44, position=(1100, 2000, 300), paused=True))
    assert array.credits == [("A1", array.sid, 10), ("B1", array.sid, 10)]
    assert not load_execution_resume(array.em.execution_resume_file_path).intents
    assert ctrl.resume_commands()
    ctrl._enqueue_array_finalize.assert_not_called()
    _idle(board, 44)
    _idle(board, 44)
    ctrl._enqueue_array_finalize.assert_called_once_with("completed")
    assert len(array.sends) == 2


@pytest.mark.parametrize("interrupt", ["clear", "disconnect", "fault", "conflict", "replaced"])
def test_held_continuation_cannot_outlive_its_array(array, feed, interrupt):
    board, ctrl = array.board, array.ctrl
    assert ctrl.pause_commands()
    feed(_status(FULL, 0, paused=True))
    assert_held(array)
    assert ctrl.resume_commands()
    if interrupt == "clear":
        _clear(array, feed)
        feed(released())
        assert board._pending_clear_request is None
        assert board.wait_ms(10).status == "Sent"
    elif interrupt == "disconnect":
        board._block_dispatch_for_disconnect()
        assert not board.resume_commands()
    elif interrupt == "fault":
        status = _terminal(seq=array.seq + 1, completed=array.seq, fault=True)
        board.reader.stamp_frame(status, "status")
        board.update_status(status)
        assert board.regulator_motion_fault
    elif interrupt == "conflict":
        feed(_status(SIX, 0))
        assert board._transport_fault_report
    else:
        ctrl._array_context = dict(ctrl._array_context)
    feed(released(1))
    board.pump_send_queue()
    assert len(array.sends) == 1
    assert all(code not in (mfr.CMD_MAP["ABSOLUTE_XY"], mfr.CMD_MAP["DISPENSE"])
               for code, _ in writes(array))


@pytest.mark.parametrize("source", ["dialog", "button"])
def test_paused_stop_after_saved_well_uses_retired_boundary(array, feed, source):
    ctrl = array.ctrl
    assert ctrl.pause_commands()
    feed(_status(FULL, 0, paused=True))
    mm = ctrl.model.machine_model
    mm.transport_paused = True
    mm.last_retired_command_num = array.seq
    ctrl._queue_pause_park_sequence = Mock(return_value=True)
    stop = ctrl.request_paused_array_soft_stop if source == "dialog" else ctrl.request_array_soft_stop
    assert stop()
    assert ctrl._array_context["soft_stop_frozen_barrier_seq32"] == array.seq
    clear = array.board._pending_clear_request["seq32"]
    assert writes(array)[-1] == (mfr.CLEAR_QUEUE, clear)
    feed(_ack(mfr.CLEAR_ACK, clear))
    ctrl._queue_pause_park_sequence.assert_not_called()
    feed(released())
    ctrl._queue_pause_park_sequence.assert_called_once()
    assert ctrl._array_context["soft_stop_phase"] == "parking"
    assert writes(array) == [(mfr.CMD_MAP["PAUSE"], 0), (mfr.CLEAR_QUEUE, clear)]
    assert_held(array)


def test_ui_pause_write_failure_then_completion_in_pause_dialog(array, feed, monkeypatch):
    ctrl = array.ctrl
    mm = ctrl.model.machine_model
    mm.machine_connected = True
    window = _make_main_window(array_state="running")
    window.controller = ctrl
    window.model = ctrl.model
    send = array.board._write_frame.side_effect
    array.board._write_frame.side_effect = IOError("failed pause")
    window.pause_machine()
    assert "may still be running" in window.popup_message.call_args.args[1]
    assert not mm.paused
    array.board._write_frame.side_effect = send

    class Dialog:
        REQUEST_SAFE_STOP = "stop"
        RESUME = "resume"

        def __init__(self, parent, *, array_active, array_action_state):
            assert array_active and array_action_state["can_resume_entire_array"]

        def exec_action(self):
            assert mm.paused
            feed(_status(FULL, 0, paused=True))
            assert_held(array)
            return self.RESUME

    monkeypatch.setattr(View, "PauseActionDialog", Dialog)
    window.pause_machine()
    assert not mm.paused
    assert_held(array)
    feed(released(1))
    assert_continued(array)


def test_pause_stops_queue_mid_pump_and_a_new_command_until_release(machine):
    machine.status_updated.connect(lambda s: machine.update_command_numbers(
        s["Current_command"], s["Last_completed"], s["Last_accepted"], s["Last_retired"]))
    machine._sequence_pause = True
    first = machine.wait_ms(1)
    second = machine.wait_ms(2)
    machine._sequence_pause = False
    machine.command_sent.connect(lambda _: machine.pause_commands()
                                 if machine._write_frame.call_count == 1 else None)
    machine.pump_send_queue()
    third = machine.wait_ms(3)
    assert first.status == "Sent" and second.status == third.status == "Added"
    assert machine.resume_commands()
    machine.pump_send_queue()
    assert second.status == third.status == "Added"
    machine.update_status(_terminal(seq=41, completed=41))
    machine.pump_send_queue()
    assert second.status == third.status == "Sent"


def test_pause_permits_required_gap_repair_but_never_includes_unsent_tail(machine, request):
    machine._start_ack_wait = mfr.Machine._start_ack_wait.__get__(machine)
    request.addfinalizer(machine._cancel_pending_acks)
    first, second = machine.wait_ms(1), machine.wait_ms(2)
    assert machine.pause_commands()
    tail = machine.wait_ms(3)
    _deliver_queue_ack(machine, 42, "gap", expected_seq32=41)
    assert not machine.resume_commands()
    _deliver_queue_ack(machine, 41, "accepted")
    _deliver_queue_ack(machine, 42, "accepted")
    assert first.send_attempts == second.send_attempts == 2
    assert machine.resume_commands() and tail.send_attempts == 0
    machine.update_status(_terminal())
    machine.pump_send_queue()
    assert tail.send_attempts == 1
