"""Bounded passive capture of the existing app observations, entirely offline."""

import json
from threading import Event
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from DispenseResult import observe_dispense
import HostBlackBoxLog
from test_pickup_transport import at_imager, launch, machine, missing_edge, rig
from tools.qualification.hil import telemetry_capture as capture


def _read(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["seq"] for row in rows] == list(range(len(rows)))
    timestamps = [row["t_ns"] for row in rows]
    assert timestamps == sorted(timestamps)
    return rows


def test_hello_binding_uses_actual_wire_sequence_and_sent_pairs(qapp, test_profile, tmp_path):
    board = mfr.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    frames = []
    board._write_frame = frames.append
    board.begin_log_thread = lambda: True
    board.ser = SimpleNamespace(name="COM_TEST")
    board._start_mcu_response_watchdog = board.begin_execution_timer = board.pump_send_queue = lambda: None
    path = tmp_path / "wire.jsonl"
    recorder = capture.attach_telemetry(board, path, "host-grant")
    try:
        board._send_hello()
        seq = 0x80000000
        assert frames == [mfr.build_frame(mfr.HELLO, seq, p1=mfr.REGULATOR_HELLO_V1,
                                          p2=board._regulator_session, p3=0)]
        board._on_any_ack(dict(ack_cmd=mfr.HELLO_ACK, seq32=seq, seq8=0,
                               capabilities=mfr.REQUIRED_TRANSPORT_CAPS))
        board._record_command_event(mfr.Command(1, "DISPENSE", 10, 20, board._regulator_session), "sent")
    finally:
        assert recorder.close()
        board._cancel_pending_acks()
    rows = _read(path)
    assert [(r["kind"], r["hello_seq"]) for r in rows if "hello_seq" in r] == [
        ("hello", seq), ("hello_ack", seq)]
    assert rows[1]["regulator_session"] == board._regulator_session
    sent, = [r for r in rows if r["kind"] == "command"]
    assert sent["tracked"] and sent["pairs"] == 10


def test_unexpected_serial_loss_and_watchdog_are_distinct_faults(qapp, test_profile, tmp_path):
    board = mfr.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    path = tmp_path / "disconnect.jsonl"
    recorder = capture.attach_telemetry(board, path, "memory-serial")
    try:
        board._on_serial_reader_stopped({"reason": "exception", "requested_stop": False})
        board._record_black_box_event("mcu_unresponsive", {"trigger_reason": "timeout"})
        board._record_black_box_event("serial_connection_lost", {"black_box_reason": "mcu_unresponsive"})
    finally:
        assert recorder.close()
    assert [row["event"] for row in _read(path) if row["kind"] == "fault"] == [
        "serial_connection_lost", "mcu_unresponsive"]


def test_exclusive_file_snapshot_and_detach(tmp_path):
    machine = SimpleNamespace()
    path = tmp_path / "telemetry.jsonl"
    recorder = capture.attach_telemetry(machine, path, "session-one")
    fields = {"point": [1, 2]}
    assert recorder.record("sample", fields)
    fields["point"].append(3)
    with pytest.raises(ValueError, match="already attached"):
        capture.attach_telemetry(machine, tmp_path / "unused", "session-one")
    assert recorder.close()
    assert machine._telemetry_capture is None and not recorder.record("sample", {})
    start, sample, end = _read(path)
    assert start["kind"] == "start" and start["version"] == 1 and start["session"] == "session-one"
    assert sample["kind"] == "sample" and sample["point"] == [1, 2]
    assert end["kind"] == "end" and end["dropped"] == 0
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        capture.attach_telemetry(machine, path, "different-session")
    assert path.read_bytes() == original


def test_saturation_drops_without_waiting_or_sequence_gaps(tmp_path, monkeypatch):
    release, writing = Event(), Event()
    write = capture._Telemetry._write

    def stalled(recorder, rows):
        writing.set()
        assert release.wait(3)
        write(recorder, rows)

    monkeypatch.setattr(capture._Telemetry, "_write", stalled)
    monkeypatch.setattr(capture, "MAX_PENDING", 2)
    path = tmp_path / "limited.jsonl"
    recorder = capture.attach_telemetry(SimpleNamespace(), path, "saturated")
    try:
        assert writing.wait(2)
        assert recorder.record("command", {"command_number": 1})
        assert recorder.record("status", {"cmd_depth": 1})
        assert not recorder.record("credit", {"count": 2})
        assert recorder.dropped == 1 and recorder.error is None
    finally:
        release.set()
        assert recorder.close()
    rows = _read(path)
    assert [row["kind"] for row in rows] == ["start", "command", "status", "end"]
    assert rows[-1]["dropped"] == 1


def test_write_failure_stops_capture_without_end_and_keeps_credit_observer(tmp_path, monkeypatch):
    class PriorEvidence:
        error = None
        credits = []

        def record(self, kind, *args):
            self.credits.append((kind, *args))

    write = capture._Telemetry._write

    def disk_error(recorder, rows):
        for row in rows:
            if row["kind"] == "credit":
                raise OSError("test disk failure")
            write(recorder, [row])

    monkeypatch.setattr(capture._Telemetry, "_write", disk_error)
    prior = PriorEvidence()
    machine = SimpleNamespace(_dispense_capture=prior)
    path = tmp_path / "broken.jsonl"
    recorder = capture.attach_telemetry(machine, path, "write-failure")
    observe_dispense(machine, "credit", "A1", "stock", 2)
    assert not recorder.close() and "test disk failure" in recorder.error
    assert [row["kind"] for row in _read(path)] == ["start"]
    observe_dispense(machine, "credit", "A2", "stock", 2)
    assert prior.error is None and prior.credits == [("credit", "A1", "stock", 2), ("credit", "A2", "stock", 2)]


