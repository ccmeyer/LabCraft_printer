"""One calibrated array through the real queue, synthetic status and a memory-only port."""

from pathlib import Path
from random import Random
from unittest.mock import patch

import pytest

import Machine_FreeRTOS as mfr
from hil_6f_receipts import Port, ack, status
from hil_rack import capture_rack, machine
from rack_transfer_helpers import PARK, rack_app
from test_array_positioning import launch_for_stock
from test_execution_two_stock_workflow import _apply, _reload
from test_hil_rack_array import expected_frames, load_water, resume
from test_import_apply_transaction import import_water96
from test_serial_reader import _frame, _tlv
from tools import hil_pilot_contract as contract, operator_print
from tools.qualification.hil.pass_capture import attach_capture
from tools.qualification.hil.telemetry_capture import attach_telemetry
from tools.qualification.hil.water96_calibration import verify_saved
from tools.qualification.hil.water96_replay import replay_water96


@pytest.fixture
def calibrated(rack_app, qtbot, tmp_path, experiment_model_factory, machine, request):
    stock = import_water96(rack_app, qtbot, tmp_path)
    source = rack_app[0].model.experiment_model
    # Use the last trial's non-integral volume as a disposable test input.
    _apply(source, stock, 8.848831633453116, phase="sweep", pw_us=1300, pressure_psi=0.62)
    model, experiment = _reload(experiment_model_factory, source)
    plan = experiment.get_execution_plan_snapshot()
    stock, = plan.stocks
    run = capture_rack(launch_for_stock(model, machine, stock), Port(), tmp_path, request)
    run.mm.current_print_pressure = run.mm.target_print_pressure = 0.62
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
    from test_operator_print import pickup_events
    run.steps = []
    run.assignment = dict(plan_id=plan.plan_id, head_id=stock.printer_head_id, slot=1, volume_ul=200)
    for stage, counts, fields in pickup_events(calibration=True):
        if stage == "calibrated":
            fields.update(verify_saved(experiment.experiment_dir_path, plan.plan_id, stock.printer_head_id,
                                       200, require_sweep=True))
        if fields:
            fields.update(run.assignment)
        run.steps.append(dict(stage=stage, guard=counts, **fields))
        if stage == "calibrated":
            break
    guard.settled.append("load")
    guard.apply_attempted = True
    guard.calibration.update(counts["calibration"])
    guard.writes.update(counts["writes"])
    machine.begin_pickup_array(plan)
    assert machine.regulate_print_pressure() and machine.regulate_refuel_pressure()
    run.drain()
    return run


def split_at_start(run):
    """Deliver a status header after dock approval, then finish decoding on the next tick."""
    board, ctrl = run.board, run.controller
    reader = board.reader = mfr.SerialReader(run.wire)
    reader.status_received.connect(board.update_status)
    reader.ackReceived.connect(board._on_any_ack)
    run.report(print_active=1, refuel_active=1)
    assert ctrl._array_recovery_boundary()
    # Preserve the calibrated settings. Use the firmware queue and motion fields
    # without the generic test frame's zero pressure / pulse-width placeholders.
    payload = status(run.last, complete=True)[2:-2]
    tags = mfr.parse_tlvs(payload[1:])
    packet = _frame(payload[:1] + b"".join(_tlv(k, v) for k, v in tags.items() if 0x50 <= k <= 0x59))
    run.wire.append_inbound(packet[:2])
    assert not reader._read_batch() and reader.receive_snapshot()["buffered_bytes"] == 2
    before = list(run.sent)
    board.pickup_click("start", lambda: ctrl.print_array(evap_plate_dock_confirmed=True))
    assert not board.pickup_start_rejected() and ctrl.array_start_pending()
    run.wire.append_inbound(packet[2:])
    ((signal, frame),) = reader._read_batch()
    # The callback is still waiting in Qt. No approach, intent or dispense yet.
    ctrl.advance_pending_array_start()
    assert ctrl.array_start_pending() and run.sent == before and not run.queue and run.capture.unstarted
    signal.emit(frame)
    ctrl.advance_pending_array_start()
    assert not ctrl.array_start_pending() and not board.pickup_start_rejected()
    assert ctrl.array_start_wait_stats()["wait_count"] >= 1


