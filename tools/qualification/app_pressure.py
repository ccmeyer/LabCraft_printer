"""Single-use pressure cases through the actual Controller, model and UART."""

import time

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QApplication

import Machine_FreeRTOS as mcu
from . import app_pressure_report as report
from .app_mcu_suite import ObservedMachine, PORT
from .hil import attended
from .hil.replay import progress_sample


class _StageMachine(ObservedMachine):
    status_fields = report.FIELDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.regulator_motion_faulted.connect(lambda fault: self.trace.fail(f"Regulator fault: {fault}"))
        self.plan = iter(())  # No stage is armed until a concrete machine selects its plan.
        self.expected = []
        self.sent = 0
        self.closing = False
        self.started = False
        self.deadline = 0

    def reset_mcu_board(self):
        self.trace.fail("No MCU reset or retry during a pressure trial")

    def arm(self, step):
        if (not self._transport_ready or self.closing or self.trace.error or self.expected
                or self.command_queue.queue or next(self.plan, None) != step):
            raise ValueError("Out-of-order pressure stage or pending command")
        # Arming starts the deadline. Until the first TX, a queued status
        # still belongs to the previous stage and cannot confirm this one.
        self.armed_name = step.name
        self.deadline = time.monotonic() + step.timeout
        self.expected = list(step.commands)

    def _write_frame(self, frame):
        # No retry, lookahead across steps, or writes after an uncertain send.
        try:
            opcode = frame[2]
            if self.closing:
                raise ValueError("Pressure session already closing")
            if opcode == mcu.GOODBYE and self.started:
                self.closing = True
                seq = self._goodbye_seq32
                expected = mcu.build_frame(mcu.GOODBYE, seq)
                name, details = "tx_GOODBYE", {}
            elif not self.started and not self.trace.error and self.trace.case == "initial":
                self.started = True
                seq = self._control_seq_base
                expected = mcu.build_frame(mcu.HELLO, seq, p1=mcu.REGULATOR_HELLO_V1,
                                           p2=self._regulator_session, p3=0)
                name, details = "tx_HELLO", {"session": self._regulator_session}
            elif (self._transport_ready and self.expected and not self.trace.error
                  and time.monotonic() < self.deadline):
                self.trace.case = self.armed_name
                command = self.expected.pop(0)
                code, x, y, z = command
                self.sent += 1
                seq = self.sent
                expected = mcu.build_frame(mcu.CMD_MAP[code], seq, p1=x, p2=y, p3=z)
                name, details = "tx", {"command": list(command)}
            else:
                raise ValueError("Unsolicited or late pressure write")
            if frame != expected:
                raise ValueError("Unexpected pressure frame in " + self.trace.case)
            self.guarded_write(lambda: mcu.Machine._write_frame(self, frame))
            self.trace.record(name, seq=seq, **details)
        except Exception as exc:
            self.trace.fail(exc)
            raise

    @Slot(dict)
    def _on_any_ack(self, ack):
        if (ack.get("ack_cmd") == mcu.CMD_QUEUE_ACK and self.reader
                and ack.get("__host_rx_generation") == self.reader.generation):
            if ack.get("ack_result") != "accepted":
                self.trace.fail("Pressure command refused or duplicated")
            self.trace.record("accepted", seq=ack.get("seq32"))
        super()._on_any_ack(ack)


