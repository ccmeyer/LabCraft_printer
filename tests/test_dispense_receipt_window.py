"""Limits of the in-session comparison and cost of normal dispatch (no hardware)."""
import pytest

import Machine_FreeRTOS as mfr
import Model as app
import test_execution_pass_start_cache as setup
from ExecutionResumeStore import load_execution_resume
from test_dispense_receipt_conflict import ArrayTrial, FULL, SIX, trial
from test_execution_dispense_recovery import _open
from test_regulator_motion_recovery import _outcome, _terminal, machine


@pytest.mark.parametrize("verified", [1, 2, 3])
def test_first_receipt_after_later_dispatches(experiment_model_factory, machine, monkeypatch, verified):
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

    def deliver(frame):
        reader.stamp_frame(frame, "status")
        machine.update_status(frame)

    for i in range(verified):
        seq = machine._pending_dispense.command_number
        if i:
            machine._on_queue_ack(seq, {"ack_result": "accepted"})
        deliver(_terminal(_outcome(seq=seq), seq=seq, completed=seq))
        assert len(run.credits) == i + 1 and len(run.sends) == i + 2
    before = load_execution_resume(run.em.execution_resume_file_path)
    deliver(_terminal(SIX, seq=run.seq, completed=run.seq))
    assert len(run.credits) == verified and len(run.sends) == verified + 1
    _, em = _open(run.factory, run.em)
    report = em.execution_recovery_report()
    row, = [r for r in report["deliveries"] if (r["well"], r["stock"]) == (run.wid, run.sid)]
    assert row["saved"] == 10 and not report["review_intent"]
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    # A synthetic replay can exceed the documented comparison window.
    # A future wider window must still quarantine the historical credit.
    if verified == 1 or row["state"] == "uncertain":
        assert machine._transport_fault_report and machine._tx_paused
        assert row["credited"] == 0 and row["outstanding"] is None
    else:
        assert row["credited"] == 10 and em.get_authoritative_execution_bundle().resume == before


@pytest.mark.parametrize("copies", [1, 2])
def test_checkpoint_work_through_next_dispatch(trial, monkeypatch, copies):
    writes = []
    save = app.save_execution_resume

    def observe(path, doc):
        save(path, doc)
        writes.append(doc)

    monkeypatch.setattr(app, "save_execution_resume", observe)
    board = trial.board
    board.reader = reader = mfr.SerialReader(board.ser)
    frames = [_terminal(FULL) for _ in range(copies)]
    for frame in frames:
        reader.stamp_frame(frame, "status")
    for frame in frames:
        board.update_status(frame)
    assert trial.credits == [(trial.wid, trial.sid, 10)] and len(trial.sends) == 2
    assert 0 < len(writes) <= 5
    assert writes[-1].last_dispense.command_seq32 == trial.seq
    assert writes[-1].intents[0].command_seq32 == board._pending_dispense.command_number
