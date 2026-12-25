"""Exercise a failed imager sweep and an inspected return in the isolated Qt app."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from rack_transfer_helpers import rack_app
from tools.hil_pilot_contract import LC001_UART
from tools.qualification.hil import water96_pickup
from tools.qualification.hil.water96_design import install_water96
from tools.qualification.hil.water96_pickup import install_pickup


FAULT = "Water96 pickup stopped: unacknowledged imager trigger"


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", [None, "decline return", "decline park", "changed head", "lost session",
                                   "unverified pressure", "lost Home", "secondary fault", "no permit",
                                   "calibration only"])
def test_failed_imager_inspected_return(rack_app, qtbot, monkeypatch, fault):
    ctx, controls, errors = rack_app
    controls.disconnect()
    view, ctrl, model, sim = ctx.view, ctx.controller, ctx.model, ctx.machine
    setup = install_water96(view)
    manager = model.calibration_manager
    box = view.pressure_box
    records, prompts, pressed, closed, actions = [], [], [], [], []
    monkeypatch.setattr(ctx.app, "quit", lambda: closed.append(True))
    for button in (box.pressure_regulation_button, view.well_plate_widget.start_print_array_button,
                   view.rack_box.slot_widgets[0][2], view.coordinates_box.location_buttons["home"]):
        button.pressed.connect(lambda b=button: pressed.append(b.text()))

    # The real controller and buttons use only the simulated machine. Substitute
    # the guard API when entering the imager and inject a single failed capture.
    state = dict(failure=None, settled=["load"])

    def interrupted():
        state.update(failure=FAULT, recovery=None if fault == "no permit" else "available")

    def start(*args, **kwargs):
        model.experiment_model.lock_execution_plan("calibration_started")
        manager._droplet_calibration_sequence_state.update(status="running")
        manager._emit_droplet_calibration_sequence_state_changed()
        manager_started.append(True)

    launch = box._launch_simulation_calibration_dialog
    manager_started = []

    def imager():
        dialog = launch()
        assert dialog.camera_free_mode
        # Keep the camera-free dialog, but exercise the real Stop branch
        # instead of producing an immediate synthetic measurement.
        dialog.simulation_workflow_mode = False
        manager.set_start_pressure(0.6)
        dialog._start_volume_calibration = start
        dialog.calibrate_all_button.pressed.connect(lambda: pressed.append(dialog.calibrate_all_button.text()))
        return dialog

    monkeypatch.setattr(box, "_launch_simulation_calibration_dialog", imager)
    monkeypatch.setattr(ctrl, "get_machine_port", lambda: LC001_UART)
    monkeypatch.setattr(ctrl, "stop_calibration", lambda: ctrl._on_droplet_calibration_workflow_interrupted(
        {"reason": "calibration_stop"}))

    def begin():
        actions.append("begin")
        state["recovery"] = "cleanup"

    def end():
        assert box.calibration_session_is_idle() and manager.is_idle()
        assert not model.machine_model.regulating_print_pressure and not model.machine_model.regulating_refuel_pressure
        assert sim.check_if_all_completed()
        actions.append("end")
        state["recovery"] = "unload"

    def recover(action, click):
        assert state["recovery"] == action and sim.check_if_all_completed()
        actions.append(action)
        click()
        if action == "unload":
            state.update(recovery="park", settled=["load", "unload"])
        else:
            state.update(recovery="done")

    def ready():
        if fault == "unverified pressure" and "Deregulate Pressure" in pressed:
            # Advance only the driver's deadline. The pressure buttons alone
            # cannot prove settled post-shutdown status.
            monkeypatch.setattr(water96_pickup, "time", SimpleNamespace(monotonic=lambda: 1e10))
            return False
        return sim.check_if_all_completed()

    machine = SimpleNamespace(
        _regulator_session=1, command_queue=sim.command_queue, check_if_all_completed=sim.check_if_all_completed,
        convert_to_raw_pressure=sim.convert_to_raw_pressure, rack_idle=sim.check_if_all_completed,
        pickup_click=lambda action, click: click(), pickup_evidence=lambda: state.copy(),
        begin_pickup_calibration=lambda: None, pickup_cleanup_ready=ready,
        begin_pickup_cleanup=begin, end_pickup_cleanup=end, pickup_recovery_click=recover,
        stop_pickup=lambda reason: actions.append("stop"),
    )

    def record(stage, **payload):
        records.append((stage, payload))
        if stage == "held":
            session.machine, session.simulation = machine, False
        if stage == "failed" and fault == "secondary fault":
            state["recovery"] = None
        if stage == "return_requested":
            if fault == "changed head":
                session.head.printer_head_id = "other"
            if fault == "lost session":
                machine._regulator_session += 1
            if fault == "lost Home":
                monkeypatch.setattr(session.model, "get_motion_trust_epoch", lambda: session.epoch + 1)

    def operator():
        dialog = ctx.app.activeModalWidget()
        if isinstance(dialog, QMessageBox) and dialog.objectName() == "water96Observation":
            prompts.append(dialog.text())
            decline = (fault == "decline return" and len(prompts) == 2) or (fault == "decline park" and len(prompts) == 3)
            dialog.button(QMessageBox.Cancel if decline else QMessageBox.Ok).click()
        elif isinstance(dialog, QMessageBox) and not session.timer.isActive():
            # Nonrecoverable interruption leaves its warning for human review.
            dialog.reject()
        elif manager_started and not state["failure"] and not session.awaiting_calibration_lock:
            interrupted()

    timer = QTimer()
    timer.timeout.connect(operator)
    timer.start(20)
    try:
        session = install_pickup(ctx.app, ctx, setup, lambda: False, record, calibration=True,
                                 printing=fault != "calibration only")
        qtbot.waitUntil(lambda: not session.timer.isActive(), timeout=15000)
    finally:
        timer.stop()
    stages = [stage for stage, _ in records]
    assert not errors and "Start Array" not in pressed and "complete" not in stages, records
    assert stages[:5] == ["homed", "prepared", "pickup_requested", "held", "failed"], records
    assert records[4][1]["reason"] == FAULT, records
    if fault in ("calibration only", "no permit"):
        assert actions == ["stop"] and "Unload" not in pressed and not closed
        return
    if fault:
        assert stages[-1] == "cleanup_failed" and "park" not in actions and not closed, records
        assert session.custody and actions[-1] == "stop"
        assert ("Unload" in pressed) == (fault == "decline park")
        if fault == "unverified pressure":
            assert "regulator shutdown" in records[-1][1]["reason"] and "cleanup_verified" not in stages
        return
    assert stages[5:] == ["cleanup_verified", "return_requested", "returned", "parked"], records
    assert actions == ["begin", "end", "unload", "park"]
    assert pressed[-4:] == ["Stop Calibration", "Deregulate Pressure", "Unload", "Home Position"]
    assert len(prompts) == 3 and "secure" in prompts[1] and "seated" in prompts[2]
    assert all(p == records[1][1] for _, p in records[5:8])
    assert records[-1][1]["reported_xyz"] == model.location_model.get_location_dict("home")
    assert closed == [True] and not model.machine_model.is_connected()
