"""HIL-6B offline interruption checks. All writes use temporary files or a mock port."""

import errno
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Controller import Controller
import Machine_FreeRTOS as mfr
from test_controller_queue_clear_guards import _controller as clear_controller
from test_execution_dispense_recovery import _fake_controller, _open
from test_execution_two_stock_workflow import _reload
from test_hil_tracked_array import snapshot, trial
from test_regulator_motion_recovery import _outcome, _terminal, machine


def controller(machine):
    return SimpleNamespace(machine=machine, model=SimpleNamespace(machine_model=Mock()))


def hello(machine):
    machine.command_queue.clear_queue(reset_counter=True)
    machine.begin_log_thread = Mock(return_value=True)
    machine._on_hello_ack({"capabilities": machine._transport_capabilities | mfr.TRANSPORT_CAP_DISPENSE_RESULT})


class UnsafeResume(AssertionError):
    """A live RESUME frame escaped the host interlock."""


@pytest.mark.parametrize("state", ["hello", "backlog", "failed_delivery", "transport_fault", "clear"])
@pytest.mark.xfail(strict=True, raises=UnsafeResume, reason="HIL-6B direct Resume bypasses synchronization")
def test_resume_needs_synchronized_transport(machine, state):
    ctrl = controller(machine)
    hello(machine)
    if state != "hello":
        machine.update_status(_terminal(seq=0, completed=0))
        assert machine.array_recovery_boundary() == (123, 0)
    if state == "transport_fault":
        machine.update_status(dict(_terminal(seq=0, completed=0), Regulator_motion=None))
        assert machine._transport_fault_report["requires_disconnect"]
    elif state == "clear":
        assert machine.clear_command_queue()
    elif state in ("backlog", "failed_delivery"):
        machine.reader = mfr.SerialReader(machine.ser)
        pending = _terminal(seq=0, completed=0, Transport_paused=1)
        machine.reader.stamp_frame(pending, "status")
        if state == "failed_delivery":
            machine.reader.fail_delivery()
        assert not machine._reader_dispatch_ready()
    assert machine.array_recovery_boundary() is None
    machine._write_frame.reset_mock()
    resumed = Controller.resume_commands(ctrl)
    if resumed:
        expected = mfr.Command(0, "RESUME", 0, 0, 0).frame
        machine._write_frame.assert_called_once_with(expected)
        ctrl.model.machine_model.resume_commands.assert_called_once_with()
        raise UnsafeResume(f"RESUME sent during {state}")
    machine._write_frame.assert_not_called()
    ctrl.model.machine_model.resume_commands.assert_not_called()


def test_ordinary_pause_and_deliberate_resume(machine):
    ctrl = controller(machine)
    hello(machine)
    machine.update_status(_terminal(seq=0, completed=0))
    assert machine.pause_commands()
    machine.update_status(_terminal(seq=0, completed=0, Transport_paused=1))
    assert Controller.resume_commands(ctrl)
    assert [call.args[0][2] for call in machine._write_frame.call_args_list] == [
        mfr.CMD_MAP["PAUSE"], mfr.CMD_MAP["RESUME"]]


class UnconfirmedSend(AssertionError):
    """An ordinary queued command was sent while a clear remained unconfirmed."""


@pytest.mark.xfail(strict=True, raises=UnconfirmedSend, reason="HIL-6B CLEAR timeout releases TX")
def test_clear_timeout_while_busy_must_not_release_new_work(machine):
    hello(machine)
    machine.update_status(_terminal(seq=0, completed=0))
    # Model a lost CLEAR with one running command and one still in the MCU queue.
    for seq in (1, 2):
        prior = machine.wait_ms(5000)
        assert prior.command_number == seq and prior.status == "Sent"
        machine._on_queue_ack(seq, {"ack_result": "accepted"})
    busy = _terminal(seq=1, completed=0, cmd_depth=1, Last_accepted=2)
    machine.update_status(busy)
    ctrl, _ = clear_controller()
    ctrl.machine = machine
    assert ctrl.clear_command_queue(confirmed=True)
    machine._on_clear_ack(timed_out=True)
    machine._write_frame.reset_mock()
    machine._wait_for_clear_status_deadline = 0
    machine.update_status(busy)
    assert ctrl.get_queue_clear_state()["state"] == "uncertain"
    ctrl.model.machine_model.clear_command_queue.assert_not_called()
    command = machine.wait_ms(10)
    if not command:
        machine._write_frame.assert_not_called()
        return
    assert command.command_number == 3
    machine.pump_send_queue()
    if command.status == "Sent":
        machine._write_frame.assert_called_once_with(command.frame)
        raise UnconfirmedSend("Sent queued WAIT after both CLEAR deadlines with depth 1")
    machine._write_frame.assert_not_called()


