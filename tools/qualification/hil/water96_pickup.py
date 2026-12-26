"""One slot 1 round trip in the admitted Qt window. No driver or second connection."""

import re
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QInputEvent
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QWidget

from ExecutionPlanRevision import build_locked_revision
from MotionPositionContract import canonicalize_position
from rack_box import VolumeDialog
from tools.hil_pilot_contract import IMAGER_TIMEOUT, LC001_UART, NO_MEASUREMENT, PREFLIGHT_REJECTED, START_REFUSED


_RESULT_TIMEOUT_S = 120  # Bound a missing software result. The owner sets the session deadline.


@dataclass(frozen=True)
class HeadAssignment:
    """Identity across plan revisions. Only the accepted volume dialog supplies the fill."""
    plan_id: str
    stock_id: str
    head_id: str
    slot: int
    volume_ul: float | None = None

    def evidence(self):
        # The existing receipt carries stock_id only with the calibration result.
        return dict(plan_id=self.plan_id, head_id=self.head_id, slot=self.slot, volume_ul=self.volume_ul)


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _unexpected_dialog(widget):
    # Only a short public caption and message. Never read inputs, details or rich text.
    def brief(text):
        text = " ".join(text.split())
        if re.search(r"(?i)password|credential|secret|token|authorization|private key|://|<[^>]*>", text):
            return "[redacted]"
        return "".join(c for c in text if c.isprintable())[:100]

    title = brief(widget.windowTitle()) or type(widget).__name__
    text = brief(widget.text()) if isinstance(widget, QMessageBox) else ""
    return f"Unexpected dialog {title}. {text}".rstrip()


def install_pickup(app, components, setup, must_stop, record, *, calibration=False, printing=False, scenario=None):
    """The Pi owner installs this only after the attended fixture and Home gate."""
    _require(not printing or calibration, "Water96 printing requires an attended calibration")
    if scenario is not None:
        from .water96_scenario import Water96Scenario

        _require(printing and components.controller.runtime_context.is_simulation is True
                 and type(scenario) is Water96Scenario, "Water96 scenarios require a simulated print")
    # The Firmware tab can launch service workers outside this app's transport.
    components.view.speed_profiles_tab.setEnabled(False)
    session = _Pickup(app, components, setup, must_stop, record, calibration, printing, scenario)
    session.timer.start(100)
    return session


