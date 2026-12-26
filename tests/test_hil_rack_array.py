"""Water rehearsals through Qt and captured serial, from slot 1 back to slot 1."""

import json
from pathlib import Path
import shutil

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import HOME, PARK, SEAT, machine, rack_run, report_active_position
from rack_transfer_helpers import (
    CLOSE, OPEN, PICKUP, check_after_return, command_types_since, configure_water,
    connect_and_home, rack_app, xy, z,
)
from test_execution_dispense_recovery import _open
from test_hil_array_fixture import bounds, profile
from tools.qualification.hil.array_fixture import preview
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import Dispatch

WELLS = ("A1", "B1", "C1", "D1")
RETURN = [z(500), xy(1000, 1500), xy(8000, 5000), z(8000), xy(5000, 5000),
          OPEN, xy(14000, 5000), CLOSE]


def printing(plan):
    assert plan.origin == (8000, 5000, 8000) and plan.fixed_height
    assert tuple(name for name, _ in plan.mapped) == WELLS
    yield CLOSE
    yield z(500)
    yield xy(1000, 1500)
    yield xy(6000, 1500)
    yield z(5000)
    yield z(10000)
    yield ("ENABLE_PRINT_PROFILE", 1, 0, 0)
    for i, (_, (x, y, height)) in enumerate(plan.mapped):
        assert height == 10000
        yield xy(x, y)
        if not i:
            yield ("WAIT", 200, 0, 0)
        yield ("DISPENSE", 10, 20, 123)
    yield ("DISABLE_PRINT_PROFILE", 0, 0, 0)
    yield xy(6000, 1500)
    yield z(5000)


def expected_frames(commands, seq=40):
    for kind, a, b, c in commands:
        control = kind in ("PAUSE", "RESUME")
        if not control:
            seq += 1
        yield mfr.build_frame(mfr.CMD_MAP[kind], 0 if control else seq, p1=a, p2=b, p3=c)


def check_water_progress(experiment, stock, *, credited_through=None):
    """Only settled wells have credit, even if the simulator has queued more."""
    saved = snapshot(experiment)
    plan, checkpoint, progress = saved.decode()
    credited = WELLS if credited_through is None else WELLS[:WELLS.index(credited_through) + 1]
    assert not checkpoint.reviews
    assert [progress[w]["reagents"][stock]["added_droplets"] for w in WELLS] == [
        10 if w in credited else 0 for w in WELLS
    ]
    if credited_through is None:
        assert plan.state.value == "completed" and not checkpoint.intents
    else:
        assert plan.state.value == "active"
        assert all(i.well_id not in credited for i in checkpoint.intents)
    return saved


def check_credits(run, plan):
    assert len(run.dispatches) == len(run.credits) == len(run.receipts) == 4
    for i, (well, _) in enumerate(plan.mapped):
        frame, saved = run.dispatches[i]
        intent, = saved.decode()[1].intents
        assert intent.well_id == well and intent.dispense.printer_head_id == plan.head
        assert frame == mfr.build_frame(mfr.CMD_MAP["DISPENSE"], intent.command_seq32, p1=10, p2=20, p3=123)
        credit, after = run.credits[i]
        assert credit == (well, plan.stock, 10)
        result = Dispatch(saved, after, (run.receipts[i],), (credit,), 0).replay()
        assert result.observed.added == 10 and result.observed.completion_credits == 1


def load_water(run):
    # Stamp mock status with a single reader generation from pickup to return.
    run.board.reader = mfr.SerialReader(run.board.ser)
    run.report()
    initial = snapshot(run.experiment)
    run.inventory(False)
    assert run.rack.slots[0].confirmed and not run.head.is_calibration_chip()
    run.click()
    assert run.rack.gripper_printer_head is None and run.pending.is_file()
    for kind, *_ in PICKUP:
        assert run.retire(duplicate=kind == "CLOSE_GRIPPER") == kind
        assert run.pending.is_file()
    run.drain()
    assert not run.pending.exists()
    run.inventory(True)
    assert run.transfers == [(45, SEAT, run.head)]
    assert run.grips == [("OPEN_GRIPPER", HOME), ("CLOSE_GRIPPER", SEAT)]
    assert run.wire.writes == list(expected_frames(PICKUP))
    assert initial == snapshot(run.experiment)


