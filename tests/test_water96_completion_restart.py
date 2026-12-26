"""Interrupt the host's write sequence after a successful tracked B6 receipt."""

import json

import pytest

from ExecutionResumeStore import load_execution_resume
from hil_rack import machine
from rack_transfer_helpers import rack_app
from test_execution_dispense_recovery import _open
from test_execution_two_stock_workflow import _files
from test_hil_rack_array import start_water96_to_b6, water96_serial_run


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("cut", ["before-progress", "after-progress", "after-checkpoint"])
def test_water96_completion_restart(water96_serial_run, experiment_model_factory, monkeypatch, tmp_path, cut):
    run = water96_serial_run
    cmd = start_water96_to_b6(run)
    experiment = run.experiment
    complete = experiment.complete_execution_print_intent
    interrupted = []

    def interrupt(*args, **kwargs):
        if cut == "after-checkpoint":
            complete(*args, **kwargs)
        interrupted.append(cut)
        raise OSError(f"Interrupted at {cut}")

    # Exercise the controller's own error handling. Never reconstruct a checkpoint.
    target = "_write_progress_payload" if cut == "before-progress" else "complete_execution_print_intent"
    sent = run.sent
    with monkeypatch.context() as patch:
        patch.setattr(experiment, target, interrupt)
        run.retire(duplicate=True)
    assert interrupted == [cut]
    # The host disappears before the abort's queue-clear acknowledgement.
    # First prove the application itself prevented another dispense.
    assert experiment.get_execution_plan_sync_error() == f"Interrupted at {cut}"
    assert run.controller._array_context["finalize_reason"] == "hard_abort"
    assert run.controller.get_queue_clear_state()["state"] == "pending"
    run.board.pump_send_queue()
    assert run.sent == sent + ["CLEAR_QUEUE"]
    assert run.board._pending_dispense is None and not run.queue
    assert len(run.dispatches) == 7 and len(run.credits) == 6
    run.board._block_dispatch_for_disconnect()

    original = _files(experiment)
    model, reopened = _open(experiment_model_factory, experiment)
    report = reopened.execution_recovery_report()
    checkpoint = load_execution_resume(reopened.execution_resume_file_path)
    rows = {row["well"]: row for row in report["deliveries"]}
    assert len(rows) == 96
    assert all(rows[f"A{i}"]["saved"] == 5 for i in range(1, 7))
    well = rows["B6"]
    assert well["saved"] == (0 if cut == "before-progress" else 5)
    assert sum(r["saved"] for r in rows.values()) == 30 + well["saved"]
    assert not report["decisions"] and not report["review_intent"]
    assert _files(reopened) == original
    if cut == "after-checkpoint":
        assert report["status"] == "ready_to_resume"
        assert not checkpoint.intents
        receipt = checkpoint.last_dispense
        assert well["outstanding"] == 0 and report["completed_wells"] == 7
        model.load_authoritative_execution_runtime()
        assert model.well_plate.get_well("B6").get_remaining_droplets(well["stock"]) == 0
        assert model.well_plate.get_well("B5").get_remaining_droplets(well["stock"]) == 5
        before_retry = _files(reopened)
        with pytest.raises(RuntimeError, match="outstanding work"):
            reopened.begin_execution_print_intent(well_id="B6", stock_id=well["stock"],
                                                  commanded_droplets=5, printer_head_id=well["head"])
        assert _files(reopened) == before_retry
    else:
        assert report["status"] == "blocked_uncertain_checkpoint"
        receipt, = checkpoint.intents
        assert well["state"] == "uncertain" and well["outstanding"] is None
        with pytest.raises(RuntimeError, match="uncertain"):
            model.load_authoritative_execution_runtime()
        with pytest.raises(RuntimeError, match="Reload the experiment"):
            reopened.review_interrupted_dispense(lambda _: pytest.fail("Unsettled credit offered for review"))
        assert _files(reopened) == original
    assert (receipt.well_id, receipt.command_seq32, receipt.dispense.session) == ("B6", cmd.command_number, cmd.param3)
    assert receipt.dispense.result.success and receipt.dispense.result.print_completed == 5
    assert len(run.dispatches) == 7
    (tmp_path / f"water96-completion-{cut}.json").write_text(json.dumps(dict(
        simulated=True, cut=cut, well=well["well"], sequence=cmd.command_number,
        after_failure=run.sent[len(sent):], saved=well["saved"],
        outstanding=well["outstanding"], status=report["status"])))
