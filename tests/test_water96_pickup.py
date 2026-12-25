"""Drive the admitted pickup workflow in the isolated Qt app."""

import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QMainWindow, QMessageBox, QPushButton

from Machine_FreeRTOS import DISPENSE_COMMAND_TYPES
from MotionPositionContract import canonicalize_position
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
        settled = [action for action in actions if action in ("load", "unload")]
        return dict(failure=None, writes={}, settled=[] if fault == "no withdrawal" else settled)

    machine = SimpleNamespace(
        pickup_click=click, pickup_evidence=evidence, stop_pickup=Mock(), _regulator_session=1,
        command_queue=ctx.machine.command_queue, check_if_all_completed=ctx.machine.check_if_all_completed,
        rack_idle=ctx.machine.check_if_all_completed,
    )
    return SimpleNamespace(view=window, machine=machine, controller=controller, model=ctx.model)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("stop", [
    None, "before load", "before return", "before disconnect", "revoked", "refused",
    "unexpected dialog", "changed head", "changed slot", "changed stock", "evidence failure", "gripper prompt",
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
        if stage == "prepared" and stop == "changed slot":
            model.rack_model.slots[0].number = 1
        if stage == "prepared" and stop == "changed stock":
            model.rack_model.slots[0].printer_head.stock_solution = None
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
        elif stop in ("changed slot", "changed stock"):
            reason = "slot assignment" if stop == "changed slot" else "plan, stock, head or volume"
            assert reason in stages[-1][1]["reason"] and len(pressed) == 4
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


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("mode, change", [
    ("pickup", dict(head_id="other")),
    ("calibration", dict(stock_id="other")),
    ("print", dict(slot=2)),
    ("print", dict(plan_id="other")),
    ("pickup", dict(volume_ul=200.0)),
])
def test_head_assignment_mismatch_before_confirm(rack_app, qtbot, monkeypatch, mode, change):
    ctx, controls, errors = rack_app
    controls.disconnect()
    setup = install_water96(ctx.view)
    stages, pressed = [], []
    slot_button = ctx.view.rack_box.slot_widgets[0][2]
    slot_button.pressed.connect(lambda: pressed.append(slot_button.text()))
    prepare = water96_pickup._Pickup.prepare

    def mismatch(session):
        # Hand the real per-head operation an assignment different from the observed one.
        observed = yield from prepare(session)
        return replace(observed, **change)

    def operator():
        dialog = ctx.app.activeModalWidget()
        if isinstance(dialog, VolumeDialog):
            dialog.volume_spinbox.setValue(24.25)
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Update volume").click()

    monkeypatch.setattr(water96_pickup._Pickup, "prepare", mismatch)
    timer = QTimer()
    if mode == "pickup":
        timer.timeout.connect(operator)
        timer.start(10)
    try:
        session = water96_pickup.install_pickup(
            ctx.app, ctx, setup, lambda: False, lambda stage, **data: stages.append((stage, data)),
            calibration=mode != "pickup", printing=mode == "print")
        qtbot.waitUntil(lambda: not session.timer.isActive(), timeout=10000)
    finally:
        timer.stop()
    assert not errors and not pressed
    assert [stage for stage, _ in stages] == ["homed", "failed"]
    assert "assignment" in stages[-1][1]["reason"]
    rack = ctx.model.rack_model
    assert not rack.slots[0].confirmed and rack.gripper_printer_head is None
    assert rack.slots[0].printer_head.get_current_volume() == (24.25 if mode == "pickup" else 200.0)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", [None, "changed head", "wrong stock", "wrong lock", "unsafe return",
                                   "park refused", "stale park"])
