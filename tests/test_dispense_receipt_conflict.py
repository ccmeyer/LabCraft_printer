"""Synthetic tracked-array regression adapted from the HIL-5B fixture at 1647ddcd."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
import ExecutionResumeStore as store
from Controller import Controller
from ExecutionRecovery import reconcile_review, review_candidate
from ExecutionRecoveryDialog import ExecutionRecoveryDialog
from ExecutionResumeStore import load_execution_resume
from View import ExperimentDesignDialog
from test_controller_print_guards import _make_controller, _make_printer_head
from test_execution_dispense_recovery import _fake_controller, _open
from test_execution_pass_start_cache import _prepared_execution, _preflight_and_prepare
from test_execution_two_stock_workflow import _apply
from test_regulator_motion_recovery import _outcome, _terminal, machine


class ArrayTrial:
    """One real two-well array with a fake serial boundary. No physical connections."""

    def __init__(self, factory, board):
        self.factory, self.board = factory, board
        model, self.em, _, stock, head = _prepared_execution(factory)
        self.runtime = model
        if hasattr(model, "rack_model"):
            head = next(h for h in model.printer_head_manager.get_all_printer_heads()
                        if not h.is_calibration_chip() and h.get_stock_id() == stock.stock_id)
        self.em.ensure_execution_resume_checkpoint()
        _apply(self.em, stock, 10.0)
        plan = self.em.get_execution_plan_snapshot()
        self.stock = next(s for s in plan.stocks if s.stock_id == stock.stock_id)
        self.sid = self.stock.stock_id
        head.printer_head_id = self.stock.printer_head_id
        _preflight_and_prepare(self.em, head)

        # Use actual well objects and checkpoint writes. Only positioning, the
        # head and the transport are synthetic. Observe credit at the well.
        self.credits, self.sends = [], []
        for i, well in enumerate(model.well_plate.get_all_wells_with_reactions()):
            well.assign_coordinates(10 + i, 20, 30)
            record = well.record_stock_print

            def credit(sid, count, *, wid=well.well_id, original=record):
                self.credits.append((wid, sid, count))
                original(sid, count)

            well.record_stock_print = credit

        printer = _make_printer_head(stock_id=self.sid)
        printer.printer_head_id = head.printer_head_id
        ctrl = self.ctrl = _make_controller(well_plate=model.well_plate, printer_head=printer,
                                            initial_state="running")
        ctrl.model.experiment_model = self.em
        ctrl.machine = board
        ctrl.print_droplets = Controller.print_droplets.__get__(ctrl)
        ctrl._record_refuel_ejection_event = Mock()
        ctrl._complete_array_finalize = Mock()
        ctrl.model.machine_model.get_current_position_dict = Mock(return_value={})
        ctrl._stream_capture_manager = Mock(return_value=None)
        ctrl._record_print_array_audit_event = Mock()
        ctrl._emit_machine_workflow_interrupted = Mock()
        ctrl._build_connection_loss_debug_bundle_context = Mock(return_value={})
        board.transport_faulted.connect(lambda report: ctrl.handle_transport_fault(report))
        board.model = ctrl.model
        board._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
        board._write_frame.side_effect = self._send
        board.status_updated.connect(lambda s: board.update_command_numbers(
            s["Current_command"], s["Last_completed"], s["Last_accepted"], s["Last_retired"]))
        assert ctrl._start_array_run_context()
        assert ctrl._fill_array_lookahead(), ctrl.error_occurred_signal.calls
        frame, = self.sends
        dispatched = load_execution_resume(self.em.execution_resume_file_path)
        intent, = dispatched.intents
        self.wid, self.seq = intent.well_id, intent.command_seq32
        assert self.wid == "A1"
        assert frame == mfr.build_frame(0x22, self.seq, p1=10, p2=0, p3=123)
        board._on_queue_ack(self.seq, {"ack_result": "accepted"})
        assert not self.credits and len(self.sends) == 1

    def _send(self, frame):
        if frame[2] == mfr.CMD_MAP["DISPENSE"]:
            self.sends.append(bytes(frame))

    def status(self, raw, *, retired=True, fault=False):
        self.board.update_status(_terminal(raw, seq=self.seq, completed=self.seq - int(not retired), fault=fault))
        self.board.pump_send_queue()


@pytest.fixture
def trial(experiment_model_factory, machine):
    return ArrayTrial(experiment_model_factory, machine)


FULL = _outcome()
SIX = _outcome(counts=(6,) * 4, reason=2)


def assert_held(trial, em, *, expected=(10, 6)):
    info = em.get_execution_resume_eligibility()
    assert not info["can_activate_runtime"] and not info["can_resume_hardware"]
    assert not info["can_start_hardware"] and not info.get("review_dispense")
    assert "blocked" in ExperimentDesignDialog._user_facing_eligibility_reason(info)
    bundle = em.get_authoritative_execution_bundle()
    assert review_candidate(bundle) is None
    intent, = bundle.resume.intents
    assert not intent.can_credit and not bundle.resume.reviews and not intent.dispense.result
    observations = intent.dispense.observations
    assert tuple(r.print_completed for r in observations) == expected
    assert all(r.session == 123 and r.sequence == trial.seq for r in observations)
    assert intent.well_id == trial.wid and intent.stock_id == trial.sid
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0
    with pytest.raises(RuntimeError):
        reconcile_review(bundle, intent)
    with pytest.raises(RuntimeError):
        em.review_interrupted_dispense(lambda _: pytest.fail("approval offered"))
    with pytest.raises(ValueError, match="Cannot credit"):
        store.complete_intent(bundle.resume, intent.intent_id, progress_wells=em.progress_data)
    with pytest.raises(ValueError, match="Cannot discard"):
        store.discard_pending_intents(bundle.resume, [intent.intent_id], progress_wells=em.progress_data)
    report = em.execution_recovery_report()
    row = next(r for r in report["deliveries"] if r["well"] == trial.wid and r["stock"] == trial.sid)
    assert row["state"] == "uncertain" and row["credited"] == 0
    assert row["outstanding"] is None and row["after_review"] is None
    assert not report["review_intent"] and not report["decisions"]
    assert report["pending"][0]["dispense"]["observations"] == [r.to_dict() for r in observations]
    return report


def reopen_held(trial, *, expected=(10, 6)):
    assert not trial.credits and len(trial.sends) == 1
    trial.board._block_dispatch_for_disconnect()
    model, em = _open(trial.factory, trial.em)
    report = assert_held(trial, em, expected=expected)
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("confirmation reached"))
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    return em, report


@pytest.mark.parametrize("mode", ["ordinary", "clear", "regulator"])
def test_conflicting_receipts_block_restart_review_and_export(trial, mode, tmp_path):
    trial.status(FULL, retired=False)
    assert_held(trial, trial.em, expected=(10,))
    if mode == "clear":
        trial.board.clear_command_queue()
        trial.board._on_clear_ack()
    trial.status(SIX, retired=mode != "regulator", fault=mode == "regulator")
    if mode == "ordinary":
        assert trial.board._tx_paused and trial.board._transport_fault_report
        assert trial.ctrl._array_context is None
        trial.status(FULL)
        trial.status(SIX)
    if mode == "regulator":
        assert trial.board.regulator_motion_fault
    assert_held(trial, trial.em)
    em, report = reopen_held(trial)
    assert "Conflicting" in report["reason"]
    destination = tmp_path / "recovery.json"
    em.export_execution_recovery(destination, report)
    assert json.loads(destination.read_bytes()) == report
    dialog = ExecutionRecoveryDialog(None, report, "", None, lambda: None)
    try:
        text = dialog.history.toPlainText()
        assert "Conflicting" in text and "10 print" in text and "6 print" in text
    finally:
        dialog.deleteLater()
    assert assert_held(trial, _open(trial.factory, em)[1]) == report


def test_first_receipt_stays_unreviewable_if_conflict_cannot_be_saved(trial, monkeypatch):
    trial.status(FULL, retired=False)
    failure = Mock(side_effect=OSError("no space"))
    with monkeypatch.context() as patch:
        patch.setattr(trial.em, "_save_active_execution_resume", failure)
        trial.status(SIX)
        trial.status(FULL)
        failure.assert_called_once()
    assert trial.board._transport_fault_report and trial.board._tx_paused
    reopen_held(trial, expected=(10,))


@pytest.mark.parametrize("first, second, counts", [(FULL, SIX, (10, 6)), (SIX, FULL, (6, 10))])
def test_crash_before_conflict_replacement_cannot_restore_review(trial, monkeypatch, first, second, counts):
    trial.status(first, retired=first == SIX)
    path = Path(trial.em.execution_resume_file_path)
    original = path.read_bytes()
    replace = store.os.replace

    def interrupt(src, dst):
        if Path(dst) == path:
            raise OSError("lost power before checkpoint replacement")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(store.os, "replace", interrupt)
        trial.status(second)
    assert store.conflict_stage(path).exists() and path.read_bytes() == original
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    with pytest.raises(RuntimeError):
        trial.em.review_interrupted_dispense(lambda _: pytest.fail("stale review offered"))
    reopen_held(trial, expected=counts)


def test_matching_receipts_credit_once_on_retirement(trial):
    trial.status(FULL, retired=False)
    trial.status(FULL, retired=False)
    assert not trial.credits and len(trial.sends) == 1
    trial.status(FULL)
    trial.status(FULL)
    assert trial.credits == [("A1", trial.sid, 10)] and len(trial.sends) == 2
    saved = load_execution_resume(trial.em.execution_resume_file_path)
    assert saved.last_dispense.can_credit and saved.last_dispense.well_id == "A1"
    assert saved.to_dict()["schema_version"] == 2


def test_valid_partial_review_is_still_available_once(trial):
    trial.status(SIX)
    trial.status(SIX)
    trial.board._block_dispatch_for_disconnect()
    model, em = _open(trial.factory, trial.em)
    assert em.get_execution_resume_eligibility()["review_dispense"]
    assert Controller.review_interrupted_dispense(_fake_controller(model), em, lambda _: True)
    _, em = _open(trial.factory, em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    row = next(r for r in em.execution_recovery_report()["deliveries"]
               if r["well"] == trial.wid and r["stock"] == trial.sid)
    assert row["credited"] == 6 and row["outstanding"] == 4


@pytest.mark.parametrize("second", [
    _outcome(reason=2),  # Same counts, different outcome.
    _outcome(requested=11, reason=2),  # Same identity, contradictory request.
])
def test_matching_counts_do_not_override_other_contradictions(trial, second):
    trial.status(FULL, retired=False)
    trial.status(second)
    assert trial.board._transport_fault_report
    assert trial.board.black_box_recorder.writer.wait()
    snapshot = json.loads(Path(trial.board._transport_fault_report["black_box_log_path"]).read_bytes())
    evidence = snapshot["incident"]["execution"]
    assert not evidence["receipt"]
    assert evidence["conflicting_receipts"] == [mfr.DispenseResult.decode(r).to_dict() for r in (FULL, second)]
    reopen_held(trial, expected=(10, 10))


def test_conflict_cannot_be_approved_or_removed_by_replaying_either_result(trial):
    trial.status(FULL, retired=False)
    trial.status(SIX)
    em = trial.em
    path = Path(em.execution_resume_file_path)
    saved = path.read_bytes()
    intent, = load_execution_resume(path).intents
    for raw in (FULL, SIX):
        with pytest.raises(ValueError, match="Conflicting"):
            em.record_execution_dispense_result(intent.intent_id, mfr.DispenseResult.decode(raw))
    with pytest.raises(RuntimeError, match="pending"):
        em.begin_execution_print_intent(well_id=trial.wid, stock_id=trial.sid, commanded_droplets=10,
                                        printer_head_id=trial.stock.printer_head_id)
    with pytest.raises(RuntimeError, match="verified result"):
        em._build_cached_progress_payload(intent.intent_id)
    assert path.read_bytes() == saved
    assert json.loads(saved)["schema_version"] == 4
    for change in ("downgrade", "also_credited", "session", "sequence", "identical", "empty"):
        payload = json.loads(saved)
        binding = payload["intents"][0]["dispense"]
        first, second = binding["observations"]
        if change == "downgrade":
            payload["schema_version"] = 2
        elif change == "also_credited":
            binding["result"] = first
        elif change == "identical":
            binding["observations"] = [first, first]
        elif change == "empty":
            binding["observations"] = []
        else:
            second[change] += 1
        with pytest.raises(ValueError):
            store.ExecutionResumeDocument.from_dict(payload)


def test_incomplete_conflict_stage_blocks_both_approval_and_replacement(trial):
    trial.status(SIX)
    path = Path(trial.em.execution_resume_file_path)
    original = load_execution_resume(path)
    assert trial.em.get_execution_resume_eligibility()["review_dispense"]
    # Simulate termination immediately after exclusive stage creation.
    stage = store.conflict_stage(path)
    stage.write_bytes(b"{")
    with pytest.raises(ValueError):
        load_execution_resume(path)
    with pytest.raises(RuntimeError):
        store.save_execution_resume(path, original)
    with pytest.raises(RuntimeError):
        trial.em.review_interrupted_dispense(lambda _: pytest.fail("approval reached"))
    assert stage.read_bytes() == b"{"
