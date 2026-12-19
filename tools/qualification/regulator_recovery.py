"""One LC-001 recovery through the real app controls, with two live operator gates."""

import time

from PySide6.QtWidgets import QApplication

import Machine_FreeRTOS as mcu
from tools import service_motion as gates
from . import regulator_recovery_report as report
from .app_mcu_suite import ObservedMachine, PORT


class RecoveryMachine(ObservedMachine):
    status_fields = report.FIELDS
    expected = None

    def send_once(self, name, opcode, action, **parameters):
        allowed = {"retained": ("HELLO", mcu.HELLO), "regulator-clear": ("CLEAR", mcu.CLEAR_QUEUE),
                   "regulator-home": ("REHOME", mcu.RECOVER_REGULATORS), "close": ("GOODBYE", mcu.GOODBYE)}
        if allowed.get(self.trace.case) != (name, opcode):
            raise ValueError("Control outside the authorized recovery sequence")
        if self.trace.error or self.expected is not None or any(
                event["kind"] == "tx_" + name for event in self.trace.events):
            raise ValueError("Repeated or interrupted recovery control")
        self.expected = name, opcode, self._next_ctl_seq32, parameters
        try:
            if action() is False or self.expected is not None:
                raise ValueError("App rejected " + name)
        finally:
            self.expected = None

    def _write_frame(self, frame):
        try:
            if self.expected is None or self.trace.error:
                raise ValueError("Unsolicited recovery UART write")
            name, opcode, seq, parameters = self.expected
            self.expected = None  # even a short or uncertain write spends it
            if opcode == mcu.HELLO:
                parameters = dict(p1=mcu.REGULATOR_HELLO_V1, p2=self._regulator_session, p3=0)
            if frame != mcu.build_frame(opcode, seq, **parameters):
                raise ValueError("Unexpected recovery frame")
            self.guarded_write(lambda: mcu.Machine._write_frame(self, frame))
            self.trace.record("tx_" + name, seq=seq, session=self._regulator_session)
        except Exception as exc:
            self.trace.fail(exc)
            raise

    def reset_mcu_board(self):
        self.trace.fail("No reset or retry during regulator recovery")


def run_recovery(machine, controller, trace, permit, *, timeout=7):
    db, session, run = permit.db, permit.session, permit.binding["safe_run"]

    def until(predicate, seconds=timeout):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            permit.check()
            QApplication.processEvents()
            if trace.error:
                raise ValueError(trace.error)
            if predicate():
                return
            time.sleep(0.01)
        raise TimeoutError("No confirmation during " + trace.case)

    def verify(snapshot, state, attempt=0):
        # A newly delivered depth-bearing packet must corroborate each choice.
        start = len(trace.events)
        until(lambda: any("cmd_depth" in e for e in trace.events[start:]))
        event = next(e for e in reversed(trace.events) if "cmd_depth" in e)
        report.require_status(event, snapshot["session"], snapshot["fault_id"],
                              state, snapshot["receipt"] or 0, attempt)
        if machine.command_queue.queue or machine.homed:
            raise ValueError("Unexpected machine work or home state")

    def guarded_write(operation):
        # Recheck inside the same permit transaction as the serial write.
        def write():
            if trace.case in report.GATES and gates.gate_status(db, session, trace.case) != "confirmed":
                raise ValueError("Operator confirmation expired before UART write")
            operation()
        permit.write(write)

    machine.guarded_write = guarded_write

    def confirm(stage, state, name, opcode):
        trace.case = stage
        snapshot = controller.regulator_recovery_snapshot()
        if snapshot.get("state") != ("clear_required" if state == 1 else "home_required"):
            raise ValueError("No matching regulator recovery action")
        verify(snapshot, state)
        gates.open_gate(db, session, run, stage, 120)
        until(lambda: gates.gate_status(db, session, stage) != "pending", 121)
        receipt = gates.gate_receipt(db, session, stage)
        verify(snapshot, state)
        if (gates.gate_status(db, session, stage) != "confirmed"
                or not gates.validates_receipt(receipt, stage, session, run)
                or snapshot != controller.regulator_recovery_snapshot()):
            raise ValueError("Expired or stale operator decision")
        trace.record(stage, fault=snapshot["fault_id"], receipt=receipt)
        params = {} if state == 1 else dict(p1=snapshot["fault_id"], p2=snapshot["session"], p3=snapshot["receipt"])
        machine.send_once(name, opcode, lambda: controller.confirm_regulator_recovery(snapshot), **params)
        return snapshot

    try:
        trace.case = "retained"
        permit.check()
        machine.send_once("HELLO", mcu.HELLO, lambda: machine.connect_board(PORT))
        until(lambda: machine.regulator_recovery_state == "clear_required")
        confirm(report.GATES[0], 1, "CLEAR", mcu.CLEAR_QUEUE)
        until(lambda: machine.regulator_recovery_state == "home_required")
        snapshot = confirm(report.GATES[1], 2, "REHOME", mcu.RECOVER_REGULATORS)
        attempt = machine._regulator_request
        until(lambda: machine.regulator_recovery_state == "idle", 36)
        verify(snapshot, 0, attempt)
        trace.record("verified")
        trace.case = "close"
        machine.send_once("GOODBYE", mcu.GOODBYE, machine.disconnect_board)
        until(lambda: machine.ser is None)
    finally:
        machine.stop_reader_thread()
        if machine.ser is not None:
            machine.disconnect_handler()
