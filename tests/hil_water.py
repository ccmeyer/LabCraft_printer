"""One disposable real command queue and reader. No device factories or port opens."""

from PySide6.QtCore import QObject, QTimer
import Machine_FreeRTOS as mcu
from test_execution_dispense_recovery import _open
from test_hil_d04 import Peer, _ack, _frame, _outcome, _status, _tlv
from test_hil_four_wells import wait_history
from test_stream_history_responsiveness import _history, _make_model
from tools.qualification.hil import array_observer as obs, d04, d04_session as session
from tools.qualification.hil.batch import require


class WaterPeer(Peer):
    def __init__(self, run, profile, geometry, tmp_path, *, watch=lambda: None, fault=None):
        model = _make_model(tmp_path)
        stream = _history(model, 0, 96)
        self.trace = obs.Observer()
        self.probe = obs.HistoryProbe(QObject(), model.calibration_memory_store, stream, self.trace)
        super().__init__(run, profile, run.controller.configuration_safety_guard, self.probe, self.trace, geometry)
        self.fault = fault
        self.prompt = []
        self.sent = [0, 0]
        self.drops = 0
        self.width = [1000, 1000]
        self.target = [1638, 1638]
        self.active = [False, False]
        self.syringes = [0, 0]
        self.stage = None
        self.board = board = run.board
        self.ctrl = ctrl = run.controller
        # Discard all pre-homed fixture assumptions. No existing transport or position credit.
        run.mm.recover_after_board_reset()
        board.command_queue.clear_queue(reset_counter=True)
        board._transport_ready = board.homed = False
        board._gripper_ack_required = True
        board.machine_connected_signal.connect(lambda ok: ctrl.update_machine_connection_status(ok))
        board.homing_completed.connect(lambda: ctrl.home_complete_handler())
        board.require_gripper_confirmation.connect(self.prompt.append)
        board.disconnect_complete_signal.connect(lambda: run.mm.disconnect_machine())
        run.position = dict.fromkeys("XYZ", 0)
        run.last = 0
        ctrl.expected_location = None
        ctrl.expected_position = run.position.copy()
        self.capture = session.Adapter(self.capture, board._next_ctl_seq32, watch)

    def sample(self, *, dispense=False, paused=False, executing=False):
        fields = dict(position=tuple(self.run.position[k] for k in "XYZ"),
                      completed=self.run.last - int(executing), paused=paused)
        result = _outcome(seq=self.run.last, session=self.board._regulator_session)
        if not dispense:
            fields["receipt_field"] = b""
        measured = [target if active else 1638 for target, active in zip(self.target, self.active)]
        if self.fault == "pressure" and self.stage == "enable":
            measured[1] = 6007
        if self.fault == "vent" and self.stage == "stop":
            measured[0] = 1910
        values = {0x12: measured[0], 0x13: measured[1], 0x14: self.target[0], 0x15: self.target[1],
                  0x23: self.syringes[0], 0x24: self.syringes[1], 0x30: self.drops, 0x32: self.width[0],
                  0x33: self.width[1], 0x34: 20, 0x40: self.active[0], 0x41: self.active[1]}
        frames = []
        for chunk in range(2):
            raw = _status(result, chunk, **fields)
            tags = mcu.parse_tlvs(raw[3:-2])
            for tag in tags.keys() & values.keys():
                tags[tag] = int(values[tag]).to_bytes(len(tags[tag]), "little")
            frames.append(_frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in tags.items())))
            self.sent[chunk] += 1
        self.feed(b"".join(frames))

    def status(self, **fields):
        # B1 can repeat its receipt on release. Count only the original execution.
        if fields.get("dispense") and not self.run.mm.paused:
            self.drops += 10
        self.sample(**fields)
        if self.prompt:
            require(self.fault != "prompt", "No operator confirmation")
            self.capture.confirm_open(self.prompt.pop())
            transfer = self.board._rack_transfer
            transfer.confirm(transfer.prompt, True)
        if self.fault == "pickup" and self.run.transfers:
            raise ValueError("Lost contact during pickup")

    def step(self, name):
        ctrl = self.ctrl
        self.stage = name
        if name == "initial":
            assert not self.run.mm.motors_are_homed() and not self.run.mm.motors_are_enabled()
            hello = self.capture.hello
            self.board._send_hello()
            caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION
            if self.fault != "capability":
                caps |= mcu.TRANSPORT_CAP_DISPENSE_RESULT
            self.feed(_ack(mcu.HELLO_ACK, hello, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little"))))
            assert self.board._transport_ready and self.run.mm.machine_connected
        else:
            session.issue(ctrl, name)
        self.board.pump_send_queue()
        while self.run.queue:
            cmd = self.run.queue[0]
            assert cmd.status == "Sent" and cmd.command_number == self.run.last + 1
            self.run.last += 1
            self.feed(_ack(mcu.CMD_QUEUE_ACK, self.run.last, _tlv(mcu.ACK_TLV_RESULT, bytes([1]))))
            op = cmd.command_type
            if op == "HOME_Z":
                self.run.position["Z"] = 500
            elif op == "HOME_XY":
                self.run.position.update(X=500, Y=502 if self.fault == "xy" else 500)
            elif op == "HOME_PR_BOTH":
                self.syringes = [250, 251 if self.fault == "syringe" else 250]
            elif op.endswith(("_P", "_R")):
                i = "PR".index(op[-1])
                if op.startswith("ABSOLUTE_PRESSURE"):
                    self.target[i] = cmd.param1
                elif op.startswith("SET_WIDTH"):
                    self.width[i] = cmd.param1
                else:
                    self.active[i] = op.startswith("REGULATE")
            self.sample()
        for _ in range(6 if name == "enable" else 3):
            self.sample()
        self.capture.settled(name)

    def exercise(self, qtbot, factory):
        def wait():
            assert not self.board._pending_acks
            busy = bool(self.run.queue)
            if busy:
                assert len(self.run.credits) == 1 and self.run.queue[0].command_type == "DISPENSE"
            wait_history(qtbot, self.probe, lambda: self.sample(executing=busy))
            self.capture.check()

        session.run_offline(self, wait)
        return self.capture.collector.route, self.trace.events, obs.snapshot(_open(factory, self.run.experiment)[1])

    def workload(self, wait):
        timer = QTimer()
        timer.timeout.connect(lambda: self.trace.record("beat"))
        timer.start(5)
        try:
            d04.run_offline(self, self.probe, wait)
        finally:
            timer.stop()

    def clearance(self):
        return self.fault != "unclear"

    def disconnect(self):
        self.board.disconnect_board()
        seq = self.capture.hello + 1
        self.feed(_ack(mcu.BYE_ACK, seq))
        if self.fault != "bye":
            self.feed(_ack(mcu.BYE_DONE, seq))
        else:
            self.board._on_goodbye_done()  # simulate the app's timeout callback
        require(self.capture.closed and not self.port.is_open and self.board.ser is None
                and not self.run.mm.machine_connected and not self.board._pending_acks, "Missing BYE_DONE")
