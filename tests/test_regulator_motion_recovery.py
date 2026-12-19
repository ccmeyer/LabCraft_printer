"""M3B from decoded device frames to the operator, without a serial device."""
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6 import QtWidgets

import Machine_FreeRTOS as mfr
from Controller import Controller
from View import MainWindow


def _status(session=123, *, state=1, receipt=0, request=0, current_session=True, phase=5, reason=6,
            channel=1, opcode=0x22, interrupted=42, completed=41, **extra):
    wire = struct.pack("<7B6I", 1, state, channel, phase, reason, opcode, current_session, 77, interrupted, completed,
                       session, receipt, request)
    fields = [(0x58, wire), (0x57, bytes([int(state != 0)])), (0x56, b"\x00")]
    for tag, number in ((0x50, 0), (0x51, 41), (0x52, 43), (0x53, 43), (0x54, 43), (0x55, 0)):
        fields.append((tag, struct.pack("<I", number)))
    data = mfr.parse_tlv_payload(b"".join(bytes([tag, len(raw)]) + raw for tag, raw in fields))
    data.update(extra)
    return data


@pytest.fixture
def machine(qapp, test_profile, tmp_path):
    machine = mfr.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    machine._transport_ready = True
    machine._transport_capabilities = mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION
    machine._regulator_session = 123
    machine._write_frame = Mock()
    machine._start_ack_wait = Mock()
    machine._awaiting_first_status_after_hello = False
    machine.command_queue.command_number = 40
    machine.ser = SimpleNamespace(name="test", is_open=True)
    yield machine
    machine._regulator_timer.stop()
    machine.stop_execution_timer()
    machine._stop_mcu_response_watchdog()


def _clear(machine):
    assert machine.clear_command_queue()
    seq = machine._pending_clear_request["seq32"]
    machine._on_clear_ack()
    machine.update_status(_status(state=2, receipt=seq))
    assert machine.regulator_recovery_state == "home_required"
    return seq


def test_first_fault_preserves_earlier_work_and_only_matched_rehome_unblocks(machine):
    events = []
    for command_type in ("WAIT", "DISPENSE", "WAIT"):
        cmd = machine.command_queue.add_command(
            command_type, 1, 0, 0, handler=lambda: events.append("completion")
        )
        cmd.mark_as_accepted()
    machine.xy_motion_faulted.connect(lambda report: events.append("xy"))
    machine.regulator_motion_faulted.connect(lambda report: events.append(report["regulator"]))
    machine.command_queue.commands_completed.connect(lambda: events.append("drain"))
    machine.update_status(_status())
    machine.update_status(_status())
    assert events == ["completion", "refuel", "drain"]
    assert machine.regulator_recovery_state == "clear_required"
    assert not machine.request_regulator_recovery()
    assert not machine.resume_commands()
    assert machine.clear_command_queue()
    receipt = machine._pending_clear_request["seq32"]
    machine._on_clear_ack()
    for frame in (_status(), _status(state=2, receipt=receipt + 3),
                  _status(state=2, receipt=receipt, cmd_depth=1),
                  _status(state=2, receipt=receipt, Last_retired=42)):
        machine.update_status(frame)
        assert machine.regulator_recovery_state == "clear_pending"
    machine.update_status(_status(state=2, receipt=receipt))
    assert machine._tx_paused and machine.regulator_recovery_state == "home_required"
    assert machine.command_queue.command_number == 43
    assert not machine.add_command_to_queue("DISPENSE", 1, 0, 0)
    assert machine.request_regulator_recovery()
    request = machine._regulator_request
    assert machine._write_frame.call_args.args[0] == mfr.build_frame(
        0x45, request, p1=77, p2=123, p3=receipt
    )
    assert not machine.request_regulator_recovery()
    machine.update_status(_status(state=3, receipt=receipt, request=request))
    assert machine.regulator_recovery_state == "homing"
    for stale in (_status(134, state=0, receipt=receipt, request=request),
                  _status(state=0, receipt=receipt, request=request + 1),
                  _status(state=0, receipt=receipt, request=request, cmd_depth=1),
                  _status(state=0, receipt=receipt, request=request, Last_completed=42),
                  _status(state=0, receipt=receipt, request=request, Last_retired=44,
                          Last_accepted=44, Current_command=44),
                  _status(state=0, receipt=receipt, request=request, Transport_paused=True)):
        machine.update_status(stale)
        assert machine.regulator_motion_fault and not machine.resume_commands()
    machine.update_status(_status(state=0, receipt=receipt, request=request))
    assert machine.regulator_recovery_state == "idle" and machine.regulator_motion_fault is None
    assert not machine._tx_paused and not machine.homed
    assert machine._write_frame.call_count == 2
    assert events == ["completion", "refuel", "drain"]


