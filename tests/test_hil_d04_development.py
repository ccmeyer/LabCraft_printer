"""D04 with real development data services and an in-memory printer."""

from contextlib import closing
from copy import deepcopy
import json
import sqlite3
from pathlib import Path

import pytest

from hil_rack import RackRun
from test_execution_two_stock_workflow import _apply
from test_hil_d04_application import ThreadPeer, ThreadPort, answer
from test_hil_d04_qualification import Bench, archive, clock, contact, image, inputs
import test_machine_data_transactions as transactions
from tests.machine_data_migration_helpers import FIXTURE_RULES, PRESETS, write_wrapper
from MachineDataDevelopment import DevelopmentStoreError, prepare_development_store
from tools import pi_hil_session as hil
from tools.qualification.hil import d04_attended as service, d04_development as development


@pytest.fixture
def configured(tmp_path, monkeypatch, request):
    def source(path, **options):
        # The original source is synthetic and unactivated. All subsequent
        # authorization, migration, activation and store checks are real.
        fixture = getattr(request, "param", None) or inputs()[0]
        locations = json.loads((PRESETS / "Locations.json").read_bytes())
        locations["camera"] = FIXTURE_RULES["custom_camera"]
        locations.update(fixture["locations"])
        plates = json.loads((PRESETS / "Plates.json").read_bytes())
        for plate in plates:
            if plate["name"] == fixture["plate"][0]["name"]:
                plate.update(fixture["plate"][0])
        return write_wrapper(path, **options, extra_files={
            "Locations.json": json.dumps(locations), "Plates.json": json.dumps(plates)})

    with monkeypatch.context() as seed:
        seed.setattr(transactions, "write_wrapper", source)
        base, context = transactions._active_context(tmp_path / "seed")
    machine_uuid = context.paths.machine_uuid
    context.close()
    commit = "a" * 40
    store = prepare_development_store(base.root, tmp_path / "development", repo_root=development.REPO,
                                      operator="fixture", app_commit=commit)
    _, _, status = inputs()
    pi = status["pi"]
    pi["development_machine_data"]["selected"].update(
        machine_uuid=machine_uuid, store_id=store.store_id, path=str(store.root))
    pi["workflow_config"]["payload"].update(
        development_machine_data_root=str(store.root), development_store_id=store.store_id)
    status["local"]["head"] = pi["development_worktree"]["head"] = commit
    return status


def prepare(app):
    m = app.model
    em = m.experiment_model
    folder = m.experiments_root / "d04"
    folder.mkdir()
    em.experiment_dir_path = str(folder)
    em.update_all_paths()
    em.factors = []
    em.add_additive("Water", [1.0], "x", 10.0, forced_stock_conc=1.0)
    em.set_metadata(randomize_assignments=False, start_row=0, start_col=0, replicates=4,
                    target_reaction_volume_nL=100., final_reaction_volume_nL=100.,
                    printed_volume_tolerance_nL=0., fill_reagent_name="Diluent", fill_droplet_volume_nL=10.)
    assert em.optimize_stock_solutions()["best"]
    em.generate_experiment()
    em.save_experiment()
    m.load_experiment_from_model(load_progress=False, finalize_execution_plan=True)
    stock, = em.get_execution_plan_snapshot().stocks
    em.ensure_execution_resume_checkpoint()
    assert _apply(em, stock, 10., pw_us=1300, pressure_psi=0.6)["applied_imaging_calibration_recorded"]
    m.load_authoritative_execution_runtime()
    m.require_array_projection()
    m.rack_model.confirm_slot(0)
    head = m.rack_model.slots[0].printer_head
    assert head.get_current_volume() is None
    with pytest.raises(ValueError, match="Water load"):
        app.identity()
    head.set_absolute_volume(20.)
    return app.identity()


class Journey:
    inventory = RackRun.inventory
    queue = RackRun.queue

    def __init__(self, app):
        self.controller = app.controller
        self.board = app.board
        self.experiment = app.model.experiment_model
        self.mm = app.model.machine_model
        self.rack = app.model.rack_model
        self.head = self.rack.slots[0].printer_head
        self.pending = app.context.paths.metadata_root / "rack-transfer.pending"
        self.transfers = []
        self.rack.gripper_updated.connect(lambda: self.transfers.append(
            (self.last, self.position.copy(), self.rack.gripper_printer_head)))

    def click(self):
        if self.rack.gripper_printer_head:
            assert self.controller.drop_off_printer_head(0)
        else:
            assert self.controller.pick_up_printer_head(0)

    @property
    def credits(self):
        return [e.value for e in self.peer.trace.events if e.kind == "saved"]


