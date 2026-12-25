"""Two calibrated stocks on one in-memory transport, including interrupted exchanges."""

import json

import pytest

from Model import Model, PrinterHead, StockSolution
from View import RackBox
from hil_rack import SEAT, capture_rack, machine
from test_array_positioning import launch_for_stock
from test_execution_dispense_recovery import _open
from test_execution_two_stock_workflow import _apply
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import Dispatch, expected_frame


DYE_SEAT = dict(SEAT, Y=7000)  # Middle seat of the three-slot synthetic rack.


@pytest.fixture
def first_pass(experiment_model_factory, machine, fake_serial_main, tmp_path, request):
    model = experiment_model_factory()
    em = model.experiment_model
    em.factors = []
    volumes = {"Water": 10.0, "Dye": 20.0}
    for name, volume in volumes.items():
        em.add_additive(name, [0.5], "x", volume, forced_stock_conc=1.0)
    em.set_metadata(randomize_assignments=False, start_row=0, start_col=0, replicates=2,
                    target_reaction_volume_nL=200.0, final_reaction_volume_nL=200.0,
                    printed_volume_tolerance_nL=0.0, fill_reagent_name="Base", fill_droplet_volume_nL=10.0)
    assert em.optimize_stock_solutions()["best"]
    em.generate_experiment()
    em.save_experiment()
    Model.load_experiment_from_model(model, load_progress=False, finalize_execution_plan=True)
    em.ensure_execution_resume_checkpoint()
    for stock in em.get_execution_plan_snapshot().stocks:
        if stock.factor_name in volumes:
            _apply(em, stock, volumes[stock.factor_name], pw_us=1300, pressure_psi=0.6)
    stocks = {s.factor_name: s for s in em.get_execution_plan_snapshot().stocks}
    controller = launch_for_stock(model, machine, stocks["Water"])
    run = capture_rack(controller, fake_serial_main, tmp_path, request)
    dye = stocks["Dye"]
    head = PrinterHead(StockSolution(dye.stock_id, "Dye", 1.0, "x"))
    head.printer_head_id = dye.printer_head_id
    head.current_volume = 20.0
    head.target_droplet_volume = dye.effective_volume_nL
    run.rack.update_slot_with_printer_head(1, head)
    run.rack.confirm_slot(1)
    click = RackBox.create_combined_button_callback(run.ui, 1)
    run.click()
    run.drain()
    assert run.transfers[-1][1:] == (SEAT, run.head)
    first = print_pass(run, run.head, drops=10, terminal="active")
    run.click()
    run.drain()
    run.inventory(False)
    assert run.transfers[-1][1:] == (SEAT, None)
    assert snapshot(em) == first
    return run, head, click, first


@pytest.fixture
def second_loaded(first_pass):
    run, second, click, first = first_pass
    click()
    run.drain()
    assert run.transfers[-1][1:] == (DYE_SEAT, second)
    assert ("CLOSE_GRIPPER", DYE_SEAT) in run.grips
    assert snapshot(run.experiment) == first and run.rack.gripper_printer_head is second
    return first_pass


def print_pass(run, head, *, drops, terminal):
    assert run.rack.gripper_printer_head is head and not run.pending.exists()
    first = len(run.credits)
    run.controller.print_array(evap_plate_dock_confirmed=True)
    assert run.controller.get_array_run_state() == "running", run.controller.error_occurred_signal.calls
    while run.queue:
        run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
    run.drain()
    saved = snapshot(run.experiment)
    plan, checkpoint, _ = saved.decode()
    assert plan.state.value == terminal and checkpoint.state == "clean" and not checkpoint.intents
    assert not checkpoint.reviews
    if terminal == "active":
        assert checkpoint.last_dispense.stock_id == head.get_stock_id()
    assert [row for row, _ in run.credits[first:]] == [(well, head.get_stock_id(), drops) for well in ("A1", "B1")]
    for frame, record in run.tracked_dispatches()[first:]:
        intent, = record.before.decode()[1].intents
        assert intent.dispense.printer_head_id == head.printer_head_id
        assert frame == expected_frame("DISPENSE", intent.command_seq32, drops, 20, 123)
        assert record.replay().observed.completion_credits == 1
    return saved


