"""Offscreen D01–D03 peer. All sensor values and elapsed sample time are synthetic."""

import time

from Controller import Controller
import Machine_FreeRTOS as mcu

from tests.fakes.pressure_board import PressureBoard
from tools.qualification import app_mcu_suite as suite, app_pressure as pressure
from tools.qualification.app_mcu_report import evidence_bytes
from tools.qualification.hil import dry, dry_checks
from tools.qualification.hil.batch import require


class DryBoard(PressureBoard):
    """Deterministic response model, not a model of physical regulator dynamics."""

    def __init__(self):
        super().__init__()
        self.frames = 0
        self.exit_target = None

    def pairs(self, count):
        if self.exit_target is not None:
            from tests.fakes.dry_exit import exit_reply
            target, self.exit_target = self.exit_target, None
            return exit_reply(self, target)
        self.frames += 2 * count
        if self.executing and not self.paused:
            # Two observations as refuel approaches the target before the pause.
            self.feedback = [self.target[0], 2100]
            self.pos[1] = 250 + 2100 - 1638
            first = super().pairs(1)
            self.feedback[1] = 2300
            self.pos[1] = 250 + 2300 - 1638
            return first + super().pairs(count - 1)
        return super().pairs(count)

    def write(self, data):
        op = data[2]
        cmd = mcu.CMD_MAP
        if op in (cmd["PAUSE"], cmd["RESUME"]):
            # Immediate controls don't consume a queue sequence or get a queue ACK.
            self.paused = op == cmd["PAUSE"]
            self.active = [0, 0] if self.paused else [1, 1]
            if not self.paused:
                self.executing = False
                self.feedback = None
                self.pos[1] = 250 + self.target[1] - 1638
            self.append_inbound(self.pairs(7))
            return len(data)
        for i, port in enumerate("PR"):
            if op == cmd["RESET_" + port]:
                self.pos[i] = 500
            if op == cmd["ABSOLUTE_PRESSURE_" + port] and self.active[i]:
                raw = int.from_bytes(data[12:16], "little")
                if i == 1 and self.target[i] == 2075 and raw == 3386:
                    # Orchestrator waits for pressure ready before retiring this target.
                    self.executing = True
                elif abs(self.target[i] - raw) >= 16:
                    self.pos[i] = 250 + raw - 1638
            if op == cmd["REGULATE_PRESSURE_" + port]:
                self.pos[i] = 250 + self.target[i] - 1638
        if op == cmd["REFUEL_VACUUM_ENTER"]:
            self.pos[1] = 18000
        if op == cmd["REFUEL_VACUUM_EXIT"]:
            self.exit_target = int.from_bytes(data[12:16], "little")
        return super().write(data)


class ClockTrace(suite.Trace):
    frames = 0
    now = 0
    exit_record = None

    def record(self, kind, **fields):
        super().record(kind, **fields)
        self.frames += kind == "status"
        self.now += 20_000_000 if kind == "status" else 1_000_000
        self.events[-1]["at_ns"] = self.now
        if kind == "accepted" and self.exit_record and fields["seq"] == self.exit_record["identity"]["seq"]:
            self.exit_record["identity"]["accepted_ns"] = self.now


class DryMachine(pressure._StageMachine):
    control = None

    def _write_frame(self, frame):
        if self.control is None:
            return super()._write_frame(frame)
        name, self.control = self.control, None
        require(not self.trace.error and not self.expected and self._transport_ready
                and time.monotonic() < self.deadline
                and frame == mcu.build_frame(mcu.CMD_MAP[name], 0, p1=0, p2=0, p3=0),
                "Unexpected simulated control")
        mcu.Machine._write_frame(self, frame)
        self.trace.record("tx_" + name, seq=0)


