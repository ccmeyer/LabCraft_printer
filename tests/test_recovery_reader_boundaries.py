"""M9B. Mock UART through real Qt callbacks, two-well dispatch and durable reload."""
import errno
import json
import os
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from DispenseResult import DispenseResult
from ExecutionResumeStore import conflict_stage
from test_dispense_receipt_conflict import FULL, SIX, trial
from test_execution_dispense_recovery import _fake_controller, _open
from test_regulator_motion_recovery import _outcome, _terminal, machine
from test_serial_reader import _frame, _tlv
from tests.fakes.fake_serial import FakeSerialMain


SEVEN = _outcome(counts=(7,) * 4, reason=2)
TRUNCATED_RECEIPTS = {
    "tag_only": b"\x59",
    "short_value": _tlv(0x59, SEVEN)[:-1],
    "overdeclared": b"\x59\x15" + SEVEN,
}


def test_receipt_presence_requires_a_field_boundary():
    receipt = _tlv(0x59, SIX)
    opaque = _tlv(0xFE, receipt + b"\x59")
    # A tag inside another field's value is data, even if that field overruns.
    for payload in (b"", opaque, opaque[:-1], b"\xFE\x59", _tlv(0x50, b"\x00\x00\x00\x59")):
        assert "Dispense_result" not in mfr.parse_tlv_payload(payload)
    assert mfr.parse_tlv_payload(receipt + opaque)["Dispense_result"] == DispenseResult.decode(SIX).to_dict()
    for size in range(1, len(receipt)):
        for prefix in (b"", opaque, receipt):
            assert mfr.parse_tlv_payload(prefix + receipt[:size])["Dispense_result"] is None


def _status(result, chunk, *, receipt_field=None, completed=None, position=(0, 0, 0), paused=False):
    """Comm.cpp status fields. Only chunk 0 carries queue depth."""
    session, seq = struct.unpack_from("<II", result)
    retired = seq if completed is None else completed
    if completed is None:
        completed = seq if result == FULL else seq - 1

    motion = struct.pack("<7B6I", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, session, 0, 0)
    # The other telemetry fields have their normal wire lengths.
    def zeros(tags, width):
        return b"".join(_tlv(tag, bytes(width)) for tag in tags)

    if chunk == 0:
        extra = (zeros(range(0x12, 0x16), 2) + zeros((0x30, 0x31), 4)
                 + zeros(range(0x32, 0x35), 2) + zeros(range(0x70, 0x76), 4)
                 + zeros((0x50,), 4))
    else:
        xyz = b"".join(_tlv(0x20 + i, struct.pack("<i", v)) for i, v in enumerate(position))
        extra = (xyz + zeros(range(0x23, 0x28), 4) + zeros(range(0x60, 0x63), 4)
                 + zeros((0x63,), 2) + zeros((0x64,), 4) + zeros((0x40, 0x41), 2)
                 + zeros((0x80, 0x81), 4))
    counters = b"".join(_tlv(tag, struct.pack("<I", value))
                        for tag, value in ((0x52, seq), (0x51, completed),
                                           (0x53, seq), (0x54, retired), (0x55, 0)))
    stack = zeros((0x90,), 2) + zeros((0x91,), 1) + zeros((0x92,), 4)
    if receipt_field is None:
        receipt_field = _tlv(0x59, result)
    return _frame(bytes([mfr.CMD_STATUS]) + extra + counters + zeros((0x56,), 1)
                  + _tlv(0x57, bytes([paused]))
                  + _tlv(0x58, motion) + stack + receipt_field)


class _Port(FakeSerialMain):
    @property
    def in_waiting(self):
        return len(self._buf)


def _connect_fake_reader(board):
    board.port = "FAKE_MAIN"
    board.ser = port = _Port()
    board.reader = reader = mfr.SerialReader(port)
    reader.status_received.connect(board.update_status)
    reader.ackReceived.connect(board._on_any_ack)
    board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)

    def deliver(data=b""):
        port.append_inbound(data)
        batch = reader._read_batch()
        assert len(batch) == 1
        for signal, frame in batch:
            signal.emit(frame)
        stats = reader.receive_snapshot()
        if board.ser is port:
            assert stats["processed_count"] == stats["frame_count"]
        assert not stats["crc_errors"] and not stats["payload_rejections"]
        return stats["buffered_bytes"]

    return deliver