@pytest.mark.parametrize("fault", [None, "fixture", "open", "loaded", "withdrawn", "lost", "changed"])
def test_development_session(configured, image, clock, qtbot, tmp_path, experiment_model_factory, fault):
    port = ThreadPort()
    folder = tmp_path / "session"
    folder.mkdir()
    with development.bootstrap(configured, folder, serial_factory=lambda *a, **kw: port) as app:
        identity = prepare(app)
        run = Journey(app)
        child = run.peer = ThreadPeer(run, app.profile, app.geometry, tmp_path, threaded_port=port)
        child.qtbot = qtbot
        bench = Bench(image, app.geometry)
        bench.peer = child
        bench.contact_owner = contact
        bench.app = lambda watch: child.exercise(qtbot, experiment_model_factory)
        prompts = []

        def ask(prompt):
            stage = prompt["stage"]
            prompts.append((stage, len(port.writes)))
            assert prompt["fixture"] == identity
            if fault == stage:
                if stage == "fixture":
                    return None
                if stage == "open":
                    return answer(dict(prompt, nonce="stale"))
                if stage == "loaded":
                    return dict(answer(prompt), operator="another")
                reply = answer(prompt)
                reply["checks"]["head_back_in_slot_1"] = False
                return reply
            if stage == "open" and fault == "lost":
                clock.now += 3
            if stage == "loaded" and fault == "changed":
                app.controller.saved_target_authorizer = object()
            return answer(prompt)

        trial = service.Attended(app.geometry, clock=lambda: clock.now, development=app, ask=ask)
        assert not app.controller.runtime_context.hardware_access_allowed
        assert not app.controller.runtime_context.updater_access_allowed
        assert app.controller._rack_storage().path == run.pending
        journal = trial.run(bench)
        report = journal["report"]
        if fault:
            if fault == "changed":
                app.controller.saved_target_authorizer = app.context.saved_target_authorizer
            stage = {"lost": "open", "changed": "loaded"}.get(fault, fault)
            assert report["status"] == "failed" and journal["state"] == "recovery-required", report
            assert prompts[-1] == (stage, len(port.writes))
            assert len(port.writes) == {"fixture": 0, "open": 12, "loaded": 17, "withdrawn": 48}[stage]
            assert len(run.credits) == (4 if stage == "withdrawn" else 0)
            assert run.pending.exists() == (stage == "open")
            assert not child.reader.isRunning() and "restore" not in bench.calls
            assert "service" not in report and not report["admitted"]
            with pytest.raises(hil.HilMachineBusy):
                hil.hil_require_idle(trial.folder)
            return
        assert report["status"] == "passed", (report["stop"], child.capture.collector.failure,
                                               len(port.writes), child.stage)
        assert not port.is_open and not child.reader.isRunning()
        assert len(run.credits) == 4 and not run.pending.exists()
        assert identity["head"] == run.head.printer_head_id
        assert len(run.transfers) == 2
        assert [s for s, _ in prompts] == ["fixture", "open", "loaded", "withdrawn"]
        assert prompts[0][1] == 0 and prompts[-1][1] == 48
        assert report["confirmations"]
        archive(trial, journal, tmp_path)
        hil.hil_require_idle(trial.folder)

    assert app.closed
    with pytest.raises(ValueError):
        app.check()
    with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
        service.verify_work(db, trial.grant, report, trial.recording)
        with closing(sqlite3.connect(":memory:")) as damaged:
            db.backup(damaged)
            damaged.execute("UPDATE d04_confirmation_v1 SET decision=NULL WHERE stage='open'")
            with pytest.raises(ValueError, match="Unconfirmed"):
                service.verify_work(damaged, trial.grant, report, trial.recording)


def test_bootstrap_refusals(configured, tmp_path, qapp):
    status = configured
    folder = tmp_path / "empty"
    folder.mkdir()
    root = Path(status["pi"]["development_machine_data"]["selected"]["path"])
    source = (root / "development_store.json").read_bytes()
    active = (root / "active_machine.json").read_bytes()
    for field in ("uuid", "store", "production", "detached", "pending", "fallback", "commit", "root"):
        altered = deepcopy(status)
        pi = altered["pi"]
        target = pi["development_machine_data"]["selected"]
        if field == "uuid":
            target["machine_uuid"] = "another"
        if field == "store":
            target["store_id"] = pi["workflow_config"]["payload"]["development_store_id"] = "changed"
        if field == "production":
            target["path"] = pi["workflow_config"]["payload"]["development_machine_data_root"] = str(tmp_path)
        if field == "detached":
            pi["development_worktree"]["detached"] = False
        if field == "pending":
            altered["blockers"].append("pending")
        if field == "fallback":
            pi["development_machine_data"]["selection_source"] = "discovered"
        if field == "commit":
            altered["local"]["head"] = "b" * 40
        if field == "root":
            target["path"] = pi["workflow_config"]["payload"]["development_machine_data_root"] = str(development.REPO)
        with pytest.raises((ValueError, DevelopmentStoreError)):
            with development.bootstrap(altered, folder, serial_factory=lambda *a, **kw: pytest.fail("opened")):
                pytest.fail(field)
        assert not any(folder.iterdir())
    assert (root / "development_store.json").read_bytes() == source
    assert (root / "active_machine.json").read_bytes() == active


@pytest.mark.parametrize("configured", [{"locations": {}, "plate": [
    next(p for p in json.loads((PRESETS / "Plates.json").read_bytes()) if p["default"])]}], indirect=True)
def test_mismatched_seats_stop_before_open(configured, tmp_path, qapp):
    folder = tmp_path / "different-seats"
    folder.mkdir()
    with development.bootstrap(configured, folder, serial_factory=lambda *a, **kw: pytest.fail("opened")) as app:
        with pytest.raises(ValueError, match="Different pickup and return seats"):
            prepare(app)
        assert not app.board.ser and not app.board.reader
