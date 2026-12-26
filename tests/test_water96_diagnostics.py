"""Offline fusion of app, SAFE and USART1 observations using synthetic inputs."""
import json
from types import SimpleNamespace

import pytest

from tests.fakes.production_recorder import capture
from test_telemetry_report import _command, _row, _start, _status, _trace
from tools import operator_print
from tools.qualification.hil import __main__ as cli
from tools.qualification.hil.water96_diagnostics import SessionExport, IMAGE, STAMP


def recording(counts, *, imaging=0):
    run = 0x80000000
    rows = [_start(), _row("hello", 1, epoch=2, hello_seq=run, regulator_session=123),
            _row("hello_ack", 2, epoch=2, hello_seq=run)]
    for _ in range(6):
        rows.extend([_status(3, cmd_depth=0), _status(3, X=0)])
    for i in range(imaging):
        rows.append(_row("imager", 4, epoch=2, reason="acknowledged", requested_droplet_count=1,
                         trigger_high_ns=5, ack_seen_ns=10, attempt_index=i+1))
    for i, count in enumerate(counts, 1):
        rows.extend([dict(_command("sent", 5, number=i, name="DISPENSE"), pairs=count, tracked=True),
                     _command("completed", 5, number=i, name="DISPENSE"),
                     _row("credit", 5, epoch=2, well=str(i), stock="water", count=count)])
    pairs = sum(counts) + imaging
    data = capture(run=run, starts=(pairs, pairs), trains=len(counts)+imaging)
    for key in (b"dispatch", b"ackwait"):
        data = data.replace(key + b" n=1 us=3,3,3 bins=1,", key + b" n=99 us=3,3,3 bins=99,")
    if imaging:
        data = data.replace(b"flash_n=0 flash_words=0", b"flash_n=1 flash_words=256")
    export = SessionExport()
    export.opened(SimpleNamespace(system_device="/dev/ttyUSB1", vid_pid="10c4:ea60"))
    for line in data.splitlines(keepends=True):
        export.feed(line)
    export.stopped = export.goodbye = True
    rows.extend([_row("mcu_summary", 6, **export.snapshot()), _row("end", 7, dropped=0)])
    result = dict(status="passed", session=123, credits=len(counts), total_droplets=sum(counts),
                  droplets={str(i): n for i, n in enumerate(counts, 1)}, frequency_hz=20)
    trial = dict(role="operator-array", status="passed", water96=result, prior_run_id=10, mcu_boot_count=75)
    stage = dict(role="candidate-1", status="passed", artifact_sha256=IMAGE, live_build_stamp=STAMP,
                 collector_evidence=dict(run_id=10),
                 safe_validation=dict(profile="SAFE", run_id=10, status="passed", result_count=30))
    return rows, dict(action="attended-array", transaction_id="alpha", windows_transaction_id="alpha",
                      status="passed", operator_array=trial, stages=[stage])


def analyze(tmp_path, rows, receipt):
    _trace(tmp_path / operator_print.TELEMETRY, rows)
    return operator_print.performance_report(tmp_path, "alpha", roundtrip=receipt)


