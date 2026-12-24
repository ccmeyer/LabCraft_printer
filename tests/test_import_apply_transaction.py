import copy
from pathlib import Path

import pandas as pd
import pytest
from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton
import View

from ExecutionPlan import load_execution_plan
from Model import ExperimentModel
from OptimizationJobs import input_fingerprint, optimization_job_manager, OptimizationRequest
from tests.optimizer_qualification_cases import load_case
from tests.test_optimization_jobs import real_editor, wait_for
from tests.rack_transfer_helpers import check_after_return, command_types_since, configure_water, rack_app
from tests.test_execution_two_stock_workflow import _apply
from tools.optimizer_realistic_qualification import new_editor, import_payload, close_owner, assert_outputs_equal


def test_qualification_editor_keeps_live_model_signal_bindings(qapp, real_editor):
    editor = new_editor(load_case("groups_import"), True)
    try:
        editor.model.experiment_generated.emit(17, 0.)
        assert editor.summary_total_reactions_value_lbl.text() == "17"
        editor._stock_table_refresh_scheduled = False
        editor.model.stock_updated.emit()
        assert editor._stock_table_refresh_scheduled
    finally:
        close_owner(qapp, editor)


@pytest.mark.parametrize("failure", ["cancel", "late_cancel", "prepare", "generate", "validate", "publish", "stale", "calibration", "interlock", "session"])
def test_rejected_import_apply_preserves_existing_design(qapp, real_editor, tmp_path, monkeypatch, failure):
    editor = new_editor(load_case("manual_groups"), True)
    outcomes = []
    editor.optimization_finished.connect(lambda *args: outcomes.append(args))
    try:
        editor._run_design_optimization_flow()
        wait_for(qapp, lambda: outcomes)
        assert outcomes.pop()[0]
        payload = import_payload(qapp, load_case("groups_import"), True)
        before = editor.model.capture_optimization_inputs()
        outputs = editor.model.capture_optimization_outputs()
        history = copy.deepcopy(editor.model.applied_imaging_calibrations)
        path = tmp_path / "design.json"
        path.write_bytes(b"previous saved design")
        editor.model.experiment_file_path = str(path)
        def fail(*args, **kwargs):
            raise RuntimeError("injected import failure")
        if failure in ("prepare", "generate", "validate"):
            method = {"prepare": "prepare_import_application", "generate": "generate_experiment",
                      "validate": "validate_optimization_allocation"}[failure]
            monkeypatch.setattr(ExperimentModel, method, fail)
        if failure == "publish":
            original = ExperimentModel.__setattr__
            injected = []
            def broken(self, name, value):
                if self is editor.model and name == "_reactions_df" and not injected:
                    injected.append(True)
                    fail()
                original(self, name, value)
            monkeypatch.setattr(ExperimentModel, "__setattr__", broken)
        if failure == "late_cancel":
            original = View._AsyncOptimizationUi.finish
            def cancel_before_publish(self, outcome):
                self.cancel()
                return original(self, outcome)
            monkeypatch.setattr(View._AsyncOptimizationUi, "finish", cancel_before_publish)
        notifications = []
        editor.model.stock_updated.connect(lambda: notifications.append("stocks"))
        editor.model.experiment_generated.connect(lambda *_: notifications.append("reactions"))
        editor._apply_uploaded_design_payload(payload)
        # Submission must not replace committed inputs or allocations.
        assert input_fingerprint(editor.model.capture_optimization_inputs()) == input_fingerprint(before)
        if failure == "cancel":
            editor._optimization_ui.cancel()
        elif failure == "stale":
            editor.model.metadata["replicates"] = 2
            before["metadata"]["replicates"] = 2
        elif failure == "calibration":
            editor.model.applied_imaging_calibrations["external"] = {"value": 12}
            before["applied_imaging_calibrations"]["external"] = {"value": 12}
            history["external"] = {"value": 12}
        elif failure == "interlock":
            monkeypatch.setattr(editor, "_gripper_edit_lock_is_active", lambda: True)
        elif failure == "session":
            editor.model.experiment_file_path = "another-design.json"
        wait_for(qapp, lambda: outcomes)
        assert len(outcomes) == 1 and not outcomes[0][0]
        assert input_fingerprint(editor.model.capture_optimization_inputs()) == input_fingerprint(before)
        assert_outputs_equal(outputs, editor.model.capture_optimization_outputs())
        assert editor.model.applied_imaging_calibrations == history
        assert path.read_bytes() == b"previous saved design"
        assert not editor.model.has_uploaded_design()
        assert editor._design_optimization_dirty
        assert editor._optimization_ui is None
        assert not notifications
    finally:
        close_owner(qapp, editor)


