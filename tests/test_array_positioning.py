"""Print Array positioning with a disposable plate and a captured MCU transport."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from DispenseResult import DispenseResult
from ExecutionResumeStore import load_execution_resume
from Model import MachineModel
from test_controller_print_guards import _endpoint_guard, _make_controller, _make_printer_head
from test_execution_pass_start_cache import _preflight_and_prepare, _prepared_execution
from test_execution_two_stock_workflow import _apply
from test_regulator_motion_recovery import _outcome, _terminal, machine


@pytest.fixture
def launch(experiment_model_factory, machine):
    return build_launch(experiment_model_factory, machine, replicates=2)


def calibrated_array(experiment_model_factory, *, replicates):
    """Use the same disposable experiment in Qt and on the memory-only serial port."""
    model, em, _, stock, _ = _prepared_execution(experiment_model_factory, replicates=replicates)
    em.ensure_execution_resume_checkpoint()
    _apply(em, stock, 10.0, pw_us=1300, pressure_psi=0.6)
    return model, em, stock


def build_launch(experiment_model_factory, machine, *, replicates):
    model, _, stock = calibrated_array(experiment_model_factory, replicates=replicates)
    return launch_for_stock(model, machine, stock)


def launch_for_stock(model, machine, stock):
    em = model.experiment_model
    head = _make_printer_head(stock_id=stock.stock_id)
    head.printer_head_id = stock.printer_head_id or "head-" + stock.stock_id
    head.get_printing_mode = lambda: stock.printing_mode
    plate = model.well_plate
    plate.calibrations = {
        side: dict(X=x, Y=y, Z=10000)
        for side, x, y in (("top_left", 1000, 2000), ("top_right", 1000, 13000),
                           ("bottom_left", 8000, 2000), ("bottom_right", 8000, 13000))
    }
    plate.apply_calibration_data()
    ctrl = _make_controller(well_plate=plate, printer_head=head)
    ctrl.model.experiment_model = em
    ctrl.model.require_array_projection = model.require_array_projection
    ctrl.model.location_model = SimpleNamespace(
        get_location_dict=Mock(return_value=dict(X=6000, Y=1500, Z=10000)),
        get_boundaries=lambda: {"min": dict.fromkeys("XYZ", 0), "max": dict.fromkeys("XYZ", 20000)},
        get_obstacles=lambda: [], update_current_location=Mock(),
    )
    mm = ctrl.model.machine_model = MachineModel()
    mm.machine_connected = mm.motors_enabled = mm.motors_homed = True
    mm.print_pulse_width, mm.refuel_pulse_width = 1300, 3000
    mm.current_print_pressure = mm.target_print_pressure = 0.6
    mm.current_refuel_pressure = mm.target_refuel_pressure = 0.3
    mm.regulating_print_pressure = mm.regulating_refuel_pressure = True
    ctrl.configuration_safety_guard = _endpoint_guard(maximum=dict.fromkeys("XYZ", 20000))
    ctrl.machine_data_paths = SimpleNamespace(machine_uuid="offline")
    ctrl._monotonic_fn = time.monotonic
    ctrl.expected_location = "Home"
    ctrl.expected_position = dict.fromkeys("XYZ", 0)
    mm.update_reported_position(ctrl.expected_position)
    ctrl._stream_capture_manager = Mock(return_value=None)
    ctrl._record_print_array_audit_event = Mock()
    ctrl._record_refuel_ejection_event = Mock()
    for name in ("close_gripper", "move_to_location", "set_absolute_coordinates",
                 "enable_print_profile", "disable_print_profile", "print_droplets",
                 "update_expected_with_current"):
        setattr(ctrl, name, getattr(Controller, name).__get__(ctrl))
    ctrl.machine = machine
    machine.model = ctrl.model
    machine._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
    machine._gripper_ack_required = False
    machine.update_status(_terminal(seq=40, completed=40))
    assert ctrl._array_recovery_boundary()
    return ctrl


def writes(ctrl):
    return [call.args[0][2] for call in ctrl.machine._write_frame.call_args_list]


def assert_unprinted(ctrl):
    assert ctrl._array_context is None and ctrl.get_array_run_state() == "idle"
    assert ctrl.get_loaded_array_control_state()["remaining_droplets"] == 20
    em = ctrl.model.experiment_model
    assert em.get_execution_plan_snapshot().state.value == "active"
    saved = load_execution_resume(em.execution_resume_file_path)
    assert not saved.intents and not saved.last_dispense
    assert not em.get_progress_status()["has_printed_progress"]


@pytest.mark.parametrize(("refusal", "prefix"), [
    ("missing", []),
    ("safe_z", []),
    ("approach", ["ABSOLUTE_Z"]),
    ("descent", ["ABSOLUTE_Z", "ABSOLUTE_XY", "ABSOLUTE_XY", "ABSOLUTE_Z"]),
])
def test_position_refusal_stops_at_first_failure(launch, refusal, prefix):
    ctrl = launch
    board = ctrl.machine
    lookup = ctrl.model.location_model.get_location_dict
    if refusal == "missing":
        lookup.return_value = None
    elif refusal == "approach":
        board.set_absolute_XY = Mock(return_value=False)
    else:
        send = board.set_absolute_Z
        refused_z = 500 if refusal == "safe_z" else 10000
        board.set_absolute_Z = lambda z, **kw: False if z == refused_z else send(z, **kw)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert [cmd.command_type for cmd in board.command_queue.queue] == ["CLOSE_GRIPPER", *prefix]
    assert lookup.call_count == (2 if refusal == "descent" else 1)
    assert any(title == "Move Error" for title, _ in ctrl.error_occurred_signal.calls)
    assert "gripper" in ctrl.error_occurred_signal.calls[-1][1].lower()
    assert ctrl.model.machine_model.motors_are_homed() == (not prefix)
    assert_unprinted(ctrl)
    assert writes(ctrl)[-1] == mfr.CLEAR_QUEUE
    assert ctrl.get_queue_clear_state()["state"] == "pending"
    before = writes(ctrl)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    board.pump_send_queue()
    assert writes(ctrl) == before


def test_partial_approach_requires_clear_home_and_deliberate_restart(launch, monkeypatch):
    ctrl = launch
    board = ctrl.machine
    # Resume a real partial plate. A refused approach cannot erase or replay A1.
    em = ctrl.model.experiment_model
    head = ctrl.model.rack_model.gripper_printer_head
    _preflight_and_prepare(em, head)
    sid = head.get_stock_id()
    first = em.begin_execution_print_intent(
        well_id="A1", stock_id=sid, commanded_droplets=10, printer_head_id=head.printer_head_id)
    em.attach_execution_print_command(first, 40, device_session=123)
    em.record_execution_dispense_result(
        first, DispenseResult(123, 40, 10, 10, 10, 10, 10, "boundary", "complete"))
    ctrl.model.well_plate.get_well("A1").record_stock_print(sid, 10)
    em.create_progress_file(execution_intent_id=first)
    em.complete_execution_print_intent(first)
    saved = load_execution_resume(em.execution_resume_file_path)
    ctrl._set_array_run_state("resume_ready")
    with monkeypatch.context() as refusal:
        refusal.setattr(board, "set_absolute_XY", Mock(return_value=False))
        ctrl.print_array(evap_plate_dock_confirmed=True)
    assert ctrl.get_array_run_state() == "resume_ready" and ctrl._array_context is None
    assert ctrl.get_loaded_array_control_state()["remaining_droplets"] == 10
    assert load_execution_resume(em.execution_resume_file_path) == saved
    events = [call.args[0] for call in ctrl._record_print_array_audit_event.call_args_list]
    assert "print_array_approach_failed" in events and "print_array_resumed" not in events
    assert ctrl.expected_location is None
    previous = writes(ctrl)
    sent = board._pending_clear_request["sent_ns"]
    board._on_clear_ack()
    board.update_status(_terminal(seq=42, completed=42, __host_rx_monotonic_ns=sent - 1))
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert ctrl.get_queue_clear_state()["state"] == "pending"
    board.update_status(_terminal(seq=42, completed=42, __host_rx_monotonic_ns=time.monotonic_ns()))
    assert ctrl.get_queue_clear_state()["state"] == "idle"
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert writes(ctrl) == previous
    ctrl.home_complete_handler()
    assert ctrl.get_evap_plate_dock_check_context()["required"]
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert writes(ctrl) == previous
    ctrl.model.machine_model.update_reported_position(dict.fromkeys("XYZ", 250))
    ctrl.print_array()
    assert ctrl.get_array_run_state() == "resume_ready"
    assert load_execution_resume(em.execution_resume_file_path) == saved
    assert writes(ctrl) == previous
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert ctrl.get_array_run_state() == "running", ctrl.error_occurred_signal.calls
    assert writes(ctrl).count(mfr.CMD_MAP["CLOSE_GRIPPER"]) == 2
    events = [call.args[0] for call in ctrl._record_print_array_audit_event.call_args_list]
    assert events.count("print_array_resumed") == 1
    intent, = load_execution_resume(em.execution_resume_file_path).intents
    assert intent.well_id == "B1"


@pytest.mark.parametrize("failure", ["write", "status"])
def test_unconfirmed_clear_blocks_retry_and_does_not_open_gripper(launch, failure):
    ctrl = launch
    board = ctrl.machine
    board.set_absolute_XY = Mock(return_value=False)
    board._gripper_ack_required = True
    if failure == "write":
        def fail_clear(frame):
            if frame[2] == mfr.CLEAR_QUEUE:
                raise OSError("Clear transmission failed")

        board._write_frame.side_effect = fail_clear
    ctrl.print_array(evap_plate_dock_confirmed=True)
    if failure == "status":
        board._on_clear_ack()
        board._wait_for_clear_status_deadline = 0
        board.update_status(_terminal(seq=41, completed=40, cmd_depth=1))
    assert ctrl.get_queue_clear_state()["state"] == "uncertain"
    assert_unprinted(ctrl)
    before = writes(ctrl)
    assert before == [mfr.CMD_MAP["CLOSE_GRIPPER"], mfr.CLEAR_QUEUE] + (
        [mfr.CMD_MAP["PAUSE"]] if failure == "write" else [])
    board.confirm_gripper_ready()
    ctrl.print_array(evap_plate_dock_confirmed=True)
    board.pump_send_queue()
    assert writes(ctrl) == before


@pytest.mark.parametrize("stop", ["clear", "disconnect", "fault", "pause"])
def test_interruption_inside_gripper_confirmation_cannot_launch(launch, stop):
    ctrl = launch
    board = ctrl.machine
    board._gripper_ack_required = True
    events = []

    def interrupt(action):
        events.append(action)
        if stop == "clear":
            ctrl.clear_command_queue(confirmed=True)
            board._on_clear_ack()
            board.update_status(_terminal(seq=41, completed=41, __host_rx_monotonic_ns=time.monotonic_ns()))
        elif stop == "disconnect":
            ctrl._emit_machine_workflow_interrupted("disconnect_requested")
            board._disconnect_in_progress = True
        elif stop == "fault":
            board.regulator_motion_fault = {"port": "refuel"}
        else:
            ctrl.pause_commands()
        board.confirm_gripper_ready()

    board.require_gripper_confirmation.connect(interrupt)
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert events == ["CLOSE"]
    assert_unprinted(ctrl)
    ctrl.model.location_model.get_location_dict.assert_not_called()
    assert writes(ctrl) == [mfr.CMD_MAP["CLOSE_GRIPPER"]] + {
        "clear": [mfr.CLEAR_QUEUE], "pause": [mfr.CMD_MAP["PAUSE"]],
    }.get(stop, [])


def test_successful_approach_credits_each_receipt_once_and_finishes_after_park(launch):
    ctrl = launch
    board = ctrl.machine
    em = ctrl.model.experiment_model
    board.status_updated.connect(lambda s: board.update_command_numbers(
        s["Current_command"], s["Last_completed"], s["Last_accepted"], s["Last_retired"]))
    ctrl.print_array(evap_plate_dock_confirmed=True)
    assert ctrl.get_array_run_state() == "running"
    completed, wells = [], []
    for _ in range(24):
        if not board.command_queue.queue:
            break
        cmd = board.command_queue.queue[0]
        assert cmd.status == "Sent"
        seq = cmd.command_number
        result = None
        if cmd.command_type == "DISPENSE":
            intent, = load_execution_resume(em.execution_resume_file_path).intents
            wells.append(intent.well_id)
            assert intent.command_seq32 == seq and cmd.param1 == 10
            result = _outcome(seq=seq)
        assert em.get_execution_plan_snapshot().state.value == "active"
        completed.append(cmd.command_type)
        board._on_queue_ack(seq, {"ack_result": "accepted"})
        board.update_status(_terminal(result, seq=seq, completed=seq))
        board.pump_send_queue()
    assert board.check_if_all_completed() and not ctrl.error_occurred_signal.calls
    assert completed == [
        "CLOSE_GRIPPER", "ABSOLUTE_Z", "ABSOLUTE_XY", "ABSOLUTE_XY", "ABSOLUTE_Z",
        "ABSOLUTE_Z", "ENABLE_PRINT_PROFILE", "ABSOLUTE_XY", "WAIT", "DISPENSE",
        "ABSOLUTE_XY", "DISPENSE", "DISABLE_PRINT_PROFILE", "ABSOLUTE_XY", "ABSOLUTE_Z",
    ]
    assert wells == ["A1", "B1"]
    assert ctrl.expected_position == dict(X=6000, Y=1500, Z=5000)
    assert ctrl.get_array_run_state() == "idle"
    assert em.get_execution_plan_snapshot().state.value == "completed"
