"""Authenticated mode and complete offline checkpoint replay, without a serial device."""
from types import SimpleNamespace

import pytest

from test_diagnostic_snapshots import RUN, checkpoint, diag
from test_telemetry_report import _row, _trace
from test_water96_diagnostics import recording
from tools.operator_print import TELEMETRY, performance_report
from tools.qualification.hil.telemetry_capture import attach_telemetry
from tools.qualification.hil.water96_overhead import _metrics


@pytest.mark.parametrize("mode", ["passive", "checkpoints"])
def test_passive_preserves_shutdown_recorder_without_any_diagnostic_write(tmp_path, mode):
    sent = []
    board = SimpleNamespace(request_diagnostics=lambda stage, **kw: sent.append(stage) or True)
    writer = attach_telemetry(board, tmp_path / TELEMETRY, "alpha", image=diag.M56_IMAGE,
                              expired=lambda: False, array_diagnostics=mode)
    try:
        assert writer.session_export.image == diag.M56_IMAGE
        for stage in diag.ARRAY_STAGES:
            writer.checkpoint(stage)
        assert sent == ([] if mode == "passive" else list(diag.ARRAY_STAGES))
    finally:
        assert writer.close()
    assert performance_report(tmp_path, "alpha")["array_diagnostics"] == mode


def _array(tmp_path, fault):
    rows, receipt = recording([10] * 96, imaging=2)
    receipt["stages"][0].update(artifact_sha256=diag.M56_IMAGE, live_build_stamp=diag.M56_STAMP)
    rows[-2]["image"] = diag.M56_IMAGE
    rows[0]["array_diagnostics"] = "checkpoints"
    steps = []
    for i, stage in enumerate(diag.ARRAY_STAGES, 1):
        steps.append(dict(stage=stage, boottime_s=i))
        at, pairs, trains = (3, 0, 0) if i < 4 else (4, 2, 2) if i == 4 else (5, 962, 98)
        rows.append(_row("stage", at, stage="wrong" if fault == "stage" and i == 3 else stage))
        if i == 2 and fault == "missing":
            continue
        if i == 4 and fault == "late_imaging":
            pairs = trains = 1
        for row in checkpoint(stage, RUN+i, count=pairs, trains=trains, elapsed=i*1000,
                              spare=10 if i == 7 else 120):
            row["t_ns"] = at * 1_000_000
            rows.append(row)
    receipt["operator_array"].update(steps=steps, elapsed_ms=8000)
    _trace(tmp_path / TELEMETRY, sorted(rows, key=lambda r: r["t_ns"]))
    return performance_report(tmp_path, "alpha", roundtrip=receipt), receipt["operator_array"]


def test_full_trace_stays_within_owner_budget_and_preserves_provisional_warnings(tmp_path):
    host, trial = _array(tmp_path, None)
    stages = diag.require_checkpoints(host)
    assert stages[-1]["review"]
    assert stages[4]["change"]["starts"] == [960, 960]
    metrics = _metrics(trial, host)
    assert metrics["imaging_pairs"] == 2 and metrics["print_ms"] == 1000


@pytest.mark.parametrize("fault", ["missing", "late_imaging", "stage"])
def test_checkpoint_gap_only_refuses_the_comparison(tmp_path, fault):
    host, trial = _array(tmp_path, fault)
    assert trial["status"] == "passed" and host["coverage"] == host["mcu"]["coverage"] == "complete"
    with pytest.raises(ValueError, match="checkpoint"):
        diag.require_checkpoints(host)
