"""One attended Home through the real development app. No device access on import."""
import hashlib
import json
import time

from tools import hil_pilot_contract as contract
from tools.qualification import app_pressure_report as pressure

# The previously reviewed D04 development fixture. No rack or plate is used.
GEOMETRY = {
    "Locations.json": "3b4185ab4c8d5b8c828aa289021bdae9f155f5c6a346776d505a0854c873c292",
    "Plates.json": "9626ce587e0d18a2d06bf80ded6741b7228027d466b60265bb2497829492aae7",
    "Obstacles.json": "173fd1d74095157e6a90574bc4088b4bd14738a540177b4fd77771081500e80c",
}


def fixture(root):
    machine = root / "machines" / contract.LC001_MACHINE_UUID
    pending = machine / "metadata/rack-transfer.pending"
    if pending.is_symlink() or pending.exists():
        raise ValueError("Unresolved rack transfer")
    for name, expected in GEOMETRY.items():
        path = machine / "config" / name
        if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Development fixture changed: {name}")
    return dict(GEOMETRY)


MOVES = ("ENABLE_MOTORS", "HOME_Z", "HOME_XY", "HOME_PR_BOTH")
ENDPOINT = (500, 500, 500, pressure.HOME, pressure.HOME)


class HomeTrial:
    """Restrict the app's sole board writer. Never issue a motion command here."""

    def __init__(self, machine, session, path, expired):
        import Machine_FreeRTOS as mcu

        self.mcu = mcu
        self.machine, self.expired = machine, expired
        self.log = path.open("x", encoding="utf8", buffering=1)
        self.error = self.hello = self.link = self.bye = None
        self.sent = self.ack = self.lines = 0
        self.done = self.stopped = self.bye_ack = self.bye_done = False
        self.reader = self.logger = None
        self.samples = {}
        self.event("session", session)
        self.write = machine._write_frame
        machine._write_frame = self.send
        machine.reset_mcu_board = self.refuse_reset
        machine.machine_connected_signal.connect(self.connected)
        machine.homing_completed.connect(self.completed)
        machine.status_updated.connect(self.status)
        for signal in (machine.serial_connection_lost, machine.transport_faulted,
                       machine.regulator_motion_faulted, machine.xy_motion_faulted):
            signal.connect(self.fault)

    def refuse_reset(self, **_):
        self.fault("Board reset outside the Home grant")
        return False

    def bind_window(self, components):
        """Show the normal buttons and indicate when both status halves are current."""
        view = components.view
        view.tab_widget.setCurrentWidget(view.movement_box)
        for i in range(view.tab_widget.count()):
            if view.tab_widget.widget(i) is not view.movement_box:
                view.tab_widget.setTabEnabled(i, False)
        view.rack_box.setEnabled(False)
        view.pressure_box.setEnabled(False)
        controller = components.controller
        original = controller._reject_physical_action

        def restricted(action):
            if action in ("serial port enumeration", "machine connection", "machine disconnection",
                          "balance disconnection", "refuel camera stop"):
                return original(action)
            self.fault(f"Outside operator Home scope: {action}")
            return self.error

        controller._reject_physical_action = restricted

    def instruction(self):
        if self.error:
            return "STOP - do not retry. Disconnect and close when safe."
        if self.stopped:
            return "Session spent - disconnect and close"
        if self.hello is None:
            return "Connect once"
        if self.sent >= 2:
            return ("Controller complete - disconnect and close" if self.done and self.ready()
                    else "Watch motion - no further commands")
        if not self.ready():
            return "Wait for idle feedback"
        return "Ready for Home Motors" if self.sent else "Ready for Enable Motors"

    def event(self, kind, value):
        try:
            self.log.write(json.dumps([time.monotonic_ns(), kind, value], default=str) + "\n")
        except (OSError, ValueError):
            self.error = "Home evidence write failed"

    def fault(self, reason):
        if not self.error:
            self.error = str(reason) or "Home interrupted"
            self.event("failure", self.error)

    def connected(self, ok):
        if ok and self.machine.log_reader and self.logger is None:
            self.logger = self.machine.log_reader
            self.logger.lineReceived.connect(self.debug)
        elif ok or not self.bye:
            self.fault("Missing log reader, reconnect or unexpected disconnect")

    def debug(self, line):
        self.lines += 1
        self.event("debug", line)

    def reply(self, row):
        self.event("ack", row)
        code, seq = row.get("ack_cmd"), row.get("seq32")
        if code == self.mcu.CMD_QUEUE_ACK and self.ack < len(MOVES):
            if (seq != self.ack + 1 or seq > self.sent or row.get("ack_result") != "accepted"):
                self.fault("Missing, duplicate or refused queue ACK")
            else:
                self.ack = seq
        if self.bye is not None and seq == self.bye:
            if code == self.mcu.BYE_ACK:
                self.bye_ack = True
            if code == self.mcu.BYE_DONE and self.bye_ack:
                self.bye_done = True

    def completed(self):
        self.done = True
        self.event("app_home", self.sent)
        if self.sent != len(MOVES) or self.stopped:
            self.fault("Unexpected completion")

    def status(self, row):
        if self.stopped or self.error:
            return
        self.event("status", {k: row[k] for k in (*pressure.FIELDS, "X", "Y", "Z") if k in row})
        try:
            pressure.check_status(row, self.link)
            depth = "cmd_depth" in row
            if ("Dispense_result" in row or row.get("drop_total", 0) or row.get("drop_remain", 0)
                    or row.get("print_active") or row.get("refuel_active")):
                raise ValueError("Unexpected activity")
            if row.get("cmd_depth", 0) or any(row.get(k) != self.sent for k in pressure.STATUS_FIELDS[1:5]):
                self.samples.clear()
                return
            if depth:
                if any(abs(row[k] - pressure.AMBIENT) > 44 for k in ("Pressure_P", "Pressure_R")):
                    self.samples.clear()
                    return
            else:
                positions = tuple(row[k] for k in "XYZPR")
                if (row["print_active"] != 0 or row["refuel_active"] != 0
                        or (self.sent == len(MOVES) and positions != ENDPOINT)):
                    self.samples.clear()
                    return
            self.samples[depth] = row["__host_rx_monotonic_ns"]
        except (ValueError, TypeError, KeyError) as exc:
            self.fault(exc)

    def ready(self):
        now = time.monotonic_ns()
        return (not self.error and self.ack == self.sent and len(self.samples) == 2
                and all(0 <= now - stamp < 2_500_000_000 for stamp in self.samples.values())
                and self.machine.reader is self.reader and self.machine.log_reader is self.logger
                and self.logger is not None and self.logger.isRunning())

    def send(self, frame):
        m = self.mcu
        code = frame[2]
        seq = int.from_bytes(frame[6:10], "little")
        # Never obstruct an ordinary stop or shutdown, even after refusal or expiry.
        if code in (m.GOODBYE, m.CLEAR_QUEUE, m.CMD_MAP["PAUSE"], m.CMD_MAP["DISABLE_MOTORS"],
                    m.CMD_MAP["GRIPPER_OFF"]):
            if not self.stopped and not (self.done and self.ready()):
                self.fault("Stopped before verified Home")
            self.stopped = True
            if code == m.GOODBYE:
                self.bye = seq
            elif code in (m.CLEAR_QUEUE, m.CMD_MAP["PAUSE"]):
                self.fault("Home interrupted")
        else:
            try:
                self.allow(frame, code, seq)
            except Exception as exc:
                self.fault(exc)
                raise
        self.event("tx", bytes(frame).hex())
        if self.error and not self.stopped:
            raise ValueError(self.error)
        try:
            return self.write(frame)
        except Exception as exc:
            self.fault(exc)
            raise

    def allow(self, frame, code, seq):
        m, machine = self.mcu, self.machine
        if self.error or self.stopped or self.expired() or machine.port != contract.LC001_UART:
            raise ValueError("Operator Home closed or wrong port")
        if code == m.HELLO and self.hello is None:
            self.link = machine._regulator_session
            if not self.link or frame != m.build_frame(m.HELLO, seq, p1=m.REGULATOR_HELLO_V1, p2=self.link, p3=0):
                raise ValueError("Invalid Home handshake or retained fault")
            self.hello, self.reader = seq, machine.reader
            self.reader.ackReceived.connect(self.reply)
            return
        if (self.hello is None or self.sent >= len(MOVES) or machine.reader is not self.reader
                or machine._regulator_session != self.link or not machine._transport_ready
                or machine.regulator_motion_fault or self.logger is None
                or machine.log_reader is not self.logger or not self.logger.isRunning()
                or (self.sent < 2 and not self.ready())):
            raise ValueError("Home not ready, interrupted or already spent")
        params = (10000, 1000, 1000) if self.sent else (0, 0, 0)
        expected = m.Command(self.sent + 1, MOVES[self.sent], *params)
        if frame != expected.frame:
            raise ValueError("Only one Enable and normal Home are permitted")
        self.samples.clear()
        self.sent += 1

    def finish(self):
        if not (self.done and self.bye_ack and self.bye_done and self.lines and self.stopped):
            self.fault("Incomplete Home, debug log or shutdown")
        self.event("result", dict(error=self.error, commands=self.sent, accepted=self.ack,
                                  home=self.done, shutdown=self.bye_done, lines=self.lines))
        self.log.close()


def outcome(path, session):
    with path.open(encoding="utf8") as stream:
        first = json.loads(next(stream))
        last = first
        for line in stream:
            last = json.loads(line)
    data = last[2]
    if (first[1:] != ["session", session] or last[1] != "result" or data["error"] is not None
            or not data["home"] or not data["shutdown"] or not data["lines"]
            or data["commands"] != 4 or data["accepted"] != 4):
        raise ValueError("Home incomplete or interrupted. Preserve the trace for review.")
    return dict(data, physical_travel="operator review required")
