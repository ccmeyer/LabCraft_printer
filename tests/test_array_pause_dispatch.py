"""Ordinary Pause at the tracked dispense boundary, with real checkpoints and mock UART."""
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
import View
from Controller import Controller
from ExecutionResumeStore import load_execution_resume
from Model import MachineModel, Model
from test_command_queue import _deliver_queue_ack
from test_dispense_receipt_conflict import FULL, SIX, trial
from test_execution_dispense_recovery import _open
from test_recovery_reader_boundaries import _ack, _clear, _frame, _idle, _status, _tlv, feed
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
    mm.regulating_refuel_pressure = True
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


def feedback(chunk, *, active=(1, 1), paused=False, finished=True, repeat=True, session=123):
    raw = _status(_outcome(session=session), chunk, completed=42 if finished else 41,
                  position=(1000, 2000, 300), paused=paused,
                  receipt_field=None if finished and repeat else b"")
    if chunk == 0:
        return raw
    tags = mfr.parse_tlvs(raw[3:-2])
    for key, value in zip((0x40, 0x41), active):
        if value is None:
            del tags[key]
        else:
            tags[key] = value.to_bytes(2, "little")
    return _frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))


def released(chunk=0):
    return feedback(chunk, repeat=False)


def stop_status(raw, *, barrier=0, reached=False):
    tags = mfr.parse_tlvs(raw[3:-2])
    tags[0x55] = barrier.to_bytes(4, "little")
    tags[0x56] = bytes([reached])
    return _frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))


def assert_continued(array):
    assert array.credits == [("A1", array.sid, 10)]
    assert len(array.sends) == 2
    intent, = load_execution_resume(array.em.execution_resume_file_path).intents
    assert intent.command_seq32 == 44 and intent.well_id != "A1"
    assert writes(array)[-2:] == [(mfr.CMD_MAP["ABSOLUTE_XY"], 43), (mfr.CMD_MAP["DISPENSE"], 44)]


@pytest.fixture
def live_array(array):
    """Run status through the real model, including regulation before completion."""
    ctrl, board = array.ctrl, array.board
    mm = ctrl.model.machine_model = MachineModel()
    mm.machine_connected = mm.motors_enabled = mm.motors_homed = True
    mm.update_regulation_state(True, True)
    ctrl.model.droplet_camera_model = Mock()
    ctrl.model.machine_state_updated = Mock()
    ctrl.model.update_state = Model.update_state.__get__(ctrl.model)
    board.status_updated.disconnect()  # Replace the fixture's counters-only delivery.
    board.status_updated.connect(ctrl.handle_status_update)
    mm.command_numbers_updated.connect(lambda: board.update_command_numbers(*mm.get_command_numbers()))
    return array


def paused_well(t, feed, *, finished=True):
    assert t.ctrl.pause_commands()
    for part in (0, 1):
        feed(feedback(part, active=(0, 0), paused=True, finished=finished))
    mm = t.ctrl.model.machine_model
    assert not mm.regulating_print_pressure and not mm.regulating_refuel_pressure
    if finished:
        assert_held(t)
    else:
        assert not t.credits
        intent, = load_execution_resume(t.em.execution_resume_file_path).intents
        assert (intent.well_id, intent.command_seq32) == ("A1", 42)
    assert t.ctrl.resume_commands()


def assert_no_next(t):
    assert_held(t)
    assert writes(t) == [(mfr.CMD_MAP["PAUSE"], 0), (mfr.CMD_MAP["RESUME"], 0)]
    assert not t.ctrl.error_occurred_signal.calls


@pytest.mark.parametrize("first", [0, 1], ids=["depth", "position"])
@pytest.mark.parametrize("burst", [False, True], ids=["separate", "split"])
@pytest.mark.parametrize("finished", [True, False], ids=["retired", "suspended"])
def test_resume_waits_for_matching_active_well_feedback(live_array, feed, first, burst, finished):
    t = live_array
    paused_well(t, feed, finished=finished)
    if not finished:
        # The suspended command can finish after Resume. No new intent or TX.
        for part in (0, 1):
            feed(feedback(part, finished=False))
        assert len(writes(t)) == 2 and not t.credits
        assert load_execution_resume(t.em.execution_resume_file_path).intents[0].well_id == "A1"
    a, b = feedback(first), feedback(1-first)
    if burst:
        assert feed(a + b) > 0
        assert len(writes(t)) == 2
        if finished:
            assert_no_next(t)
        assert feed() == 0
    else:
        feed(a)
        assert_no_next(t)
        feed(b)
    assert_continued(t)
    for chunk in (0, 1):
        feed(feedback(chunk))
    assert len(writes(t)) == 4 and not t.ctrl.error_occurred_signal.calls
    assert_continued(t)
    _, loaded = _open(t.factory, t.em)
    saved = load_execution_resume(loaded.execution_resume_file_path)
    assert loaded.progress_data["A1"]["reagents"][t.sid]["added_droplets"] == 10
    assert loaded.progress_data["B1"]["reagents"][t.sid]["added_droplets"] == 0
    assert [(i.well_id, i.command_seq32) for i in saved.intents] == [("B1", 44)]


