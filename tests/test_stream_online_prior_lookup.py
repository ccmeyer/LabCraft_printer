from __future__ import annotations

from tools.qualification.hil.d05_history import (
    make_model, write_online_stream_summary_run as _write_online_stream_summary_run,
)

from tests.calibration_test_utils import SignalStub, ensure_calibration_import_stubs


ensure_calibration_import_stubs()

from CalibrationClasses.Model import CalibrationManager


def _make_model(tmp_path):
    return make_model(tmp_path, SignalStub())


def test_store_returns_exact_condition_online_stream_prior(tmp_path):
    model = _make_model(tmp_path)
    store = model.calibration_memory_store
    context = store.context_builder.build(
        model=model,
        calibration_file_path=model.experiment_model.calibration_file_path,
    )
    _write_online_stream_summary_run(store, run_id="stream_run_01", context=context)

    prior = store.get_best_online_stream_prior(
        context,
        target_pulse_width_us=1500,
        target_print_pressure_psi=1.61,
    )

    assert prior["aggregation_level"] == "exact_pair"
    assert prior["pulse_match_type"] == "exact"
    assert prior["print_pressure_psi"] == 1.61
    assert prior["flow_start_offset_us"] == 700
    assert prior["tail_start_offset_us"] == 3950
    assert prior["source"] == "calibration_memory"
    assert prior["source_run_ids"] == ["stream_run_01"]


def test_store_prefers_learned_online_stream_timings_over_applied_seed_schedule(tmp_path):
    model = _make_model(tmp_path)
    store = model.calibration_memory_store
    context = store.context_builder.build(
        model=model,
        calibration_file_path=model.experiment_model.calibration_file_path,
    )
    _write_online_stream_summary_run(
        store,
        run_id="stream_run_01",
        context=context,
        applied_flow_start_offset_us=700,
        learned_flow_start_offset_us=850,
        applied_tail_start_offset_us=3950,
        learned_tail_start_offset_us=4100,
    )

    prior = store.get_best_online_stream_prior(
        context,
        target_pulse_width_us=1500,
        target_print_pressure_psi=1.61,
    )

    assert prior["flow_start_offset_us"] == 850
    assert prior["tail_start_offset_us"] == 4100


def test_store_does_not_reuse_online_stream_prior_across_pressure_mismatch(tmp_path):
    model = _make_model(tmp_path)
    store = model.calibration_memory_store
    context = store.context_builder.build(
        model=model,
        calibration_file_path=model.experiment_model.calibration_file_path,
    )
    _write_online_stream_summary_run(store, run_id="stream_run_01", context=context, pressure=1.61)

    prior = store.get_best_online_stream_prior(
        context,
        target_pulse_width_us=1500,
        target_print_pressure_psi=1.67,
    )

    assert prior is None


def test_manager_resolve_online_stream_prior_falls_back_on_malformed_candidate(tmp_path, monkeypatch):
    model = _make_model(tmp_path)
    manager = CalibrationManager(model)
    manager.begin_session(model.experiment_model.calibration_file_path, notes="malformed prior")

    monkeypatch.setattr(
        model.calibration_memory_store,
        "get_best_online_stream_prior",
        lambda *args, **kwargs: {
            "source": "calibration_memory",
            "condition_match": "exact",
            "flow_start_offset_us": 725,
        },
    )

    resolved = manager.resolve_online_stream_calibration_prior(
        condition={
            "print_pressure_psi": 1.61,
            "print_pulse_width_us": 1500,
            "emergence_time_us": 3200,
        }
    )

    assert resolved["normalized_prior"]["source"] == "default"
    assert resolved["result_priors"]["fallback_reason"] == "malformed_prior"
    manager.end_session()


def test_new_manager_instance_can_resolve_same_online_stream_prior(tmp_path):
    model = _make_model(tmp_path)
    store = model.calibration_memory_store
    context = store.context_builder.build(
        model=model,
        calibration_file_path=model.experiment_model.calibration_file_path,
    )
    _write_online_stream_summary_run(store, run_id="stream_run_01", context=context)

    manager_a = CalibrationManager(model)
    manager_a.begin_session(model.experiment_model.calibration_file_path, notes="manager a")
    first = manager_a.resolve_online_stream_calibration_prior(
        condition={"print_pressure_psi": 1.61, "print_pulse_width_us": 1500, "emergence_time_us": 3200}
    )
    manager_a.end_session()

    manager_b = CalibrationManager(model)
    manager_b.begin_session(model.experiment_model.calibration_file_path, notes="manager b")
    second = manager_b.resolve_online_stream_calibration_prior(
        condition={"print_pressure_psi": 1.61, "print_pulse_width_us": 1500, "emergence_time_us": 3200}
    )
    manager_b.end_session()

    assert first["result_priors"]["candidate_found"] is True
    assert second["result_priors"]["candidate_found"] is True
    assert second["result_priors"]["source"] == "calibration_memory"
    assert second["result_priors"]["applied_flow_start_offset_us"] == 700


def test_manager_resolve_online_stream_prior_keeps_legacy_candidate_start_offset_but_standardizes_shape(
    tmp_path, monkeypatch
):
    model = _make_model(tmp_path)
    manager = CalibrationManager(model)
    manager.begin_session(model.experiment_model.calibration_file_path, notes="legacy shape prior")

    monkeypatch.setattr(
        model.calibration_memory_store,
        "get_best_online_stream_prior",
        lambda *args, **kwargs: {
            "source": "calibration_memory",
            "condition_match": "exact",
            "flow_start_offset_us": 725,
            "flow_step_us": 200,
            "flow_delay_count": 5,
            "tail_start_offset_us": 3950,
            "tail_coarse_step_us": 100,
        },
    )

    resolved = manager.resolve_online_stream_calibration_prior(
        condition={
            "print_pressure_psi": 1.61,
            "print_pulse_width_us": 1500,
            "emergence_time_us": 3200,
        }
    )

    assert resolved["result_priors"]["applied_flow_start_offset_us"] == 725
    assert resolved["result_priors"]["applied_flow_step_us"] == 57
    assert resolved["result_priors"]["applied_flow_delay_count"] == 15
    manager.end_session()
