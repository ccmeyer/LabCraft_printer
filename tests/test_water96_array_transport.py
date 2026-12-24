"""One calibrated array through the real queue, synthetic status and a memory-only port."""

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import capture_rack, machine
from rack_transfer_helpers import PARK, rack_app
from test_array_positioning import launch_for_stock
from test_execution_two_stock_workflow import _reload
from test_hil_rack_array import expected_frames, load_water, resume
from test_import_apply_transaction import calibrate_water96, import_water96
from tools.qualification.hil.pass_capture import attach_capture
from tools.qualification.hil.water96_replay import replay_water96


@pytest.fixture
def calibrated(rack_app, qtbot, tmp_path, experiment_model_factory, machine, fake_serial_main, request):
    stock = import_water96(rack_app, qtbot, tmp_path)
    source = rack_app[0].model.experiment_model
    calibrate_water96(source, stock, pulse_width_us=1800)
    model, experiment = _reload(experiment_model_factory, source)
    plan = experiment.get_execution_plan_snapshot()
    stock, = plan.stocks
    run = capture_rack(launch_for_stock(model, machine, stock), fake_serial_main, tmp_path, request)
    run.mm.print_pulse_width = 1800
    run.head.target_droplet_volume = stock.effective_volume_nL
    run.head.current_volume = 200.0
    load_water(run)
    run.trace = tmp_path / "water96.jsonl"
    run.capture = attach_capture(run.controller, run.trace)
    request.addfinalizer(run.capture.close)
    # Earlier actions, including the imager, are exercised in test_pickup_transport.
    # Start this isolated command test at the calibrated checkpoint.
    run.revoked = False
    guard = machine._pickup_guard = mfr._PickupGuard(lambda: run.revoked, calibration=True, printing=True)
    while guard.remaining[0] != "array":
        guard.remaining.popleft()
    guard.settled.append("load")
    guard.calibration.update(finished=True, triggers=2, droplets=1)
    machine.begin_pickup_array(plan)
    assert machine.regulate_print_pressure() and machine.regulate_refuel_pressure()
    run.drain()
    return run


@pytest.mark.sil_lifecycle
def test_guarded_water96_through_96_verified_wells(calibrated):
    run = calibrated
    board = run.board
    run.controller.print_array(evap_plate_dock_confirmed=True)
    assert run.controller.get_array_run_state() == "running", board.pickup_evidence()
    while run.queue:
        pause = len(run.credits) == 47 and run.queue[0].command_type == "DISPENSE"
        if pause:
            board.pickup_click("pause", lambda: run.retire(pause=True, duplicate=True))
            assert len(run.credits) == 48 and board.pickup_array_paused()
            expected = run.wire.writes + list(expected_frames([("RESUME", 0, 0, 0)]))
            board.pickup_click("resume", lambda: resume(run, expected, first="queue", final_well=False))
        else:
            run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
    run.drain()
    assert len(run.credits) == 96, board.pickup_evidence()
    assert run.position == PARK and run.controller.get_array_run_state() == "idle"
    assert board.deregulate_print_pressure() and board.deregulate_refuel_pressure()
    run.drain()
    board.end_pickup_array()
    run.capture.close()
    result = replay_water96(run.trace, run.experiment.experiment_dir_path)
    assert result["credits"] == 96 and result["total_droplets"] == 480
    assert result["pauses"] == result["resumes"] == 1
    board.pickup_click("unload", run.click)
    run.drain()
    run.inventory(False)
    assert board.pickup_evidence()["failure"] is None


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("operation", [
    "rogue", "revoke", "hold", "wrong-well", "capture", "early-return", "stray-move",
])
def test_no_unauthorized_print_or_automatic_restart(calibrated, operation):
    run = calibrated
    board = run.board
    if operation == "rogue":
        assert not board.print_droplets(5)
    elif operation == "early-return":
        with pytest.raises(RuntimeError):
            board.end_pickup_array()
    else:
        run.controller.print_array(evap_plate_dock_confirmed=True)
        assert run.controller.get_array_run_state() == "running"
        if operation == "revoke":
            run.revoked = True
        elif operation == "stray-move":
            assert not board.add_command_to_queue("ABSOLUTE_XY", 1000, 2000, 30000)
        elif operation == "capture":
            run.capture.error = "disk full"
        elif operation == "wrong-well":
            cmd, = [c for c in run.queue if c.command_type == "DISPENSE"]
            cmd.kwargs["well_id"] = "P6" if cmd.kwargs["well_id"] != "P6" else "A1"
        else:
            assert run.controller.pause_commands()
            assert not run.controller.resume_commands()
        for _ in range(20):
            if board.pickup_evidence()["failure"] or not run.queue:
                break
            run.retire()
    assert board.pickup_evidence()["failure"]
    assert not run.credits and not run.dispatches and "RESUME" not in run.sent
    with pytest.raises(ValueError):
        board.pickup_click("unload", run.click)


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("fault", ["stale", "watermark", "revoked", "lost"])
def test_resume_requires_a_current_held_array(calibrated, fault):
    run = calibrated
    board = run.board
    run.controller.print_array(evap_plate_dock_confirmed=True)
    while run.queue[0].command_type != "DISPENSE":
        run.retire()
    board.pickup_click("pause", run.controller.pause_commands)
    assert board.operator_pause_held and not board.pickup_array_paused()
    if fault == "watermark":
        run.report(Transport_paused=1, Pause_watermark_reached=1)
    elif fault == "stale":
        run.report(Transport_paused=1, Pause_watermark_reached=0)
        assert board.pickup_array_paused()
        board._pickup_guard.array.held_ns -= board._mcu_response_timeout_ms * 1_000_000
    else:
        run.report(Transport_paused=1, Pause_watermark_reached=0)
        assert board.pickup_array_paused()
        if fault == "lost":
            run.report(Transport_paused=0, Pause_watermark_reached=0)
        else:
            run.revoked = True
    assert not board.pickup_array_paused()
    with pytest.raises(ValueError, match="Water96 pickup stopped"):
        board.pickup_click("resume", run.controller.resume_commands)
    assert "RESUME" not in run.sent and board.operator_pause_held
