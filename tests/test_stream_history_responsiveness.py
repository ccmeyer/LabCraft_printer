"""Stream startup with real canonical storage, Qt dispatch and a simulated serial port."""
import json
from pathlib import Path
from threading import Event, Thread, get_ident
from time import perf_counter

import pytest
from PySide6.QtCore import QObject, Qt, QTimer

import Machine_FreeRTOS as mfr
from CalibrationClasses.Model import BaseCalibrationProcess, CalibrationManager
from CalibrationHistoryLookup import HistoryJob, HistoryScan
from CalibrationRecordingReader import CalibrationRecordingReader
from CalibrationRecordingStore import CalibrationRecordingStore
from test_host_black_box_log import _make_machine
from test_mcu_reader_liveness import LiveSerial
from test_serial_reader import _frame
from test_stream_online_prior_lookup import _make_model, _write_online_stream_summary_run


def _history(model, start, end):
    store = model.calibration_memory_store
    store.ensure_initialized()
    path = model.experiment_model.calibration_file_path
    context = store.context_builder.build(model=model, calibration_file_path=path)
    recording = CalibrationRecordingStore(Path(path).parent)
    for index in range(start, end):
        session = f"session_{index:04d}"
        _write_online_stream_summary_run(store, run_id=session, context=context,
                                         learned_flow_start_offset_us=700 + index)
        summary_path = Path(store.get_run_paths(session)["run_summary_path"])
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        phase = "online_stream_calibration"
        run = recording.start_run(calibration_session_id=session, process_run_id="process_" + session,
                                  process_name="OnlineStreamCalibrationProcess", phase_name=phase,
                                  result_kind="calibration", identity=context)
        data = summary["process_results"][phase]
        recording.append_update(run, {"settings": data["latest_settings"], "result": data["latest_result"]})
        commit = recording.finalize_run(run, outcome="completed")
        summary["authoritative_refs"] = {
            "schema_name": "labcraft.calibration_memory.canonical_session_ref", "schema_version": 1,
            "experiment_dir": str(recording.experiment_dir), "calibration_session_id": session,
            "process_results": [{"result_id": commit.result.result_id,
                                 "result_sha256": commit.result.document["result_sha256"]}],
        }
        store.write_run_summary(session, summary)
    return dict(context=context, target_pulse_width_us=1500, target_print_pressure_psi=1.61)


def _read(model, stream):
    store = model.calibration_memory_store
    return HistoryScan(Event()).run(store.root_dir, store.aggregator.allow_legacy_fallback, stream, False)


def test_no_cross_request_reuse_after_damage_or_repair(tmp_path):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 2)
    store = model.calibration_memory_store
    reference = store.aggregator.get_best_online_stream_prior(**stream)
    assert reference and len(reference["source_run_ids"]) == 2
    assert _read(model, stream)[0] == reference
    root = Path(model.experiment_model.experiment_dir_path)
    for path in [root / "calibration_index.jsonl",
                 *[next(root.rglob(name)) for name in ("result.json", "updates.jsonl", "run_meta.json")]]:
        original = path.read_bytes()
        path.write_bytes(b"!" + original[1:])
        candidate, _, metrics = _read(model, stream)
        assert candidate == store.aggregator.get_best_online_stream_prior(**stream)
        assert candidate != reference and metrics["unusable"]
        assert metrics["index_reads"] == 1
        path.write_bytes(original)
        assert _read(model, stream)[0] == reference
    assert _read(model, dict(stream, target_print_pressure_psi=1.8))[0] is None


def _manager(model, monkeypatch):
    model.get_calibration_process_start_eligibility = lambda **kw: {
        "ok": True, "code": "mutable_design", "requires_execution_lock": False,
    }
    model.droplet_camera_model.get_image_size = lambda: (320, 320)
    model.machine_model.is_connected = lambda: True
    model.machine_model.get_target_print_pressure = lambda: 1.61
    manager = CalibrationManager(model)
    manager.get_pressure_scan_nozzle_center_image_position = lambda: (160, 80)
    manager.get_emergence_time = lambda: 3200
    manager._safe_get_stock_solution = lambda: "Water"
    manager._safe_get_printer_head_id = lambda: "PH-001"
    model.calibration_manager = manager
    starts, errors, settings = [], [], []
    monkeypatch.setattr(BaseCalibrationProcess, "start", lambda p: starts.append((p, get_ident())))
    manager.calibrationError.connect(errors.append)
    manager.changeSettingsRequested.connect(lambda *args: settings.append(args))
    return manager, starts, errors, settings


