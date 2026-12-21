"""In-memory serial peer for the existing pressure suites and offline HIL."""

import struct
import time

import Machine_FreeRTOS as mcu
from .fake_serial import FakeSerialMain


def _frame(payload):
    return bytes([mcu.START_BYTE, len(payload)]) + payload + struct.pack("<H", mcu.crc16_x25(payload))


def _tlv(tag, raw):
    return bytes([tag, len(raw)]) + raw


class PressureBoard(FakeSerialMain):
    def read(self, n):
        # Model an idle port without closing it when the buffer empties.
        with self._lock:
            data = bytes(self._buf[:n])
            del self._buf[:n]
        if not data:
            time.sleep(0.001)
        return data

    def __init__(self, fault=None):
        super().__init__()
        self.seq = self.session = 0
        self.active = [0, 0]
        self.paused = False
        self.executing = False
        self.feedback = None
        self.pos = [0, 0]
        self.target = [1638, 1638]
        self.width = [0, 0]
        self.count = self.remaining = 0
        self.frequency = 0
        self.fault = fault
        self.sent = []

    def status(self, half):
        def field(tag, v, size=4):
            return _tlv(tag, int(v).to_bytes(size, "little"))
        completed = self.seq - int(self.executing)
        data = field(mcu.TAG_CURR_CMD, self.seq) + field(mcu.TAG_LAST_CMD, completed)
        data += field(mcu.TAG_LAST_ACCEPTED_CMD, self.seq) + field(mcu.TAG_LAST_RETIRED_CMD, completed)
        data += field(mcu.TAG_TRANSPORT_PAUSED, self.paused, 1) + field(mcu.TAG_PAUSE_WATERMARK_REACHED, 0, 1)
        data += field(mcu.TAG_PAUSE_AFTER_CMD, 0)
        data += _tlv(mcu.TAG_REGULATOR_MOTION, mcu.REGULATOR_STATUS_V1.pack(
            1, 0, 0, 0, 0, 0, 0, 0, 0, 0, self.session, 0, 0))
        if half:
            data += field(mcu.TAG_P_POS, self.pos[0]) + field(mcu.TAG_R_POS, self.pos[1])
            data += field(mcu.TAG_ACTIVE_P, self.active[0], 2) + field(mcu.TAG_ACTIVE_R, self.active[1], 2)
        else:
            data += field(mcu.TAG_CMD_DEPTH, 0)
            data += field(mcu.TAG_DROP_TOTAL, self.count) + field(mcu.TAG_DROP_REMAIN, self.remaining)
            data += field(mcu.TAG_DISP_FREQ, self.frequency, 2)
            for i, tags in enumerate(((mcu.TAG_PRINT_P, mcu.TAG_TAR_PRINT_P, mcu.TAG_PRINT_PW),
                                      (mcu.TAG_REFUEL_P, mcu.TAG_TAR_REFUEL_P, mcu.TAG_REFUEL_PW))):
                data += field(tags[0], (self.feedback or self.target)[i], 2) + field(tags[1], self.target[i], 2)
                data += field(tags[2], self.width[i], 2)
        return _frame(bytes([mcu.CMD_STATUS]) + data)

    def pairs(self, count):
        return (self.status(False) + self.status(True)) * count

    def write(self, data):
        written = super().write(data)
        opcode, seq = data[2], int.from_bytes(data[6:10], "little")
        self.sent.append(opcode)

        def ack(code, extra=b""):
            return _frame(bytes([code, seq & 255]) + _tlv(mcu.ACK_TLV_SEQ32, data[6:10]) + extra)
        if opcode == mcu.GOODBYE:
            self.append_inbound(ack(mcu.BYE_ACK) + ack(mcu.BYE_DONE))
            return written
        if opcode == mcu.HELLO:
            self.session = int.from_bytes(data[18:22], "little")
            caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION
            reply = ack(mcu.HELLO_ACK, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little")))
        else:
            self.seq = seq
            reply = ack(mcu.CMD_QUEUE_ACK, _tlv(mcu.ACK_TLV_RESULT, bytes([mcu.ACK_RESULT_ACCEPTED])))
            p1 = int.from_bytes(data[12:16], "little")
            cmd = mcu.CMD_MAP
            if opcode == cmd["HOME_PR_BOTH"]:
                self.pos = [250, 250]
            for i, port in enumerate(("P", "R")):
                if opcode == cmd["REGULATE_PRESSURE_" + port]:
                    self.active[i] = 1
                    if self.fault == "drift":
                        self.pos[i] += 20
                if opcode == cmd["DEREGULATE_PRESSURE_" + port]:
                    self.active[i] = 0
                if opcode == cmd["ABSOLUTE_PRESSURE_" + port]:
                    self.target[i] = p1
                if opcode == cmd["SET_WIDTH_" + port]:
                    self.width[i] = p1
            if opcode in (cmd["REFUEL_VACUUM_ENTER"], cmd["REFUEL_VACUUM_SET_TARGET"], cmd["REFUEL_VACUUM_EXIT"]):
                self.target[1] = p1
            if opcode == cmd["DISPENSE"]:
                self.frequency = int.from_bytes(data[18:22], "little")
                self.count = 75
                self.remaining = 0 if self.fault == "zero_remaining" else p1 - self.count
                reply += self.status(False)
                self.count, self.remaining = p1, 0
        self.append_inbound(reply + self.pairs(7))
        return written
