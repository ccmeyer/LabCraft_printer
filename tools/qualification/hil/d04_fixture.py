"""Prepare a disposable four-well D04 experiment using the owner's nominal Water setting."""

from pathlib import Path

from .array_fixture import water_preset
from .batch import digest, require

LOAD_UL = 200
DROP_NL = 10
PHASE = "D04 operator-reported nominal volume"
# This is an assignment in a fresh plan. It does not identify a physical serial number.
SLOT_HEAD = "D04-Water-slot-1"


def build(app):
    """Use the normal execution-calibration API. Never update an existing experiment."""
    app.check()
    model = app.model
    em = model.experiment_model
    root = Path(model.experiments_root)
    require(root.resolve(strict=True) == root == app.folder / "experiments"
            and not any(root.iterdir()) and not app.board.ser, "Expected a fresh offline Water experiment")
    pressure, _, width, _ = water_preset(app.profile)
    folder = root / "d04"
    folder.mkdir()
    em.experiment_dir_path = str(folder)
    em.update_all_paths()
    em.factors = []
    em.add_additive("Water", [1.0], "x", DROP_NL, forced_stock_conc=1.0)
    em.set_metadata(randomize_assignments=False, start_row=0, start_col=0, replicates=4,
                    target_reaction_volume_nL=100., final_reaction_volume_nL=100.,
                    printed_volume_tolerance_nL=0., fill_reagent_name="Diluent", fill_droplet_volume_nL=DROP_NL)
    require(em.optimize_stock_solutions()["best"], "No exact Water plan")
    em.generate_experiment()
    em.save_experiment()
    model.load_experiment_from_model(load_progress=False, finalize_execution_plan=True)
    stock, = em.get_execution_plan_snapshot().stocks
    require(not stock.calibration_record_key and stock.factor_name == "Water"
            and stock.printing_mode == "droplet", "Expected one uncalibrated Water stock")
    em.ensure_execution_resume_checkpoint()
    result = em.apply_droplet_volume_for_option(
        stock.factor_name, stock.option_name, DROP_NL, printing_mode="droplet",
        applied_calibration=dict(stock_id=stock.stock_id, printer_head=SLOT_HEAD,
                                 phase=PHASE, pw_us=width, pressure_psi=pressure))
    require(result["applied_imaging_calibration_recorded"], "Missing nominal D04 calibration")
    model.load_authoritative_execution_runtime()
    model.require_array_projection()
    head = model.rack_model.slots[0].printer_head
    require(head is not None and head.printer_head_id == SLOT_HEAD and head.get_current_volume() is None,
            "Review slot 1 assignment and current Water load")
    return head


def nominal(em, head, profile):
    """Check against the requested preset before connection. Live preflight remains mandatory."""
    pressure, _, width, _ = water_preset(profile)
    validation = em.validate_applied_imaging_calibration_for_print(
        printer_head=head, current_print_pulse_width=width, target_print_pressure_psi=pressure)
    require(validation["ok"] and validation["record"], "D04 calibration preflight refused")
    record = validation["record"]
    stock, = em.get_execution_plan_snapshot().stocks
    require(record["phase"] == PHASE and record["measured_volume_nL"] is None
            and record["run_id"] is None and record["pw_us"] == width and record["pressure_psi"] == pressure
            and record["stock_id"] == head.get_stock_id() == stock.stock_id
            and record["printer_head_id"] == head.printer_head_id == stock.printer_head_id == SLOT_HEAD
            and record["record_id"] == stock.calibration_record_key
            and record["effective_volume_nL"] == record["applied_design_volume_nL"] == DROP_NL
            and head.get_target_droplet_volume() == DROP_NL, "Changed nominal D04 Water record")
    return dict(load_ul=LOAD_UL, drop_nl=DROP_NL, basis=PHASE, record=digest(record))