def test_resumed_dispense_retires_once_and_reopens_complete(live_array, feed):
    t = live_array
    paused_well(t, feed)
    feed(feedback(0))
    assert_no_next(t)
    feed(feedback(1))
    assert_continued(t)
    t.ctrl._enqueue_array_finalize = Mock()
    for part in (0, 1, 0):
        feed(_status(_outcome(seq=44), part, completed=44, position=(1100, 2000, 300)))
    assert t.credits == [("A1", t.sid, 10), ("B1", t.sid, 10)] and len(writes(t)) == 4
    t.ctrl._enqueue_array_finalize.assert_called_once_with("completed")
    _, reopened = _open(t.factory, t.em)
    assert not load_execution_resume(reopened.execution_resume_file_path).intents
    assert [reopened.progress_data[w]["reagents"][t.sid]["added_droplets"] for w in ("A1", "B1")] == [10, 10]


@pytest.mark.parametrize("active", [(0, 0), (0, 1), (1, 0), (1, None), (None, 1), (1, 2)])
def test_inactive_or_missing_regulator_never_authorizes_a_move(live_array, feed, active):
    t = live_array
    paused_well(t, feed)
    feed(feedback(1, active=active))
    feed(feedback(0))
    assert_no_next(t)
    feed(feedback(1))
    assert_continued(t)


@pytest.mark.parametrize("change", [
    "prior", "wrong_session", "old_reader", "replacement_reader", "missing_coordinate",
    "unmatched_frontier", "nonempty", "paused", "different_command", "repaused",
    "model_inactive", "regulator_fault", "disconnect", "clear", "conflict",
])
def test_no_mixed_resume_evidence(live_array, feed, change):
    t = live_array
    board, ctrl = t.board, t.ctrl
    paused_well(t, feed)
    feed(feedback(0))
    assert_no_next(t)
    position = mfr.parse_tlv_payload(feedback(1)[3:-2])
    stamp = board.reader.stamp_frame
    if change == "prior":
        stamp(position, "status", board._operator_pause.resume_ns - 1)
        board.update_status(position)
    elif change == "wrong_session":
        feed(feedback(1, session=124))
    elif change == "old_reader":
        mfr.SerialReader(board.ser).stamp_frame(position, "status")
        board.update_status(position)
    elif change == "replacement_reader":
        board.reader = mfr.SerialReader(board.ser)
        for part in (0, 1):
            data = mfr.parse_tlv_payload(feedback(part)[3:-2])
            board.reader.stamp_frame(data, "status")
            board.update_status(data)
    elif change in ("missing_coordinate", "unmatched_frontier"):
        if change == "missing_coordinate":
            del position["Z"]
        else:
            position["Last_retired"] -= 1
        stamp(position, "status")
        board.update_status(position)
    elif change == "nonempty":
        _idle(board, t.seq, cmd_depth=1)
        feed(feedback(1))
    elif change == "paused":
        feed(feedback(1, paused=True))
        feed(feedback(1))
    elif change == "different_command":
        board._last_verified_dispense.kwargs["execution_intent_id"] = "other-intent"
        feed(feedback(1))
    elif change == "repaused":
        assert ctrl.pause_commands() and ctrl.resume_commands()
        feed(feedback(1))
        assert_held(t)
        feed(feedback(0))
        assert_continued(t)
        return
    elif change == "model_inactive":
        board.status_updated.connect(lambda _: ctrl.model.machine_model.update_regulation_state(True, False))
        feed(feedback(1))
    elif change == "regulator_fault":
        fault = _terminal(seq=t.seq + 1, completed=t.seq, fault=True)
        stamp(fault, "status")
        board.update_status(fault)
        assert board.regulator_motion_fault
        feed(feedback(1))
    elif change == "disconnect":
        board._block_dispatch_for_disconnect()
        feed(feedback(1))
    elif change == "clear":
        _clear(t, feed)
        feed(feedback(1))
    elif change == "conflict":
        feed(_status(SIX, 1))
        assert board._transport_fault_report
    board.pump_send_queue()
    assert len(t.sends) == 1 and t.credits == [("A1", t.sid, 10)]
    saved = load_execution_resume(t.em.execution_resume_file_path)
    if change == "conflict":
        disputed, = saved.intents
        assert disputed.well_id == "A1" and not disputed.can_credit
        assert {r.print_completed for r in disputed.dispense.observations} == {6, 10}
    else:
        assert not saved.intents
    assert not any(code in (mfr.CMD_MAP["ABSOLUTE_XY"], mfr.CMD_MAP["DISPENSE"])
                   for code, _ in writes(t))