def test_display_completion_holds_duplicate_and_shutdown_interlocks(qapp, real_editor, monkeypatch):
    editor = real_editor
    editor.model.factors[0].options[0].targets = [0.5, 1, 5, 20]
    editor._load_factors_into_table()
    service = optimization_job_manager()
    pending, outcomes, stopped = [], [], []
    restore = View._AsyncOptimizationUi._restore_after_publication
    monkeypatch.setattr(View._AsyncOptimizationUi, "_restore_after_publication",
                        lambda *args: pending.append(args))
    editor.optimization_finished.connect(lambda *args: outcomes.append(args))
    editor._run_design_optimization_flow()
    wait_for(qapp, lambda: pending)
    assert service.busy and not outcomes
    assert editor._optimization_ui is not None
    assert not service.submit(editor, OptimizationRequest({}), lambda _: None)
    service.shutdown(lambda: stopped.append(True))
    assert not stopped
    restore(*pending.pop())
    wait_for(qapp, lambda: stopped)
    assert len(outcomes) == 1 and outcomes[0][0]
    assert not service.busy and editor._optimization_ui is None


@pytest.mark.parametrize("plan", ["current", "missing", "changed_input"])
def test_import_apply_publishes_complete_worker_state(qapp, real_editor, monkeypatch, plan):
    case = load_case("groups_import")
    payload = import_payload(qapp, case, True)
    if plan == "missing":
        payload.pop("stock_allocation_reuse_payload")
    elif plan == "changed_input":
        # Keep the wizard's approved plan but change one input before applying it.
        payload["printed_volume_tolerance_nL"] += 1
    editor = new_editor(load_case("manual_groups"), True)
    done, preparations, published = [], [], []
    editor.optimization_finished.connect(lambda *args: done.append(args))
    main = QThread.currentThread()
    prepare = ExperimentModel.prepare_import_application
    def staged(self, *args):
        assert self is not editor.model
        assert self._runtime_well_plate is None and self._calibration_manager is None
        decision = prepare(self, *args)
        preparations.append((QThread.currentThread(), decision.get("reason")))
        return decision
    monkeypatch.setattr(ExperimentModel, "prepare_import_application", staged)
    editor.model.stock_updated.connect(lambda: published.append((QThread.currentThread(),
                                                                 editor.model.has_uploaded_design(),
                                                                 len(editor.model._reactions_df))))
    try:
        original_inputs = input_fingerprint(editor.model.capture_optimization_inputs())
        editor._apply_uploaded_design_payload(payload)
        assert input_fingerprint(editor.model.capture_optimization_inputs()) == original_inputs
        wait_for(qapp, lambda: done)
        assert len(done) == 1 and done[0][0], done
        assert bool(done[0][1].get("stock_allocation_reused")) == (plan == "current")
        assert preparations and all(thread != main for thread, _ in preparations)
        if plan == "changed_input":
            assert preparations[0][1] == "stock_input_fingerprint_mismatch"
        assert published == [(main, True, 144)]
        expected = ExperimentModel()
        expected.restore_optimization_inputs(editor.model.capture_optimization_inputs())
        reused = prepare(expected, payload, editor.model.metadata)
        if not reused.get("reused"):
            expected.optimize_stock_solutions(quantum=.1, max_refine=60, two_max_refine=40, allow_two=True)
        expected.generate_experiment()
        assert_outputs_equal(expected.capture_optimization_outputs(), editor.model.capture_optimization_outputs())
        assert editor._uploaded_design_active
        assert not editor._stock_allocation_dirty
    finally:
        close_owner(qapp, editor)


