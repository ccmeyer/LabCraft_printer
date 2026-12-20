import json
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import Machine_FreeRTOS as mfr


class _DummySerial:
    def __init__(self):
        self.is_open = True
        self.close_calls = 0

    def reset_input_buffer(self):
        return None

    def close(self):
        self.close_calls += 1
        self.is_open = False


class _DummyTimer:
    def __init__(self):
        self.stop_calls = 0
        self.delete_calls = 0

    def stop(self):
        self.stop_calls += 1
        return None

    def deleteLater(self):
        self.delete_calls += 1
        return None


def _make_machine(qapp, test_profile, tmp_path):
    machine = mfr.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    machine.ser = _DummySerial()
    machine.port = "COM9"
    machine._begin_recovery_handshake = lambda: None
    return machine


def _read_single_snapshot(machine, tmp_path):
    assert machine.black_box_recorder.writer.wait()
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    return json.loads(files[0].read_text(encoding="utf-8"))


def _deliver_queue_ack(machine, seq32, ack_result, *, expected_seq32=None):
    machine._on_any_ack(
        {
            "ack_cmd": mfr.CMD_QUEUE_ACK,
            "seq8": int(seq32) & 0xFF,
            "seq32": int(seq32),
            "ack_result": ack_result,
            "expected_seq32": expected_seq32,
            "capabilities": None,
        }
    )


def test_pause_and_clear_record_control_transaction_lifecycle(
    qapp,
    test_profile,
    tmp_path,
    fake_serial_main,
):
    machine = mfr.Machine(
        SimpleNamespace(),
        profile=test_profile,
        black_box_log_dir=tmp_path,
    )
    machine.ser = fake_serial_main
    machine.port = "COM9"
    machine._start_ack_wait = lambda *args, **kwargs: None

    assert machine.pause_commands() is True
    assert machine.clear_command_queue() is True
    machine._on_clear_ack(timed_out=False)
    machine.update_status(
        {
            "cmd_depth": 0,
            "Current_command": 9,
            "Last_completed": 8,
            "Last_retired": 9,
            "Transport_paused": False,
        }
    )

    events = machine.black_box_recorder.recent_events()
    pause_events = [
        event
        for event in events
        if event["payload"].get("command") == "PAUSE"
    ]
    clear_events = [
        event
        for event in events
        if event["payload"].get("command") == "CLEAR_QUEUE"
    ]

    assert [event["kind"] for event in pause_events] == [
        "control_command_tx_started",
        "control_command_tx_succeeded",
    ]
    assert [event["kind"] for event in clear_events] == [
        "control_command_tx_started",
        "control_command_tx_succeeded",
    ]
    assert clear_events[0]["payload"]["seq32"] == machine._control_seq_base
    assert any(
        event["kind"] == "clear_ack_received"
        and event["payload"]["seq32"] == machine._control_seq_base
        for event in events
    )
    assert any(
        event["kind"] == "clear_status_confirmed"
        and event["payload"]["seq32"] == machine._control_seq_base
        for event in events
    )


def _benign_startup_report():
    return {
        "summary": "Board restarted after software reset.",
        "reset_cause": 3,
        "reset_cause_name": "software",
        "flags": 5,
        "reset_flags_raw": 0x14000003,
        "pending": False,
        "sticky": True,
        "recovery_boot": True,
        "last_fault": 0,
        "last_fault_name": "none",
        "fault_context": None,
        "xy_motion_context": None,
        "active_command": 0,
        "boot_count": 2,
        "fault_count": 0,
        "watchdog_reset_count": 0,
        "watchdog_sticky_count": 2,
    }


