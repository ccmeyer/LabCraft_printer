"""The admitted operator app can prepare a fresh Water96 plate without browsing for a CSV."""

from pathlib import Path

import pandas as pd
from PySide6.QtWidgets import QPushButton

from Model import ExperimentModel
from OptimizationJobs import OptimizationRequest, input_fingerprint, optimization_job_manager
from PrintHeadPreflight import IMAGING_CALIBRATION_OVERRIDE_CODES


_SOURCE = Path(__file__).resolve().parents[1] / "Water96.csv"
_PLATE = "shallow-384_well_plate"


def _require_empty(view):
    view.controller.require_editor_handoff()
    live = view.model.experiment_model
    if (live.experiment_dir_path or live.unsaved_changes or live.factors or live.has_uploaded_design()
            or view.controller.dispense_verification_pending()):
        raise RuntimeError("Water96 requires an empty session. The existing experiment was left in place.")
    if view.model.rack_model.get_gripper_printer_head() is not None:
        raise RuntimeError("Return the loaded head before loading Water96.")


def _request(draft):
    frame = pd.read_csv(_SOURCE)
    wells = {f"{row}{col}" for row in "ABCDEFGHIJKLMNOP" for col in range(1, 7)}
    if (list(frame.columns) != ["Well", "Water (x)"] or len(frame) != 96
            or set(frame["Well"]) != wells or not frame["Water (x)"].eq(1).all()):
        raise ValueError("The bundled Water96 file does not match the 96-well Water layout.")
    return OptimizationRequest(draft.capture_optimization_inputs(), kind="import_apply", options=dict(
        payload=dict(design_df=frame, source_path=str(_SOURCE), max_stock_by_reagent={"Water": 1.0}),
        metadata=dict(name="Water96", plate_name=_PLATE, replicates=1, randomize_assignments=False,
                      target_reaction_volume_nL=90, final_reaction_volume_nL=90,
                      printed_volume_tolerance_nL=0, allow_two_stock_solutions=False),
        allow_two=False,
    ))


def install_water96(view):
    """Install on a single admitted window. Loading the design never commands the machine."""
    plate = view.well_plate_widget
    button = QPushButton("Load Water96", plate)
    button.setObjectName("loadWater96Button")
    button.setToolTip("Create one new experiment with 90 nL of Water per well in A–P, columns 1–6.")
    button.setStyleSheet(f"background-color: {view.color_dict['dark_blue']}; color: white;")
    plate.bottom_layout.insertWidget(0, button)
    plan_id = None

    def check_print(preflight):
        plan = view.model.experiment_model.get_execution_plan_snapshot()
        if not plan_id or not plan or plan.plan_id != plan_id:
            return "Use Load Water96 to prepare this session’s plate before starting the array."
        record = preflight.get("record") or {}
        if (preflight.get("code") in IMAGING_CALIBRATION_OVERRIDE_CODES
                or not record.get("measured_volume_nL") or not plan.stocks[0].calibration_record_key):
            return "Use Calibrate Printer Head and apply the measured Water volume before starting the array."
        return ""

    def failed(error):
        button.setEnabled(True)
        button.setText("Load Water96")
        view.popup_message("Cannot load Water96", str(error))

    def load():
        if plan_id:
            return
        try:
            _require_empty(view)
            draft = ExperimentModel(view.model.profile, experiments_root=view.model.experiment_model.experiments_root)
            request = _request(draft)
            button.setEnabled(False)
            button.setText("Loading Water96…")
            if not optimization_job_manager().submit(button, request, lambda result: finish(draft, request, result)):
                raise RuntimeError("Wait for the current design calculation to finish, then try again.")
        except Exception as exc:
            failed(exc)

    def finish(draft, request, result):
        nonlocal plan_id
        try:
            if result.status != "succeeded" or not result.result.get("best"):
                raise RuntimeError(result.error or result.result.get("reason") or "Water96 calculation did not finish.")
            if not view.isEnabled():
                return  # Session shutdown disabled this window while the worker was running.
            _require_empty(view)
            draft.install_import_application(result.computed, input_fingerprint(request.snapshot))
            view.model.well_plate.validate_explicit_well_ids(
                draft._uploaded_well_ids, plate_name=_PLATE, excluded_wells=view.model.well_plate.excluded_wells,
            )
            draft.initialize_new_experiment_session()
            if not draft._materialize_uploaded_design_csv():
                raise RuntimeError("Could not save the imported Water96 layout.")
            draft.save_experiment()
            with view.model.apply_editor_selection(draft) as live:
                view.complete_experiment_design()
                view.controller.finish_editor_handoff()
                plan_id = live.get_execution_plan_snapshot().plan_id
            button.setText("Water96 loaded")
            button.setToolTip(f"{draft.metadata['name']} is ready. Confirm the head in slot 1, then calibrate it.")
        except Exception as exc:
            failed(exc)

    plate.qualification_start_check = check_print
    button.clicked.connect(load)
    return button
