"""Operator-led Water qualification using the application's import and planning code."""
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from Model import Model
from test_execution_two_stock_workflow import _apply, _print
from tools.operator_print import completed_experiment, observe_water, water_observations


DESIGN = Path(__file__).resolve().parents[1] / "tools/qualification/Water96.csv"


def test_water_import_and_calibration(experiment_model_factory):
    model = experiment_model_factory()
    em = model.experiment_model
    design = pd.read_csv(DESIGN)
    em.set_metadata(target_reaction_volume_nL=90., final_reaction_volume_nL=90.,
                    printed_volume_tolerance_nL=0., allow_two_stock_solutions=False,
                    randomize_assignments=False, replicates=1)
    report = em.build_import_feasibility_report(
        design, max_stock_map={"Water": 1.}, printed_volume_nL=90., final_volume_nL=90.,
        printed_volume_tolerance_nL=0., allow_two=False)
    assert report["ok"], report["issues"][:2]
    payload = dict(report, design_df=design, source_path=str(DESIGN))
    assert em.prepare_import_application(payload, em.metadata)["reused"]
    em.generate_experiment()
    em.save_experiment()
    Model.load_experiment_from_model(model, load_progress=False, finalize_execution_plan=True)
    plan = em.get_execution_plan_snapshot()
    assert plan.plate.name == "shallow-384_well_plate"
    assert len(plan.wells) == 96
    assert {w.well_id for w in plan.wells} == {f"{r}{c}" for c in range(1, 7) for r in "ABCDEFGHIJKLMNOP"}
    stock, = plan.stocks
    assert (stock.factor_name, stock.concentration, stock.printing_mode) == ("Water", 1., "droplet")
    assert all(w.dispenses[0].target_dispenses == 10 for w in plan.wells)
    em.ensure_execution_resume_checkpoint()
    assert _apply(em, stock, 10., pw_us=1300, pressure_psi=0.6)["applied_imaging_calibration_recorded"]
    calibrated = em.get_execution_plan_snapshot()
    assert all(w.dispenses[0].target_dispenses == 9 for w in calibrated.wells)
    folder = Path(em.experiment_dir_path)
    with pytest.raises(ValueError, match="incomplete"):
        completed_experiment(folder.parent, set())
    _print(em, stock.stock_id)
    em.try_complete_execution_plan()
    result = completed_experiment(folder.parent, set())
    assert result["measured_nL"] == 10 and result["total_droplets"] == 96 * 9
    with pytest.raises(ValueError, match="newly completed"):
        completed_experiment(folder.parent, {folder})


def test_observer_keeps_pause_and_resume_without_double_counting(tmp_path):
    from tests.fakes import FakeSignal
    from DispenseResult import DispenseResult

    path = tmp_path / "events.json"
    machine = SimpleNamespace(**{key: FakeSignal() for key in (
        "status_updated", "homing_completed", "transport_faulted", "xy_motion_faulted", "regulator_motion_faulted")})
    app = SimpleNamespace(aboutToQuit=FakeSignal())
    rack = SimpleNamespace(gripper_updated=FakeSignal(), gripper_printer_head=None)
    observe_water(app, SimpleNamespace(machine=machine, model=SimpleNamespace(rack_model=rack),
                                     controller=SimpleNamespace(array_state_changed=FakeSignal())), path)
    receipt = DispenseResult(12, 7, 9, 9, 9, 9, 9, "boundary", "complete").to_dict()
    for paused in (0, 1, 1, 0):
        machine.status_updated.emit(dict(Transport_paused=paused, Dispense_result=receipt))
    app.aboutToQuit.emit()
    observed = water_observations(path)
    assert observed["receipt_count"] == 1 and observed["successful_pairs"] == 9
    assert [value for _, _, value in observed["transitions"]] == [0, 1, 0]
