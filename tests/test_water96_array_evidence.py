"""Exercise the attended array evidence path entirely against an isolated serial peer."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from hil_rack import capture_rack, machine
from rack_transfer_helpers import rack_app
from test_array_positioning import launch_for_stock
from test_execution_two_stock_workflow import _apply, _reload
from test_hil_rack_array import expected_frames, load_water, resume
from test_import_apply_transaction import import_water96
from tools import operator_print as printing
from tools.qualification.hil import water96_design, water96_pickup
from tools.qualification.hil.pass_capture import attach_capture
from tools.qualification.hil.water96_calibration import verify_saved
from tools.qualification.hil.water96_replay import replay_water96, verified_complete, verified_pause, verified_stop
from tools.qualification.hil.water96_scenario import Water96Scenario, verify_scenario


@pytest.mark.sil_lifecycle
def test_array_links_fresh_calibration_paused_credit_and_final_trace(
        rack_app, qtbot, tmp_path, experiment_model_factory, machine, fake_serial_main, request):
    stock = import_water96(rack_app, qtbot, tmp_path)
    source = rack_app[0].model.experiment_model
    # Model the receipt shape of an imager sweep with a disposable measurement.
    _apply(source, stock, 18.0, phase="sweep", pw_us=1800, pressure_psi=0.6)
    model, experiment = _reload(experiment_model_factory, source)
    active = experiment.get_execution_plan_snapshot()
    stock, = active.stocks
    controller = launch_for_stock(model, machine, stock)
    run = capture_rack(controller, fake_serial_main, tmp_path, request)
    run.mm.print_pulse_width = 1800
    run.head.target_droplet_volume = stock.effective_volume_nL
    load_water(run)
    directory = Path(experiment.experiment_dir_path)
    trace = tmp_path / printing.WATER_TRACE
    partial = trace.with_suffix(".partial")
    capture = attach_capture(controller, partial)
    request.addfinalizer(capture.close)
    owner = SimpleNamespace(trace_path=trace, experiments=directory.parent, existing=set())
    evidence = printing._ArrayEvidence(owner, capture)
    frame = tmp_path / "droplet.png"
    frame.write_bytes(b"test image")
    saved = verify_saved(directory, active.plan_id, stock.printer_head_id, 200)
    measured = dict(saved, head_id=stock.printer_head_id, plan_id=active.plan_id,
                    volume_ul=200, image_sha256=printing.digest(frame), simulated=False)
    with pytest.raises(ValueError, match="imager"):
        evidence.calibrated(dict(measured, image_sha256="0" * 64))
    with pytest.raises(ValueError, match="calibration"):
        evidence.calibrated(dict(measured, calibration_id="changed"))
    evidence.calibrated(measured)
    with pytest.raises(ValueError, match="before park"):
        evidence.recheck()
    with pytest.raises(ValueError, match="incomplete"):
        evidence.receipt(48)
    with pytest.raises(ValueError, match="credits"):
        verified_pause(experiment, active)
    controller.print_array(evap_plate_dock_confirmed=True)
    assert controller.get_array_run_state() == "running"
    while run.queue:
        pause = len(run.credits) == 47 and run.queue[0].command_type == "DISPENSE"
        run.retire(pause=pause, duplicate=run.queue[0].command_type == "DISPENSE")
        if pause:
            snapshot, count = verified_pause(experiment, active)
            assert count == 48
            assert verified_pause(experiment, active, 7) == (snapshot, count)
            with pytest.raises(ValueError, match="credits"):
                verified_pause(experiment, active, 49)
            check_stopped_copy(tmp_path, snapshot, active, count)
            with pytest.raises(ValueError, match="completion"):
                verified_complete(experiment, active)
            assert verified_pause(experiment, active) == (snapshot, count)
            expected = run.wire.writes + list(expected_frames([("RESUME", 0, 0, 0)]))
            resume(run, expected, first="queue", final_well=False)
    run.drain()
    assert verified_complete(experiment, active) == experiment.get_execution_plan_snapshot()
    qtbot.waitUntil(evidence.verify_array, timeout=30000)
    assert trace.exists() and not partial.exists()
    printed = dict(plan_id=active.plan_id, head_id=stock.printer_head_id, final_credits=96,
                   pauses=[dict(requested=48, actual=count)], stop_after=None)
    verify_scenario(Water96Scenario((48,)), printed, directory)
    with pytest.raises(ValueError, match="head mismatch"):
        verify_scenario(Water96Scenario((48,)), dict(printed, head_id="changed"), directory)
    with pytest.raises(ValueError, match="paused checkpoint"):
        evidence.receipt(47)
    receipt = evidence.receipt(48)
    assert receipt == dict(credits=96, total_droplets=480, pauses=1, resumes=1, trace_sha256=printing.digest(trace))
    assert printing.completed_experiment(directory.parent, set())["calibration_records"] == [saved["calibration_id"]]
    run.click()
    run.drain()
    run.inventory(False)
    evidence.recheck()
    replay = replay_water96(trace, directory, measured=measured)
    assert replay["paused_credits"] == 48 and replay["check"] == "water96-array-v1"
    with pytest.raises(ValueError, match="admitted imager"):
        replay_water96(trace, directory, measured=dict(measured, plan_sha256="0" * 64))
    rows = [json.loads(line) for line in trace.read_bytes().splitlines()]
    altered = tmp_path / "altered.jsonl"

    def reject(message):
        with altered.open("w") as stream:
            for index, row in enumerate(rows):
                stream.write(json.dumps(dict(row, index=index)) + "\n")
        with pytest.raises(ValueError, match=message):
            replay_water96(altered, directory, measured=measured)

    pause, resumed = [i for i, row in enumerate(rows) if row["kind"] == "control"]
    original = rows
    rows = [row for row in original if row["kind"] != "control"]
    early = next(i for i, row in enumerate(rows) if row["kind"] == "credit") + 1
    rows[early:early] = [original[pause], original[resumed]]
    reject("while paused")
    rows = original
    rows[pause], rows[resumed] = rows[resumed], rows[pause]
    reject("Pause then Resume")
    rows[pause], rows[resumed] = rows[resumed], rows[pause]
    rows.insert(-2, rows.pop(resumed))
    reject("while paused")
    rows.insert(resumed, rows.pop(-3))
    first = next(row for row in rows if row["kind"] == "credit")
    first["well"] = "A2"
    reject("well order")
    evidence.trace = altered
    with pytest.raises(ValueError, match="changed before park"):
        evidence.recheck()


@pytest.mark.parametrize("calibration", [False, True])
def test_shutdown_records_one_receipt_even_on_repeated_quit(qapp, monkeypatch, calibration):
    class App(QObject):
        aboutToQuit = Signal()

    app = App()
    stages = []

    def owner():
        return False

    owner.calibration = calibration
    owner.dispatch_guard = lambda app: owner
    owner.record_pickup = lambda stage, guard, **fields: stages.append(stage)
    board = SimpleNamespace(restrict_to_pickup=lambda *a, **k: None, pickup_evidence=lambda: {"failure": None})
    components = SimpleNamespace(machine=board, view=object())
    monkeypatch.setattr(water96_design, "install_water96", lambda view: None)
    monkeypatch.setattr(water96_pickup, "install_pickup", lambda a, c, s, o, record, **kw: record("complete"))
    printing.watch_app_session(app, components, owner)
    app.aboutToQuit.emit()
    app.aboutToQuit.emit()
    assert stages == ["complete"]


def test_attended_array_stops_with_partial_trace(qapp, tmp_path, monkeypatch, machine):
    class App(QObject):
        aboutToQuit = Signal()

    app = App()
    recorded = []
    trace = tmp_path / printing.WATER_TRACE

    def admitted():
        return False

    admitted.calibration = admitted.printing = True
    admitted.trace_path = trace
    admitted.dispatch_guard = lambda app: admitted
    admitted.record_pickup = lambda stage, guard, **fields: recorded.append((stage, fields))
    components = SimpleNamespace(machine=machine, controller=SimpleNamespace(machine=machine), view=object())

    def restrict(stop, *, calibration, printing):
        assert stop is admitted and calibration and printing

    def start(app, context, setup, owner, record, *, calibration, printing):
        assert owner is admitted and calibration and printing
        assert machine._dispense_capture and trace.with_suffix(".partial").is_file()
        with pytest.raises(ValueError, match="No verified imager"):
            owner.verify_array()
        with pytest.raises(ValueError, match="incomplete"):
            record("printed", paused_credits=48)
        record("failed", reason="Stopped during calibration")

    monkeypatch.setattr(machine, "restrict_to_pickup", restrict)
    monkeypatch.setattr(machine, "pickup_evidence", lambda: {"failure": "Interrupted"})
    monkeypatch.setattr(water96_design, "install_water96", lambda view: None)
    monkeypatch.setattr(water96_pickup, "install_pickup", start)
    printing.watch_app_session(app, components, admitted)
    app.aboutToQuit.emit()
    (stage, fields), = recorded
    assert stage == "failed" and fields["reason"] == "Stopped during calibration"
    # This minimal child has no model. Missing telemetry must never mask the stop.
    assert fields["observed"]["unavailable"] and fields["observed"]["observed_at_s"] > 0
    assert machine._dispense_capture is None
    assert trace.with_suffix(".partial").is_file() and not trace.exists()


def check_stopped_copy(tmp_path, snapshot, active, count):
    from ExecutionResumeStore import discard_pending_intents, save_execution_resume

    _, doc, progress = snapshot.decode()
    copy = SimpleNamespace(execution_plan_file_path=tmp_path / "plan-copy.json",
                           execution_resume_file_path=tmp_path / "resume-copy.json",
                           progress_file_path=tmp_path / "progress-copy.json")
    copy.execution_plan_file_path.write_bytes(snapshot.plan)
    copy.progress_file_path.write_bytes(snapshot.progress)
    copy.execution_resume_file_path.write_bytes(snapshot.resume)
    if doc.intents:
        with pytest.raises(ValueError, match="Pending"):
            verified_stop(copy, active, count)
    stopped = discard_pending_intents(doc, [i.intent_id for i in doc.intents], progress_wells=progress)
    save_execution_resume(copy.execution_resume_file_path, stopped)
    saved, actual = verified_stop(copy, active, count)
    assert actual == count and saved.progress == snapshot.progress
    assert verified_stop(copy, active, count) == (saved, count)
