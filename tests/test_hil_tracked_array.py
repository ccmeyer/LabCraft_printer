"""HIL-5B. Exercise the real array queue and saved experiment against synthetic status."""

from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from hil_rack import rack_run
from tools.qualification.hil import cases
from tools.qualification.hil.tracked import Dispatch, Snapshot
from test_hil_array_fixture import bounds, profile
from test_authoritative_execution_load import _attach_test_rack
from tracked_array_helpers import prepare_tracked_array, wire_tracked_array
from test_editable_copy_isolation import _copy, open_editor
from test_execution_dispense_recovery import _fake_controller, _open
from test_execution_recalibration import _commit, _review
from test_execution_two_stock_workflow import _files, _reload
from test_regulator_motion_recovery import _outcome, _terminal, machine


def snapshot(em):
    return Snapshot(*(Path(path).read_bytes() for path in (
        em.execution_plan_file_path, em.execution_resume_file_path, em.progress_file_path)))


class ArrayTrial:
    """Real array dispatch with a fake serial boundary. No physical connections."""

    def __init__(self, factory, board, **design_options):
        self.factory, self.board = factory, board
        model, self.stock, _ = prepare_tracked_array(factory, **design_options)
        self.experiment_model_owner = model
        self.em = model.experiment_model
        self.sid = self.stock.stock_id
        self.credits, self.sends, self.receipts = [], [], []
        # FourWells installs its recording list during _start. Resolve it at credit time.
        ctrl = self.ctrl = wire_tracked_array(
            model, board, self.stock, lambda entry: self.credits.append(entry)
        )
        board._write_frame.side_effect = self._send
        self._start(ctrl, board)

    def _start(self, ctrl, board):
        assert ctrl._start_array_run_context()
        assert ctrl._fill_array_lookahead(), ctrl.error_occurred_signal.calls
        (frame, self.before), = self.sends
        _, dispatched, _ = self.before.decode()
        intent, = dispatched.intents
        self.wid, self.seq = intent.well_id, intent.command_seq32
        assert self.wid == "A1"
        assert frame == mfr.build_frame(0x22, self.seq, p1=10, p2=0, p3=123)
        board._on_queue_ack(self.seq, {"ack_result": "accepted"})
        assert not self.credits and len(self.sends) == 1

    def _send(self, frame):
        if frame[2] == mfr.CMD_MAP["DISPENSE"]:
            self.sends.append((bytes(frame), snapshot(self.em)))

    def status(self, raw=None, *, retired=True):
        if raw is not None:
            self.receipts.append(raw)
        self.board.update_status(_terminal(raw, seq=self.seq, completed=self.seq - int(not retired)))
        self.board.pump_send_queue()

    def capture(self, em=None):
        return Dispatch(self.before, snapshot(em or self.em), tuple(self.receipts),
                        tuple(self.credits), len(self.sends) - 1)


@pytest.fixture
def trial(experiment_model_factory, machine):
    return ArrayTrial(experiment_model_factory, machine)


def test_duplicate_completion_advances_once(trial):
    raw = _outcome(seq=trial.seq)
    trial.status(raw, retired=False)
    assert not trial.credits and len(trial.sends) == 1
    trial.status(raw)
    trial.status(raw)
    run = trial.capture().replay()
    assert run.well("A1").completion_credits == 1
    assert run.well("A1").added == 10
    assert run.following_well_dispatches == 1
    # The first checkpoint was already durable when the next frame left.
    frame, at_send = trial.sends[1]
    assert replace(trial.capture(), after=at_send).replay() == run
    _, doc, _ = at_send.decode()
    next_well, = doc.intents
    assert next_well.well_id != trial.wid
    assert frame == mfr.build_frame(0x22, next_well.command_seq32, p1=10, p2=0, p3=123)


def test_replay_rejects_mixed_or_incomplete_observations(trial):
    trial.status(_outcome(seq=trial.seq))
    good = trial.capture()
    for wrong in (dict(credits=()), dict(credits=good.credits * 2),
                  dict(credits=(("A2", trial.sid, 10),)), dict(following_well_dispatches=0),
                  dict(following_well_dispatches=2), dict(receipts=(b"bad",)),
                  dict(after=replace(good.after, progress=good.before.progress))):
        with pytest.raises(ValueError):
            replace(good, **wrong).replay()
    for key, value in (("printer_head_id", "substituted"), ("calibration_record_key", "different"),
                       ("effective_volume_nL", 20.0)):
        data = json.loads(good.before.resume)
        data["intents"][0]["dispense"][key] = value
        altered = replace(good.before, resume=json.dumps(data).encode())
        with pytest.raises(ValueError, match="calibration"):
            replace(good, before=altered).replay()
    assert good.replay().observed.added == 10


