"""Offline fault evidence across serial reconnects. No device access."""
import json
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

import HostBlackBoxLog as storage
import Machine_FreeRTOS as mfr
from DispenseResult import DispenseResult
from Controller import Controller
from ResetDebugBundle import export_reset_debug_bundle
from test_host_black_box_log import _make_machine, _DummySerial, _benign_startup_report


def _reader(logs):
    return SimpleNamespace(message_history=logs, get_recent_messages=lambda: list(logs))


def test_current_log_wins_even_with_saved_teardown(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine._pre_reset_mcu_log_history = machine._capture_mcu_log_history(
        _reader([{"text": "previous home failure"}]), "reset_board_teardown")
    machine.log_reader = _reader([{"text": "healthy again"}])
    snapshot = machine._build_black_box_snapshot("mcu_unresponsive")
    assert snapshot["mcu_log_history"]["entries"][0]["text"] == "healthy again"
    assert snapshot["retained_mcu_log_history"]["entries"][0]["text"] == "previous home failure"


def test_build_failure_cannot_prevent_disconnect(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    machine._transport_ready = True

    def fail(*args):
        raise OSError("injected evidence error")

    monkeypatch.setattr(machine, "_build_black_box_snapshot", fail)
    machine._handle_mcu_unresponsive("no_mcu_frames")
    assert machine._tx_paused and not machine._transport_ready and len(lost) == 1
    assert lost[0]["black_box_log_error"] and not lost[0]["black_box_log_path"]


def _connect(machine):
    machine.ser = _DummySerial()
    machine.reader = mfr.SerialReader(machine.ser)
    machine._begin_evidence_generation(machine.reader.generation)
    machine._transport_ready = True
    machine._mcu_unresponsive_reported = False
    return machine.reader.generation


def _controller(machine, tmp_path):
    controller = Controller.__new__(Controller)
    controller.machine = machine
    controller._reset_report_log_path = tmp_path / "board_reset_reports.jsonl"
    return controller


def _bundle(context, tmp_path):
    result = export_reset_debug_bundle(context, tmp_path)
    with zipfile.ZipFile(result["archive_path"]) as archive:
        names = archive.namelist()
        contents = b"".join(archive.read(name) for name in names)
        assert b"PRIVATE" not in contents and str(tmp_path).encode() not in contents
        manifest = json.loads(archive.read(next(s for s in names if s.endswith("manifest.json"))))
        assert manifest == result["manifest"]
        return manifest, {item["snapshot_id"]: json.loads(archive.read(item["archive_path"]))
                          for item in manifest["black_box_snapshots"] if item["included"]}


def test_startup_home_and_two_later_losses_are_distinct(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    controller = _controller(machine, tmp_path)
    reports = []
    machine.serial_connection_lost.connect(reports.append)
    logs = deque(maxlen=500)
    machine.log_reader = _reader(logs)
    initial = _connect(machine)
    machine._hello_connection_phase = mfr.HOST_CONNECTION_PHASE_INITIAL
    machine._on_reset_report(_benign_startup_report())
    assert machine.evidence.resets[-1]["observation"] == "startup_history"
    logs.append({"text": "[REG] home failed PRIVATE", "monotonic_ns": time.monotonic_ns()})
    machine._latch_regulator_motion_fault({"phase": "coarse approach",
                                          "failure_reason": "the home switch was not detected",
                                          "failed_command_number": 4, "current_session": True})
    history_id = machine.black_box_recorder.snapshots[-1]["snapshot_id"]
    contexts = []
    for index in (1, 2):
        generation = _connect(machine)
        logs.append({"text": f"[PR] pressure ok PRIVATE {index}", "monotonic_ns": time.monotonic_ns()})
        machine.reader._record_valid_frame("status")
        machine.reader._receive_state.update(raw_bytes=100 * index, last_raw_ns=time.monotonic_ns())
        monkeypatch.setattr(qapp, "_labcraft_ui_heartbeat", {
            "last": time.monotonic(), "last_stall": {
                "monotonic_ns": time.monotonic_ns(), "thread_dump": "PRIVATE", "duration_ms": 3100,
            }}, raising=False)
        machine.evidence.identity.update(app_version="1.3.4", app_commit="a" * 40)
        command = machine.command_queue.add_command("DISPENSE", 10, 0, 0)
        stock = SimpleNamespace(stock_id="PRIVATE", printer_head_id="PRIVATE",
                                calibration_record_key="PRIVATE")
        plan = SimpleNamespace(plan_id="PRIVATE", plan_revision=5, stocks=(stock,))
        machine.model.experiment_model = SimpleNamespace(get_execution_plan_snapshot=lambda: plan)
        command.kwargs = {"stock_id": "PRIVATE", "well_id": "PRIVATE", "execution_intent_id": "PRIVATE"}
        command.dispense_result = DispenseResult(7, command.command_number, 10, 6, 6, 6, 5,
                                                 "refuel_unverified", "regulator") if index == 1 else None
        machine._pending_dispense = command
        machine._handle_mcu_unresponsive("no_mcu_frames")
        assert len(reports) == index and machine._tx_paused and not machine.command_queue.queue
        contexts.append((generation, controller._build_connection_loss_debug_bundle_context(reports[-1])))

    assert machine.black_box_recorder.writer.wait()
    assert reports[0]["snapshot_id"] != reports[1]["snapshot_id"]
    for index, (generation, context) in enumerate(contexts, 1):
        manifest, bodies = _bundle(context, tmp_path)
        assert manifest["reset"] is None and manifest["reset_observation"] is None
        assert manifest["app"]["app_version"] == "1.3.4"
        assert manifest["firmware"] is None and manifest["capture"]["firmware_identity_unknown"]
        assert not manifest["capture"]["primary_missing"]
        roles = {e["snapshot_id"]: e["role"] for e in manifest["black_box_snapshots"]}
        assert roles.pop(reports[index - 1]["snapshot_id"]) == "primary_trigger"
        assert roles[history_id] == "historical_context" and set(roles.values()) == {"historical_context"}
        previous_fault = bodies[history_id]["incident"]["regulator"]["fault"]
        assert previous_fault["phase"] == "coarse approach"
        assert previous_fault["failure_reason"] == "the home switch was not detected"
        assert bodies[reports[index - 1]["snapshot_id"]]["incident"]["regulator"]["retained"]
        body = bodies[reports[index - 1]["snapshot_id"]]
        incident = body["incident"]
        assert incident["connection"]["number"] == index + 1
        assert incident["connection"]["generation"] == generation
        assert incident["connection"]["end_reason"] == "mcu_unresponsive"
        assert incident["previous_connections"][0]["generation"] == initial
        assert not incident["boot_counter_advanced"] and body["last_reset_report"] is None
        assert incident["historical_reset_reports"][0]["observation"] == "startup_history"
        assert body["mcu_log_history"]["generation"] == generation
        assert [e["text"] for e in body["mcu_log_history"]["entries"]] == ["PR pressure ok"]
        assert body["retained_mcu_log_history"]["stale"]
        assert body["retained_mcu_log_history"]["generation"] != generation
        assert body["transport"]["command_queue_depth"] == 1
        assert body["commands"]["queued"][0]["command_type"] == "DISPENSE"
        rx = body["transport"]["response_observation"]
        assert rx["reader_receive"]["raw_bytes"] == 100 * index
        assert rx["validated_frame_age_ms"] >= 0 and rx["raw_input_age_ms"] >= 0
        assert body["last_ui_stall"]["duration_ms"] == 3100 and rx["qt_heartbeat_age_ms"] >= 0
        execution = incident["execution"]
        assert execution["revision"] == 5 and len(execution["calibration_ref"]) == 16
        if index == 1:
            assert execution["receipt"]["phase"] == "refuel_unverified"
            assert execution["receipt"]["refuel_completed"] == 5
        else:
            assert execution["receipt"] is None and incident["gaps"]["receipt_missing"]


def test_report_timing_requests_and_failed_capture_are_not_new_boots(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    controller = _controller(machine, tmp_path)
    _connect(machine)
    machine.evidence.identity["firmware"] = {"source": "verified_launch_authorization",
                                             "artifact_sha256": "d" * 64}
    report = dict(_benign_startup_report(), summary="PRIVATE", pending=True)
    machine._on_reset_report(report)
    path = controller._append_reset_report_log(report)
    context = controller._build_reset_debug_bundle_context(report, reset_report_log_path=path)
    assert machine.black_box_recorder.writer.wait()
    initial = machine.evidence.resets[-1]
    assert initial["observation"] == "startup_history"
    assert json.loads(Path(path).read_text())["host_time_utc"] == initial["utc"]
    monkeypatch.setattr(mfr, "reset_board", lambda: None)
    machine.reset_mcu_board()
    assert machine.evidence.requests[-1]["reason"] == "operator_reset"
    assert len(machine.evidence.resets) == 1
    _connect(machine)
    for count, expected in [(2, "repeated_report"), (1, "older_or_discontinuous_counter"),
                            (0, "counter_unavailable"), (3, "boot_counter_advanced")]:
        new = dict(report, boot_count=count)
        machine._on_reset_report(new)
        controller._append_reset_report_log(new)
        assert machine.evidence.resets[-1]["observation"] == expected
        assert machine.evidence.describe("reset_report")["boot_counter_advanced"] == (count == 3)
        assert machine.black_box_recorder.writer.wait()
    manifest, bodies = _bundle(context, tmp_path)
    assert manifest["reset_observation"]["observation"] == "startup_history"
    assert manifest["firmware"]["artifact_sha256"] == "d" * 64
    assert manifest["capture"]["reset_history_incomplete"]
    assert manifest["black_box_snapshots"][0]["role"] == "primary_trigger"
    assert not bodies[initial["snapshot_id"]]["incident"]["reset_requests"]
    assert not bodies[initial["snapshot_id"]]["incident"]["boot_counter_advanced"]
    with zipfile.ZipFile(next(tmp_path.glob("*.zip"))) as z:
        rows = z.read(next(n for n in z.namelist() if n.endswith("jsonl"))).splitlines()
        assert len(rows) == 1 and json.loads(rows[0])["observation"] == "startup_history"

    def fail(*args):
        raise OSError("PRIVATE")

    monkeypatch.setattr(machine, "_write_black_box_snapshot", fail)
    machine._on_reset_report(new)
    manifest, _ = _bundle(controller._build_reset_debug_bundle_context(new), tmp_path)
    assert manifest["capture"]["primary_missing"]
    assert all(s["role"] != "primary_trigger" for s in manifest["black_box_snapshots"])


def test_blocked_disk_and_backlog_do_not_hold_transport_open(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    _connect(machine)
    writing, release = threading.Event(), threading.Event()
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    recorder = machine.black_box_recorder

    def blocked(*args):
        writing.set()
        if not release.wait(4):
            pytest.fail("fault containment waited for disk")
        raise OSError("PRIVATE")

    monkeypatch.setattr(recorder, "_persist", blocked)
    try:
        machine._handle_mcu_unresponsive("no_mcu_frames")
        assert writing.wait(1) and machine._tx_paused and not machine._transport_ready and len(lost) == 1
        context = _controller(machine, tmp_path)._build_connection_loss_debug_bundle_context(lost[0])
        pending, _ = _bundle(context, tmp_path)
        assert pending["missing_files"][0]["error"] == "pending"
        for _ in range(4):
            recorder.write_snapshot({"reason": "busy"})
        with pytest.raises(RuntimeError, match="backlog full"):
            recorder.write_snapshot({"reason": "busy"})
    finally:
        release.set()
    assert recorder.writer.wait()
    failed, _ = _bundle(context, tmp_path)
    assert failed["missing_files"][0]["error"] == "failed"
    assert failed["capture"]["primary_missing"]


def test_stale_and_truncated_data_and_corrupt_primary(qapp, test_profile, tmp_path, monkeypatch):
    machine = _make_machine(qapp, test_profile, tmp_path)
    stale = time.monotonic_ns()
    machine._latest_status_sample = {"monotonic_ns": stale}
    machine._last_mcu_rx_monotonic_ns = machine._last_mcu_processed_rx_ns = stale
    machine._transport_ready_monotonic_ns = stale
    monkeypatch.setattr(qapp, "_labcraft_ui_heartbeat", {"last_stall": {"monotonic_ns": stale}}, raising=False)
    logs = deque([{"text": "PRIVATE", "monotonic_ns": stale}, {"text": "undated"}], maxlen=300)
    machine.log_reader = _reader(logs)
    _connect(machine)
    snap = machine._build_black_box_snapshot("mcu_unresponsive")
    gaps = snap["incident"]["gaps"]
    assert gaps["current_log_missing"] and gaps["validated_traffic_missing"]
    assert gaps["previous_ui_stall_excluded"] and snap["last_ui_stall"] is None
    assert snap["transport"]["latest_status"] is None
    assert snap["transport"]["response_observation"]["main_thread_frame_age_ms"] is None
    assert snap["mcu_log_history"]["excluded_older_or_undated"] == 2
    logs.extend({"text": "A" * 600, "monotonic_ns": time.monotonic_ns()} for _ in range(300))
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    machine._handle_mcu_unresponsive("no_mcu_frames")
    context = _controller(machine, tmp_path)._build_connection_loss_debug_bundle_context(lost[0])
    assert machine.black_box_recorder.writer.wait()
    path = Path(lost[0]["black_box_log_path"])
    body = json.loads(path.read_bytes())
    assert body["incident"]["gaps"]["current_log_truncated"]
    assert len(body["mcu_log_history"]["entries"]) == 256
    assert len(body["mcu_log_history"]["entries"][0]["text"]) == 512
    for key in ("session_id", "snapshot_id"):
        path.write_text(json.dumps(dict(body, **{key: "other"})))
        manifest, bodies = _bundle(context, tmp_path)
        assert not bodies and manifest["capture"]["primary_missing"]
    body["incident"]["connection"]["generation"] = "other"
    path.write_text(json.dumps(body))
    manifest, bodies = _bundle(context, tmp_path)
    assert not bodies and manifest["capture"]["primary_missing"]


def test_log_budgets_fail_without_replacing_history(tmp_path, monkeypatch):
    recorder = storage.HostBlackBoxRecorder(tmp_path)
    prior = tmp_path / "existing.json"
    prior.write_bytes(b"preserve")
    monkeypatch.setattr(storage, "MAX_LOG_BYTES", 8)
    recorder.write_snapshot({"reason": "reset_report"})
    assert recorder.writer.wait()
    assert recorder.snapshots[-1]["state"] == "failed"
    assert list(tmp_path.iterdir()) == [prior] and prior.read_bytes() == b"preserve"
    monkeypatch.setattr(storage, "MAX_RESET_LOG_BYTES", 8)
    with pytest.raises(OSError):
        storage.append_reset_entry(prior, {"boot_count": 2})
    assert prior.read_bytes() == b"preserve"


def test_serial_exception_and_bounded_export_history(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    reports = []
    machine.serial_connection_lost.connect(reports.append)
    for _ in range(10):
        _connect(machine)
        machine._on_serial_reader_stopped(machine.reader._reader_stop_info("exception", OSError("PRIVATE")))
        assert machine.black_box_recorder.writer.wait()
    assert len(reports) == 10
    context = _controller(machine, tmp_path)._build_connection_loss_debug_bundle_context(reports[-1])
    manifest, bodies = _bundle(context, tmp_path)
    assert len(bodies) == 8 and manifest["capture"]["older_snapshots_excluded"] == 2
    assert manifest["connection_loss"]["exception_type"] == "OSError"
    assert manifest["black_box_snapshots"][-1]["role"] == "primary_trigger"
    incident = bodies[reports[-1]["snapshot_id"]]["incident"]
    assert len(incident["previous_connections"]) == 8
    assert incident["history_possibly_truncated"] and incident["gaps"]["current_log_missing"]
    assert not incident["boot_counter_advanced"]
    # A copied path alone or an ID belonging to a different reader cannot identify a trigger.
    for other in (None, reports[-2]["snapshot_id"]):
        context["connection_loss_report"]["snapshot_id"] = other
        manifest, _ = _bundle(context, tmp_path)
        assert manifest["capture"]["primary_missing"]


def test_snapshot_limit_preserves_latest_observations(tmp_path, monkeypatch):
    recorder = storage.HostBlackBoxRecorder(tmp_path)
    monkeypatch.setattr(storage, "MAX_SNAPSHOT_BYTES", 2048)
    ticket = recorder.write_snapshot({"reason": "transport_fault", "trigger": {"command_number": 17},
                                      "status_history": [{"x": n} for n in range(500)]})
    assert recorder.writer.wait()
    data = Path(ticket["path"]).read_bytes()
    snapshot = json.loads(data)
    assert len(data) <= 2048 and snapshot["storage_truncated"]
    assert snapshot["trigger"]["command_number"] == 17
    assert [s["x"] for s in snapshot["status_history"]] == list(range(484, 500))


def test_missing_experiment_cannot_hide_received_pulse_counts(qapp, test_profile, tmp_path):
    machine = _make_machine(qapp, test_profile, tmp_path)
    _connect(machine)
    command = machine.command_queue.add_command("DISPENSE", 10, 0, 0)
    command.dispense_result = DispenseResult(7, command.command_number, 10, 6, 6, 6, 6,
                                             "boundary", "regulator")
    machine._pending_dispense = command

    def unavailable():
        raise RuntimeError("PRIVATE")

    machine.model.experiment_model = SimpleNamespace(get_execution_plan_snapshot=unavailable)
    incident = machine._build_black_box_snapshot("transport_fault")["incident"]
    assert incident["gaps"]["execution_missing"] and incident["gaps"]["calibration_reference_missing"]
    assert not incident["gaps"]["receipt_missing"]
    assert incident["execution"]["receipt"]["print_completed"] == 6
