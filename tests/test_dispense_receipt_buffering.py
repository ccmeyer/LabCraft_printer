"""HIL-6B callbacks delivered by the real reader wrapper with a mock port."""
import errno
from pathlib import Path

import pytest

import Machine_FreeRTOS as mfr
import ExecutionResumeStore as store
from test_dispense_receipt_conflict import FULL, SIX, assert_held, reopen_held, trial
from test_execution_dispense_recovery import _open
from test_regulator_motion_recovery import _terminal, _outcome, machine


@pytest.mark.parametrize("other", ["same", "different", "old", "failed"])
def test_buffered_retirement(trial, other):
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    first = _terminal(FULL)
    last = _terminal(SIX if other == "different" else FULL)
    if other == "old":
        last = _terminal(_outcome(session=122, counts=(6,) * 4, reason=2), session=122)
    for frame in (first, last):
        reader.stamp_frame(frame, "status")
    board.update_status(first)
    assert not trial.credits and len(trial.sends) == 1
    assert_held(trial, trial.em, expected=(10,))
    if other == "failed":
        reader.fail_delivery()
    board.update_status(last)
    if other == "different":
        assert board._transport_fault_report
        reopen_held(trial)
    elif other == "failed":
        reopen_held(trial, expected=(10,))
    else:
        assert trial.credits == [("A1", trial.sid, 10)] and len(trial.sends) == 2


@pytest.mark.parametrize("first, second, count", [(FULL, SIX, 10), (SIX, FULL, 6)])
@pytest.mark.parametrize("failure", ["create", "write", "none"])
def test_unsettled_pair_failure_boundaries(trial, monkeypatch, first, second, count, failure):
    trial.status(first, retired=False)
    assert_held(trial, trial.em, expected=(count,))
    path = Path(trial.em.execution_resume_file_path)
    stage = store.conflict_stage(path)
    original = store.os.open
    dump = store.json.dump
    seen = []

    def create(p, flags, *a, **kw):
        if Path(p) == stage and flags & store.os.O_CREAT:
            seen.append(p)
            if failure == "create":
                raise OSError(errno.ENOSPC, "no space")
        return original(p, flags, *a, **kw)

    def short(data, handle, **kwargs):
        if seen and failure == "write":
            handle.write("{")
            raise OSError(errno.ENOSPC, "short write")
        return dump(data, handle, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store.os, "open", create)
        patch.setattr(store.json, "dump", short)
        trial.status(second)
    assert len(seen) == 1 and not trial.credits and len(trial.sends) == 1
    if failure == "write":
        assert stage.read_bytes() == b"{"
        model = trial.factory()
        em = model.experiment_model
        assert not em.load_experiment(trial.em.experiment_file_path, trial.em.experiment_dir_path).valid
        with pytest.raises(RuntimeError):
            model.load_authoritative_execution_runtime()
    else:
        reopen_held(trial, expected=(count,) if failure == "create" else (count, 16 - count))


def test_late_contradiction_keeps_next_intent_and_quarantines_prior_credit(trial):
    trial.status(FULL)
    assert len(trial.sends) == 2
    trial.status(SIX)
    assert trial.board._transport_fault_report and trial.board._tx_paused
    _, em = _open(trial.factory, trial.em)
    report = em.execution_recovery_report()
    assert len(report["pending"]) == 2 and not report["review_intent"]
    row = next(r for r in report["deliveries"] if r["well"] == trial.wid and r["stock"] == trial.sid)
    assert row["state"] == "uncertain" and row["saved"] == 10
    assert row["credited"] == 0 and row["outstanding"] is None
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]


@pytest.mark.parametrize("second", [SIX, FULL], ids=["matching", "conflicting"])
def test_buffered_clear_keeps_the_binding_until_both_callbacks_return(trial, second):
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    assert board.clear_command_queue()
    board._on_clear_ack()
    first, last = _terminal(SIX), _terminal(second)
    for frame in (first, last):
        reader.stamp_frame(frame, "status")
    board.update_status(first)
    assert_held(trial, trial.em, expected=(6,))
    board.update_status(last)
    assert not trial.credits and len(trial.sends) == 1
    if second == SIX:
        assert not board._pending_dispense
        _, em = _open(trial.factory, trial.em)
        assert not em.get_execution_resume_eligibility().get("review_dispense")
        assert em.get_authoritative_execution_bundle().resume.state == "uncertain"
    else:
        reopen_held(trial, expected=(6, 10))