def fragmented_dispense_ack(run, rng):
    """A delayed acceptance can neither credit a well nor launch another dispense."""
    board, cmd = run.board, run.queue[0]
    assert cmd.status == "Sent"
    # The fixture normally settles queue acceptance directly. Arm the
    # application's real callback for this command only.
    with patch.object(board, "_start_ack_wait", mfr.Machine._start_ack_wait.__get__(board)):
        board._start_command_ack_wait(cmd)
    packet = ack(mfr.CMD_QUEUE_ACK, cmd.command_number,
                 _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED])))
    before = len(run.credits), len(run.dispatches)
    split = rng.randrange(1, len(packet))
    run.wire.append_inbound(packet[:split])
    assert not board.reader._read_batch()
    board.pump_send_queue()
    run.wire.append_inbound(packet[split:])
    ((signal, frame),) = board.reader._read_batch()
    assert cmd.status == "Sent"
    signal.emit(frame)
    assert cmd.status == "Accepted"
    assert (len(run.credits), len(run.dispatches)) == before


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("split", [False, True], ids=["immediate", "split"])
def test_guarded_water96_through_96_verified_wells(calibrated, request, split):
    run = calibrated
    board = run.board
    folder = run.trace.parent
    telemetry = attach_telemetry(board, folder / operator_print.TELEMETRY, "memory-peer")
    request.addfinalizer(telemetry.close)
    if split:
        split_at_start(run)
        rng = Random(495)
    else:
        board.pickup_click("start", lambda: run.controller.print_array(evap_plate_dock_confirmed=True))
    assert run.controller.get_array_run_state() == "running", board.pickup_evidence()
    while run.queue:
        if split and run.queue[0].command_type == "DISPENSE" and len(run.credits) in (0, 47, 48, 95):
            fragmented_dispense_ack(run, rng)
        pause = len(run.credits) == 47 and run.queue[0].command_type == "DISPENSE"
        if pause:
            board.pickup_click("pause", lambda: run.retire(pause=True, duplicate=True))
            assert len(run.credits) == 48 and board.pickup_array_paused()
            expected = run.wire.writes + list(expected_frames([("RESUME", 0, 0, 0)]))
            first = "regulators" if split else "queue"
            board.pickup_click("resume", lambda: resume(run, expected, first=first, final_well=False))
        else:
            run.retire(duplicate=run.queue[0].command_type == "DISPENSE")
    run.drain()
    assert len(run.credits) == 96, board.pickup_evidence()
    assert run.position == PARK and run.controller.get_array_run_state() == "idle"
    assert board.deregulate_print_pressure() and board.deregulate_refuel_pressure()
    run.drain()
    board.end_pickup_array()
    run.capture.close()
    directory = Path(run.experiment.experiment_dir_path)
    result = replay_water96(run.trace, directory, measured=run.steps[-1])
    assert result["credits"] == 96 and result["total_droplets"] == 960
    assert result["pauses"] == result["resumes"] == 1
    run.steps.append(dict(stage="printed", guard=board.pickup_evidence(), **run.assignment,
                          **{k: result[k] for k in contract.ARRAY_EVIDENCE}))
    contract.check_pickup(run.steps, calibration=True, printing=True, complete=False)
    board.pickup_click("unload", run.click)
    run.drain()
    run.inventory(False)
    assert board.pickup_evidence()["failure"] is None
    run.steps.append(dict(stage="returned", guard=board.pickup_evidence(), **run.assignment))
    run.controller.model.location_model.get_location_dict.side_effect = lambda name: PARK if name == "home" else None
    board.pickup_click("park", lambda: run.controller.move_to_location("home", manual=True))
    run.drain()
    assert run.position == PARK
    run.steps.append(dict(stage="parked", guard=board.pickup_evidence(), target_xyz=PARK,
                          reported_xyz=run.position, **run.assignment))
    board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)
    board.disconnect_board()
    for code in (mfr.BYE_ACK, mfr.BYE_DONE):
        board._on_any_ack(dict(ack_cmd=code, seq32=board._goodbye_seq32))
    run.steps.append(dict(stage="complete", guard=board.pickup_evidence()))
    experiment = operator_print.completed_experiment(directory.parent, set())
    contract.check_array_receipt(dict(status="passed", experiment=experiment, steps=run.steps, water96=result))
    assert telemetry.close()
    summary = operator_print.performance_report(folder, "memory-peer")
    assert summary["coverage"] == "complete", summary
    assert summary["credits"]["stock_wells"] == result["credits"] == 96
    assert summary["credits"]["droplets"] == result["total_droplets"] == 960
    assert summary["status"]["gaps_ms"]["count"] > 0
    assert summary["commands"]["by_type"]["DISPENSE"]["sent_to_completed_ms"]["count"] == 96


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("operation", [
    "rogue", "revoke", "hold", "wrong-well", "capture", "early-return", "stray-move", "preflight",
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
        board.pickup_click("start", lambda: run.controller.print_array(evap_plate_dock_confirmed=True))
        assert run.controller.get_array_run_state() == "running"
        if operation == "revoke":
            run.revoked = True
        elif operation == "preflight":
            with pytest.raises(RuntimeError, match="Unsettled"):
                board.fail_pickup_preflight(run.controller)
            assert not board.pickup_evidence().get("recovery")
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
@pytest.mark.parametrize("fault", ["stale", "watermark", "revoked", "lost", "resuming"])
def test_resume_requires_a_current_held_array(calibrated, fault):
    run = calibrated
    board = run.board
    board.pickup_click("start", lambda: run.controller.print_array(evap_plate_dock_confirmed=True))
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
            assert "lost array pause" in board.pickup_evidence()["failure"]
        elif fault == "resuming":
            board.pickup_click("resume", run.controller.resume_commands)
            assert board.operator_pause_held and run.sent[-1] == "RESUME"
        else:
            run.revoked = True
    assert not board.pickup_array_paused()
    if fault in ("lost", "resuming"):
        assert run.queue and run.queue[0].command_type == "DISPENSE"
        before = run.sent
        board.stop_pickup("automation stopped")
        assert run.sent == before + ["PAUSE"]
        assert not board.resume_commands()
    with pytest.raises(ValueError, match="Water96 pickup stopped"):
        board.pickup_click("resume", run.controller.resume_commands)
    assert run.sent.count("RESUME") == int(fault == "resuming") and board.operator_pause_held
