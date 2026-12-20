"""M9B. Mock UART through real Qt callbacks, two-well dispatch and durable reload."""
import struct
from pathlib import Path

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from DispenseResult import DispenseResult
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


# M9B acceptance always runs with --runxfail. Keep the ordinary suite strict
# about each exact reproduction, including unexpected passes or other errors.
class MissedPostClearConflict(AssertionError):
    pass


class LostBindingAtFragment(AssertionError):
    pass


class EarlyDispatch(AssertionError):
    pass


@pytest.mark.parametrize("second", [SEVEN, FULL], ids=["seven", "ten"])
@pytest.mark.xfail(strict=True, raises=MissedPostClearConflict, reason="M9B R3, late conflict after Clear")
def test_later_status_can_still_dispute_a_cancelled_result(trial, feed, second):
    _clear(trial, feed)
    assert feed(_status(SIX, 0)) == 0
    assert not trial.board._waiting_for_post_clear_status
    assert feed(_status(second, 1)) == 0
    assert not trial.credits and len(trial.sends) == 1
    model, em = _open(trial.factory, trial.em)
    if em.get_execution_resume_eligibility().get("review_dispense"):
        assert not trial.board._transport_fault_report
        _review_once(trial, model, em, 6)
        raise MissedPostClearConflict("Approved six and left four despite a contradictory receipt")
    _assert_disputed(trial, em, SIX, second)


def _assert_disputed(trial, em, first, last):
    assert trial.board._transport_fault_report and trial.board._tx_paused
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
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
@pytest.mark.xfail(strict=True, raises=LostBindingAtFragment, reason="M9B R4, Clear loses pending binding")
def test_clear_waits_for_fragment_then_resolves_or_disputes(trial, feed, second):
    _clear(trial, feed)
    _burst(feed, SIX, second)
    assert feed() == 0
    assert not trial.credits and len(trial.sends) == 1
    model, em = _open(trial.factory, trial.em)
    offered = em.get_execution_resume_eligibility().get("review_dispense")
    if not offered and not trial.board._transport_fault_report:
        doc = em.get_authoritative_execution_bundle().resume
        assert not trial.board._pending_dispense and doc.state == "uncertain"
        intent, = doc.intents
        assert intent.dispense.result == DispenseResult.decode(SIX)
        raise LostBindingAtFragment("Only the initial six remain on hold after the reader drains")
    if second == SIX:
        assert offered
        _review_once(trial, model, em, 6)
    else:
        _assert_disputed(trial, em, SIX, second)


@pytest.mark.parametrize("second", [
    FULL,
    pytest.param(SIX, marks=pytest.mark.xfail(
        strict=True, raises=EarlyDispatch, reason="M9B R5, next well sent with a buffered fragment")),
], ids=["repeat", "conflict"])
def test_two_queued_status_chunks_preserve_dispatch_order(trial, feed, second):
    _burst(feed, FULL, second)
    prefix = len(trial.sends), len(trial.credits)
    assert feed() == 0
    if second == FULL:
        assert len(trial.sends) == 2 and trial.credits == [(trial.wid, trial.sid, 10)]
        return
    _, em = _open(trial.factory, trial.em)
    if prefix == (2, 1):
        assert trial.board._transport_fault_report and trial.board._tx_paused
        assert len(trial.sends) == 2 and len(trial.credits) == 1
        assert _delivery(trial, em)["credited"] == 0
        raise EarlyDispatch("The following dispense left before both queued statuses were processed")
    assert prefix == (1, 0)
    assert len(trial.sends) == 1 and not trial.credits
    _assert_disputed(trial, em, FULL, SIX)