@pytest.mark.parametrize("action", [
    "accept", "stop", "disconnect", "switch", "head", "pressure", "session", "new_history", "failure",
    "policy", "mode", "offline",
])
def test_manager_waits_for_current_history(qapp, qtbot, tmp_path, monkeypatch, action):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 2)
    expected = model.calibration_memory_store.aggregator.get_best_online_stream_prior(**stream)
    cm, starts, errors, settings = _manager(model, monkeypatch)
    entered, release = Event(), Event()
    main = get_ident()
    validate = CalibrationRecordingStore.validate_run

    def blocked(directory):
        assert get_ident() != main
        entered.set()
        assert release.wait(10)
        if action == "failure":
            raise RuntimeError("injected lookup failure")
        return validate(directory)

    monkeypatch.setattr(CalibrationRecordingStore, "validate_run", blocked)
    try:
        assert cm.start_online_stream_calibration(), errors
        proc = cm.activeCalibration
        job = proc._prior_job
        assert job is not None, errors
        qtbot.waitUntil(entered.is_set, timeout=5000)
        assert not starts and not settings
        assert not cm.start_online_stream_calibration()
        if action == "stop":
            cm.stop()
        elif action == "disconnect":
            cm.interrupt_machine_workflow("machine_disconnected")
        elif action == "switch":
            cm.update_calibration_file_path(str(tmp_path / "other" / "calibration.json"))
        elif action == "head":
            cm._safe_get_printer_head_id = lambda: "different"
        elif action == "pressure":
            model.machine_model.get_target_print_pressure = lambda: 1.62
        elif action == "session":
            cm._calibration_history_revision += 1
        elif action == "new_history":
            _history(model, 2, 3)
        elif action == "policy":
            model.get_calibration_process_start_eligibility = lambda **kw: {
                "ok": True, "requires_diagnostic_confirmation": True,
            }
        elif action == "mode":
            model.calibration_memory_store.set_prior_application_mode("off")
        elif action == "offline":
            model.machine_model.is_connected = lambda: False
        if action in ("stop", "disconnect", "switch"):
            assert cm.activeCalibration is None
            assert job.cancelled.is_set()
            assert not job.future.done()
    finally:
        release.set()
    qtbot.waitUntil(job.future.done, timeout=5000)
    qtbot.waitUntil(lambda: bool(starts) or cm.activeCalibration is None, timeout=5000)
    assert not settings
    if action == "accept":
        assert starts == [(proc, main)] and not errors
        assert proc._prior_resolution["source_run_ids"] == expected["source_run_ids"]
        assert proc.priors["flow_start_offset_us"] == expected["flow_start_offset_us"]
        assert not model.calibration_memory_store.is_derived_memory_dirty()
    else:
        assert not starts
        assert cm._calibration_memory_online_stream_prior_candidate is None
    if action in ("failure", "stop"):
        monkeypatch.setattr(CalibrationRecordingStore, "validate_run", validate)
        assert cm.start_online_stream_calibration()
        qtbot.waitUntil(lambda: len(starts) == 1, timeout=5000)
        assert starts[0][0] is not proc
    cm.interrupt_machine_workflow("fixture_teardown")
    cm.shutdown()


def test_sequence_session_defers_dirty_history(qapp, tmp_path, monkeypatch):
    model = _make_model(tmp_path)
    _history(model, 0, 2)
    cm, _, _, _ = _manager(model, monkeypatch)
    cm._stream_calibration_sequence_state["status"] = "running"
    store = model.calibration_memory_store
    monkeypatch.setattr(store, "get_best_prior", lambda *a, **kw: pytest.fail("lookup ran synchronously"))
    cm.begin_session(model.experiment_model.calibration_file_path)
    assert cm._get_calibration_memory_prior_runtime()["lookup_skipped_reason"] == "history_pending"
    cm._stream_calibration_sequence_state["status"] = "idle"
    cm.shutdown()


@pytest.mark.parametrize("action", ["cancel", "edit"])
def test_advisory_refresh_discards_unpublished_results(qapp, qtbot, tmp_path, monkeypatch, action):
    model = _make_model(tmp_path)
    _history(model, 0, 2)
    store = model.calibration_memory_store
    cm, starts, errors, settings = _manager(model, monkeypatch)
    ready = []
    cm.historyReady.connect(ready.append)
    index = Path(store.aggregator.recommendation_index_path)
    before = index.read_bytes() if index.exists() else None
    assert cm.prepare_advisory_index()
    job = cm._advisory_job
    assert cm.prepare_advisory_index() and cm._advisory_job is job
    # Simulate a delayed Qt callback. Staging must leave the live index untouched.
    _, staged, _ = job.future.result(timeout=10)
    assert staged and store.needs_advisory_refresh()
    if action == "cancel":
        cm._cancel_advisory_lookup()
        assert job.cancelled.is_set() and not ready
    else:
        result = next(Path(model.experiment_model.experiment_dir_path).rglob("result.json"))
        original = result.read_bytes()
        result.write_bytes(b"!" + original[1:])
        qtbot.waitUntil(lambda: bool(ready))
        assert ready[-1] and cm._advisory_job is None
        result.write_bytes(original)
    assert (index.read_bytes() if index.exists() else None) == before
    assert store.needs_advisory_refresh() and not Path(staged.temp.name).exists()
    assert cm.prepare_advisory_index()
    qtbot.waitUntil(lambda: cm._advisory_job is None)
    assert ready[-1] == "" and index.is_file() and not store.needs_advisory_refresh()
    assert not starts and not settings and not errors
    cm.shutdown()


