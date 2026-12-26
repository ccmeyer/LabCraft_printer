"""Drive one Water96 print through the admitted window's controls."""

from contextlib import suppress
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QProgressBar

from PrintHeadPreflight import SETTINGS_MISMATCH_OVERRIDE_CODES
from recovery_dialogs import PauseActionDialog
from .water96_pickup import _require, _RESULT_TIMEOUT_S
from .water96_replay import verified_complete, verified_pause, verified_stop


class Water96Array:
    def __init__(self, session):
        self.s = session
        self.start = session.view.well_plate_widget.start_print_array_button
        self.pause = session.view.connection_widget.pause_machine_button
        self.dock = self.dock_check()  # The operator sees this check at pickup.
        self.expected = []
        self.pause_phase = None
        self.active = None
        self.paused_credits = None
        self.stopping = False
        self.stopped = None

    def dock_check(self):
        dock = self.s.controller.get_evap_plate_dock_check_context(request_kind="start")
        reasons = set(dock["reasons"])
        _require(dock["required"] and "first_experiment_print" in reasons
                 and reasons <= {"first_experiment_print", "after_board_reset"},
                 "Unexpected evaporation plate dock check")
        return dock["title"], dock["message"], reasons

    def check(self):
        s = self.s
        s.inventory(True)
        state = s.controller.get_array_run_state()
        stop_pending = self.stopping and state == "stop_requested"
        if stop_pending:
            _require(s.simulation and not s.model.paused, "Unexpected Pause during Stop After Well")
        else:
            _require((state in ("idle", "running") or (self.stopping and state == "resume_ready"))
                     and not s.model.pause_watermark_reached and not s.model.pause_after_seq32,
                     "Print interrupted or stop requested")
        _require(self.active or state == "idle", "Print started before the Start control")
        if self.pause_phase:
            _require(state == "running", "Array stopped during Pause")
            if self.pause_phase == "held":
                _require(s.model.paused and s.model.transport_paused, "Lost Water96 Pause")
            if self.pause_phase == "resuming":
                _require(not s.model.paused, "Unexpected Pause during Resume")
        elif not stop_pending:
            _require(not s.model.paused and not s.model.transport_paused, "Unexpected print Pause")
        if self.active:
            current = s.experiment.get_execution_plan_snapshot()
            if current is not s.plan:
                # Start reopens the same validated plan. Only a complete saved
                # pass can subsequently replace it with a terminal revision.
                if state != "idle":
                    _require(current == self.active, "Water96 active plan changed")
                else:
                    _require(current == verified_complete(s.experiment, self.active),
                             "Water96 completion changed")
                s.plan = current

    def dialog(self, box):
        """Only the exact questions raised inside the current button click."""
        if not self.expected or not isinstance(box, QMessageBox) or box.parent() is not self.s.view:
            return False
        question = self.expected[0]
        if isinstance(box, PauseActionDialog) and box is self.s.view._pause_action_dialog:
            if box.windowTitle() != "Print Array Paused Immediately" or question not in ("pause", "resume"):
                return False
            button = box.keep_paused_button if question == "pause" else box.resume_button
        elif (question == "resume_print" and box.windowTitle() == "Resume Print Array"
              and box.standardButtons() == (QMessageBox.Yes | QMessageBox.No)):
            button = box.button(QMessageBox.Yes)
        elif (question == (box.windowTitle(), box.text())
              and box.standardButtons() == (QMessageBox.Yes | QMessageBox.No)):
            button = box.button(QMessageBox.Yes)
        else:
            return False

        deadline = time.monotonic() + _RESULT_TIMEOUT_S

        def answer():
            if self.s.array is not self or not box.isVisible():
                return  # The operator dismissed the dialog.
            try:
                self.s.check()
                _require(self.s.app.activeModalWidget() is box and button and button.isEnabled()
                         and button.isVisible(), "Print confirmation unavailable")
                if question == "resume":
                    _require(time.monotonic() < deadline, "Resume feedback unavailable")
                    _require(self.progress() == self.paused_credits, "Paused Water96 progress changed")
                    if not self.held():
                        # Keep processing serial callbacks in this modal; click at most once.
                        QTimer.singleShot(20, answer)
                        return
                elif question == "resume_print":
                    bar = box.findChild(QProgressBar)
                    _require(bar and bar.maximum() == 96 and bar.value() == self.progress() == self.stopped[1]
                             and self.stop_ready()
                             and verified_stop(self.s.experiment, self.active, self.s.scenario.stop_after) == self.stopped,
                             "Stopped Water96 progress changed")
                elif question == self.dock[:2]:
                    _require(self.dock_check() == self.dock, "Evaporation plate dock check changed")
                    # The view repeats preflight between the two questions.
                    _require(time.monotonic() < deadline, "Water96 dock readiness timed out")
                    if not self.start_ready():
                        QTimer.singleShot(20, answer)
                        return
                self.expected.pop(0)
                button.click()
            except Exception as exc:
                self.s.problem = str(exc)
                box.reject()

        QTimer.singleShot(0, answer)
        return True

    def check_pre_start(self):
        s = self.s
        _require(s.model.regulating_print_pressure and s.model.regulating_refuel_pressure
                 and self.progress() == 0 and s.controller.get_array_run_state() == "idle",
                 "Water96 pressure or progress changed before Start")

    def start_ready(self):
        s = self.s
        self.check_pre_start()
        # The virtual printer has no serial reader or MCU receipt frontier.
        return s.withdrawn(True) and (s.simulation or bool(s.controller._array_recovery_boundary()))

    def start_once(self):
        """Drive one approved decision on the normal session timer, never a second click."""
        s = self.s
        ctrl = s.controller
        self.active = s.plan
        self.expected = [("Start Print Array", "Are you sure you want to start the print array?"), self.dock[:2]]
        try:
            s.click(self.start, "Start Array", "start")
            _require(not self.expected, "Water96 Start declined")
            while not s.simulation and ctrl.array_start_pending():
                yield  # Let the serial reader and Qt delivery run. The controller owns the deadline.
                s.check()
                _require(not s.app.activeModalWidget() and self.start.isEnabled() and self.start.isVisible()
                         and self.start.text() == "Start Array" and self.dock_check() == self.dock,
                         "Water96 approval changed while waiting for Start")
                self.check_pre_start()
                ctrl.advance_pending_array_start()
        finally:
            if not s.simulation:
                if ctrl.array_start_pending():
                    ctrl.cancel_pending_array_start()
                stats = ctrl.array_start_wait_stats()
                if stats["wait_count"]:
                    with suppress(OSError, ValueError):
                        print(f"Water96 Start waited for printer updates. Checks={stats['wait_count']} "
                              f"elapsed_ms={stats['elapsed_ms']:.1f}", flush=True)

    def held(self):
        s = self.s
        return (s.model.paused and s.model.transport_paused
                and (s.simulation or (s.machine.operator_pause_held and s.machine.pickup_array_paused()))
                and s.controller.get_array_pause_action_state()["can_resume_entire_array"])

    def progress(self):
        progress = self.s.controller.get_loaded_array_control_state()
        _require(progress["stock_id"] == self.s.assignment.stock_id
                 and progress["target_well_count"] == 96, "Water96 targets unavailable")
        return progress["completed_well_count"]

    def reached(self, threshold, action="Pause"):
        _require(self.s.controller.get_array_run_state() == "running", f"Water96 stopped before {action}")
        return self.progress() >= threshold

    def pause_once(self, threshold):
        s = self.s
        s.check()
        _require(self.progress() < 96, "Missed Water96 Pause")
        self.pause_phase = "requested"
        self.expected = ["pause"]
        s.click(self.pause, "Pause", "pause")
        _require(not self.expected and s.model.paused, "Water96 Pause declined")
        yield from s.wait(self.held, "confirmed Water96 Pause")
        self.pause_phase = "held"
        # Leave the held state visible and let an in-flight receipt settle.
        s.view.statusBar().showMessage("Water96 paused. Checking saved well credits before Resume.")
        until = time.monotonic() + 1
        yield from s.wait(lambda: time.monotonic() >= until and self.held(), "settled Water96 Pause")
        saved, count = verified_pause(s.experiment, self.active, threshold)
        _require(self.progress() == count and threshold <= count < 96, "Paused credits disagree")
        # Each read can leave serial callbacks pending on the GUI thread.
        yield
        yield from s.wait(self.held, "Water96 credit check")
        _require(verified_pause(s.experiment, self.active, threshold) == (saved, count), "Paused Water96 progress changed")
        self.paused_credits = count
        yield
        yield from s.wait(self.held, "Water96 Resume readiness")
        self.expected = ["resume"]
        s.click(self.pause, "Paused\nActions…", "resume")
        _require(not self.expected and not s.model.paused, "Water96 Resume declined")
        self.pause_phase = "resuming"
        yield from s.wait(lambda: not s.model.transport_paused
                          and (s.simulation or not s.machine.operator_pause_held), "Water96 Resume feedback")
        self.pause_phase = None
        s.view.statusBar().clearMessage()
        return count

    def stop_ready(self):
        s = self.s
        _require(s.controller.get_array_run_state() in ("stop_requested", "resume_ready"),
                 "Missed Water96 Stop After Well")
        return (s.controller.get_array_run_state() == "resume_ready" and s.withdrawn(True)
                and self.start.text() == "Resume Print" and self.start.isEnabled())

    def stop_once(self, threshold):
        s = self.s
        _require(self.progress() < 96, "Missed Water96 Stop After Well")
        self.stopping = True
        s.click(self.start, "Stop After Well")
        _require(s.controller.get_array_run_state() == "stop_requested"
                 and self.start.text() == "Stop Pending" and not self.start.isEnabled(),
                 "Water96 Stop After Well declined")
        yield from s.wait(self.stop_ready, "settled Water96 Stop After Well")
        self.stopped = verified_stop(s.experiment, self.active, threshold)
        _require(self.progress() == self.stopped[1], "Stopped credits disagree")
        yield
        self.expected = ["resume_print"]
        s.click(self.start, "Resume Print")
        s.check()
        _require(not self.expected and s.controller.get_array_run_state() == "running"
                 and self.start.text() == "Stop After Well", "Water96 Resume Print declined")
        self.stopping = False
        return self.stopped[1]

    def run(self, evidence):
        s = self.s
        pressure = s.view.pressure_box.pressure_regulation_button
        _require(self.dock_check() == self.dock, "Evaporation plate dock check changed")
        if not s.simulation:
            s.machine.begin_pickup_array(s.plan)
        s.click(pressure, "Regulate Pressure")
        yield from s.wait(lambda: s.model.regulating_print_pressure and s.model.regulating_refuel_pressure
                          and s.withdrawn(True), "array pressure regulation")
        _require(self.dock_check() == self.dock and self.progress() == 0,
                 "Water96 dock or progress changed during preflight")
        imaging = s.controller.get_print_array_imaging_calibration_preflight()
        refuel = s.controller.get_print_array_refuel_check_preflight()
        _require(refuel["ok"] is True and refuel["code"] == "not_required",
                 "Unexpected Water96 refuel preflight")
        if (not s.simulation and imaging["ok"] is False and imaging.get("record")
                and imaging["code"] in SETTINGS_MISMATCH_OVERRIDE_CODES):
            s.fail_before_print(imaging["code"])
            yield from s.begin_cleanup()
            return
        _require(imaging["ok"] is True and imaging["code"] == "ok", "Water96 print preflight needs review")
        # Release the GUI thread after preflight so queued serial callbacks can run.
        yield
        yield from s.wait(self.start_ready, "Water96 Start readiness")
        _require(self.dock_check() == self.dock, "Evaporation plate dock check changed")
        yield from self.start_once()
        if not s.simulation and s.machine.pickup_start_rejected():
            yield from s.recover_rejected_start()
            return
        pauses = []
        stop = None
        for threshold in ((48,) if s.scenario is None else s.scenario.pauses):
            _require(not pauses or pauses[-1]["actual"] < threshold, "Missed next Water96 Pause")
            yield from s.wait(lambda: self.reached(threshold), f"first {threshold} Water96 credits")
            count = yield from self.pause_once(threshold)
            pauses.append({"requested": threshold, "actual": count})
        if s.scenario is not None and s.scenario.stop_after is not None:
            threshold = s.scenario.stop_after
            yield from s.wait(lambda: self.reached(threshold, "Stop After Well"), f"first {threshold} Water96 credits")
            count = yield from self.stop_once(threshold)
            stop = {"requested": threshold, "actual": count}
        yield from s.wait(lambda: s.controller.get_array_run_state() == "idle" and s.withdrawn(True),
                          "Water96 array completion")
        _require(s.plan.state.value == "completed" and self.progress() == 96, "Incomplete Water96 array")
        s.click(pressure, "Deregulate Pressure")
        yield from s.wait(lambda: not s.model.regulating_print_pressure and not s.model.regulating_refuel_pressure
                          and s.withdrawn(True), "array pressure shutdown")
        _require(s.plan == verified_complete(s.experiment, self.active), "Saved Water96 completion changed")
        if not s.simulation:
            yield
            yield from s.wait(lambda: s.withdrawn(True), "post-print idle")
            s.machine.end_pickup_array()
            yield from s.wait(s.must_stop.verify_array, "saved Water96 trace")
        if s.scenario is None:
            s.record("printed", **evidence, paused_credits=pauses[0]["actual"])
        else:
            s.record("printed", **evidence, pauses=pauses, stop_after=stop, final_credits=self.progress())
