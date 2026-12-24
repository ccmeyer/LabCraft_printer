"""Exercise optional app traces without a hardware port, including failed writes."""

import json
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from hil_rack import machine, rack_run
from test_hil_array_fixture import bounds, profile
from test_hil_rack_array import load_water, print_water, return_water
from test_regulator_motion_recovery import _outcome
from test_serial_reader_failures import _frame
from tools.qualification.hil import pass_capture


def test_reader_retains_exact_result_only_when_requested(qapp, fake_serial_main):
    raw = _outcome(seq=419, counts=(3, 3, 2, 2), phase=18, reason=2)
    payload = bytes([mfr.TAG_DISPENSE_RESULT, len(raw)]) + raw
    expected = mfr.parse_tlv_payload(payload)
    assert "__host_dispense_raw" not in expected
    fake_serial_main.append_inbound(_frame(bytes([mfr.CMD_STATUS]) + payload))
    reader = mfr.SerialReader(fake_serial_main)
    reader.keep_dispense_raw = True
    events = []
    reader.status_received.connect(events.append)
    reader.run()
    event, = events
    assert event["Dispense_result"] == expected["Dispense_result"]
    assert event["__host_dispense_raw"] == raw.hex()


def test_attach_before_connect_and_retry(machine, tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(mfr.SerialReader, "start", lambda reader: started.append(reader.keep_dispense_raw))
    capture = pass_capture.attach_capture(SimpleNamespace(machine=machine), tmp_path / "first.jsonl")
    machine.begin_reader_thread()
    machine.begin_reader_thread()
    capture.close()
    machine.begin_reader_thread()
    assert started == [True, True, False]


def test_late_writer_closes_without_end_marker(machine, tmp_path, monkeypatch):
    path = tmp_path / "delayed.jsonl"
    capture = pass_capture.attach_capture(SimpleNamespace(machine=machine), path)
    queued = []
    monkeypatch.setattr(capture._writer, "wait", lambda timeout: False)
    monkeypatch.setattr(capture._writer, "submit", lambda job, ticket: queued.append(job))
    capture.close()
    assert capture.error
    finish, = queued
    finish()
    assert capture._file.closed and not path.read_bytes()


@pytest.mark.parametrize("failure", [None, "read", "write", "backlog", "limit"])
def test_capture_does_not_change_paused_print_or_return(
        rack_run, profile, bounds, tmp_path, monkeypatch, failure):
    run = rack_run
    load_water(run)
    path = tmp_path / "trace.jsonl"
    capture = pass_capture.attach_capture(run.controller, path)
    assert run.board.reader.keep_dispense_raw
    assert not path.read_bytes()

    def fail(*args):
        raise OSError("simulated evidence failure")

    if failure == "read":
        monkeypatch.setattr(pass_capture, "snapshot", fail)
    elif failure == "write":
        monkeypatch.setattr(capture._file, "write", fail)
    elif failure == "backlog":
        monkeypatch.setattr(capture._writer, "submit", fail)
    elif failure == "limit":
        monkeypatch.setattr(capture, "_budget", 1)

    done = print_water(run, profile, bounds, pauses={"B1": "queue"})
    return_water(run)
    capture.close()
    assert not run.board.reader.keep_dispense_raw
    assert not run.controller.error_occurred_signal.calls
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    if failure:
        assert capture.error == "OSError"
        assert all(row["kind"] != "end" for row in rows)
        return

    assert capture.error is None
    assert [row["index"] for row in rows] == list(range(len(rows)))
    assert [row["kind"] for row in rows[-2:]] == ["completed", "end"]
    assert rows[-2]["snapshot"]["resume"].encode() == done.resume
    assert [row["frame"] for row in rows if row["kind"] == "control"] == [
        mfr.build_frame(mfr.CMD_MAP[command], 0, p1=0, p2=0, p3=0).hex() for command in ("PAUSE", "RESUME")]
    assert [row["raw"] for row in rows if row["kind"] == "receipt"] == [
        reply.hex() for reply in run.receipts for _ in range(2)]
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        pass_capture.attach_capture(run.controller, path)
    assert path.read_bytes() == before
