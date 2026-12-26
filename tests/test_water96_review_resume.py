"""Review one verified partial Water96 dispense across an offline restart."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QDialog, QMessageBox

import Machine_FreeRTOS as mfr
from View import ExperimentDesignDialog
from hil_rack import capture_rack, machine
from rack_transfer_helpers import rack_app
from test_array_positioning import launch_for_stock
from test_authoritative_execution_load import _attach_test_rack
from test_execution_dispense_recovery import _open
from test_execution_two_stock_workflow import _reload
from test_hil_rack_array import load_water, water96_serial_run
from test_regulator_motion_recovery import _outcome, machine as resumed_machine
from test_regulator_motion_recovery import machine as review_machine
from two_pass_helpers import _read_canceled_dispense
from tests.fakes import FakeSerialMain
from tests.fakes.fake_qt import drive_modal
from tools.qualification.hil.array_observer import snapshot
from tools.virtual_workflows.page_drivers import ArrayDriver


def _interrupt(run):
    run.controller.print_array(evap_plate_dock_confirmed=True)
    while run.queue and run.queue[0].kwargs.get("well_id") != "B6":
        run.retire()
    cmd = run.queue[0]
    assert cmd.command_type == "DISPENSE" and cmd.param1 == 5
    assert cmd.command_number == run.last + 1
    assert [credit[0] for credit, _ in run.credits] == [f"A{i}" for i in range(1, 7)]
    run.last = cmd.command_number
    if cmd.status == "Sent":
        run.board._on_queue_ack(run.last, {"ack_result": "accepted"})
    raw = _outcome(seq=run.last, requested=5, counts=(2,) * 4, reason=2)
    _read_canceled_dispense(run, raw, run.last)
    run.board._block_dispatch_for_disconnect()
    assert len(run.dispatches) == 7 and len(run.credits) == 6


def _restart(model, board, stock, folder, request, session):
    folder.mkdir()
    controller = launch_for_stock(model, board, stock)
    board._regulator_session = session
    run = capture_rack(controller, FakeSerialMain(), folder, request)
    controller.model.validate_dispense_review_rack = model.validate_dispense_review_rack
    assert board.array_recovery_boundary() == (session, 40)
    return run


def _review(qapp, model, em, stock, test_profile, peer):
    ctrl = peer.controller
    QObject.__init__(ctrl)  # launch_for_stock uses Controller.__new__ without Qt signal initialization.
    window = SimpleNamespace(controller=ctrl, model=model, profile=test_profile,
                             activate_authoritative_execution=model.load_authoritative_execution_runtime)
    editor = ExperimentDesignDialog(em, window)

    def review(button):
        def choose(box):
            assert box.windowTitle() == "Review interrupted dispense"
            assert "B6" in box.text() and stock in box.text()
            assert "2 pairs" in box.text() and "3 pairs" in box.text()
            assert box.defaultButton() == box.button(QMessageBox.Cancel)
            box.button(button).click()

        drive_modal(qapp, editor.finish_btn.click, QMessageBox, choose)

    try:
        assert editor.finish_btn.isEnabled()
        before = snapshot(em)
        review(QMessageBox.Cancel)
        assert snapshot(em) == before
        assert not peer.queue and not peer.wire.writes
        review(QMessageBox.Yes)
        assert editor.result() == QDialog.Accepted
    finally:
        editor.deleteLater()


def _resume(context, run, model, monkeypatch):
    """Connect the existing window's array control to the reopened serial fixture for this click."""
    driver = ArrayDriver(context)
    widget = driver.view.well_plate_widget
    controller = run.controller
    with monkeypatch.context() as patch:
        patch.setattr(widget, "model", model)
        patch.setattr(widget, "controller", controller)
        widget.update_start_print_array_button()
        driver.inspect_control(expected_text="Resume Print", expected_enabled=True)
        prompts = [("Resume Print Array", QMessageBox.Yes)]
        if controller.get_evap_plate_dock_check_context(request_kind="resume")["required"]:
            prompts.append(("Evaporation Plate Dock Check", QMessageBox.Yes))
        driver.click_with_message_boxes(driver.control, prompts)
        assert controller.get_array_run_state() == "running", controller.error_occurred_signal.calls