@pytest.fixture
def feed(trial):
    yield _connect_fake_reader(trial.board)
    trial.board._cancel_pending_acks()


def _ack(code, seq, extra=b""):
    return _frame(bytes([code, seq & 255]) + _tlv(mfr.ACK_TLV_SEQ32, struct.pack("<I", seq)) + extra)


def _idle(board, seq, **extra):
    status = _terminal(seq=seq, completed=seq, session=board._regulator_session, **extra)
    board.reader.stamp_frame(status, "status")
    board.update_status(status)


def _advance(trial, feed):
    # A separately requested non-dispense command, never injected by recovery.
    board = trial.board
    wait = board.wait_ms(10)
    assert wait.status == "Sent" and wait.command_number == trial.seq + 1
    feed(_ack(mfr.CMD_QUEUE_ACK, wait.command_number,
              _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED]))))
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    _idle(board, wait.command_number)
    assert wait.status == "Completed"


def _clear(trial, feed):
    board = trial.board
    assert board.clear_command_queue()
    seq = board._pending_clear_request["seq32"]
    ack = bytes([mfr.CLEAR_ACK, seq & 255]) + _tlv(mfr.ACK_TLV_SEQ32, struct.pack("<I", seq))
    assert feed(_frame(ack)) == 0
    assert board._waiting_for_post_clear_status


def _delivery(trial, em):
    report = em.execution_recovery_report()
    row, = [r for r in report["deliveries"]
            if (r["stock"], r["well"]) == (trial.sid, trial.wid)]
    return row


@pytest.mark.parametrize("edge", range(41))
def test_cancel_at_each_timer_edge(trial, feed, edge):
    """Print start/end and refuel start/end, including both end boundaries."""
    pairs, phase = divmod(edge, 4)
    counts = tuple(pairs + int(i < phase) for i in range(4))
    result = _outcome(counts=counts, phase=16 + phase, reason=2)
    _clear(trial, feed)
    assert feed(_status(result, 0)) == 0
    assert not trial.board._waiting_for_post_clear_status
    _assert_unresolved(trial)
    _advance(trial, feed)
    model, em = _open(trial.factory, trial.em)
    row = _delivery(trial, em)
    assert row["saved"] == 0 and not row["credited"] and row["outstanding"] is None
    intent, = em.get_authoritative_execution_bundle().resume.intents
    assert intent.dispense.result == DispenseResult.decode(result)
    info = em.get_execution_resume_eligibility()
    assert not info["can_activate_runtime"]
    assert bool(info.get("review_dispense")) == (phase == 0)
    if phase:
        assert row["state"] == "uncertain" and row["after_review"] is None
        with pytest.raises(RuntimeError):
            em.review_interrupted_dispense(lambda _: pytest.fail("unpaired review"))
    else:
        assert row["after_review"] == 10 - pairs
        _review_once(trial, model, em, pairs)
    assert len(trial.sends) == 1 and not trial.credits


def _review_once(trial, model, em, count):
    ctrl = _fake_controller(model)
    path = Path(em.execution_resume_file_path)
    before = path.read_bytes()
    assert not Controller.review_interrupted_dispense(ctrl, em, lambda _: False)
    assert path.read_bytes() == before
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    _, after = _open(trial.factory, em)
    row = _delivery(trial, after)
    assert (row["credited"], row["outstanding"]) == (count, 10 - count)
    assert not after.get_execution_resume_eligibility().get("review_dispense")


@pytest.mark.parametrize("second", [SEVEN, FULL], ids=["seven", "ten"])
def test_later_status_can_still_dispute_a_cancelled_result(trial, feed, second):
    _clear(trial, feed)
    assert feed(_status(SIX, 0)) == 0
    assert not trial.board._waiting_for_post_clear_status
    assert feed(_status(second, 1)) == 0
    assert not trial.credits and len(trial.sends) == 1
    _, em = _open(trial.factory, trial.em)
    _assert_disputed(trial, em, SIX, second)


def _assert_disputed(trial, em, first, last):
    assert trial.board._transport_fault_report and trial.board._tx_paused
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    with pytest.raises(RuntimeError):
        em.review_interrupted_dispense(lambda _: pytest.fail("offered a disputed count"))
    intent, = em.get_authoritative_execution_bundle().resume.intents
    assert intent.dispense.observations == tuple(map(DispenseResult.decode, (first, last)))
    row = _delivery(trial, em)
    assert not row["credited"] and row["outstanding"] is None