def test_history_profile_with_serial_traffic(qapp, qtbot, tmp_path, monkeypatch, test_profile):
    """Profile each scan on a growing history and verify the real parser/Qt delivery."""
    model = _make_model(tmp_path)
    store = model.calibration_memory_store
    owner = QObject()
    measurements = []
    totals = {}
    stall = Event()
    original_index = CalibrationRecordingReader._index_events
    original_validate = CalibrationRecordingStore.validate_run

    def index(reader):
        totals["index_reads"] += 1
        return original_index(reader)

    def validate(path):
        started = perf_counter()
        totals["validations"] += 1
        try:
            if stall.is_set():
                stall.clear()
                # Simulate a slow first file on storage for longer than the
                # production silence timeout, without slowing the Qt thread.
                Event().wait(3.0)
            return original_validate(path)
        finally:
            totals["validation_ms"] += (perf_counter() - started) * 1000

    monkeypatch.setattr(CalibrationRecordingReader, "_index_events", index)
    monkeypatch.setattr(CalibrationRecordingStore, "validate_run", validate)
    machine = _make_machine(qapp, test_profile, tmp_path)
    machine.ser = LiveSerial()
    machine._transport_ready = True
    machine._tx_paused = False
    lost = []
    machine.serial_connection_lost.connect(lost.append)
    reader = machine.reader = mfr.SerialReader(machine.ser)
    reader.status_received.connect(machine.update_status, Qt.QueuedConnection)
    packet = _frame(bytes([mfr.CMD_STATUS]))
    reader.start()

    def profile(size, condition, stream, lane):
        background = lane.startswith("worker")
        totals.update(index_reads=0, validations=0, validation_ms=0.)
        stop, sent, beats = Event(), [], []
        timer = QTimer()
        timer.setInterval(5)
        timer.timeout.connect(lambda: beats.append(perf_counter()))
        timer.start()
        watchdog = QTimer()
        watchdog.timeout.connect(machine._check_mcu_response_health)
        watchdog.start(100)
        before = reader.receive_snapshot()["frame_count"]

        def feed():
            while not stop.is_set():
                machine.ser.append_inbound(packet)
                sent.append(perf_counter())
                stop.wait(0.01)

        sender = Thread(target=feed)
        sender.start()
        try:
            qtbot.waitUntil(lambda: len(beats) >= 2, timeout=5000)
            dispatched = reader.receive_snapshot()["processed_count"]
            started = perf_counter()
            if background:
                finished = []
                def accept(job):
                    prior, staged, report = job.result()
                    if staged is not None:
                        assert job.current(store)
                        store.publish_advisory_index(staged)
                    finished.append((prior, report))

                job = HistoryJob(owner, store, accept, stream=stream, rebuild=lane == "worker_dirty")
                qtbot.waitUntil(lambda: bool(finished), timeout=20000)
                prior, report = finished[0]
                assert report["summary_reads"] == size
                assert totals["index_reads"] == int(bool(size))
            else:
                prior = store.aggregator.get_best_online_stream_prior(**stream)
                assert totals["index_reads"] == size
            ended = perf_counter()
            during = reader.receive_snapshot()["processed_count"] - dispatched
            beats.append(ended)
            assert totals["validations"] == size
            machine._check_mcu_response_health()
        finally:
            watchdog.stop()
            timer.stop()
            stop.set()
            sender.join(2)
        qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] >= before + len(sent), timeout=5000)
        state = reader.receive_snapshot()
        assert not lost and not state["delivery_failed"]
        assert machine._transport_ready and not machine._tx_paused
        assert state["frame_count"] == state["processed_count"] == before + len(sent)
        gap = max(y - x for x, y in zip(beats, beats[1:])) * 1000
        if background:
            assert gap < 500
            if ended - started > 0.1:
                assert any(started < beat < ended for beat in beats)
                assert during > 0
        measurements.append(dict(
            case=condition, lane=lane, summaries=size, during=during,
            elapsed_ms=(ended - started) * 1000, max_heartbeat_gap_ms=gap,
            received=state["frame_count"] - before, delivered=state["processed_count"] - before,
            **totals))
        return prior

    try:
        previous = 0
        for condition, size in (("empty", 0), ("representative", 16), ("growing", 48),
                                ("large", 96), ("damaged", 96)):
            stream = _history(model, previous, size)
            previous = size
            if condition == "damaged":
                root = Path(model.experiment_model.experiment_dir_path)
                next(root.rglob("updates.jsonl")).write_text("{}\n", encoding="utf-8")
            reference = profile(size, condition, stream, "first")
            assert profile(size, condition, stream, "warm") == reference
            result = profile(size, condition, stream, "worker")
            assert result == reference
            assert profile(size, condition, stream, "worker_dirty") == reference
            if condition == "large":
                stall.set()
                assert profile(size, condition, stream, "worker_slow") == reference
                assert measurements[-1]["elapsed_ms"] >= 3000
                assert measurements[-1]["during"] > 100
            assert len((result or {}).get("source_run_ids", [])) == size - int(condition == "damaged")
    finally:
        reader.request_stop()
        assert reader.wait(5000)
        (tmp_path / "stream_history_profile.json").write_text(json.dumps(measurements, indent=2), encoding="utf-8")