def resume(run, expected, *, first, final_well):
    """Exercise the two status halves independently at each Resume."""
    saved = snapshot(run.experiment)
    assert run.controller.resume_commands()
    run.board.pump_send_queue()
    assert run.wire.writes == expected and not run.queue
    assert snapshot(run.experiment) == saved

    def queue():
        run.report(Transport_paused=0, Pause_watermark_reached=0)

    def regulators():
        report_active_position(run.board, run.last, run.position)

    first_report, second_report = {"queue": (queue, regulators), "regulators": (regulators, queue)}[first]
    first_report()
    # Parking needs fresh unpaused status. Another well also needs an empty
    # queue and active regulators, which arrive in separate reports.
    if final_well:
        following = run.sent[len(expected):]
        assert following and following[0] == "DISABLE_PRINT_PROFILE"
        return
    assert run.wire.writes == expected and not run.queue
    assert snapshot(run.experiment) == saved
    second_report()


def print_water(run, profile, bounds, *, pauses=None):
    """Confirm the dock and print. Map each paused well to the first report after Resume."""
    remaining = dict(pauses or {})
    c = run.controller
    plan = preview(c, profile, bounds)
    assert plan.head == run.head.printer_head_id
    c.print_array(evap_plate_dock_confirmed=True)
    assert c.get_array_run_state() == "running", c.error_occurred_signal.calls
    commands = PICKUP.copy()
    for command in printing(plan):
        kind = command[0]
        hold = False
        if kind == "DISPENSE":
            well, target = plan.mapped[len(run.credits)]
            assert tuple(run.position[a] for a in "XYZ") == target
            hold = well in remaining
        assert run.experiment.get_execution_plan_snapshot().state.value == "active"
        assert run.retire(pause=hold, duplicate=kind == "DISPENSE") == kind
        commands.append(command)
        if hold:
            commands.append(("PAUSE", 0, 0, 0))
            assert run.credits[-1][0][0] == well and not run.queue
            check_water_progress(run.experiment, plan.stock, credited_through=well)
            assert run.wire.writes == list(expected_frames(commands))
            commands.append(("RESUME", 0, 0, 0))
            resume(run, list(expected_frames(commands)), first=remaining.pop(well),
                   final_well=well == plan.mapped[-1][0])
    assert not remaining, f"Requested pauses never reached: {list(remaining)}"
    run.drain()
    assert run.wire.writes == list(expected_frames(commands))
    assert run.position == c.expected_position == run.mm.get_current_position_dict() == PARK
    assert c.get_array_run_state() == "idle"
    run.inventory(True)
    check_credits(run, plan)
    return check_water_progress(run.experiment, plan.stock)


def return_water(run):
    c = run.controller
    before, last = len(run.wire.writes), run.last
    run.click()
    assert run.rack.gripper_printer_head is run.head
    for kind, *_ in RETURN:
        assert run.retire(duplicate=kind == "OPEN_GRIPPER") == kind
        assert run.pending.is_file()
    run.drain()
    assert not run.pending.exists()
    assert run.wire.writes[before:] == list(expected_frames(RETURN, seq=last))
    assert run.transfers == [(45, SEAT, run.head), (71, SEAT, None)]
    assert run.grips[2:] == [("CLOSE_GRIPPER", dict(SEAT, X=8000)), ("OPEN_GRIPPER", SEAT),
                             ("CLOSE_GRIPPER", dict(SEAT, X=14000))]
    run.inventory(False)
    assert run.position == c.expected_position == run.mm.get_current_position_dict() == dict(SEAT, X=14000)
    assert all(s.printer_head is None for s in run.rack.slots[1:])


