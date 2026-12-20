"""Boundary probes for the integrated HIL-6 fixes. Only synthetic traffic and files."""

import errno
import json
import os
from pathlib import Path
from time import perf_counter_ns

import pytest

import Machine_FreeRTOS as mfr
import Model as app
import test_execution_pass_start_cache as setup
from Controller import Controller
from test_execution_dispense_recovery import _fake_controller, _open
from test_execution_two_stock_workflow import _reload
from test_hil_reliability import hello
from test_hil_tracked_array import ArrayTrial, snapshot, trial
from test_regulator_motion_recovery import machine, _outcome, _terminal


@pytest.mark.parametrize("ack", ["accepted", "duplicate"])
@pytest.mark.parametrize("status_first", [False, True])
def test_clear_cannot_rewind_an_acknowledged_command(machine, ack, status_first, request):
    hello(machine)
    machine._start_ack_wait = mfr.Machine._start_ack_wait.__get__(machine)
    request.addfinalizer(machine._cancel_pending_acks)
    machine.reader = reader = mfr.SerialReader(machine.ser)

    def deliver(status):
        reader.stamp_frame(status, "status")
        machine.update_status(status)

    deliver(_terminal(seq=0, completed=0))
    old = machine.wait_ms(5000)
    assert old.command_number == 1 and old.status == "Sent"
    reply = {"ack_cmd": mfr.CMD_QUEUE_ACK, "seq32": 1, "seq8": 1, "ack_result": ack}
    reader.stamp_frame(reply, "ack")
    machine._on_any_ack(reply)
    assert old.status == "Accepted"
    if status_first:
        deliver(_terminal(seq=1, completed=0))
    assert machine.clear_command_queue()
    key = machine._ack_key(mfr.CLEAR_ACK, machine._pending_clear_request["seq32"], None)
    machine._ack_timeout_by_key(key)
    machine._write_frame.reset_mock()
    # This old MCU state arrives after Clear. The reader timestamp is fresh.
    deliver(_terminal(seq=0, completed=0))
    assert machine._tx_paused and machine._waiting_for_post_clear_status
    # Exercise both a locally queued request and one made after confirmation.
    fresh = machine.wait_ms(10) if status_first else None
    machine.pump_send_queue()
    machine._write_frame.assert_not_called()
    deliver(_terminal(seq=1, completed=0, Last_retired=1))
    fresh = fresh or machine.wait_ms(10)
    assert fresh.status == "Sent" and fresh.command_number == 2
    machine._write_frame.assert_called_once_with(fresh.frame)


@pytest.mark.parametrize("counter", ["Last_retired", "Last_completed", "Current_command", "Last_accepted"])
def test_success_with_inconsistent_retirement_cannot_yield_review(trial, counter):
    seq = trial.seq
    report = _terminal(_outcome(seq=seq), seq=seq, completed=seq, **{counter: seq - 1})
    trial.board.reader = reader = mfr.SerialReader(trial.board.ser)
    reader.stamp_frame(report, "status")
    trial.board.update_status(report)
    assert trial.board._transport_fault_report and not trial.credits and len(trial.sends) == 1
    assert "counters disagree" in trial.board._transport_fault_report["message"]
    trial.board._block_dispatch_for_disconnect()
    model, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.execution_recovery_report()["review_intent"]
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()


@pytest.mark.parametrize("age", [1, 2, 3])
def test_delayed_contradiction_after_additional_dispatches(
        experiment_model_factory, machine, monkeypatch, tmp_path, age):
    configure = setup._configure_design

    def four_wells(em):
        configure(em)
        em.set_metadata(replicates=4)
        assert em.optimize_stock_solutions()["best"]
        em.generate_experiment()
        em.save_experiment()

    with monkeypatch.context() as patch:
        patch.setattr(setup, "_configure_design", four_wells)
        run = ArrayTrial(experiment_model_factory, machine)
    machine.reader = reader = mfr.SerialReader(machine.ser)

    def deliver(status):
        reader.stamp_frame(status, "status")
        machine.update_status(status)

    for i in range(age):
        seq = machine._pending_dispense.command_number
        if i:
            machine._on_queue_ack(seq, {"ack_result": "accepted"})
        deliver(_terminal(_outcome(seq=seq), seq=seq, completed=seq))
        assert len(run.credits) == i + 1 and len(run.sends) == i + 2
    before = snapshot(run.em)
    deliver(_terminal(_outcome(seq=run.seq, counts=(6,) * 4, reason=2),
                      seq=run.seq, completed=run.seq))
    assert len(run.credits) == age and len(run.sends) == age + 1
    _, reopened = _open(run.factory, run.em)
    report = reopened.execution_recovery_report()
    first, = [r for r in report["deliveries"] if (r["well"], r["stock"]) == (run.wid, run.sid)]
    assert first["saved"] == 10
    assert not reopened.get_execution_resume_eligibility()["can_activate_runtime"]
    # The documented comparison window covers only the most recent verified
    # dispense. Record the limit without requiring future versions to ignore it.
    disputed = first["credited"] == 0 and first["state"] == "uncertain"
    if age == 1 or disputed:
        assert disputed and machine._transport_fault_report and machine._tx_paused
        assert first["outstanding"] is None
    else:
        assert snapshot(reopened) == before and first["credited"] == 10
    (tmp_path / "late_receipt.json").write_text(json.dumps({
        "verified_commands": age, "disputed": disputed, "saved": first["saved"],
        "credited": first["credited"], "fault": bool(machine._transport_fault_report),
    }), encoding="utf-8")


