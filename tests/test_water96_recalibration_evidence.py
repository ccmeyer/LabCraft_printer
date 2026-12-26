"""Offline Water96 recalibration evidence and export counterexamples."""

from pathlib import Path

import pytest

from rack_transfer_helpers import rack_app
from test_execution_recalibration import _commit, _finish_next, _review
from test_execution_two_stock_workflow import _print
from test_import_apply_transaction import calibrate_water96, import_water96
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.water96_recalibration import verify_recalibration
from tools.qualification.hil.water96_scenario import Water96Scenario, verify_scenario


@pytest.mark.sil_lifecycle
def test_recalibrated_water96_rejects_inconsistent_evidence(rack_app, qtbot, tmp_path):
    stock = import_water96(rack_app, qtbot, tmp_path)
    experiment = rack_app[0].model.experiment_model
    active = calibrate_water96(experiment, stock, pulse_width_us=1800)
    stock, = active.stocks
    unprinted = snapshot(experiment)
    assert _finish_next(experiment, stock) == "A1"
    stopped = snapshot(experiment)
    _, payload = _review(experiment, stock, 10.0)
    _commit(experiment, stock, payload)
    _print(experiment, stock.stock_id)
    experiment.try_complete_execution_plan()
    directory = Path(experiment.experiment_dir_path)
    printed = dict(plan_id=active.plan_id, head_id=stock.printer_head_id,
                   pauses=[], stop_after=dict(requested=1, actual=1), final_credits=96)
    with pytest.raises(ValueError, match="targets differ"):
        verify_scenario(Water96Scenario(stop_after=1), printed, directory)
    reason = "Head serviced"
    result = verify_recalibration(directory, stopped, reason)
    assert result["before_count"] == 1 and result["credited_drops"] == 5 + 95 * 9
    with pytest.raises(ValueError, match="head change"):
        verify_recalibration(directory, stopped, reason, replacement=True)
    with pytest.raises(ValueError, match="head change"):
        verify_recalibration(directory, stopped, "different approval")
    with pytest.raises(ValueError, match="stopped"):
        verify_recalibration(directory, snapshot(experiment), reason)
    with pytest.raises(ValueError, match="progress mismatch at A1"):
        verify_recalibration(directory, unprinted, reason)
    for name in ("key.csv", "concentration_key.csv", "calibration_boundaries.csv"):
        path = directory / name
        original = path.read_bytes()
        try:
            path.write_bytes(original.replace(b"A1", b"X9", 1))
            with pytest.raises(ValueError, match="history export|differs from"):
                verify_recalibration(directory, stopped, reason)
        finally:
            path.write_bytes(original)