@pytest.mark.parametrize("predictive", [False, True], ids=["imaging_only", "volume_tracking"])
@pytest.mark.parametrize("pauses", [
    pytest.param({}, id="normal"),
    pytest.param({"B1": "queue"}, id="pause_at_B1"),
    pytest.param({"D1": "queue"}, id="pause_before_park"),
    pytest.param({"A1": "regulators", "C1": "queue"}, id="pause_twice"),
])
def test_water_round_trip(rack_run, profile, bounds, experiment_model_factory, pauses, predictive):
    run = rack_run
    # The app tracks remaining volume only with a separate predictive
    # calibration. These disposable placeholders are never used for tuning.
    if predictive:
        run.head.set_calibration_data(1.0, 0.0, 10.0, object(), object(), 1300)
    assert run.head.check_calibration_complete() == predictive
    load_water(run)
    saved = print_water(run, profile, bounds, pauses=pauses)
    return_water(run)
    assert run.head.current_volume == pytest.approx(19.6 if predictive else 20.0)
    assert not run.controller.error_occurred_signal.calls
    check_after_return(experiment_model_factory, run.experiment, saved)


@pytest.fixture
def water96_serial_run(rack_app, qtbot, tmp_path, experiment_model_factory, machine, fake_serial_main, request):
    from hil_rack import capture_rack
    from test_array_positioning import launch_for_stock
    from test_execution_two_stock_workflow import _reload
    from test_import_apply_transaction import calibrate_water96, import_water96

    imported = import_water96(rack_app, qtbot, tmp_path)
    source = rack_app[0].model.experiment_model
    calibrate_water96(source, imported, pulse_width_us=1800)
    model, experiment = _reload(experiment_model_factory, source)
    stock, = experiment.get_execution_plan_snapshot().stocks
    controller = launch_for_stock(model, machine, stock)
    run = capture_rack(controller, fake_serial_main, tmp_path, request)
    run.mm.print_pulse_width = 1800
    run.head.target_droplet_volume = stock.effective_volume_nL
    load_water(run)
    return run


def start_water96_to_b6(run):
    """Stop the memory peer before it reports any result for the seventh well."""
    run.controller.print_array(evap_plate_dock_confirmed=True)
    while run.queue and run.queue[0].kwargs.get("well_id") != "B6":
        run.retire()
    assert [credit[0] for credit, _ in run.credits] == [f"A{col}" for col in range(1, 7)]
    assert len(run.dispatches) == 7
    command = run.queue[0]
    assert command.command_type == "DISPENSE" and command.param1 == 5
    assert command.kwargs["well_id"] == "B6" and command.frame == run.dispatches[-1][0]
    return command


