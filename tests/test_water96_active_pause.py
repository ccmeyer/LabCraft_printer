"""Qt Pause dialog on a real tracked queue with an in-memory Water96 serial peer."""

import json
from pathlib import Path

import pytest

from hil_rack import PARK, deliver_status, machine, report_active_position
from rack_transfer_helpers import rack_app
from test_execution_dispense_recovery import _open
from test_hil_rack_array import water96_serial_run
from test_regulator_motion_recovery import _terminal
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.pass_capture import attach_capture
from tools.qualification.hil.water96_replay import replay_water96, verified_stop
from tools.virtual_workflows.page_drivers import ArrayDriver


def pause_during_dispense(run, array, well, pairs, *, stop=False):
    """Model paired timer completions, never partial credits or a partial terminal receipt."""
    if not run.queue or run.queue[0].command_type != "DISPENSE" or run.queue[0].kwargs["well_id"] != well:
        raise ValueError(f"Missed active dispense at {well}")
    cmd = run.queue[0]
    seq = cmd.command_number
    assert seq == run.last + 1 and cmd.frame == run.dispatches[-1][0]
    if type(pairs) is not int or not 0 < pairs < cmd.param1:
        raise ValueError("Expected a partially completed dispense")
    before = snapshot(run.experiment)
    _, doc, _ = before.decode()
    intent, = doc.intents
    assert (intent.well_id, intent.command_seq32, intent.status) == (well, seq, "pending")
    count = len(run.credits)
    total = sum(credit[2] for credit, _ in run.credits)
    sent = list(run.sent)
    observed = []
    run.board.status_updated.connect(observed.append)

    def report(done, paused, barrier=0):
        status = _terminal(seq=seq, completed=run.last, drop_total=total + done, **run.position,
                           Transport_paused=int(paused), Pause_after_seq32=barrier, Pause_watermark_reached=0)
        deliver_status(run.board, status)
        sample = observed[-1]
        assert sample["Current_command"] == seq and sample["Last_retired"] < seq
        assert sample["drop_total"] == total + done and sample["Transport_paused"] == int(paused)
        assert run.queue[0] is cmd and cmd.status == "Executing"
        assert len(run.credits) == count and snapshot(run.experiment) == before
        assert run.sent == sent

    report(0, False)
    report(pairs, False)
    array.choose_pause_action("Keep Paused")
    assert run.mm.paused
    sent.append("PAUSE")
    report(pairs, True)
    report(pairs, True)
    held = dict(well=well, sequence=seq, baseline=observed[0]["drop_total"], requested=cmd.param1,
                held_totals=[sample["drop_total"] for sample in observed if sample.get("Transport_paused")])
    assert held["held_totals"] == [held["baseline"] + pairs] * 2
    if stop:
        array.choose_pause_action("Finish Current Well and Stop")
        sent.append("PAUSE_AFTER_SEQ32")
        assert run.sent == sent
        sent.append("RESUME")
        report(pairs, True, seq)
    else:
        array.choose_pause_action("Resume Entire Array")
        assert not run.mm.paused
        sent.append("RESUME")
    report(pairs, False, seq if stop else 0)
    report(cmd.param1 - 1, False, seq if stop else 0)
    run.board.status_updated.disconnect(observed.append)
    run.retire(duplicate=not stop, watermark=stop)
    assert len(run.credits) == count + 1 and run.credits[-1][0] == (well, intent.stock_id, cmd.param1)
    assert run.tracked_dispatches()[-1][1].replay().observed.completion_credits == 1
    if stop:
        assert run.sent == sent + ["CLEAR_QUEUE"]
        run.board._on_clear_ack(seq=run.board._pending_clear_request["seq32"])
        run.report(Transport_paused=0, Pause_watermark_reached=0)
    else:
        assert run.sent == sent
        report_active_position(run.board, seq, run.position)
    return held


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("stop", [False, True], ids=["resume", "stop"])
def test_water96_active_pause(water96_serial_run, rack_app, tmp_path, request, monkeypatch,
                              experiment_model_factory, stop):
    run = water96_serial_run
    active = run.experiment.get_execution_plan_snapshot()
    trace = tmp_path / "active.jsonl"
    capture = attach_capture(run.controller, trace)
    request.addfinalizer(capture.close)
    run.controller.print_array(evap_plate_dock_confirmed=True)
    while run.queue and run.queue[0].kwargs.get("well_id") != "B6":
        run.retire()
    array = ArrayDriver(rack_app[0])
    # Bind the existing Qt Pause button and dialog to the serial controller for these clicks only.
    with monkeypatch.context() as patch:
        patch.setattr(array.view, "controller", run.controller)
        patch.setattr(array.view, "model", run.controller.model)
        with pytest.raises(ValueError, match="partially"):
            pause_during_dispense(run, array, "B6", 5)
        held = pause_during_dispense(run, array, "B6", 2, stop=stop)
        with pytest.raises(ValueError, match="Missed"):
            pause_during_dispense(run, array, "B6", 2)
    evidence = tmp_path / "active-pause.json"
    if stop:
        run.drain()
        state = run.controller.get_array_run_state()
        clear = run.controller.get_queue_clear_state()["state"]
        assert state == "resume_ready" and clear == "idle"
        assert not run.controller._soft_stop_clear_uncertain
        assert run.position == PARK
        assert len(run.dispatches) == len(run.credits) == 7
        _, reopened = _open(experiment_model_factory, run.experiment)
        assert verified_stop(reopened, active, 7)[1] == 7
        evidence.write_text(json.dumps(dict(simulated=True, **held, stopped_credits=len(run.credits),
                                            array_state=state, queue_clear=clear)))
        return
    while run.queue:
        run.retire()
    run.drain()
    assert run.controller.get_array_run_state() == "idle" and run.position == PARK
    capture.close()
    assert capture.error is None
    _, reopened = _open(experiment_model_factory, run.experiment)
    result = replay_water96(trace, Path(reopened.experiment_dir_path))
    assert result["pauses"] == result["resumes"] == 1
    assert len(run.dispatches) == len(run.credits) == result["credits"] == 96
    assert result["total_droplets"] == 480 and result["droplets"]["B6"] == 5
    evidence.write_text(json.dumps(dict(simulated=True, **held, **result)))