@pytest.mark.sil_lifecycle
def test_reviewed_water96_resume(water96_serial_run, review_machine, resumed_machine, experiment_model_factory,
                                qapp, tmp_path, test_profile, request, rack_app, monkeypatch):
    first = water96_serial_run
    assert len({first.board, review_machine, resumed_machine}) == 3
    _interrupt(first)
    model, em = _open(lambda: _attach_test_rack(experiment_model_factory()), first.experiment)
    _, stale = _open(experiment_model_factory, em)
    stock, = em.get_execution_plan_snapshot().stocks
    sid = stock.stock_id
    held = snapshot(em)
    eligibility = em.get_execution_resume_eligibility()
    assert eligibility.get("review_dispense"), eligibility
    assert stale.get_execution_resume_eligibility().get("review_dispense")
    active, checkpoint, expected = held.decode()
    interrupted, = checkpoint.intents
    result = interrupted.dispense.result
    assert interrupted.well_id == "B6" and interrupted.command_seq32 == first.last
    assert (result.requested, result.print_completed, result.refuel_completed, result.phase) == (5, 2, 2, "boundary")
    assert not interrupted.dispense.observations and not checkpoint.reviews
    assert expected["B6"]["reagents"][sid]["added_droplets"] == 0
    writes = list(first.board.ser.writes)
    peer = _restart(model, review_machine, stock, tmp_path / "review", request, 456)
    _review(qapp, model, em, sid, test_profile, peer)
    saved = snapshot(em)
    reviewed_plan, doc, progress = saved.decode()
    review, = doc.reviews
    assert reviewed_plan == active and not doc.intents and review.intent == interrupted
    expected["B6"]["reagents"][sid]["added_droplets"] = 2
    assert progress == expected
    with pytest.raises(RuntimeError, match="Reload the experiment"):
        stale.review_interrupted_dispense(lambda _: pytest.fail("repeated confirmation"))
    assert saved == snapshot(em) and first.board.ser.writes == writes
    assert not peer.queue and not peer.wire.writes

    model, em = _reload(experiment_model_factory, em)
    assert model.well_plate.get_well("B6").get_remaining_droplets(sid) == 3
    run = _restart(model, resumed_machine, stock, tmp_path / "resumed", request, 789)
    controller = run.controller
    run.mm.print_pulse_width = 1800
    run.head.target_droplet_volume = stock.effective_volume_nL
    load_water(run)
    assert not run.dispatches and saved == snapshot(em)
    _resume(rack_app[0], run, model, monkeypatch)
    while run.queue:
        run.retire()
    run.drain()
    assert controller.get_array_run_state() == "idle", controller.error_occurred_signal.calls
    assert not controller.error_occurred_signal.calls
    assert len(run.dispatches) == len(run.credits) == 90
    remaining = {w.well_id: 5 for w in active.wells}
    for (well, _, count), _ in first.credits:
        assert remaining.pop(well) == count
    remaining["B6"] -= review.added
    assert {well: count for (well, stock_id, count), _ in run.credits if stock_id == sid} == remaining
    assert first.board.ser.writes == writes and not peer.wire.writes
    frame, pending = run.dispatches[0]
    intent, = pending.decode()[1].intents
    assert (intent.well_id, intent.commanded_droplets, intent.baseline_added) == ("B6", 3, 2)
    assert intent.intent_id != review.intent.intent_id
    assert frame == mfr.build_frame(mfr.CMD_MAP["DISPENSE"], intent.command_seq32, p1=3, p2=20, p3=789)
    _, reopened = _open(experiment_model_factory, em)
    plan, final, progress = snapshot(reopened).decode()
    assert plan.state.value == "completed" and not final.intents and final.reviews == (review,)
    assert len(progress) == 96 and all(row["reagents"][sid]["added_droplets"] == 5 for row in progress.values())
    (tmp_path / "water96-reviewed.json").write_text(json.dumps(dict(
        simulated=True, well=interrupted.well_id, prior_credits=len(first.credits),
        requested=result.requested, reviewed=review.added, resumed=intent.commanded_droplets,
        review_writes=len(peer.wire.writes), resumed_dispatches=len(run.dispatches),
        final_wells=len(progress), reviews=len(final.reviews))), encoding="utf-8")