@pytest.mark.sil_lifecycle
def test_water96_serial_credits(water96_serial_run, tmp_path, experiment_model_factory, request):
    """Exercise actual command encoding and progress writes against a memory-only peer."""
    from tools.qualification.hil.pass_capture import attach_capture
    from tools.qualification.hil.water96_replay import replay_water96

    run = water96_serial_run
    controller, experiment = run.controller, run.experiment
    stock, = experiment.get_execution_plan_snapshot().stocks
    trace = tmp_path / "water96.jsonl"
    capture = attach_capture(controller, trace)
    request.addfinalizer(capture.close)
    controller.print_array(evap_plate_dock_confirmed=True)
    assert controller.get_array_run_state() == "running", controller.error_occurred_signal.calls
    while run.queue:
        paused = len(run.credits) == 47 and run.queue[0].command_type == "DISPENSE"
        run.retire(pause=paused, duplicate=run.queue[0].command_type == "DISPENSE")
        if paused:
            assert len(run.credits) == 48 and not run.queue
            expected = run.wire.writes + list(expected_frames([("RESUME", 0, 0, 0)]))
            resume(run, expected, first="queue", final_well=False)
    run.drain()
    assert run.sent.count("PAUSE") == run.sent.count("RESUME") == 1
    assert controller.get_array_run_state() == "idle" and run.position == PARK
    run.click()
    run.drain()
    run.inventory(False)
    capture.close()
    assert capture.error is None
    _, reopened = _open(experiment_model_factory, experiment)
    folder = Path(reopened.experiment_dir_path)
    result = replay_water96(trace, folder)
    assert result["pauses"] == result["resumes"] == 1
    assert result["plan_id"] == reopened.get_execution_plan_snapshot().plan_id
    assert result["credits"] == result["planned_wells"] == 96 and result["total_droplets"] == 480
    assert result["droplets"] == {well: count for (well, _, count), _ in run.credits}
    assert (result["session"], result["frequency_hz"], result["measured_nL"]) == (123, 20, 18)

    # Compare the passive recorder to the independent memory-only peer.
    rows = [json.loads(line) for line in trace.read_bytes().splitlines()]
    assert [bytes.fromhex(r["frame"]) for r in rows if r["kind"] == "send"] == [
        frame for frame, _ in run.dispatches]
    assert [bytes.fromhex(r["raw"]) for r in rows if r["kind"] == "receipt"] == [
        raw for raw in run.receipts for _ in range(2)]
    # Replay only edited copies. Preserve the original trace and experiment for standalone checks.
    altered = tmp_path / "altered.jsonl"

    def reject(events, message):
        with altered.open("wb") as stream:
            for index, event in enumerate(events):
                stream.write((json.dumps(dict(event, index=index)) + "\n").encode())
        with pytest.raises(ValueError, match=message):
            replay_water96(altered, folder)

    start, end = rows[0], rows[-1]
    send, receipt, credit, completed = (
        next(row for row in rows if row["kind"] == kind) for kind in ("send", "receipt", "credit", "completed")
    )
    control = next(row for row in rows if row["kind"] == "control")
    reject(rows[:-1], "end of capture")
    reject([start, completed, control, end], "pause or resume")
    reject([start, send, receipt, credit, completed, dict(receipt, raw=run.receipts[1].hex()), end],
           "late receipt")
    reject([start, send, credit, end], "retirement")
    reject([start, send, dict(receipt, counters=[0] * 4), credit, end], "retirement")
    reject([start, send, receipt, credit, credit, end], "retirement")
    reject([start, send, receipt, credit, dict(receipt, raw=run.receipts[1].hex()), end], "late receipt")
    reject([start, send, receipt, credit, dict(completed, snapshot=credit["snapshot"]), end],
           "reopened experiment")
    reject([start, dict(send, frame=run.dispatches[1][0].hex()), receipt, credit, completed, end],
           "Wrong DISPENSE frame")

    copy = shutil.copytree(folder, tmp_path / "wrong-head")
    sidecar = copy / "execution_calibrations.json"
    data = json.loads(sidecar.read_bytes())
    data["records"][stock.calibration_record_key]["printer_head_id"] = "another-head"
    sidecar.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="[Cc]alibration"):
        replay_water96(trace, copy)


def test_offline_frame_check_preserves_full_sequence():
    from tools.qualification.hil.tracked import expected_frame

    assert expected_frame("DISPENSE", 0x12345678, 7, 23, 0xabcdef01) == mfr.build_frame(
        mfr.CMD_MAP["DISPENSE"], 0x12345678, p1=7, p2=23, p3=0xabcdef01)


def test_interrupted_capture_cannot_confirm_print(rack_run, tmp_path):
    from tools.qualification.hil.pass_capture import attach_capture
    from tools.qualification.hil.water96_replay import replay_water96

    run = rack_run
    load_water(run)
    trace = tmp_path / "interrupted.jsonl"
    capture = attach_capture(run.controller, trace)
    try:
        run.controller.print_array(evap_plate_dock_confirmed=True)
        while len(run.dispatches) < 2:
            run.retire()
        run.board._block_dispatch_for_disconnect()
        run.board.pump_send_queue()
    finally:
        capture.close()
    assert capture.error is None and len(run.credits) == 1
    assert [json.loads(line)["kind"] for line in trace.read_bytes().splitlines()] == [
        "initial", "send", "receipt", "credit", "send", "end"]
    before = snapshot(run.experiment)
    with pytest.raises(ValueError, match="Interrupted"):
        replay_water96(trace, Path(run.experiment.experiment_dir_path))
    assert snapshot(run.experiment) == before


def active_dispense(array, well):
    """Wait for actual execution of the requested well."""
    queue = array.context.machine.command_queue.queue

    def dispensing():
        return bool(queue) and (
            queue[0].status == "Executing"
            and queue[0].command_type == "DISPENSE"
            and queue[0].kwargs["well_id"] == well
        )

    array.wait_until(dispensing, f"dispensing {well}")
    return queue[0]