def test_close_timeout_detaches_and_late_drain_cannot_mark_complete(tmp_path, monkeypatch):
    release, writing = Event(), Event()
    write = capture._Telemetry._write

    def stalled(recorder, rows):
        writing.set()
        assert release.wait(3)
        write(recorder, rows)

    monkeypatch.setattr(capture._Telemetry, "_write", stalled)
    monkeypatch.setattr(capture, "_CLOSE_TIMEOUT", 0.02)
    machine = SimpleNamespace()
    path = tmp_path / "timed-out.jsonl"
    recorder = capture.attach_telemetry(machine, path, "busy-writer")
    try:
        assert writing.wait(2)
        assert not recorder.close()
        assert machine._telemetry_capture is None
        assert recorder.error == "Telemetry writer still busy at shutdown"
    finally:
        release.set()
        assert recorder._writer.wait(timeout=2)
    assert [row["kind"] for row in _read(path)] == ["start"]


@pytest.mark.parametrize("limit", ["row", "file"])
def test_size_limit_leaves_no_end_marker(tmp_path, monkeypatch, limit):
    if limit == "row":
        monkeypatch.setattr(capture, "MAX_ROW_BYTES", 150)
    else:
        monkeypatch.setattr(HostBlackBoxLog, "MAX_LOG_BYTES", 150)
    path = tmp_path / "limited.jsonl"
    recorder = capture.attach_telemetry(SimpleNamespace(), path, "size-limit")
    assert recorder.record("log", {"text": "x" * 200})
    assert not recorder.close() and "limit reached" in recorder.error
    assert path.stat().st_size <= 150
    assert all(row["kind"] == "start" for row in _read(path))


@pytest.mark.parametrize("at_imager", [True], indirect=True)
def test_existing_callbacks_feed_one_passive_trace(at_imager, tmp_path):
    board = at_imager.b
    path = tmp_path / "callbacks.jsonl"
    recorder = capture.attach_telemetry(board, path, "memory-serial")
    try:
        at_imager.status(at_imager.last)
        # The logger can appear after attachment. Use its real parser and signal
        # with a disposable serial stub and no reader thread or external port.
        reader = mfr.LogReader(log_port="memory-log", serial_factory=lambda *a, **kw: object())
        reader.messageReceived.connect(board.on_log_message_received)
        messages = []
        board.log_message_received.connect(messages.append)
        reader._record_message("[INFO] " + "log detail " * 250)
        observe_dispense(board, "credit", "A1", "stock", 2)
        board._record_black_box_event("regulator_motion_failure", {
            "fault_code": "regulator_motion_failure", "failed_command_number": 17,
            "nested_history": {"arbitrary": [1, 2, 3]},
        })
        board._record_black_box_event("mcu_frame_delivery_delayed", {"main_thread_frame_age_ms": 800})
        assert missing_edge(at_imager)["reason"] == "edge_timeout"
    finally:
        assert recorder.close()
    reader._record_message("[INFO] after detach")
    assert messages[-1] == "after detach" and len(messages[0]) > 2048
    rows = _read(path)
    assert rows[-1]["kind"] == "end" and rows[-1]["dropped"] == 0
    statuses = [row for row in rows if row["kind"] == "status"]
    assert any(row["cmd_depth"] == 0 and "Flashes" not in row for row in statuses)
    assert any(row.get("Flashes") == 0 and row["cmd_depth"] is None for row in statuses)
    assert all(row["epoch"] == board._transport_epoch for row in statuses)
    commands = [row for row in rows if row["kind"] == "command" and row["command_type"] == "SET_IMAGE_DROPLETS"]
    assert {row["event"] for row in commands} >= {"sent", "completed"}
    assert all(row["epoch"] == board._transport_epoch and row["observed_monotonic_ns"] <= row["t_ns"] for row in commands)
    log, = (row for row in rows if row["kind"] == "log")
    assert len(log["text"]) == 2048 and log["text"].startswith("log detail")
    credit, = (row for row in rows if row["kind"] == "credit")
    assert (credit["well"], credit["stock"], credit["count"]) == ("A1", "stock", 2)
    assert credit["epoch"] == board._transport_epoch
    fault, = (row for row in rows if row["kind"] == "fault")
    assert fault["fault_code"] == "regulator_motion_failure" and fault["failed_command_number"] == 17
    assert "nested_history" not in fault
    delay, = (row for row in rows if row["kind"] == "status_delay")
    assert delay["main_thread_frame_age_ms"] == 800
    assert all(row["kind"] != "stall" for row in rows)
    imager, = (row for row in rows if row["kind"] == "imager")
    assert imager["reason"] == "edge_timeout" and imager["attempt_index"] == 1
    assert imager["trigger_high_ns"] <= imager["trigger_low_ns"] <= imager["t_ns"]
    assert imager["ack_seen_ns"] is None and imager["ack_consumed_ns"] is None