def interrupt_exchange(run, click, second, saved, handoff):
    # Clear after the gripper command was sent but before completion is known.
    while run.queue[0].command_type != handoff:
        run.retire()
    assert run.position == DYE_SEAT
    completed = run.last
    for command in run.queue:
        assert command.status == "Sent"
        run.board._on_queue_ack(command.command_number, {"ack_result": "accepted"})
    run.last = run.queue[-1].command_number
    assert run.controller.pause_commands() and run.controller.clear_command_queue(confirmed=True)
    run.board._on_clear_ack()
    run.report(completed=completed, Last_retired=run.last)
    assert run.controller.get_queue_clear_state()["state"] == "idle" and not run.queue
    marker = json.loads(run.pending.read_bytes())
    assert marker["slot"] == 2 and marker["head"] == second.printer_head_id
    assert run.controller.rack_recovery_required()
    before = len(run.wire.writes)
    click()
    run.click()
    run.controller.print_array(evap_plate_dock_confirmed=True)
    run.board.pump_send_queue()
    assert len(run.wire.writes) == before and run.pending.exists()
    assert snapshot(run.experiment) == saved


def test_interrupted_second_pickup_keeps_first_pass(first_pass):
    run, second, click, first = first_pass
    click()
    interrupt_exchange(run, click, second, first, "CLOSE_GRIPPER")


def test_second_head_rejects_first_slot(second_loaded):
    run, second, _, first = second_loaded
    before = len(run.wire.writes)
    assert not run.controller.drop_off_printer_head(0, manual=True)
    assert "original slot" in run.controller.last_rack_refusal
    assert len(run.wire.writes) == before and run.rack.gripper_printer_head is second
    assert snapshot(run.experiment) == first


def test_second_pass_missing_receipt_blocks_restart(second_loaded, experiment_model_factory):
    run, second, _, first = second_loaded
    run.controller.print_array(evap_plate_dock_confirmed=True)
    assert run.controller.get_array_run_state() == "running"
    while len(run.dispatches) == len(run.credits):
        run.retire()
    run.board._block_dispatch_for_disconnect()
    run.board.pump_send_queue()
    assert len(run.dispatches) == 3 and len(run.credits) == 2
    _, reopened = _open(experiment_model_factory, run.experiment)
    eligibility = reopened.get_execution_resume_eligibility()
    assert not eligibility["can_start_hardware"] and not eligibility["can_resume_hardware"]
    assert not eligibility["can_activate_runtime"] and not eligibility.get("review_dispense")
    after = snapshot(reopened)
    _, checkpoint, progress = after.decode()
    assert progress == first.decode()[2]
    pending, = checkpoint.intents
    assert pending.stock_id == second.get_stock_id() and pending.well_id == "A1"
    Dispatch(run.dispatches[-1][1], after, (), (), 0).check_unresolved()


@pytest.mark.parametrize("interrupted", [False, True])
def test_second_return_preserves_both_passes(second_loaded, experiment_model_factory, interrupted):
    run, second, click, _ = second_loaded
    final = print_pass(run, second, drops=5, terminal="completed")
    click()
    if interrupted:
        interrupt_exchange(run, click, second, final, "OPEN_GRIPPER")
    else:
        run.drain()
        assert run.transfers[-1][1:] == (DYE_SEAT, None)
        assert ("OPEN_GRIPPER", DYE_SEAT) in run.grips
        assert run.rack.slots[0].printer_head is run.head and run.rack.slots[1].printer_head is second
        assert run.rack.gripper_printer_head is None and not run.pending.exists()
    _, reopened = _open(experiment_model_factory, run.experiment)
    assert snapshot(reopened) == final
