"""HIL-6C failure boundaries. Only modify disposable experiments."""
from pathlib import Path
import shutil

import pytest

from ExecutionArtifactPolicy import inspect_execution_artifacts
from ExecutionPlan import ExecutionPlanState
from Model import Model
from test_execution_dispense_recovery import _interrupted
from test_execution_pass_start_cache import _configure_design, _prepared_execution
from test_execution_recalibration import _commit, _review, _started
from test_execution_two_stock_workflow import _apply, _files, _reload
from test_stream_history_responsiveness import _history, _make_model, _manager


def test_active_first_intent_cannot_be_recreated_from_zero_progress(experiment_model_factory, tmp_path):
    _, em, stock, wid = _interrupted(experiment_model_factory)
    before = _files(em)
    original = em.get_authoritative_execution_bundle()
    assert original.plan.state is ExecutionPlanState.ACTIVE
    assert original.resume.intents[0].dispense.result.print_completed == 6
    dest = tmp_path / "incomplete"
    shutil.copytree(em.experiment_dir_path, dest, ignore=shutil.ignore_patterns("execution_resume.json"))
    model = experiment_model_factory()
    saved = model.experiment_model
    bundle = saved.load_experiment(str(dest / "experiment_design.json"), str(dest))
    assert bundle.valid and bundle.eligibility.status == "blocked_missing_checkpoint"
    assert not bundle.eligibility.can_activate_runtime and not bundle.eligibility.can_start_hardware
    report = saved.execution_recovery_report()
    row, = [r for r in report["deliveries"] if (r["well"], r["stock"]) == (wid, stock.stock_id)]
    assert row["saved"] == 0 and row["state"] == "uncertain"
    assert row["outstanding"] is row["credited"] is row["after_review"] is None
    for activate in (model.load_authoritative_execution_runtime, saved.ensure_execution_resume_checkpoint):
        with pytest.raises(RuntimeError):
            activate()
    assert not (dest / "execution_resume.json").exists()
    assert before == _files(em)


@pytest.mark.parametrize("calibrate", [False, True])
def test_legitimate_first_activation(experiment_model_factory, calibrate):
    _, em, plan, stock, _ = _prepared_execution(experiment_model_factory)
    assert not Path(em.execution_resume_file_path).exists()
    if calibrate:
        _apply(em, stock, 10.0)
    model, loaded = _reload(experiment_model_factory, em)
    model.require_array_projection()
    assert loaded.get_execution_resume_eligibility()["can_start_hardware"]
    assert loaded.get_authoritative_execution_bundle().resume.plan_id == plan.plan_id


@pytest.mark.parametrize("damage", ["none", "truncate", "replace", "remove"])
def test_rollback_validates_predecessors_before_retry(experiment_model_factory, monkeypatch, damage):
    em, stock, _ = _started(experiment_model_factory)
    _, payload = _review(em, stock, 20.0)
    revision = sorted(Path(em.execution_plan_revisions_dir_path).glob("revision_*.json"))[0]
    before = _files(em)
    export = em._write_execution_plan_exports

    def interrupted(*args):
        export(*args)
        if damage == "truncate":
            revision.write_bytes(revision.read_bytes()[:-8])
        elif damage == "replace":
            other = revision.with_suffix(".copy")
            other.write_bytes(revision.read_bytes())
            other.replace(revision)
        elif damage == "remove":
            revision.rename(revision.with_suffix(".missing"))
        raise OSError("synthetic export error")

    with monkeypatch.context() as patch:
        patch.setattr(em, "_write_execution_plan_exports", interrupted)
        with pytest.raises(RuntimeError, match="synthetic export error"):
            _commit(em, stock, payload)
    if damage == "none":
        assert _files(em) == before
        _commit(em, stock, payload)
        _, loaded = _reload(experiment_model_factory, em)
        assert len(loaded.get_execution_plan_snapshot().calibration_boundaries) == 1
    else:
        restored = _files(em)
        assert em.get_execution_plan_sync_error() and not em.is_authoritative_execution_runtime_active()
        with pytest.raises(RuntimeError):
            _commit(em, stock, payload)
        assert _files(em) == restored


@pytest.mark.parametrize("advisory", [False, True])
@pytest.mark.parametrize("damage", [False, True])
def test_recording_change_during_qt_delivery(qapp, tmp_path, monkeypatch, advisory, damage):
    model = _make_model(tmp_path)
    _history(model, 0, 2)
    cm, starts, errors, settings = _manager(model, monkeypatch)
    store = model.calibration_memory_store
    index = Path(store.aggregator.recommendation_index_path)
    before = index.read_bytes() if index.exists() else None
    try:
        if advisory:
            assert cm.prepare_advisory_index()
            job = cm._advisory_job
        else:
            assert cm.start_online_stream_calibration(), errors
            job = cm.activeCalibration._prior_job
        job.timer.stop()
        job.future.result(timeout=10)
        job._poll()
        job.recheck.result(timeout=10)
        if damage:
            path = next(Path(model.experiment_model.experiment_dir_path).rglob("result.json"))
            assert path in job.scan.inputs
            path.write_bytes(b"{")
        job._poll()
        assert not settings and len(starts) == int(not advisory and not damage)
        if damage:
            assert (index.read_bytes() if index.exists() else None) == before
            assert store.needs_advisory_refresh()
        elif advisory:
            assert not store.needs_advisory_refresh()
    finally:
        cm.interrupt_machine_workflow("fixture_teardown")
        cm.shutdown()


@pytest.mark.parametrize("orphan", ["execution_resume.json", "execution_resume.conflict.json"])
def test_orphan_checkpoint_protects_draft(experiment_model_factory, orphan):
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
    assert before == _files(em) and (directory / orphan).read_bytes() == b"{"
    assert not (directory / "execution_plan.json").exists()
