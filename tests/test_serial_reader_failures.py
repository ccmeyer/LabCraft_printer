import struct

import pytest

import Machine_FreeRTOS as mfr
from tests.fakes.fake_serial import FakeSerialMain


def _frame(payload: bytes) -> bytes:
    crc = mfr.crc16_x25(payload)
    return bytes([mfr.START_BYTE, len(payload)]) + payload + struct.pack("<H", crc)


def test_serial_reader_ignores_malformed_ack_and_continues(qapp, fake_serial_main):
    malformed_ack = b""
    good_status = bytes(
        [
            mfr.CMD_STATUS,
            mfr.TAG_CURR_CMD,
            4,
            4,
            0,
            0,
            0,
            mfr.TAG_LAST_CMD,
            4,
            3,
            0,
            0,
            0,
        ]
    )
    stream = _frame(malformed_ack) + _frame(good_status)
    fake_serial_main.append_inbound(stream)

    reader = mfr.SerialReader(fake_serial_main)
    statuses = []
    acks = []
    reader.status_received.connect(statuses.append)
    reader.ackReceived.connect(acks.append)

    reader.run()

    assert len(statuses) == 1
    assert statuses[0]["Current_command"] == 4
    assert statuses[0]["Last_completed"] == 3
    assert acks == []


def _status_pair(negotiated):
    # LAB-99 pressure and position layouts, plus optional M3B/M5 records.
    def fields(width, *tags):
        return b"".join(bytes([tag, width]) + bytes(width) for tag in tags)

    common = fields(4, 0x52, 0x51, 0x53, 0x54, 0x55) + fields(1, 0x56, 0x57)
    if negotiated:
        common += bytes([0x58, 31]) + struct.pack("<7B6I", 1, *([0] * 9), 0xAA, 0, 0)
    common += fields(2, 0x90) + fields(1, 0x91) + fields(4, 0x92)
    if negotiated:
        common += bytes([0x59, 20]) + struct.pack("<II5HBB", 0xAA, 42, 10, 6, 6, 5, 5, 18, 3)
    status = bytes([mfr.CMD_STATUS])
    pressure = (fields(2, *range(0x12, 0x16)) + fields(4, 0x30, 0x31)
                + fields(2, 0x32, 0x33, 0x34) + fields(4, *range(0x70, 0x76), 0x50))
    position = (fields(4, *range(0x20, 0x28), 0x60, 0x61, 0x62) + fields(2, 0x63)
                + fields(4, 0x64) + fields(2, 0x40, 0x41) + fields(4, 0x80, 0x81))
    pair = _frame(status + pressure + common), _frame(status + position + common)
    assert tuple(map(len, pair)) == ((191, 205) if negotiated else (136, 150))
    return pair


class _Fragmented(FakeSerialMain):
    def __init__(self, stream, limits):
        super().__init__(stream)
        self.limits = iter(limits)

    @property
    def in_waiting(self):
        return len(self._buf)

    def read(self, n):
        assert 1 <= n <= 259
        return super().read(min(n, next(self.limits, n)))


def _read(port):
    reader = mfr.SerialReader(port)
    events = []
    reader.status_received.connect(lambda data: events.append(("status", data)))
    reader.ackReceived.connect(lambda data: events.append(("ack", data)))
    reader.resetReportReceived.connect(lambda data: events.append(("reset", data)))
    reader.run()
    state = reader.receive_snapshot()
    assert state["stopped"] and not state["delivery_failed"]
    assert state["peak_buffered_bytes"] <= 259 and state["buffered_bytes"] == 0
    assert state["frame_count"] == len(events)
    assert [frame["__host_rx_sequence"] for _, frame in events] == list(range(1, len(events) + 1))
    return events, state


@pytest.mark.parametrize("negotiated", [False, True])
@pytest.mark.parametrize("shift", [0, 1, -1, 2])
def test_alternating_status_recovers_every_intact_frame(qapp, negotiated, shift):
    a, b = _status_pair(negotiated)
    data = (a + b) * 60
    stream = bytes(shift) + data if shift >= 0 else data[1:]
    events, state = _read(FakeSerialMain(stream))
    assert [("cmd_depth" in d) for _, d in events] == ([True, False] * 60)[int(shift < 0):]
    assert state["raw_bytes"] == len(stream)
    assert state["discarded_bytes"] == (shift if shift >= 0 else len(a) - 1)
    if negotiated:
        assert all(d["Dispense_result"]["refuel_completed"] == 5 for _, d in events)