def _burst(feed, first, second):
    # Both statuses are already on the port. A bounded read necessarily
    # leaves 68 bytes of the second frame inside the decoder.
    a, b = _status(first, 0), _status(second, 1)
    assert (len(a), len(b)) == (191, 205)
    assert feed(a + b) == 68


@pytest.mark.parametrize("second", [SIX, SEVEN], ids=["repeat", "conflict"])
def test_clear_waits_for_fragment_then_resolves_or_disputes(trial, feed, second):
    _clear(trial, feed)
    _burst(feed, SIX, second)
    trial.board.pump_send_queue()
    assert trial.board._pending_dispense
    _, held = _open(trial.factory, trial.em)
    assert not held.get_execution_resume_eligibility().get("review_dispense")
    assert feed() == 0
    assert not trial.credits and len(trial.sends) == 1
    if second == SIX:
        _assert_unresolved(trial)
        _advance(trial, feed)
    model, em = _open(trial.factory, trial.em)
    offered = em.get_execution_resume_eligibility().get("review_dispense")
    if second == SIX:
        assert offered
        _review_once(trial, model, em, 6)
    else:
        _assert_disputed(trial, em, SIX, second)


@pytest.mark.parametrize("second", [FULL, SIX], ids=["repeat", "conflict"])
def test_two_queued_status_chunks_preserve_dispatch_order(trial, feed, second):
    _burst(feed, FULL, second)
    trial.board.pump_send_queue()
    assert len(trial.sends) == 1 and not trial.credits
    assert feed() == 0
    if second == FULL:
        assert len(trial.sends) == 2 and trial.credits == [(trial.wid, trial.sid, 10)]
        return
    _, em = _open(trial.factory, trial.em)
    assert len(trial.sends) == 1 and not trial.credits
    _assert_disputed(trial, em, FULL, SIX)