def pause_and_resume(array, well, stock):
    """Let only the active dispense settle while the operator keeps the array paused."""
    machine = array.context.machine
    model = array.context.model
    current = active_dispense(array, well)
    array.choose_pause_action("Keep Paused")
    assert machine.state.transport_paused and model.machine_model.paused
    array.wait_until(lambda: current.status == "Completed", f"credit for {well}")
    check_water_progress(model.experiment_model, stock, credited_through=well)
    # Pending work can be accepted, but no move or park may begin before Resume.
    assert machine.state.print_profile_enabled
    assert not command_types_since(machine, current.command_number, "executing")
    array.choose_pause_action("Resume Entire Array")
    assert not machine.state.transport_paused and not model.machine_model.paused


def check_completed_dispenses(machine, wells):
    dispenses = [cmd for cmd in machine.command_queue.completed
                 if cmd.command_type in mfr.DISPENSE_COMMAND_TYPES]
    assert all(cmd.status == "Completed" for cmd in dispenses)
    assert [(cmd.command_type, cmd.kwargs["well_id"], cmd.param1, cmd.param2) for cmd in dispenses] == [
        ("DISPENSE", well, 10, 20) for well in wells
    ]


@pytest.fixture
def loaded_water(rack_app, experiment_model_factory):
    from types import SimpleNamespace

    from test_array_positioning import calibrated_array
    from test_execution_two_stock_workflow import _reload
    from tools.virtual_workflows.page_drivers import ArrayDriver, RackDriver

    context, controls, errors = rack_app
    _, source, stock = calibrated_array(experiment_model_factory, replicates=4)
    _reload(lambda: context.model, source)
    rack = RackDriver(context)
    index = rack.find_slot_for_stock(stock.stock_id)
    head = context.model.rack_model.slots[index].printer_head
    rack.set_slot_volume(index, 20.0)
    rack.confirm_and_load(index)
    assert context.model.rack_model.gripper_printer_head is head
    configure_water(controls)
    positions = []
    get_position = context.model.machine_model.get_current_position_dict_capital

    def observe(event):
        if event["event"] == "executing" and event["command_type"] in mfr.DISPENSE_COMMAND_TYPES:
            positions.append(get_position())

    context.machine.command_lifecycle_changed.connect(observe)
    return SimpleNamespace(
        array=ArrayDriver(context), rack=rack, index=index, head=head, stock=stock.stock_id,
        controls=controls, positions=positions, errors=errors,
    )


def finish_water_in_app(water, experiment_model_factory, expected_wells):
    """Check this connection's completed commands and the whole plate on disk."""
    from MotionPositionContract import canonicalize_position

    context = water.array.context
    machine, controller, model = context.machine, context.controller, context.model
    water.array.wait_until(lambda: controller.get_array_run_state() == "idle" and machine.check_if_all_completed(),
                           "finished array and park")
    done = check_water_progress(model.experiment_model, water.stock)
    assert not machine.state.print_profile_enabled
    assert water.positions, "No dispense observed before parking"
    # The saved park waypoint can lie between native steps. Approach it from D1.
    park = model.location_model.get_location_dict("pause")
    target = canonicalize_position(water.positions[-1], dict(park, Z=park["Z"] - 5000))
    parked = model.machine_model.get_current_position_dict_capital()
    assert parked == controller.expected_position == target["canonical_position"]

    water.rack.unload(water.index)
    assert model.rack_model.slots[water.index].printer_head is water.head
    assert model.rack_model.gripper_printer_head is None
    assert not water.errors, water.errors
    assert machine.ser is None
    check_completed_dispenses(machine, expected_wells)
    check_after_return(experiment_model_factory, model.experiment_model, done)


@pytest.mark.parametrize("rack_app", [3.0], indirect=True, ids=["qt"])
@pytest.mark.parametrize("pauses", [
    pytest.param(("B1",), id="pause_at_B1"),
    pytest.param(("D1",), id="pause_before_park"),
    pytest.param(("A1", "C1"), id="pause_twice"),
])
def test_water_pause_in_application(loaded_water, experiment_model_factory, pauses):
    water = loaded_water
    machine = water.array.context.machine
    before = machine.command_queue.command_number
    water.array.start()
    for well in pauses:
        pause_and_resume(water.array, well, water.stock)
    finish_water_in_app(water, experiment_model_factory, WELLS)
    assert len(water.positions) == len(WELLS)
    assert not command_types_since(machine, before, "canceled")


