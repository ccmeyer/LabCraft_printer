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


def _outcome(*, session=123, seq=42, requested=10, counts=(10, 10, 10, 10), phase=16, reason=1):
    return struct.pack("<II5HBB", session, seq, requested, *counts, phase, reason)


def _terminal(raw=None, *, session=123, seq=42, completed=42, fault=False, **extra):
    data = _status(session=session, completed=completed, interrupted=seq, Last_completed=completed,
                   Last_accepted=seq, Last_retired=completed, Current_command=seq,
                   Transport_paused=int(fault))
    if not fault:
        data["Regulator_motion"] = mfr.decode_regulator_motion(
            struct.pack("<7B6I", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, session, 0, 0)
        )
    if raw is not None:
        data.update(mfr.parse_tlv_payload(bytes((0x59, len(raw))) + raw))
    return dict(data, **extra)


def _queue_dispense(machine, events, *, acknowledge=True):
    machine._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
    machine.command_queue.command_number = 41
    machine.status_updated.connect(lambda frame: machine.update_command_numbers(
        frame["Current_command"], frame["Last_completed"], frame["Last_accepted"], frame["Last_retired"]
    ))
    command = machine.print_droplets(10, kwargs={"execution_intent_id": "intent"},
                                     handler=lambda **kw: events.append("credit"))
    assert command.status == "Added" and command.param3 == 123
    machine._write_frame.assert_not_called()
    command.dispense_writer = lambda result: events.append(result)
    machine.pump_send_queue()
    assert command.status == "Sent"
    assert machine._write_frame.call_args.args[0] == mfr.build_frame(0x22, 42, p1=10, p2=0, p3=123)
    machine.add_command_to_queue("WAIT", 10, 0, 0)
    if acknowledge:
        machine._on_queue_ack(42, {"ack_result": "accepted"})
    assert machine._write_frame.call_count == 1
    assert not machine.send_command_to_board(machine.command_queue.queue[-1])
    return command


def test_dispense_wire_golden_and_invalid_results():
    raw = bytes.fromhex("78563412 2a000000 0a00 0600 0600 0600 0600 10 02")
    got = mfr.DispenseResult.decode(raw)
    assert got.session == 0x12345678 and got.sequence == 42
    assert got.print_completed == got.refuel_completed == 6 and got.reason == "cancelled"
    started = mfr.DispenseResult.decode(_outcome(counts=(7, 6, 6, 6), phase=17, reason=4))
    assert "Print pulse 7 started but completion is unverified" in started.summary()
    tlv = bytes((0x59, 20)) + raw
    assert mfr.parse_tlv_payload(tlv + tlv)["Dispense_result"] is None
    for invalid in (raw[:-1], raw[:-1] + b"\x01", _outcome(seq=0), _outcome(session=0),
                    _outcome(reason=7), _outcome(phase=32), _outcome(counts=(10, 9, 10, 10)),
                    _outcome(counts=(11, 11, 11, 11)), _outcome(reason=6)):
        assert mfr.DispenseResult.decode(invalid) is None


@pytest.mark.parametrize("resume", [False, True])
def test_receipt_then_retirement_releases_lookahead_once(machine, resume):
    events = []
    command = _queue_dispense(machine, events)
    machine.command_queue.update_command_status(42, 42, 42, 42)
    machine.command_queue.complete_confirmed_prefix_before_fault(42)
    assert not events
    if resume:
        machine.update_status(_terminal(completed=41, Transport_paused=1))
        machine.update_status(_terminal(completed=41))
    machine.update_status(_terminal(_outcome(), completed=41))
    machine.pump_send_queue()
    assert command.status == "Executing" and machine._write_frame.call_count == 1
    machine.update_status(_terminal(_outcome()))
    machine.update_status(_terminal(_outcome()))
    machine.pump_send_queue()
    assert command.status == "Completed" and events == [command.dispense_result, "credit"]
    assert machine._write_frame.call_count == 2


@pytest.mark.parametrize("counts,phase,reason", [
    ((6, 6, 6, 6), 16, 2), ((6, 6, 5, 5), 18, 3), ((7, 6, 6, 6), 17, 4),
    ((6, 6, 6, 5), 19, 4), ((0, 0, 0, 0), 16, 4), ((10, 10, 10, 10), 16, 2),
])
def test_partial_or_cancelled_never_credits_even_at_completed_frontier(machine, counts, phase, reason):
    events = []
    cmd = _queue_dispense(machine, events)
    raw = _outcome(counts=counts, phase=phase, reason=reason)
    machine.update_status(_terminal(raw))
    machine.update_status(_terminal(raw))
    machine.pump_send_queue()
    assert machine._transport_fault_report and not cmd.dispense_verified
    assert events == [mfr.DispenseResult.decode(raw)]
    assert machine._write_frame.call_count == 1


