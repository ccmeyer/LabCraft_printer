"""Drive the admitted pickup workflow in the isolated Qt app."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow, QMessageBox, QPushButton

from Machine_FreeRTOS import DISPENSE_COMMAND_TYPES
from View import MainWindow
from rack_box import VolumeDialog
from rack_transfer_helpers import rack_app
from tools.hil_pilot_contract import LC001_UART
from tools.qualification.hil import water96_pickup
from tools.qualification.hil.water96_design import install_water96


_popup = MainWindow.popup_message


def _guarded_controls(ctx, qtbot, actions, fault):
    """Present the production guard API to the driver. All buttons still target the simulator."""
    window = QMainWindow()
    qtbot.addWidget(window)
    window.show()
    window.model = ctx.model
    window.speed_profiles_tab = ctx.view.speed_profiles_tab
    window.coordinates_box = ctx.view.coordinates_box
    window.show_well_plate_tab = ctx.view.show_well_plate_tab
    window.rack_box = ctx.view.rack_box
    window.connection_widget = SimpleNamespace(
        machine_connect_button=ctx.view.connection_widget.machine_connect_button,
        simulation_mode=False, legacy_mode=False, machine_default=LC001_UART,
        port_label=SimpleNamespace(text=lambda: "unknown" if fault == "wrong port" else LC001_UART),
    )
    controller = Mock(wraps=ctx.controller, runtime_context=SimpleNamespace(is_simulation=False),
                      error_occurred_signal=ctx.controller.error_occurred_signal, last_rack_refusal=None)
    controller.get_machine_port.return_value = LC001_UART

    def click(action, control):
        actions.append(action)
        control()

    def evidence():
        return dict(failure=None, writes={}, settled=[] if fault == "no withdrawal" else actions[2:])

    machine = SimpleNamespace(
        pickup_click=click, pickup_evidence=evidence, stop_pickup=Mock(), _regulator_session=1,
        command_queue=ctx.machine.command_queue, check_if_all_completed=ctx.machine.check_if_all_completed,
        rack_idle=ctx.machine.check_if_all_completed,
    )
    return SimpleNamespace(view=window, machine=machine, controller=controller, model=ctx.model)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("stop", [
    None, "before load", "before return", "before disconnect", "revoked", "refused",
    "unexpected dialog", "changed head", "evidence failure", "gripper prompt",
    "guarded", "no withdrawal", "wrong port", "stale Home", "expired",
])
def test_attended_pickup_uses_app_controls(rack_app, qtbot, monkeypatch, stop):
    ctx, controls, errors = rack_app
    controls.disconnect()
    app, view, model = ctx.app, ctx.view, ctx.model
    # rack_app suppresses informational notices by default. Run the real handler too.
    monkeypatch.setattr(MainWindow, "popup_message", _popup)
    ctx.controller.error_occurred_signal.connect(view.popup_message)
    setup = install_water96(view)
    stages = []
    prompts = []
    commands = []
    closed = []
    pressed = []
    notices = []
    actions = []
    reader = []
    controls = (_guarded_controls(ctx, qtbot, actions, stop)
                if stop in ("guarded", "no withdrawal", "wrong port") else ctx)
    revoked = stop == "expired"
    if stop == "stale Home":
        # Advance only the driver's result clock while no position evidence is available.
        unavailable = Mock(return_value={"ready": False})
        monkeypatch.setattr(ctx.controller, "_configuration_capture_readiness", unavailable)

        monkeypatch.setattr(water96_pickup, "time", SimpleNamespace(monotonic=lambda: 1000 if unavailable.called else 0))
    monkeypatch.setattr(app, "quit", lambda: closed.append(True))
    for button in (view.connection_widget.machine_connect_button,
                   view.coordinates_box.toggle_motor_button, view.coordinates_box.home_button,
                   setup, view.rack_box.slot_widgets[0][2]):
        button.pressed.connect(lambda b=button: pressed.append(b.text()))
    if stop == "gripper prompt":
        # Inject the idle prompt at publication. The normal modal and its
        # response must still be handled by a human inside the nested event loop.
        release = ctx.machine.set_sequence_pause
        monkeypatch.setattr(ctx.machine, "operator_pause_held", False, raising=False)

        def pause(paused):
            op = getattr(ctx.machine, "_rack_transfer", None)
            if not paused and op and not op.returning:
                op.prompt = op.commands[0]
                ctx.machine.require_gripper_confirmation.emit("OPEN")
            return release(paused)

        monkeypatch.setattr(ctx.machine, "set_sequence_pause", pause)

    def record(stage, **evidence):
        if stage == "pickup_requested" and stop == "evidence failure":
            raise OSError("Could not reserve transfer")
        stages.append((stage, evidence))
        if stage == "pickup_requested" and stop == "refused":
            # A new rejection at actual admission, after the pre-click checks.
            view.rack_box.slot_widgets[0][2].pressed.connect(
                lambda: monkeypatch.setattr(model.machine_model, "is_busy", lambda: True))
        if stage in ("pickup_requested", "held") and stop == "guarded":
            # The journal flush held the Qt thread while a serial callback arrived.
            idle = controls.machine.rack_idle
            QTimer.singleShot(0, lambda: reader.append((stage, "callback", actions.copy())))

            def unread():
                reader.append((stage, "pending", actions.copy()))
                controls.machine.rack_idle = idle
                return False

            controls.machine.rack_idle = unread
        if stage == "returned":
            commands.extend(event["command_type"] for event in ctx.machine.command_event_history)

    def operator():
        nonlocal revoked
        dialog = app.activeModalWidget()
        if isinstance(dialog, VolumeDialog):
            prompts.append("volume")
            if stop == "before load":
                dialog.reject()
                return
            dialog.volume_spinbox.setValue(24.25)
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Update volume").click()
        elif isinstance(dialog, QMessageBox) and dialog.objectName() == "water96Observation":
            prompts.append(dialog.windowTitle())
            if stop == "revoked" and len(prompts) == 2:
                revoked = True
            if stop == "changed head" and len(prompts) == 2:
                model.rack_model.gripper_printer_head.printer_head_id = "replacement"
            if stop == "unexpected dialog" and len(prompts) == 2:
                unexpected = QMessageBox(view)
                unexpected.setWindowTitle("Unrelated prompt")
                unexpected.open()
                unexpected.reject()
            cancel = ((stop == "before return" and len(prompts) == 2)
                      or (stop == "before disconnect" and len(prompts) == 3))
            dialog.button(QMessageBox.Cancel if cancel else QMessageBox.Ok).click()
        elif isinstance(dialog, QMessageBox):
            notices.append(dialog.windowTitle())
            dialog.button(QMessageBox.Ok).click()

    timer = QTimer()
    timer.timeout.connect(operator)
    timer.start(10)
    try:
        assert view.speed_profiles_tab.isEnabled()
        water96_pickup.install_pickup(app, controls, setup, lambda: revoked, record)
        assert not view.speed_profiles_tab.isEnabled() and not pressed
        assert not view.speed_profiles_tab.machine_qualification_button.isEnabled()
        assert not view.speed_profiles_tab.regulator_calibration_button.isEnabled()
        qtbot.waitUntil(lambda: bool(closed) or bool(stages and stages[-1][0] in {"failed", "refused"}),
                        timeout=10000)
    finally:
        timer.stop()
    rack = model.rack_model
    if stop == "expired":
        assert "revoked" in stages[-1][1]["reason"] and not pressed
        return
    if stop == "stale Home":
        assert "Timed out" in stages[-1][1]["reason"] and "Home" in stages[-1][1]["reason"]
        assert pressed == ["Connect", "Enable Motors", "Home Motors"]
        return
    if stop == "wrong port":
        assert "connection target" in stages[-1][1]["reason"] and not pressed
        controls.machine.stop_pickup.assert_called_once()
        return
    if stop == "no withdrawal":
        assert "Withdrawal unverified" in stages[-1][1]["reason"]
        assert actions == ["enable", "home", "load"] and prompts == ["volume"]
        assert rack.gripper_printer_head is not None and not closed
        controls.machine.stop_pickup.assert_called_once()
        return
    if stop == "guarded":
        assert actions == ["enable", "home", "load", "unload"], stages
        assert reader == [
            ("pickup_requested", "callback", actions[:2]), ("pickup_requested", "pending", actions[:2]),
            ("held", "callback", actions[:3]), ("held", "pending", actions[:3]),
        ]
        controls.machine.stop_pickup.assert_not_called()
    assert pressed[:4] == ["Connect", "Enable Motors", "Home Motors", "Load Water96"], stages
    if stop == "refused":
        assert stages[-1][0] == "refused" and "busy" in stages[-1][1]["reason"]
        assert notices == ["Head Transfer Blocked"] and len(errors) == 1
        assert pressed[4:] == ["Confirm", "Load"]
        assert rack.gripper_printer_head is None and ctx.machine.check_if_all_completed()
        return
    assert not errors
    assert notices == (["Gripper confirmation required"] if stop == "gripper prompt" else [])
    if stop not in (None, "gripper prompt", "guarded"):
        assert stages[-1][0] == "failed" and not closed
        if stop == "before load":
            assert not rack.slots[0].confirmed and rack.gripper_printer_head is None
        elif stop == "evidence failure":
            assert pressed[4:] == ["Confirm"] and rack.gripper_printer_head is None
        elif stop == "before disconnect":
            assert rack.gripper_printer_head is None and "returned" not in dict(stages)
            assert not view.connection_widget.machine_connect_button.isEnabled()
        else:
            assert rack.gripper_printer_head is not None
            assert not view.connection_widget.machine_connect_button.isEnabled()
            assert "held" not in dict(stages)
            assert pressed[4:] == ["Confirm", "Load"]
        return
    assert pressed[4:] == ["Confirm", "Load", "Unload", "Disconnect"]
    assert [stage for stage, _ in stages] == [
        "homed", "prepared", "pickup_requested", "held", "returned", "complete",
    ], stages
    assert len(prompts) == 3 and prompts[0] == "volume"
    head = rack.slots[0].printer_head
    assert rack.gripper_printer_head is None and head.get_current_volume() == 24.25
    plan = model.experiment_model.get_execution_plan_snapshot()
    assert len(plan.wells) == 96
    for _, evidence in stages[1:5]:
        assert evidence == dict(plan_id=plan.plan_id, head_id=head.printer_head_id, slot=1, volume_ul=24.25)
    assert commands and not set(commands).intersection(DISPENSE_COMMAND_TYPES)
    assert closed == [True] and not model.machine_model.is_connected()
