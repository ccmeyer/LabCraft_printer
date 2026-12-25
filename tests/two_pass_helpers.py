"""Two-stock fixture using the real array controller with a memory-only peer."""

from Model import Model, PrinterHead, StockSolution
from View import RackBox
from hil_rack import capture_rack
from test_array_positioning import launch_for_stock
from test_execution_two_stock_workflow import _apply
from test_regulator_motion_recovery import _outcome
from tools.qualification.hil.array_observer import snapshot


def prepare_two_pass(experiment_model_factory, machine, fake_serial_main, tmp_path, request, *,
                     precalibrated=False):
    model = experiment_model_factory()
    em = model.experiment_model
    em.factors = []
    for name, concentration, volume in (("First", 3, 9), ("Second", 1.5, 18)):
        em.add_additive(name, [1.0], "x", volume, forced_stock_conc=concentration)
    em.set_metadata(randomize_assignments=False, start_row=0, start_col=0, replicates=24,
                    target_reaction_volume_nL=27.0, final_reaction_volume_nL=27.0,
                    printed_volume_tolerance_nL=0.0, fill_reagent_name="Base", fill_droplet_volume_nL=9.0)
    assert em.optimize_stock_solutions()["best"]
    em.generate_experiment()
    em.save_experiment()
    Model.load_experiment_from_model(model, load_progress=False, finalize_execution_plan=True)
    em.ensure_execution_resume_checkpoint()
    stocks = {s.factor_name: s for s in em.get_execution_plan_snapshot().stocks}
    _apply(em, stocks["First"], 9.0, pw_us=1300, pressure_psi=0.6)
    if precalibrated:
        _apply(em, stocks["Second"], 9.0, pw_us=1300, pressure_psi=0.6)
    stocks = {s.factor_name: s for s in em.get_execution_plan_snapshot().stocks}
    first, second = stocks["First"], stocks["Second"]
    controller = launch_for_stock(model, machine, first)
    run = capture_rack(controller, fake_serial_main, tmp_path, request)
    head = PrinterHead(StockSolution(second.stock_id, "Second", 1.5, "x"))
    head.printer_head_id = "head-" + second.stock_id
    run.rack.update_slot_with_printer_head(1, head)
    run.rack.confirm_slot(1)
    click = RackBox.create_combined_button_callback(run.ui, 1)
    run.click()
    run.drain()
    return run, first, second, head, click


def start_pass(run):
    run.controller.print_array(evap_plate_dock_confirmed=True)
    assert run.controller.get_array_run_state() == "running", run.controller.error_occurred_signal.calls


def finish_pass(run):
    while run.queue:
        run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
    run.drain()


def load_second_head(run, second, head, click, *, precalibrated=False):
    run.click()
    run.drain()
    if not precalibrated:
        _apply(run.experiment, second, 9.0, pw_us=1300, pressure_psi=0.6)
    calibrated = snapshot(run.experiment)
    head.current_volume = head.target_droplet_volume = 9.0
    click()
    run.drain()
    assert run.rack.gripper_printer_head is head
    return calibrated


def interrupted_second_stock(factory, machine, memory_serial, tmp_path, request, *, mode="partial"):
    """Stop the second B request after all 24 A credits and the first B credit."""
    run, first, second, head, click = prepare_two_pass(factory, machine, memory_serial, tmp_path, request)
    start_pass(run)
    finish_pass(run)
    assert len(run.credits) == 24
    load_second_head(run, second, head, click)
    start_pass(run)
    while len(run.credits) == 24 or run.queue[0].command_type != "DISPENSE":
        run.retire()
    assert len(run.credits) == 25 and len(run.dispatches) == 26
    before = snapshot(run.experiment)
    intent, = before.decode()[1].intents
    command = run.queue[0]
    seq = command.command_number
    assert (intent.stock_id, intent.commanded_droplets, intent.command_seq32) == (second.stock_id, 2, seq)
    run.board._on_queue_ack(seq, {"ack_result": "accepted"})
    run.last = seq
    partial = _outcome(seq=seq, requested=2, counts=(1,) * 4, reason=2)
    if mode == "partial":
        run.report(partial)
        run.report(partial)
    elif mode == "conflict":
        run.report(partial, completed=seq - 1, Last_retired=seq - 1)
        run.report(_outcome(seq=seq, requested=2, counts=(2,) * 4))
    else:
        assert mode == "missing"
        for _ in range(3):
            run.report()
    assert len(run.dispatches) == 26 and len(run.credits) == 25
    return run, first, second, before, intent