def test_calibration_uses_supplied_volume_and_parks_after_verified_return(rack_app, qtbot, monkeypatch, fault):
    """Isolate the two saved moves and custody decisions from camera processing."""
    from tests.test_execution_two_stock_workflow import _apply

    ctx, controls, errors = rack_app
    controls.disconnect()
    actions, records, prompts, closed, pressed = [], [], [], [], []
    cleanup = []
    guarded = _guarded_controls(ctx, qtbot, actions, fault)
    view, model = ctx.view, ctx.model
    monkeypatch.setattr(ctx.app, "quit", lambda: closed.append(True))
    setup = install_water96(view)
    for button in (view.coordinates_box.home_button, *view.coordinates_box.location_buttons.values()):
        button.pressed.connect(lambda b=button: pressed.append(b.text()))

    def calibrate_head(session):
        assert session.calibration and session.assignment.volume_ul == session.head.get_current_volume() == 200.0
        camera = canonicalize_position(session.model.get_current_position_dict_capital(),
                                       model.location_model.get_location_dict("camera"))["canonical_position"]
        yield from session.move_to("camera")
        assert session.model.get_current_position_dict_capital() == camera
        # No unsolicited mouse or keyboard action, even during a nested Qt event loop.
        other = QPushButton(view)
        other.clicked.connect(lambda: pressed.append("unexpected"))
        other.show()
        qtbot.mouseClick(other, Qt.LeftButton)
        qtbot.keyClick(other, Qt.Key_Space)
        pause = guarded.view.connection_widget.pause_machine_button = QPushButton(view)
        paused = []
        pause.clicked.connect(lambda: paused.append(True))
        pause.show()
        qtbot.mouseClick(pause, Qt.LeftButton)
        assert paused == [True]
        session.tick()
        if fault == "changed head":
            session.head.printer_head_id = "other"
            try:
                yield
            finally:
                # Production interruption emits a synchronous, OK-only warning.
                cleanup.append(records[-1][0])
                warning = QMessageBox(QMessageBox.Warning, "Calibration Error", "Interrupted", QMessageBox.Ok, view)
                QTimer.singleShot(0, lambda: qtbot.mouseClick(warning.button(QMessageBox.Ok), Qt.LeftButton))
                QTimer.singleShot(1000, warning.reject)
                cleanup.append(warning.exec())
        # The hardware sweep locks the plan before any results are applied.
        session.awaiting_calibration_lock = True
        session.experiment.lock_execution_plan("printing_started" if fault == "wrong lock" else "calibration_started")
        yield
        assert session.plan is session.experiment.get_execution_plan_snapshot()
        assert not session.awaiting_calibration_lock
        session.applying_calibration = True
        _apply(session.experiment, session.plan.stocks[0], 10.0, printer_head=session.head)
        yield
        session.plan = session.experiment.get_execution_plan_snapshot()
        session.applying_calibration = False
        stock_id = "other" if fault == "wrong stock" else session.head.get_stock_id()
        return dict(stock_id=stock_id, measured_nl=10.0, drops_per_well=9)

    monkeypatch.setitem(sys.modules, "tools.qualification.hil.water96_calibration",
                        SimpleNamespace(calibrate_head=calibrate_head))

    def record(stage, **payload):
        records.append((stage, payload))
        if stage == "returned" and fault == "park refused":
            view.coordinates_box.location_buttons["home"].setEnabled(False)
        if stage == "returned" and fault == "stale park":
            # Even a matching final XYZ cannot prove this move with old telemetry.
            read = model.machine_model.get_position_telemetry_snapshot
            old = read()
            monkeypatch.setattr(model.machine_model, "get_position_telemetry_snapshot",
                                lambda **kw: read(**kw) if kw else old)
        if stage == "parked":
            assert model.machine_model.get_current_position_dict_capital() == model.location_model.get_location_dict("home")
            assert model.rack_model.gripper_printer_head is None
            assert ctx.machine.check_if_all_completed()

    def operator():
        dialog = ctx.app.activeModalWidget()
        if isinstance(dialog, QMessageBox) and dialog.objectName() == "water96Observation":
            prompts.append(dialog.windowTitle())
            reject = fault == "unsafe return" and len(prompts) == 2
            dialog.button(QMessageBox.Cancel if reject else QMessageBox.Ok).click()

    timer = QTimer()
    timer.timeout.connect(operator)
    timer.start(20)
    try:
        water96_pickup.install_pickup(ctx.app, guarded, setup, lambda: False, record, calibration=True)
        qtbot.waitUntil(lambda: bool(closed) or bool(records and records[-1][0] == "failed"), timeout=10000)
    finally:
        timer.stop()
    assert not errors
    stages = dict(records)
    assert stages["prepared"]["volume_ul"] == 200.0
    assert pressed[:2] == ["Home Motors", "Camera"], records
    assert "unexpected" not in pressed
    if fault:
        assert "failed" in stages and not closed and "parked" not in stages, records
        if fault == "stale park":
            assert actions[-1] == "park" and "Home Position unverified" in stages["failed"]["reason"]
            return
        assert "park" not in actions
        if fault in ("changed head", "wrong stock", "wrong lock"):
            assert "unload" not in actions and "calibrated" not in stages
            if fault == "changed head":
                assert cleanup == ["failed", QMessageBox.Ok]
            if fault == "wrong stock":
                assert "Calibration not applied" in stages["failed"]["reason"]
            if fault == "wrong lock":
                assert "Unexpected calibration lock" in stages["failed"]["reason"]
        elif fault == "unsafe return":
            assert "returned" not in stages
        else:
            assert "returned" in stages
        return
    assert "failed" not in stages, stages.get("failed")
    assert actions == ["enable", "home", "load", "camera", "unload", "park"], records
    assert pressed == ["Home Motors", "Camera", "Home Position"]
    assert len(prompts) == 2
    assert [stage for stage, _ in records] == [
        "homed", "prepared", "pickup_requested", "held", "calibrated", "returned", "parked", "complete",
    ]
    stock_id = model.rack_model.slots[0].printer_head.get_stock_id()
    assert stages["calibrated"] == dict(stages["prepared"], stock_id=stock_id, measured_nl=10.0, drops_per_well=9)
    assert stages["returned"] == stages["prepared"]
    target = model.location_model.get_location_dict("home")
    assert stages["parked"] == dict(stages["prepared"], target_xyz=target, reported_xyz=target)
    assert closed == [True] and not model.machine_model.is_connected()


