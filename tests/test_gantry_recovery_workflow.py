"""Gantry recovery through the real operator dialog and an in-memory serial port."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from recovery_helpers import check_command, queue_status, recovery_app
from test_controller_print_guards import _endpoint_guard
from test_recovery_reader_boundaries import _ack
from test_serial_reader import _tlv


# StepperLimitPolicy::finalHomeBackoffSteps uses a quarter of the 1000-unit request.
HOME_XYZ = (250, 250, 250)


def _accepted(seq):
    return _ack(mfr.CMD_QUEUE_ACK, seq, _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED])))


@pytest.mark.parametrize("feedback", [
    pytest.param(HOME_XYZ, id="confirmed"),
    pytest.param((500, 500, 500), id="saved-waypoint"),
    pytest.param(None, id="missing-clear-status"),
])
def test_operator_gantry_recovery(recovery_app, feedback):
    components, feed, driver = recovery_app
    board, view = components.machine, components.view
    model = components.model.machine_model
    # Bare simulation bypasses position checks. Use the app guard with an offline identity.
    controller = components.controller
    controller.configuration_safety_guard = _endpoint_guard(maximum=dict.fromkeys("XYZ", 20000))
    controller.machine_data_paths = SimpleNamespace(machine_uuid="offline")
    model.motors_enabled = True
    board.homed = True
    model.handle_home_complete()
    writes = board.ser.writes
    reports = []
    board.xy_motion_faulted.connect(reports.append)

    # Dispatch requires a fresh status. The move fails before the accepted tail runs.
    feed(queue_status(0, 0))
    move = board.set_absolute_XY(1500, 2000)
    assert move.status == "Sent"
    failed = check_command(writes[0], 0x0E, 1500, 2000, 30000)
    feed(_accepted(failed))
    assert move.status == "Accepted"
    tail = board.wait_ms(20)
    last = check_command(writes[1], 0x50, 20, 0, 0)
    assert last == failed + 1
    feed(_accepted(last))

    fault = queue_status(last, failed - 1, paused=True)
    feed(fault)
    driver.app.processEvents()
    dialog = view._xy_motion_recovery_dialog
    button = dialog.primary_button
    banner = view.xy_motion_recovery_banner

    def blocked(state, count):
        assert board.get_xy_motion_recovery_state() == state
        assert dialog.isVisible() and banner.isVisible()
        assert not model.motors_are_homed()
        assert board.wait_ms(10) is False
        assert len(writes) == count

    blocked("clear_required", 2)
    assert move.status == tail.status == "Canceled"
    assert "ABSOLUTE_XY" in dialog.detail_label.text()
    assert f"sequence {failed}" in dialog.detail_label.text()
    report, = reports
    assert report["black_box_log_path"] in dialog.detail_label.text()

    assert "Clear Queue" in button.text()
    driver.click(button)
    receipt = check_command(writes[2], 0xF2)
    feed(_ack(mfr.CLEAR_ACK, receipt))
    blocked("clear_pending", 3)
    assert not button.isEnabled()
    events = board.black_box_recorder.recent_events
    settled = queue_status(last, failed - 1)
    if feedback is None:
        # Expire the wait without sleeping. A still-paused update triggers the check.
        board._wait_for_clear_status_deadline = 0
        feed(fault)
        assert any(e["kind"] == "clear_status_timeout" and e["payload"]["seq32"] == receipt
                   for e in events())
        feed(settled)  # A late idle update cannot authorize Home.
        blocked("clear_required", 3)
        assert dialog.feedback_label.isVisible()
        assert "Clear Queue" in button.text() and button.isEnabled()
        return

    feed(settled)
    blocked("home_required", 3)
    assert "Home Machine" in button.text()
    driver.click(button)
    # HOME_Z, HOME_XY, HOME_PR_BOTH. Withhold the final completion.
    for index, opcode in enumerate((0x07, 0x43, 0x44), 1):
        seq = check_command(writes[2 + index], opcode, 10000, 1000, 1000)
        assert seq == last + index
        feed(_accepted(seq))
    feed(queue_status(seq - 1, seq - 1, current=seq, position=HOME_XYZ))
    assert model.get_current_position_dict_capital() == dict(zip("XYZ", HOME_XYZ))
    blocked("home_in_progress", 6)
    assert not button.isEnabled()
    feed(queue_status(seq, seq))
    driver.app.processEvents()
    assert board.get_xy_motion_recovery_state() == "idle"
    assert board.homed and model.motors_are_homed()
    assert not dialog.isVisible() and not banner.isVisible()
    assert len(writes) == 6

    def capture():
        return controller.capture_configuration_point("plate:test:bottom_right", workflow="plate_calibration")

    # The earlier XYZ arrived before the batch finished. XY alone still leaves Z stale.
    assert capture() is False
    feed(queue_status(seq, seq, position=feedback[:2]))
    assert capture() is False
    assert "position_reconciliation_pending" in controller._configuration_capture_readiness()["reason_codes"]
    feed(queue_status(seq, seq, position=feedback))
    if feedback != HOME_XYZ:
        assert capture() is False
        assert "expected_position_mismatch" in controller._configuration_capture_readiness()["reason_codes"]
        return
    assert capture() == dict(zip("XYZ", HOME_XYZ))

    wait = board.wait_ms(10)
    assert check_command(writes[6], 0x50, 10, 0, 0) == seq + 1
    feed(_accepted(seq + 1))
    feed(queue_status(seq + 1, seq + 1))
    assert wait.status == "Completed"

    # The fault file freezes before cancellation. Check recovery in the live recorder.
    assert board.black_box_recorder.writer.wait()
    snapshot = json.loads(Path(report["black_box_log_path"]).read_text(encoding="utf-8"))
    assert snapshot["reason"] == "gantry_motion_failure"
    assert snapshot["snapshot_id"] == report["snapshot_id"]
    trigger = snapshot["trigger"]
    assert trigger["failed_command_number"] == failed
    assert trigger["failed_command_type"] == "ABSOLUTE_XY"
    assert trigger["frontiers"]["retired"] == last
    assert any(event["kind"] == "xy_motion_recovery_completed"
               and event["payload"]["failed_command_number"] == failed
               for event in events())
