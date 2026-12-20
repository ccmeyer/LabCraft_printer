"""M9B. Mock UART through real Qt callbacks, two-well dispatch and durable reload."""
import errno
import os
import struct
from pathlib import Path

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from DispenseResult import DispenseResult
from ExecutionResumeStore import conflict_stage
from test_dispense_receipt_conflict import FULL, SIX, trial
from test_execution_dispense_recovery import _fake_controller, _open
from test_regulator_motion_recovery import _outcome, machine
from test_serial_reader import _frame, _tlv
from tests.fakes.fake_serial import FakeSerialMain


SEVEN = _outcome(counts=(7,) * 4, reason=2)


def _status(result, chunk):
    """Comm.cpp status fields. Only chunk 0 carries queue depth."""
    session, seq = struct.unpack_from("<II", result)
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
        extra = (zeros(range(0x20, 0x28), 4) + zeros(range(0x60, 0x63), 4)
                 + zeros((0x63,), 2) + zeros((0x64,), 4) + zeros((0x40, 0x41), 2)
                 + zeros((0x80, 0x81), 4))
    counters = b"".join(_tlv(tag, struct.pack("<I", value))
                        for tag, value in ((0x52, seq), (0x51, completed),
                                           (0x53, seq), (0x54, seq), (0x55, 0)))
    stack = zeros((0x90,), 2) + zeros((0x91,), 1) + zeros((0x92,), 4)
    return _frame(bytes([mfr.CMD_STATUS]) + extra + counters + zeros((0x56, 0x57), 1)
                  + _tlv(0x58, motion) + stack + _tlv(0x59, result))


class _Port(FakeSerialMain):
    @property
    def in_waiting(self):
        return len(self._buf)


@pytest.fixture
def feed(trial):
    board = trial.board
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
        assert stats["processed_count"] == stats["frame_count"]
        assert not stats["crc_errors"] and not stats["payload_rejections"]
        return stats["buffered_bytes"]

    yield deliver
    board._cancel_pending_acks()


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
    assert trial.em.get_execution_resume_eligibility()["review_dispense"]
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
    model, em = _open(trial.factory, trial.em)
    ctrl = _fake_controller(model)
    ctrl.machine.array_recovery_boundary = trial.board.array_recovery_boundary
    assert trial.board.array_recovery_boundary() == (123, trial.seq)
    with pytest.raises(RuntimeError, match="still report"):
        Controller.review_interrupted_dispense(ctrl, em, lambda _: pytest.fail("still reporting"))
    assert not trial.credits and len(trial.sends) == 1
    # Simulate later, separately completed recovery work in the same session.
    ctrl.machine.array_recovery_boundary = lambda: (123, trial.seq + 1)
    assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    _, reopened = _open(trial.factory, em)
    assert _delivery(trial, reopened)["outstanding"] == 4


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
    model, em = _open(trial.factory, trial.em)
    if first == second == SIX:
        _review_once(trial, model, em, 6)
    else:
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


def test_late_conflict_total_write_failure_stops_live_review(trial, feed, monkeypatch):
    _clear(trial, feed)
    feed(_status(SIX, 0))
    path = Path(trial.em.execution_resume_file_path)
    before = path.read_bytes()

    def unavailable(document):
        raise OSError(errno.EIO, "volume unavailable")

    monkeypatch.setattr(trial.em, "_save_active_execution_resume", unavailable)
    feed(_status(SEVEN, 1))
    assert trial.board._transport_fault_report and trial.board._tx_paused
    assert not trial.credits and len(trial.sends) == 1
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    assert trial.board.array_recovery_boundary() is None
    # No writer can revoke bytes already committed on inaccessible storage.
    assert path.read_bytes() == before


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