class ReopenedConflict(AssertionError):
    """Review granted credit after the first write of a contradiction failed."""


@pytest.mark.xfail(strict=True, raises=ReopenedConflict, reason="HIL-6B partial survives failed conflict creation")
def test_partial_first_no_space_for_conflict(trial, monkeypatch):
    trial.status(_outcome(seq=trial.seq, counts=(6,) * 4, reason=2), retired=False)
    before = snapshot(trial.em)
    resume = Path(trial.em.execution_resume_file_path)
    stage = resume.with_suffix(".conflict.json")
    assert not stage.exists()
    opened = []
    original = os.open

    def no_space(path, flags, *args, **kwargs):
        if Path(path) == stage and flags & os.O_CREAT:
            opened.append(path)
            raise OSError(errno.ENOSPC, "synthetic failure creating conflict stage")
        return original(path, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", no_space)
        trial.status(_outcome(seq=trial.seq))
    assert trial.board._tx_paused and not trial.credits and len(trial.sends) == 1
    assert not stage.exists()
    assert len(trial.receipts) == 2
    pending = trial.board._pending_dispense
    if opened:
        assert len(opened) == 1 and pending.dispense_save_failed
    trial.board._block_dispatch_for_disconnect()
    model, em = _open(trial.factory, trial.em)
    with pytest.raises(ValueError, match="conflicting"):
        trial.capture(em).replay()
    if em.get_execution_resume_eligibility().get("review_dispense"):
        assert snapshot(em) == before
        assert Controller.review_interrupted_dispense(_fake_controller(model), em, lambda _: True)
        model, em = _reload(trial.factory, em)
        _, saved, wells = snapshot(em).decode()
        added = wells[trial.wid]["reagents"][trial.sid]["added_droplets"]
        left = model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid)
        if (added, left, len(saved.reviews)) == (6, 4, 1):
            raise ReopenedConflict(f"6 then 10. Stage attempts {len(opened)}. Review credited 6 with 4 left")
        pytest.fail("Contradictory evidence reached approval")
    assert not em.execution_recovery_report()["review_intent"]
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("Conflict offered for review"))
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0


class SentAfterConflict(AssertionError):
    """The next dispense left after both contradicting callbacks were handled."""


@pytest.mark.parametrize("second", [
    "same", "other_session",
    pytest.param("different", marks=pytest.mark.xfail(
        strict=True, raises=SentAfterConflict, reason="HIL-6B buffered conflict after retirement")),
])
def test_retired_result_followed_by_buffered_status(trial, second):
    # Both frames are already stamped by the reader when Qt delivers the first.
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    full = _outcome(seq=trial.seq)
    conflict = _outcome(seq=trial.seq, counts=(6,) * 4, reason=2)
    first = _terminal(full, seq=trial.seq, completed=trial.seq)
    last = _terminal(full if second == "same" else conflict, seq=trial.seq, completed=trial.seq)
    if second == "other_session":
        last = _terminal(_outcome(session=122, seq=trial.seq, counts=(6,) * 4, reason=2),
                         session=122, seq=trial.seq, completed=trial.seq)
    for frame in (first, last):
        reader.stamp_frame(frame, "status")
    board.update_status(first)
    assert len(trial.sends) == 1 and not board._reader_dispatch_ready()
    board.update_status(last)
    assert reader.receive_snapshot()["processed_count"] == 2
    if second != "different":
        assert trial.credits == [(trial.wid, trial.sid, 10)] and len(trial.sends) == 2
        return
    if len(trial.sends) == 2:
        _, doc, wells = snapshot(trial.em).decode()
        following, = doc.intents
        assert following.well_id != trial.wid
        assert trial.sends[1][0] == mfr.build_frame(
            0x22, following.command_seq32, p1=10, p2=0, p3=123)
        assert wells[trial.wid]["reagents"][trial.sid]["added_droplets"] == 10
        raise SentAfterConflict("Second DISPENSE sent after buffered 10/6 reports for A1")
    assert len(trial.sends) == 1 and (board._tx_paused or board._transport_fault_report)