@pytest.mark.parametrize("first", [0, 1])
def test_fresh_second_half_cannot_rejuvenate_expired_resume_feedback(live_array, feed, first, monkeypatch):
    t = live_array
    paused_well(t, feed)
    feed(feedback(first))
    real_clock = mfr.time.monotonic_ns
    offset = t.board._mcu_response_timeout_ms * 1_000_000
    monkeypatch.setattr(mfr.time, "monotonic_ns", lambda: real_clock() + offset)
    feed(feedback(1 - first))
    assert_no_next(t)
    feed(feedback(first))
    assert_continued(t)


def test_resume_status_during_completion_cannot_bypass_next_well_hold(live_array, feed):
    t = live_array
    credit = t.ctrl._record_array_progress

    def nested_delivery(**kwargs):
        result = credit(**kwargs)
        # A nested dialog can process reader events before the controller
        # has registered its next-well continuation.
        assert t.ctrl.pause_commands() and t.ctrl.resume_commands()
        feed(feedback(0))
        return result

    t.ctrl._record_array_progress = nested_delivery
    feed(feedback(0))
    assert_no_next(t)
    feed(feedback(1))
    assert_continued(t)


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
    assert_held(array)
    feed(released(1))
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
    assert_held(array)
    feed(released())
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


@pytest.mark.parametrize("interrupt", ["clear", "disconnect", "fault", "conflict"])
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
    feed(released(1))
    board.pump_send_queue()
    assert len(array.sends) == 1
    assert all(code not in (mfr.CMD_MAP["ABSOLUTE_XY"], mfr.CMD_MAP["DISPENSE"])
               for code, _ in writes(array))


@pytest.mark.parametrize("change", ["array", "plate", "finalizing", "well"])
def test_valid_resume_cannot_advance_a_stale_array(live_array, feed, change):
    t = live_array
    paused_well(t, feed)
    ctrl = t.ctrl
    if change == "array":
        ctrl._array_context = dict(ctrl._array_context)
    elif change == "plate":
        ctrl.model._plate_generation = object()
    elif change == "finalizing":
        ctrl._array_context["finalize_reason"] = "completed"
    else:
        ctrl._array_context["paused_completed_seq32"] = t.seq + 1

    # Deliver both reports so the machine actually releases the continuation.
    assert t.board.operator_pause_held
    feed(feedback(0))
    feed(feedback(1))
    t.board.pump_send_queue()
    assert not t.board.operator_pause_held
    assert_no_next(t)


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


@pytest.mark.parametrize("burst", [False, True])
def test_stop_after_well_credits_receipt_on_watermark_before_clear(live_array, feed, burst):
    t = live_array
    t.ctrl._queue_pause_park_sequence = Mock(return_value=True)
    assert t.ctrl.request_array_soft_stop()
    reached = stop_status(_status(FULL, 0, paused=True), reached=True)
    if burst:
        assert feed(reached + reached) > 0
        assert not t.credits and t.board._pending_clear_request is None
        feed()
    else:
        feed(reached)
    assert_held(t)
    clear = t.board._pending_clear_request["seq32"]
    feed(reached)
    feed(_ack(mfr.CLEAR_ACK, clear))
    t.ctrl._queue_pause_park_sequence.assert_not_called()
    feed(released())
    assert_held(t)
    t.ctrl._queue_pause_park_sequence.assert_called_once()
    assert [code for code, _ in writes(t)] == [mfr.PAUSE_AFTER_SEQ32, mfr.CLEAR_QUEUE]
    _, reopened = _open(t.factory, t.em)
    assert [reopened.progress_data[w]["reagents"][t.sid]["added_droplets"] for w in ("A1", "B1")] == [10, 0]


def test_stop_at_final_watermark_parks_once_as_completed(live_array, feed):
    t = live_array
    feed(_status(FULL, 0, position=(1000, 2000, 300)))
    assert_continued(t)
    t.ctrl._queue_pause_park_sequence = Mock(return_value=True)
    assert t.ctrl.request_array_soft_stop()
    reached = stop_status(_status(_outcome(seq=44), 0, completed=44, paused=True), reached=True)
    feed(reached)
    feed(reached)
    assert t.credits == [("A1", t.sid, 10), ("B1", t.sid, 10)]
    assert not load_execution_resume(t.em.execution_resume_file_path).intents
    assert [code for code, _ in writes(t)[2:]] == [mfr.PAUSE_AFTER_SEQ32, mfr.CMD_MAP["RESUME"]]
    t.ctrl._queue_pause_park_sequence.assert_called_once()
    t.ctrl._queue_pause_park_sequence.call_args.kwargs["on_complete"]()
    t.ctrl._complete_array_finalize.assert_called_once_with("completed")


