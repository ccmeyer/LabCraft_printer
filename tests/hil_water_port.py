"""Free-running byte peer. Knows commands and telemetry, never the test stages or Qt model."""
from queue import Empty, Queue
from time import monotonic

import Machine_FreeRTOS as mcu
from rack_transfer_helpers import final_backoff
from test_hil_d04 import _Port, _ack, _frame, _outcome, _status, _tlv


class WaterSerial(_Port):
    """Echo the requested UART settings without opening an OS device."""

    def open_fake(self, port, baud, *, timeout, write_timeout, exclusive):
        self.name = self.port = port
        self.baudrate = baud
        self.timeout, self.write_timeout, self.exclusive = timeout, write_timeout, exclusive
        return self


class WaterPort(WaterSerial):
    def __init__(self, fault=None):
        super().__init__()
        self.fault = fault
        self.commands = Queue()
        self.sent = [0, 0]
        self.session = self.seq = self.drops = self.dispenses = 0
        self.position = [0, 0, 0]
        self.syringes = [0, 0]
        self.targets = [1638, 1638]
        self.active = [False, False]
        self.width = [1000, 1000]
        self.paused = self.receipt = self.running = self.done = False
        self.settle = 0
        self.next_sample = 0
        self.chunk = 0

    def write(self, data):
        count = super().write(data)
        if self.fault == "partial" and data[2] == mcu.CMD_MAP["OPEN_GRIPPER"]:
            return count - 1
        self.commands.put(bytes(data))
        return count

    def read(self, size):
        # Only SerialReader runs the controller side. Every reply derives from
        # bytes actually received, including the random HELLO session and B1.
        if not self.in_waiting:
            try:
                wait = min(.015, max(0, self.next_sample - monotonic())) if self.session else .015
                self._command(self.commands.get(timeout=wait))
            except Empty:
                if self.session and not self.done and monotonic() >= self.next_sample:
                    self._status()
        return super().read(size) if self.in_waiting and self.is_open else b""

    def _command(self, frame):
        def value(tag):
            return int.from_bytes(fields.get(tag, b""), "little")

        fields = mcu.parse_tlvs(frame[4:-2])
        op, seq = frame[2], value(mcu.ACK_TLV_SEQ32)
        a, b = value(mcu.Command.TAG_P1), value(mcu.Command.TAG_P2)
        if op == mcu.HELLO:
            self.session = b
            caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION | mcu.TRANSPORT_CAP_DISPENSE_RESULT
            self.append_inbound(_ack(mcu.HELLO_ACK, seq, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little"))))
            self.next_sample = monotonic() + .025
            return
        if op == mcu.GOODBYE:
            self.done = True
            self.append_inbound(_ack(mcu.BYE_ACK, seq) + _ack(mcu.BYE_DONE, seq + int(self.fault == "bye")))
            return
        name = next(n for n, v in mcu.CMD_MAP.items() if v == op)
        if name in ("PAUSE", "RESUME"):
            self.paused = name == "PAUSE"
            if self.paused and self.fault in ("race", "early"):
                self.finish()
            self.next_sample = monotonic() + .012
            return
        self.seq, self.receipt = seq, False
        self.append_inbound(_ack(mcu.CMD_QUEUE_ACK, seq, _tlv(mcu.ACK_TLV_RESULT, b"\x01")))
        if name == "HOME_Z":
            self.position[2] = final_backoff(value(mcu.Command.TAG_P3))
        elif name == "HOME_XY":
            self.position[:2] = [final_backoff(value(mcu.Command.TAG_P3))] * 2
        elif name == "HOME_PR_BOTH":
            self.syringes = [250, 250]
        elif name == "ABSOLUTE_XY":
            self.position[:2] = [a, b]
        elif name == "ABSOLUTE_Z":
            self.position[2] = b
        elif name.endswith(("_P", "_R")):
            index = "PR".index(name[-1])
            if name.startswith("ABSOLUTE_PRESSURE"):
                self.targets[index] = a
            elif name.startswith("SET_WIDTH"):
                self.width[index] = a
            else:
                self.active[index] = name.startswith("REGULATE")
                self.settle = 4
        elif name == "DISPENSE":
            self.running = True
            self.dispenses += 1
            self.finish_at = monotonic() + .50
        # Status alternates independently of acceptance, as in Comm::statusTask.

    def finish(self):
        self.receipt, self.running = True, False
        self.drops += 10

    def _status(self):
        if self.running and not self.paused and monotonic() >= self.finish_at:
            self.finish()
        self.next_sample = monotonic() + .050
        bad = self.paused and self.fault == "session"
        result = _outcome(seq=self.seq, session=self.session + bad)
        xyz = list(self.position)
        if self.paused and self.fault == "position":
            xyz[0] += 100
        options = dict(position=xyz, completed=self.seq - int(self.running), paused=self.paused)
        if not self.receipt:
            options["receipt_field"] = b""
        measured = [v if on else 1638 for v, on in zip(self.targets, self.active)]
        if self.settle:
            self.settle -= 1
            measured[1] = 1800
        if self.fault == "pressure" and self.paused:
            measured[0] = 6007
        active = [v and (not self.paused or self.fault == "early") for v in self.active]
        values = {0x12: measured[0], 0x13: measured[1], 0x14: self.targets[0], 0x15: self.targets[1],
                  0x23: self.syringes[0], 0x24: self.syringes[1], 0x30: self.drops, 0x32: self.width[0],
                  0x33: self.width[1], 0x34: 20, 0x40: active[0], 0x41: active[1]}
        chunk = self.chunk
        self.chunk = 1 - chunk
        raw = _status(result, chunk, **options)
        tags = mcu.parse_tlvs(raw[3:-2])
        for tag in tags.keys() & values.keys():
            tags[tag] = int(values[tag]).to_bytes(len(tags[tag]), "little")
        self.append_inbound(_frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in tags.items())))
        self.sent[chunk] += 1
        if self.paused and chunk == 0 and self.fault in ("race", "early"):
            # End each paused burst on XYZ. A slow disk save can miss the
            # host's first dispatch window. Every subsequent drained boundary
            # still leaves depth first after Resume, with no lost/extra halves.
            self._status()