def test_app_owns_capture_through_final_status_and_bye(qapp, test_profile, tmp_path, monkeypatch):
    from PySide6.QtCore import QObject, Signal
    import Machine_FreeRTOS as machine
    from tools.qualification.hil import water96_design

    class App(QObject):
        aboutToQuit = Signal()

    def stop():
        return False

    rows, receipt = recording([10])
    lines = iter(rows[-2]["text"].encode().splitlines(keepends=True))
    identity = SimpleNamespace(requested_path="fake", system_device="/dev/ttyUSB1", vid_pid="10c4:ea60")
    test_profile.has_log_channel = True
    board = machine.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path,
                            serial_identity_resolver=lambda *a, **k: identity,
                            serial_factory=lambda *a, **k: SimpleNamespace(is_open=True, read_until=lambda **k: next(lines)))
    board.ser = SimpleNamespace(name="fake")
    board._transport_epoch = 2
    board._write_frame = lambda frame: None
    board._start_mcu_response_watchdog = board.begin_execution_timer = board.pump_send_queue = lambda: None
    monkeypatch.setattr(machine.LogReader, "start", lambda self: None)  # deterministic reader scheduling
    monkeypatch.setattr(water96_design, "install_water96", lambda view: None)
    stop.trace_path = tmp_path / "water96.jsonl"
    stop.telemetry_session, stop.telemetry_image = "alpha", IMAGE
    app = App()
    components = SimpleNamespace(machine=board, controller=SimpleNamespace(machine=board), view=None)
    operator_print.watch_app_session(app, components, stop)
    try:
        board._send_hello()
        board._on_any_ack(dict(ack_cmd=machine.HELLO_ACK, seq32=0x80000000, seq8=0,
                               capabilities=machine.REQUIRED_TRANSPORT_CAPS))
        session = board._regulator_session
        receipt["operator_array"]["water96"]["session"] = session
        for row in rows[4:-2]:  # reserve the last depth chunk for shutdown
            fields = {k: v for k, v in row.items() if k not in ("kind", "seq", "t_ns")}
            assert board._telemetry_capture.record(row["kind"], fields)
        board.disconnect_handler = board.log_reader.request_stop
        board.disconnect_board()
        board.update_status(dict(cmd_depth=0, Regulator_motion=dict(session=session)))
        assert not board.status_history
        for code in (machine.BYE_ACK, machine.BYE_DONE):
            board._on_any_ack(dict(ack_cmd=code, seq32=board._goodbye_seq32, seq8=0))
        assert board.log_reader.session_export.goodbye
        board.log_reader.run()
    finally:
        app.aboutToQuit.emit()
        board._cancel_pending_acks()
    host = operator_print.performance_report(tmp_path, "alpha", roundtrip=receipt)
    assert host["rows"]["status_tail"] == 1
    assert host["mcu"]["coverage"] == "complete", host["mcu"]["issues"]


@pytest.mark.parametrize("counts,imaging", [([10] * 96, 193), ([1, 3, 12], 0), ([10], 2)])
def test_combined_print_and_calibration(tmp_path, counts, imaging):
    rows, receipt = recording(counts, imaging=imaging)
    host = analyze(tmp_path, rows, receipt)
    mcu = host["mcu"]
    assert host["coverage"] == mcu["coverage"] == "complete", mcu
    assert not mcu["physical_qualification"]
    assert mcu["comparison"]["tracked_pairs"] == sum(counts)
    assert mcu["comparison"]["imaging_pairs"] == imaging
    assert mcu["measured"]["intervals"]["phase"]["n"] == 2 * sum(counts) - len(counts) + imaging
    assert mcu["measured"]["sent"] == [6, 6]
    assert mcu["measured"]["boot"] == 75
    assert len(json.dumps(host)) < 65536


@pytest.mark.parametrize("failure", ["well", "epoch", "split"])
def test_same_total_is_insufficient(tmp_path, failure):
    rows, receipt = recording([10])
    credit = rows[-3]
    if failure == "well":
        credit["well"] = "unrelated"
    elif failure == "epoch":
        credit["epoch"] += 1
    else:
        credit["count"] = 5
        rows.insert(-2, credit.copy())
    report = analyze(tmp_path, rows, receipt)
    assert report["credits"]["droplets"] == 10
    assert report["mcu"]["coverage"] == "partial"
    assert ("transport_epoch_mismatch" if failure == "epoch" else "credit_mismatch") in report["mcu"]["issues"]


@pytest.mark.parametrize("session", [123, 321])
def test_status_in_flight_at_shutdown(tmp_path, session):
    rows, receipt = recording([10])
    rows.pop(4)
    rows.insert(-2, _row("status_tail", 6, epoch=2, X=0, regulator_session=session))
    host = analyze(tmp_path, rows, receipt)
    assert host["rows"]["status"] == 11
    assert host["mcu"]["coverage"] == ("complete" if session == 123 else "partial")
    if session != 123:
        assert "unbound_shutdown_status" in host["mcu"]["issues"]


