"""No hardware: exercise the real parser, Qt delivery and production watchdog."""
import threading
import struct
import time
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt

import Machine_FreeRTOS as mfr
from tests.fakes.fake_serial import FakeSerialMain
from test_host_black_box_log import _make_machine, _read_single_snapshot
from test_serial_reader import _frame, _reset_report_payload, _tlv


@pytest.mark.parametrize("fault", ["reset", "status"])
def test_ack_cannot_dispatch_before_later_received_fault(qapp, test_profile, tmp_path, fault):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = LiveSerial()
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.ackReceived.connect(machine._on_any_ack, Qt.QueuedConnection)
    reader.resetReportReceived.connect(machine._on_reset_report, Qt.QueuedConnection)
    reader.status_received.connect(machine.update_status, Qt.QueuedConnection)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("ABSOLUTE_XY", 0, 0, 0)
    machine.send_command_to_board = Mock(return_value=False)
    seen = []
    def ack_callback():
        machine.pump_send_queue()
        seen.append(reader.receive_snapshot())
    machine._start_ack_wait(mfr.CLEAR_ACK, 7, 10000, on_ok=ack_callback, on_timeout=lambda: None)
    # Queue both callbacks before Qt is allowed to deliver either one.
    ack = mfr.SerialReader._parse_ack(bytes([mfr.CLEAR_ACK, 7, mfr.ACK_TLV_SEQ32, 4]) + struct.pack("<I", 7))
    reader.stamp_frame(ack, "ack")
    reader.ackReceived.emit(ack)
    if fault == "reset":
        report = reader._parse_reset_report(_reset_report_payload(0))
        reader.stamp_frame(report, "reset_report")
        reader.resetReportReceived.emit(report)
    else:
        status = {"Transport_paused": True, "cmd_depth": 0, "Current_command": 1,
                  "Last_accepted": 1, "Last_retired": 1, "Last_completed": 0}
        reader.stamp_frame(status, "status")
        reader.status_received.emit(status)
    machine._check_mcu_response_health()
    assert not machine._mcu_unresponsive_reported
    qapp.processEvents()
    assert seen and seen[0]["processed_count"] == 0
    assert reader.receive_snapshot()["processed_count"] == 2
    machine.send_command_to_board.assert_not_called()
    assert machine._tx_paused or not machine._transport_ready


