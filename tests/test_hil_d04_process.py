"""Use real process IDs, an isolated Qt worker, a fake port and a disposable development store."""

from contextlib import closing
import multiprocessing
import os
import sqlite3
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from test_hil_d04_application import ThreadPeer, ThreadPort, answer
from test_hil_d04_development import Journey, configured, prepare
from test_hil_d04_qualification import Bench, archive, contact, image
from tools import pi_hil_session as hil
from tools.qualification.hil import d04_attended, d04_channel as channel, d04_development
from tools.qualification.hil import d04_geometry, exit_evidence, inhibited


class Events:
    def waitUntil(self, predicate, *, timeout):
        from PySide6.QtWidgets import QApplication
        until = monotonic() + timeout / 1000
        while not predicate():
            if monotonic() > until:
                raise TimeoutError("Qt delivery")
            QApplication.processEvents()
            sleep(.002)


def run_child(pipe, status, folder, image_build, interrupt, feedback):
    from PySide6.QtWidgets import QApplication
    from Model import ExperimentModel
    from tools.qualification.hil.d04_link import UART_PROFILE

    qt = QApplication.instance() or QApplication([])
    exit_evidence.BUILD = image_build
    # Only the Pi boot and time source are simulated. The OS identifies the parent.
    inhibited.hil = SimpleNamespace(hil_clock=monotonic, hil_boot_id=lambda: "mock-host")
    if feedback:
        import Machine_FreeRTOS as mcu
        from hil_water_port import WaterPort
        from test_hil_d04_feedback import feedback_peer
        port = WaterPort()
    else:
        port = ThreadPort()
    with pipe, d04_development.bootstrap(status, folder, serial_factory=port.open_fake) as app:
        identity = prepare(app)
        pending = app.context.paths.metadata_root / "rack-transfer.pending"
        if feedback:
            peer = feedback_peer(app, folder)
        else:
            run = Journey(app)
            peer = run.peer = ThreadPeer(run, app.profile, app.geometry, folder, threaded_port=port)
            peer.qtbot = Events()
        channel.send(pipe, "ready", dict(identity=identity, geometry=app.geometry))
        request = channel.receive(pipe, "claim")
        grant, result = request["grant"], request["result"]
        with closing(sqlite3.connect(request["uri"], uri=True, timeout=.25)) as db:
            worker = d04_attended.Worker(db, grant, result, request["token"], peer.capture, lambda: None)

            def confirm(prompt, pump=None):
                if interrupt and prompt["stage"] == "open":
                    assert pending.exists() and len(port.writes) == 12
                    os._exit(29)
                if feedback:
                    return channel.ask(pipe, prompt, service=pump)

                def service():
                    worker.check()
                    qt.processEvents()
                    if prompt["stage"] != "fixture":
                        # The fake peer is otherwise silent until the next test action.
                        peer.sample()
                        peer.capture.check()
                return channel.ask(pipe, prompt, service=service if "reviewer" in grant else None)

            def reopen():
                em = ExperimentModel(prof=UART_PROFILE)
                em.experiment_dir_path = str(app.folder / "experiments" / "reopen")
                em.update_all_paths()
                return SimpleNamespace(experiment_model=em)

            try:
                if feedback:
                    recording = channel.run_water(pipe, worker, peer, grant, result, confirm)
                    if recording is None:
                        assert not port.is_open and not peer.link.reader.isRunning()
                        assert worker.writes == len(port.writes)
                        assert not any(frame[2] in (mcu.GOODBYE, mcu.CMD_MAP["GRIPPER_OFF"])
                                       for frame in port.writes)
                        return
                else:
                    worker.connect(peer, grant, result, app, confirm)
                    recording = peer.exercise(peer.qtbot, reopen)
                assert not port.is_open and not pending.exists()
                channel.complete(pipe, worker, result, recording, port.sent if feedback else peer.sent)
            except BaseException as exc:
                if port.writes:
                    peer.link.quiesce(exc)
                raise
    qt.processEvents()