def test_verify_pass_credits(rack_run, profile, bounds, experiment_model_factory):
    """One complete recorded pass, then replay altered copies without printing again."""
    from test_hil_rack_array import load_water, print_water
    from tools.qualification.hil.tracked import verify_pass_credits

    run = rack_run
    load_water(run)
    initial = snapshot(run.experiment)
    print_water(run, profile, bounds)
    _, reopened = _open(experiment_model_factory, run.experiment)
    final = snapshot(reopened)
    records = run.tracked_dispatches()

    def check(rows=records, *, start=initial, end=final, session=123, hz=20, truncated=False):
        return verify_pass_credits(start, rows, end, session=session, frequency_hz=hz, truncated=truncated)

    frame, first = records[0]
    repeated = [(frame, replace(first, receipts=first.receipts * 2)), *records[1:]]
    assert [w.well_id for w in check()] == ["A1", "B1", "C1", "D1"]
    assert [w.added for w in check(repeated)] == [10] * 4
    def stale_head(saved):
        checkpoint = dict(json.loads(saved.resume), printer_head_id="wrong-head")
        return replace(saved, resume=json.dumps(checkpoint).encode())

    for options in (dict(end=stale_head(final)), dict(start=stale_head(initial)),
                    dict(rows=[(frame, replace(first, after=stale_head(first.after))), *records[1:]]),
                    dict(truncated=True), dict(truncated=None), dict(rows=records[:-1]),
                    dict(rows=[records[0], *records]), dict(rows=records[::-1]),
                    dict(start=first.after), dict(end=records[-1][1].after), dict(session=124), dict(hz=21),
                    dict(rows=[(records[1][0], first), *records[1:]])):
        with pytest.raises(ValueError):
            check(**options)
    seq = first.before.decode()[1].intents[0].command_seq32
    conflict = _outcome(seq=seq, counts=(6,) * 4, reason=2)
    for receipts in ((), (None,), (first.receipts[0][:-1],), first.receipts + (conflict,),
                     (_outcome(seq=seq, session=124),), (records[1][1].receipts[0],)):
        with pytest.raises(ValueError):
            check([(frame, replace(first, receipts=receipts)), *records[1:]])
    frame, second = records[1]
    stale = json.loads(second.before.resume)
    del stale["last_dispense"]
    missing = replace(second.before, resume=json.dumps(stale).encode())
    with pytest.raises(ValueError, match="stale checkpoint"):
        check([records[0], (frame, replace(second, before=missing)), *records[2:]])


def test_status_without_receipt_waits_for_the_late_result(trial):
    trial.status()
    assert not trial.credits and len(trial.sends) == 1
    trial.capture().check_unresolved()
    trial.status(_outcome(seq=trial.seq))
    assert trial.capture().replay().observed.added == 10


def test_failed_receipt_write_cannot_trigger_credit_or_retry(trial, monkeypatch):
    writer = Mock(side_effect=OSError("synthetic write failure"))
    monkeypatch.setattr(trial.em, "record_execution_dispense_result", writer)
    for _ in range(2):
        trial.status(_outcome(seq=trial.seq))
    writer.assert_called_once()
    assert trial.board._transport_fault_report
    _, em = assert_blocked(trial)
    with pytest.raises(ValueError):
        trial.capture(em).replay()


def test_between_valves(trial):
    trial.status(_outcome(seq=trial.seq, counts=(6, 6, 5, 5), phase=18, reason=2))
    cases.test_interrupted_well(trial.capture().replay())


def assert_blocked(trial, *, review=False):
    """Start over from disk without retaining the old model or transport state."""
    model, em = _open(trial.factory, trial.em)
    eligibility = em.get_execution_resume_eligibility()
    assert bool(eligibility.get("review_dispense")) is review
    assert not eligibility["can_start_hardware"] and not eligibility["can_resume_hardware"]
    assert not eligibility["can_activate_runtime"]
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    if not review:
        with pytest.raises(RuntimeError):
            em.review_interrupted_dispense(lambda _: pytest.fail("Ambiguous receipt offered for review"))
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0
    assert not trial.credits and len(trial.sends) == 1
    return model, em


@pytest.mark.parametrize("counts,phase,expected", [
    ((7, 6, 6, 6), 17, "print_unverified"),
    ((6, 6, 5, 5), 18, "between_valves"),
    ((6, 6, 6, 5), 19, "refuel_unverified"),
])
def test_incomplete_pair_survives_disconnect_and_restart(trial, counts, phase, expected):
    raw = _outcome(seq=trial.seq, counts=counts, phase=phase, reason=4)
    trial.status(raw)
    trial.board._block_dispatch_for_disconnect()
    _, em = assert_blocked(trial)
    run = trial.capture(em).replay()
    assert run.observed.receipt.phase == expected
    assert run.observed.added == 0 and not run.observed.reviewed


def test_link_loss_during_unfinished_command_has_no_inferred_count(trial):
    trial.status(retired=False)
    trial.board._block_dispatch_for_disconnect()
    trial.board.pump_send_queue()
    _, em = assert_blocked(trial)
    lost = trial.capture(em)
    lost.check_unresolved()
    with pytest.raises(ValueError, match="Missing"):
        lost.replay()
    for change in (dict(following_well_dispatches=1), dict(credits=((trial.wid, trial.sid, 10),)),
                   dict(receipts=(_outcome(seq=trial.seq),))):
        with pytest.raises(ValueError):
            replace(lost, **change).check_unresolved()