def test_screening_is_retrospective(tmp_path):
    rows, receipt = recording([10])
    rows[-2]["text"] = (rows[-2]["text"].replace("minimum=14000", "minimum=2")
                        .replace("Orch words=1500", "Orch words=15")
                        .replace("dispatch n=99 us=3,3,3 bins=99,0,0,0,0,0",
                                 "dispatch n=99 us=3000,3000,3000 bins=0,99,0,0,0,0"))
    mcu = analyze(tmp_path, rows, receipt)["mcu"]
    assert mcu["coverage"] == "complete"
    for issue in ("minimum heap", "Orch", "dispatch"):
        assert any(issue in warning for warning in mcu["review"])
    assert receipt["status"] == "passed"


@pytest.mark.parametrize("failure", ["no_summary", "dropped", "duplicate", "truncated", "reader", "identity",
                                     "app_session", "candidate", "boot", "status", "starts", "failed", "credit",
                                     "application", "replayed_run", "generation", "missing_home", "goodbye"])
def test_missing_proof_never_overrides_trial(tmp_path, failure):
    rows, receipt = recording([10])
    export, trial = rows[-2], receipt["operator_array"]
    if failure == "no_summary":
        rows.pop(-2)
    elif failure == "dropped":
        rows[-1]["dropped"] = 1
    elif failure == "duplicate":
        rows.insert(-1, export)
    elif failure == "truncated":
        export["text"] = export["text"][:-8]
    elif failure == "reader":
        export["stopped"] = False
    elif failure == "goodbye":
        export["goodbye"] = False
    elif failure == "identity":
        export["vid_pid"] = "0000:0000"
    elif failure == "app_session":
        receipt["transaction_id"] = "beta"
    elif failure == "candidate":
        receipt["stages"][0]["artifact_sha256"] = "0" * 64
    elif failure == "boot":
        trial["mcu_boot_count"] += 1
    elif failure == "status":
        rows.pop(3)
    elif failure == "starts":
        next(r for r in rows if r.get("event") == "sent")["pairs"] = 9
    elif failure == "failed":
        receipt["status"] = trial["status"] = "failed"
        del trial["water96"]
    elif failure == "credit":
        trial["water96"]["credits"] = 0
    elif failure == "application":
        trial["water96"]["session"] = 999
    elif failure == "replayed_run":
        rows[1]["hello_seq"] = rows[2]["hello_seq"] = 55
    elif failure == "generation":
        export["text"] = export["text"].replace("generation=2", "generation=3")
    else:
        export["text"] = capture(run=0x80000000, starts=(10,10), trains=1, home=False).decode()
    before = json.dumps(receipt)
    host = analyze(tmp_path, rows, receipt)
    assert json.dumps(receipt) == before
    assert host["coverage"] == ("partial" if failure == "dropped" else "complete")
    assert host["mcu"]["coverage"] != "complete" and host["mcu"]["issues"]
    if failure == "failed":
        assert host["mcu"]["measured"]["starts"] == [10, 10]


def test_replay_checks_saved_telemetry_digest(tmp_path, monkeypatch, capsys):
    rows, receipt = recording([10])
    receipt["performance"] = analyze(tmp_path, rows, receipt)
    trace = tmp_path / operator_print.TELEMETRY
    record = tmp_path / "roundtrip.json"
    record.write_text(json.dumps(dict(remote_roundtrip=receipt)))
    monkeypatch.setattr("sys.argv", ["hil", "replay-telemetry", str(trace), "--session", "alpha",
                                    "--roundtrip", str(record)])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out) == receipt["performance"]
    _trace(trace, [*rows[:-1], _row("log", 6, text="changed", epoch=2), rows[-1]])
    assert cli.main() == 1
    assert "telemetry_digest_mismatch" in json.loads(capsys.readouterr().out)["mcu"]["issues"]