def test_replaced_connection_ignores_queued_status_ack_reset_and_stop(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    old = machine.reader = mfr.SerialReader(machine.ser)
    old.status_received.connect(machine.update_status, Qt.QueuedConnection)
    old.ackReceived.connect(machine._on_any_ack, Qt.QueuedConnection)
    old.resetReportReceived.connect(machine._on_reset_report, Qt.QueuedConnection)
    old.readerStopped.connect(machine._on_serial_reader_stopped, Qt.QueuedConnection)
    callback = Mock()
    machine._start_ack_wait(mfr.CLEAR_ACK, 7, 10000, on_ok=callback, on_timeout=lambda: None)
    status = {"old_connection": True}
    ack = old._parse_ack(bytes([mfr.CLEAR_ACK, 7, mfr.ACK_TLV_SEQ32, 4]) + struct.pack("<I", 7))
    report = old._parse_reset_report(_reset_report_payload(0))
    for frame, kind, signal in [(status, "status", old.status_received),
                                (ack, "ack", old.ackReceived), (report, "reset_report", old.resetReportReceived)]:
        old.stamp_frame(frame, kind)
        signal.emit(frame)
    old.readerStopped.emit(old._reader_stop_info("read_error"))
    # Same serial object deliberately reused: generation, not port identity,
    # must keep old callbacks out of the new session.
    fresh = machine.reader = mfr.SerialReader(machine.ser)
    fresh.status_received.connect(machine.update_status, Qt.QueuedConnection)
    resets, lost, statuses = [], [], []
    machine.reset_report_received.connect(resets.append)
    machine.serial_connection_lost.connect(lost.append)
    machine.status_updated.connect(statuses.append)
    machine._transport_ready = True
    machine._tx_paused = False
    current = {"new_connection": True}
    fresh.stamp_frame(current, "status")
    fresh.status_received.emit(current)
    qapp.processEvents()
    assert not resets and not lost
    assert statuses == [current]
    callback.assert_not_called()
    assert fresh.receive_snapshot()["processed_count"] == 1
    assert old.receive_snapshot()["processed_count"] == 0
    machine._cancel_pending_acks()


def test_reentrant_callback_cannot_advance_past_unfinished_frame(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    first, second = {}, {}
    reader.stamp_frame(first, "status")
    reader.stamp_frame(second, "status")
    reader.complete_frame(2)
    assert reader.receive_snapshot()["processed_count"] == 0
    reader.complete_frame(1)
    assert reader.receive_snapshot()["processed_count"] == 2


def test_failed_callback_keeps_dispatch_blocked_after_later_status(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.send_command_to_board = Mock(return_value=False)
    def failed():
        raise ValueError("injected handler failure")
    machine._start_ack_wait(mfr.CLEAR_ACK, 7, 10000, on_ok=failed, on_timeout=lambda: None)
    ack = {"ack_cmd": mfr.CLEAR_ACK, "seq32": 7, "seq8": 7}
    reader.stamp_frame(ack, "ack")
    with pytest.raises(ValueError, match="injected handler"):
        machine._on_any_ack(ack)
    status = {}
    reader.stamp_frame(status, "status")
    machine.update_status(status)
    machine.pump_send_queue()
    assert reader.receive_snapshot()["delivery_failed"]
    assert reader.receive_snapshot()["processed_count"] == 0
    assert not reader._completed_frames
    machine.send_command_to_board.assert_not_called()


class LiveSerial(FakeSerialMain):
    """Keep an idle port open until the owner stops it, as pyserial does."""
    def read(self, n):
        with self._lock:
            data = bytes(self._buf[:n])
            del self._buf[:n]
        if not data:
            time.sleep(0.001)
        return data


def _connect_queued_reader(machine):
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.ackReceived.connect(machine._on_any_ack, Qt.QueuedConnection)
    reader.status_received.connect(machine.update_status, Qt.QueuedConnection)
    reader.resetReportReceived.connect(machine._on_reset_report, Qt.QueuedConnection)
    return reader


def _queue_reader_ack(reader, code, seq, **values):
    ack = reader._parse_ack(bytes([code, seq & 0xff, mfr.ACK_TLV_SEQ32, 4])
                            + struct.pack("<I", seq))
    ack.update(values)
    reader.stamp_frame(ack, "ack")
    reader.ackReceived.emit(ack)


def _queue_reader_status(reader, fields=None):
    status = dict(fields) if fields is not None else {
        "Transport_paused": False, "Pause_watermark_reached": False, "cmd_depth": 0,
        "Current_command": 0, "Last_completed": 0, "Last_accepted": 0, "Last_retired": 0,
    }
    reader.stamp_frame(status, "status")
    reader.status_received.emit(status)


@pytest.fixture
def after_hello(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = None
    machine._serial_factory = lambda *args, **kwargs: LiveSerial()
    machine.begin_reader_thread = lambda: _connect_queued_reader(machine)
    machine.connect_board("COM9")
    try:
        hello = next(key for key in machine._pending_acks if key[0] == mfr.HELLO_ACK)
        _queue_reader_ack(machine.reader, mfr.HELLO_ACK, hello[1], capabilities=mfr.REQUIRED_TRANSPORT_CAPS)
        qapp.processEvents()
        assert machine._transport_ready and machine._tx_paused
        yield machine
    finally:
        machine.disconnect_handler()


def _post_hello_chunks(paused):
    # These fields are shared by both MCU chunks. Only chunk 0 contains queue depth.
    counters = (mfr.TAG_CURR_CMD, mfr.TAG_LAST_CMD, mfr.TAG_LAST_ACCEPTED_CMD, mfr.TAG_LAST_RETIRED_CMD)
    common = b"".join(_tlv(tag, bytes(4)) for tag in counters)
    common += _tlv(mfr.TAG_TRANSPORT_PAUSED, bytes([paused])) + _tlv(mfr.TAG_PAUSE_WATERMARK_REACHED, bytes(1))
    return (mfr.parse_tlv_payload(common + _tlv(mfr.TAG_CMD_DEPTH, bytes(4))),
            mfr.parse_tlv_payload(common + _tlv(mfr.TAG_X_POS, bytes(4))))


@pytest.mark.parametrize("position_first", [False, True], ids=["depth-first", "position-first"])
@pytest.mark.parametrize("latched", [False, True], ids=["healthy", "retained-fault"])
def test_reconnect_frame_order(qapp, after_hello, position_first, latched):
    machine = after_hello
    reports = []
    machine.xy_motion_faulted.connect(reports.append)
    command = machine.wait_ms(10)
    full, position = _post_hello_chunks(latched)
    frames = (position, full) if position_first else (full, position)
    for i, status in enumerate(frames):
        _queue_reader_status(machine.reader, status)
        qapp.processEvents()
        if i == 0 and position_first:
            assert [frame[2] for frame in machine.ser.writes] == [mfr.HELLO]
            assert reports == []

    if latched:
        assert [r["source"] for r in reports] == ["post_hello_latched_status"]
        assert machine.get_xy_motion_recovery_state() == "clear_required"
        assert command.status == "Canceled"
        _queue_reader_status(machine.reader, full)
        _queue_reader_status(machine.reader)  # An unsolicited healthy status cannot complete recovery.
        qapp.processEvents()
        assert len(reports) == 1
        assert machine.get_xy_motion_recovery_state() == "clear_required"
        assert machine.wait_ms(10) is False
        assert [frame[2] for frame in machine.ser.writes] == [mfr.HELLO]
    else:
        assert reports == []
        assert machine.get_xy_motion_recovery_state() == "idle"
        assert [frame[2] for frame in machine.ser.writes] == [mfr.HELLO, mfr.CMD_MAP["WAIT"]]


def test_inconclusive_reconnect_frames_keep_dispatch_held(qapp, after_hello):
    machine = after_hello
    reports = []
    machine.xy_motion_faulted.connect(reports.append)
    machine.wait_ms(10)
    full, position = _post_hello_chunks(True)
    for status in (position, {k: v for k, v in full.items() if k != "Last_accepted"},
                   {k: v for k, v in full.items() if k != "Pause_watermark_reached"},
                   dict(full, Transport_paused=2), dict(full, Pause_watermark_reached=1),
                   dict(full, Transport_paused=0, Pause_watermark_reached=1)):
        _queue_reader_status(machine.reader, status)
        qapp.processEvents()
        assert reports == []
        assert [f[2] for f in machine.ser.writes] == [mfr.HELLO]
    machine.confirm_gripper_ready()  # A different UI action can release its own transmit pause.
    assert [f[2] for f in machine.ser.writes] == [mfr.HELLO]
    _queue_reader_status(machine.reader, full)
    qapp.processEvents()
    assert len(reports) == 1
    assert [f[2] for f in machine.ser.writes] == [mfr.HELLO]


@pytest.mark.parametrize("timeout", [False, True], ids=["confirmed", "timeout"])
def test_clear_in_progress_when_retained_fault_arrives(qapp, after_hello, timeout):
    machine = after_hello
    reports, results = [], []
    machine.xy_motion_faulted.connect(reports.append)
    machine.clear_command_queue(handler=results.append)
    full, position = _post_hello_chunks(True)
    _queue_reader_status(machine.reader, position)
    _queue_reader_ack(machine.reader, mfr.CLEAR_ACK, machine._pending_clear_request["seq32"])
    _queue_reader_status(machine.reader, full)
    qapp.processEvents()
    assert len(reports) == 1
    assert machine.get_xy_motion_recovery_state() == "clear_pending"
    assert results == []

    if timeout:
        machine._wait_for_clear_status_deadline = time.time() - 1
    _queue_reader_status(machine.reader, dict(position if timeout else full, Transport_paused=0))
    qapp.processEvents()
    assert [r["status_confirmed"] for r in results] == [not timeout]
    assert machine.get_xy_motion_recovery_state() == ("clear_required" if timeout else "home_required")
    assert machine.wait_ms(10) is False
    assert [frame[2] for frame in machine.ser.writes] == [mfr.HELLO, mfr.CLEAR_QUEUE]


@pytest.mark.parametrize("timeout", [False, True], ids=["confirmed", "timeout"])
def test_clear_result_before_reconnect_status_preserves_normal_dispatch(qapp, after_hello, timeout):
    machine = after_hello
    results = []
    machine.clear_command_queue(handler=results.append)
    _queue_reader_ack(machine.reader, mfr.CLEAR_ACK, machine._pending_clear_request["seq32"])
    qapp.processEvents()
    full, position = _post_hello_chunks(False)
    if timeout:
        machine._wait_for_clear_status_deadline = time.time() - 1
        _queue_reader_status(machine.reader, position)
    else:
        # Enough evidence for LAB-19 CLEAR, but missing a reconnect counter.
        _queue_reader_status(machine.reader, {k: v for k, v in full.items() if k != "Last_accepted"})
    qapp.processEvents()
    assert len(results) == 1
    assert results[0]["status_timed_out"] is timeout
    assert results[0]["status_confirmed"] == (not timeout)
    machine.wait_ms(10)
    assert [f[2] for f in machine.ser.writes] == [mfr.HELLO, mfr.CLEAR_QUEUE]
    _queue_reader_status(machine.reader, full)
    qapp.processEvents()
    assert machine.execution_timer.isActive()
    assert [f[2] for f in machine.ser.writes] == [mfr.HELLO, mfr.CLEAR_QUEUE, mfr.CMD_MAP["WAIT"]]


def test_bye_ack_cannot_send_pending_motion(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    serial = machine.ser = LiveSerial()
    reader = _connect_queued_reader(machine)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("ABSOLUTE_XY", 10, 20, 0)
    try:
        machine.disconnect_board()
        _queue_reader_ack(reader, mfr.BYE_ACK, machine._goodbye_seq32)
        qapp.processEvents()
        assert [frame[2] for frame in serial.writes] == [mfr.GOODBYE]
    finally:
        machine.disconnect_handler()


def test_serial_loss_during_goodbye_allows_explicit_reconnect(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = LiveSerial()
    reader = _connect_queued_reader(machine)
    machine._transport_ready = True
    machine.command_queue.add_command("ABSOLUTE_XY", 10, 20, 0)
    machine.disconnect_board()
    machine._on_serial_reader_stopped(reader._reader_stop_info("exception", OSError("lost port")))
    assert machine.ser is None and not machine._transport_ready
    assert not machine._pending_acks and not machine.command_queue.queue
    fresh_serial = LiveSerial()
    machine._serial_factory = lambda *args, **kwargs: fresh_serial
    machine.begin_reader_thread = lambda: _connect_queued_reader(machine)
    machine.connect_board("COM9")
    assert machine.ser is fresh_serial
    assert [frame[2] for frame in fresh_serial.writes] == [mfr.HELLO]
    assert not machine._transport_ready
    machine.disconnect_handler()


@pytest.mark.parametrize("ack_timeout", [False, True])
@pytest.mark.parametrize("done_timeout", [False, True])
def test_disconnect_blocks_delayed_frames_until_fresh_handshake(
        qapp, test_profile, tmp_path, ack_timeout, done_timeout):
    machine = _make_machine(qapp, test_profile, tmp_path)
    # Exercise the production recovery entry point as well as the ACK wrapper.
    del machine._begin_recovery_handshake
    old_serial = machine.ser = LiveSerial()
    old = _connect_queued_reader(machine)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.begin_execution_timer()
    machine.command_queue.add_command("ABSOLUTE_XY", 10, 20, 0)
    cleared = Mock()
    machine._waiting_for_post_clear_status = True
    machine._pending_clear_request = {"handler": cleared}
    machine._awaiting_first_status_after_hello = True
    machine._start_ack_wait(mfr.HELLO_ACK, 9, 10000,
                            on_ok=machine._on_hello_ack, on_timeout=machine._hello_timeout)
    hello_key = machine._ack_key(mfr.HELLO_ACK, 9, None)

    # These frames have arrived, but their Qt callbacks run after Disconnect.
    _queue_reader_ack(old, mfr.HELLO_ACK, 9, capabilities=mfr.REQUIRED_TRANSPORT_CAPS)
    _queue_reader_status(old)
    machine.disconnect_board()
    seq = machine._goodbye_seq32
    assert not machine.execution_timer.isActive()
    assert not machine._transport_ready
    assert [frame[2] for frame in old_serial.writes] == [mfr.GOODBYE]
    machine._ack_timeout_by_key(hello_key)  # Already queued timer callback.
    assert machine.connect_board("COM9") is False
    machine.disconnect_board()  # Repeated Disconnect must not replace the wait.
    qapp.processEvents()
    cleared.assert_not_called()
    assert not machine._transport_ready and machine._tx_paused
    assert not machine.execution_timer.isActive()

    if ack_timeout:
        machine._ack_timeout_by_key(machine._ack_key(mfr.BYE_ACK, seq, None))
    else:
        _queue_reader_ack(old, mfr.BYE_ACK, seq)
        qapp.processEvents()
    assert machine._ack_key(mfr.BYE_DONE, seq, None) in machine._pending_acks
    # Once the watermark catches up to BYE_ACK, the old wrapper would send XY.
    assert [frame[2] for frame in old_serial.writes] == [mfr.GOODBYE]
    _queue_reader_status(old)
    _queue_reader_ack(old, mfr.BYE_ACK, seq)
    report = old._parse_reset_report(_reset_report_payload(0))
    old.stamp_frame(report, "reset_report")
    old.resetReportReceived.emit(report)
    qapp.processEvents()
    machine.pump_send_queue()
    assert machine.resume_commands() is False
    assert [frame[2] for frame in old_serial.writes] == [mfr.GOODBYE]
    assert machine._ack_key(mfr.BYE_DONE, seq, None) in machine._pending_acks

    if done_timeout:
        machine._ack_timeout_by_key(machine._ack_key(mfr.BYE_DONE, seq, None))
    else:
        _queue_reader_ack(old, mfr.BYE_DONE, seq)
        qapp.processEvents()
    assert machine.ser is None and not old_serial.is_open
    assert not machine._transport_ready and not machine._pending_acks
    assert not machine.command_queue.queue

    # Queue old shutdown frames before replacement; deliver after reconnect.
    _queue_reader_ack(old, mfr.BYE_DONE, seq)
    _queue_reader_status(old)
    fresh_serial = LiveSerial()
    machine._serial_factory = lambda *args, **kwargs: fresh_serial
    machine.begin_reader_thread = lambda: _connect_queued_reader(machine)
    machine.connect_board("COM9")
    fresh = machine.reader
    machine.command_queue.add_command("ABSOLUTE_XY", 30, 40, 0)
    _queue_reader_status(fresh)  # Status alone cannot release the transport.
    qapp.processEvents()
    assert machine.ser is fresh_serial and not machine._transport_ready
    assert [frame[2] for frame in fresh_serial.writes] == [mfr.HELLO]
    hello_key = next(key for key in machine._pending_acks if key[0] == mfr.HELLO_ACK)
    _queue_reader_ack(fresh, mfr.HELLO_ACK, hello_key[1],
                      capabilities=mfr.REQUIRED_TRANSPORT_CAPS)
    qapp.processEvents()
    assert machine._transport_ready and machine._tx_paused
    assert [frame[2] for frame in fresh_serial.writes] == [mfr.HELLO]
    _queue_reader_status(fresh)
    qapp.processEvents()
    assert [frame[2] for frame in fresh_serial.writes] == [mfr.HELLO, mfr.CMD_MAP["ABSOLUTE_XY"]]
    machine.disconnect_handler()


def test_disconnect_blocks_dispatch_before_goodbye_write_and_on_write_failure(
        qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    serial = machine.ser = LiveSerial()
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("ABSOLUTE_XY", 10, 20, 0)
    writes = []
    def failed_write(frame):
        writes.append(frame[2])
        if frame[2] == mfr.GOODBYE:
            machine.pump_send_queue()
            assert not machine._transport_ready
            raise OSError("injected GOODBYE write failure")
    serial.write = failed_write
    with pytest.raises(OSError, match="injected GOODBYE write failure"):
        machine.disconnect_board()
    assert writes == [mfr.GOODBYE]
    assert machine.ser is None and not machine._transport_ready
    assert not machine._pending_acks and not machine.command_queue.queue


def test_reader_frames_prevent_false_loss_during_blocked_gui(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = LiveSerial(_frame(bytes([mfr.CMD_STATUS])))
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.status_received.connect(machine.update_status, Qt.QueuedConnection)
    received = threading.Event()
    reader.status_received.connect(lambda _: received.set(), Qt.DirectConnection)
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    machine._transport_ready = True
    machine._tx_paused = False
    machine._last_mcu_rx_monotonic_ns = time.monotonic_ns() - 3_000_000_000
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.send_command_to_board = Mock(return_value=False)
    try:
        reader.start()
        # Do not process Qt events: reception must be visible before delivery.
        assert received.wait(5)
        machine._check_mcu_response_health()
        assert not lost and machine._transport_ready
        assert not machine.status_history
        machine.pump_send_queue()
        machine.send_command_to_board.assert_not_called()
        state = machine._black_box_transport_state()
        assert state["response_observation"]["receive_source"] == "serial_reader"
        assert state["response_observation"]["main_thread_frame_age_ms"] >= 2500
        assert state["last_mcu_rx_age_ms"] < 2500
        assert any(e["kind"] == "mcu_frame_delivery_delayed"
                   for e in machine.black_box_recorder.recent_events())
        qapp.processEvents()
        machine.pump_send_queue()
        assert machine.send_command_to_board.called
        assert machine.status_history
    finally:
        reader.request_stop()
        assert reader.wait(5000)


@pytest.mark.parametrize("kind", ["status", "ack", "reset_report"])
def test_valid_frames_record_reception_before_delivery(qapp, fake_serial_main, kind):
    payload = {"status": bytes([mfr.CMD_STATUS]), "ack": bytes([mfr.HELLO_ACK, 1]),
               "reset_report": _reset_report_payload(0)}[kind]
    fake_serial_main.append_inbound(_frame(payload))
    reader = mfr.SerialReader(fake_serial_main)
    seen = []
    signal = {"status": reader.status_received, "ack": reader.ackReceived,
              "reset_report": reader.resetReportReceived}[kind]
    signal.connect(lambda data: seen.append((data, reader.receive_snapshot())))
    reader.run()
    assert len(seen) == 1
    data, snapshot = seen[0]
    assert snapshot["kind"] == kind and snapshot["frame_count"] == 1
    assert data["__host_rx_monotonic_ns"] == snapshot["monotonic_ns"]


def test_stale_queued_status_cannot_mask_real_silence(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = FakeSerialMain(_frame(bytes([mfr.CMD_STATUS])))
    reader = machine.reader = mfr.SerialReader(machine.ser)
    statuses = []
    reader.status_received.connect(statuses.append)
    now = time.monotonic_ns()
    with monkeypatch.context() as patch:
        patch.setattr(mfr.time, "monotonic_ns", lambda: now - 3_000_000_000)
        reader.run()
    machine.ser.is_open = True
    machine._transport_ready = True
    machine._tx_paused = False
    machine.send_command_to_board = Mock(return_value=False)
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.update_status(statuses[0])  # Delivered now, received three seconds ago.
    machine.pump_send_queue()
    machine.send_command_to_board.assert_not_called()
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    machine._check_mcu_response_health(now_ns=now)
    assert len(lost) == 1 and lost[0]["reason"] == "mcu_unresponsive"
    assert machine._tx_paused and not machine._transport_ready
    assert not machine.command_queue.queue
    assert machine.ser.is_open and not machine.ser.writes
    observation = _read_single_snapshot(machine, tmp_path)["trigger"]
    assert observation["last_frame_age_ms"] == 3000
    assert observation["main_thread_frame_age_ms"] < 2500


@pytest.mark.parametrize("inbound", [b"", b"garbage", _frame(bytes([mfr.CMD_STATUS]))[:-1] + b"\xff"])
def test_missing_or_corrupt_frames_do_not_extend_connection_grace(qapp, test_profile, tmp_path, inbound):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = FakeSerialMain(inbound)
    machine.reader = mfr.SerialReader(machine.ser)
    machine.reader.run()
    assert machine.reader.receive_snapshot()["frame_count"] == 0
    machine.ser.is_open = True
    machine._transport_ready = True
    now = time.monotonic_ns()
    machine._transport_ready_monotonic_ns = now - 3_000_000_000
    machine._mark_mcu_rx("status")  # Late callback cannot refresh an actual reader.
    machine._check_mcu_response_health(now_ns=now)
    assert machine._mcu_unresponsive_reported


def test_new_reader_does_not_inherit_previous_connection_health(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    old_reader = machine.reader = mfr.SerialReader(machine.ser)
    old_reader._record_valid_frame("status")
    machine.reader = mfr.SerialReader(machine.ser)
    now = time.monotonic_ns()
    machine._transport_ready = True
    machine._transport_ready_monotonic_ns = now - 3_000_000_000
    machine._check_mcu_response_health(now_ns=now)
    assert machine._mcu_unresponsive_reported


def test_snapshot_carries_reader_and_separately_timestamped_ui_stall(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    now = time.monotonic_ns()
    stall = {"monotonic_ns": now - 2_000_000_000, "thread_dump": "MainThread: saving", "truncated": False}
    monkeypatch.setattr(qapp, "_labcraft_ui_heartbeat", {"last": (now - 1_000_000_000) / 1e9, "last_stall": stall}, raising=False)
    machine.reader = mfr.SerialReader(machine.ser)
    snapshot = machine._build_black_box_snapshot("mcu_unresponsive")
    assert snapshot["last_ui_stall"] == stall
    assert snapshot["transport"]["response_observation"]["qt_heartbeat_age_ms"] >= 1000
    assert snapshot["transport"]["response_observation"]["reader_receive"]["frame_count"] == 0


@pytest.mark.parametrize("fault", ["reset", "status"])
def test_recovered_burst_stamps_later_fault_before_first_ack_dispatch(
        qapp, test_profile, tmp_path, fault):
    machine = _make_machine(qapp, test_profile, tmp_path)
    ack = _frame(bytes([mfr.CLEAR_ACK, 7, mfr.ACK_TLV_SEQ32, 4]) + struct.pack("<I", 7))
    if fault == "reset":
        later = _frame(_reset_report_payload(0))
    else:
        counters = b"".join(_tlv(tag, struct.pack("<I", value)) for tag, value in (
            (mfr.TAG_CMD_DEPTH, 0), (mfr.TAG_CURR_CMD, 1), (mfr.TAG_LAST_ACCEPTED_CMD, 1),
            (mfr.TAG_LAST_RETIRED_CMD, 1), (mfr.TAG_LAST_CMD, 0)))
        later = _frame(bytes([mfr.CMD_STATUS]) + counters + _tlv(mfr.TAG_TRANSPORT_PAUSED, b"\x01"))

    class Burst(LiveSerial):
        @property
        def in_waiting(self):
            return len(self._buf)

    # One lost checksum byte immediately before the intact ACK.
    machine.ser = Burst(ack[:-1] + ack + later)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.ackReceived.connect(machine._on_any_ack)
    reader.status_received.connect(machine.update_status)
    reader.resetReportReceived.connect(machine._on_reset_report)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("ABSOLUTE_XY", 0, 0, 0)
    machine.send_command_to_board = Mock(return_value=False)
    first = []
    machine._start_ack_wait(mfr.CLEAR_ACK, 7, 10000, on_ok=lambda: first.append(
        machine._mcu_response_observation()), on_timeout=lambda: None)
    batch = reader._read_batch()
    assert len(batch) == 2
    for i, (signal, frame) in enumerate(batch, 1):
        signal.emit(frame)
        assert reader.receive_snapshot()["processed_count"] == i
        machine.send_command_to_board.assert_not_called()
    assert first[0]["pending_callbacks"] == 2
    assert first[0]["reader_receive"]["crc_errors"] == 1
    assert machine._tx_paused or not machine._transport_ready


@pytest.mark.parametrize("traffic", ["empty", "damaged", "incomplete", "stalled"])
def test_timeout_distinguishes_receive_stages_with_responsive_ui(
        qapp, test_profile, tmp_path, monkeypatch, traffic):
    now = time.monotonic_ns()
    monkeypatch.setattr(qapp, "_labcraft_ui_heartbeat", {"last": now / 1e9}, raising=False)
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    frame = _frame(bytes([mfr.CMD_STATUS]))
    stream = {"empty": b"", "damaged": frame[:-1] + bytes([frame[-1] ^ 1]),
              "incomplete": frame[:1], "stalled": b""}[traffic]
    machine.ser = LiveSerial(stream)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    machine._transport_ready = True
    machine._transport_ready_monotonic_ns = now - 2_500_000_000
    with monkeypatch.context() as clock:
        clock.setattr(mfr.time, "monotonic_ns", lambda: now - 3_000_000_000)
        if traffic != "stalled":
            clock.setattr(mfr.time, "monotonic_ns", lambda: now - 10_000_000)
        assert not reader._read_batch()
        if traffic == "damaged":
            assert not reader._read_batch()
    machine._check_mcu_response_health(now_ns=now - 1)
    assert not lost and machine._transport_ready
    machine._check_mcu_response_health(now_ns=now)
    assert len(lost) == 1 and not machine._transport_ready and not machine.ser.writes
    obs = _read_single_snapshot(machine, tmp_path)["trigger"]
    state = obs["reader_receive"]
    assert obs["qt_heartbeat_age_ms"] < 1 and obs["last_frame_age_ms"] == 2500
    assert state["raw_bytes"] == len(stream) and state["frame_count"] == 0
    assert obs["pending_callbacks"] == 0
    if traffic == "stalled":
        assert obs["reader_last_return_age_ms"] == 3000
        assert "reader has not returned" in lost[0]["summary"]
    elif traffic == "empty":
        assert state["empty_reads"] == 1 and obs["raw_input_age_ms"] is None
        assert "no recent serial data" in lost[0]["summary"]
    else:
        assert obs["raw_input_age_ms"] == 10
        assert "Serial data arrived" in lost[0]["summary"]
        assert state["buffered_bytes"] == int(traffic == "incomplete")
        assert state["crc_errors"] == int(traffic == "damaged")
        assert obs["decoder_rejection_age_ms"] == (10 if traffic == "damaged" else None)


def test_reader_and_callback_timings_are_independent(qapp, test_profile, tmp_path, monkeypatch):
    now = time.monotonic_ns()
    machine = _make_machine(qapp, test_profile, tmp_path)
    stream = _frame(bytes([mfr.CMD_STATUS]))
    machine.ser = LiveSerial(stream)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.status_received.connect(machine.update_status, Qt.QueuedConnection)
    # Two read durations and a separate scheduling gap between them.
    stamps = iter(now + ms * 1_000_000 for ms in (0, 2, 52, 55))
    with monkeypatch.context() as clock:
        clock.setattr(mfr.time, "monotonic_ns", lambda: next(stamps))
        assert not reader._read_batch()
        (signal, frame), = reader._read_batch()
    signal.emit(frame)
    obs = machine._mcu_response_observation(now_ns=now + 65_000_000)
    assert obs["raw_input_age_ms"] == obs["last_frame_age_ms"] == 10
    assert obs["reader_receive"]["max_read_ns"] == 3_000_000
    assert obs["reader_receive"]["max_between_reads_ns"] == 50_000_000
    assert obs["pending_callbacks"] == 1 and not machine._reader_dispatch_ready()
    with monkeypatch.context() as clock:
        clock.setattr(mfr.time, "monotonic_ns", lambda: now + 155_000_000)
        qapp.processEvents()
        obs = machine._mcu_response_observation()
    assert obs["last_callback_lag_ms"] == 100
    assert obs["pending_callbacks"] == 0 and obs["last_frame_age_ms"] == 100


def test_replacing_reader_discards_partial_frame_and_counters(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    header = _frame(bytes([mfr.CLEAR_ACK, 7]))
    machine.ser = LiveSerial(header[:2])
    old = machine.reader = mfr.SerialReader(machine.ser)
    assert not old._read_batch()
    assert old.receive_snapshot()["buffered_bytes"] == 2
    machine.ser.append_inbound(header[2:] + _frame(bytes([mfr.CMD_STATUS])))
    fresh = machine.reader = mfr.SerialReader(machine.ser)
    frames = []
    while machine.ser._buf:
        frames.extend(fresh._read_batch())
    assert len(frames) == 1 and frames[0][1]["__host_rx_sequence"] == 1
    state = fresh.receive_snapshot()
    assert state["kind"] == "status" and state["discarded_bytes"] == len(header) - 2
    assert state["generation"] != old.generation and not state["buffered_bytes"]


def test_continuous_recovered_frames_during_qt_stall_do_not_allow_dispatch(
        qapp, qtbot, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = LiveSerial()
    reader = _connect_queued_reader(machine)
    machine._transport_ready = True
    machine._tx_paused = False
    machine.command_queue.add_command("LED_ON", 0, 0, 0)
    machine.send_command_to_board = Mock(return_value=False)
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    arrived = threading.Event()
    reader.status_received.connect(lambda _: arrived.set(), Qt.DirectConnection)
    machine._mark_mcu_rx("status")
    monkeypatch.setattr(qapp, "_labcraft_ui_heartbeat", {"last": time.monotonic()}, raising=False)
    reader.start()
    try:
        # Hold Qt delivery past the link timeout while the real QThread
        # receives one shifted packet every 50 ms on an in-memory port.
        packet = b"\x00" + _frame(bytes([mfr.CMD_STATUS]))
        for _ in range(52):
            arrived.clear()
            machine.ser.append_inbound(packet)
            assert arrived.wait(2)
            time.sleep(0.05)
        machine._check_mcu_response_health()
        machine.pump_send_queue()
        obs = machine._mcu_response_observation()
        assert obs["qt_heartbeat_age_ms"] >= 2500 and obs["main_thread_frame_age_ms"] >= 2500
        assert obs["pending_callbacks"] == 52 and obs["last_frame_age_ms"] < 2500
        assert obs["reader_receive"]["discarded_bytes"] == 52
        assert not lost and machine._transport_ready
        machine.send_command_to_board.assert_not_called()
        qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] == 52)
        assert machine._mcu_response_observation()["pending_callbacks"] == 0
        assert machine.send_command_to_board.called and not lost
    finally:
        reader.request_stop()
        assert reader.wait(5000)


def test_read_in_progress_remains_observable_and_cancel_cannot_publish(
        qapp, test_profile, tmp_path):
    started = threading.Event()
    release = threading.Event()
    packet = _frame(bytes([mfr.CMD_STATUS]))

    class BlockedRead(LiveSerial):
        in_waiting = len(packet)

        def read(self, size):
            started.set()
            release.wait(5)
            return packet[:size]

        def cancel_read(self):
            release.set()

    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = BlockedRead()
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.start()
    try:
        assert started.wait(2)
        obs = machine._mcu_response_observation()
        assert obs["reader_in_read_ms"] is not None
        assert obs["reader_last_return_age_ms"] is None
        assert obs["raw_input_age_ms"] is None
    finally:
        reader.request_stop()
        assert reader.wait(5000)
    state = reader.receive_snapshot()
    assert state["stopped"] and not state["frame_count"] and not state["decoding"]
    assert state["raw_bytes"] == len(packet) and not machine._reader_dispatch_ready()
