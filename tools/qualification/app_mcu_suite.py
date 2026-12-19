"""Two attended transport cases using the application's actual UART reader and controller."""

import time
import json
from dataclasses import replace

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QApplication

import Machine_FreeRTOS as mcu
from hardware.profile import CURRENT_PROFILE
from . import app_mcu_report as report

UART_PROFILE = replace(CURRENT_PROFILE, has_log_channel=False, has_refuel_camera=False, has_droplet_camera=False)
PORT = "/dev/ttyAMA0"


class Trace:
    def __init__(self, stream=None):
        self.case = "initial"
        self.events = []
        self.error = None
        self.rx = None
        self.stream = stream

    def record(self, kind, **fields):
        event = dict(case=self.case, kind=kind, at_ns=time.monotonic_ns(), **fields)
        self.events.append(event)
        if self.stream is not None:
            self.stream.write(json.dumps(event) + "\n")
            self.stream.flush()

    def fail(self, message):
        self.error = self.error or str(message)
        self.record("error", message=str(message))


class ObservedMachine(mcu.Machine):
    """Observe the production handlers in delivery order; restrict all outbound UART bytes."""

    def __init__(self, model, trace, guarded_write, **kwargs):
        self.trace = trace
        self.guarded_write = guarded_write
        super().__init__(model, profile=UART_PROFILE, **kwargs)
        self.error_occurred.connect(trace.fail)
        self.xy_motion_faulted.connect(lambda fault: trace.fail(f"Gantry fault: {fault}"))
        self.transport_faulted.connect(lambda fault: trace.fail(f"Transport fault: {fault}"))

    def _hello_timeout(self):
        self.trace.fail("HELLO timed out")

    @Slot(dict)
    def _on_reset_report(self, frame):
        self.trace.fail(f"MCU reset: {frame}")

    def _write_frame(self, frame):
        try:
            opcode = frame[2]
            seq = int.from_bytes(frame[6:10], "little")
            names = {mcu.HELLO: "HELLO", mcu.GOODBYE: "GOODBYE",
                     mcu.CLEAR_QUEUE: "CLEAR", mcu.CMD_MAP["WAIT"]: "WAIT"}
            name = names.get(opcode)
            allowed = {"initial": {"HELLO"}, "disconnect": {"GOODBYE"},
                       report.RECONNECT: {"HELLO", "WAIT"}, report.CLEAR: {"CLEAR"},
                       "close": {"GOODBYE"}}
            args = dict(p1=10, p2=0, p3=0) if name == "WAIT" else {}
            if name == "HELLO":
                args = dict(p1=mcu.REGULATOR_HELLO_V1, p2=self._regulator_session, p3=0)
            kind = f"tx_{name}"
            if (self.trace.error or name not in allowed.get(self.trace.case, set())
                    or frame != mcu.build_frame(opcode, seq, **args)
                    or any(e["kind"] == kind and e["case"] == self.trace.case for e in self.trace.events)):
                raise ValueError(f"Unexpected UART write in {self.trace.case}: {name or opcode}")
            self.guarded_write(lambda: super(ObservedMachine, self)._write_frame(frame))
            self.trace.record(kind, seq=seq)
        except Exception as exc:
            self.trace.fail(exc)
            raise

    @Slot(dict)
    def update_status(self, frame):
        if self.reader is None or frame.get("__host_rx_generation") != self.reader.generation:
            return super().update_status(frame)
        self.trace.rx = frame["__host_rx_sequence"]
        self.trace.record("status", rx=self.trace.rx, generation=self.reader.generation,
                          **{k: frame[k] for k in self.status_fields if k in frame})
        if (self.trace.case == "initial" and self._transport_ready and "cmd_depth" in frame
                and not (report.healthy(frame) and report.empty(frame))):
            self.trace.fail("Initial MCU status does not confirm the idle fixture")
        try:
            return super().update_status(frame)
        finally:
            self.trace.rx = None

    status_fields = report.STATUS_FIELDS

    @Slot(dict)
    def _on_any_ack(self, ack):
        names = {mcu.HELLO_ACK: "HELLO_ACK", mcu.CLEAR_ACK: "CLEAR_ACK",
                 mcu.BYE_ACK: "BYE_ACK", mcu.BYE_DONE: "BYE_DONE"}
        name = names.get(ack.get("ack_cmd"))
        if name and self.reader and ack.get("__host_rx_generation") == self.reader.generation:
            self.trace.record(name, seq=ack.get("seq32"), rx=ack.get("__host_rx_sequence"))
        return super()._on_any_ack(ack)

    def _record_black_box_event(self, kind, payload=None):
        if kind == "clear_status_confirmed":
            self.trace.record(kind, seq=payload["seq32"], rx=self.trace.rx)
        if kind in ("clear_ack_timeout", "clear_status_timeout"):
            self.trace.fail(kind)
        return super()._record_black_box_event(kind, payload)


def run_cases(machine, controller, trace, check_authority, timeout=7):
    """Synchronous phases; the Qt thread keeps servicing the real serial reader."""
    def until(predicate):
        end = time.monotonic() + timeout
        while True:
            check_authority()
            QApplication.processEvents()
            if trace.error:
                raise ValueError(trace.error)
            if predicate():
                return
            if time.monotonic() >= end:
                raise TimeoutError(f"Timed out during {trace.case}")
            time.sleep(0.002)

    def disconnect(phase):
        trace.case = phase
        machine.disconnect_board()
        until(lambda: machine.ser is None)
        machine.stop_reader_thread()
        exchange = [e for e in trace.events if e["case"] == phase and e["kind"] != "status"]
        if ([e["kind"] for e in exchange] != ["tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
                or len({e["seq"] for e in exchange}) != 1):
            raise ValueError("Shutdown lacks matched GOODBYE acknowledgments")

    def reconnect():
        marker = []

        def connected(ok):
            if not ok or marker:
                trace.fail("Missing or repeated connection notification")
                return
            trace.record("queue_wait")
            marker.append(machine.wait_ms(10))

        machine.machine_connected_signal.connect(connected)
        try:
            machine.connect_board(PORT)
            until(lambda: marker and getattr(marker[0], "status", None) == "Completed")
            trace.record("wait_retired", seq=marker[0].command_number)
        finally:
            machine.machine_connected_signal.disconnect(connected)

    def clear():
        if not controller.clear_command_queue(confirmed=True):
            raise ValueError("Controller rejected Clear Queue")
        until(lambda: controller.get_queue_clear_state()["state"] == "idle")
        trace.record("controller_confirmed")

    actions = {report.RECONNECT: reconnect, report.CLEAR: clear}
    try:
        check_authority()
        machine.connect_board(PORT)
        until(lambda: machine._transport_ready and not machine._awaiting_first_status_after_hello
              and any(e["kind"] == "status" and report.healthy(e) and report.empty(e) for e in trace.events))
        disconnect("disconnect")
        for name, check in report.CASE_CHECKS:
            trace.case = name
            actions[name]()
            check([e for e in trace.events if e["case"] == name])
        disconnect("close")
    finally:
        # On loss of authority no further writes are permitted. Release only
        # the reader and port we own; the session owner performs recovery.
        machine.stop_reader_thread()
        if machine.ser is not None:
            machine.disconnect_handler()