@pytest.mark.parametrize("interrupt", [False, True])
def test_bound_worker(configured, image, tmp_path, interrupt):
    exercise_worker(configured, image, tmp_path, interrupt, answer)


@pytest.mark.parametrize("interrupt", [False, True])
def test_feedback_worker(configured, image, tmp_path, interrupt):
    exercise_worker(configured, image, tmp_path, interrupt, answer, feedback=True)


def exercise_worker(configured, image, tmp_path, interrupt, confirm, *, expect_stop=False, feedback=False,
                    port_idle=None, inspected=False):
    """Run only against a disposable development store and the in-memory peer."""
    from pathlib import Path

    folder = tmp_path / "evidence"
    folder.mkdir()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=run_child, args=(child, configured, folder, exit_evidence.BUILD, interrupt, feedback))
    process.start()
    child.close()
    try:
        ready = channel.receive(parent, "ready", timeout=60)
        geometry = d04_geometry.Geometry(**channel.freeze(ready["geometry"]))
        selected = configured["pi"]["development_machine_data"]["selected"]
        assert geometry.machine_uuid == selected["machine_uuid"] and geometry.store_id == selected["store_id"]
        supervisor = channel.Supervisor(process, parent, confirm, port_idle=port_idle)
        trial = d04_attended.Supervised(geometry, clock=monotonic, supervisor=supervisor, development=ready["identity"])
        bench = Bench(image, geometry)
        bench.contact_owner = contact
        bench.safe_to_reset = lambda: supervisor.completed and process.exitcode == 0
        bench.quiesce = lambda reason: process.join(5)
        journal = trial.run(bench)
        report = journal["report"]
        with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
            row, = db.execute("SELECT parent,worker,state FROM inhibited_work_v1")
            assert row[:2] == (os.getpid(), process.pid) and row[0] != row[1]
            assert not db.execute("SELECT * FROM dfu_permits").fetchall()
        markers = list(Path(selected["path"]).glob("machines/*/metadata/rack-transfer.pending"))
        if port_idle is not None and not interrupt:
            assert process.exitcode == 0 and not supervisor.completed, report
            assert report["status"] == "failed" and not report["admitted"] and "service" not in report
            assert "Operator stopped" in report["stop"] and row[2] in ("stopped", "interrupted"), report
            assert report["recovery"]["verified"] is inspected and ("restore" in bench.calls) is inspected
            assert ("inspection" in report) is inspected
            if inspected:
                assert journal["state"] == "closed" and row[2] == "interrupted"
                assert [r["stage"] for r in journal["requests"]] == ["candidate", "restore"]
                hil.hil_require_idle(trial.folder)
            else:
                assert journal["state"] == "recovery-required"
                with pytest.raises(hil.HilMachineBusy):
                    hil.hil_require_idle(trial.folder)
            from shutil import copyfile
            copyfile(trial.folder / "sessions.sqlite", tmp_path / "stopped.sqlite")
        elif expect_stop:
            assert not interrupt and row[2] == "claimed" and journal["report"]["status"] == "failed"
            assert "restore" not in bench.calls and "service" not in report
            with pytest.raises(hil.HilMachineBusy):
                hil.hil_require_idle(trial.folder)
        elif interrupt:
            assert process.exitcode == 29 and len(markers) == 1 and row[2] == "claimed", report
            with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
                with closing(sqlite3.connect(tmp_path / "interrupted.sqlite")) as copy:
                    db.backup(copy)
            assert journal["state"] == "recovery-required" and report["status"] == "failed"
            assert "restore" not in bench.calls and "service" not in report
            with pytest.raises(hil.HilMachineBusy):
                hil.hil_require_idle(trial.folder)
        else:
            assert journal["state"] == "closed" and report["status"] == "passed", report["stop"]
            assert report["recovery"]["verified"] and row[2] == "complete" and not markers
            assert process.exitcode == 0 and not report["admitted"]
            archive(trial, journal, tmp_path)
            hil.hil_require_idle(trial.folder)
        return journal, row
    finally:
        parent.close()
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join(5)
        assert not process.is_alive()
        process.close()
