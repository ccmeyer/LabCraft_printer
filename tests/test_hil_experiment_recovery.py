"""HIL-6C. Disposable saved plates, simulated restart and calibration worker handoff."""

import json
from pathlib import Path
import shutil

import pytest

from ExecutionArtifactPolicy import inspect_execution_artifacts
from ExecutionPlan import ExecutionPlanState
from Model import Model
from test_authoritative_execution_load import _attach_test_rack
from test_editable_copy_isolation import _copy, open_editor
from test_execution_dispense_recovery import _interrupted, _open
from test_execution_pass_start_cache import _configure_design, _prepared_execution
from test_execution_recalibration import _commit, _review, _started
from test_execution_two_stock_workflow import _files, _reload
from test_stream_history_responsiveness import _history, _make_model, _manager, _read


def test_first_interrupted_well_without_checkpoint(experiment_model_factory, tmp_path):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    source = _files(em)
    original = em.get_authoritative_execution_bundle()
    assert original.plan.state is ExecutionPlanState.ACTIVE
    pending, = original.resume.intents
    assert pending.dispense.result.print_completed == pending.dispense.result.refuel_completed == 6
    assert not original.eligibility.can_activate_runtime
    # Reconstruct a partial backup without touching the original folder.
    dest = tmp_path / "partial-restore"
    shutil.copytree(em.experiment_dir_path, dest, ignore=shutil.ignore_patterns("execution_resume.json"))
    model = experiment_model_factory()
    saved = model.experiment_model
    bundle = saved.load_experiment(str(dest / "experiment_design.json"), str(dest))
    assert source == _files(em)
    assert bundle.valid and bundle.eligibility.status == "blocked_missing_checkpoint"
    assert not bundle.eligibility.can_activate_runtime and not bundle.eligibility.can_start_hardware
    report = saved.execution_recovery_report()
    row, = [r for r in report["deliveries"] if (r["well"], r["stock"]) == (wid, stock.stock_id)]
    assert row["saved"] == 0 and row["state"] == "uncertain"
    assert row["outstanding"] is row["credited"] is None
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    assert not (dest / "execution_resume.json").exists()
    assert source == _files(em)


@pytest.mark.parametrize("damage", [False, True])
def test_prior_revision_changed_during_calibration_rollback(experiment_model_factory, monkeypatch, damage):
    em, stock, _ = _started(experiment_model_factory)
    _, payload = _review(em, stock, 20.0)
    revision = sorted(Path(em.execution_plan_revisions_dir_path).glob("revision_*.json"))[0]
    before = _files(em)
    export = em._write_execution_plan_exports
    damaged = revision.read_bytes()[:-8]

    def interrupted(*args):
        export(*args)
        if damage:
            revision.write_bytes(damaged)
        raise OSError("synthetic export error after unrelated revision damage")

    with monkeypatch.context() as patch:
        patch.setattr(em, "_write_execution_plan_exports", interrupted)
        with pytest.raises(RuntimeError, match="synthetic export error"):
            _commit(em, stock, payload)
    if not damage:
        assert _files(em) == before
        _commit(em, stock, payload)
        _, loaded = _reload(experiment_model_factory, em)
        assert len(loaded.get_execution_plan_snapshot().calibration_boundaries) == 1
        return
    assert revision.read_bytes() == damaged
    restored = _files(em)
    assert em.get_execution_plan_sync_error() and not em.is_authoritative_execution_runtime_active()
    with pytest.raises(RuntimeError):
        _commit(em, stock, payload)
    assert _files(em) == restored


@pytest.mark.parametrize("damage", [False, True])
def test_history_edit_between_worker_and_qt(qapp, tmp_path, monkeypatch, damage):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 2)
    expected = _read(model, stream)[0]
    assert len(expected["source_run_ids"]) == 2
    cm, starts, errors, settings = _manager(model, monkeypatch)
    try:
        assert cm.start_online_stream_calibration(), errors
        proc = cm.activeCalibration
        job = proc._prior_job
        # Schedule each of the two normal UI timer callbacks deterministically.
        job.timer.stop()
        job.future.result(timeout=10)
        job._poll()
        job.recheck.result(timeout=10)
        if damage:
            path = next(Path(model.experiment_model.experiment_dir_path).rglob("result.json"))
            assert path in job.scan.inputs
            path.write_bytes(b"{")
            assert _read(model, stream)[0] != expected
        job._poll()
        assert not settings
        if damage:
            assert not starts and errors
        else:
            assert len(starts) == 1 and not errors
            assert proc._prior_resolution["source_run_ids"] == expected["source_run_ids"]
    finally:
        cm.interrupt_machine_workflow("fixture_teardown")
        cm.shutdown()


@pytest.mark.parametrize("orphan", ["execution_resume.json", "execution_resume.conflict.json"])
def test_orphan_checkpoint_prevents_finalization(experiment_model_factory, orphan):
    model = experiment_model_factory()
    em = model.experiment_model
    _configure_design(em)
    directory = Path(em.experiment_dir_path)
    (directory / orphan).write_bytes(b"{")
    before = _files(em)
    policy = inspect_execution_artifacts(directory)
    assert not policy.can_reset_array_progress and not policy.can_clear_progress
    with pytest.raises(RuntimeError):
        Model.load_experiment_from_model(model, load_progress=False, finalize_execution_plan=True)
    assert _files(em) == before


