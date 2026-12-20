"""
HIL-6F cross-branch acceptance probes. Run explicitly against a disposable
candidate with the HIL fixtures, as described in docs/hil_6f_verification.md.
The HIL branch itself predates the controller transition contract.
"""

import struct

import pytest

import Machine_FreeRTOS as mfr
from Controller import Controller
from test_execution_dispense_recovery import _fake_controller, _open
from test_execution_two_stock_workflow import _reload
from test_hil_tracked_array import machine, snapshot, trial
from test_regulator_motion_recovery import _outcome
from test_serial_reader import _frame, _tlv
from tests.fakes.fake_serial import FakeSerialMain


class Port(FakeSerialMain):
    @property
    def in_waiting(self):
        return len(self._buf)


def attach(board):
    board.port = "FAKE_MAIN"
    board.ser = port = Port()
    board.reader = reader = mfr.SerialReader(port)
    board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)
    reader.ackReceived.connect(board._on_any_ack)
    reader.status_received.connect(board.update_status)

    def receive(data):
        port.append_inbound(data)
        ((signal, frame),) = reader._read_batch()
        signal.emit(frame)
        stats = reader.receive_snapshot()
        assert not stats["crc_errors"] and not stats["payload_rejections"]
        if board.ser is port:
            assert stats["processed_count"] == stats["frame_count"]
        return stats["buffered_bytes"]

    return receive


@pytest.fixture
def rx(trial):
    yield attach(trial.board)
    trial.board._cancel_pending_acks()


def ack(code, seq, extra=b""):
    return _frame(bytes([code, seq & 255]) + _tlv(mfr.ACK_TLV_SEQ32, struct.pack("<I", seq)) + extra)


def telemetry(depth):
    # Preserve the two wire lengths and the absence of depth in chunk one.
    def zeros(tags, width):
        return b"".join(_tlv(tag, bytes(width)) for tag in tags)

    if depth:
        return (zeros(range(0x12, 0x16), 2) + zeros((0x30, 0x31), 4)
                + zeros(range(0x32, 0x35), 2) + zeros(range(0x70, 0x76), 4))
    return (zeros(range(0x20, 0x28), 4) + zeros(range(0x60, 0x63), 4)
            + zeros((0x63,), 2) + zeros((0x64,), 4) + zeros((0x40, 0x41), 2)
            + zeros((0x80, 0x81), 4))


def status(seq, tail=b"", session=123, *, depth=True, complete=False):
    """CRC covers the actual payload, including any malformed final field."""
    counters = (0, seq - int(bool(tail) and not complete), seq, seq, seq, 0)
    fields = b"".join(_tlv(0x50 + i, struct.pack("<I", n))
                      for i, n in enumerate(counters) if i or depth)
    motion = struct.pack("<7B6I", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, session, 0, 0)
    stack = _tlv(0x90, bytes(2)) + _tlv(0x91, bytes(1)) + _tlv(0x92, bytes(4))
    return _frame(bytes([mfr.CMD_STATUS]) + telemetry(depth) + fields + _tlv(0x56, bytes(1))
                  + _tlv(0x57, bytes(1)) + _tlv(0x58, motion) + stack + tail)


def receipt(seq, kind):
    six = _tlv(0x59, _outcome(seq=seq, counts=(6,) * 4, reason=2))
    seven = _tlv(0x59, _outcome(seq=seq, counts=(7,) * 4, reason=2))
    return {
        "ten": _tlv(0x59, _outcome(seq=seq)),
        "six": six, "seven": seven, "six_seven": six + seven, "seven_six": seven + six,
        "invalid": seven[:-1] + b"\x00", "same_field": six + six,
        "short": _tlv(0x59, seven[2:-1]), "overrun": seven[:-1], "tag_only": seven[:1],
        "bad_length": b"\x59\x15" + seven[2:],
        "other": _tlv(0x59, _outcome(seq=seq, session=987, counts=(7,) * 4, reason=2)),
    }[kind]


def clear(board, rx):
    assert board.clear_command_queue()
    assert not rx(ack(mfr.CLEAR_ACK, board._pending_clear_request["seq32"]))
    assert board._waiting_for_post_clear_status


def wait_ack(board, rx, seq):
    cmd = board.wait_ms(10)
    assert cmd.status == "Sent" and cmd.command_number == seq + 1
    rx(ack(mfr.CMD_QUEUE_ACK, cmd.command_number,
           _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED]))))