class _Pickup(QObject):
    def __init__(self, app, components, setup, must_stop, record, calibration=False, printing=False, scenario=None):
        super().__init__(components.view)
        self.app, self.view, self.setup = app, components.view, setup
        self.machine, self.controller = components.machine, components.controller
        self.simulation = self.controller.runtime_context.is_simulation
        self.model = components.model.machine_model
        self.rack = components.model.rack_model
        self.experiment = components.model.experiment_model
        self.connect_button = self.view.connection_widget.machine_connect_button
        self.must_stop, self.record = must_stop, record
        self.calibration = calibration
        self.printing = printing
        self.scenario = scenario
        self.array = None
        self.imaging = False
        self.recovery = None
        self.unexpected_dialog = self.stop_reason = None
        self.calibration_dialog = self.gripper_prompt = None
        self.calibrating = self.applying_calibration = self.advancing = False
        self.awaiting_calibration_lock = False
        self.dialog = self.problem = self.plan = self.epoch = None
        self.assignment = self.session = None
        self.volume_requested = self.custody = False
        self.timer = QTimer(self)
        self.steps = self.run()
        self.timer.timeout.connect(self.tick)
        self.controller.error_occurred_signal.connect(self.error)
        self.app.installEventFilter(self)

    def error(self, title, text):
        self.problem = f"{title}. {text}"

    def eventFilter(self, widget, event):
        if (self.calibrating or self.array or self.recovery) and self.block_input(widget, event):
            return True
        if self.custody and widget is self.view and event.type() == QEvent.Close:
            event.ignore()
            self.problem = "Close requested during the attended transfer"
            return True
        if event.type() == QEvent.Show and isinstance(widget, QDialog) and widget is not self.dialog:
            transfer = getattr(self.machine, "_rack_transfer", None)
            if (self.volume_requested and isinstance(widget, VolumeDialog)
                    and widget.parent() is self.view.rack_box):
                self.volume_requested = False
                self.volume_prompt(widget)
            elif (isinstance(widget, QMessageBox) and widget.parent() is self.view
                  and widget.windowTitle() == "Gripper confirmation required"
                  and ((transfer and transfer.prompt) or ((self.calibrating or self.array)
                       and getattr(self.machine, "_gripper_ack_required", False)
                       and getattr(self.machine, "_tx_paused", False)))):
                self.gripper_prompt = widget
            elif not ((self.calibration_dialog and self.calibration_dialog(widget))
                      or (self.array and self.array.dialog(widget))):
                self.unexpected_dialog = self.unexpected_dialog or _unexpected_dialog(widget)
                if self.calibrating or self.array or self.recovery:
                    # A synchronous click may be inside exec(). Fence writes
                    # now, without re-entering the generator or answering it.
                    self.stop_and_record(self.unexpected_dialog)
        return False

    def block_input(self, widget, event):
        # Programmatic clicks still use the real controls. Exclude unsolicited
        # input during imaging and printing, including app-wide movement shortcuts.
        if event.type() == QEvent.Shortcut:
            return event.key().toString() != "Esc"
        if not isinstance(widget, QWidget) or not isinstance(event, QInputEvent):
            return False
        if event.type() in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride):
            if event.key() == Qt.Key_Escape:
                return False
        window = widget.window()
        if window is self.gripper_prompt or window is self.dialog:
            return False
        if (not self.timer.isActive() and isinstance(window, QMessageBox)
                and window.windowTitle() == "Calibration Error" and window.icon() == QMessageBox.Warning
                and window.standardButtons() == QMessageBox.Ok and widget is window.button(QMessageBox.Ok)):
            # Interrupting the imager can report its error in a nested event loop.
            return False
        if (isinstance(window, QMessageBox) and isinstance(widget, QPushButton)
                and window.standardButton(widget) in (QMessageBox.Cancel, QMessageBox.Abort, QMessageBox.No)):
            return False
        if widget is getattr(self.view.connection_widget, "pause_machine_button", None):
            return False
        if self.array and (widget is getattr(window, "keep_paused_button", None)
                           or (widget is self.array.start and widget.text() == "Stop After Well")):
            return False
        if widget is self.view.coordinates_box.toggle_motor_button and widget.text() == "Disable Motors":
            return False
        imager = getattr(getattr(self.view, "pressure_box", None), "_droplet_imager_dialog", None)
        return not (imager and widget is getattr(imager, "calibrate_all_button", None)
                    and imager.model.calibration_manager.has_open_droplet_calibration_sequence())

    def volume_prompt(self, dialog):
        # Keep the normal Edit Volume action and its model update. Never reuse a preset fill.
        def observe_volume():
            self.assignment = replace(self.assignment, volume_ul=dialog.get_volume())

        dialog.accepted.connect(observe_volume)
        if self.calibration:
            # Only the calibration fixture explicitly specifies 200 µL.
            def submit():
                try:
                    self.check()
                    _require(self.app.activeModalWidget() is dialog, "Expected the slot 1 volume dialog")
                    dialog.volume_spinbox.setValue(200.0)
                    _require(dialog.get_volume() == 200.0, "Fixture volume unavailable")
                    update, = [b for b in dialog.findChildren(QPushButton) if b.text() == "Update volume"]
                    _require(update.isVisible() and update.isEnabled(), "Volume control unavailable")
                    update.click()
                except Exception as exc:
                    self.problem = str(exc)
                    dialog.reject()
            QTimer.singleShot(0, submit)
            return
        dialog.setWindowTitle("Water96 · Home observed")
        dialog.setFixedSize(460, 245)
        message = QLabel("If Y travel, switch response and backoff were normal, enter the actual "
                         "slot 1 Water volume in µL. Update volume will confirm slot 1 and start "
                         "pickup. Cancel if anything is uncertain or has changed.")
        message.setWordWrap(True)
        dialog.layout().insertWidget(0, message)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(dialog.reject)
        dialog.layout().addWidget(cancel)
        dialog.volume_spinbox.setValue(0)

    def stop_and_record(self, reason):
        if self.stop_reason:
            return self.stop_reason
        self.stop_reason = reason
        if not self.simulation:
            try:
                self.machine.stop_pickup(reason)
            except Exception as failure:
                self.stop_reason += f". Stop unverified. {failure}"
        try:
            self.record("cleanup_failed" if self.recovery else "failed", reason=self.stop_reason)
        except Exception as failure:
            print(f"Water96 failure could not be saved. {failure}", flush=True)
        return self.stop_reason

    def tick(self):
        if self.advancing:
            return
        self.advancing = True
        try:
            self.check()
            if self._diagnostics_pending():
                return
            next(self.steps)
            return
        except StopIteration as result:
            self.timer.stop()
            self.app.removeEventFilter(self)
            if result.value in ("complete", "returned_after_failure"):
                self.app.quit()
            return
        except Exception as exc:
            self.timer.stop()
            reason = self.stop_and_record(self.unexpected_dialog or str(exc) or type(exc).__name__)
            if self.dialog:
                self.dialog.reject()
            try:
                self.steps.close()
            except Exception as failure:
                reason += f". Cleanup unverified. {failure}"
                print(reason, flush=True)
            if not self.custody:
                self.app.removeEventFilter(self)
            self.view.statusBar().showMessage(
                f"Water96 automation stopped. Verify motion and clearance. {reason}")
        finally:
            self.advancing = False

    def _diagnostics_pending(self):
        # Only the next normal action can wait. Expiry, failures and any
        # protective shutdown still run before this check on every Qt turn.
        capture = getattr(self.machine, "_telemetry_capture", None)
        return bool(capture and getattr(capture, "checkpoint_pending", lambda: False)())

    def _expected_queue_clear(self):
        clear = self.controller.get_queue_clear_state()
        if clear["state"] == "idle":
            return True
        # The simulator posts its confirmation on a later Qt turn. Stop After
        # Well still waits for resume_ready and verifies the saved checkpoint.
        return (self.simulation is True and self.array is not None and self.array.stopping
                and self.controller.get_array_run_state() == "stop_requested"
                and clear["state"] == "pending" and clear.get("intent") == "safe_stop_boundary")

    def check(self):
        _require(not self.must_stop() and self.view.isEnabled(), "Session expired or revoked")
        _require(not self.unexpected_dialog, self.unexpected_dialog)
        _require(not self.problem, self.problem)
        if not self.simulation:
            guard = self.machine.pickup_evidence()
            failure = guard["failure"]
            # The trigger timeout is asynchronous. The other terminal pre-print
            # failures enter explicitly at their decision point.
            if (self.printing and self.imaging and self.recovery is None
                    and guard.get("recovery") == "available" and failure == IMAGER_TIMEOUT):
                self.accept_recovery(failure)
            if self.recovery:
                _require(failure == self.recovery_failure and guard.get("recovery") == self.recovery,
                         "Return permission lost")
                if self.recovery_position is not None:
                    _require(self.model.get_current_position_dict_capital() == self.recovery_position,
                             "Position changed before recovery move")
                if self.recovery in ("unload", "park", "done"):
                    _require(not self.model.regulating_print_pressure and not self.model.regulating_refuel_pressure,
                             "Unexpected regulation during recovery")
            else:
                _require(not failure, failure)
        _require(not self.controller.rack_recovery_required(), "Rack review required")
        if self.array:
            self.array.check()
        else:
            _require(not self.model.paused and not self.model.transport_paused
                     and self.controller.get_array_run_state() == "idle", "Printer interrupted or requires recovery")
        _require(self._expected_queue_clear()
                 and self.controller.get_xy_motion_recovery_state() == "idle"
                 and not getattr(self.machine, "regulator_motion_fault", None)
                 and not getattr(self.machine, "_transport_fault_report", None),
                 "Printer interrupted or requires recovery")
        if self.session is not None:
            _require(self.model.is_connected() and (self.simulation or
                     (self.machine._regulator_session == self.session
                      and self.controller.get_machine_port() == LC001_UART)), "Connection changed")
        if self.epoch is not None:
            _require(self.model.motors_are_enabled() and self.model.motors_are_homed()
                     and self.model.get_motion_trust_epoch() == self.epoch, "Lost Home")
        if self.plan:
            current = self.experiment.get_execution_plan_snapshot()
            assignment = self.assignment
            _require(assignment.slot == 1 and self.slot.number == assignment.slot - 1
                     and self.rack.slots[self.slot.number] is self.slot, "Water96 slot assignment changed")
            # A real result-producing sweep durably locks the design before Apply.
            if self.awaiting_calibration_lock and current is not self.plan:
                _require(self.calibrating and self.plan is self.original_plan and current
                         and current == build_locked_revision(self.plan, reason="calibration_started",
                                                              timestamp_utc=current.locked_at_utc),
                         "Unexpected calibration lock")
                self.plan = current
                self.awaiting_calibration_lock = False
            _require(self.view.model.experiment_model is self.experiment
                     and (current is self.plan or (self.calibrating and self.applying_calibration))
                     and current and current.plan_id == assignment.plan_id
                     and len(current.stocks) == 1
                     and current.stocks[0].stock_id == assignment.stock_id
                     and current.stocks[0].printer_head_id in (None, assignment.head_id)
                     and self.view.model.rack_model is self.rack
                     and self.head.printer_head_id == assignment.head_id
                     and self.head.get_stock_id() == assignment.stock_id
                     and (self.slot.printer_head is self.head or self.rack.gripper_printer_head is self.head)
                     and (assignment.volume_ul is None or self.head.get_current_volume() == assignment.volume_ul),
                     "Water96 plan, stock, head or volume changed")

    def click(self, button, text, action=None):
        self.check()
        _require(not self.app.activeModalWidget() and button.isVisible() and button.isEnabled()
                 and button.text() == text, f"Expected an available {text} button")
        if action and self.recovery:
            _require(self.recovery == action and action in ("unload", "park"), "Unexpected recovery move")
            self.machine.pickup_recovery_click(action, button.click)
            self.recovery_position = None
            self.recovery = "park" if action == "unload" else "done"
        elif action and not self.simulation:
            self.machine.pickup_click(action, button.click)
        else:
            button.click()

    def wait(self, condition, description):
        until = time.monotonic() + _RESULT_TIMEOUT_S
        while not condition():
            yield
            _require(time.monotonic() < until, f"Timed out waiting for {description}")
        self.check()

    def idle(self):
        return (self.machine.check_if_all_completed() and not self.model.is_busy()
                and (self.simulation or self.machine.rack_idle())
                and (self.epoch is None or self.controller._configuration_capture_readiness()["ready"]))

    def observe(self, title, prompt):
        self.check()
        box = self.dialog = QMessageBox(QMessageBox.Question, title, prompt,
                                        QMessageBox.Ok | QMessageBox.Cancel, self.view)
        box.setObjectName("water96Observation")
        box.setDefaultButton(QMessageBox.Cancel)
        box.open()
        while box.isVisible():
            yield
        self.dialog = None
        _require(box.result() == QMessageBox.Ok, f"{title} declined")
        self.check()

    def inventory(self, loaded):
        _require(self.slot.printer_head is (None if loaded else self.head)
                 and self.slot.locked == loaded
                 and self.rack.gripper_printer_head is (self.head if loaded else None)
                 and self.rack.gripper_slot_number == (self.assignment.slot - 1 if loaded else None),
                 "Slot 1 and gripper disagree")

    def withdrawn(self, loaded):
        if getattr(self.machine, "_rack_transfer", None) or not self.idle():
            return False
        if not self.simulation:
            expected = ["load"] if loaded else ["load", "unload"]
            _require(self.machine.pickup_evidence()["settled"] == expected, "Withdrawal unverified")
        if self.recovery in ("unload", "park") and not self.machine.pickup_cleanup_ready():
            return False
        self.inventory(loaded)
        return True

    def move_to(self, name):
        """Use the saved location, independently checking the reported endpoint after drain."""
        label, action = {"camera": ("Camera", "camera"), "home": ("Home Position", "park")}[name]
        loaded = name == "camera"
        yield from self.wait(lambda: self.withdrawn(loaded), f"{label} readiness")
        locations = self.view.model.location_model
        saved = dict(locations.get_location_dict(name) or {})
        position = self.model.get_current_position_dict_capital
        target = canonicalize_position(position(), saved)["canonical_position"]
        axes = self.model.get_position_telemetry_snapshot()["axes"]
        before = self.machine.command_queue.command_number
        self.click(self.view.coordinates_box.location_buttons[name], label, action)
        _require(self.machine.command_queue.command_number > before, f"{label} move refused")
        yield from self.wait(lambda: self.withdrawn(loaded), f"arrival at {label}")
        after = self.model.get_position_telemetry_snapshot()["axes"]
        reported = position()
        _require(locations.get_location_dict(name) == saved and reported == target
                 and all(after[axis]["generation"] > axes[axis]["generation"] for axis in "XYZ"),
                 f"{label} unverified after movement")
        return dict(target_xyz=target, reported_xyz=reported)

    def calibrate(self, assignment):
        from tools.qualification.hil.water96_calibration import calibrate_head

        self.calibrating = True
        try:
            measured = yield from calibrate_head(self)
            self.check()
            if self.recovery:
                _require(self.recovery == "cleanup" and measured is None, "Imager cleanup incomplete")
                return
            _require(not self.applying_calibration and self.plan is not self.original_plan
                     and self.plan.stocks[0].printer_head_id == assignment.head_id
                     and measured["stock_id"] == assignment.stock_id
                     and self.plan.stocks[0].calibration_record_key,
                     "Calibration not applied to the loaded Water head")
            yield from self.wait(lambda: self.withdrawn(True), "calibrated return readiness")
            self.record("calibrated", **assignment.evidence(), **measured)
            yield
            yield from self.wait(lambda: self.withdrawn(True), "verified calibrated pickup")
        finally:
            self.calibrating = False

    def accept_recovery(self, failure, **details):
        guard = self.machine.pickup_evidence()
        _require(guard["failure"] == failure and guard.get("recovery") == "available",
                 "Pre-print return not authorized")
        self.recovery = "available"
        self.recovery_failure = failure
        self.recovery_position = self.model.get_current_position_dict_capital()
        self.record("failed", reason=failure, **details)

    def fail_before_print(self, code, *, sweep_rejection=None):
        self.check()
        _require(self.printing and not self.simulation and not self.recovery and self.withdrawn(True)
                 and self.model.regulating_print_pressure and self.model.regulating_refuel_pressure,
                 "Expected a settled attended pre-print failure")
        if code == "invalid_measurement":
            failure = NO_MEASUREMENT
            confirmed = self.machine.fail_pickup_sweep(self.controller, sweep_rejection)
        else:
            failure = PREFLIGHT_REJECTED
            confirmed = self.machine.fail_pickup_preflight(self.controller)
        _require(confirmed == code, "Pre-print failure changed")
        self.accept_recovery(failure, reason_code=code)

    def recover_rejected_start(self):
        """The one Start click failed. Require fresh idle evidence without retrying it."""
        self.check()
        _require(self.printing and not self.simulation and not self.recovery
                 and self.machine.pickup_start_rejected(), "Unverified Start refusal")
        yield
        yield from self.wait(lambda: self.withdrawn(True) and self.machine.pickup_start_settled()
                             and self.controller._array_recovery_boundary(), "idle after refused Start")
        _require(self.array.dock_check() == self.array.dock and self.array.progress() == 0,
                 "Water96 dock or progress changed after Start refusal")
        code = self.machine.fail_pickup_start(self.controller)
        _require(code == "start_refused", "Unexpected Water96 Start outcome")
        self.accept_recovery(START_REFUSED, reason_code=code)
        yield from self.begin_cleanup()

    def verify_unprinted(self):
        from .array_observer import snapshot

        plan, checkpoint, progress = snapshot(self.experiment).decode()
        _require(plan == self.plan and plan.state.value == "active"
                 and checkpoint.state == "clean" and not checkpoint.intents
                 and not checkpoint.last_dispense and not checkpoint.reviews
                 and all(progress[w.well_id]["reagents"][self.assignment.stock_id]["added_droplets"] == 0
                         for w in plan.wells), "Water96 plan or print progress changed")

    def begin_cleanup(self):
        self.verify_unprinted()
        yield
        yield from self.wait(lambda: self.withdrawn(True) and self.machine.pickup_cleanup_ready(),
                             "pre-print failure settlement")
        self.machine.begin_pickup_cleanup()
        self.recovery = "cleanup"

    def inspect_failed_return(self, evidence, array):
        box = self.view.pressure_box
        _require(self.recovery == "cleanup" and box.calibration_session_is_idle(),
                 "Imager cleanup incomplete")
        self.click(box.pressure_regulation_button, "Deregulate Pressure")
        yield from self.wait(lambda: not self.model.regulating_print_pressure
                             and not self.model.regulating_refuel_pressure
                             and self.withdrawn(True) and self.machine.pickup_cleanup_ready(),
                             "verified regulator shutdown")
        self.machine.end_pickup_cleanup()
        self.recovery = "unload"
        self.check()
        self.record("cleanup_verified", **evidence)
        yield
        yield from self.wait(lambda: self.withdrawn(True), "post-failure return readiness")
        description = {
            IMAGER_TIMEOUT: "Imager trigger unacknowledged. Ejection is uncertain.",
            NO_MEASUREMENT: "The completed sweep produced no usable measurement.",
            PREFLIGHT_REJECTED: "Print settings did not match the applied calibration.",
            START_REFUSED: "The controller refused Start Array before printing began.",
        }[self.recovery_failure]
        yield from self.observe("Water96 · Pre-print failure", f"{description} No array will print. "
                                "Is the Water head secure, slot 1 empty and the return route clear? "
                                "OK authorizes return to slot 1 only. Cancel if uncertain.")
        yield from self.wait(lambda: self.withdrawn(True), "inspected return readiness")
        self.record("return_requested", **evidence)
        _require(array.dock_check() == array.dock, "Evaporation plate dock check changed")
        self.verify_unprinted()
        yield
        yield from self.wait(lambda: self.withdrawn(True), "verified return clearance")

    def connect_and_home(self):
        yield from self.wait(self.view.isVisible, "window")
        _require(not self.model.is_connected() and self.rack.gripper_printer_head is None
                 and not self.experiment.get_execution_plan_snapshot(), "Expected an empty session")
        connection = self.view.connection_widget
        if not self.simulation:
            _require(not connection.simulation_mode and not connection.legacy_mode
                     and connection.machine_default == connection.port_label.text() == LC001_UART,
                     "Unexpected LC-001 connection target")
        self.click(self.connect_button, "Connect")
        yield from self.wait(self.model.is_connected, "Connect")
        self.session = True if self.simulation else self.machine._regulator_session
        _require(self.session, "Connection has no verified transport session")
        _require(not self.model.motors_are_enabled(), "Unexpected initial motor state")
        yield from self.wait(self.idle, "idle connection")
        coordinates = self.view.coordinates_box
        self.click(coordinates.toggle_motor_button, "Enable Motors", "enable")
        yield from self.wait(lambda: self.model.motors_are_enabled() and self.idle(), "motor enable")
        _require(self.rack.gripper_printer_head is None, "Home requires an empty gripper")
        self.click(coordinates.home_button, "Home Motors", "home")
        yield from self.wait(self.model.motors_are_homed, "Home")
        self.epoch = self.model.get_motion_trust_epoch()
        yield from self.wait(self.idle, "settled Home")
        self.record("homed")
        if self._diagnostics_pending():
            yield

    def prepare(self):
        self.view.show_well_plate_tab()
        self.click(self.setup, "Load Water96")
        yield from self.wait(lambda: self.setup.text() != "Loading Water96…", "Water96 import")
        self.plan = self.original_plan = self.experiment.get_execution_plan_snapshot()
        _require(self.setup.text() == "Water96 loaded" and self.plan and len(self.plan.wells) == 96
                 and len(self.plan.stocks) == 1 and self.plan.stocks[0].factor_name == "Water",
                 "Water96 preparation failed")
        self.setup.setToolTip("Slot 1 calibration, one Water96 array and return." if self.printing else
                              "Slot 1 calibration and return. No array printing." if self.calibration else
                              "Slot 1 pickup and return only. No calibration or printing.")
        self.slot = self.rack.slots[0]
        self.head = self.slot.printer_head
        _require(self.head and not self.slot.confirmed and self.head.printer_head_id
                 and self.plan.stocks[0].printer_head_id in (None, self.head.printer_head_id),
                 "Expected Water in slot 1")
        self.assignment = HeadAssignment(plan_id=self.plan.plan_id, stock_id=self.plan.stocks[0].stock_id,
                                         head_id=self.head.printer_head_id, slot=1)
        self.check()
        self.inventory(False)
        label = self.view.rack_box.slot_widgets[self.assignment.slot - 1][1]
        _require(label.isEnabled() and label.isVisible(), "Volume unavailable")
        self.volume_requested = True
        label.doubleClicked.emit()
        self.check()
        volume = self.assignment.volume_ul
        _require(volume and volume > 0, "Home observation or volume missing")
        if self.calibration:
            _require(volume == 200.0, "Expected the 200 µL Water fixture")
        return self.assignment

    def request_pickup(self, slot_button):
        _require(not getattr(self.controller, "last_rack_refusal", None), "Prior rack refusal")
        before = self.machine.command_queue.command_number
        guard = None if self.simulation else self.machine.pickup_evidence()
        self.click(slot_button, "Load", "load")
        # Only a new, explicit pre-publication refusal with no wire or queue
        # change can end custody without observing a physical return.
        refusal = getattr(self.controller, "last_rack_refusal", None)
        if (refusal and refusal.startswith("Rack Load blocked (slot 1).")
                and (self.simulation or self.machine.pickup_evidence() == guard)
                and not getattr(self.machine, "_rack_transfer", None)
                and not self.controller.rack_recovery_required()
                and self.machine.command_queue.command_number == before and self.machine.check_if_all_completed()):
            self.inventory(False)
            self.record("refused", reason=refusal)
            self.custody = False
            self.connect_button.setEnabled(True)
            self.view.statusBar().showMessage(refusal)
            return False
        return True

    def load_head(self, slot_button, evidence):
        self.record("prepared", **evidence)
        if self._diagnostics_pending():
            yield
        self.click(slot_button, "Confirm")
        _require(self.slot.confirmed, "Slot confirmation failed")
        yield from self.wait(self.idle, "rack readiness")
        self.inventory(False)
        self.custody = True
        self.connect_button.setEnabled(False)
        # Journal writes can leave serial callbacks queued on the Qt thread.
        # Give them a turn and check the machine again before each rack click.
        self.record("pickup_requested", **evidence)
        yield
        yield from self.wait(self.idle, "pickup readiness")
        self.inventory(False)
        if not self.request_pickup(slot_button):
            return False
        yield from self.wait(lambda: self.withdrawn(True), "pickup withdrawal")
        return True

    def verify_pickup(self, evidence):
        array = None
        prompt = "Is the Water head securely held and clear of the empty slot 1? "
        operation = "calibration and the return" if self.calibration else "the return"
        if self.printing:
            from tools.qualification.hil.water96_array import Water96Array

            array = Water96Array(self)
            prompt += ("Is the shallow 384-well plate ready, the evaporation plate seated "
                       "in the dock and the travel area clear? ")
            operation = "calibration, one 96-well print with Pause and Resume, then return"
            if self.scenario is not None:
                operation = "calibration, one simulated 96-well print, then return"
        yield from self.observe("Water96 · Check pickup",
                                f"{prompt}OK starts {operation}. Cancel if uncertain.")
        yield from self.wait(lambda: self.withdrawn(True), "return readiness")
        self.record("held", **evidence)
        yield
        yield from self.wait(lambda: self.withdrawn(True), "verified pickup before return")
        return array

    def return_head(self, slot_button, evidence):
        self.click(slot_button, "Unload", "unload")
        yield from self.wait(lambda: self.withdrawn(False), "return withdrawal")
        if self.recovery:
            self.recovery_position = self.model.get_current_position_dict_capital()
        final_check = ("motion stopped and the route to Home Position clear? "
                       "OK moves there and disconnects the app." if self.calibration else
                       "motion stopped and shutdown safe? OK disconnects the app.")
        yield from self.observe("Water96 · Check return",
                                "Is the Water head seated in slot 1, the gripper empty and clear, " + final_check)
        yield from self.wait(lambda: self.withdrawn(False), "shutdown readiness")
        self.record("returned", **evidence)
        if self._diagnostics_pending():
            yield
        if self.recovery:
            self.verify_unprinted()

    def run_head(self, assignment):
        """One admitted assignment, from confirmation through inspected same-slot return."""
        _require(assignment == self.assignment and type(assignment.slot) is int and assignment.slot == 1
                 and assignment.volume_ul is not None and not self.slot.confirmed and not self.custody,
                 "Water96 head assignment changed or already used")
        self.check()
        self.inventory(False)
        slot_button = self.view.rack_box.slot_widgets[assignment.slot - 1][2]
        evidence = assignment.evidence()
        if not (yield from self.load_head(slot_button, evidence)):
            return False
        array = yield from self.verify_pickup(evidence)
        if self.calibration:
            yield from self.calibrate(assignment)
        if array and not self.recovery:
            self.array = array
            try:
                yield from array.run(evidence)
            finally:
                self.array = None
        if self.recovery:
            yield from self.inspect_failed_return(evidence, array)
        elif array:
            yield
            yield from self.wait(lambda: self.withdrawn(True), "printed head return readiness")
        yield from self.return_head(slot_button, evidence)
        return True

    def run(self):
        yield from self.connect_and_home()
        assignment = yield from self.prepare()
        if not (yield from self.run_head(assignment)):
            return "refused"
        if self.calibration:
            yield
            endpoint = yield from self.move_to("home")
            self.record("parked", **assignment.evidence(), **endpoint)
            yield
            yield from self.wait(lambda: self.withdrawn(False), "parked shutdown readiness")
        self.custody = False
        self.connect_button.setEnabled(True)
        self.click(self.connect_button, "Disconnect")
        self.session = self.epoch = None
        yield from self.wait(lambda: not self.model.is_connected() and self.connect_button.isEnabled()
                             and self.connect_button.text() == "Connect", "Disconnect")
        if self.recovery:
            return "returned_after_failure"
        self.record("complete")
        return "complete"