@pytest.mark.parametrize("before", [False, True])
def test_regulator_trip_can_precede_timer_drain(machine, before):
    events = []
    cmd = _queue_dispense(machine, events)
    if before:
        machine.update_status(_terminal(completed=41, fault=True))
    raw = _outcome(counts=(6, 6, 5, 5), phase=18, reason=3)
    machine.update_status(_terminal(raw, completed=41, fault=True))
    machine.update_status(_terminal(raw, completed=41, fault=True))
    assert machine.regulator_motion_fault and not machine._transport_fault_report
    assert machine.regulator_motion_fault["dispense_result"]["print_completed"] == 6
    assert "no matching refuel" in machine.regulator_motion_fault["dispense_summary"]
    assert events == [mfr.DispenseResult.decode(raw)]
    assert cmd.status == "Canceled" and not cmd.mark_as_completed()


def test_clear_ack_does_not_erase_outstanding_receipt(machine):
    events = []
    cmd = _queue_dispense(machine, events)
    machine.clear_command_queue()
    machine._on_clear_ack()
    assert not machine.command_queue.queue
    raw = _outcome(counts=(6, 6, 6, 6), reason=2)
    machine.update_status(_terminal(raw, completed=41, Last_retired=42))
    assert not cmd.dispense_verified and events == [mfr.DispenseResult.decode(raw)]
    assert not machine._pending_dispense and not machine._transport_fault_report


def test_missing_delayed_or_old_data_cannot_unlock_until_matching_replay(machine):
    events = []
    cmd = _queue_dispense(machine, events)
    machine.update_status(_terminal(_outcome(session=456), session=456))
    machine.update_status(_terminal(_outcome(seq=41)))
    machine.update_status(_terminal())
    assert not events and machine._write_frame.call_count == 1
    machine.update_status(_terminal(_outcome()))
    assert events == [cmd.dispense_result, "credit"]


@pytest.mark.parametrize("raw", [None, _outcome(seq=43), _outcome(requested=11), b"bad"])
def test_missing_or_mismatched_proof_holds_queue_and_stops(machine, raw):
    events = []
    _queue_dispense(machine, events)
    for _ in range(3):
        machine.update_status(_terminal(raw))
    assert not events and machine._transport_fault_report and machine._tx_paused
    machine.update_status(_terminal(_outcome()))
    assert "credit" not in events and machine._write_frame.call_count == 1


def test_checkpoint_failure_blocks_motion_and_success(machine):
    events = []
    cmd = _queue_dispense(machine, events)
    cmd.dispense_writer = Mock(side_effect=OSError("disk full"))
    machine.update_status(_terminal(_outcome()))
    machine.update_status(_terminal(_outcome()))
    cmd.dispense_writer.assert_called_once()
    machine.pump_send_queue()
    assert machine._transport_fault_report and not events
    assert not cmd.dispense_verified and machine._write_frame.call_count == 1


def test_canceled_unstarted_dispense_does_not_hide_earlier_motion_failure(machine):
    events = []
    prior = machine.command_queue.add_command("ABSOLUTE_XY", 1, 1, 0)
    prior.mark_as_accepted()
    _queue_dispense(machine, events)
    raw = _outcome(counts=(0, 0, 0, 0), reason=2)
    machine.update_status(_terminal(raw, completed=40, Last_retired=42, Transport_paused=1))
    assert machine.get_xy_motion_recovery_state() == "clear_required"
    assert not machine._transport_fault_report
    assert events == [mfr.DispenseResult.decode(raw)]


def test_array_uses_app_limit_even_with_wider_result_counters(machine):
    machine._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
    options = {"execution_intent_id": "intent"}
    for bad in (0, True, 1.1, 1001, 65536):
        assert machine.print_droplets(bad, kwargs=options) is False
    assert not machine.command_queue.queue
    assert machine.print_droplets(1000, kwargs=options).tracked_dispense
    machine._write_frame.assert_not_called()


def test_unnegotiated_board_rejects_array_but_preserves_manual_command(machine):
    assert not machine.supports_dispense_results
    assert not machine.print_droplets(10, kwargs={"execution_intent_id": "test"})
    machine._write_frame.assert_not_called()
    assert machine.print_droplets(10).param3 == 0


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
    # Stale nonzero counters cannot establish the new HELLO boundary.
    assert machine._tx_paused
    normal.update(Last_completed=0, Current_command=0, Last_accepted=0, Last_retired=0)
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