def conflicting_restart(trial):
    # Same session and command. The first complete result arrives before retirement.
    trial.status(_outcome(seq=trial.seq), retired=False)
    trial.status(_outcome(seq=trial.seq, counts=(6,) * 4, reason=2))
    assert trial.board._transport_fault_report and trial.board._tx_paused
    assert trial.ctrl._array_context is None
    assert not trial.credits and len(trial.sends) == 1
    trial.board._block_dispatch_for_disconnect()
    return _open(trial.factory, trial.em)


def test_replay_rejects_conflicting_receipts(trial):
    _, em = conflicting_restart(trial)
    with pytest.raises(ValueError, match="conflicting"):
        trial.capture(em).replay()
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0


def test_conflicting_results_block_recovery(trial):
    model, em = conflicting_restart(trial)
    info = em.get_execution_resume_eligibility()
    assert not info["can_activate_runtime"] and not info["can_resume_hardware"]
    assert not info.get("review_dispense")
    _, saved, _ = snapshot(em).decode()
    intent, = saved.intents
    assert intent.dispense.conflicting and not saved.reviews
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("Conflicting result reached confirmation"))
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0


@pytest.mark.parametrize("fault", ["missing", "old_session", "wrong_sequence", "malformed"])
def test_bad_evidence_never_credits_or_releases_next_well(trial, fault):
    raw = {"missing": None, "old_session": _outcome(session=122, seq=trial.seq),
           "wrong_sequence": _outcome(seq=trial.seq + 1), "malformed": b"bad"}[fault]
    for _ in range(3):
        trial.status(raw)
    assert trial.board._transport_fault_report and trial.board._tx_paused
    _, em = assert_blocked(trial)
    with pytest.raises(ValueError):
        trial.capture(em).replay()


def reviewed_six(trial, *, crash=False, monkeypatch=None):
    raw = _outcome(seq=trial.seq, counts=(6,) * 4, reason=2)
    trial.status(raw)
    trial.status(raw)
    trial.board._block_dispatch_for_disconnect()
    model, em = assert_blocked(trial, review=True)
    blocked = trial.capture(em).replay()
    assert not blocked.observed.reviewed and blocked.observed.added == 0

    # Simulated idle, homed and reconnected machine. The operator must decide.
    ctrl = _fake_controller(model)
    before = snapshot(em)
    assert not Controller.review_interrupted_dispense(ctrl, em, lambda _: False)
    assert snapshot(em) == before
    if crash:
        def interrupt(*args):
            raise OSError("power loss after progress write")

        with monkeypatch.context() as patch:
            patch.setattr(em, "_write_authoritative_transition_resume", interrupt)
            with pytest.raises(OSError, match="power loss"):
                Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
        with pytest.raises(ValueError, match="progress"):
            trial.capture(em).replay()
        model, em = _open(trial.factory, em)
        with pytest.raises(RuntimeError):
            model.load_authoritative_execution_runtime()
        ctrl = _fake_controller(model)
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    model, em = _reload(trial.factory, em)
    run = trial.capture(em).replay()
    assert run.observed.reviewed and run.observed.added == 6
    assert not run.observed.receipt.success and run.observed.completion_credits == 0
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid) == 4
    return model, em


@pytest.mark.parametrize("crash", [False, True])
def test_review_once_and_reprice_only_outstanding_volume(trial, crash, monkeypatch):
    model, em = reviewed_six(trial, crash=crash, monkeypatch=monkeypatch)
    _, checkpoint, _ = snapshot(em).decode()
    original, = checkpoint.reviews
    em.record_execution_dispense_result(original.intent.intent_id, original.intent.dispense.result)
    assert trial.capture(em).replay().observed.added == 6
    _, payload = _review(em, trial.stock, 20.0)
    _commit(em, trial.stock, payload)
    model, em = _reload(trial.factory, em)
    plan, saved, _ = snapshot(em).decode()
    assert saved.reviews == (original,)
    assert list(plan.dispense_segments(trial.wid, trial.sid, 8, 20.0)) == [(6, 10.0), (2, 20.0)]
    assert model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid) == 2
    assert not trial.credits and len(trial.sends) == 1


def test_copied_aborted_plate_keeps_review_only_in_source(trial, qapp, open_editor, tmp_path):
    model, em = reviewed_six(trial)
    em.transition_execution_plan_terminal("aborted", "synthetic interruption")
    _attach_test_rack(model)
    source = _files(em)
    _, checkpoint, _ = snapshot(em).decode()
    assert len(checkpoint.reviews) == 1
    editor = open_editor(model)
    dest = tmp_path / "Fresh"
    _copy(qapp, editor, dest)
    assert _files(em) == source
    assert editor.model.get_authoritative_execution_bundle() is None
    assert not editor.model.progress_data
    assert json.loads((dest / "progress.json").read_bytes()) == {}
    for name in ("execution_plan.json", "execution_resume.json", "execution_calibrations.json"):
        assert not (dest / name).exists()