@pytest.mark.parametrize("rack_app", [3.0], indirect=True, ids=["qt"])
@pytest.mark.parametrize("disconnect_at", ["B1", "D1"])
def test_water_disconnect_in_application(loaded_water, experiment_model_factory, disconnect_at):
    from PySide6.QtWidgets import QMessageBox

    water = loaded_water
    array, controls = water.array, water.controls
    machine, controller, model = array.context.machine, array.context.controller, array.context.model
    experiment = model.experiment_model
    cut = WELLS.index(disconnect_at)
    credited, remaining = WELLS[:cut], WELLS[cut:]
    assert credited, "This Resume Print case requires a previously completed well"
    array.start()
    current = active_dispense(array, disconnect_at)
    # Disconnect resets the simulator queue. Capture completed work first.
    check_completed_dispenses(machine, credited)
    controls.disconnect()
    assert current.status == "Canceled"
    assert controller.get_array_run_state() == "resume_ready"
    held = check_water_progress(experiment, water.stock, credited_through=credited[-1])
    assert not held.decode()[1].intents
    assert not model.machine_model.motors_are_homed()

    connect_and_home(controls)
    configure_water(controls)
    assert snapshot(experiment) == held
    check_completed_dispenses(machine, ())

    array.inspect_control(expected_text="Resume Print", expected_enabled=True)
    before = machine.command_queue.command_number
    preview, = array.click_with_message_boxes(array.control, [("Resume Print Array", QMessageBox.No)])
    assert water.head.get_display_stock_name() in preview["text"]
    assert f"{cut} of {len(WELLS)} wells complete" in preview["text"]
    assert f"{len(remaining) * 10} droplets remaining" in preview["text"]
    assert controller.get_array_run_state() == "resume_ready"
    assert snapshot(experiment) == held and machine.command_queue.command_number == before

    array.click_with_message_boxes(array.control, [
        ("Resume Print Array", QMessageBox.Yes), ("Evaporation Plate Dock Check", QMessageBox.No)
    ])
    assert controller.get_array_run_state() == "resume_ready"
    assert snapshot(experiment) == held and machine.command_queue.command_number == before

    array.resume(confirm_dock=True)
    finish_water_in_app(water, experiment_model_factory, remaining)
    assert len(water.positions) == len(WELLS) + 1  # Only the interrupted well started twice.


def test_retry_after_missing_dock_confirmation(rack_run, profile, bounds):
    run = rack_run
    load_water(run)
    loaded, saved = run.sent, snapshot(run.experiment)

    run.controller.print_array(evap_plate_dock_confirmed=False)
    assert run.sent == loaded and not run.queue
    assert not run.credits and snapshot(run.experiment) == saved
    run.inventory(True)
    errors = run.controller.error_occurred_signal.calls
    assert [title for title, _ in errors] == ["Evaporation Plate Dock Check Required"]

    # Only a new request with confirmation may start this pass.
    completed = print_water(run, profile, bounds)
    return_water(run)
    assert len(errors) == 1 and snapshot(run.experiment) == completed


def test_queued_imager_control(rack_run):
    run = rack_run
    before = snapshot(run.experiment)
    run.sequence()
    run.controller.sequence_completed.emit.assert_not_called()
    run.drain()
    imager = PICKUP + [z(6000), xy(12000, 13000)] + RETURN[2:]
    assert run.wire.writes == list(expected_frames(imager))
    assert run.transfers == [(45, SEAT, run.head), (52, SEAT, None)]
    run.controller.sequence_completed.emit.assert_called_once()
    run.controller.sequence_error.emit.assert_not_called()
    run.inventory(False)
    assert run.grips == [("OPEN_GRIPPER", HOME), ("CLOSE_GRIPPER", SEAT),
                         ("OPEN_GRIPPER", SEAT), ("CLOSE_GRIPPER", dict(SEAT, X=14000))]
    assert not run.dispatches and snapshot(run.experiment) == before