def test_stop_cannot_clear_inside_the_well_credit_callback(live_array, feed):
    t = live_array
    assert t.ctrl.request_array_soft_stop()
    credit = t.ctrl._record_array_progress
    during_credit = []

    def save(**kwargs):
        t.board.pump_send_queue()  # A nested Qt event while saving progress.
        during_credit.append(writes(t))
        return credit(**kwargs)

    t.ctrl._record_array_progress = save
    feed(stop_status(_status(FULL, 0, paused=True), reached=True))
    assert during_credit == [writes(t)[:1]]
    assert_held(t)
    assert writes(t)[-1][0] == mfr.CLEAR_QUEUE


@pytest.mark.parametrize("issue", ["missing", "partial", "conflict"])
def test_stop_watermark_cannot_approve_unverified_receipt(live_array, feed, issue):
    t = live_array
    t.ctrl._queue_pause_park_sequence = Mock(return_value=True)
    assert t.ctrl.request_array_soft_stop()
    raw = _status(FULL, 0, paused=True, receipt_field=b"") if issue == "missing" else _status(SIX, 0, paused=True)
    adverse = stop_status(raw, reached=True)
    if issue == "conflict":
        assert feed(stop_status(_status(FULL, 0, paused=True), reached=True) + adverse) > 0
        assert not t.credits and not t.board._pending_clear_request
        feed()
    else:
        for _ in range(3 if issue == "missing" else 1):
            feed(adverse)
    assert t.board._transport_fault_report
    assert not t.credits and len(t.sends) == 1
    intent, = load_execution_resume(t.em.execution_resume_file_path).intents
    assert intent.well_id == "A1" and not intent.can_credit
    assert [code for code, _ in writes(t)] == [mfr.PAUSE_AFTER_SEQ32]
    t.ctrl._queue_pause_park_sequence.assert_not_called()


def test_paused_stop_resumes_once_after_arm_status(live_array, feed):
    t = live_array
    t.ctrl._queue_pause_park_sequence = Mock(return_value=True)
    assert t.ctrl.pause_commands()
    paused = feedback(0, paused=True, finished=False)
    feed(paused)
    armed = stop_status(paused, barrier=t.seq)
    earlier = mfr.parse_tlv_payload(armed[3:-2])
    t.board.reader.stamp_frame(earlier, "status")
    assert t.ctrl.request_paused_array_soft_stop()
    t.board.update_status(earlier)  # Read before arming, delivered afterwards.
    assert len(writes(t)) == 2
    assert feed(armed + armed) > 0
    assert t.ctrl.request_paused_array_soft_stop()
    assert len(writes(t)) == 2
    feed()
    feed(armed)
    assert [code for code, _ in writes(t)] == [
        mfr.CMD_MAP["PAUSE"], mfr.PAUSE_AFTER_SEQ32, mfr.CMD_MAP["RESUME"]]
    assert t.ctrl._array_context["soft_stop_phase"] == "resuming_to_watermark"
    feed(stop_status(_status(FULL, 0, paused=True), reached=True))
    assert_held(t)
    clear = t.board._pending_clear_request["seq32"]
    feed(_ack(mfr.CLEAR_ACK, clear))
    feed(released())
    t.ctrl._queue_pause_park_sequence.assert_called_once()
    assert len(writes(t)) == 4 and writes(t)[-1] == (mfr.CLEAR_QUEUE, clear)


@pytest.mark.parametrize("missing", [0x55, 0x56, 0x57], ids=["barrier", "watermark", "paused"])
def test_paused_stop_does_not_mix_an_arm_report_with_incomplete_feedback(live_array, feed, missing):
    t = live_array
    assert t.ctrl.pause_commands()
    paused = feedback(0, paused=True, finished=False)
    feed(paused)
    assert t.ctrl.request_paused_array_soft_stop()
    armed = stop_status(paused, barrier=t.seq)
    tags = mfr.parse_tlvs(armed[3:-2])
    del tags[missing]
    incomplete = _frame(armed[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))
    assert feed(armed + incomplete) > 0
    feed()
    t.board.pump_send_queue()
    assert [code for code, _ in writes(t)] == [mfr.CMD_MAP["PAUSE"], mfr.PAUSE_AFTER_SEQ32]
    assert t.ctrl._array_context["soft_stop_phase"] == "arming_watermark_from_pause"
    feed(armed)
    assert len(writes(t)) == 3 and writes(t)[-1] == (mfr.CMD_MAP["RESUME"], 0)
    feed(feedback(0, finished=False))
    assert t.ctrl._array_context["soft_stop_phase"] == "waiting_watermark"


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
    assert_held(array)
    feed(released())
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