@pytest.mark.parametrize("no_space", [False, True])
def test_later_contradiction_after_retired_partial(trial, monkeypatch, no_space):
    # Unlike B2, the very first status has retired the command. There is no
    # backlog and the contradictory report arrives in a separate reader turn.
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    seq = trial.seq
    partial = _terminal(_outcome(seq=seq, counts=(6,) * 4, reason=2), seq=seq,
                        completed=seq - 1, Last_retired=seq)
    reader.stamp_frame(partial, "status")
    board.update_status(partial)
    before = snapshot(trial.em)
    _, doc, _ = before.decode()
    assert doc.state == "uncertain" and doc.intents[0].dispense.result.print_completed == 6
    stage = Path(trial.em.execution_resume_file_path).with_suffix(".conflict.json")
    attempts = []
    create = os.open

    def fail_creation(path, flags, *args, **kwargs):
        if Path(path) == stage and flags & os.O_CREAT:
            attempts.append(path)
            if no_space:
                raise OSError(errno.ENOSPC, "synthetic late storage failure")
        return create(path, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", fail_creation)
        late = _terminal(_outcome(seq=seq), seq=seq, completed=seq)
        reader.stamp_frame(late, "status")
        board.update_status(late)
    assert len(attempts) == 1 and board._tx_paused
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    assert len(trial.sends) == 1 and not trial.credits
    board._block_dispatch_for_disconnect()
    model, em = _open(trial.factory, trial.em)
    if no_space:
        assert snapshot(em) == before and not stage.exists()
    else:
        _, saved, _ = snapshot(em).decode()
        assert saved.intents[0].dispense.conflicting
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.execution_recovery_report()["review_intent"]
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("Dispute offered for approval"))


def _later_idle(trial):
    """A real later non-dispense send, matching ACK, then synchronized idle."""
    board, seq = trial.board, trial.seq + 1
    board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)
    try:
        wait = board.wait_ms(10)
        assert wait.command_number == seq and wait.status == "Sent"
        ack = {"ack_cmd": mfr.CMD_QUEUE_ACK, "seq32": seq, "seq8": seq & 255,
               "ack_result": "accepted"}
        board.reader.stamp_frame(ack, "ack")
        board._on_any_ack(ack)
        assert wait.status == "Accepted"
        assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
        for _ in range(2):  # a repeated idle must not retry a failed release
            idle = _terminal(seq=seq, completed=seq)
            board.reader.stamp_frame(idle, "status")
            board.update_status(idle)
        assert wait.status == "Completed"
    finally:
        board._cancel_pending_acks()