class PressureMachine(_StageMachine):
    def __init__(self, *args, action, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan = iter(report.steps(action))


class RecoveryDialog:
    """Use the application callbacks for both offscreen simulation and the D03 worker."""

    def __init__(self):
        self.dialog = None

    def dispatch(self, controller, name):
        if name == "preset":
            return (controller.set_absolute_print_pressure(0.75)
                    and controller.set_absolute_refuel_pressure(0.5)
                    and controller.set_refuel_pulse_width(3000))
        if name == "vacuum":
            from CalibrationClasses.View import PrinterHeadRecoveryDialog
            self.dialog = PrinterHeadRecoveryDialog(None, controller.model, controller)
            self.dialog.open()
            return
        if name == "restore":
            if not self.ready("vacuum"):
                raise ValueError("Pull Back inactive at Restore/Close")
            return self.dialog.accept()
        if name not in ("home", "enable-both", "stop"):
            raise ValueError("Unexpected D03 stage")
        return issue(controller, name)

    def ready(self, name):
        dialog = self.dialog
        if dialog is not None and dialog._phase == "blocked":
            raise ValueError(dialog.status_label.text())
        if name == "vacuum":
            if not dialog.isVisible():
                raise ValueError("Pull Back closed before Restore/Close")
            return dialog._phase == "active"
        if name == "restore":
            if dialog.isVisible():
                return False
            if dialog.result() != dialog.DialogCode.Accepted:
                raise ValueError("Restore/Close refused")
        return True

    def dispose(self):
        if self.dialog is not None:
            self.dialog.hide()
            self.dialog.deleteLater()


class VacuumMachine(_StageMachine):
    """One queued D03 trial. No immediate controls or ambient staging."""

    def __init__(self, *args, **kwargs):
        from .hil.dry_session import vacuum_trial
        super().__init__(*args, **kwargs)
        self.trial = vacuum_trial()
        self.plan = iter(self.trial.steps)
        self.hold = None

    def arm(self, step):
        from .hil.dry_checks import VacuumHold
        super().arm(step)
        self.hold = VacuumHold(self.trial.plan.stages[3], 7) if step.name == "vacuum" else None

    def _write_frame(self, frame):
        # Restore/Close issues EXIT inside processEvents. Check retirement
        # before that callback can send, as well as in independent replay.
        if frame[2] == mcu.CMD_MAP["REFUEL_VACUUM_EXIT"]:
            from .hil.dry_exit import width_retired
            from .hil.dry_session import vacuum_status
            try:
                rows = [e for e in self.trace.events if e["case"] == "restore"]
                ack, = [e for e in rows if e["kind"] == "accepted" and e["seq"] == 8]
                frames = [e for e in rows if e["kind"] == "status"]
                for row in frames:
                    report.check_status(row, self._regulator_session)
                    vacuum_status("restore", row)
                width_retired(frames, 8, ack["at_ns"])
            except Exception as exc:
                self.trace.fail(exc)
                raise
        return super()._write_frame(frame)

    def observe(self, event):
        from .hil.dry_session import vacuum_status
        if event["kind"] == "status":
            vacuum_status(event["case"], event)
        if self.hold is not None and event["case"] == "vacuum":
            self.hold.observe(event)


def run_vacuum(machine, controller, trace, permit):
    from .hil.inhibited import ServicePermit
    if not isinstance(permit, ServicePermit) or not isinstance(machine, VacuumMachine):
        raise ValueError("Missing monitored D03 worker or permit")
    trial = machine.trial
    trial.require_binding(permit.binding)
    recovery = RecoveryDialog()
    try:
        return _run_steps(machine, controller, trace, permit, trial.case.action, trial.steps,
                          recovery.dispatch, recovery=recovery)
    finally:
        recovery.dispose()


class DryMachine(_StageMachine):
    """Only the monitored D12 permit may exercise these additional control writes."""

    def __init__(self, *args, **kwargs):
        from .hil.dry_session import trial
        super().__init__(*args, **kwargs)
        dry = trial()
        self.plan = iter(dry.steps)
        self.stages = {s.expected.name: s for s in dry.plan.stages}
        self.monitor = self.control = None

    def arm(self, step):
        from .hil.dry_session import StageMonitor
        super().arm(step)
        previous = self.monitor.endpoint() if self.monitor else None
        self.monitor = StageMonitor(self.stages[step.name], self.sent + len(step.commands), previous)

    _control_clock = staticmethod(time.monotonic_ns)

    def send_control(self, controller, name):
        if self.control or self.monitor.control_due() != name:
            raise ValueError("Unconfirmed dry control")
        self.control = name
        try:
            send = {"PAUSE": controller.pause_commands, "RESUME": controller.resume_commands}[name]
            if not send() or self.control is not None or self.trace.error:
                raise ValueError(self.trace.error or "Controller refused " + name)
        finally:
            self.control = None

    def _write_frame(self, frame):
        if self.control is None:
            return super()._write_frame(frame)
        name, self.control = self.control, None
        if (self.closing or self.expected or self.trace.error or not self._transport_ready
                or time.monotonic() >= self.deadline or self.monitor.control_due() != name
                or frame != mcu.build_frame(mcu.CMD_MAP[name], 0, p1=0, p2=0, p3=0)):
            raise ValueError("Unexpected dry control frame")

        def write():
            # Recheck after waiting for the service lock, before touching UART.
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Late dry control")
            self.monitor.check_control(name, self._control_clock())
            mcu.Machine._write_frame(self, frame)

        try:
            self.guarded_write(write)
        except Exception as exc:
            # The controller converts a failed immediate write to False.
            self.trace.fail(exc)
            raise
        self.trace.record("tx_" + name, seq=0)


def run_dry(machine, controller, trace, permit):
    from .hil import dry, dry_session
    from .hil.inhibited import ServicePermit
    if not isinstance(permit, ServicePermit) or not isinstance(machine, DryMachine):
        raise ValueError("Missing monitored D12 worker or permit")
    trial = dry_session.trial()
    trial.require_binding(permit.binding)
    return _run_steps(machine, controller, trace, permit, trial.case.action, trial.steps, dry.issue_positive)


def issue(controller, name):
    if name == "home":
        return controller.home_regulators()
    if name in ("enable", "enable-both", "pause", "restart", "stop"):
        return controller.toggle_regulation()
    if name == "print":
        return controller.set_absolute_print_pressure(1.0)
    if name == "refuel":
        return controller.set_absolute_refuel_pressure(0.5)
    if name == "preset":
        return controller.set_absolute_print_pressure(0.75)
    if name == "preset-both":
        return issue(controller, "print") and issue(controller, "refuel")
    if name == "vacuum":
        return controller.enter_refuel_vacuum_mode(-1.0)
    if name == "ambient":
        return controller.set_refuel_vacuum_pressure(0.0)
    if name == "restore":
        return controller.exit_refuel_vacuum_mode(0.5)
    if name == "widths":
        return controller.set_print_pulse_width(1300) and controller.set_refuel_pulse_width(3000)
    if name == "dispense":
        controller.model.set_dispense_frequency_hz(20)
        return controller.print_droplets(report.PAIRS)
    raise ValueError("Unknown pressure operation")


def run_pressure(machine, controller, trace, permit):
    action = permit.binding["action"]
    trial = attended.select(action)
    trial.require_binding(permit.binding)
    return _run_steps(machine, controller, trace, permit, action, trial.steps, issue)


def _run_steps(machine, controller, trace, permit, action, plan, dispatch, *, recovery=None):
    """The machine independently admits each step and checks every outbound frame."""
    def wait(step, start, deadline):
        monitor = machine.monitor if isinstance(machine, DryMachine) else None
        cursor = start
        frames, acks = [], []
        progress_started = False
        last_rx = time.monotonic()
        while time.monotonic() < deadline:
            permit.check()
            QApplication.processEvents()
            if time.monotonic() >= deadline:
                break
            if trace.error or machine.closing:
                raise ValueError(trace.error or "Unexpected shutdown")
            while cursor < len(trace.events):
                e = trace.events[cursor]
                cursor += 1
                if recovery is not None:
                    machine.observe(e)
                watched = monitor is not None and e["case"] == step.name
                if watched:
                    monitor.observe(e, machine._regulator_session)
                if e["kind"] == "status":
                    if not watched:
                        report.check_status(e, machine._regulator_session)
                    last_rx = time.monotonic()
                    if e["case"] != step.name:
                        continue
                    frames.append(e)
                    if step.name == "dispense" and "drop_total" in e:
                        sample = progress_sample(e, machine.sent, report.PAIRS, started=progress_started, index=cursor - 1)
                        progress_started = progress_started or sample is not None
                    if step.name in ("enable", "print"):
                        report.check_window(step, [e])
                elif e["kind"] == "accepted":
                    acks.append(e["seq"])
                    frames.clear()
            if recovery is not None:
                dialog_ready = recovery.ready(step.name)
            first = machine.sent - len(step.commands) + 1
            if not machine.expected and acks != list(range(first, first + len(acks))):
                raise ValueError("Unexpected pressure acknowledgment")
            if monitor is not None and (control := monitor.control_due()):
                permit.check()
                machine.send_control(controller, control)
                continue
            if (machine._transport_ready and not machine.expected and not machine.command_queue.queue
                    and len(acks) == len(step.commands) and (monitor is None or monitor.finished())
                    and (recovery is None or (dialog_ready and (machine.hold is None or machine.hold.finished())))
                    and report.settled(step, frames, machine.sent, action)):
                report.check_window(step, frames)
                return
            # Once armed, losing transport readiness must never disable the
            # status timeout and leave a powered step waiting for its deadline.
            if (step.commands or machine._transport_ready) and time.monotonic() - last_rx > 2.5:
                raise TimeoutError("Pressure status stream stalled")
            time.sleep(0.005)
        raise TimeoutError("Pressure stage deadline exceeded: " + step.name)

    def shutdown():
        # A single normal GOODBYE cancels outstanding work and vents both
        # regulators. Still subject to the live permit. Never reset or retry.
        try:
            if machine.ser is not None and not machine.closing:
                trace.case = "close"
                machine.expected.clear()
                machine.disconnect_board()
                end = time.monotonic() + 7
                while machine.ser is not None and time.monotonic() < end:
                    QApplication.processEvents()
                    time.sleep(0.01)
        finally:
            machine.stop_reader_thread()
            if machine.ser is not None:
                machine.disconnect_handler()

    try:
        permit.check()
        machine.connect_board(PORT)
        wait(report.Step("initial", (), False, (report.AMBIENT, report.AMBIENT)), 0, time.monotonic() + 8)
        for step in plan:
            permit.check()
            start = len(trace.events)
            machine.arm(step)
            if dispatch(controller, step.name) is False:
                raise ValueError("Controller refused " + step.name)
            wait(step, start, machine.deadline)
    except Exception as exc:
        trace.stage_failure = str(exc) or type(exc).__name__
        raise
    finally:
        try:
            shutdown()
        except Exception as exc:
            # The same lost permit can independently block the stage and GOODBYE.
            trace.cleanup_failure = str(exc) or type(exc).__name__
            raise