def test_one_inserted_or_missing_byte_at_every_position_retains_following_frames(qapp):
    for frame in _status_pair(True):
        suffix = _frame(bytes([mfr.CLEAR_ACK, 7])) + _frame(bytes([mfr.RESET_REPORT, 8]))
        for index in range(len(frame)):
            for damaged in (frame[:index] + frame[index + 1:],
                            frame[:index + 1] + b"\x7e" + frame[index + 1:]):
                events, state = _read(_Fragmented(damaged + suffix, [1, 2, 4, 1, 9]))
                expected = ["ack", "reset"]
                if damaged.startswith(frame):
                    expected.insert(0, "status")
                assert [kind for kind, _ in events] == expected, index
                assert state["raw_bytes"] == len(damaged + suffix)


def test_fragmented_max_size_with_embedded_valid_ack_is_one_frame(qapp):
    inner = _frame(bytes([mfr.CLEAR_ACK, 7]))
    # Unknown optional reset tag. Its value includes an entire valid wire frame.
    outer = _frame(bytes([mfr.RESET_REPORT, 9, 0xED, 251]) + inner.ljust(251, b"\xaa"))
    for split in range(1, len(outer)):
        events, _ = _read(_Fragmented(outer, [split]))
        assert [(kind, d["seq8"]) for kind, d in events] == [("reset", 9)]
    events, state = _read(_Fragmented(outer, [1] * len(outer)))
    assert len(events) == 1 and state["short_reads"] and not state["discarded_bytes"]


def test_noise_crc_invalid_length_payload_and_idle_tail_are_counted(qapp):
    ack = _frame(bytes([mfr.CLEAR_ACK, 7]))
    bad = ack[:-1] + bytes([ack[-1] ^ 1])
    noisy = b"\x01" * 9000 + b"\xaa\x00" + bad + _frame(bytes([mfr.RESET_REPORT]))
    events, state = _read(_Fragmented(noisy + b"\xaa\xff" + ack, []))
    assert [kind for kind, _ in events] == ["ack"]
    assert state["crc_errors"] == state["invalid_lengths"] == 1
    assert state["expired_fragments"] == state["payload_rejections"] == 1
    assert state["discarded_bytes"] == 9000 + 2 + len(bad) + 2
    assert state["last_rejection_ns"] and state["empty_reads"] == 1


def test_empty_short_read_is_not_a_boundary_and_recovery_keeps_arrival_time():
    decoder = mfr._SerialFrameBuffer()
    ack = _frame(bytes([mfr.HELLO_ACK, 1]))
    assert not decoder.feed(ack[:1], 1)
    assert not decoder.feed(b"", 2)
    assert decoder.feed(ack[1:], 3) == [(ack[2:-2], 3)]
    assert not decoder.feed(b"\xaa\xff" + ack, 4)
    assert not decoder.feed(b"", 4 + decoder.IDLE_NS - 1)
    assert decoder.feed(b"", 4 + decoder.IDLE_NS) == [(ack[2:-2], 4)]
    assert not decoder.data and not decoder.arrivals


def test_checksum_matches_original_for_every_byte_and_payload_length():
    def reference(payload):
        crc = 0xffff
        for byte in payload:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
        return crc

    data = bytes(range(256))
    for n in range(256):
        for payload in (bytes([n]), data[:n], data[n:] + data[:n]):
            assert mfr.crc16_x25(payload) == reference(payload)


def test_dense_marker_noise_has_bounded_storage_and_resumes_on_clean_data(qapp):
    a, b = _status_pair(True)
    garbage = b"\xaa" * 11520
    events, state = _read(_Fragmented(garbage + a + b, []))
    assert [kind for kind, _ in events] == ["status", "status"]
    assert state["crc_errors"] == state["discarded_bytes"] == len(garbage)
    assert state["peak_buffered_bytes"] == 259
