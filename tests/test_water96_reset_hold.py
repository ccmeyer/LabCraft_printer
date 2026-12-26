"""A simulated board reset cannot settle or replay a Water96 command."""

import json
from unittest.mock import Mock

import pytest

from DispenseResult import DispenseResult
from hil_rack import deliver_status, machine
from rack_transfer_helpers import rack_app
from test_execution_dispense_recovery import _open
from test_hil_rack_array import start_water96_to_b6, water96_serial_run
from test_regulator_motion_recovery import _outcome, _terminal
from tools.qualification.hil.array_observer import snapshot


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("case", ["reset", "reset-between-valves"])
def test_reset_with_unverified_water96_dispense(water96_serial_run, tmp_path, experiment_model_factory, case):
    run = water96_serial_run
    ctrl, board = run.controller, run.board
    ctrl._reset_report_log_path = tmp_path / "reset.jsonl"
    board.reset_report_received.connect(ctrl.handle_reset_report)
    cmd = start_water96_to_b6(run)
    seq = cmd.command_number
    assert seq == run.last + 1
    updates = []
    board.status_updated.connect(updates.append)
    for total in (30, 32):
        deliver_status(board, _terminal(seq=seq, completed=run.last, drop_total=total, **run.position))
    board.status_updated.disconnect(updates.append)
    totals = [status["drop_total"] for status in updates if status["Current_command"] == seq]
    assert totals == [30, 32]
    assert cmd.status == "Executing"
    assert ctrl.get_array_run_state() == "running"
    sent = run.sent
    observations = ()
    if case == "reset-between-valves":
        # An unrelated receipt at this sequence cannot settle the active command.
        wrong = _outcome(seq=seq, session=456, requested=5, counts=(5,) * 4)
        deliver_status(board, _terminal(wrong, seq=seq, completed=run.last, drop_total=32))
        assert cmd.status == "Executing" and not cmd.dispense_result
        partial = _outcome(seq=seq, requested=5, counts=(3, 3, 2, 2), phase=18, reason=4)
        deliver_status(board, _terminal(partial, seq=seq, completed=run.last, Transport_paused=1))
        observations = (DispenseResult.decode(partial),)
    saved = snapshot(run.experiment)
    _, doc, progress = saved.decode()
    intent, = doc.intents
    assert (intent.well_id, intent.command_seq32, intent.dispense.session) == ("B6", seq, cmd.param3)
    assert intent.status == "pending"
    assert not doc.reviews and not intent.dispense.result
    assert intent.dispense.observations == observations
    assert {w: data["reagents"][intent.stock_id]["added_droplets"] for w, data in progress.items()} == {
        w: 5 if w.startswith("A") else 0 for w in progress}
    caps = board._transport_capabilities
    full = _outcome(seq=seq, session=cmd.param3, requested=5, counts=(5,) * 4)
    stale = _terminal(full, session=cmd.param3, seq=seq, completed=seq)
    board.reader.stamp_frame(stale, "status")
    assert run.sent == sent
    board._on_reset_report(dict(summary="Simulated watchdog reset.", reset_cause_name="iwdg"))
    assert ctrl.get_array_run_state() != "running" and not run.mm.motors_are_homed()
    assert board._pending_dispense is None and not run.queue
    assert run.sent == sent + ["HELLO"]
    session = board._regulator_session
    assert session and session != cmd.param3
    board.begin_log_thread = Mock(return_value=True)
    board._on_hello_ack({"capabilities": caps})
    board.update_status(stale)
    assert board.array_recovery_boundary() is None
    deliver_status(board, _terminal(session=session, seq=0, completed=0))
    assert board.array_recovery_boundary() == (session, 0)
    deliver_status(board, _terminal(full, session=cmd.param3, seq=seq, completed=seq))
    assert board.array_recovery_boundary() == (session, 0)
    assert snapshot(run.experiment) == saved and not cmd.dispense_verified

    model, reopened = _open(experiment_model_factory, run.experiment)
    info = reopened.get_execution_resume_eligibility()
    assert not info["can_activate_runtime"] and not info["can_start_hardware"]
    assert not info["can_resume_hardware"] and not info.get("review_dispense")
    assert ("between_valves" if observations else "No verified") in info["dispense_evidence"]
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    with pytest.raises(RuntimeError):
        reopened.review_interrupted_dispense(lambda _: pytest.fail("unsafe review"))
    # Route Start through the existing controller with the freshly opened experiment.
    ctrl.model.experiment_model = reopened
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert info["dispense_evidence"] in ctrl.error_occurred_signal.calls[-1][1]
    board.pump_send_queue()
    assert not run.queue and not ctrl.array_start_pending()
    board._block_dispatch_for_disconnect()
    board.disconnect_handler()
    assert run.sent == sent + ["HELLO"] and not run.queue and len(run.credits) == 6
    _, disconnected = _open(experiment_model_factory, reopened)
    assert disconnected.get_execution_resume_eligibility() == info
    assert snapshot(disconnected) == saved
    (tmp_path / f"water96-hold-{case}.json").write_text(json.dumps(dict(
        simulated=True, drop_totals=totals, well=intent.well_id, sequence=seq, old_session=cmd.param3, new_session=session,
        credits=len(run.credits), dispatches=len(run.dispatches), reason=info["dispense_evidence"])))
