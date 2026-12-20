"""HIL-6F.1 independent checks. Run alongside the untouched HIL-6F packet."""

import pytest

import Machine_FreeRTOS as mfr
from hil_6f_receipts import (
    Port, ack, check_plate, clear, machine, receipt, rx, snapshot, status, transition,
    trial, wait_ack,
)
from test_execution_dispense_recovery import _open


def field(seq, variant):
    value = receipt(seq, "six")
    if isinstance(variant, int):
        return value[:variant]  # Incomplete TLV inside a complete CRC-valid status.
    return {
        "none": b"",
        "opaque": bytes([0xFE, len(value) + 1]) + value + b"\x59",
        "extended": bytes([0x59, 255]) + value[2:],
        "matching": value,
        "competing": receipt(seq, "seven"),
        "twice": value + b"\x59",
    }[variant]


SHORT = list(range(1, 22))
CLEAN = ["none", "opaque", "matching"]
ALL = SHORT + CLEAN + ["competing", "extended", "twice"]


@pytest.mark.parametrize("variant", ALL)
def test_every_wire_split(qapp, variant):
    """Delay the rest of a valid outer frame after every possible first read."""
    port = Port()
    reader = mfr.SerialReader(port)
    wire = status(42, field(42, variant), depth=False)
    for cut in range(1, len(wire)):
        port.append_inbound(wire[:cut])
        assert not reader._read_batch(), cut
        state = reader.receive_snapshot()
        assert state["buffered_bytes"] == cut and state["frame_count"] == cut - 1
        port.append_inbound(wire[cut:])
        ((signal, decoded),) = reader._read_batch()
        assert decoded["__host_rx_sequence"] == cut
        if variant in ("none", "opaque"):
            assert "Dispense_result" not in decoded
        elif variant in ("matching", "competing"):
            result = decoded["Dispense_result"]
            assert (result["session"], result["sequence"]) == (123, 42)
            assert result["print_completed"] == (6 if variant == "matching" else 7)
        else:
            assert decoded["Dispense_result"] is None
        reader.complete_frame(cut)
    state = reader.receive_snapshot()
    assert state["processed_count"] == len(wire) - 1
    assert not any(state[n] for n in ("crc_errors", "payload_rejections", "buffered_bytes", "read_backlog"))


def held(trial, rx):
    clear(trial.board, rx)
    assert rx(status(trial.seq, receipt(trial.seq, "six"))) == 0
    _, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    return snapshot(em)


@pytest.mark.parametrize("variant", ALL)
def test_shutdown_split(trial, rx, monkeypatch, variant):
    """The last two bytes are the outer CRC. Wait for them during GOODBYE."""
    board = trial.board
    before = held(trial, rx)
    late = status(trial.seq, field(trial.seq, variant), depth=False)

    def split(data):
        if data != late:
            return rx(data)
        assert board._disconnect_in_progress
        board.ser.append_inbound(data[:-2])
        assert not board.reader._read_batch()
        assert board.reader.receive_snapshot()["buffered_bytes"] == len(data) - 2
        assert snapshot(trial.em) == before
        assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
        return rx(data[-2:])

    transition(trial, split, monkeypatch, "between", late)
    if variant not in CLEAN and variant != "competing":
        assert snapshot(trial.em) == before
    check_plate(trial, variant in CLEAN)


@pytest.mark.parametrize("variant", ["matching", "opaque", 1, 2, 20, 21, "extended", "twice", "competing"])
def test_idle_before_unread_suffix(trial, rx, variant):
    """A real ACK and synchronized idle arrive first, with a second status still unread."""
    board, seq = trial.board, trial.seq
    before = held(trial, rx)
    wait_ack(board, rx, seq)
    idle = status(seq + 1)
    late = status(seq + 1, field(seq, variant), depth=False, complete=True)
    assert len(idle) == 169
    assert rx(idle + late) == 90
    board.pump_send_queue()
    assert snapshot(trial.em) == before and not trial.credits and len(trial.sends) == 1
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    _, em = _open(trial.factory, trial.em)
    assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert rx(b"") == 0
    rx(idle)
    check_plate(trial, variant in CLEAN)
