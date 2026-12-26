"""Offline telemetry summary on representative retained rows and malformed captures."""
from hashlib import sha256
import json

import pytest

from tools.qualification.hil import telemetry_report
from tools.qualification.hil.telemetry_report import summarize


MS = 1_000_000


def _row(kind, at_ms, **fields):
    return dict(kind=kind, t_ns=at_ms * MS, **fields)


def _trace(path, rows):
    raw = "".join(json.dumps(dict(row, seq=i)) + "\n" for i, row in enumerate(rows)).encode()
    path.write_bytes(raw)
    return raw


def _start():
    return _row("start", 0, version=1, session="alpha")


def _command(event, at, number=10, epoch=2, name="ABSOLUTE_XY"):
    return _row("command", at, epoch=epoch, event=event, command_number=number, command_type=name,
                observed_monotonic_ns=at * MS)


def _status(at, epoch=2, **data):
    return _row("status", at, epoch=epoch, monotonic_ns=at * MS, **data)


def _binding_rows():
    return [
        _start(),
        _row("hello", 1, epoch=2, hello_seq=0x80000000, regulator_session=123),
        _row("hello_ack", 2, epoch=2, hello_seq=0x80000000),
        _status(3, cmd_depth=0), _status(4, X=-1), _status(5, cmd_depth=1),
        _row("imager", 6, epoch=2, requested_droplet_count=0, reason="acknowledged",
             trigger_high_ns=1, ack_seen_ns=2),
        _row("imager", 7, epoch=2, requested_droplet_count=1, reason="acknowledged",
             trigger_high_ns=3, ack_seen_ns=4),
        dict(_command("sent", 8, name="DISPENSE"), pairs=10, tracked=True),
        _command("completed", 9, name="DISPENSE"),
    ]


def test_independent_host_binding(tmp_path):
    path = tmp_path / "telemetry.jsonl"
    _trace(path, [*_binding_rows(), _row("end", 10, dropped=0)])
    report = summarize(path, session="alpha")
    assert report["recorder_binding"] == dict(
        hello_seq=0x80000000, hello_count=1, regulator_session=123, status_chunks=[2, 1], issues=[],
        trains=[dict(command_number=None, pairs=1, tracked=False, completed=True),
                dict(command_number=10, pairs=10, tracked=True, completed=True)])


@pytest.mark.parametrize("extra, issue", [
    (_row("hello", 10, epoch=2, hello_seq=123), "multiple_hello"),
    (_status(10, epoch=3, X=1), "transport_epoch_mismatch"),
    (_status(10, X=1, cmd_depth=1), "unknown_status_chunk"),
    (_row("stage", 10, stage="failed"), "interrupted"),
    (_command("sent", 10, name="DISPENSE_PRINT"), "unsupported_dispense"),
    (_command("sent", 10, name="DISPENSE"), "ambiguous_dispense"),
    (_row("imager", 10, epoch=2, reason="edge_timeout", requested_droplet_count=1,
          trigger_high_ns=5), "unconfirmed_trigger"),
])
def test_inconclusive_comparison_keeps_host_observations(tmp_path, extra, issue):
    path = tmp_path / "telemetry.jsonl"
    _trace(path, [*_binding_rows(), extra, _row("end", 11, dropped=0)])
    report = summarize(path)
    assert report["coverage"] == "complete"
    assert issue in report["recorder_binding"]["issues"]


@pytest.mark.parametrize("field", ["regulator_session", "hello_seq"])
def test_invalid_handshake_cannot_bind_telemetry(tmp_path, field):
    path = tmp_path / "telemetry.jsonl"
    rows = _binding_rows()
    rows[1][field] = False
    _trace(path, [*rows, _row("end", 10, dropped=0)])
    binding = summarize(path)["recorder_binding"]
    assert binding[field] is None and binding["issues"]


def test_pending_dispense_cannot_supply_completed_pairs(tmp_path):
    path = tmp_path / "telemetry.partial"
    _trace(path, _binding_rows()[:-1])
    binding = summarize(path)["recorder_binding"]
    assert not binding["trains"][-1]["completed"]
    assert set(binding["issues"]) == {"incomplete_telemetry", "incomplete_train"}


