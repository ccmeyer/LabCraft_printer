"""Two-pass evidence through the real array controller and a memory-only peer."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from Model import Model, PrinterHead, StockSolution
from View import RackBox
from hil_rack import capture_rack, machine
from test_array_positioning import launch_for_stock
from test_execution_dispense_recovery import _open
from test_execution_two_stock_workflow import _apply
from tools.qualification.hil import pass_capture
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import Dispatch, expected_frame
from tools.qualification.hil.two_pass_replay import replay_two_pass


@pytest.mark.parametrize(("precalibrated", "missing"), [(False, False), (True, False), (False, True)])
def test_two_pass_capture(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, precalibrated, missing):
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

    path = tmp_path / "two-pass.jsonl"
    capture = pass_capture.attach_capture(controller, path, version=2)
    request.addfinalizer(capture.close)
    controller.print_array(evap_plate_dock_confirmed=True)
    assert controller.get_array_run_state() == "running", controller.error_occurred_signal.calls
    while run.queue:
        run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
    run.drain()
    settled = snapshot(em)
    assert len(run.credits) == 24 and settled.decode()[0].state.value == "active"
    assert settled.decode()[1].last_dispense.stock_id == first.stock_id
    capture.pass_boundary()
    run.report(run.receipts[-1])
    run.click()
    run.drain()

    if not precalibrated:
        _apply(em, second, 9.0, pw_us=1300, pressure_psi=0.6)
    calibrated = snapshot(em)
    head.current_volume = head.target_droplet_volume = 9.0
    click()
    run.drain()
    controller.print_array(evap_plate_dock_confirmed=True)
    assert controller.get_array_run_state() == "running", controller.error_occurred_signal.calls
    if missing:
        while len(run.dispatches) == len(run.credits):
            run.retire()
        run.board._block_dispatch_for_disconnect()
        run.board.pump_send_queue()
    else:
        while run.queue:
            run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
        run.drain()
        click()
        run.drain()
    capture.close()
    assert capture.error is None
    _, reopened = _open(experiment_model_factory, em)
    final = snapshot(reopened)

    directory = Path(em.experiment_dir_path)
    if missing:
        assert len(run.dispatches) == 25 and len(run.credits) == 24
        Dispatch(run.dispatches[-1][1], final, (), (), 0).check_unresolved()
        assert final.decode()[2] == calibrated.decode()[2]
        assert all(row["reagents"][first.stock_id]["added_droplets"] == 1
                   and row["reagents"][second.stock_id]["added_droplets"] == 0 for row in final.decode()[2].values())
        eligibility = reopened.get_execution_resume_eligibility()
        assert not eligibility["can_start_hardware"] and not eligibility["can_resume_hardware"]
        with pytest.raises(ValueError, match="Unresolved|Incomplete"):
            replay_two_pass(path, directory)
    else:
        result = replay_two_pass(path, directory)
        assert [p["stock"] for p in result["passes"]] == [first.stock_id, second.stock_id]
        assert [p["credits"] for p in result["passes"]] == [24, 24]
        assert [set(p["droplets"].values()) for p in result["passes"]] == [{1}, {2}]
        assert result["credits"] == 48 and result["total_droplets"] == 72
        assert final.decode()[0].state.value == "completed"
        assert run.rack.gripper_printer_head is None and not run.pending.exists()
        if not precalibrated:
            _check_refusals(path, directory)


def _check_refusals(path, directory):
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    boundary = next(i for i, row in enumerate(rows) if row["kind"] == "boundary")
    assert rows[boundary + 1]["kind"] == "receipt"
    second = next(i for i in range(boundary + 1, len(rows)) if rows[i]["kind"] == "initial")
    credit = next(i for i in range(boundary + 1, len(rows)) if rows[i]["kind"] == "credit")
    receipt = next(i for i in range(second + 1, credit) if rows[i]["kind"] == "receipt")
    changed = path.with_name("changed.jsonl")
    for case in ("missing receipt", "missing last A", "conflicting late receipt", "duplicate credit", "wrong stock",
                 "changed session", "changed boundary"):
        altered = deepcopy(rows)
        if case == "missing receipt":
            altered = [row for row in altered if row.get("raw") != rows[receipt]["raw"]]
        elif case == "missing last A":
            last = next(row["raw"] for row in reversed(rows[:boundary]) if row["kind"] == "receipt")
            altered = [row for row in altered if row.get("raw") != last]
        elif case == "conflicting late receipt":
            from DispenseResult import DispenseResult
            from test_regulator_motion_recovery import _outcome

            late = altered[boundary + 1]
            prior = DispenseResult.decode(bytes.fromhex(late["raw"]))
            late["raw"] = _outcome(session=prior.session, seq=prior.sequence).hex()
        elif case == "duplicate credit":
            altered.insert(credit, deepcopy(rows[credit]))
        elif case == "wrong stock":
            altered[credit]["stock"] = next(row["stock"] for row in rows if row["kind"] == "credit")
        elif case == "changed session":
            altered[second]["session"] += 1
        else:
            altered[boundary]["snapshot"]["resume"] = rows[second]["snapshot"]["resume"]
        changed.write_text("".join(json.dumps(dict(row, index=i)) + "\n" for i, row in enumerate(altered)),
                           encoding="utf-8")
        reason = "conflicting late receipt" if case == "conflicting late receipt" else None
        with pytest.raises(ValueError, match=reason):
            replay_two_pass(changed, directory)
    changed_dir = shutil.copytree(directory, path.with_name("changed-experiment"))
    progress = changed_dir / "progress.json"
    progress.write_bytes(progress.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="Final capture differs"):
        replay_two_pass(path, changed_dir)


@pytest.mark.parametrize("event", ["write", "credit"])
def test_gap_rejects_unaccounted_array_activity(machine, tmp_path, event):
    from DispenseResult import observe_dispense

    path = tmp_path / "gap.jsonl"
    capture = pass_capture.attach_capture(SimpleNamespace(machine=machine), path, version=2)
    try:
        pulse = expected_frame("DISPENSE", 1, 2, 100, 0)
        observe_dispense(machine, "write", pulse, len(pulse))
        assert capture.error is None
        if event == "write":
            tracked = expected_frame("DISPENSE", 2, 1, 100, 1)
            observe_dispense(machine, "write", tracked, len(tracked))
        else:
            observe_dispense(machine, "credit", "A1", "First", 1)
        assert capture.error == "ValueError"
    finally:
        capture.close()
    assert not path.read_bytes()