WATER_PLATE = "shallow-384_well_plate"


def import_water96(rack_app, qtbot, tmp_path):
    """Apply the operator CSV through Qt and verify the initial plan on disk."""
    context, _, errors = rack_app
    model = context.model.experiment_model
    model.set_metadata(name="Water96", replicates=1, randomize_assignments=False)
    model.initialize_experiment(base_dir=str(tmp_path / "experiments"))
    editor = View.ExperimentDesignDialog(model, context.view)
    source = Path(__file__).resolve().parents[1] / "tools/qualification/Water96.csv"
    try:
        editor.show()
        editor.auto_update_chk.setChecked(False)
        editor.plate_format_combo.setCurrentText(WATER_PLATE)
        wizard = View.ExperimentImportWizard(
            model, editor, printed_volume_nL=90, printed_volume_tolerance_nL=0,
            final_volume_nL=90, allow_two=False,
        )
        wizard.show()
        wizard.load_design_dataframe(pd.read_csv(source), source_path=str(source))
        with qtbot.waitSignal(wizard.optimization_finished):
            wizard.calculate_btn.click()
        wizard.stock_table.item(0, wizard.STOCK_COL_MAX).setText("1")
        with qtbot.waitSignal(wizard.optimization_finished):
            wizard.calculate_btn.click()
        wizard.apply_btn.click()
        assert wizard.result() == QDialog.Accepted
        payload = wizard.get_apply_payload()
        assert payload["max_stock_by_reagent"] == {"Water": 1.0}
        assert editor._validate_uploaded_design_well_assignments(payload["design_df"])
        with qtbot.waitSignal(editor.optimization_finished) as applied:
            editor._apply_uploaded_design_payload(payload)
        assert applied.args[0], applied.args[1]
        model.save_experiment()
        context.model.load_experiment_from_model(plate_name=WATER_PLATE, finalize_execution_plan=True)

        assert not errors, errors
        return _water_plan(model, 9, 10).stocks[0]
    finally:
        close_owner(context.app, editor)


def _water_plan(experiment, volume, drops):
    plan = load_execution_plan(experiment.execution_plan_file_path)
    stock, = plan.stocks
    assert (stock.factor_name, stock.concentration, stock.printing_mode) == ("Water", 1, "droplet")
    assert stock.effective_volume_nL == volume
    assert plan.plate.name == WATER_PLATE and plan.volume_basis.target_printed_volume_nL == 90
    wells = {f"{row}{col}" for row in "ABCDEFGHIJKLMNOP" for col in range(1, 7)}
    assert len(plan.wells) == 96 and {w.well_id for w in plan.wells} == wells
    for well in plan.wells:
        dispense, = well.dispenses
        assert (dispense.stock_id, dispense.target_dispenses) == (stock.stock_id, drops)
    return plan


def calibrate_water96(experiment, stock, *, pulse_width_us=None):
    """Apply the original 10 nL example or a pulse-based SIL measurement without a dialog."""
    settings = {}
    volume = 10.0
    if pulse_width_us is not None:
        from tools.sil.ejection_response import PulseAwareSyntheticEjectionModelV1

        volume = PulseAwareSyntheticEjectionModelV1().predict_volume_nl("droplet", pulse_width_us)
        settings.update(pw_us=pulse_width_us, pressure_psi=0.6)
    _apply(experiment, stock, volume, phase="synthetic_characterization", **settings)
    plan = _water_plan(experiment, volume, round(90 / volume))
    assert plan.stocks[0].calibration_record_key
    return plan


@pytest.mark.sil_lifecycle
def test_water96_import_and_calibration(rack_app, qtbot, tmp_path):
    initial = import_water96(rack_app, qtbot, tmp_path)
    context, _, errors = rack_app
    calibrate_water96(context.model.experiment_model, initial)
    assert not errors, errors


