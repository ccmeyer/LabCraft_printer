"""Stop a simulated Water96 pass, reload and review a new imager measurement."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialogButtonBox, QMessageBox

from CalibrationClasses.RecalibrationReview import RecalibrationDialog
from CalibrationClasses.View import DropletImagingDialog
from Machine_FreeRTOS import DISPENSE_COMMAND_TYPES
from rack_transfer_helpers import check_after_return, configure_water, rack_app
from test_execution_two_stock_workflow import _files
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.water96_design import install_water96
from tools.qualification.hil.water96_recalibration import verify_recalibration
from tools.qualification.hil.water96_replay import verified_stop
from tools.virtual_workflows.page_drivers import ArrayDriver, CalibrationDialogDriver, RackDriver


@pytest.mark.parametrize("result", [None, {"ok": "yes"}, RuntimeError("lost session")])
def test_stopped_apply_refuses_unverified_simulator_readiness(result):
    def availability(profile):
        if isinstance(result, Exception):
            raise result
        return result

    dialog = SimpleNamespace(
        controller=SimpleNamespace(get_array_run_state=lambda: "resume_ready",
                                   machine=SimpleNamespace(check_if_all_completed=lambda: True)),
        model=SimpleNamespace(), simulation_workflow_mode=True,
        _bridge_result_mode_pair=lambda row: ("droplet", "droplet"),
        _synthetic_profile_for_target_mode=lambda mode: "nominal_droplet",
        synthetic_availability_callback=availability,
    )
    row = {"synthetic": True, "_transient_candidate_id": "test"}
    check = DropletImagingDialog._validate_selected_characterization_candidate(dialog, row, require_idle=True)
    assert check["ok"] is False and check["code"] == "application_busy"
    assert "Cannot verify synthetic recalibration readiness" in check["message"]


def _measure(ctx, controls, width):
    configure_water(controls, pulse_width_us=width)
    driver = CalibrationDialogDriver(ctx.app, controls.open_calibration_dialog())
    result = driver.generate_from_tab("droplet")
    driver.select_result(result["synthetic_result_fingerprint"])
    return driver


def _review(driver, completed, replacement, reason=None):
    seen = []

    def answer():
        dialog = driver.app.activeModalWidget()
        if dialog is None or dialog is driver.dialog:
            return
        if isinstance(dialog, QMessageBox) and dialog.windowTitle() == "Applied" and reason:
            seen.append("Applied")
            dialog.accept()
            return
        if not isinstance(dialog, RecalibrationDialog) or seen:
            seen.append((dialog.windowTitle(), getattr(dialog, "text", lambda: "")()))
            dialog.reject()
            return
        try:
            seen.append((set(dialog.completed), dialog.replacement))
            buttons = dialog.findChild(QDialogButtonBox)
            if reason is None:
                buttons.button(QDialogButtonBox.Cancel).click()
                return
            apply, = (b for b in buttons.buttons() if buttons.buttonRole(b) == QDialogButtonBox.AcceptRole)
            dialog.ack.click()
            apply.click()
            assert dialog.isVisible() and dialog.error.text()
            dialog.reason.setText(reason)
            apply.click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    timer = QTimer()
    timer.timeout.connect(answer)
    timer.start(20)
    try:
        driver.dialog.bridge_apply_btn.click()
    finally:
        timer.stop()
    expected = [(completed, replacement)]
    if reason:
        expected.append("Applied")
    assert seen == expected, driver.dialog.bridge_status_label.text()


def _deregulate(ctx, controls):
    model = ctx.model.machine_model
    assert model.regulating_print_pressure and model.regulating_refuel_pressure
    controls.click(ctx.view.pressure_box.pressure_regulation_button)
    controls.wait_until(lambda: not model.regulating_print_pressure and not model.regulating_refuel_pressure
                        and ctx.machine.check_if_all_completed(), "pressure shutdown")


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("rack_app", [10.0], indirect=True)
@pytest.mark.parametrize("replacement", [False, True], ids=["reload", "replacement"])
def test_water96_recalibration(rack_app, qtbot, tmp_path, experiment_model_factory, replacement):
    ctx, controls, errors = rack_app
    ctrl, machine, model = ctx.controller, ctx.machine, ctx.model
    assert ctrl.runtime_context.is_simulation
    experiment = model.experiment_model
    ctx.view.show_well_plate_tab()
    setup = install_water96(ctx.view)
    qtbot.waitUntil(setup.isVisible)
    setup.click()
    qtbot.waitUntil(lambda: setup.text() == "Water96 loaded")
    rack, array = RackDriver(ctx), ArrayDriver(ctx)
    head = model.rack_model.slots[0].printer_head
    rack.set_slot_volume(0, 200.0)
    rack.confirm_and_load(0)
    assert model.rack_model.gripper_printer_head is head
    initial = _measure(ctx, controls, 1800)
    initial.apply_selected()
    initial.close()
    plan = experiment.get_execution_plan_snapshot()
    assert plan.stocks[0].printer_head_id == head.printer_head_id
    assert plan.stocks[0].effective_volume_nL == 18
    commands = []

    def observe(event):
        if event["event"] == "executing" and event["command_type"] in DISPENSE_COMMAND_TYPES:
            commands.append(machine.command_queue.queue[0])

    machine.command_lifecycle_changed.connect(observe)
    array.start()
    array.wait_until(lambda: ctrl.get_loaded_array_control_state()["completed_well_count"] >= 24,
                     "first 24 credits", timeout_seconds=60)
    array.request_soft_stop()
    array.wait_until(lambda: ctrl.get_array_run_state() == "resume_ready" and machine.check_if_all_completed(),
                     "settled stop")
    stopped, count = verified_stop(experiment, plan, 24)
    completed = {cmd.kwargs["well_id"] for cmd in commands}
    assert len(completed) == len(commands) == count
    assert all(cmd.status == "Completed" and cmd.param1 == 5 for cmd in commands)
    assert not errors, errors
    _deregulate(ctx, controls)
    rack.unload(0)
    assert model.rack_model.slots[0].printer_head is head and model.rack_model.gripper_printer_head is None
    if replacement:
        head = _replace_head(ctx, head)
    rack.confirm_and_load(0)
    assert model.rack_model.gripper_printer_head is head
    assert verified_stop(experiment, plan, 24) == (stopped, count)
    new = _measure(ctx, controls, 1300)
    assert not errors, errors
    before = _files(experiment)
    _review(new, completed, replacement)
    assert not errors, errors
    assert before == _files(experiment)
    assert verified_stop(experiment, plan, 24) == (stopped, count)
    reason = "Changed pulse width after reloading Water"
    _review(new, completed, replacement, reason)
    assert not errors, errors
    new.close()
    revised = experiment.get_execution_plan_snapshot()
    event, = revised.calibration_boundaries
    assert event.printer_head_id == head.printer_head_id
    assert event.reason == reason and set(event.completed_wells) == completed
    assert revised.stocks[0].effective_volume_nL == 9
    assert len(commands) == count
    array.resume()
    array.wait_until(lambda: ctrl.get_array_run_state() == "idle" and machine.check_if_all_completed(),
                     "completed remaining wells", timeout_seconds=60)
    done = snapshot(experiment)
    assert done.decode()[0].state.value == "completed"
    assert len(commands) == 96
    assert {cmd.kwargs["well_id"] for cmd in commands} == {w.well_id for w in plan.wells}
    for i, cmd in enumerate(commands):
        assert cmd.status == "Completed" and cmd.param1 == (5 if i < count else 10)
    _deregulate(ctx, controls)
    rack.unload(0)
    assert model.rack_model.slots[0].printer_head is head and model.rack_model.gripper_printer_head is None
    controls.park_at_home_position()
    controls.disconnect()
    assert not model.machine_model.is_connected()
    assert not errors, errors
    check_after_return(experiment_model_factory, experiment, done)
    proof = verify_recalibration(experiment.experiment_dir_path, stopped, reason, replacement=replacement)
    assert proof["before_count"] == count
    assert (proof["previous_drops_per_well"], proof["drops_per_well"]) == (5, 10)
    case = "replacement" if replacement else "reload"
    (tmp_path / f"water96-{case}.json").write_text(json.dumps(dict(simulated=True, **proof)))


def _replace_head(ctx, original):
    # Supply a same-stock spare in the simulated fixture. All rack changes use the UI.
    assert ctx.controller.runtime_context.is_simulation
    manager = ctx.model.printer_head_manager
    manager.create_printer_heads(ctx.model.stock_solutions)
    spare, = (head for head in manager.get_unassigned_printer_heads()
              if head.get_stock_id() == original.get_stock_id())
    ctx.model._apply_runtime_printer_head_identity(spare)
    assert spare.printer_head_id and spare.printer_head_id != original.printer_head_id
    ctx.view.rack_box.update_all_slots()
    ctx.pump_events()
    rack = RackDriver(ctx)
    rack.swap_unassigned_head(0, original.get_stock_id())
    assert ctx.model.rack_model.slots[0].printer_head is spare
    assert original in manager.get_unassigned_printer_heads()
    rack.set_slot_volume(0, 200.0)
    return spare
