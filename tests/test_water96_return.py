"""Exercise inspected pre-print returns and refusals in the isolated Qt app."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox

from rack_transfer_helpers import rack_app
from tools.hil_pilot_contract import LC001_UART, START_REFUSED
from tools.qualification.hil import array_observer, water96_calibration, water96_pickup
from tools.qualification.hil.water96_design import install_water96
from tools.qualification.hil.water96_pickup import install_pickup


FAULT = "Water96 pickup stopped: unacknowledged imager trigger"
SWEEP = "Water96 pickup stopped: no eligible fresh measurement"
PREFLIGHT = "Water96 pickup stopped: array preflight rejected"


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", [None, "decline return", "decline park", "changed head", "lost session",
                                   "unverified pressure", "lost Home", "secondary fault", "no permit",
                                   "calibration only", "invalid sweep", "duplicate row", "stale frame", "missing frame",
                                   "pressure_mismatch", "pulse_width_mismatch", "unknown preflight", "start_refused",
                                   "changed position", "unexpected warning", "warning during shutdown", "late intent",
                                   "dock during Start", "revoked during Start"])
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
    sweep = fault in ("invalid sweep", "duplicate row", "stale frame", "missing frame")
    cancelled = fault in ("dock during Start", "revoked during Start")
    start_refused = fault == "start_refused" or cancelled
    preflight = start_refused or fault in (
        "pressure_mismatch", "pulse_width_mismatch", "unknown preflight",
        "changed position", "unexpected warning", "late intent",
    )
    code = "pulse_width_mismatch" if fault == "pulse_width_mismatch" else "pressure_mismatch"
    notices = []

    def interrupted():
        if sweep:
            manager_started.clear()
            manager.captureCompleted.emit()
            manager._complete_droplet_calibration_sequence_queue_success()
            row = dict(phase="sweep", run_id="fixture", printing_mode="droplet", valid=False,
                       invalid_reason="no droplet", pressure_psi=0.6, pw_us=1300)
            rows = [dict(row, pressure_psi=0.8, invalid_reason="poor fit"), row]
            if fault == "duplicate row":
                rows.append(row)
            box._droplet_imager_dialog.summary_table_model.set_rows(rows)
            return
        state.update(failure=FAULT, recovery=None if fault == "no permit" else "available")

    def frame(manager, frames):
        if fault != "missing frame":
            for pressure in (0.6, 0.8):
                frames["other" if fault == "stale frame" else "fixture", pressure] = object()

    def fail_sweep(controller, rejection):
        assert rejection == {"run_id": "fixture", "invalid": [
            {"pressure_psi": 0.6, "invalid_reason": "no droplet"},
            {"pressure_psi": 0.8, "invalid_reason": "poor fit"},
        ]}
        return fail(controller, SWEEP)

    def fail(controller, failure):
        assert controller is ctrl and manager.is_idle() and sim.check_if_all_completed()
        assert model.machine_model.regulating_print_pressure and model.machine_model.regulating_refuel_pressure
        assert not manager.has_open_droplet_calibration_sequence()
        assert (failure in (PREFLIGHT, START_REFUSED)) == preflight
        state.update(failure=failure, recovery="available")
        if failure == START_REFUSED:
            assert state.get("refused") and pressed.count("Start Array") == 1
            return "start_refused"
        return code if preflight else "invalid_measurement"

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
        dialog.bridge_apply_btn.pressed.connect(lambda: pressed.append("Apply"))
        return dialog

    if not preflight:
        monkeypatch.setattr(box, "_launch_simulation_calibration_dialog", imager)
        monkeypatch.setattr(water96_calibration, "_capture_sweep", frame)
    monkeypatch.setattr(ctrl, "get_machine_port", lambda: LC001_UART)
    monkeypatch.setattr(ctrl, "stop_calibration", lambda: ctrl._on_droplet_calibration_workflow_interrupted(
        {"reason": "calibration_stop"}))

    def show_warning():
        notice = QMessageBox(QMessageBox.Warning, "Unexpected warning", "Review\n  before moving. " + "x" * 400,
                             QMessageBox.Ok, view)
        notice.setDetailedText("not part of the evidence")
        notices.append(notice)
        notice.open()
        assert actions[-1] == "stop"  # Fence even inside the current Qt call.

    def begin():
        actions.append("begin")
        state["recovery"] = "cleanup"
        if fault == "warning during shutdown":
            box.pressure_regulation_button.clicked.connect(show_warning)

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
        begin_pickup_array=lambda plan: None,
        pickup_start_rejected=lambda: state.get("refused"),
        pickup_start_settled=sim.check_if_all_completed,
        fail_pickup_start=lambda controller: fail(controller, START_REFUSED),
        fail_pickup_sweep=fail_sweep,
        fail_pickup_preflight=lambda controller: fail(controller, PREFLIGHT),
        stop_pickup=lambda reason: actions.append("stop"),
    )

    def record(stage, **payload):
        records.append((stage, payload))
        if stage == ("calibrated" if preflight else "held"):
            session.machine, session.simulation = machine, False
            if start_refused:
                def refuse(*, evap_plate_dock_confirmed):
                    assert evap_plate_dock_confirmed and not state.get("refused")
                    if not cancelled:
                        state["refused"] = True
                        return
                    state["pending"] = True
                    if fault == "dock during Start":
                        model.machine_model.mark_evap_plate_dock_check_required("after_board_reset")
                    else:
                        session.must_stop = lambda: True

                def cancel():
                    if not state.pop("pending", False):
                        return False  # Disconnect also cancels any outstanding Start.
                    actions.append("cancel")
                    return True

                monkeypatch.setattr(ctrl, "_array_recovery_boundary", lambda: (123, 0))
                monkeypatch.setattr(ctrl, "print_array", refuse)
                monkeypatch.setattr(ctrl, "array_start_pending", lambda: state.get("pending", False))
                monkeypatch.setattr(ctrl, "cancel_pending_array_start", cancel)
                monkeypatch.setattr(ctrl, "advance_pending_array_start", lambda: pytest.fail("Start after change"))
            elif preflight:
                actual = ctrl.get_print_array_imaging_calibration_preflight
                result = dict(actual(), ok=False, code="unexpected" if fault == "unknown preflight" else code)
                assert result["record"]
                monkeypatch.setattr(ctrl, "get_print_array_imaging_calibration_preflight", lambda: result)
        if stage == "failed" and fault == "changed position":
            position = session.model.get_current_position_dict_capital()
            monkeypatch.setattr(session.model, "get_current_position_dict_capital",
                                lambda: dict(position, X=position["X"] + 10))
        if stage == "cleanup_verified" and fault == "unexpected warning":
            show_warning()
        if stage == "failed" and fault == "secondary fault":
            state["recovery"] = None
        if stage == "return_requested":
            if fault == "late intent":
                plan, _, progress = array_observer.snapshot(session.experiment).decode()
                pending = SimpleNamespace(state="clean", intents=["unresolved"])
                observed = SimpleNamespace(decode=lambda: (plan, pending, progress))
                monkeypatch.setattr(array_observer, "snapshot", lambda experiment: observed)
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
        elif isinstance(dialog, QMessageBox) and dialog not in notices and not session.timer.isActive():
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
    assert not errors and pressed.count("Start Array") == int(start_refused) and "complete" not in stages, records
    expected = ["homed", "prepared", "pickup_requested", "held"] + (["calibrated"] if preflight else [])
    assert stages[:len(expected) + 1] == expected + ["failed"], records
    failure = dict(records)["failed"]
    if cancelled:
        assert not closed and session.custody and not ctrl.array_start_pending()
        assert sorted(actions) == ["cancel", "stop"] and "Unload" not in pressed
        assert ("approval changed" if fault == "dock during Start" else "revoked") in failure["reason"]
        return
    if sweep:
        assert "Stop Calibration" not in pressed and "Apply" not in pressed
        assert pressed.count("Calibrate All") == 1, pressed
    if fault in ("missing frame", "stale frame", "duplicate row", "unknown preflight"):
        assert actions == ["stop"] and not closed and session.custody
        assert "reason_code" not in failure and not state["failure"]
        assert "Unload" not in pressed and "Home Position" not in pressed
        assert failure["reason"] == {"missing frame": "Droplet characterization incomplete",
                                     "duplicate row": "No fresh applicable Water96 droplet measurement",
                                     "stale frame": "No fresh applicable Water96 droplet measurement",
                                     "unknown preflight": "Water96 print preflight needs review"}[fault]
        return
    if start_refused:
        assert failure == dict(reason=START_REFUSED, reason_code=fault)
    elif preflight:
        assert failure == dict(reason=PREFLIGHT, reason_code=code)
    elif sweep:
        assert failure == dict(reason=SWEEP, reason_code="invalid_measurement")
    else:
        assert failure == dict(reason=FAULT)
    if fault in ("calibration only", "no permit"):
        assert actions == ["stop"] and "Unload" not in pressed and not closed
        return
    if fault not in (None, "invalid sweep", "pressure_mismatch", "pulse_width_mismatch", "start_refused"):
        assert stages[-1] == "cleanup_failed" and "park" not in actions and not closed, records
        assert session.custody and actions[-1] == "stop"
        assert ("Unload" in pressed) == (fault == "decline park")
        if fault == "unverified pressure":
            assert "regulator shutdown" in records[-1][1]["reason"] and "cleanup_verified" not in stages
        if fault in ("unexpected warning", "warning during shutdown"):
            reason = records[-1][1]["reason"]
            assert stages.count("cleanup_failed") == actions.count("stop") == 1
            assert notices[0].isVisible() and notices[0].clickedButton() is None
            notices[0].reject()
            assert "Unexpected warning" in reason and "Review before moving." in reason
            assert "not part" not in reason and len(reason) < 300
            if fault == "warning during shutdown":
                assert actions == ["begin", "stop"] and "cleanup_verified" not in stages
                assert pressed[-2:] == ["Stop Calibration", "Deregulate Pressure"]
        if fault == "changed position":
            assert "position" in records[-1][1]["reason"].lower() and "return_requested" not in stages
        if fault == "late intent":
            assert "print progress changed" in records[-1][1]["reason"]
        return
    assert stages[-4:] == ["cleanup_verified", "return_requested", "returned", "parked"], records
    assert actions == ["begin", "end", "unload", "park"]
    assert pressed[-3:] == ["Deregulate Pressure", "Unload", "Home Position"]
    assert pressed.count("Stop Calibration") == int(not (sweep or preflight))
    assert len(prompts) == 3 and "secure" in prompts[1] and "seated" in prompts[2]
    assert all(p == records[1][1] for _, p in records[-4:-1])
    assert records[-1][1]["reported_xyz"] == model.location_model.get_location_dict("home")
    assert closed == [True] and not model.machine_model.is_connected()