def test_late_conflict_after_clear_cannot_reopen_review_on_failed_stage(trial, feed, monkeypatch):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    stage = conflict_stage(trial.em.execution_resume_file_path)
    create = os.open
    attempts = []

    def deny_stage(path, flags, *args, **kwargs):
        if Path(path) == stage and flags & os.O_CREAT:
            attempts.append(path)
            raise OSError(errno.ENOSPC, "stage unavailable")
        return create(path, flags, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", deny_stage)
        feed(_status(SEVEN, 1))
        feed(_status(SIX, 0))
        trial.board._block_dispatch_for_disconnect()
    assert len(attempts) == 1 and not stage.exists()
    assert trial.board._transport_fault_report and not trial.credits and len(trial.sends) == 1
    _, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert em.get_authoritative_execution_bundle().resume.state == "uncertain"
    assert _delivery(trial, em)["outstanding"] is None


def test_same_session_review_requires_later_verified_idle_status(trial, feed):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    feed(_status(SIX, 1))
    assert trial.board.array_recovery_boundary() == (123, trial.seq)
    _assert_unresolved(trial)
    assert not trial.credits and len(trial.sends) == 1
    _advance(trial, feed)
    model, em = _open(trial.factory, trial.em)
    ctrl = _fake_controller(model)
    ctrl.machine.array_recovery_boundary = trial.board.array_recovery_boundary
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    _, reopened = _open(trial.factory, em)
    assert _delivery(trial, reopened)["outstanding"] == 4


def test_release_replacement_failure_at_verified_transition_is_never_retried(trial, feed, monkeypatch):
    path = Path(trial.em.execution_resume_file_path)
    replace = os.replace
    attempts = []

    def interrupt(src, dst):
        if Path(dst) == path:
            attempts.append(path.read_bytes())
            if len(attempts) == 3:
                raise OSError(errno.EIO, "lost volume at release")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        _clear(trial, feed)
        feed(_status(SIX, 0))
        assert len(attempts) == 2
        _assert_unresolved(trial)
        _advance(trial, feed)
        _idle(trial.board, trial.seq + 1)
        trial.board._block_dispatch_for_disconnect()
        trial.board._block_dispatch_for_disconnect()
    assert len(attempts) == 3 and path.read_bytes() == attempts[-1]
    assert not trial.credits and len(trial.sends) == 1
    _assert_unresolved(trial)


@pytest.mark.parametrize("first", [SIX, FULL], ids=["clear", "normal"])
def test_final_ack_byte_releases_the_correct_action_once(trial, feed, first):
    if first == SIX:
        _clear(trial, feed)
    ack = _frame(bytes([mfr.CMD_QUEUE_ACK, trial.seq])
                 + _tlv(mfr.ACK_TLV_SEQ32, struct.pack("<I", trial.seq)))
    assert feed(_status(first, 0) + ack[:-1]) == len(ack) - 1
    trial.board.execution_timer.timeout.emit()
    assert not trial.credits and len(trial.sends) == 1
    assert feed(ack[-1:]) == 0
    trial.board.execution_timer.timeout.emit()
    if first == FULL:
        assert trial.credits == [(trial.wid, trial.sid, 10)] and len(trial.sends) == 2
    else:
        _assert_unresolved(trial)
        _advance(trial, feed)
        model, em = _open(trial.factory, trial.em)
        _review_once(trial, model, em, 6)
        assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("first", [SIX, FULL], ids=["clear", "normal"])
@pytest.mark.parametrize("loss", ["closed", "crc", "deadline", "generation", "delivery"])
def test_missing_or_untrusted_suffix_never_releases(trial, feed, first, loss, monkeypatch):
    board = trial.board
    if first == SIX:
        _clear(trial, feed)
    suffix = _frame(bytes([mfr.CMD_QUEUE_ACK, trial.seq]))
    assert feed(_status(first, 0) + suffix[:2]) == 2
    reader = board.reader
    if loss == "closed":
        assert not reader._read_batch()
        assert reader.receive_snapshot()["expired_fragments"]
    elif loss == "crc":
        board.ser.append_inbound(suffix[2:-1] + bytes([suffix[-1] ^ 1]))
        assert not reader._read_batch()
        assert reader.receive_snapshot()["crc_errors"]
    elif loss == "generation":
        board.reader = mfr.SerialReader(board.ser)
        board.reader._record_valid_frame("status")
        board.reader.complete_frame(1)
    elif loss == "delivery":
        reader.fail_delivery()
        board.ser.append_inbound(suffix[2:])
        for signal, frame in reader._read_batch():
            signal.emit(frame)
    else:
        start = board._pending_dispense.dispense_drain_started_ns
        now = start + board._mcu_response_timeout_ms * 1_000_000
        with monkeypatch.context() as patch:
            patch.setattr(mfr.time, "monotonic_ns", lambda: now)
            feed(suffix[2:])
    board.pump_send_queue()
    if loss in ("closed", "crc", "deadline"):
        assert board._transport_fault_report["fault_code"] == "dispense_unverified"
    board._block_dispatch_for_disconnect()
    assert not trial.credits and len(trial.sends) == 1
    _, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    assert _delivery(trial, em)["outstanding"] is None


def test_short_read_at_exact_frame_boundary_does_not_hide_a_queued_conflict(trial, feed, monkeypatch):
    port = trial.board.ser
    read = port.read
    with monkeypatch.context() as patch:
        patch.setattr(port, "read", lambda n: read(min(n, 191)))
        assert feed(_status(FULL, 0) + _status(SIX, 1)) == 0
    assert trial.board.reader.receive_snapshot()["read_backlog"]
    assert not trial.credits and len(trial.sends) == 1
    feed()
    _, em = _open(trial.factory, trial.em)
    _assert_disputed(trial, em, FULL, SIX)
    assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("first, second", [(SIX, SIX), (SIX, SEVEN), (FULL, FULL), (FULL, SIX)],
                         ids=["cancel-repeat", "cancel-conflict", "success-repeat", "success-conflict"])
def test_new_fragment_during_checkpoint_write_defers_release(trial, feed, first, second):
    board = trial.board
    if first == SIX:
        _clear(trial, feed)
    cmd = board._pending_dispense
    save = cmd.dispense_writer
    suffix = _status(second, 1)
    calls = []

    def save_during_rx(result):
        calls.append(result)
        save(result)
        board.ser.append_inbound(suffix[:1])
        assert not board.reader._read_batch()

    cmd.dispense_writer = save_during_rx
    assert feed(_status(first, 0)) == 1
    assert board._pending_dispense is cmd and not trial.credits and len(trial.sends) == 1
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    _, held = _open(trial.factory, trial.em)
    assert not held.get_execution_resume_eligibility().get("review_dispense")
    assert not held.get_execution_resume_eligibility()["can_activate_runtime"]
    feed(suffix[1:])
    assert calls == [DispenseResult.decode(first)]
    if first == second == FULL:
        assert trial.credits == [(trial.wid, trial.sid, 10)] and len(trial.sends) == 2
        return
    assert not trial.credits and len(trial.sends) == 1
    if first == second == SIX:
        _assert_unresolved(trial)
        _advance(trial, feed)
        model, em = _open(trial.factory, trial.em)
        _review_once(trial, model, em, 6)
    else:
        _, em = _open(trial.factory, trial.em)
        _assert_disputed(trial, em, first, second)


@pytest.mark.parametrize("first, second", [(FULL, SIX), (SIX, SEVEN)], ids=["full-first", "partial-first"])
def test_clear_confirmation_itself_can_dispute_an_earlier_chunk(trial, feed, first, second):
    _clear(trial, feed)
    feed(_status(first, 1))
    assert trial.board._waiting_for_post_clear_status
    feed(_status(second, 0))
    assert not trial.board._waiting_for_post_clear_status
    trial.board.pump_send_queue()
    assert not trial.credits and len(trial.sends) == 1
    _, em = _open(trial.factory, trial.em)
    _assert_disputed(trial, em, first, second)


@pytest.mark.parametrize("late", [SEVEN, FULL], ids=["seven", "ten"])
def test_late_conflict_total_write_failure_stops_live_and_reopened_review(trial, feed, monkeypatch, late):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    path = Path(trial.em.execution_resume_file_path)
    before = path.read_bytes()

    def unavailable(document):
        raise OSError(errno.EIO, "volume unavailable")

    monkeypatch.setattr(trial.em, "_save_active_execution_resume", unavailable)
    feed(_status(late, 1))
    assert trial.board._transport_fault_report and trial.board._tx_paused
    assert not trial.credits and len(trial.sends) == 1
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    assert trial.board.array_recovery_boundary() is None
    # Terminate the session without a successful final write. Even a fresh
    # controller connection cannot retrospectively prove this count.
    trial.board._block_dispatch_for_disconnect()
    assert path.read_bytes() == before
    _assert_unresolved(trial)


def _assert_unresolved(trial):
    model, em = _open(trial.factory, trial.em)
    with pytest.raises(RuntimeError):
        Controller.review_interrupted_dispense(_fake_controller(model), em,
                                               lambda _: pytest.fail("approval offered"))
    with pytest.raises(RuntimeError):
        model.load_authoritative_execution_runtime()
    row = _delivery(trial, em)
    assert row["saved"] == 0 and not row["credited"] and row["outstanding"] is None
    assert em.progress_data[trial.wid]["reagents"][trial.sid]["added_droplets"] == 0
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    return em


def test_repeated_idle_after_clear_is_not_a_new_receipt_frontier(trial, feed):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    for chunk in (1, 0, 1, 0):
        feed(_status(SIX, chunk))
    _assert_unresolved(trial)
    assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("late", ["conflict", "duplicate_fields", "invalid_reason", *TRUNCATED_RECEIPTS])
def test_process_exit_during_total_storage_loss(tmp_path, experiment_model_factory, late):
    """A disposable child loses its volume and exits without any Qt teardown."""
    run = tmp_path / "child"
    run.mkdir()
    script = """
import errno, json, os, sys
from pathlib import Path
from tests import conftest
sys.path.insert(0, str(conftest.REPO_ROOT / 'tests'))
from PySide6.QtWidgets import QApplication
from test_dispense_receipt_conflict import ArrayTrial, FULL, SIX
from test_recovery_reader_boundaries import _clear, _connect_fake_reader, _status, _ambiguous
from test_regulator_motion_recovery import machine
app = QApplication.instance() or QApplication([])
folder = Path(sys.argv[1])
factory = conftest.experiment_model_factory.__wrapped__(folder)
fixture = machine.__wrapped__(app, conftest.test_profile.__wrapped__(), folder)
trial = ArrayTrial(factory, next(fixture))
board = trial.board
feed = _connect_fake_reader(board)
_clear(trial, feed)
feed(_status(SIX, 0))
em = trial.em
path = Path(em.execution_resume_file_path)
before = path.read_bytes()
(folder / 'plate.json').write_text(json.dumps(dict(
    experiment_file_path=em.experiment_file_path, experiment_dir_path=em.experiment_dir_path,
    sid=trial.sid, wid=trial.wid)))
def offline(doc):
    raise OSError(errno.EIO, "lost volume")
em._save_active_execution_resume = offline
feed(_status(FULL, 1) if sys.argv[2] == "conflict" else _ambiguous(sys.argv[2]))
board.pump_send_queue()
assert path.read_bytes() == before and board._transport_fault_report
assert not trial.credits and len(trial.sends) == 1 and board._tx_paused
os._exit(51)
"""
    result = subprocess.run([sys.executable, "-B", "-c", script, str(run), late],
                            cwd=Path(__file__).resolve().parents[1], timeout=60, capture_output=True)
    assert result.returncode == 51, result.stderr[-1500:]
    plate = SimpleNamespace(**json.loads((run / "plate.json").read_text()))
    source = SimpleNamespace(em=plate, factory=experiment_model_factory, wid=plate.wid, sid=plate.sid)
    for _ in range(2):
        em = _assert_unresolved(source)
        resume = em.get_authoritative_execution_bundle().resume
        assert resume.state == "uncertain" and not resume.reviews
        assert resume.intents[0].dispense.result == DispenseResult.decode(SIX)
        assert em.has_interrupted_dispense()


def _ambiguous(kind):
    if kind in TRUNCATED_RECEIPTS:
        return _status(SEVEN, 1, receipt_field=TRUNCATED_RECEIPTS[kind])
    if kind == "invalid_reason":
        return _status(SEVEN[:-1] + b"\x00", 1)
    a, b = {"duplicate_fields": (SIX, SEVEN), "reverse": (SEVEN, SIX),
            "identical_fields": (SIX, SIX)}[kind]
    return _frame(_status(a, 1)[2:-2] + _tlv(0x59, b))


@pytest.mark.parametrize("kind", ["duplicate_fields", "reverse", "identical_fields", "invalid_reason",
                                  *TRUNCATED_RECEIPTS])
@pytest.mark.parametrize("when", ["before_wait", "after_ack", "before_disconnect", "shutdown", "new_session"])
def test_unusable_evidence_cannot_be_repaired_by_transition(trial, feed, monkeypatch, kind, when):
    board = trial.board
    caps = board._transport_capabilities
    _clear(trial, feed)
    feed(_status(SIX, 0))
    path = Path(trial.em.execution_resume_file_path)
    held = path.read_bytes()
    assert trial.em.has_interrupted_dispense()
    if when == "after_ack":
        wait = board.wait_ms(10)
        feed(_ack(mfr.CMD_QUEUE_ACK, wait.command_number,
                  _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED]))))
    if when in ("shutdown", "new_session"):
        board.disconnect_board()
        goodbye = board._goodbye_seq32
        feed(_ack(mfr.BYE_ACK, goodbye))
    if when == "new_session":
        feed(_ack(mfr.BYE_DONE, goodbye))
        feed = _connect_fake_reader(board)
        monkeypatch.setattr(mfr.secrets, "randbits", lambda _: 456)
        board.begin_log_thread = lambda: True
        board._send_hello()
        feed(_ack(mfr.HELLO_ACK, board._next_ctl_seq32 - 1,
                  _tlv(mfr.ACK_TLV_CAPABILITIES, struct.pack("<I", caps))))

    def offline(_):
        raise OSError(errno.ENOSPC, "no checkpoint storage")

    with monkeypatch.context() as patch:
        patch.setattr(trial.em, "_save_active_execution_resume", offline)
        feed(_ambiguous(kind))
    assert board._transport_fault_report["fault_code"] == "dispense_unverified"
    assert board._tx_paused and not board._dispense_review
    feed(_status(SIX, 1))
    if when == "shutdown":
        feed(_ack(mfr.BYE_DONE, goodbye))
        assert board.ser is None
    elif when == "before_disconnect":
        board.disconnect_board()
        goodbye = board._goodbye_seq32
        feed(_ack(mfr.BYE_ACK, goodbye))
        feed(_ack(mfr.BYE_DONE, goodbye))
        assert board.ser is None
    else:
        _idle(board, 0 if when == "new_session" else trial.seq + 1)
    board.pump_send_queue()
    assert path.read_bytes() == held
    assert not trial.credits and len(trial.sends) == 1
    for _ in range(2):
        reopened = _assert_unresolved(trial)
        board.model.experiment_model = reopened
        for kind in mfr.DISPENSE_COMMAND_TYPES:
            assert not board.add_command_to_queue(kind, 10, 0, 0)
            assert not board.send_command_to_board(mfr.Command(1, kind, 10, 0, 0))
    assert len(trial.sends) == 1


