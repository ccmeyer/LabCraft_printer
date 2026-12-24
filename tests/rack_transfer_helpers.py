"""Common slot 1 setup for Qt and captured-serial rack rehearsals."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Machine_FreeRTOS import Machine
from Model import Model, PrinterHead, RackModel, StockSolution
from View import PreprogrammedSequencesTab


# Standard homing ends at the final backoff, distinct from the saved Home waypoint.
HOME = dict.fromkeys("XYZ", 250)
SEAT = dict(X=5000, Y=5000, Z=8000)
PARK = dict(X=6000, Y=1500, Z=5000)
CAMERA = dict(X=12000, Y=13000, Z=6000)
SEQUENCE = "pickup_slot_imager_return"


def xy(x, y):
    return ("ABSOLUTE_XY", x, y, 30000)


def z(height):
    return ("ABSOLUTE_Z", 1, height, 30000)


# Pickup from modeled Home. Qt shares the order, the wire test checks the parameters too.
OPEN = ("OPEN_GRIPPER", 0, 0, 0)
CLOSE = ("CLOSE_GRIPPER", 0, 0, 0)
PICKUP = [OPEN, xy(14000, 5000), z(8000), xy(5000, 5000), CLOSE, xy(8000, 5000)]


def connect_and_home(controls):
    """Use the same operator actions on first connection and after a disconnect."""
    controls.connect()
    controls.enable_motors()
    controls.home_motors()
    context = controls.context
    homed = context.model.machine_model.get_current_position_dict_capital()
    assert homed == context.controller.expected_position == HOME


@pytest.fixture
def rack_app(qapp, tmp_path, monkeypatch, request):
    """Use a slower session only when a test needs to click during a dispense."""
    from tests.fakes.fake_qt import workflow_context
    from tools.sil.session import SimulationSession, SimulationSessionConfigV1
    from tools.virtual_workflows.page_drivers import MachineControlsDriver

    # Silence informational notices only. Operator decisions use the actual dialogs.
    monkeypatch.setattr("View.MainWindow.popup_message", lambda *args: None)
    session = SimulationSession.create(SimulationSessionConfigV1(
        visible=True, qt_ownership="borrowed", root_policy="retained",
        session_root=(tmp_path / "rack-recovery").resolve(), artifact_retention="retain",
        seed=1, speed_multiplier=getattr(request, "param", 1000.0),
    ))
    try:
        context = workflow_context(qapp, session.launch())
        context.model = session.components.model
        context.machine = session.components.machine
        context.controller = session.components.controller
        errors = []
        context.controller.error_occurred_signal.connect(lambda title, text: errors.append((title, text)))
        controls = MachineControlsDriver(context)
        connect_and_home(controls)
        yield context, controls, errors
    finally:
        assert session.close()


def configure_water(controls, *, pulse_width_us=1300):
    controls.configure_print_settings(pulse_width_us=pulse_width_us, pressure_psi=0.6, frequency_hz=20,
                                      refuel_pulse_width_us=3000, refuel_pressure_psi=0.3)
    controls.enable_pressure_regulation(require_refuel=True)


def check_after_return(experiment_model_factory, experiment, saved):
    from test_execution_dispense_recovery import _open
    from tools.qualification.hil.array_observer import snapshot

    assert snapshot(experiment) == saved
    _, reopened = _open(experiment_model_factory, experiment)
    assert snapshot(reopened).decode() == saved.decode()


def command_types_since(machine, before, event):
    return [e["command_type"] for e in machine.command_event_history
            if e["command_number"] > before and e["event"] == event]


def install_rack(controller, *, geometry=None):
    """Keep the calibrated stock and head identity, with the gripper initially empty."""
    model = controller.model
    binding = model.rack_model.gripper_printer_head
    stock = StockSolution(binding.get_stock_id(), "Water", 1.0, "x")
    stock.printing_mode = binding.get_printing_mode()
    head = PrinterHead(stock)
    head.printer_head_id = binding.printer_head_id
    head.current_volume = 20.0

    if geometry is None:
        rack = RackModel(3, {
            "rack_position_Left": dict(SEAT, Y=3000),
            "rack_position_Right": dict(SEAT, Y=11000),
        })
        locations = {"pause": dict(PARK, Z=10000), "camera": CAMERA}
    else:
        locations = geometry["locations"]
        rack = RackModel(5, locations)
    model.location_model.get_location_dict.side_effect = lambda name: locations.get(name.lower())
    model.rack_model = rack
    rack.update_slot_with_printer_head(0, head)
    rack.confirm_slot(0)
    if geometry is None:
        assert rack.get_slot_coordinates(0) == SEAT
    ui = SimpleNamespace(controller=controller, model=model, rack_model=rack,
                         update_all_slots=Mock(), popup_message_signal=Mock(),
                         update_unassigned_printer_heads=Mock())
    return rack, head, ui


def wire_rack_controller(controller, serial):
    """Route status and completion through the app. Home completion is scenario-specific."""
    model = controller.model
    mm = model.machine_model
    board = controller.machine
    controller._seq_state = "idle"
    controller._seq_timer = Mock()
    controller._sequence_builders = {SEQUENCE: controller._seq_pickup_slot_imager_return}
    for name in ("sequence_started", "sequence_error", "sequence_completed",
                 "sequence_state_changed", "sequence_countdown_s"):
        setattr(controller, name, Mock())

    controller.expected_location = mm.current_location = "Home"
    controller.expected_position = HOME.copy()
    mm.update_reported_position(HOME)
    model.update_state = Model.update_state.__get__(model)
    model.droplet_camera_model = Mock()
    model.machine_state_updated = Mock()
    board.status_updated.connect(lambda status: controller.handle_status_update(status))
    mm.command_numbers_updated.connect(lambda: controller.update_command_numbers())
    board.command_queue.commands_completed.connect(lambda: controller._begin_position_reconciliation())
    board.command_queue.commands_completed.connect(lambda: controller._on_commands_completed_for_sequence())
    board.gripper_open.connect(mm.open_gripper)
    board.gripper_closed.connect(mm.close_gripper)
    board.error_occurred.connect(lambda message: controller.handle_error(message))
    board.ser = serial
    board._write_frame = Machine._write_frame.__get__(board)


def run_pickup_sequence(controller):
    tab = SimpleNamespace(controller=controller, delay_spin=SimpleNamespace(value=lambda: 0),
                          pickup_slot_spin=SimpleNamespace(value=lambda: 1))
    PreprogrammedSequencesTab._run_pickup_sequence(tab)


def final_backoff(requested):
    """Mirror StepperLimitPolicy::finalHomeBackoffSteps independently of the app."""
    return max(1, requested // 4)


def update_position(position, command):
    """Apply the endpoint of a retired move to the simulated position."""
    kind = command.command_type
    if kind == "HOME_Z":
        position["Z"] = final_backoff(command.param3)
    elif kind == "HOME_XY":
        position["X"] = position["Y"] = final_backoff(command.param3)
    elif kind == "ABSOLUTE_XY":
        position.update(X=command.param1, Y=command.param2)
    elif kind == "ABSOLUTE_Z":
        position.update(Z=command.param2)