def test_summary_of_a_complete_recording(tmp_path):
    path = tmp_path / "telemetry.jsonl"
    raw = _trace(path, [
        _start(),
        _row("stage", 2, stage="prepared"),
        _status(10, Pressure_P=2300, Tar_print=2200, rx_to_main_thread_ms=1.0, Orch_stack_hwm_words=0),
        _command("queued", 11),
        _command("sent", 12),
        _command("accepted", 15),
        _command("executing", 16),
        _status(20),  # Alternate status chunk.
        _status(40, Pressure_P=2230, Tar_print=2200, rx_to_main_thread_ms=3.0, Orch_stack_hwm_words=150),
        _command("completed", 41),
        _row("credit", 45, epoch=2, well="A1", stock="A", count=1),
        _row("sample", 50, epoch=2, connected=True,
             print_pressure_psi=1.00, target_print_pressure_psi=1.05),
        _row("log", 52, epoch=2, text="regulator fault: stall"),
        _row("fault", 53, epoch=2, event="transport_fault_reported"),
        _row("stall", 54, duration_ms=104.0),
        _row("status_delay", 55, epoch=2, event="mcu_frame_delivery_delayed", main_thread_frame_age_ms=2540.0),
        _row("imager", 60, epoch=2, attempt_index=1, reason="edge_timeout", trigger_high_ns=55 * MS),
        _row("imager", 68, epoch=2, attempt_index=2, reason="acknowledged", frame_reason="threshold",
             trigger_high_ns=63 * MS, ack_seen_ns=67 * MS),
        _row("credit", 75, epoch=2, well="A1", stock="B", count=2),
        _row("stage", 77, stage="complete"),
        _row("end", 80, dropped=0),
    ])
    report = summarize(path, session="alpha")
    assert report["schema"] == "telemetry-report-v1"
    assert report["coverage"] == "complete" and not report["issues"]
    assert report["sha256"] == sha256(raw).hexdigest() and report["dropped"] == 0
    assert report["status"]["gaps_ms"] == dict(count=2, median=15.0, p95=20.0, max=20.0)
    assert report["status"]["rx_to_main_thread_ms"] == dict(count=2, median=2.0, p95=3.0, max=3.0)
    assert report["status"]["stack_high_water_words"] == {"count": 1, "minimum": 150}
    motion = report["commands"]["by_type"]["ABSOLUTE_XY"]
    assert motion["queued_to_sent_ms"]["max"] == 1.0
    assert motion["sent_to_accepted_ms"]["max"] == 3.0
    assert motion["executing_to_completed_ms"]["max"] == 25.0
    assert motion["sent_to_completed_ms"]["max"] == 29.0
    pressure = report["pressure"]["print"]
    assert pressure["packet_absolute_error_counts"]["max"] == 100
    assert pressure["observed_return_to_band_ms"]["max"] == 30
    assert pressure["sample_absolute_error_psi"]["max"] == pytest.approx(0.05)
    assert report["pressure"]["refuel"]["sample_absolute_error_psi"]["unavailable_reason"]
    assert report["credits"]["stock_wells"] == 2 and report["credits"]["droplets"] == 3
    assert report["credits"]["credit_interval_ms"]["max"] == 30.0
    assert report["imaging"]["trigger_to_ack_ms"]["max"] == 4.0
    assert report["imaging"]["trigger_failures"] == report["imaging"]["retries"] == 1
    assert report["observations"]["stall_duration_ms"]["max"] == 104
    assert report["observations"]["delayed_main_thread_frame_age_ms"]["max"] == 2540.0
    assert report["observations"]["fault_events"] == report["observations"]["fault_or_watchdog_log_lines"] == 1
    assert report["observations"]["fault_events_by_kind"] == {"transport_fault_reported": 1}
    assert report["observations"]["stall_log_lines"] == 1
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("final", ["drops", "truncated", "gap", "malformed"])
def test_partial_trace_keeps_observations_but_not_unknown_interval_timing(tmp_path, final):
    path = tmp_path / "telemetry.jsonl"
    rows = [_start(), _status(10, rx_to_main_thread_ms=1.0), _status(20, rx_to_main_thread_ms=2.0),
            _command("sent", 25), _command("completed", 30)]
    if final == "drops":
        rows.append(_row("end", 31, dropped=2))
        raw = _trace(path, rows)
    else:
        raw = _trace(path, rows)
        raw += {
            "truncated": b'{"kind":"end"',
            "gap": b'{"kind":"end","seq":6,"t_ns":31000000,"dropped":0}\n',
            "malformed": b'{"kind":"end","seq":5,"t_ns":31000000,"dropped":0,"dropped":1}\n',
        }[final]
        path.write_bytes(raw)
    report = summarize(path)
    assert report["coverage"] == "partial" and report["issues"]
    assert report["sha256"] == sha256(raw).hexdigest()
    assert report["status"]["rx_to_main_thread_ms"]["count"] == 2
    for timing in (report["status"]["gaps_ms"],
                   report["commands"]["by_type"]["ABSOLUTE_XY"]["sent_to_completed_ms"]):
        assert timing["count"] == 0 and timing["max"] is None and timing["unavailable_reason"]


@pytest.mark.parametrize("boundary", [None, "reset_report", "serial_connection_lost", "mcu_unresponsive"])
def test_no_pairs_across_transport_epochs_or_in_place_reset(tmp_path, boundary):
    path = tmp_path / "telemetry.jsonl"
    next_epoch = 2 if boundary else 3
    faults = [_row("fault", 14, event=boundary, epoch=2)] if boundary else []
    _trace(path, [_start(), _status(10, Pressure_P=2300, Tar_print=2200), _command("sent", 12),
                  _row("credit", 13, epoch=2, well="A1", stock="A", count=1),
                  *faults,
                  _status(20, next_epoch, Pressure_P=2200, Tar_print=2200),
                  _command("completed", 21, epoch=next_epoch),
                  _row("credit", 25, epoch=next_epoch, well="A2", stock="A", count=1),
                  _row("end", 30, dropped=0)])
    report = summarize(path)
    assert report["coverage"] == "complete"
    assert report["status"]["gaps_ms"]["count"] == 0
    assert report["pressure"]["print"]["observed_return_to_band_ms"]["count"] == 0
    assert report["commands"]["by_type"]["ABSOLUTE_XY"]["sent_to_completed_ms"]["count"] == 0
    assert report["credits"]["credit_interval_ms"]["count"] == 0


