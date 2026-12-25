"""Second-stock receipt recovery after prior credits, on a memory-only peer."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import capture_rack, machine
from test_array_positioning import launch_for_stock
from test_execution_dispense_recovery import _open
from test_execution_two_stock_workflow import _reload
from tests.fakes.fake_serial import FakeSerialMain
from two_pass_helpers import finish_pass, install_second_head, interrupted_second_stock, start_pass
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import expected_frame


def _restart(model, first, second, profile, directory, request, *, session):
    """A fresh host/peer at a trusted idle boundary, with both heads in their slots."""
    directory.mkdir()
    wire = FakeSerialMain()
    board = mfr.Machine(SimpleNamespace(), profile=profile, black_box_log_dir=directory)
    request.addfinalizer(board._stop_mcu_response_watchdog)
    request.addfinalizer(board.stop_execution_timer)
    request.addfinalizer(board._regulator_timer.stop)
    board._transport_ready = True
    board._transport_capabilities = mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION
    board._regulator_session = 123  # launch_for_stock's initial synthetic status
    board._start_ack_wait = Mock()
    board._awaiting_first_status_after_hello = False
    board.command_queue.command_number = 40
    board.ser = wire
    ctrl = launch_for_stock(model, board, first)
    board._regulator_session = session
    peer = capture_rack(ctrl, wire, directory, request)
    model.rack_model = peer.rack
    ctrl.model.validate_dispense_review_rack = model.validate_dispense_review_rack
    head, pick_up = install_second_head(peer, second)
    head.current_volume = head.target_droplet_volume = 9.0
    assert board.array_recovery_boundary() == (session, 40)
    return peer, pick_up


def _interrupted_checkpoint(run, first, second, before, intent):
    plan, checkpoint, progress = snapshot(run.experiment).decode()
    assert progress == before.decode()[2]
    assert plan.state.value == "active" and len(checkpoint.intents) == 1
    saved, = checkpoint.intents
    assert saved.intent_id == intent.intent_id
    assert checkpoint.last_dispense == before.decode()[1].last_dispense
    assert checkpoint.last_dispense.stock_id == second.stock_id and checkpoint.last_dispense.well_id != intent.well_id
    assert all(row["reagents"][first.stock_id]["added_droplets"] == 1 for row in progress.values())
    assert {well: row["reagents"][second.stock_id]["added_droplets"] for well, row in progress.items()} == {
        well: 2 if well == checkpoint.last_dispense.well_id else 0 for well in progress}
    return checkpoint, saved


def test_verified_partial_second_pass_review_and_explicit_retry(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request):
    run, first, second, before, intent = interrupted_second_stock(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request)
    checkpoint, saved = _interrupted_checkpoint(run, first, second, before, intent)
    result = saved.dispense.result
    assert (result.requested, result.print_completed, result.refuel_completed, result.phase) == (2, 1, 1, "boundary")
    assert not saved.dispense.observations and not checkpoint.reviews
    assert run.experiment.get_execution_resume_eligibility()["review_dispense"]

    run.board._block_dispatch_for_disconnect()
    model, em = _open(experiment_model_factory, run.experiment)
    review_peer, _ = _restart(model, first, second, machine.profile, tmp_path / "review", request, session=456)
    ctrl = review_peer.controller
    held = snapshot(em)
    assert held == snapshot(run.experiment)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    (title, reason), = ctrl.error_occurred_signal.calls
    assert title == "Print Array Unavailable"
    assert intent.well_id in reason and second.stock_id in reason and result.summary() in reason
    assert "credits remain saved" in reason and "Printing is blocked" in reason
    assert "homing" in reason and "Recovery and History" in reason
    assert snapshot(em) == held and not review_peer.wire.writes

    def decide(approved):
        def confirm(candidate):
            assert candidate == saved
            return approved
        assert ctrl.review_interrupted_dispense(em, confirm) is approved
        assert not review_peer.wire.writes and not review_peer.queue

    decide(False)
    assert snapshot(em) == held
    decide(True)
    saved_after_review = snapshot(em)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    title, reason = ctrl.error_occurred_signal.calls[-1]
    assert title == "Print Array Unavailable" and "Load Experiment" in reason
    assert "saved progress" in reason
    with pytest.raises(RuntimeError):
        ctrl.review_interrupted_dispense(em, lambda _: pytest.fail("offered a duplicate review"))
    assert snapshot(em) == saved_after_review and not review_peer.wire.writes

    loaded, em = _reload(experiment_model_factory, em)
    assert snapshot(em) == saved_after_review
    plan, approved, progress = saved_after_review.decode()
    review, = approved.reviews
    assert plan == before.decode()[0] and approved.session_id == checkpoint.session_id
    assert (review.intent, review.added) == (saved, 1)
    assert not approved.intents and approved.last_dispense == checkpoint.last_dispense
    expected = deepcopy(before.decode()[2])
    expected[intent.well_id]["reagents"][second.stock_id]["added_droplets"] = 1
    assert progress == expected
    assert loaded.well_plate.get_well(intent.well_id).get_remaining_droplets(second.stock_id) == 1

    peer, pick_up = _restart(loaded, first, second, machine.profile, tmp_path / "resumed", request, session=789)
    pick_up()
    peer.drain()
    assert not peer.dispatches and snapshot(em) == saved_after_review
    start_pass(peer)
    while not peer.dispatches:
        peer.retire()
    (frame, sent), = peer.dispatches
    sent_plan, sent_checkpoint, sent_progress = sent.decode()
    retry, = sent_checkpoint.intents
    assert sent_plan == plan and sent_progress == expected and sent_checkpoint.reviews == approved.reviews
    assert retry.intent_id != intent.intent_id and retry.baseline_added == 1
    assert (retry.well_id, retry.stock_id, retry.commanded_droplets) == (intent.well_id, second.stock_id, 1)
    assert (retry.dispense.printer_head_id, retry.dispense.calibration_record_key, retry.dispense.session) == (
        saved.dispense.printer_head_id, saved.dispense.calibration_record_key, 789)
    assert frame == expected_frame("DISPENSE", retry.command_seq32, 1, 20, 789)

    finish_pass(peer)
    assert len(peer.dispatches) == len(peer.credits) == 23
    assert peer.credits[0][0] == (intent.well_id, second.stock_id, 1)
    assert all(sid == second.stock_id and count == 2 and well != checkpoint.last_dispense.well_id
               for (well, sid, count), _ in peer.credits[1:])
    _, reopened = _open(experiment_model_factory, em)
    final, _, progress = snapshot(reopened).decode()
    assert final.state.value == "completed" and len(progress) == 24
    assert all(row["reagents"][first.stock_id]["added_droplets"] == 1
               and row["reagents"][second.stock_id]["added_droplets"] == 2 for row in progress.values())


@pytest.mark.parametrize("mode", ["missing", "conflict"])
def test_unverified_second_pass_stays_blocked_after_restart(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, mode):
    run, first, second, before, intent = interrupted_second_stock(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, mode=mode)
    checkpoint, saved = _interrupted_checkpoint(run, first, second, before, intent)
    assert saved.dispense.result is None
    assert tuple(o.print_completed for o in saved.dispense.observations) == ((1, 2) if mode == "conflict" else ())
    assert not checkpoint.reviews and not saved.can_credit
    run.board._block_dispatch_for_disconnect()
    model, em = _open(experiment_model_factory, run.experiment)
    held = snapshot(em)
    assert held == snapshot(run.experiment)
    eligibility = em.get_execution_resume_eligibility()
    assert eligibility["status"] == (
        "blocked_uncertain_checkpoint" if mode == "conflict" else "blocked_ambiguous_intent")
    assert not any(eligibility.get(key) for key in (
        "review_dispense", "can_activate_runtime", "can_resume_hardware", "can_start_hardware"))
    report = em.execution_recovery_report()
    delivery, = (row for row in report["deliveries"]
                 if (row["well"], row["stock"]) == (intent.well_id, second.stock_id))
    assert delivery["state"] == "uncertain" and delivery["saved"] == 0
    assert delivery["outstanding"] is None and not report["review_intent"] and not report["decisions"]
    with pytest.raises(RuntimeError) as refusal:
        model.load_authoritative_execution_runtime()
    assert str(refusal.value) == eligibility["reason"]
    peer, pick_up = _restart(model, first, second, machine.profile, tmp_path / "blocked", request, session=456)
    with pytest.raises(RuntimeError, match="Reload the experiment before reviewing"):
        peer.controller.review_interrupted_dispense(em, lambda _: pytest.fail("offered review without valid receipt"))
    assert not peer.wire.writes
    pick_up()
    peer.drain()
    assert peer.rack.gripper_printer_head.get_stock_id() == second.stock_id
    writes = list(peer.wire.writes)
    errors = peer.controller.error_occurred_signal.calls
    offset = len(errors)
    peer.controller.print_array(evap_plate_dock_confirmed=True)
    peer.board.pump_send_queue()
    assert peer.wire.writes == writes and not peer.dispatches and not peer.credits
    (title, reason), = errors[offset:]
    assert title == "Print Array Unavailable"
    assert intent.well_id in reason and second.stock_id in reason
    detail = "Conflicting dispense results" if mode == "conflict" else "No verified terminal result"
    assert detail in reason
    assert "credits remain saved" in reason and "Printing is blocked" in reason
    assert "Hold the plate" in reason and "preserve the original experiment folder" in reason
    assert "Recovery and History" in reason
    _, reopened = _open(experiment_model_factory, em)
    assert snapshot(reopened) == held