@pytest.mark.parametrize("status", [
    _status(_outcome(session=987, counts=(7,) * 4, reason=2), 1),
    _status(SIX, 1, receipt_field=b""),
    _status(SIX, 1, receipt_field=_tlv(0xFE, _tlv(0x59, SEVEN) + b"\x59")),
], ids=["other_session", "absent", "opaque"])
def test_unrelated_status_preserves_clean_hold(trial, feed, status):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    feed(status)
    assert not trial.board._transport_fault_report
    _assert_unresolved(trial)
    _advance(trial, feed)
    _review_once(trial, *_open(trial.factory, trial.em), 6)
    assert len(trial.sends) == 1 and not trial.credits


def test_unusable_receipt_in_clear_batch_cannot_be_ignored(trial, feed):
    _clear(trial, feed)
    assert feed(_status(SIX, 0) + _ambiguous("invalid_reason")) == 68
    feed()
    assert trial.board._transport_fault_report and not trial.board._dispense_review
    feed(_status(SIX, 0))
    assert not trial.credits and len(trial.sends) == 1
    _assert_unresolved(trial)


@pytest.mark.parametrize("kind", ["invalid_reason", *TRUNCATED_RECEIPTS])
def test_first_unusable_receipt_leaves_attached_intent_blocked(trial, feed, kind):
    _clear(trial, feed)
    feed(_ambiguous(kind))
    feed(_status(SIX, 0))
    assert trial.board._transport_fault_report and not trial.board._dispense_review
    em = _assert_unresolved(trial)
    assert em.has_interrupted_dispense()
    assert not trial.board.send_command_to_board(mfr.Command(1, "DISPENSE_PRINT", 1, 0, 0))
    assert len(trial.sends) == 1 and not trial.credits


