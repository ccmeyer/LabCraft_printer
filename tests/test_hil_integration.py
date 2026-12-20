"""Compare real recovery JSON and redacted support ZIPs with synthetic tracked traffic."""

from copy import deepcopy
import json

import pytest

from DispenseResult import DispenseResult
from test_execution_recalibration import _commit, _review
from test_execution_two_stock_workflow import _reload
from test_hil_tracked_array import ArrayTrial, assert_blocked, conflicting_restart, reviewed_six, snapshot, trial
from test_incident_evidence import _bundle, _connect, _controller
from test_regulator_motion_recovery import _outcome, machine
from tools.qualification.hil.integration import check_incident, check_recovery


def export(em, tmp_path):
    before = snapshot(em)
    report = em.execution_recovery_report()
    destination = tmp_path / f"recovery-{report['revision']}.json"
    em.export_execution_recovery(destination, report)
    assert before == snapshot(em)
    return json.loads(destination.read_bytes())


@pytest.fixture
def connected(experiment_model_factory, machine):
    generation = _connect(machine)
    machine.reader._record_valid_frame("status")
    machine.reader.complete_frame(1)
    trial = ArrayTrial(experiment_model_factory, machine)
    return trial, generation


def loss(connected, tmp_path):
    trial, generation = connected
    board = trial.board
    session = board.black_box_recorder.session_id
    reports = []
    board.serial_connection_lost.connect(reports.append)
    board._handle_mcu_unresponsive("no_mcu_frames")
    report, = reports
    assert board._tx_paused and not board.command_queue.queue
    context = _controller(board, tmp_path)._build_connection_loss_debug_bundle_context(report)
    assert board.black_box_recorder.writer.wait()
    manifest, bodies = _bundle(context, tmp_path)
    return manifest, bodies, dict(session=session, generation=generation, snapshot_id=report["snapshot_id"])


@pytest.mark.parametrize("counts,phase", [
    (None, None), ((6, 6, 6, 6), 16), ((7, 6, 6, 6), 17),
    ((6, 6, 5, 5), 18), ((6, 6, 6, 5), 19),
])
def test_same_interruption_in_both_exports(connected, tmp_path, counts, phase):
    trial, _ = connected
    if counts:
        trial.status(_outcome(seq=trial.seq, counts=counts, phase=phase, reason=2))
    else:
        trial.status(retired=False)
    manifest, bodies, ids = loss(connected, tmp_path)
    _, em = assert_blocked(trial, review=phase == 16)
    dispatch = trial.capture(em)
    report = export(em, tmp_path)
    check_recovery(dispatch, report)
    check_incident(dispatch, manifest, bodies, **ids)
    assert manifest["firmware"] is None and manifest["capture"]["firmware_identity_unknown"]
    if counts is None:
        # A plausible receipt in the archive cannot replace missing wire evidence.
        incident = bodies[ids["snapshot_id"]]["incident"]
        incident["execution"]["receipt"] = DispenseResult.decode(_outcome(seq=trial.seq)).to_dict()
        incident["gaps"]["receipt_missing"] = False
        with pytest.raises(ValueError):
            check_incident(dispatch, manifest, bodies, **ids)
    # A pending or uncertain first allocation cannot advance the other well.
    other, = [r for r in report["deliveries"] if r["well"] != trial.wid]
    assert (other["saved"], other["credited"], other["outstanding"]) == (0, 0, 10)


def test_review_and_replacement_retain_original_receipt(trial, tmp_path):
    _, em = reviewed_six(trial)
    dispatch = trial.capture(em)
    report = export(em, tmp_path)
    check_recovery(dispatch, report)
    _, payload = _review(em, trial.stock, 20.0, suspect=(trial.wid,), replacement=True)
    _commit(em, trial.stock, payload)
    _, em = _reload(trial.factory, em)
    changed = export(em, tmp_path)
    assert changed["history"][:len(report["history"])] == report["history"]
    assert changed["decisions"] == report["decisions"]
    row, = [r for r in changed["deliveries"] if r["suspect"]]
    assert (row["well"], row["stock"], row["head"]) == (trial.wid, trial.sid, "replacement")
    assert row["credited_segments"] == [{"count": 6, "volume_nL": 10.0}]
    assert (row["credited"], row["outstanding"], row["volume_nL"]) == (6, 2, 20.0)
    with pytest.raises(ValueError):
        check_recovery(dispatch, changed)


def test_recovery_export_cannot_settle_contradictory_receipts(trial, tmp_path):
    _, em = conflicting_restart(trial)
    report = export(em, tmp_path)
    assert report["completed_wells"] == 0 and not report["decisions"]
    with pytest.raises(ValueError, match="conflicting"):
        check_recovery(trial.capture(em), report)


def test_reject_unearned_credit_or_substituted_recovery_evidence(trial, tmp_path):
    trial.status(_outcome(seq=trial.seq, counts=(6,) * 4, reason=2))
    _, em = assert_blocked(trial, review=True)
    dispatch = trial.capture(em)
    report = export(em, tmp_path)
    check_recovery(dispatch, report)
    for changes in (dict(session="another"), dict(pending=[]), dict(history=[]),
                    dict(status="ready_to_resume"), dict(review_intent=None), dict(progress_sha256="stale")):
        with pytest.raises(ValueError):
            check_recovery(dispatch, dict(report, **changes))
    for changes in (dict(credited=6), dict(credited=False), dict(outstanding=4),
                    dict(after_review=0), dict(calibration="swapped")):
        altered = deepcopy(report)
        row, = [r for r in altered["deliveries"] if r["well"] == trial.wid]
        row.update(changes)
        with pytest.raises(ValueError):
            check_recovery(dispatch, altered)


def test_reject_misattributed_incident_or_wrong_receipt(connected, tmp_path):
    trial, _ = connected
    trial.status(_outcome(seq=trial.seq, counts=(6, 6, 5, 5), phase=18, reason=2))
    manifest, bodies, ids = loss(connected, tmp_path)
    dispatch = trial.capture()
    check_incident(dispatch, manifest, bodies, **ids)
    for key in ids:
        with pytest.raises(ValueError):
            check_incident(dispatch, manifest, bodies, **dict(ids, **{key: "stale"}))
    primary, = [e for e in manifest["black_box_snapshots"] if e["role"] == "primary_trigger"]
    for entries in ([], [dict(primary, role="historical_context")], [primary, primary],
                    [primary, dict(primary, snapshot_id="other")]):
        with pytest.raises(ValueError):
            check_incident(dispatch, dict(manifest, black_box_snapshots=entries), bodies, **ids)
    with pytest.raises(ValueError):
        check_incident(dispatch, manifest, {}, **ids)
    for section, changes in (
        ("connection", dict(generation="old")), ("regulator", dict(session=122)),
        ("execution", dict(receipt=None)), ("execution", dict(intent_ref="other")),
        ("execution", dict(command_number=trial.seq + 1)), ("execution", dict(receipt_save_failed=True)),
        ("gaps", dict(receipt_missing=True)),
    ):
        altered = deepcopy(bodies)
        altered[ids["snapshot_id"]]["incident"][section].update(changes)
        with pytest.raises(ValueError):
            check_incident(dispatch, manifest, altered, **ids)
    incident = bodies[ids["snapshot_id"]]["incident"]
    incident["execution"]["receipt"].update(refuel_completed=6, refuel_starts=6, phase="boundary")
    with pytest.raises(ValueError, match="receipt"):
        check_incident(dispatch, manifest, bodies, **ids)
