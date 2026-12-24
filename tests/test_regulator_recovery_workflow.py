"""Operator recovery through the composed Qt app and the production serial protocol."""
import struct
from functools import partial

import pytest
from PySide6.QtWidgets import QMessageBox

import Machine_FreeRTOS as mfr
from recovery_helpers import check_command, recovery_app
from test_recovery_reader_boundaries import _ack
from test_serial_reader import _frame, _tlv


SESSION, FAULT_ID = 123, 77
IDLE, FAULT, CLEARED, HOMING = range(4)


def _status(current, fault, state, receipt=0, attempt=0):
    # A retained failure describes an earlier command. This session's queue starts empty.
    interrupted, completed, retired = (42, 41, 43) if current else (1, 0, 0)
    motion = struct.pack("<7B6I", 1, state, *fault, current, FAULT_ID, interrupted, completed,
                         SESSION, receipt, attempt)
    counters = (0, completed, retired, retired, retired, 0)
    progress = b"".join(_tlv(tag, struct.pack("<I", value))
                        for tag, value in enumerate(counters, 0x50))
    return _frame(bytes([mfr.CMD_STATUS]) + progress + _tlv(0x56, b"\x00")
                  + _tlv(0x57, bytes([state != IDLE])) + _tlv(0x58, motion))


@pytest.mark.parametrize("current, regulator, reason, fault", [
    # Channel, phase, failure reason and interrupted opcode from the device.
    pytest.param(True, "Refuel", "switch did not release", (1, 5, 6, 0x22), id="current-refuel-switch"),
    pytest.param(False, "Print", "unexpected limit", (0, 10, 9, 0xFA), id="retained-print-limit"),
])
@pytest.mark.parametrize("timeout", [False, True], ids=["matched", "missing"])
def test_operator_regulator_recovery(recovery_app, current, regulator, reason, fault, timeout):
    components, feed, driver = recovery_app
    board, view = components.machine, components.view
    writes = board.ser.writes
    button = view.regulator_recovery_button
    status = partial(_status, current, fault)
    board._transport_capabilities |= mfr.TRANSPORT_CAP_REGULATOR_MOTION
    board._regulator_session = SESSION
    board._awaiting_first_status_after_hello = not current
    board.command_queue.command_number = 43 if current else 0
    if current:
        board.homed = True
        components.model.machine_model.handle_home_complete()

    def confirm(action):
        driver.app.processEvents()
        assert button.isVisible() and button.isEnabled() and button.text() == action
        before = list(writes)
        driver.click_with_message_boxes(button, [("Regulator recovery", QMessageBox.No)])
        assert writes == before
        driver.click_with_message_boxes(button, [("Regulator recovery", QMessageBox.Yes)])
        assert len(writes) == len(before) + 1
        return writes[-1]

    assert view.regulator_recovery_bar.isHidden()
    feed(status(FAULT))
    assert board.regulator_motion_fault["current_session"] is current
    banner = view.regulator_recovery_label
    assert banner.isVisible() and regulator in banner.text() and reason in banner.text()
    assert not writes
    receipt = check_command(confirm("Clear Queue"), 0xF2)

    feed(_ack(mfr.CLEAR_ACK, receipt))
    assert board.regulator_recovery_state == "clear_pending"
    driver.app.processEvents()
    assert not button.isVisible()
    assert not board.request_regulator_recovery()
    feed(status(CLEARED, receipt + 1))
    assert board.regulator_recovery_state == "clear_pending"
    assert not board.request_regulator_recovery()
    feed(status(CLEARED, receipt))
    assert len(writes) == 1
    attempt = check_command(confirm("Rehome Regulators"), 0x45, FAULT_ID, SESSION, receipt)

    feed(status(HOMING, receipt, attempt))
    feed(status(IDLE, receipt, attempt + 1))
    assert board.regulator_recovery_state == "homing" and banner.isVisible()
    driver.app.processEvents()
    assert not button.isVisible()
    assert not board.resume_commands() and not board.print_droplets(1)
    if timeout:
        # Withhold the matching completion through the deadline, then deliver it late.
        assert board._regulator_timer.isActive()
        board._regulator_timer.timeout.emit()
        assert board.regulator_recovery_state == "unavailable"

    feed(status(IDLE, receipt, attempt))
    driver.app.processEvents()
    if timeout:
        assert banner.isVisible() and board.regulator_recovery_state == "unavailable"
        assert not button.isVisible()
        assert board.regulator_motion_fault and not board.request_regulator_recovery()
        assert not board.resume_commands() and not board.print_droplets(1)
    else:
        assert board.regulator_recovery_state == "idle" and not board.regulator_motion_fault
        assert view.regulator_recovery_bar.isHidden()
        assert "Printing remains stopped" in view.statusBar().currentMessage()
    assert components.controller.get_array_run_state() == "idle"
    assert not board.homed and not components.model.machine_model.motors_are_homed()
    assert not board.command_queue.queue
    assert len(writes) == 2