def run(app, model, recipe, folder):
    trace = ClockTrace()
    board = DryBoard()
    board.trace = trace
    machine = DryMachine(model, trace, lambda send: send(), serial_factory=lambda *a, **kw: board,
                         black_box_log_dir=folder)
    machine.plan = iter(stage.expected for stage in recipe.stages)
    controller = Controller(machine, model, profile=suite.UART_PROFILE)
    dialog = None

    def wait(ready, deadline):
        while time.monotonic() < deadline:
            app.processEvents()
            if trace.case != "close":
                require(not trace.error, trace.error)
            if trace.case != "close" and dialog is not None and dialog._phase == "blocked":
                raise ValueError(dialog.status_label.text())
            if trace.frames == board.frames:
                if trace.case == "restore" and trace.exit_record:
                    outcome = trace.exit_record["outcome"]
                    require(outcome.get("phase") == "published", "Synthetic EXIT withheld " + str(outcome.get("stop")))
                if ready():
                    return
            time.sleep(0.001)
        raise TimeoutError("Synthetic peer stalled at " + trace.case)

    def dispatch(stage):
        nonlocal dialog
        name = stage.expected.name
        if recipe.name != "D03":
            return dry.issue_positive(controller, name)
        if stage.operation == "preset":
            return (controller.set_absolute_print_pressure(0.75)
                    and controller.set_absolute_refuel_pressure(0.5)
                    and controller.set_refuel_pulse_width(3000))
        if stage.operation == "pull_back":
            from CalibrationClasses.View import PrinterHeadRecoveryDialog
            dialog = PrinterHeadRecoveryDialog(None, model, controller)
            dialog.open()
            return
        if stage.operation == "restore_close":
            return dialog.accept()
        return {"home_regulators": controller.home_regulators,
                "toggle_regulation": controller.toggle_regulation}[stage.operation]()

    def exercise():
        machine.connect_board(suite.PORT)
        wait(lambda: machine._transport_ready, time.monotonic() + 8)
        dry_checks.initial(trace.events)
        previous = None
        for stage in recipe.stages:
            start = len(trace.events)
            machine.arm(stage.expected)
            require(dispatch(stage) is not False, "Controller refused " + stage.expected.name)
            wait(lambda: not machine.expected and (stage.pause_correction or not machine.command_queue.queue),
                 machine.deadline)
            if stage.pause_correction:
                for name, send in (("PAUSE", controller.pause_commands), ("RESUME", controller.resume_commands)):
                    dry_checks.before_control(trace.events[start:], name, machine.sent, trace.events[0]["session"])
                    machine.control = name
                    require(send() and machine.control is None, "Missing " + name)
                    wait(lambda: name == "PAUSE" or not machine.command_queue.queue, machine.deadline)
            if stage.operation == "pull_back":
                wait(lambda: dialog._phase == "active", machine.deadline)
            if stage.operation == "restore_close":
                wait(lambda: not dialog.isVisible(), machine.deadline)
                require(dialog.result() == dialog.DialogCode.Accepted, "Restore/Close refused")
            if stage.hold_s:
                # Wait for both chunks to settle before starting a virtual dwell.
                dry_checks.settled(stage, trace.events[start:], machine.sent)
                for _ in range(stage.hold_s):
                    offset = len(trace.events)
                    board.append_inbound(board.pairs(25))
                    wait(lambda: True, machine.deadline)
                    dry_checks.hold_samples(stage.expected, trace.events[offset:], machine.sent)
            rows = trace.events[start:]
            dry_checks.stage_result(stage, rows, machine.sent, previous, trace.events[0]["session"],
                                    trace.exit_record)
            previous = rows

    def capture():
        record = dict(events=trace.events)
        if trace.exit_record is not None:
            record["exit"] = trace.exit_record
        return record

    try:
        try:
            exercise()
        finally:
            if dialog is not None:
                dialog.hide()
                dialog.deleteLater()
            try:
                if machine.ser is not None and not machine.closing:
                    trace.case = "close"
                    machine.control = None
                    machine.expected.clear()
                    machine.disconnect_board()
                    wait(lambda: machine.ser is None, time.monotonic() + 7)
            finally:
                machine.stop_reader_thread()
                if machine.ser is not None:
                    machine.disconnect_handler()
        require(not trace.error and not board.is_open, trace.error or "Simulated peer did not close")
    except Exception:
        with (folder / "incomplete.json").open("xb") as stream:
            stream.write(evidence_bytes(dict(**dry.identity(recipe.name), **capture())))
        raise
    return capture()