def test_first_activation_of_untouched_prepared_plate(experiment_model_factory):
    _, em, plan, _, _ = _prepared_execution(experiment_model_factory)
    assert plan.state is ExecutionPlanState.PREPARED
    assert not Path(em.execution_resume_file_path).exists()
    model, loaded = _reload(experiment_model_factory, em)
    model.require_array_projection()
    assert loaded.get_execution_resume_eligibility()["can_start_hardware"]
    assert loaded.get_authoritative_execution_bundle().resume.plan_id == plan.plan_id


def test_copy_after_interrupted_review_and_head_change(
        experiment_model_factory, monkeypatch, tmp_path, qapp, open_editor):
    _, em, stock, wid = _interrupted(experiment_model_factory)

    def stop(_):
        raise OSError("synthetic interruption before checkpoint replacement")

    with monkeypatch.context() as patch:
        patch.setattr(em, "_write_authoritative_transition_resume", stop)
        with pytest.raises(OSError, match="synthetic interruption"):
            em.review_interrupted_dispense(lambda _: True)
    _, em = _open(experiment_model_factory, em)
    assert em.review_interrupted_dispense(lambda _: True)
    _, em = _reload(experiment_model_factory, em)
    _, payload = _review(em, stock, 20.0, replacement=True, suspect=(wid,))
    _commit(em, stock, payload)
    model, em = _reload(experiment_model_factory, em)
    report = em.execution_recovery_report()
    decision, = report["decisions"]
    assert decision["credited_total"] == 6
    row, = [r for r in report["deliveries"] if r["suspect"]]
    assert (row["well"], row["head"], row["outstanding"]) == (wid, "replacement", 2)
    assert row["credited_segments"] == [{"count": 6, "volume_nL": 10}]
    _attach_test_rack(model)
    before = _files(em)
    editor = open_editor(model)
    draft = tmp_path / "Separate"
    _copy(qapp, editor, draft)
    editor.close()
    assert _files(em) == before and em.execution_recovery_report() == report
    assert json.loads((draft / "progress.json").read_bytes()) == {}
    assert not list(draft.glob("execution_*"))
    assert not (draft / "calibration_boundaries.csv").exists()
    assert not editor.model.applied_imaging_calibrations["records"]
    with pytest.raises(RuntimeError, match="different experiment"):
        em.create_progress_file(str(draft / "progress.json"))
    assert json.loads((draft / "progress.json").read_bytes()) == {}


@pytest.mark.parametrize("step", [
    "_write_authoritative_calibration_document",
    "_persist_authoritative_calibration_immutable_revision",
    "_write_authoritative_calibration_current_plan",
    "_write_authoritative_calibration_progress",
    "_write_authoritative_calibration_resume",
    "_write_execution_plan_exports",
])
def test_restart_at_each_calibration_write(experiment_model_factory, tmp_path, monkeypatch, step):
    em, stock, wid = _started(experiment_model_factory)
    before = em.get_execution_plan_snapshot()
    _, payload = _review(em, stock, 20.0, replacement=True, suspect=(wid,))
    dest = tmp_path / "at-write"
    write = getattr(em, step)

    def capture(*args, **kwargs):
        result = write(*args, **kwargs)
        # Preserve the exact intermediate files. A process exit would skip rollback.
        shutil.copytree(em.experiment_dir_path, dest)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(em, step, capture)
        _commit(em, stock, payload)
    after = em.get_execution_plan_snapshot()
    assert after.plan_revision == before.plan_revision + 1
    model = experiment_model_factory()
    reopened = model.experiment_model
    disk = {p.name: p.read_bytes() for p in dest.glob("*.json")}
    bundle = reopened.load_experiment(str(dest / "experiment_design.json"), str(dest))
    if step not in ("_write_authoritative_calibration_resume", "_write_execution_plan_exports"):
        assert not bundle.eligibility.can_activate_runtime
        with pytest.raises(RuntimeError):
            model.load_authoritative_execution_runtime()
        assert {p.name: p.read_bytes() for p in dest.glob("*.json")} == disk
        return
    assert bundle.valid and bundle.plan == after and bundle.eligibility.can_activate_runtime
    model.load_authoritative_execution_runtime()
    model.require_array_projection()
    report = reopened.execution_recovery_report()
    row, = [r for r in report["deliveries"] if r["suspect"]]
    assert row["well"] == wid and row["outstanding"] == 0
    assert row["credited_segments"] == [{"count": row["target"], "volume_nL": 10}]
    for name in ("key_file_path", "concentration_key_file_path"):
        assert Path(getattr(reopened, name)).read_bytes() == Path(getattr(em, name)).read_bytes()
    assert Path(reopened._boundary_export_path()).read_bytes() == Path(em._boundary_export_path()).read_bytes()