def test_missing_or_wrong_session_has_no_metric_observations(tmp_path):
    path = tmp_path / "telemetry.jsonl"
    assert summarize(path)["coverage"] == "unavailable"
    raw = _trace(path, [_start(), _status(10, rx_to_main_thread_ms=2.0), _row("end", 20, dropped=0)])
    report = summarize(path, session="a-different-run")
    assert report["coverage"] == "unavailable"
    assert report["sha256"] == sha256(raw).hexdigest()
    assert report["status"]["rx_to_main_thread_ms"]["count"] == 0


@pytest.mark.parametrize("bad_row", [
    b'{"kind":[],"seq":1,"t_ns":1000}\n',
    b'{"kind":"command","seq":1,"t_ns":1000,"epoch":2,"observed_monotonic_ns":1000,'
    b'"command_number":1,"command_type":{},"event":"sent"}\n',
    b'{"kind":"status","seq":1,"t_ns":1000,"monotonic_ns":1000,"epoch":false}\n',
    b'{"kind":"sample","seq":1,"t_ns":1000,"print_pressure_psi":1e999}\n',
    b'{"kind":"stall","seq":1,"t_ns":1000,"duration_ms":-100}\n',
    b'{"kind":"imager","seq":1,"t_ns":1000,"epoch":2,"reason":"acknowledged",'
    b'"trigger_high_ns":999,"ack_seen_ns":998}\n',
])
def test_invalid_metric_values_cannot_produce_complete_coverage(tmp_path, bad_row):
    path = tmp_path / "telemetry.jsonl"
    raw = _trace(path, [_start()]) + bad_row + b'{"kind":"end","seq":2,"t_ns":2000,"dropped":0}\n'
    path.write_bytes(raw)
    report = summarize(path)
    assert report["coverage"] == "partial" and "invalid_row" in report["issues"]
    assert not report["rows"] and report["sha256"] == sha256(raw).hexdigest()


def test_recording_limit_and_extra_kinds(tmp_path, monkeypatch):
    path = tmp_path / "telemetry.jsonl"
    raw = _trace(path, [_start(), _row("future_extension", 1), _row("end", 2, dropped=0)])
    report = summarize(path)
    assert report["coverage"] == "complete" and report["rows"] == {"other": 1}
    monkeypatch.setattr(telemetry_report, "MAX_BYTES", len(raw) - 1)
    over_limit = summarize(path)
    assert over_limit["coverage"] == "partial" and over_limit["sha256"] is None
    assert "recording_byte_limit" in over_limit["issues"]


def test_command_groups_do_not_make_the_report_unbounded(tmp_path):
    path = tmp_path / "telemetry.jsonl"
    rows = [_start()]
    for index in range(96):
        name = f"SYNTHETIC_COMMAND_{index}"
        rows.extend((_command("sent", index * 2 + 1, number=index, name=name),
                     _command("completed", index * 2 + 2, number=index, name=name)))
    rows.append(_row("end", 200, dropped=0))
    _trace(path, rows)
    report = summarize(path)
    groups = report["commands"]["by_type"]
    assert report["coverage"] == "complete" and report["rows"]["command"] == 192
    assert sum(group["events"]["completed"] for group in groups.values()) == 96
    assert groups["other"]["sent_to_completed_ms"]["count"] == 64
    assert len(json.dumps(report, allow_nan=False)) < 32 * 1024


def test_partial_filename_does_not_attest_to_a_loss_free_close(tmp_path):
    path = tmp_path / "telemetry.partial"
    raw = _trace(path, [_start(), _status(10, rx_to_main_thread_ms=1.0), _status(20), _row("end", 30, dropped=0)])
    report = summarize(path)
    assert report["coverage"] == "partial" and report["issues"] == ["unverified_close"]
    assert report["sha256"] == sha256(raw).hexdigest()
    assert report["status"]["rx_to_main_thread_ms"]["count"] == 1
    assert report["status"]["gaps_ms"]["max"] is None


def test_vacuum_is_not_screened_with_the_non_vacuum_band(tmp_path):
    path = tmp_path / "telemetry.jsonl"
    _trace(path, [_start(), _status(10, Pressure_P=840, Tar_print=764),
                  _status(20, Pressure_P=764, Tar_print=764), _row("end", 30, dropped=0)])
    pressure = summarize(path)["pressure"]
    assert pressure["print"]["packet_absolute_error_counts"]["count"] == 2
    assert pressure["print"]["observed_return_to_band_ms"]["count"] == 0
    assert pressure["observed_return_band_scope"] == "non_vacuum_targets_only"
