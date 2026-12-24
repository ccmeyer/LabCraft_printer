"""HIL-9X. Compare the whole slot 1 -> four wells -> slot 1 wire trace."""

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import HOME, PARK, SEAT, machine, rack_run, report_active_position
from test_execution_dispense_recovery import _open
from test_hil_array_fixture import bounds, profile
from tools.qualification.hil.array_fixture import preview
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import Dispatch


def xy(x, y):
    return ("ABSOLUTE_XY", x, y, 30000)


def z(height):
    return ("ABSOLUTE_Z", 1, height, 30000)


OPEN = ("OPEN_GRIPPER", 0, 0, 0)
CLOSE = ("CLOSE_GRIPPER", 0, 0, 0)
PICKUP = [OPEN, xy(14000, 5000), z(8000), xy(5000, 5000), CLOSE, xy(8000, 5000)]
RETURN = [z(500), xy(1000, 1500), xy(8000, 5000), z(8000), xy(5000, 5000),
          OPEN, xy(14000, 5000), CLOSE]


def printing(plan):
    assert plan.origin == (8000, 5000, 8000) and plan.fixed_height
    assert [name for name, _ in plan.mapped] == ["A1", "B1", "C1", "D1"]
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
    saved = snapshot(run.experiment)
    completed, checkpoint, progress = saved.decode()
    assert completed.state.value == "completed" and not checkpoint.intents and not checkpoint.reviews
    assert [progress[name]["reagents"][plan.stock]["added_droplets"] for name, _ in plan.mapped] == [10] * 4
    return saved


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
    assert snapshot(run.experiment) == saved
    _, reopened = _open(experiment_model_factory, run.experiment)
    assert snapshot(reopened).decode() == saved.decode()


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