@pytest.mark.sil_lifecycle
def test_water96_action_preserves_other_work(rack_app, qtbot, tmp_path, monkeypatch):
    from tools.qualification.hil import water96_design

    context, _, errors = rack_app
    view = context.view
    model = context.model.experiment_model
    root = Path(model.experiments_root)
    assert root.is_relative_to(tmp_path)
    notices = []
    monkeypatch.setattr(view, "popup_message", lambda title, text: notices.append((title, text)))
    button = water96_design.install_water96(view)
    view.show_well_plate_tab()
    qtbot.waitUntil(button.isVisible)
    assert view.well_plate_widget.design_experiment_button.isVisible()
    assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())

    bad = tmp_path / "invalid.csv"
    bad.write_text("Well,Water (x)\nA1,1\n", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(water96_design, "_SOURCE", bad)
        button.click()
        assert "96-well" in notices.pop()[1]
        assert button.isEnabled()

    button.click()
    # A different draft appears while the import worker is still calculating.
    model.unsaved_changes = True
    model.metadata["name"] = "Unsaved work"
    qtbot.waitUntil(button.isEnabled)
    assert "empty session" in notices.pop()[1] and model.metadata["name"] == "Unsaved work"
    assert model.unsaved_changes and not model.experiment_dir_path
    model.unsaved_changes = False
    model.initialize_experiment()
    original = Path(model.experiment_file_path)
    saved = original.read_bytes()
    button.click()
    assert "empty session" in notices.pop()[1]
    assert Path(model.experiment_file_path) == original and original.read_bytes() == saved
    assert not (root / "Water96").exists()
    assert not errors


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("rack_app", [3.0], indirect=True, ids=["qt"])
def test_water96_print_pause_and_return(rack_app, qtbot, tmp_path, experiment_model_factory, monkeypatch):
    """Carry the imported plate through the real Qt controls on an isolated simulator."""
    from Machine_FreeRTOS import DISPENSE_COMMAND_TYPES
    from MotionPositionContract import canonicalize_position
    from tools.qualification.hil.array_observer import snapshot
    from tools.qualification.hil.water96_design import install_water96
    from tools.virtual_workflows.page_drivers import ArrayDriver, CalibrationDialogDriver, RackDriver

    context, controls, errors = rack_app
    model, machine, controller = context.model, context.machine, context.controller
    experiment = model.experiment_model
    root = Path(experiment.experiments_root)
    assert root.is_relative_to(tmp_path)
    existing = root / "Water96"
    existing.mkdir(parents=True)
    (existing / "experiment_design.json").write_bytes(b"existing design")
    view = context.view
    view.show_well_plate_tab()
    assert view.findChild(QPushButton, "loadWater96Button") is None
    notices = []
    monkeypatch.setattr(view, "popup_message", lambda title, text: notices.append((title, text)))
    button = install_water96(view)
    qtbot.waitUntil(button.isVisible)
    assert button.text() == "Load Water96"
    before = list(machine.command_event_history)
    qtbot.mouseClick(button, Qt.LeftButton)
    qtbot.waitUntil(lambda: button.text() == "Water96 loaded" or bool(notices))
    assert not notices, notices
    assert not button.isEnabled()
    assert model.rack_model.gripper_printer_head is None
    assert before == list(machine.command_event_history)
    assert Path(experiment.experiment_dir_path) == root / "Water96-2"
    assert (existing / "experiment_design.json").read_bytes() == b"existing design"
    button.click()
    assert not (root / "Water96-3").exists()
    initial, = _water_plan(experiment, 9, 10).stocks
    assert not initial.calibration_record_key
    assert experiment.metadata["replicates"] == 1
    assert experiment.metadata["final_reaction_volume_nL"] == 90
    assert experiment.metadata["printed_volume_tolerance_nL"] == 0
    rack = RackDriver(context)
    index = rack.find_slot_for_stock(initial.stock_id)
    assert index == 0  # Operator slot 1
    head = model.rack_model.slots[index].printer_head
    rack.set_slot_volume(index, 20.0)
    rack.confirm_and_load(index)
    assert model.rack_model.gripper_printer_head is head
    configure_water(controls, pulse_width_us=1800)

    array = ArrayDriver(context)
    notices.clear()
    array.click_with_message_boxes(array.control, [("Start Print Array", QMessageBox.Yes)])
    assert notices and "Calibrate Printer Head" in notices[-1][1], notices
    assert controller.get_array_run_state() == "idle"
    assert not any(event.get("command_type") == "DISPENSE" for event in machine.command_event_history)
    monkeypatch.setattr(view, "popup_message", lambda *args: None)

    # The simulator predicts 18 nL at 1800 us. Applying it halves every planned count.
    calibration = CalibrationDialogDriver(context.app, controls.open_calibration_dialog())
    result = calibration.generate_from_tab("droplet")
    calibration.select_result(result["synthetic_result_fingerprint"])
    calibration.apply_selected()
    calibration.close()
    plan = _water_plan(experiment, 18, 5)
    stock, = plan.stocks
    assert stock.calibration_record_key and stock.printer_head_id == head.printer_head_id
    targets = {w.well_id: w.dispenses[0].target_dispenses for w in plan.wells}

    # The simulator's completed-command history is bounded. Observe each dispense as it starts.
    observed, canceled = [], []
    get_position = model.machine_model.get_current_position_dict_capital

    def observe(event):
        if event["event"] == "canceled":
            canceled.append(event)
        if event["event"] == "executing" and event["command_type"] in DISPENSE_COMMAND_TYPES:
            observed.append((machine.command_queue.queue[0], get_position()))

    def check_progress(state, count):
        saved = snapshot(experiment)
        current, checkpoint, progress = saved.decode()
        assert not errors, errors
        assert current.plan_id == plan.plan_id and current.stocks == plan.stocks
        assert current.wells == plan.wells
        assert current.state.value == state and not checkpoint.reviews
        assert len(observed) == count
        credited = {}
        for command, position in observed:
            well = command.kwargs["well_id"]
            assert command.status == "Completed" and command.command_type == "DISPENSE"
            assert command.kwargs["stock_id"] == stock.stock_id
            assert well not in credited and command.param1 == targets[well]
            # No whole native step should remain to reach the requested well.
            target = model.well_plate.get_well(well).get_coordinates()
            assert canonicalize_position(position, target)["canonical_position"] == position, well
            credited[well] = command.param1
        if state == "completed":
            assert not checkpoint.intents
        else:
            assert all(i.well_id not in credited for i in checkpoint.intents)
        for well in targets:
            assert progress[well]["reagents"][stock.stock_id]["added_droplets"] == credited.get(well, 0)
        return saved

    machine.command_lifecycle_changed.connect(observe)
    array.start()
    array.wait_until(lambda: errors or len(observed) >= 48, "48th dispense", timeout_seconds=60)
    assert not errors, errors
    current = observed[-1][0]
    assert current.status == "Executing"
    array.choose_pause_action("Keep Paused")
    array.wait_until(lambda: current.status == "Completed", "paused dispense settled")
    assert machine.state.transport_paused and model.machine_model.paused
    check_progress("active", 48)
    assert not command_types_since(machine, current.command_number, "executing")
    array.choose_pause_action("Resume Entire Array")
    assert not machine.state.transport_paused and not model.machine_model.paused

    array.wait_until(lambda: controller.get_array_run_state() == "idle" and machine.check_if_all_completed(),
                     "finished array and park", timeout_seconds=60)
    done = check_progress("completed", 96)
    assert not machine.state.print_profile_enabled
    park = model.location_model.get_location_dict("pause")
    target = canonicalize_position(observed[-1][1], dict(park, Z=park["Z"] - 5000))
    assert get_position() == controller.expected_position == target["canonical_position"]
    rack.unload(index)
    assert model.rack_model.slots[index].printer_head is head
    assert model.rack_model.gripper_printer_head is None
    assert not errors, errors
    assert len(observed) == 96 and not canceled
    assert machine.ser is None
    check_after_return(experiment_model_factory, experiment, done)