def test_first_connection_after_retained_print_limit_requires_two_deliberate_actions(machine):
    # HELLO starts a new session. The interrupted diagnostic was from the
    # previous boot. Its identity check consumed no work sequence numbers.
    def status(state=1, receipt=0, request=0):
        return _status(state=state, receipt=receipt, request=request, current_session=False,
                       phase=10, reason=9, channel=0, opcode=0xFA, interrupted=1, completed=0,
                       Last_completed=0, Last_accepted=0, Current_command=0, Last_retired=0)

    machine.command_queue.command_number = 0
    machine._awaiting_first_status_after_hello = True
    machine.update_status(status())
    report = machine.regulator_motion_fault
    assert report["regulator"] == "print" and "unexpected limit" in report["failure_reason"]
    assert not report["current_session"] and report["failed_command_number"] == 1
    assert machine.regulator_recovery_state == "clear_required"
    assert not machine.request_regulator_recovery() and not machine.resume_commands()
    machine._write_frame.assert_not_called()

    assert machine.clear_command_queue()
    receipt = machine._pending_clear_request["seq32"]
    machine._on_clear_ack()
    assert not machine.request_regulator_recovery()
    machine.update_status(status(2, receipt))
    assert machine.regulator_recovery_state == "home_required" and machine._tx_paused
    assert machine._write_frame.call_count == 1
    assert machine.request_regulator_recovery()
    request = machine._regulator_request
    assert machine._write_frame.call_args.args[0] == mfr.build_frame(
        0x45, request, p1=77, p2=123, p3=receipt
    )
    machine.update_status(status(3, receipt, request))
    assert machine.regulator_recovery_state == "homing" and not machine.resume_commands()
    machine.update_status(status(0, receipt, request))
    assert machine.regulator_recovery_state == "idle" and not machine.regulator_motion_fault
    assert not machine.command_queue.queue and machine.command_queue.command_number == 0
    assert not machine.homed and machine._write_frame.call_count == 2


def test_late_clear_result_cannot_authorize_motion(machine):
    machine.update_status(_status())
    assert machine.clear_command_queue()
    receipt = machine._pending_clear_request["seq32"]
    machine._on_clear_ack(timed_out=True)
    machine._wait_for_clear_status_deadline = 0
    machine.update_status(_status())
    machine.update_status(_status(state=2, receipt=receipt))
    assert machine.regulator_recovery_state == "clear_required"
    assert machine._tx_paused and not machine.request_regulator_recovery()
    assert _clear(machine) != receipt


def test_late_success_confirms_liveness_without_releasing_the_interlock(machine):
    machine.update_status(_status())
    receipt = _clear(machine)
    assert machine.request_regulator_recovery()
    request = machine._regulator_request
    machine._regulator_recovery_timeout()
    machine._mark_mcu_rx = Mock()
    machine.update_status(_status(state=0, receipt=receipt, request=request, __host_rx_monotonic_ns=12345))
    machine._mark_mcu_rx.assert_called_once_with("status", 12345)
    assert machine.regulator_recovery_state == "unavailable"
    assert machine._tx_paused and not machine.resume_commands()


def test_reconnect_retains_fault_until_new_clear_and_rejects_old_session(machine):
    machine.update_status(_status())
    receipt = _clear(machine)
    assert machine.request_regulator_recovery()
    request = machine._regulator_request
    machine._reset_session_state_for_recovery()
    machine._send_hello()
    session = machine._regulator_session
    assert machine._write_frame.call_args.args[0] == mfr.build_frame(
        mfr.HELLO, machine._control_seq_base, p1=0x52454701, p2=session, p3=77
    )
    machine.begin_log_thread = Mock(return_value=True)
    machine._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS | 16})
    machine.update_status(_status(state=0, receipt=receipt, request=request))
    assert machine.regulator_motion_fault and not machine.request_regulator_recovery()
    machine.update_status(_status(session, current_session=False, Last_completed=0, Last_accepted=0,
                                  Current_command=0, Last_retired=0))
    assert machine.get_xy_motion_recovery_state() == "idle"
    assert machine.regulator_recovery_state == "clear_required"
    assert not machine.request_regulator_recovery()
    assert not machine.resume_commands()


@pytest.mark.parametrize("failure", ["timeout", "home_failed", "write_failed", "disconnect"])
def test_lost_or_failed_recovery_never_retries_or_releases(machine, failure):
    machine.update_status(_status())
    receipt = _clear(machine)
    if failure == "write_failed":
        machine._write_frame.side_effect = OSError("write failed")
    assert machine.request_regulator_recovery() == (failure != "write_failed")
    request = machine._regulator_request
    if failure == "timeout":
        machine._regulator_recovery_timeout()
    elif failure == "home_failed":
        machine.update_status(_status(request=request))
    elif failure == "disconnect":
        machine._block_dispatch_for_disconnect()
    if request:
        machine.update_status(_status(state=0, receipt=receipt, request=request))
    assert machine.regulator_motion_fault and machine._tx_paused
    assert not machine.request_regulator_recovery() and not machine.resume_commands()
    assert machine._write_frame.call_count == 2