def transition(trial, rx, patch, point, late):
    board, seq = trial.board, trial.seq
    caps = board._transport_capabilities
    if point in ("before_wait", "before_bye"):
        rx(late)
    if point in ("before_wait", "after_ack"):
        if not board._transport_fault_report:
            wait_ack(board, rx, seq)
        if point == "after_ack":
            rx(late)
        rx(status(seq + 1))
        return

    board.disconnect_board()
    bye = board._goodbye_seq32
    rx(ack(mfr.BYE_ACK, bye))
    if point == "between":
        rx(late)
    rx(ack(mfr.BYE_DONE, bye))
    assert board.ser is None
    rx = attach(board)
    patch.setattr(mfr.secrets, "randbits", lambda _: 456)
    board.begin_log_thread = lambda: True
    board._send_hello()
    rx(ack(mfr.HELLO_ACK, board._next_ctl_seq32 - 1,
           _tlv(mfr.ACK_TLV_CAPABILITIES, struct.pack("<I", caps))))
    if point == "after_hello":
        rx(late)
    rx(status(0, session=456))


def check_plate(trial, should_accept):
    """Attempt any offered decision. Check its actual effect on a second fresh model."""
    trial.board.pump_send_queue()
    model, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
    ctrl = _fake_controller(model)
    offered = bool(em.get_execution_resume_eligibility().get("review_dispense"))
    before = snapshot(em)
    if offered:
        assert not Controller.review_interrupted_dispense(ctrl, em, lambda _: False)
        assert snapshot(em) == before
        assert Controller.review_interrupted_dispense(ctrl, em, lambda _: True)
    else:
        with pytest.raises(RuntimeError):
            Controller.review_interrupted_dispense(ctrl, em, lambda _: pytest.fail("Unexpected decision"))
        assert before == snapshot(em)
    model, em = _reload(trial.factory, em) if offered else _open(trial.factory, em)
    _, doc, wells = snapshot(em).decode()
    added = wells[trial.wid]["reagents"][trial.sid]["added_droplets"]
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert not trial.credits and len(trial.sends) == 1
    assert (offered, len(doc.reviews), added) == ((True, 1, 6) if should_accept else (False, 0, 0))
    if offered:
        with pytest.raises(RuntimeError):
            Controller.review_interrupted_dispense(_fake_controller(model), em,
                                                   lambda _: pytest.fail("Second approval"))
        assert model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid) == 4
    else:
        assert not em.get_execution_resume_eligibility()["can_activate_runtime"]
        assert snapshot(em) == before


@pytest.mark.parametrize("kind", ["six", "seven", "six_seven", "seven_six", "invalid",
                                  "same_field", "short", "overrun", "tag_only", "bad_length", "other"])
@pytest.mark.parametrize("point", ["before_wait", "before_bye", "between", "after_hello", "after_ack"])
def test_late_receipt(trial, rx, monkeypatch, kind, point):
    clear(trial.board, rx)
    rx(status(trial.seq, receipt(trial.seq, "six")))
    _, em = _open(trial.factory, trial.em)
    _, doc, _ = snapshot(em).decode()
    assert doc.state == "uncertain" and doc.intents[0].dispense.result.print_completed == 6
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    transition(trial, rx, monkeypatch, point, status(trial.seq, receipt(trial.seq, kind), depth=False))
    check_plate(trial, kind in ("six", "other"))


@pytest.mark.parametrize("kind", ["invalid", "six_seven", "short", "overrun", "tag_only", "bad_length"])
@pytest.mark.parametrize("order", ["before_clear", "after_clear"])
def test_unusable_first(trial, rx, monkeypatch, order, kind):
    board, seq = trial.board, trial.seq
    first = status(seq, receipt(seq, kind))
    if order == "before_clear":
        rx(first)
    clear(board, rx)
    if order == "after_clear":
        rx(first)
    # A good six cannot restore the approval path after evidence loss.
    six = status(seq, receipt(seq, "six"))
    rx(six)
    transition(trial, rx, monkeypatch, "before_bye", six)
    check_plate(trial, False)


@pytest.mark.parametrize("first,second", [
    ("ten", "six"), ("six", "ten"), ("ten", "ten"), ("six", "six"), ("six", "other"),
    ("six", "bad_length"), ("ten", "bad_length"),
])
def test_burst_before_next_dispatch(trial, rx, first, second):
    board, seq = trial.board, trial.seq
    if first == "six":
        clear(board, rx)
    a = status(seq, receipt(seq, first), complete=first == "ten")
    b = status(seq, receipt(seq, second), depth=False, complete=second == "ten")
    assert (len(a), len(b)) == (191, 205)
    assert rx(a + b) == 68
    board.pump_send_queue()
    assert len(trial.sends) == 1 and not trial.credits
    _, interim = _open(trial.factory, trial.em)
    assert not interim.get_execution_resume_eligibility().get("review_dispense")
    assert rx(b"") == 0
    board.pump_send_queue()
    if first == second == "ten":
        assert trial.credits == [(trial.wid, trial.sid, 10)] and len(trial.sends) == 2
        _, _, wells = trial.sends[1][1].decode()
        assert wells[trial.wid]["reagents"][trial.sid]["added_droplets"] == 10
        return
    clean = first == "six" and second in ("six", "other")
    if clean:
        wait_ack(board, rx, seq)
        rx(status(seq + 1))
    check_plate(trial, clean)
