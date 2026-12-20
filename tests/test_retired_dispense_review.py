"""Reader turns, checkpoint failures and explicit review on disposable plates."""
import errno
import os
from pathlib import Path

import pytest

import ExecutionResumeStore as store
import Machine_FreeRTOS as mfr
from Controller import Controller
from test_dispense_receipt_conflict import FULL, SIX, trial
from test_execution_dispense_recovery import _fake_controller, _open
from test_regulator_motion_recovery import _terminal, machine


@pytest.fixture
def send(trial):
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)

    def deliver(raw, **counters):
        seq = trial.seq
        status = _terminal(raw, seq=seq, completed=seq if raw == FULL else seq - 1,
                           Last_retired=seq)
        status.update(counters)
        reader.stamp_frame(status, "status")
        board.update_status(status)

    return deliver


def assert_blocked(trial):
    model, em = _open(trial.factory, trial.em)
    eligibility = em.get_execution_resume_eligibility()
    assert not eligibility["can_activate_runtime"] and not eligibility.get("review_dispense")
    assert not em.execution_recovery_report()["review_intent"]
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("approval offered"))
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    return em.get_authoritative_execution_bundle().resume


@pytest.mark.parametrize("no_space", [False, True])
@pytest.mark.parametrize("first, second", [(SIX, FULL), (FULL, SIX)], ids=["partial-first", "full-first"])
def test_late_conflict_across_reader_turns(trial, send, monkeypatch, no_space, first, second):
    send(first)
    path = Path(trial.em.execution_resume_file_path)
    before = path.read_bytes()
    saved = store.load_execution_resume(path)
    intent = saved.last_dispense if first == FULL else saved.intents[0]
    assert intent.dispense.result == mfr.DispenseResult.decode(first)
    stage = store.conflict_stage(path)
    attempts = []
    create = os.open

    def fail_creation(p, flags, *args, **kwargs):
        if Path(p) == stage and flags & os.O_CREAT:
            attempts.append(p)
            if no_space:
                raise OSError(errno.ENOSPC, "no space")
        return create(p, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", fail_creation)
        send(second)
        send(first)
        assert trial.board._tx_paused
        assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
        trial.board._block_dispatch_for_disconnect()
    assert len(attempts) == 1
    assert len(trial.sends) == 1 + int(first == FULL)
    assert len(trial.credits) == int(first == FULL)
    doc = assert_blocked(trial)
    if no_space:
        assert path.read_bytes() == before
    else:
        assert doc.intents[0].dispense.observations == tuple(
            map(mfr.DispenseResult.decode, (first, second)))


@pytest.mark.parametrize("mode", ["crash", "backlog", "delivery_failure", "storage", "stale",
                                  "clean", "duplicate", "clear", "error", "partial_frame",
                                  "reader_removed", "reader_changed"])
def test_retired_six_requires_closed_observation_and_one_decision(trial, send, monkeypatch, mode):
    board = trial.board
    send(SIX)
    assert not trial.credits and len(trial.sends) == 1
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    if mode == "crash":
        assert_blocked(trial)
        return
    if mode == "backlog":
        board.reader.stamp_frame(_terminal(FULL), "status")
    elif mode == "partial_frame":
        board.reader._receive_state["buffered_bytes"] = 3
    elif mode == "reader_removed":
        board.reader = None
    elif mode == "reader_changed":
        board.reader = mfr.SerialReader(board.ser)
        board.reader._record_valid_frame("status")
        board.reader.complete_frame(1)
    elif mode == "delivery_failure":
        board.reader.fail_delivery()
    elif mode == "storage":
        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "all writes fail")
        monkeypatch.setattr(trial.em, "_save_active_execution_resume", full)
    elif mode == "stale":
        trial.em._invalidate_authoritative_runtime_session()
    elif mode == "duplicate":
        send(SIX)
    elif mode == "clear":
        assert board.clear_command_queue()
        board._on_clear_ack()
        send(SIX)
    if mode != "clear":
        board._block_dispatch_for_disconnect(error=mode == "error")
    if mode not in ("clean", "duplicate", "clear"):
        assert_blocked(trial)
        return
    model, em = _open(trial.factory, trial.em)
    assert em.get_execution_resume_eligibility()["review_dispense"]
    ctrl = _fake_controller(model)
    assert not Controller.review_interrupted_dispense(ctrl, em, lambda _: False)
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    _, em = _open(trial.factory, em)
    report = em.execution_recovery_report()
    row, = [r for r in report["deliveries"] if (r["well"], r["stock"]) == (trial.wid, trial.sid)]
    assert (row["credited"], row["outstanding"]) == (6, 4)
    assert not report["review_intent"] and not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("mode", ["reader_completed", "direct_cancelled", "reader_cancelled"])
def test_failed_storage_cannot_expose_prior_review_even_during_shutdown(trial, send, mode, monkeypatch):
    if mode == "direct_cancelled":
        reader, trial.board.reader = trial.board.reader, None
        trial.board.update_status(_terminal(SIX, Last_retired=trial.seq, completed=trial.seq - 1))
        trial.board.reader = reader
    else:
        send(SIX, Last_completed=trial.seq if mode == "reader_completed" else trial.seq - 1)
    doc = assert_blocked(trial)
    assert doc.intents[0].dispense.result.print_completed == 6
    attempts = []

    def offline(update):
        attempts.append(update)
        raise OSError(errno.EIO, "volume unavailable")

    monkeypatch.setattr(trial.em, "_save_active_execution_resume", offline)
    send(FULL)
    trial.board._block_dispatch_for_disconnect()
    assert len(attempts) == 1 and attempts[0].intents[0].dispense.conflicting
    assert assert_blocked(trial) == doc
    assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("counter", ["Last_retired", "Last_completed", "Current_command", "Last_accepted"])
@pytest.mark.parametrize("stamped", [True, False])
def test_wrong_retirement_cannot_be_reviewed(trial, send, counter, stamped):
    if stamped:
        send(FULL, **{counter: trial.seq - 1})
    else:
        trial.board.reader = None
        trial.board.update_status(_terminal(FULL, **{counter: trial.seq - 1}))
    assert "counters disagree" in trial.board._transport_fault_report["message"]
    assert not trial.credits and len(trial.sends) == 1
    trial.board._block_dispatch_for_disconnect()
    assert_blocked(trial)
