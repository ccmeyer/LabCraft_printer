"""One slot 1 round trip in the admitted Qt window. No driver or second connection."""

import time

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton

from rack_box import VolumeDialog
from tools.hil_pilot_contract import LC001_UART


_RESULT_TIMEOUT_S = 120  # Bound a missing software result. The owner sets the session deadline.


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def install_pickup(app, components, setup, must_stop, record):
    """The Pi owner installs this only after the attended fixture and Home gate."""
    # The Firmware tab can launch service workers outside this app's transport.
    components.view.speed_profiles_tab.setEnabled(False)
    session = _Pickup(app, components, setup, must_stop, record)
    session.timer.start(100)
    return session


class _Pickup(QObject):
    def __init__(self, app, components, setup, must_stop, record):
        super().__init__(components.view)
        self.app, self.view, self.setup = app, components.view, setup
        self.machine, self.controller = components.machine, components.controller
        self.simulation = self.controller.runtime_context.is_simulation
        self.model = components.model.machine_model
        self.rack = components.model.rack_model
        self.experiment = components.model.experiment_model
        self.connect_button = self.view.connection_widget.machine_connect_button
        self.must_stop, self.record = must_stop, record
        self.dialog = self.problem = self.plan = self.epoch = None
        self.volume = self.session = None
        self.volume_requested = self.custody = False
        self.timer = QTimer(self)
        self.steps = self.run()
        self.timer.timeout.connect(self.tick)
        self.controller.error_occurred_signal.connect(self.error)
        self.app.installEventFilter(self)

    def error(self, title, text):
        self.problem = f"{title}. {text}"

    def eventFilter(self, widget, event):
        if self.custody and widget is self.view and event.type() == QEvent.Close:
            event.ignore()
            self.problem = "Close requested with head location unverified"
            return True
        if event.type() == QEvent.Show and isinstance(widget, QDialog) and widget is not self.dialog:
            transfer = getattr(self.machine, "_rack_transfer", None)
            if (self.volume_requested and isinstance(widget, VolumeDialog)
                    and widget.parent() is self.view.rack_box):
                self.volume_requested = False
                self.volume_prompt(widget)
            elif not (transfer and transfer.prompt and isinstance(widget, QMessageBox)
                      and widget.windowTitle() == "Gripper confirmation required"):
                self.problem = f"Unexpected dialog {widget.windowTitle()}"
        return False

    def volume_prompt(self, dialog):
        # Keep the normal Edit Volume action and its model update. Never reuse a preset fill.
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
        dialog.accepted.connect(lambda: setattr(self, "volume", dialog.get_volume()))

    def tick(self):
        try:
            self.check()
            next(self.steps)
            return
        except StopIteration as result:
            self.timer.stop()
            self.app.removeEventFilter(self)
            if result.value == "complete":
                self.app.quit()
            return
        except Exception as exc:
            self.timer.stop()
            reason = str(exc) or type(exc).__name__
            if not self.simulation:
                try:
                    self.machine.stop_pickup(reason)
                except Exception as failure:
                    reason += f". Stop unverified. {failure}"
            if self.dialog:
                self.dialog.reject()
            if not self.custody:
                self.app.removeEventFilter(self)
            self.view.statusBar().showMessage(
                f"Water96 automation stopped. Verify motion and clearance. {reason}")
            try:
                self.record("failed", reason=reason)
            except Exception as failure:
                print(f"Water96 failure could not be saved. {failure}", flush=True)

    def check(self):
        _require(not self.must_stop() and self.view.isEnabled(), "Session expired or revoked")
        _require(not self.problem, self.problem)
        if not self.simulation:
            failure = self.machine.pickup_evidence()["failure"]
            _require(not failure, failure)
        _require(not self.controller.rack_recovery_required(), "Rack review required")
        _require(not self.model.paused and not self.model.transport_paused
                 and self.controller.get_queue_clear_state()["state"] == "idle"
                 and self.controller.get_xy_motion_recovery_state() == "idle"
                 and self.controller.get_array_run_state() == "idle"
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
            _require(self.view.model.experiment_model is self.experiment
                     and self.experiment.get_execution_plan_snapshot() is self.plan
                     and self.view.model.rack_model is self.rack
                     and self.rack.slots[0] is self.slot
                     and self.head.printer_head_id == self.head_id
                     and self.head.get_stock_id() == self.plan.stocks[0].stock_id
                     and (self.slot.printer_head is self.head or self.rack.gripper_printer_head is self.head)
                     and (self.volume is None or self.head.get_current_volume() == self.volume),
                     "Water96 plan, head or volume changed")

    def click(self, button, text, action=None):
        self.check()
        _require(not self.app.activeModalWidget() and button.isVisible() and button.isEnabled()
                 and button.text() == text, f"Expected an available {text} button")
        if action and not self.simulation:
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
                 and self.rack.gripper_slot_number == (0 if loaded else None),
                 "Slot 1 and gripper disagree")

    def withdrawn(self, loaded):
        if getattr(self.machine, "_rack_transfer", None) or not self.idle():
            return False
        if not self.simulation:
            expected = ["load"] if loaded else ["load", "unload"]
            _require(self.machine.pickup_evidence()["settled"] == expected, "Withdrawal unverified")
        self.inventory(loaded)
        return True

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

    def prepare(self):
        self.view.show_well_plate_tab()
        self.click(self.setup, "Load Water96")
        yield from self.wait(lambda: self.setup.text() != "Loading Water96…", "Water96 import")
        self.plan = self.experiment.get_execution_plan_snapshot()
        _require(self.setup.text() == "Water96 loaded" and self.plan and len(self.plan.wells) == 96
                 and len(self.plan.stocks) == 1 and self.plan.stocks[0].factor_name == "Water",
                 "Water96 preparation failed")
        self.setup.setToolTip("Slot 1 pickup and return only. No calibration or printing.")
        self.slot = self.rack.slots[0]
        self.head = self.slot.printer_head
        _require(self.head and not self.slot.confirmed and self.head.printer_head_id
                 and self.plan.stocks[0].printer_head_id in (None, self.head.printer_head_id),
                 "Expected Water in slot 1")
        self.head_id = self.head.printer_head_id
        self.check()
        self.inventory(False)
        _, label, slot_button, _ = self.view.rack_box.slot_widgets[0]
        _require(label.isEnabled() and label.isVisible(), "Volume unavailable")
        self.volume_requested = True
        label.doubleClicked.emit()
        self.check()
        _require(self.volume and self.volume > 0, "Home observation or volume missing")
        evidence = dict(plan_id=self.plan.plan_id, head_id=self.head_id, slot=1, volume_ul=self.volume)
        self.record("prepared", **evidence)
        self.click(slot_button, "Confirm")
        _require(self.slot.confirmed, "Slot confirmation failed")
        yield from self.wait(self.idle, "rack readiness")
        self.inventory(False)
        return slot_button, evidence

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

    def run(self):
        yield from self.connect_and_home()
        slot_button, evidence = yield from self.prepare()
        self.custody = True
        self.connect_button.setEnabled(False)
        # Journal writes can leave serial callbacks queued on the Qt thread.
        # Give them a turn and check the machine again before each rack click.
        self.record("pickup_requested", **evidence)
        yield
        yield from self.wait(self.idle, "pickup readiness")
        self.inventory(False)
        if not self.request_pickup(slot_button):
            return "refused"

        yield from self.wait(lambda: self.withdrawn(True), "pickup withdrawal")
        yield from self.observe("Water96 · Check pickup",
                                "Is the Water head securely held and clear of the empty slot 1? "
                                "OK starts the return. Cancel if uncertain.")
        yield from self.wait(lambda: self.withdrawn(True), "return readiness")
        self.record("held", **evidence)
        yield
        yield from self.wait(lambda: self.withdrawn(True), "verified pickup before return")
        self.click(slot_button, "Unload", "unload")
        yield from self.wait(lambda: self.withdrawn(False), "return withdrawal")
        yield from self.observe("Water96 · Check return",
                                "Is the Water head seated in slot 1, the gripper empty and clear, "
                                "motion stopped and shutdown safe? OK disconnects the app.")
        yield from self.wait(lambda: self.withdrawn(False), "shutdown readiness")
        self.record("returned", **evidence)
        self.custody = False
        self.connect_button.setEnabled(True)
        self.click(self.connect_button, "Disconnect")
        self.session = self.epoch = None
        yield from self.wait(lambda: not self.model.is_connected() and self.connect_button.isEnabled()
                             and self.connect_button.text() == "Connect", "Disconnect")
        self.record("complete")
        return "complete"