@pytest.mark.sil_lifecycle
def test_water96_calibration_and_park_through_operator_controls(rack_app, qtbot, monkeypatch):
    """Exercise both halves together, supplying only the two physical observations in SIL."""
    from tools.qualification.hil.water96_calibration import verify_saved

    ctx, controls, errors = rack_app
    controls.disconnect()
    app, view, model = ctx.app, ctx.view, ctx.model
    setup = install_water96(view)
    observations, pressed, records, closed = [], [], [], []
    monkeypatch.setattr(app, "quit", lambda: closed.append(True))
    buttons = view.coordinates_box
    for button in (buttons.home_button, buttons.location_buttons["camera"],
                   view.pressure_box.calibrate_pressure_button, buttons.location_buttons["home"]):
        button.pressed.connect(lambda b=button: pressed.append(b.text()))

    def operator():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QMessageBox) and dialog.objectName() == "water96Observation":
            observations.append(model.rack_model.gripper_printer_head)
            dialog.button(QMessageBox.Ok).click()

    def record(stage, **payload):
        if stage == "parked":
            assert ctx.machine.check_if_all_completed()
            assert model.machine_model.get_current_position_dict_capital() == model.location_model.get_location_dict("home")
            assert not model.machine_model.regulating_print_pressure and not model.machine_model.regulating_refuel_pressure
            assert not any(event["command_type"] in DISPENSE_COMMAND_TYPES for event in ctx.machine.command_event_history)
        records.append((stage, payload))

    timer = QTimer()
    timer.timeout.connect(operator)
    timer.start(20)
    try:
        session = water96_pickup.install_pickup(app, ctx, setup, lambda: False, record, calibration=True)
        qtbot.waitUntil(lambda: not session.timer.isActive(), timeout=20000)
    finally:
        timer.stop()
    assert not errors and closed == [True], (records[-1:], errors)
    assert [stage for stage, _ in records] == [
        "homed", "prepared", "pickup_requested", "held", "calibrated", "returned", "parked", "complete",
    ]
    assert pressed == ["Home Motors", "Camera", "Calibrate Printer head", "Home Position"]
    assert observations == [model.rack_model.slots[0].printer_head, None] and observations[0] is not None
    evidence = dict(records)["prepared"]
    assert evidence["volume_ul"] == 200 and not model.machine_model.is_connected()
    saved = verify_saved(model.experiment_model.experiment_dir_path, evidence["plan_id"], evidence["head_id"], 200)
    assert dict(records)["calibrated"] == dict(evidence, **saved, simulated=True, image_sha256=None)