def test_lost_fragment_does_not_hide_a_later_dispute(trial, feed):
    _clear(trial, feed)
    ack = _frame(bytes([mfr.CMD_QUEUE_ACK, trial.seq]))
    assert feed(_status(SIX, 0) + ack[:2]) == 2
    trial.board.ser.append_inbound(ack[2:-1] + bytes([ack[-1] ^ 1]))
    assert not trial.board.reader._read_batch()
    trial.board.pump_send_queue()
    assert trial.board._transport_fault_report
    trial.board.ser.append_inbound(_status(SEVEN, 1))
    batch = trial.board.reader._read_batch()
    assert len(batch) == 1
    for signal, frame in batch:
        signal.emit(frame)
    _, em = _open(trial.factory, trial.em)
    _assert_disputed(trial, em, SIX, SEVEN)
    assert not trial.credits and len(trial.sends) == 1


@pytest.mark.parametrize("mode", ["clean", "before_clear", "timeout", "no_bye_ack", "reused",
                                  "other_port", "backlog", "late", "wrong_session",
                                  "failed_delivery", "no_hello_ack", "late_after_hello"])
def test_clean_same_app_reconnect_needs_both_handshakes_and_fresh_status(trial, feed, mode, monkeypatch):
    board = trial.board
    caps = board._transport_capabilities
    if mode != "before_clear":
        _clear(trial, feed)
    feed(_status(SIX, 0))
    if mode == "backlog":
        board.reader.stamp_frame(_terminal(FULL), "status")
    board.disconnect_board()
    seq = board._goodbye_seq32
    if mode == "backlog":
        _assert_unresolved(trial)
        return
    if mode == "no_bye_ack":
        board._ack_timeout_by_key(board._ack_key(mfr.BYE_ACK, seq, None))
    else:
        feed(_ack(mfr.BYE_ACK, seq))
    _assert_unresolved(trial)
    if mode == "late":
        feed(_status(SEVEN, 1))
        _, em = _open(trial.factory, trial.em)
        _assert_disputed(trial, em, SIX, SEVEN)
        return
    if mode == "timeout":
        board._ack_timeout_by_key(board._ack_key(mfr.BYE_DONE, seq, None))
    else:
        feed(_ack(mfr.BYE_DONE, seq))
    assert board.ser is None
    _assert_unresolved(trial)
    send = _connect_fake_reader(board)
    if mode == "other_port":
        board.port = "ANOTHER"
    monkeypatch.setattr(mfr.secrets, "randbits", lambda n: 123 if mode == "reused" else 456)
    board.begin_log_thread = lambda: True
    board._send_hello()
    hello = board._next_ctl_seq32 - 1
    if mode != "no_hello_ack":
        send(_ack(mfr.HELLO_ACK, hello, _tlv(mfr.ACK_TLV_CAPABILITIES, struct.pack("<I", caps))))
    _assert_unresolved(trial)
    if mode == "failed_delivery":
        board.reader.fail_delivery()
    if mode == "late_after_hello":
        send(_status(SEVEN, 1))
        _, em = _open(trial.factory, trial.em)
        _assert_disputed(trial, em, SIX, SEVEN)
        return
    if mode == "wrong_session":
        feed_old = _terminal(seq=0, completed=0, session=123)
        board.reader.stamp_frame(feed_old, "status")
        board.update_status(feed_old)
    else:
        _idle(board, 0)
    assert not trial.credits and len(trial.sends) == 1
    if mode in ("clean", "before_clear"):
        assert board.array_recovery_boundary() == (456, 0)
        model, em = _open(trial.factory, trial.em)
        _review_once(trial, model, em, 6)
    else:
        _assert_unresolved(trial)


