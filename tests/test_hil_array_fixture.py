"""Offline Print Array entry and parking with disposable files and command doubles."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Controller import Controller
from DispenseResult import DispenseResult
from test_execution_dispense_recovery import _open
from tools.qualification.hil.array_fixture import preview
from tools.qualification.hil.array_observer import snapshot
from test_controller_print_guards import _endpoint_guard, _make_controller, _make_printer_head
from test_execution_pass_start_cache import _prepared_execution
from test_execution_two_stock_workflow import _apply


@pytest.fixture
def profile():
    path = Path(__file__).resolve().parents[1] / "FreeRTOS-interface/Presets/PrintProfiles.json"
    profiles = json.loads(path.read_text(encoding="utf-8"))["profiles"]
    water, = (p for p in profiles if p["id"] == "water_droplet")
    return water


@pytest.fixture
def bounds():
    return _endpoint_guard(maximum=dict(X=20000, Y=20000, Z=20000))


@pytest.fixture
def setup(experiment_model_factory):
    model, em, _, stock, _ = _prepared_execution(experiment_model_factory, replicates=4)
    em.ensure_execution_resume_checkpoint()
    _apply(em, stock, 10.0, pw_us=1300, pressure_psi=0.6)
    printer = _make_printer_head(stock_id=stock.stock_id)
    printer.printer_head_id = "head-" + stock.stock_id
    printer.get_printing_mode = lambda: stock.printing_mode
    plate = model.well_plate
    plate.calibrations = {
        side: dict(X=x, Y=y, Z=10000)
        for side, x, y in (("top_left", 1000, 2000), ("top_right", 1000, 13000),
                           ("bottom_left", 8000, 2000), ("bottom_right", 8000, 13000))
    }
    plate.apply_calibration_data()
    c = _make_controller(well_plate=plate, printer_head=printer)
    c.model.experiment_model = em
    c.model.require_array_projection = model.require_array_projection
    c.model.location_model = SimpleNamespace(get_location_dict=Mock(return_value=dict(X=6000, Y=1500, Z=10000)))
    c.model.location_model.get_boundaries = lambda: {
        "min": dict(X=0, Y=0, Z=0), "max": dict(X=20000, Y=20000, Z=20000)}
    c.model.location_model.get_obstacles = lambda: []
    c.machine.supports_dispense_results = True
    c.machine.array_recovery_boundary = lambda: (123, 40)
    c.machine.pump_send_queue = Mock()
    mm = c.model.machine_model
    mm.is_connected = mm.motors_are_enabled = mm.motors_are_homed = lambda: True
    mm.get_motion_trust_epoch = lambda: 0
    mm.is_busy = lambda: False
    mm.get_print_pulse_width = lambda: 1300
    mm.get_refuel_pulse_width = lambda: 3000
    mm.get_current_print_pressure = mm.get_target_print_pressure = lambda: 0.6
    mm.regulating_refuel_pressure = True
    mm.get_dispense_frequency_hz = mm.get_reported_dispense_frequency_hz = lambda: 20
    c.expected_location = "home"
    c.expected_position = dict(X=0, Y=0, Z=0)
    mm.get_current_position_dict = c.expected_position.copy
    c._stream_capture_manager = Mock(return_value=None)
    c._record_print_array_audit_event = Mock()
    c.move_to_location = Controller.move_to_location.__get__(c)
    c.update_location_handler = Mock()
    c.axes = Mock()
    c.machine.set_absolute_XY = c.axes.XY
    c.machine.set_absolute_Z = c.axes.Z
    c.set_absolute_Z = Mock(side_effect=Controller.set_absolute_Z.__get__(c))
    c.set_absolute_coordinates = Mock(side_effect=Controller.set_absolute_coordinates.__get__(c))
    c.trace = Mock()
    for name in ("close_gripper", "set_absolute_Z", "set_absolute_coordinates",
                 "enable_print_profile", "print_droplets", "disable_print_profile"):
        c.trace.attach_mock(getattr(c, name), name)
    c.trace.attach_mock(c.machine.wait_ms, "wait")
    c.trace.attach_mock(c.machine.pump_send_queue, "pump")
    c.commands = []

    def queue(count, **kwargs):
        command = SimpleNamespace(command_number=46 + 2 * len(c.commands), param1=count,
                                  param3=123, tracked_dispense=True)
        c.commands.append(command)
        return command

    c.print_droplets.side_effect = queue
    return c


@pytest.mark.parametrize(("origin", "slope"), [("Home", False), ("slot-1", False), ("Home", True)])
def test_launch_and_park(setup, profile, bounds, origin, slope):
    c = setup
    em = c.model.experiment_model
    c.expected_location = origin
    if slope:
        c.model.well_plate.get_well("B1").assign_coordinates(1467, 2000, 9997)
        c.model.well_plate.get_well("C1").assign_coordinates(1933, 2000, 10003)
    before = snapshot(em)
    plan = preview(c, profile, bounds)
    assert snapshot(em) == before and c.trace.mock_calls == []
    assert plan.fixed_height == (not slope)
    assert plan.approach[0] == (0, 0, 500)
    assert plan.approach[1:] == ((1000, 1500, 500), (6000, 1500, 500),
                                 (6000, 1500, 5000), (6000, 1500, 10000))
    assert plan.head == c.model.rack_model.gripper_printer_head.printer_head_id
    assert [name for name, _ in plan.targets] == ["A1", "B1", "C1", "D1"]
    c.print_array(evap_plate_dock_confirmed=True)
    for index, (name, _) in enumerate(plan.targets):
        assert len(c.commands) == index + 1, c.error_occurred_signal.calls
        cmd = c.commands[index]
        kwargs = c.print_droplets.call_args.kwargs
        assert kwargs["kwargs"]["well_id"] == name
        assert cmd.param1 == 10
        result = DispenseResult(123, cmd.command_number, 10, 10, 10, 10, 10, "boundary", "complete")
        cmd.dispense_observer(result)
        cmd.dispense_writer(result)
        if getattr(cmd, "close_dispense_observation", None):
            cmd.close_dispense_observation()
        kwargs["handler"](**kwargs["kwargs"])
    move = "set_absolute_coordinates"
    assert [name for name, _, _ in c.trace.mock_calls] == [
        "close_gripper", "set_absolute_Z", *[move] * 4, "enable_print_profile",
        move, "wait", "print_droplets", "pump", *[move, "print_droplets", "pump"] * 3,
        "disable_print_profile", move, move]
    c.machine.wait_ms.assert_called_once_with(200)
    c.machine.set_axis_accel.assert_not_called()
    c.enable_print_profile.assert_called_once_with(deferred_gripper_refresh=True)
    assert c.set_absolute_Z.call_args.args == (plan.approach[0][2],)
    assert tuple(call.args for call in c.set_absolute_coordinates.call_args_list) == (
        *plan.approach[1:], *(xyz for _, xyz in plan.targets), *plan.parking)
    assert tuple((axis, args) for axis, args, _ in c.axes.mock_calls) == plan.moves
    assert [xyz[0] for _, xyz in plan.mapped] == [1000, 1466, 1932, 2400]
    assert c.get_array_run_state() != "idle"
    assert em.get_execution_plan_snapshot().state.value == "active"
    final = c.axes.Z.call_args.kwargs
    final["handler"](**final["kwargs"])
    assert c.get_array_run_state() == "idle"
    assert em.get_execution_plan_snapshot().state.value == "completed"
    assert not c.error_occurred_signal.calls


@pytest.mark.parametrize("refusal", ["missing", "invalid", "safe_z", "approach", "seat", "lower", "descent"])
def test_refused_approach_blocks_launch(setup, refusal, experiment_model_factory):
    c = setup
    location = c.model.location_model.get_location_dict
    route = [
        ("safe_z", "Z", (500,)),
        ("approach", "XY", (1000, 1500)),
        ("seat", "XY", (6000, 1500)),
        ("lower", "Z", (5000,)),
        ("descent", "Z", (10000,)),
    ]
    if refusal == "missing":
        location.return_value = None
    elif refusal == "invalid":
        location.return_value = {"X": 6000, "Y": 1500}

    # Refuse exactly one queue request. Later requests would succeed, so a
    # second move after a refusal cannot be hidden by the same failure.
    stop = next((i for i, (name, _, _) in enumerate(route, 1) if name == refusal), 0)

    def accept(*args, **kwargs):
        return len(c.axes.mock_calls) != stop

    c.axes.XY.side_effect = c.axes.Z.side_effect = accept
    c.print_array(evap_plate_dock_confirmed=True)
    assert any(title == "Move Error" for title, _ in c.error_occurred_signal.calls)
    assert [(axis, args) for axis, args, _ in c.axes.mock_calls] == [
        (axis, args) for _, axis, args in route[:stop]]
    assert location.call_count == (2 if refusal == "descent" else 1)
    c.enable_print_profile.assert_not_called()
    c.print_droplets.assert_not_called()
    c.machine.pump_send_queue.assert_not_called()
    c.machine.wait_ms.assert_not_called()
    assert c.get_array_run_state() == "idle"
    state = c.get_loaded_array_control_state()
    assert state["remaining_droplets"] == 40
    em = c.model.experiment_model
    saved = snapshot(em).decode()
    _, checkpoint, wells = saved
    assert not checkpoint.intents and not checkpoint.reviews and checkpoint.last_dispense is None
    assert all(w["reagents"][state["stock_id"]]["added_droplets"] == 0 for w in wells.values())
    _, reopened = _open(experiment_model_factory, em)
    assert snapshot(reopened).decode() == saved


@pytest.mark.parametrize(("change", "message"), [
    ("overlap", "overlap after coordinate rounding"),
    ("blocked", "obstacles"),
    ("missing", "exactly X"),
    ("dogleg", "outside global bounds"),
    ("lift", "outside global bounds"),
    ("well", "outside global bounds"),
    ("origin", "Origin mismatch"),
    ("alternate", "alternate entry"),
    ("overshoot", "row entry"),
    ("plate", "plate calibration"),
    ("empty", "loaded droplet head"),
    ("head", "calibration"),
    ("imaging", "calibration"),
    ("refuel", "Water - droplet settings"),
    ("frequency", "requested rate"),
    ("profile", "preset"),
    ("unhomed", "fresh tracked"),
    ("frontier", "fresh tracked"),
    ("partial", "fresh tracked"),
])
def test_preview_refuses_mismatch_without_commands(setup, profile, bounds, change, message):
    c = setup
    plate = c.model.well_plate
    mm = c.model.machine_model
    pause = c.model.location_model.get_location_dict
    if change == "overlap":
        plate.get_well("B1").assign_coordinates(1001, 2000, 10000)
    elif change == "blocked":
        c.model.location_model.get_obstacles = lambda: [
            dict(corner1=dict(X=1100, Y=1990, Z=9990), corner2=dict(X=1120, Y=2010, Z=10010))]
    elif change == "missing":
        pause.return_value = None
    elif change == "dogleg":
        pause.return_value["X"] = 4999
    elif change == "lift":
        pause.return_value["Z"] = 4999
    elif change == "well":
        plate.get_well("D1").assign_coordinates(20001, 0, 0)
    elif change == "origin":
        c.expected_position = dict(X=100, Y=0, Z=0)
    elif change == "alternate":
        c.expected_location = "balance"
    elif change == "overshoot":
        c._array_row_start_overshoot_steps = 100
    elif change == "plate":
        plate.calibration_applied = False
    elif change == "empty":
        c.model.rack_model.get_gripper_printer_head.return_value = None
    elif change == "head":
        c.model.rack_model.gripper_printer_head.printer_head_id = "different-head"
    elif change == "imaging":
        mm.get_current_print_pressure = lambda: 1.0
    elif change == "refuel":
        mm.get_target_refuel_pressure = lambda: 0.5
    elif change == "frequency":
        mm.get_reported_dispense_frequency_hz = lambda: 15
    elif change == "profile":
        profile["mode"] = "stream"
    elif change == "unhomed":
        mm.motors_are_homed = lambda: False
    elif change == "frontier":
        c.machine.array_recovery_boundary = lambda: None
    elif change == "partial":
        plate.get_well("A1").record_stock_print(c.model.rack_model.gripper_printer_head.get_stock_id(), 1)
    before = snapshot(c.model.experiment_model)
    with pytest.raises(ValueError, match=message):
        preview(c, profile, bounds)
    assert snapshot(c.model.experiment_model) == before
    assert c.trace.mock_calls == []


def test_preserve_height_changes_and_skip_redundant_lift(setup, profile, bounds):
    c = setup
    c.expected_position["Z"] = 500
    c.model.well_plate.get_well("D1").assign_coordinates(2400, 2000, 10001)
    plan = preview(c, profile, bounds)
    assert not plan.fixed_height and plan.targets[-1] == ("D1", (2400, 2000, 10001))
    assert plan.approach[0] == (1000, 1500, 500)