def test_capability_required_only_for_new_feature_and_never_downgrades_an_active_fault(machine):
    machine.begin_log_thread = Mock(return_value=True)
    machine._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS})
    normal = _status(Transport_paused=0)
    normal.pop("Regulator_motion")
    machine.update_status(normal)
    assert not machine._tx_paused
    assert not machine.request_regulator_recovery()
    machine._transport_capabilities |= 16
    machine.update_status(_status())
    machine._send_hello()
    machine._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS})
    machine.update_status(normal)
    assert machine.regulator_recovery_state == "unavailable"
    assert not machine.resume_commands() and not machine.request_regulator_recovery()


def test_missing_negotiated_status_blocks_transport_instead_of_guessing_xy(machine):
    machine.update_status(_status(Regulator_motion=None))
    assert machine._transport_fault_report["fault_code"] == "invalid_regulator_status"
    assert not machine.add_command_to_queue("WAIT", 1, 0, 0)
    assert not machine.regulator_motion_fault


@pytest.mark.parametrize("phase,reason", [(5, 6), (10, 10), (10, 2)] + [(10, r) for r in range(11, 21)])
def test_operator_banner_clear_and_rehome_need_distinct_current_confirmations(machine, monkeypatch, phase, reason):
    c = Controller.__new__(Controller)
    c.machine = machine
    c._array_state = "stop_requested"
    c._array_context = {"soft_stop_pending": True, "stock_id": "s"}
    c._invalidate_paused_array_soft_stop_attempt = Mock()
    c._mark_evap_plate_dock_check_required = Mock()
    c._get_experiment_progress_status_for_array = Mock(return_value={"has_printed_progress": True})
    c._array_has_remaining_wells_for_loaded_stock = Mock(return_value=True)
    c._record_print_array_audit_event = Mock()
    c._stream_capture_manager = Mock(return_value=None)
    c._emit_machine_workflow_interrupted = Mock()
    c.update_expected_with_current = Mock()
    c.model = SimpleNamespace(machine_model=Mock(machine_connected=True))
    c.error_occurred_signal = Mock()
    c.regulator_recovery_changed = machine.regulator_recovery_changed
    machine.regulator_motion_faulted.connect(c.handle_regulator_motion_fault)
    class Window(QtWidgets.QMainWindow):
        _confirm_regulator_recovery = MainWindow._confirm_regulator_recovery
        _show_regulator_recovery = MainWindow._show_regulator_recovery
    window = Window()
    window.controller = c
    window.popup_message = Mock()
    MainWindow._init_regulator_recovery_ui(window)
    try:
        machine.update_status(_status(phase=phase, reason=reason))
        assert not window.regulator_recovery_bar.isHidden()
        assert "Refuel" in window.regulator_recovery_label.text()
        if phase == 10:
            assert "pressure regulation" in window.regulator_recovery_label.text()
            explanation = mfr._REGULATOR_FAILURES[reason]
            assert explanation.capitalize() in window.regulator_recovery_label.text()
            assert explanation in c.error_occurred_signal.emit.call_args.args[1]
            assert c._record_print_array_audit_event.call_args.kwargs["details"]["regulator_fault"]["failure_reason"] == explanation
            assert "air line" in c.error_occurred_signal.emit.call_args.args[1]
        assert c._array_context is None and c._array_state == "resume_ready"
        assert window.regulator_recovery_button.text() == "Clear Queue"
        prompt = Mock(return_value=QtWidgets.QMessageBox.No)
        monkeypatch.setattr(QtWidgets.QMessageBox, "question", prompt)
        window.regulator_recovery_button.click()
        machine._write_frame.assert_not_called()
        old = c.regulator_recovery_snapshot()
        prompt.return_value = QtWidgets.QMessageBox.Yes
        window.regulator_recovery_button.click()
        receipt = machine._pending_clear_request["seq32"]
        machine._on_clear_ack()
        machine.update_status(_status(state=2, receipt=receipt, phase=phase, reason=reason))
        assert not c.confirm_regulator_recovery(old)
        assert window.regulator_recovery_button.text() == "Rehome Regulators"
        window.regulator_recovery_button.click()
        assert machine._write_frame.call_count == 2
        assert "near ambient" in prompt.call_args.args[2]
        machine.update_status(_status(state=0, receipt=receipt, request=machine._regulator_request,
                                      phase=phase, reason=reason))
        assert window.regulator_recovery_bar.isHidden()
        assert "Printing remains stopped" in window.statusBar().currentMessage()
    finally:
        window.close()
