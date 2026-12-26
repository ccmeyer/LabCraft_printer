"""An attended Water96 pass through the window on the isolated simulator."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMessageBox

from Machine_FreeRTOS import DISPENSE_COMMAND_TYPES
from rack_transfer_helpers import rack_app, check_after_return
from tools.hil_pilot_contract import LC001_UART
from tools.qualification.hil import water96_array
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.water96_design import install_water96
from tools.qualification.hil.water96_pickup import _Pickup, install_pickup
from tools.qualification.hil.water96_scenario import Water96Scenario, verify_scenario, well_threshold


def _guard_array(monkeypatch, actions):
    """Present the hardware guard API at print time; all controls still target the simulator."""
    run = water96_array.Water96Array.run

    def guarded(array, evidence):
        s = array.s
        machine = s.machine

        def confirm_pause():
            if s.app.activeModalWidget() and "busy" not in actions:
                actions.append("busy")
                return False
            return machine.state.transport_paused

        def click(action, control):
            actions.append(action)
            if action == "pause":
                guard.operator_pause_held = True
            control()
            if action == "resume":
                QTimer.singleShot(0, lambda: setattr(guard, "operator_pause_held", False))

        def verify():
            actions.append("verify")
            return actions.count("verify") == 2

        guard = SimpleNamespace(
            pickup_start_rejected=lambda: False,
            pickup_click=click, pickup_array_paused=confirm_pause, stop_pickup=actions.append,
            begin_pickup_array=lambda plan: actions.append(plan.plan_id), end_pickup_array=lambda: actions.append("end"),
            pickup_evidence=lambda: dict(failure=None, settled=["load"]), _regulator_session=s.session,
            check_if_all_completed=machine.check_if_all_completed, rack_idle=machine.check_if_all_completed,
        )
        monkeypatch.setattr(s.controller, "get_machine_port", lambda: LC001_UART)

        def boundary():
            # Emulate outstanding delivery after each of the two preflight reads.
            in_modal = s.app.activeModalWidget() is not None
            event = "dock delivery" if in_modal else "preflight delivery"
            if event not in actions:
                actions.append(event)
                return None
            return (123, 0)

        monkeypatch.setattr(s.controller, "_array_recovery_boundary", boundary)
        # The simulated controller has no reader. Hold its approved call over a
        # normal session tick, as the real decoder does in the transport tests.
        start = s.controller.print_array
        pending = []

        def defer(**kwargs):
            assert not pending and kwargs == {"evap_plate_dock_confirmed": True}
            pending.append(kwargs)

        def advance():
            assert s.controller.get_array_run_state() == "idle" and array.progress() == 0
            actions.append("start delivery")
            start(**pending.pop())

        monkeypatch.setattr(s.controller, "print_array", defer)
        monkeypatch.setattr(s.controller, "array_start_pending", lambda: bool(pending))
        monkeypatch.setattr(s.controller, "advance_pending_array_start", advance)
        s.must_stop.verify_array = verify
        s.machine, s.simulation = guard, False
        try:
            yield from run(array, evidence)
        finally:
            s.machine, s.simulation = machine, True

    monkeypatch.setattr(water96_array.Water96Array, "run", guarded)


@pytest.mark.parametrize("simulated,printing", [(False, True), (True, False)])
def test_scenario_requires_simulated_print_before_touching_view(simulated, printing):
    ctx = SimpleNamespace(controller=SimpleNamespace(runtime_context=SimpleNamespace(is_simulation=simulated)))
    with pytest.raises(RuntimeError, match="simulated print"):
        install_pickup(None, ctx, None, None, None, calibration=True, printing=printing,
                       scenario=Water96Scenario())


def test_array_requires_calibration():
    with pytest.raises(RuntimeError, match="requires an attended calibration"):
        install_pickup(None, None, None, None, None, printing=True)


@pytest.mark.parametrize("simulated,stopping,state,clear,intent", [
    (False, True, "stop_requested", "pending", "safe_stop_boundary"),
    (True, False, "stop_requested", "pending", "safe_stop_boundary"),
    (True, True, "resume_ready", "pending", "safe_stop_boundary"),
    (True, True, "stop_requested", "uncertain", "safe_stop_boundary"),
    (True, True, "stop_requested", "pending", "array_terminal"),
])
def test_only_expected_simulator_clear_can_be_pending(simulated, stopping, state, clear, intent):
    controller = SimpleNamespace(get_queue_clear_state=lambda: dict(state=clear, intent=intent),
                                 get_array_run_state=lambda: state)
    session = SimpleNamespace(simulation=simulated, array=SimpleNamespace(stopping=stopping),
                              controller=controller)
    assert not _Pickup._expected_queue_clear(session)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("rack_app", [10.0], indirect=True, ids=["qt"])
@pytest.mark.parametrize("fault,scenario", [
    pytest.param(None, Water96Scenario(stop_after=24), id="stop"),
    pytest.param("changed stop", Water96Scenario(stop_after=24), id="unstable-stop"),
    pytest.param(None, Water96Scenario(), id="uninterrupted"),
    pytest.param(None, Water96Scenario((well_threshold("B3"),)), id="selected"),
    pytest.param(None, Water96Scenario((16, 52, 80)), id="multiple"),
    *(pytest.param(fault, None, id=str(fault))
      for fault in (None, "guarded", "operator pause", "changed dock", "changed credit")),
])
def test_attended_water96_pass(rack_app, qtbot, experiment_model_factory, monkeypatch, fault, scenario, tmp_path):
    ctx, controls, errors = rack_app
    controls.disconnect()
    app, view, model = ctx.app, ctx.view, ctx.model
    setup = install_water96(view)
    closed, stages, motions, observations, controls_pressed, saved = [], [], [], [], [], []
    monkeypatch.setattr(app, "quit", lambda: closed.append(True))
    ctrl, machine = ctx.controller, ctx.machine
    pause = view.connection_widget.pause_machine_button
    start = view.well_plate_widget.start_print_array_button
    actions = []
    stop_checks = []
    if scenario and scenario.stop_after and not fault:
        clear = machine.clear_command_queue

        def clear_with_tick(handler=None):
            def finish(result):
                # The simulator defers confirmation. Exercise a supervisor tick first.
                pending = ctrl.get_queue_clear_state()
                session.tick()
                stop_checks.append((pending["state"], pending["intent"], start.text(), session.stop_reason))
                handler(result)

            return clear(handler=finish)

        monkeypatch.setattr(machine, "clear_command_queue", clear_with_tick)
    if fault == "guarded":
        def delayed(action, apply, delay_ms):
            # Acknowledge submission now, change the simulated transport on a later Qt turn.
            def request():
                actions.append(action + " requested")

                def deliver():
                    assert model.machine_model.paused == (action == "pause")
                    assert machine.state.transport_paused == (action == "resume")
                    actions.append(action + " applied")
                    apply()

                QTimer.singleShot(delay_ms, deliver)
                return True

            return request

        monkeypatch.setattr(machine, "pause_commands", delayed("pause", machine.pause_commands, 67))
        monkeypatch.setattr(machine, "resume_commands", delayed("resume", machine.resume_commands, 132))

        _guard_array(monkeypatch, actions)
    elif fault in ("changed credit", "changed stop"):
        method = "verified_stop" if fault == "changed stop" else "verified_pause"
        verify = getattr(water96_array, method)

        def changed(*args):
            data, count = verify(*args)
            actions.append(count)
            return data, count if len(actions) == 1 else count + 1

        monkeypatch.setattr(water96_array, method, changed)
    for button in (view.coordinates_box.home_button, start, pause,
                   view.rack_box.slot_widgets[0][2], view.coordinates_box.location_buttons["home"]):
        button.pressed.connect(lambda b=button: controls_pressed.append(b.text()))

    def before_resume():
        if start.text() == "Resume Print":
            saved.append(snapshot(model.experiment_model))

    start.pressed.connect(before_resume)

    def observe(event):
        if event["event"] == "executing" and event["command_type"] in DISPENSE_COMMAND_TYPES:
            motions.append(machine.command_queue.queue[0])

    machine.command_lifecycle_changed.connect(observe)
    resume = machine.resume_commands

    def resume_once():
        assert model.machine_model.paused and machine.state.transport_paused
        saved.append(snapshot(model.experiment_model))
        return resume()

    monkeypatch.setattr(machine, "resume_commands", resume_once)

    def operator():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QMessageBox) and dialog.objectName() == "water96Observation":
            observations.append(dialog.text())
            dialog.button(QMessageBox.Ok).click()
        elif fault == "operator pause" and motions and not dialog and "Pause" not in controls_pressed:
            QTimer.singleShot(0, keep_paused)
            qtbot.mouseClick(pause, Qt.LeftButton)

    def keep_paused():
        dialog = app.activeModalWidget()
        assert dialog.windowTitle() == "Print Array Paused Immediately"
        qtbot.mouseClick(dialog.keep_paused_button, Qt.LeftButton)

    def record(stage, **payload):
        stages.append((stage, payload))
        if stage == "calibrated" and fault == "changed dock":
            model.machine_model.mark_evap_plate_dock_check_required("after_board_reset")
        if stage == "printed":
            assert machine.check_if_all_completed() and ctrl.get_array_run_state() == "idle"
            assert not model.machine_model.regulating_print_pressure and not model.machine_model.regulating_refuel_pressure
            assert not machine.state.print_profile_enabled and model.rack_model.gripper_printer_head
            saved.append(snapshot(model.experiment_model))

    timer = QTimer()
    timer.timeout.connect(operator)
    timer.start(20)
    try:
        session = install_pickup(app, ctx, setup, lambda: False, record, calibration=True, printing=True,
                                 scenario=scenario)
        qtbot.waitUntil(lambda: not session.timer.isActive(), timeout=60000)
    finally:
        timer.stop()
    assert not errors, errors
    assert "evaporation plate" in observations[0] and "96" in observations[0]
    records = dict(stages)
    if scenario and scenario.stop_after and not fault:
        assert stop_checks == [("pending", "safe_stop_boundary", "Stop Pending", None)]
    if fault == "guarded":
        assert actions == [records["prepared"]["plan_id"], "preflight delivery", "start", "dock delivery",
                           "start delivery", "pause", "pause requested", "pause applied",
                           "resume", "busy", "resume requested", "resume applied", "end", "verify", "verify"]
    elif fault:
        assert "failed" in records and "printed" not in records and not closed, stages[-1]
        assert model.rack_model.gripper_printer_head and "Unload" not in controls_pressed
        if fault == "changed stop":
            assert ctrl.get_array_run_state() == "resume_ready" and len(actions) == 2
            assert "Stopped Water96 progress changed" in records["failed"]["reason"]
            assert saved == [snapshot(model.experiment_model)]
            return
        assert not saved
        if fault in ("operator pause", "changed credit"):
            assert motions and model.machine_model.paused and machine.state.transport_paused
            assert controls_pressed[-1] == "Pause" and "Paused" in records["failed"]["reason"]
            if fault == "changed credit":
                assert len(actions) == 2 and "progress changed" in records["failed"]["reason"]
        else:
            assert not motions and "dock" in records["failed"]["reason"]
        return
    assert [s for s, _ in stages] == [
        "homed", "prepared", "pickup_requested", "held", "calibrated", "printed", "returned", "parked", "complete",
    ], stages[-1]
    requested = (48,) if scenario is None else scenario.pauses
    interruptions = ["Pause", "Paused\nActions…"] * len(requested)
    if scenario and scenario.stop_after:
        interruptions = ["Stop After Well", "Resume Print"]
    assert controls_pressed == [
        "Home Motors", "Confirm", "Load", "Start Array", *interruptions, "Unload", "Home Position",
    ]
    assert len(observations) == 2 and closed == [True] and not model.machine_model.is_connected()
    assert model.rack_model.gripper_printer_head is None and model.rack_model.slots[0].printer_head
    printed = records["printed"]
    if scenario is None:
        assert printed == dict(records["prepared"], paused_credits=printed["paused_credits"])
        counts = [printed["paused_credits"]]
    else:
        assert printed["final_credits"] == 96
        assert [p["requested"] for p in printed["pauses"]] == list(requested)
        counts = [p["actual"] for p in printed["pauses"]]
        if scenario.stop_after:
            assert printed["stop_after"]["requested"] == scenario.stop_after
            assert scenario.stop_after <= printed["stop_after"]["actual"] < 96
            counts.append(printed["stop_after"]["actual"])
            assert not saved[0].decode()[1].intents
        else:
            assert printed["stop_after"] is None
        verify_scenario(scenario, printed, model.experiment_model.experiment_dir_path)
        (tmp_path / "water96-scenario.json").write_text(json.dumps(printed), encoding="utf-8")
    assert all(threshold <= actual < 96 for threshold, actual in zip(requested, counts))
    assert len(motions) == len({cmd.kwargs["well_id"] for cmd in motions}) == 96
    assert all(cmd.status == "Completed" and cmd.param1 == records["calibrated"]["drops_per_well"] for cmd in motions)
    assert len(saved) == len(counts) + 1
    for data, count in zip(saved, [*counts, 96]):
        state = "completed" if count == 96 else "active"
        plan, checkpoint, progress = data.decode()
        assert plan.state.value == state and not checkpoint.reviews
        credits = {cmd.kwargs["well_id"]: cmd.param1 for cmd in motions[:count]}
        assert all(i.well_id not in credits for i in checkpoint.intents)
        for well in plan.wells:
            assert progress[well.well_id]["reagents"][plan.stocks[0].stock_id]["added_droplets"] == credits.get(well.well_id, 0)
    check_after_return(experiment_model_factory, model.experiment_model, saved[-1])