def test_local_disconnect_cannot_release_a_retired_partial(trial):
    board, seq = trial.board, trial.seq
    board.reader = reader = mfr.SerialReader(board.ser)
    status = _terminal(_outcome(seq=seq, counts=(6,) * 4, reason=2), seq=seq,
                       Last_retired=seq, completed=seq - 1)
    reader.stamp_frame(status, "status")
    board.update_status(status)
    before = snapshot(trial.em)
    board._block_dispatch_for_disconnect()
    board._block_dispatch_for_disconnect()
    _, em = _open(trial.factory, trial.em)
    assert snapshot(em) == before
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("fail_at", [1, 2, 3, None], ids=["observation", "hold", "release", "clean"])
def test_restart_across_partial_checkpoint_replacements(trial, monkeypatch, fail_at):
    """Stop an actual filesystem replacement, then reopen without the live owner."""
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    seq = trial.seq
    status = _terminal(_outcome(seq=seq, counts=(6,) * 4, reason=2), seq=seq,
                       Last_retired=seq, completed=seq - 1)
    path = Path(trial.em.execution_resume_file_path)
    original = os.replace
    attempts = []

    def replace(src, dst):
        if Path(dst) == path:
            attempts.append(path.read_bytes())
            if len(attempts) == fail_at:
                raise OSError(errno.EIO, "synthetic checkpoint replacement failure")
        return original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", replace)
        assert board.clear_command_queue()
        board._on_clear_ack()
        reader.stamp_frame(status, "status")
        board.update_status(status)
        if fail_at not in (1, 2):
            # A crash here must leave the observed six on hold, even after retirement.
            _, reopened = _open(trial.factory, trial.em)
            _, held, _ = snapshot(reopened).decode()
            assert held.state == "uncertain"
            assert held.intents[0].dispense.result.print_completed == 6
            assert not reopened.get_execution_resume_eligibility().get("review_dispense")
            assert len(attempts) == 2
            _later_idle(trial)
            assert len(attempts) == 3
        board._block_dispatch_for_disconnect()
        board._block_dispatch_for_disconnect()  # Shutdown completion must not retry a lost write.
    assert len(attempts) == (fail_at or 3)
    assert board._tx_paused and not trial.credits and len(trial.sends) == 1
    model, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    ctrl = _fake_controller(model)
    if fail_at:
        assert path.read_bytes() == attempts[-1]
        assert not em.get_execution_resume_eligibility().get("review_dispense")
        with pytest.raises(RuntimeError):
            Controller.review_interrupted_dispense(ctrl, em, lambda _: pytest.fail("Unexpected review"))
        return
    before = snapshot(em)
    assert not Controller.review_interrupted_dispense(ctrl, em, lambda _: False)
    assert snapshot(em) == before
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    model, em = _reload(trial.factory, em)
    _, approved, wells = snapshot(em).decode()
    assert len(approved.reviews) == 1
    assert wells[trial.wid]["reagents"][trial.sid]["added_droplets"] == 6
    assert model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid) == 4
    assert not em.get_execution_resume_eligibility().get("review_dispense")


@pytest.mark.parametrize("last", ["matching", "conflict", "incomplete"])
def test_clear_must_drain_reader_before_releasing_a_partial(trial, last):
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    seq = trial.seq

    def status(full=False):
        receipt = _outcome(seq=seq) if full else _outcome(seq=seq, counts=(6,) * 4, reason=2)
        frame = _terminal(receipt, seq=seq, Last_retired=seq, completed=seq if full else seq-1)
        reader.stamp_frame(frame, "status")
        return frame

    board.update_status(status())
    assert board.clear_command_queue()
    board._on_clear_ack()
    confirmation = status()
    trailing = status(last == "conflict")
    board.update_status(confirmation)
    _, held = _open(trial.factory, trial.em)
    assert not held.get_execution_resume_eligibility().get("review_dispense")
    if last == "incomplete":
        board._block_dispatch_for_disconnect(error=True)
    else:
        board.update_status(trailing)
    _, em = _open(trial.factory, trial.em)
    # The old sequence is still capable of producing a contrary receipt.
    # This pre-Clear interruption has also raised a transport fault.
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    if last == "matching":
        _, saved, _ = snapshot(em).decode()
        assert saved.state == "uncertain"
        assert saved.intents[0].dispense.result.print_completed == 6
        assert not saved.intents[0].dispense.conflicting
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    assert not trial.credits and len(trial.sends) == 1
    if last == "conflict":
        _, doc, _ = snapshot(em).decode()
        assert doc.intents[0].dispense.conflicting


@pytest.mark.parametrize("buffered", [False, True])
def test_checkpoint_work_through_following_dispatch(trial, monkeypatch, tmp_path, buffered):
    writes = []
    save = app.save_execution_resume

    def measure(path, doc):
        start = perf_counter_ns()
        save(path, doc)
        writes.append({"elapsed_us": (perf_counter_ns() - start) // 1000, "state": doc.state})

    monkeypatch.setattr(app, "save_execution_resume", measure)
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    frames = [_terminal(_outcome(seq=trial.seq), seq=trial.seq, completed=trial.seq)
              for _ in range(2 if buffered else 1)]
    for frame in frames:
        reader.stamp_frame(frame, "status")
    start = perf_counter_ns()
    for frame in frames:
        board.update_status(frame)
    elapsed = (perf_counter_ns() - start) // 1000
    assert writes and len(trial.sends) == 2
    assert trial.credits == [(trial.wid, trial.sid, 10)]
    _, doc, wells = trial.sends[1][1].decode()
    assert wells[trial.wid]["reagents"][trial.sid]["added_droplets"] == 10
    assert doc.last_dispense.command_seq32 == trial.seq
    (tmp_path / "checkpoint_work.json").write_text(json.dumps({
        "buffered": buffered, "writes": writes, "callback_us": elapsed,
    }), encoding="utf-8")