def test_status_delivery_diagnostics_are_bounded(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    for delay_ms in (1, 2, 3, 4, 5, 6, 7, 8):
        machine.update_status(
            {
                "Current_command": 1,
                "Last_completed": 1,
                "__host_rx_monotonic_ns": time.monotonic_ns() - (delay_ms * 1_000_000),
            }
        )

    diagnostics = machine.get_status_delivery_diagnostics()

    assert diagnostics["received_count"] == 8
    assert diagnostics["retained_count"] == 8
    assert diagnostics["history_capacity"] == 512
    assert diagnostics["rx_to_main_thread_ms"]["count"] == 8
    assert diagnostics["first_quartile_rx_to_main_thread_ms"]["count"] == 2
    assert diagnostics["last_quartile_rx_to_main_thread_ms"]["count"] == 2
    assert (
        diagnostics["last_quartile_rx_to_main_thread_ms"]["median_ms"]
        > diagnostics["first_quartile_rx_to_main_thread_ms"]["median_ms"]
    )


def test_fault_snapshot_copies_existing_bounded_mcu_log_history(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    history = deque(maxlen=2)
    history.extend(
        [
            {"ts": 1.0, "text": "older", "level": "INFO"},
            {"ts": 2.0, "text": "[XY] motion failure", "level": "ERROR"},
        ]
    )
    machine.log_reader = SimpleNamespace(
        message_history=history,
        get_recent_messages=lambda: list(history),
    )

    snapshot = machine._build_black_box_snapshot("mcu_unresponsive")

    assert snapshot["schema_version"] == "host_black_box_v3"
    assert snapshot["mcu_log_history"]["source"] == "log_reader"
    assert snapshot["mcu_log_history"]["entry_limit"] == 2
    assert snapshot["mcu_log_history"]["retained_count"] == 2
    assert snapshot["mcu_log_history"]["possibly_truncated"] is True
    assert snapshot["mcu_log_history"]["entries"][-1]["text"] == "[XY] motion failure"


def _with_actionable_host_context(report):
    enriched = dict(report)
    enriched["host_context"] = {
        "connection_phase": mfr.HOST_CONNECTION_PHASE_ESTABLISHED,
        "classification": mfr.HOST_RESET_CLASSIFICATION_ACTIONABLE,
    }
    return enriched


def test_orchestrator_stack_status_tlvs_decode_with_phase_name():
    payload = bytearray()
    payload.extend([mfr.TAG_ORCH_STACK_HWM, 2])
    payload.extend((0).to_bytes(2, "little"))
    payload.extend([mfr.TAG_ORCH_STACK_PHASE, 1, 4])
    payload.extend([mfr.TAG_ORCH_STACK_CMD, 4])
    payload.extend((182).to_bytes(4, "little"))

    decoded = mfr.parse_tlv_payload(bytes(payload))

    assert decoded["Orch_stack_hwm_words"] == 0
    assert decoded["Orch_stack_phase"] == 4
    assert decoded["Orch_stack_cmd"] == 182
    assert mfr.orch_stack_phase_name(decoded["Orch_stack_phase"]) == "abs_xy_wait_x"


def test_reset_report_writes_snapshot_before_recovery_clears_session_state(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    emitted = []
    machine.reset_report_received.connect(emitted.append)

    command = machine.command_queue.add_command("LED_ON", 1, 2, 3)
    host_rx_ns = time.monotonic_ns()
    machine.update_status(
        {
            "__host_rx_monotonic_ns": host_rx_ns,
            "Current_command": command.command_number,
            "Last_completed": 0,
            "Last_accepted": command.command_number,
            "Last_retired": 0,
            "cmd_depth": 1,
            "Pressure_P": 2162,
            "Pressure_R": 1900,
            "Tar_print": 2162,
            "Tar_refuel": 1900,
            "X": 100,
            "Y": 200,
            "Z": 300,
            "Tar_X": 110,
            "Tar_Y": 210,
            "Tar_Z": 310,
            "Print_width": 1300,
            "Refuel_width": 3000,
            "Disp_freq": 10,
            "print_active": 1,
            "refuel_active": 1,
            "drop_total": 5,
            "drop_remain": 2,
            "Orch_stack_hwm_words": 0,
            "Orch_stack_phase": 4,
            "Orch_stack_cmd": command.command_number,
        }
    )

    ack_key = machine._ack_key(mfr.HELLO_ACK, 42)
    machine._pending_acks[ack_key] = {"timer": _DummyTimer(), "ok": lambda _ack: None, "to": lambda: None}
    machine._on_any_ack(
        {
            "ack_cmd": mfr.HELLO_ACK,
            "seq8": 1,
            "seq32": 42,
            "ack_result": None,
            "expected_seq32": None,
            "capabilities": mfr.REQUIRED_TRANSPORT_CAPS,
        }
    )

    machine._flash_state = {
        "flash_session_armed": False,
        "flash_fault_latched": True,
        "flash_fault_reason": "flash_ack_timeout",
    }

    report = {"summary": "Board restarted after watchdog reset.", "reset_cause_name": "iwdg"}
    machine._pre_reset_mcu_log_history = {
        "source": "log_reader",
        "capture_reason": "reset_board_teardown",
        "captured_at_monotonic_ns": 123,
        "entry_limit": 2000,
        "retained_count": 1,
        "possibly_truncated": False,
        "entries": [{"ts": 1.0, "text": "[XY] x_limit", "level": None}],
    }

    machine._on_reset_report(report)

    expected_report = _with_actionable_host_context(report)
    snapshot = _read_single_snapshot(machine, tmp_path)
    snapshot_history = machine.black_box_recorder.recent_snapshots()
    assert len(snapshot_history) == 1
    assert snapshot_history[0]["reason"] == "reset_report"
    assert snapshot_history[0]["session_id"] == machine.black_box_recorder.session_id
    assert snapshot["schema_version"] == "host_black_box_v3"
    assert snapshot["reason"] == "reset_report"
    assert snapshot["last_reset_report"] == expected_report
    assert snapshot["flash_state"] == {
        "flash_session_armed": False,
        "flash_fault_latched": True,
        "flash_fault_reason": "flash_ack_timeout",
    }
    assert snapshot["transport"]["port"] == "COM9"
    assert snapshot["transport"]["serial_open"] is True
    assert snapshot["transport"]["command_queue_depth"] == 1
    assert snapshot["commands"]["queued"][0]["command_type"] == "LED_ON"
    assert snapshot["commands"]["queued"][0]["param1"] == 1
    assert snapshot["status_history"][-1]["Current_command"] == command.command_number
    assert snapshot["status_history"][-1]["Pressure_P"] == 2162
    assert snapshot["status_history"][-1]["Pressure_R"] == 1900
    assert snapshot["status_history"][-1]["Tar_print"] == 2162
    assert snapshot["status_history"][-1]["X"] == 100
    assert snapshot["status_history"][-1]["Tar_X"] == 110
    assert snapshot["status_history"][-1]["Print_width"] == 1300
    assert snapshot["status_history"][-1]["print_active"] == 1
    assert snapshot["status_history"][-1]["drop_remain"] == 2
    assert snapshot["status_history"][-1]["Orch_stack_hwm_words"] == 0
    assert snapshot["status_history"][-1]["Orch_stack_phase"] == 4
    assert snapshot["status_history"][-1]["Orch_stack_phase_name"] == "abs_xy_wait_x"
    assert snapshot["status_history"][-1]["Orch_stack_cmd"] == command.command_number
    assert snapshot["status_history"][-1]["Orch_phase"] == 4
    assert snapshot["status_history"][-1]["Orch_phase_name"] == "abs_xy_wait_x"
    assert snapshot["status_history"][-1]["Orch_cmd"] == command.command_number
    assert any(event["event"] == "queued" and event["request_id"] is None for event in snapshot["command_events"])
    assert any(event["kind"] == "ack" and event["payload"]["matched_pending"] for event in snapshot["black_box_events"])
    assert any(event["kind"] == "reset_report" for event in snapshot["black_box_events"])
    assert snapshot["mcu_log_history"]["source"] == "unavailable"
    assert snapshot["retained_mcu_log_history"]["source"] == "pre_reset_log_reader"
    assert snapshot["retained_mcu_log_history"]["entries"][0]["text"] == "[XY] x_limit"
    assert snapshot["retained_mcu_log_history"]["stale"]
    assert emitted == [expected_report]
    assert len(machine.command_queue.queue) == 0


def test_benign_startup_reset_keeps_recovery_but_skips_standalone_snapshot(
    qapp,
    test_profile,
    tmp_path,
):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine._hello_connection_phase = mfr.HOST_CONNECTION_PHASE_INITIAL
    emitted = []
    recovery = []
    machine.reset_report_received.connect(emitted.append)
    machine._begin_recovery_handshake = lambda: recovery.append("hello")
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    report = _benign_startup_report()

    machine._on_reset_report(report)

    assert list(tmp_path.glob("*.json")) == []
    assert recovery == ["hello"]
    assert list(machine.command_queue.queue) == []
    assert emitted[0]["host_context"] == {
        "connection_phase": mfr.HOST_CONNECTION_PHASE_INITIAL,
        "classification": mfr.HOST_RESET_CLASSIFICATION_BENIGN_STARTUP,
    }
    assert any(
        event["kind"] == "benign_startup_reset"
        for event in machine.black_box_recorder.recent_events()
    )
    assert not any(
        event["kind"] == "black_box_log_written"
        for event in machine.black_box_recorder.recent_events()
    )


def test_abnormal_serial_reader_stop_writes_snapshot(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)

    machine._on_serial_reader_stopped(
        {
            "reason": "exception",
            "requested_stop": False,
            "exception_type": "OSError",
            "message": "device disconnected",
        }
    )

    snapshot = _read_single_snapshot(machine, tmp_path)
    assert snapshot["reason"] == "serial_reader_stopped"
    assert snapshot["trigger"]["reason"] == "exception"
    assert any(event["kind"] == "serial_reader_stopped" for event in snapshot["black_box_events"])


def test_queue_gap_repair_failure_snapshot_preserves_incident_evidence(
    qapp,
    test_profile,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(mfr.QtCore.QTimer, "singleShot", lambda *_args, **_kwargs: None)
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine._transport_ready = False
    machine._write_frame = Mock()
    machine.command_queue.command_number = 2856
    commands = {seq32: machine.wait_ms(10) for seq32 in range(2857, 2861)}
    machine._transport_ready = True
    machine._tx_paused = False
    machine.pump_send_queue()

    machine.update_status(
        {
            "Current_command": 2859,
            "Last_completed": 2858,
            "Last_accepted": 2859,
            "Last_retired": 2858,
            "cmd_depth": 1,
        }
    )
    _deliver_queue_ack(machine, 2859, "accepted")
    _deliver_queue_ack(machine, 2860, "gap", expected_seq32=2859)
    for attempt in range(3):
        _deliver_queue_ack(machine, 2859, "busy")
        if attempt < 2:
            machine.pump_send_queue()

    snapshot = _read_single_snapshot(machine, tmp_path)
    assert snapshot["reason"] == "transport_fault"
    assert snapshot["trigger"]["message"] == (
        "Unable to recover queue gap: command 2859 failed after 3 repair attempts."
    )
    assert snapshot["trigger"]["fault_code"] == "busy_retry_exhausted"
    assert snapshot["trigger"]["queue_gap_repair"]["cursor_seq32"] == 2859

    queued = {item["command_number"]: item for item in snapshot["commands"]["queued"]}
    assert queued[2859]["command_type"] == "WAIT"
    assert queued[2859]["status"] == "Sent"
    assert queued[2859]["send_attempts"] == 4
    assert queued[2860]["status"] == "Added"
    assert queued[2860]["send_attempts"] == 1
    assert commands[2859].command_number == 2859

    repair = snapshot["transport"]["queue_gap_repair"]
    assert repair["origin_seq32"] == 2860
    assert repair["cursor_seq32"] == 2859
    assert repair["repair_seq32s"] == [2859, 2860]
    assert repair["attempts_by_seq32"] == {"2859": 3, "2860": 0}

    latest_status = snapshot["transport"]["latest_status"]
    assert latest_status["Current_command"] == 2859
    assert latest_status["Last_completed"] == 2858
    assert latest_status["Last_accepted"] == 2859
    assert latest_status["Last_retired"] == 2858

    gap_acks = [
        event["payload"]
        for event in snapshot["black_box_events"]
        if event["kind"] == "ack" and event["payload"].get("ack_result") == "gap"
    ]
    assert len(gap_acks) == 1
    assert gap_acks[0]["seq32"] == 2860
    assert gap_acks[0]["expected_seq32"] == 2859
    assert gap_acks[0]["matched_pending"] is True
    assert any(
        event["kind"] == "queue_gap_repair_started"
        for event in snapshot["black_box_events"]
    )
    assert any(
        event["kind"] == "queue_gap_repair_failed"
        and event["payload"]["reason"] == "busy_retry_exhausted"
        for event in snapshot["black_box_events"]
    )


def test_unclean_serial_loss_after_established_session_emits_and_clears_state(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    connected_states = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine.machine_connected_signal.connect(connected_states.append)
    command = machine.command_queue.add_command("LED_ON", 1, 2, 3)
    ack_timer = _DummyTimer()
    machine._pending_acks[(123, 456, -1)] = {"timer": ack_timer, "ok": None, "to": None}
    machine._transport_ready = True
    machine._tx_paused = False

    machine._on_serial_reader_stopped({"reason": "serial_closed", "requested_stop": False})

    assert connected_states == [False]
    assert len(lost_reports) == 1
    report = lost_reports[0]
    assert report["reason"] == "serial_closed"
    assert report["port"] == "COM9"
    assert report["black_box_log_path"]
    assert report["black_box_log_error"] is None
    assert machine.ser is None
    assert machine.port is None
    assert machine.reader is None
    assert machine._transport_ready is False
    assert machine._tx_paused is True
    assert len(machine.command_queue.queue) == 0
    assert machine._pending_acks == {}
    assert ack_timer.stop_calls == 1
    assert ack_timer.delete_calls == 1

    snapshot = _read_single_snapshot(machine, tmp_path)
    assert snapshot["transport"]["command_queue_depth"] == 1
    assert snapshot["commands"]["queued"][0]["command_number"] == command.command_number


def test_serial_closed_before_hello_snapshots_without_connection_loss(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    connected_states = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine.machine_connected_signal.connect(connected_states.append)
    machine._transport_ready = False

    machine._on_serial_reader_stopped({"reason": "serial_closed", "requested_stop": False})

    snapshot = _read_single_snapshot(machine, tmp_path)
    assert snapshot["reason"] == "serial_reader_stopped"
    assert lost_reports == []
    assert connected_states == []


def test_requested_serial_reader_stop_is_recorded_without_snapshot(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)

    machine._on_serial_reader_stopped({"reason": "requested_stop", "requested_stop": True})

    assert list(tmp_path.glob("*.json")) == []
    assert lost_reports == []
    assert machine.black_box_recorder.recent_events()[-1]["kind"] == "serial_reader_stopped"


def test_expected_serial_close_is_recorded_without_loss_popup(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)

    machine.disconnect_handler()
    machine._on_serial_reader_stopped({"reason": "serial_closed", "requested_stop": False})

    assert list(tmp_path.glob("*.json")) == []
    assert lost_reports == []
    assert any(
        event["kind"] == "serial_reader_stop_expected"
        for event in machine.black_box_recorder.recent_events()
    )


def test_black_box_log_write_failure_does_not_block_reset_recovery(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    emitted = []
    machine.reset_report_received.connect(emitted.append)
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.black_box_recorder.write_snapshot = lambda _snapshot: {"path": None, "error": "disk unavailable"}
    machine._pre_reset_mcu_log_history = {
        "source": "log_reader",
        "capture_reason": "reset_board_teardown",
        "captured_at_monotonic_ns": 123,
        "entry_limit": 2000,
        "retained_count": 1,
        "possibly_truncated": False,
        "entries": [{"ts": 1.0, "text": "retained", "level": None}],
    }

    report = {"summary": "Board restarted after power/brownout reset.", "reset_cause_name": "power"}

    machine._on_reset_report(report)

    assert emitted == [_with_actionable_host_context(report)]
    assert machine._last_black_box_log_result == {"path": None, "error": "disk unavailable"}
    assert len(machine.command_queue.queue) == 0
    assert any(event["kind"] == "black_box_log_write_failed" for event in machine.black_box_recorder.recent_events())
    assert machine._pre_reset_mcu_log_history is not None


def test_unclean_serial_loss_with_log_write_failure_still_emits_and_clears(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine._transport_ready = True
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.black_box_recorder.write_snapshot = lambda _snapshot: {"path": None, "error": "disk unavailable"}

    machine._on_serial_reader_stopped(
        {
            "reason": "exception",
            "requested_stop": False,
            "exception_type": "OSError",
            "message": "device disconnected",
        }
    )

    assert len(lost_reports) == 1
    assert lost_reports[0]["black_box_log_path"] is None
    assert lost_reports[0]["black_box_log_error"] == "disk unavailable"
    assert "OSError" in lost_reports[0]["summary"]
    assert len(machine.command_queue.queue) == 0


def test_mcu_unresponsive_after_established_session_emits_and_preserves_serial(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    connected_states = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine.machine_connected_signal.connect(connected_states.append)
    command = machine.command_queue.add_command("LED_ON", 1, 2, 3)
    ack_timer = _DummyTimer()
    machine._pending_acks[(mfr.CMD_QUEUE_ACK, command.command_number, -1)] = {
        "timer": ack_timer,
        "ok": None,
        "to": None,
    }
    now_ns = time.monotonic_ns()
    machine._transport_ready = True
    machine._tx_paused = False
    machine._last_mcu_rx_monotonic_ns = now_ns - 3_000_000_000
    machine._last_mcu_rx_kind = "status"

    machine._check_mcu_response_health(now_ns=now_ns)

    assert connected_states == [False]
    assert len(lost_reports) == 1
    report = lost_reports[0]
    assert report["reason"] == "mcu_unresponsive"
    assert report["trigger_reason"] == "no_mcu_frames"
    assert report["black_box_reason"] == "mcu_unresponsive"
    assert report["black_box_log_path"]
    assert "no valid frames received" in report["summary"]
    assert machine.ser is not None
    assert machine.ser.is_open is True
    assert machine.port == "COM9"
    assert machine.reader is None
    assert machine._transport_ready is False
    assert machine._tx_paused is True
    assert len(machine.command_queue.queue) == 0
    assert machine._pending_acks == {}
    assert ack_timer.stop_calls == 1
    assert ack_timer.delete_calls == 1

    snapshot = _read_single_snapshot(machine, tmp_path)
    assert snapshot["reason"] == "mcu_unresponsive"
    assert snapshot["transport"]["serial_open"] is True
    assert snapshot["transport"]["command_queue_depth"] == 1
    assert snapshot["commands"]["queued"][0]["command_number"] == command.command_number
    assert any(event["kind"] == "mcu_unresponsive" for event in snapshot["black_box_events"])


def test_recent_status_prevents_mcu_unresponsive_detection(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)
    old_ns = time.monotonic_ns() - 3_000_000_000
    machine._transport_ready = True
    machine._last_mcu_rx_monotonic_ns = old_ns
    machine._last_mcu_rx_kind = "status"

    machine.update_status({"Current_command": 0, "Last_completed": 0, "cmd_depth": 0})
    now_ns = machine._last_mcu_rx_monotonic_ns + 1_000_000_000
    machine._check_mcu_response_health(now_ns=now_ns)

    assert lost_reports == []
    assert list(tmp_path.glob("*.json")) == []
    assert machine._transport_ready is True


def test_reset_report_after_mcu_unresponsive_still_writes_reset_snapshot(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    reset_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine.reset_report_received.connect(reset_reports.append)
    now_ns = time.monotonic_ns()
    machine._transport_ready = True
    machine._last_mcu_rx_monotonic_ns = now_ns - 3_000_000_000

    machine._check_mcu_response_health(now_ns=now_ns)
    report = {"summary": "Board restarted after external reset pin event.", "reset_cause_name": "pin_reset"}
    machine._on_reset_report(report)

    assert machine.black_box_recorder.writer.wait()
    snapshots = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(tmp_path.glob("*.json"))
    ]
    assert [item["reason"] for item in snapshots] == ["mcu_unresponsive", "reset_report"]
    assert lost_reports[0]["reason"] == "mcu_unresponsive"
    assert reset_reports == [_with_actionable_host_context(report)]


def test_mcu_unresponsive_write_failure_still_emits_and_clears(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost_reports = []
    machine.serial_connection_lost.connect(lost_reports.append)
    machine._transport_ready = True
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.black_box_recorder.write_snapshot = lambda _snapshot: {"path": None, "error": "disk unavailable"}
    now_ns = time.monotonic_ns()
    machine._last_mcu_rx_monotonic_ns = now_ns - 3_000_000_000

    machine._check_mcu_response_health(now_ns=now_ns)

    assert len(lost_reports) == 1
    assert lost_reports[0]["black_box_log_path"] is None
    assert lost_reports[0]["black_box_log_error"] == "disk unavailable"
    assert len(machine.command_queue.queue) == 0
    assert any(event["kind"] == "black_box_log_write_failed" for event in machine.black_box_recorder.recent_events())