@pytest.mark.parametrize("change", [
    {"cmd_depth": 1}, {"Current_command": 1}, {"Last_accepted": 1},
    {"Last_retired": 1}, {"Last_completed": 1}, {"Pause_after_seq32": 1},
    {"Last_completed": 4, "Last_accepted": 4, "Last_retired": 4, "Current_command": 4},
])
def test_hello_needs_empty_new_session_before_dispatch_or_review(machine, change):
    machine.command_queue.clear_queue(reset_counter=True)
    machine.begin_log_thread = Mock(return_value=True)
    machine._on_hello_ack({"capabilities": machine._transport_capabilities | mfr.TRANSPORT_CAP_DISPENSE_RESULT})
    fresh = _terminal(seq=0, completed=0)
    machine.update_status(dict(fresh, **change))
    assert machine._awaiting_first_status_after_hello
    assert machine.array_recovery_boundary() is None
    machine.update_status(fresh)
    assert machine.array_recovery_boundary() == (123, 0)
    machine.update_status(dict(fresh, cmd_depth=1))
    assert machine.array_recovery_boundary() is None
    machine.update_status(fresh)
    machine._block_dispatch_for_disconnect()
    assert machine.array_recovery_boundary() is None


@pytest.mark.parametrize("cause", ["manual", "silent", "serial", "reset"])
def test_old_dispense_cannot_cross_session_boundary(machine, cause):
    events = []
    cmd = _queue_dispense(machine, events)
    old = _terminal(_outcome())
    if cause == "manual":
        machine._block_dispatch_for_disconnect()
        machine.disconnect_handler()
    elif cause == "silent":
        machine._clear_transport_after_mcu_unresponsive()
    elif cause == "serial":
        machine._clear_transport_after_unclean_serial_loss()
    else:
        machine._reset_session_state_for_recovery()
    assert machine._pending_dispense is None and not machine.command_queue.queue
    machine.ser = SimpleNamespace(name="test", is_open=True)
    machine.begin_log_thread = Mock(return_value=True)
    machine._regulator_session = 124
    machine._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS |
                            mfr.TRANSPORT_CAP_REGULATOR_MOTION | mfr.TRANSPORT_CAP_DISPENSE_RESULT})
    machine.update_status(old)
    assert machine.array_recovery_boundary() is None
    machine.update_status(_terminal(session=124, seq=0, completed=0))
    assert machine.array_recovery_boundary() == (124, 0)
    assert not events and not cmd.dispense_verified
    assert machine._write_frame.call_count == 1


def test_failed_hello_reset_request_is_not_a_reboot_or_connection(machine):
    machine._record_black_box_event = Mock()
    machine._teardown_transport_for_retry = Mock()
    machine.reset_mcu_board = Mock()
    machine.connect_board = Mock()
    connected, reports = [], []
    machine.machine_connected_signal.connect(connected.append)
    machine.reset_report_received.connect(reports.append)
    machine.on_log_line_received("old HELLO_ACK")
    assert not connected
    machine._connection_attempts = 0
    for _ in range(3):
        machine._hello_timeout()
    machine.reset_mcu_board.assert_not_called()
    machine._hello_timeout()
    machine.reset_mcu_board.assert_called_once()
    machine._record_black_box_event.assert_any_call("handshake_hardware_reset_requested", {"attempt": 4})
    assert connected == [False] * 4 and not reports


def test_verified_result_without_ack_is_credited_once_and_old_timeout_is_inert(machine):
    events = []
    command = _queue_dispense(machine, events, acknowledge=False)
    machine.update_status(_terminal(_outcome()))
    machine._on_queue_ack_timeout(42)
    machine.update_status(_terminal(_outcome()))
    machine._on_queue_ack(42, {"ack_result": "accepted"})
    assert command.dispense_verified
    assert events == [command.dispense_result, "credit"]
    assert sum(call.args[0][2] == 0x22 for call in machine._write_frame.call_args_list) == 1


def test_review_requires_fresh_idle_status_and_rejects_later_busy_position_chunk(machine):
    machine._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
    normal = _terminal(seq=40, completed=40)
    machine.update_status(normal)
    assert machine.array_recovery_boundary() == (123, 40)
    machine._idle_dispense_at_ns -= machine._mcu_response_timeout_ms * 1_000_000
    assert machine.array_recovery_boundary() is None
    machine.update_status(normal)
    chunk = dict(normal)
    chunk.pop("cmd_depth")
    machine.update_status(chunk)
    assert machine.array_recovery_boundary() == (123, 40)
    machine.update_status(dict(chunk, Last_accepted=41))
    assert machine.array_recovery_boundary() is None
