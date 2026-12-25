"""Two-pass evidence through the real array controller and a memory-only peer."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from DispenseResult import DispenseResult
from ExecutionCalibrationStore import load_execution_calibrations
from hil_rack import machine
from test_execution_dispense_recovery import _open
from test_regulator_motion_recovery import _outcome
from two_pass_helpers import finish_pass, load_second_head, prepare_two_pass, start_pass
from tools.qualification.hil import pass_capture
from tools.qualification.hil.array_observer import snapshot
from tools.qualification.hil.tracked import Dispatch, expected_frame
from tools.qualification.hil.two_pass_replay import replay_two_pass


@pytest.mark.parametrize(("precalibrated", "missing"), [(False, False), (True, False), (False, True)])
def test_two_pass_capture(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, precalibrated, missing):
    run, first, second, head, click = prepare_two_pass(
        experiment_model_factory, machine, fake_serial_main, tmp_path, request, precalibrated=precalibrated)
    controller, em = run.controller, run.experiment

    path = tmp_path / "two-pass.jsonl"
    capture = pass_capture.attach_capture(controller, path, version=2)
    request.addfinalizer(capture.close)
    start_pass(run)
    finish_pass(run)
    settled = snapshot(em)
    assert len(run.credits) == 24 and settled.decode()[0].state.value == "active"
    assert settled.decode()[1].last_dispense.stock_id == first.stock_id
    key = first.calibration_record_key
    calibration = load_execution_calibrations(em.execution_calibrations_file_path).records[key]
    capture.pass_boundary()
    run.report(run.receipts[-1])
    calibrated = load_second_head(run, second, head, click, precalibrated=precalibrated)
    assert first == next(stock for stock in calibrated.decode()[0].stocks if stock.stock_id == first.stock_id)
    assert load_execution_calibrations(em.execution_calibrations_file_path).records[key] == calibration
    start_pass(run)
    if missing:
        while len(run.dispatches) == len(run.credits):
            run.retire()
        run.board._block_dispatch_for_disconnect()
        run.board.pump_send_queue()
    else:
        finish_pass(run)
        click()
        run.drain()
    capture.close()
    assert capture.error is None
    _, reopened = _open(experiment_model_factory, em)
    final = snapshot(reopened)

    directory = Path(em.experiment_dir_path)
    if missing:
        assert len(run.dispatches) == 25 and len(run.credits) == 24
        Dispatch(run.dispatches[-1][1], final, (), (), 0).check_unresolved()
        assert final.decode()[2] == calibrated.decode()[2]
        assert all(row["reagents"][first.stock_id]["added_droplets"] == 1
                   and row["reagents"][second.stock_id]["added_droplets"] == 0 for row in final.decode()[2].values())
        eligibility = reopened.get_execution_resume_eligibility()
        assert not eligibility["can_start_hardware"] and not eligibility["can_resume_hardware"]
        with pytest.raises(ValueError, match="Unresolved|Incomplete"):
            replay_two_pass(path, directory)
    else:
        result = replay_two_pass(path, directory)
        assert [p["stock"] for p in result["passes"]] == [first.stock_id, second.stock_id]
        assert [p["credits"] for p in result["passes"]] == [24, 24]
        assert [set(p["droplets"].values()) for p in result["passes"]] == [{1}, {2}]
        assert result["credits"] == 48 and result["total_droplets"] == 72
        assert final.decode()[0].state.value == "completed"
        assert run.rack.gripper_printer_head is None and not run.pending.exists()
        if not precalibrated:
            _check_refusals(path, directory)


def _check_refusals(path, directory):
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    boundary = next(i for i, row in enumerate(rows) if row["kind"] == "boundary")
    assert rows[boundary + 1]["kind"] == "receipt"
    second = next(i for i in range(boundary + 1, len(rows)) if rows[i]["kind"] == "initial")
    credit = next(i for i in range(boundary + 1, len(rows)) if rows[i]["kind"] == "credit")
    receipt = next(i for i in range(second + 1, credit) if rows[i]["kind"] == "receipt")
    last_a = next(row["raw"] for row in reversed(rows[:boundary]) if row["kind"] == "receipt")
    changed = path.with_name("changed.jsonl")
    for case in ("missing receipt", "missing last A", "altered last A", "conflicting late receipt",
                 "duplicate credit", "wrong stock", "changed session", "changed boundary"):
        altered = deepcopy(rows)
        if case == "missing receipt":
            altered = [row for row in altered if row.get("raw") != rows[receipt]["raw"]]
        elif case == "missing last A":
            altered = [row for row in altered if row.get("raw") != last_a]
        elif case == "altered last A":
            prior = DispenseResult.decode(bytes.fromhex(last_a))
            raw = _outcome(session=prior.session, seq=prior.sequence, requested=prior.requested,
                           counts=(0,) * 4, reason=2).hex()
            for row in altered:
                if row.get("raw") == last_a:
                    row["raw"] = raw
        elif case == "conflicting late receipt":
            late = altered[boundary + 1]
            prior = DispenseResult.decode(bytes.fromhex(late["raw"]))
            late["raw"] = _outcome(session=prior.session, seq=prior.sequence).hex()
        elif case == "duplicate credit":
            altered.insert(credit, deepcopy(rows[credit]))
        elif case == "wrong stock":
            altered[credit]["stock"] = next(row["stock"] for row in rows if row["kind"] == "credit")
        elif case == "changed session":
            altered[second]["session"] += 1
        else:
            altered[boundary]["snapshot"]["resume"] = rows[second]["snapshot"]["resume"]
        changed.write_text("".join(json.dumps(dict(row, index=i)) + "\n" for i, row in enumerate(altered)),
                           encoding="utf-8")
        reason = "conflicting late receipt" if case == "conflicting late receipt" else None
        with pytest.raises(ValueError, match=reason):
            replay_two_pass(changed, directory)
    changed_dir = shutil.copytree(directory, path.with_name("changed-experiment"))
    progress = changed_dir / "progress.json"
    progress.write_bytes(progress.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="Final capture differs"):
        replay_two_pass(path, changed_dir)


@pytest.mark.parametrize("version", [0, 3, True, "2"])
def test_invalid_capture_version_does_not_open_trace(machine, tmp_path, version):
    path = tmp_path / "invalid-mode.jsonl"
    with pytest.raises(ValueError, match="Unsupported dispense capture version"):
        pass_capture.attach_capture(SimpleNamespace(machine=machine), path, version=version)
    assert not path.exists() and getattr(machine, "_dispense_capture", None) is None


@pytest.mark.parametrize("event", ["write", "credit"])
def test_gap_rejects_unaccounted_array_activity(machine, tmp_path, event):
    from DispenseResult import observe_dispense

    path = tmp_path / "gap.jsonl"
    capture = pass_capture.attach_capture(SimpleNamespace(machine=machine), path, version=2)
    try:
        pulse = expected_frame("DISPENSE", 1, 2, 100, 0)
        observe_dispense(machine, "write", pulse, len(pulse))
        assert capture.error is None
        if event == "write":
            tracked = expected_frame("DISPENSE", 2, 1, 100, 1)
            observe_dispense(machine, "write", tracked, len(tracked))
        else:
            observe_dispense(machine, "credit", "A1", "First", 1)
        assert capture.error == "ValueError"
    finally:
        capture.close()
    assert not path.read_bytes()