@pytest.mark.parametrize("mode", ["no_send", "no_ack", "ack_only", "busy", "not_completed",
                                  "wrong_ack", "stale_ack", "backlog", "conflict", "write_failure"])
def test_incomplete_transition_cannot_release_hold(trial, feed, mode, monkeypatch):
    board = trial.board
    _clear(trial, feed)
    feed(_status(SIX, 0))
    seq = trial.seq + 1
    for opcode in ("DISPENSE", "DISPENSE_PRINT", "DISPENSE_REFUEL"):
        assert not board.add_command_to_queue(opcode, 10, 0, 0)
        assert not board.send_command_to_board(mfr.Command(seq, opcode, 10, 0, 0))
    if mode != "no_send":
        wait = board.wait_ms(10)
        assert wait.status == "Sent"
    if mode == "stale_ack":
        ack = dict(ack_cmd=mfr.CMD_QUEUE_ACK, seq32=seq, seq8=seq, ack_result="accepted")
        board.reader.stamp_frame(ack, "ack", wait.lifecycle_ns["sent"] - 1)
        board._on_any_ack(ack)
    elif mode != "no_ack":
        feed(_ack(mfr.CMD_QUEUE_ACK, seq + int(mode == "wrong_ack"),
                  _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED]))))
    attempts = []

    def unavailable(document):
        attempts.append(document)
        raise OSError(errno.ENOSPC, "no space")

    if mode == "write_failure":
        monkeypatch.setattr(trial.em, "_save_active_execution_resume", unavailable)
    if mode == "backlog":
        board.reader.stamp_frame(_terminal(FULL), "status")
    if mode != "ack_only":
        frame = _terminal(seq=seq, completed=seq - int(mode == "not_completed"),
                          Last_retired=seq, cmd_depth=int(mode == "busy"))
        board.reader.stamp_frame(frame, "status")
        if mode == "conflict":
            late = _terminal(SEVEN, completed=trial.seq - 1, Last_retired=trial.seq)
            board.reader.stamp_frame(late, "status")
        board.update_status(frame)
        if mode == "conflict":
            board.update_status(late)
            _, em = _open(trial.factory, trial.em)
            _assert_disputed(trial, em, SIX, SEVEN)
    board.pump_send_queue()
    if mode == "write_failure":
        _idle(board, seq)
        assert len(attempts) == 1
        assert board._transport_fault_report and board._tx_paused
        assert not board.add_command_to_queue("DISPENSE", 10, 0, 123)
    _assert_unresolved(trial)
    assert not trial.credits and len(trial.sends) == 1
