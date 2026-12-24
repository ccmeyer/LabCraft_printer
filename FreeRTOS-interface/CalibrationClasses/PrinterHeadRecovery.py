"""Printer head recovery controls and command completion handling."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from shiboken6 import isValid


class PrinterHeadRecoveryDialog(QtWidgets.QDialog):
    MODE_PULL_BACK = "pull_back"
    MODE_REFILL = "refill"
    PULL_BACK_MIN_PRESSURE_PSI = -1.0
    PULL_BACK_MAX_PRESSURE_PSI = 0.0
    REFILL_MIN_PRESSURE_PSI = 0.0
    REFILL_MAX_PRESSURE_PSI = 5.0
    DEFAULT_PULL_BACK_PRESSURE_PSI = -1.0
    DEFAULT_REFILL_PRESSURE_PSI = 2.0
    DEFAULT_REFILL_PULSE_WIDTH_US = 5000
    DEFAULT_PREP_POSITION_STEPS = 20000
    DEFAULT_PREP_MOVE_HZ = 5000

    def __init__(self, parent, model, controller):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self._mode = self.MODE_PULL_BACK
        self._phase = "opening"
        self._step_token = None
        self._pending_command = None
        self._last_committed_pressure = None
        self._last_committed_pulse_width = None
        self._saved_refuel_pressure = None
        self._saved_refuel_pulse_width = None

        self.setWindowTitle("Printer Head Recovery")
        self.setModal(True)
        self.setMinimumWidth(420)
        self._build_ui()
        self._setup_shortcuts()
        self._apply_mode_ui(self.MODE_PULL_BACK, enabled=False, set_pressure_default=True)
        self.restore_close_button.setEnabled(False)
        queue = getattr(getattr(controller, "machine", None), "command_queue", None)
        self._connections = []
        for source, name, slot in (
            (controller, "machine_workflow_interrupted_signal", self._interrupted),
            (self._machine_model(), "machine_paused", self._check_context),
            (self._machine_model(), "machine_state_updated", self._check_context),
            (self._machine_model(), "command_numbers_updated", self._check_context),
            (queue, "queue_updated", self._queue_updated),
        ):
            signal = getattr(source, name, None)
            if signal is not None:
                signal.connect(slot)
                self._connections.append((signal, slot))
        QTimer.singleShot(0, self, self._enter_pull_back_mode)

    def _machine_model(self):
        return getattr(self.model, "machine_model", None)

    def _read_float_setting(self, getter_names, default=None):
        machine_model = self._machine_model()
        for name in getter_names:
            getter = getattr(machine_model, name, None)
            if callable(getter):
                try:
                    return float(getter())
                except Exception:
                    pass
        return default

    def _read_int_setting(self, getter_names, default=None):
        value = self._read_float_setting(getter_names, default=default)
        if value is None:
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.mode_label = QtWidgets.QLabel()
        font = self.mode_label.font()
        font.setBold(True)
        self.mode_label.setFont(font)
        layout.addWidget(self.mode_label)

        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)

        self.pressure_spin = QtWidgets.QDoubleSpinBox()
        self.pressure_spin.setDecimals(2)
        self.pressure_spin.setSingleStep(0.05)
        self._configure_recovery_spinbox(self.pressure_spin, self._commit_pressure_spin)
        form.addRow("Refuel pressure (psi):", self.pressure_spin)

        self.pulse_width_spin = QtWidgets.QSpinBox()
        self.pulse_width_spin.setRange(100, 10000)
        self.pulse_width_spin.setSingleStep(50)
        self.pulse_width_spin.setValue(3000)
        self._configure_recovery_spinbox(self.pulse_width_spin, self._commit_pulse_width_spin)
        form.addRow("Refuel pulse width (us):", self.pulse_width_spin)

        self.pulse_count_spin = QtWidgets.QSpinBox()
        self.pulse_count_spin.setRange(1, 1000)
        self.pulse_count_spin.setValue(5)
        self.pulse_count_spin.setKeyboardTracking(False)
        form.addRow("Pulse count:", self.pulse_count_spin)
        layout.addLayout(form)

        button_row = QtWidgets.QHBoxLayout()
        self.pulse_button = QtWidgets.QPushButton("Pulse Refuel")
        self.pulse_button.clicked.connect(self._pulse_refuel)
        self.loading_button = QtWidgets.QPushButton("Move to Loading")
        self.loading_button.clicked.connect(self._move_to_loading)
        self.camera_button = QtWidgets.QPushButton("Move to Camera")
        self.camera_button.clicked.connect(self._move_to_camera)
        button_row.addWidget(self.pulse_button)
        button_row.addWidget(self.loading_button)
        button_row.addWidget(self.camera_button)
        layout.addLayout(button_row)

        mode_row = QtWidgets.QHBoxLayout()
        self.switch_to_refill_button = QtWidgets.QPushButton("Switch to Refill")
        self.switch_to_refill_button.clicked.connect(self._switch_to_refill_mode)
        self.switch_to_pull_back_button = QtWidgets.QPushButton("Switch to Pull Back")
        self.switch_to_pull_back_button.clicked.connect(self._switch_to_pull_back_mode)
        mode_row.addWidget(self.switch_to_refill_button)
        mode_row.addWidget(self.switch_to_pull_back_button)
        layout.addLayout(mode_row)

        self.status_label = QtWidgets.QLabel("Preparing Pull Back Mode...")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        close_row = QtWidgets.QHBoxLayout()
        close_row.addStretch(1)
        self.restore_close_button = QtWidgets.QPushButton("Restore/Close")
        self.restore_close_button.clicked.connect(self.accept)
        close_row.addWidget(self.restore_close_button)
        layout.addLayout(close_row)

    def _setup_shortcuts(self):
        self.shortcut_refuel_many = QShortcut(QKeySequence("z"), self)
        self.shortcut_refuel_many.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_refuel_many.activated.connect(lambda: self._pulse_refuel_count(5))

        self.shortcut_refuel_few = QShortcut(QKeySequence("x"), self)
        self.shortcut_refuel_few.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_refuel_few.activated.connect(lambda: self._pulse_refuel_count(1))

        self.shortcut_pause = QShortcut(QKeySequence("Esc"), self)
        self.shortcut_pause.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_pause.activated.connect(self._pause_from_escape)

    def _configure_recovery_spinbox(self, spinbox, commit_handler):
        spinbox.setKeyboardTracking(False)
        spinbox.setFocusPolicy(QtCore.Qt.StrongFocus)
        spinbox.editingFinished.connect(commit_handler)

    @staticmethod
    def _set_spinbox_value(spinbox, value):
        blocked = spinbox.blockSignals(True)
        spinbox.setValue(value)
        spinbox.blockSignals(blocked)

    @staticmethod
    def _spinbox_is_being_edited(spinbox):
        line_edit = spinbox.lineEdit() if hasattr(spinbox, "lineEdit") else None
        return spinbox.hasFocus() or (line_edit is not None and line_edit.hasFocus())

    def _clear_spinbox_focus(self):
        for spinbox in (self.pressure_spin, self.pulse_width_spin, self.pulse_count_spin):
            if self._spinbox_is_being_edited(spinbox):
                spinbox.clearFocus()

    def _apply_mode_ui(self, mode, enabled, set_pressure_default=False, set_pulse_default=False):
        # Changing ranges or disabling a focused spin box can emit editingFinished.
        if self._phase == "active":
            self._phase = "preparing"
        self._mode = mode
        if mode == self.MODE_PULL_BACK:
            self.mode_label.setText("Pull Back Mode")
            self.pressure_spin.setRange(self.PULL_BACK_MIN_PRESSURE_PSI, self.PULL_BACK_MAX_PRESSURE_PSI)
            if set_pressure_default:
                self._set_spinbox_value(self.pressure_spin, self.DEFAULT_PULL_BACK_PRESSURE_PSI)
        else:
            self.mode_label.setText("Refill Mode")
            self.pressure_spin.setRange(self.REFILL_MIN_PRESSURE_PSI, self.REFILL_MAX_PRESSURE_PSI)
            if set_pressure_default:
                self._set_spinbox_value(self.pressure_spin, self.DEFAULT_REFILL_PRESSURE_PSI)
            if set_pulse_default:
                self._set_spinbox_value(self.pulse_width_spin, self.DEFAULT_REFILL_PULSE_WIDTH_US)
        self._set_controls_enabled(enabled)

    def _set_controls_enabled(self, enabled):
        enabled = bool(enabled) and self._phase == "active"
        for widget in (
            self.pressure_spin,
            self.pulse_width_spin,
            self.pulse_count_spin,
            self.pulse_button,
            self.loading_button,
        ):
            widget.setEnabled(enabled)
        self.camera_button.setEnabled(enabled and self._mode == self.MODE_REFILL)
        self.switch_to_refill_button.setEnabled(enabled and self._mode == self.MODE_PULL_BACK)
        self.switch_to_pull_back_button.setEnabled(enabled and self._mode == self.MODE_REFILL)

    def _block(self, message):
        if self._phase in ("blocked", "closed"):
            return
        self._phase = "blocked"
        self._step_token = self._pending_command = None
        self._set_controls_enabled(False)
        self.restore_close_button.setText("Close without restoring")
        self.restore_close_button.setEnabled(True)
        self.status_label.setText(
            f"{message} Saved settings are unconfirmed. Earlier commands may still run. "
            "Closing does not stop regulation. Check pressure and machine state before continuing."
        )

    def _interrupted(self, *_args):
        self._block("Printer Head Recovery interrupted.")

    def _check_context(self, *_args):
        if self._phase in ("blocked", "closed"):
            return False
        owner = self.parent()
        if owner is not None and (
            owner._printer_head_recovery_dialog is not self or not owner._recovery_window_active()
        ):
            self.close_for_parent()
            return False
        ready = getattr(self.controller, "printer_head_recovery_ready", None)
        if callable(ready) and not ready():
            self._interrupted()
            return False
        return True

    def _queue_updated(self):
        command = self._pending_command
        if not self._check_context() or command is None:
            return
        status = getattr(command, "status", None)
        if status is None:
            return
        queue = self.controller.machine.command_queue
        # A session reset can discard even a completed command before Qt
        # delivers its continuation. A reused sequence number is not ownership.
        if status == "Canceled" or (command not in queue.queue and command not in queue.completed):
            self._interrupted()
        elif status in ("Accepted", "Executing"):
            self.status_label.setText(f"{self._step_label} accepted by controller. Waiting for completion.")

    def _request_step(self, label, method, on_complete, *args, **kwargs):
        """Submit only one transition command. Its successor needs its own completion."""
        if not self._check_context():
            return
        self._phase = "requesting"
        self._step_label = label
        token = self._step_token = object()
        self._set_controls_enabled(False)
        self.restore_close_button.setEnabled(False)
        self.status_label.setText(f"Requesting {label}…")
        if not callable(method):
            self._block(f"{label} unavailable.")
            return

        def deliver(last_completed):
            if token is not self._step_token or not self._check_context():
                return
            # CommandQueue completes a whole prefix. A later command's
            # counter alone cannot confirm this particular transition.
            number = getattr(self._pending_command, "command_number", None)
            if (getattr(self._pending_command, "status", "Completed") != "Completed"
                    or (number is not None and number != last_completed)):
                self._block(f"{label} completion could not be verified.")
                return
            self._step_token = self._pending_command = None
            on_complete()

        # A completion can run inside queue reconciliation, even while a fault
        # is being latched. Finish that turn before considering the next step.
        early = False

        def completed():
            nonlocal early
            if token is not self._step_token or not isValid(self):
                return
            if self._phase == "requesting":
                early = True
            else:
                last = getattr(self._machine_model(), "last_completed_command_num", None)
                QTimer.singleShot(0, self, lambda: deliver(last))

        try:
            command = method(*args, **kwargs, manual=True, handler=completed)
        except Exception as exc:
            self._block(f"{label} failed. {exc}")
            return
        if token is not self._step_token or not self._check_context():
            return
        if not command:
            self._block(f"{label} refused.")
            return
        self._pending_command = command
        self._phase = "waiting"
        self.status_label.setText(f"{label} queued locally. Waiting for completion.")
        if early:
            completed()

    def _enter_pull_back_mode(self):
        if self._phase not in ("opening", "active") or not self._check_context():
            return
        # This also runs on the next event turn after opening. Never take
        # restoration settings from work that was still in progress.
        if not self.controller.printer_head_recovery_entry_ready():
            if self._phase == "opening":
                self._block("Printer not idle. Pull Back was not started.")
            else:
                self.status_label.setText("Wait for outstanding commands before switching to Pull Back.")
            return
        if self._phase == "opening":
            target = self._read_float_setting(
                ("get_target_refuel_pressure", "get_current_refuel_pressure"), default=0.0,
            )
            self._saved_refuel_pressure = max(0.0, target)
            self._saved_refuel_pulse_width = self._read_int_setting(("get_refuel_pulse_width",))
            if self._saved_refuel_pulse_width is not None and self._saved_refuel_pulse_width >= 100:
                self._set_spinbox_value(self.pulse_width_spin, self._saved_refuel_pulse_width)
        self._apply_mode_ui(self.MODE_PULL_BACK, enabled=False, set_pressure_default=True)
        self._request_step(
            "Pull Back", getattr(self.controller, "enter_refuel_vacuum_mode", None),
            self._mode_completed, target_psi=float(self.pressure_spin.value()),
            prep_position_steps=self.DEFAULT_PREP_POSITION_STEPS, move_hz=self.DEFAULT_PREP_MOVE_HZ,
        )

    def _mode_completed(self):
        self._phase = "active"
        self._last_committed_pressure = float(self.pressure_spin.value())
        self._last_committed_pulse_width = int(self.pulse_width_spin.value())
        self._set_controls_enabled(True)
        self.restore_close_button.setEnabled(True)
        self.status_label.setText(f"{self.mode_label.text()} active.")

    def _switch_to_refill_mode(self):
        if not self._active() or self._mode == self.MODE_REFILL:
            return
        width = getattr(self.controller, "set_refuel_pulse_width", None)
        if not callable(width):
            self._block("Refill pulse width unavailable.")
            return
        self._apply_mode_ui(
            self.MODE_REFILL, enabled=False, set_pressure_default=True, set_pulse_default=True,
        )

        def set_width():
            self._request_step("Refill pulse width", width, self._mode_completed,
                               self.DEFAULT_REFILL_PULSE_WIDTH_US)

        self._request_step(
            f"Refill pressure ({self.DEFAULT_REFILL_PRESSURE_PSI:.2f} psi)",
            getattr(self.controller, "exit_refuel_vacuum_mode", None),
            set_width, self.DEFAULT_REFILL_PRESSURE_PSI,
        )

    def _switch_to_pull_back_mode(self):
        if self._active() and self._mode == self.MODE_REFILL:
            self._enter_pull_back_mode()

    def _active(self):
        return self._phase == "active" and self._check_context()

    def _manual_command(self, label, method, *args):
        if not self._active():
            return False
        try:
            command = callable(method) and method(*args, manual=True)
        except Exception as exc:
            self._block(f"{label} failed. {exc}")
            return False
        if not self._active():
            return False
        if not command:
            self._block(f"{label} refused.")
            return False
        self.status_label.setText(f"Queued {label}.")
        return True

    def _commit_pressure_spin(self):
        if not self._active():
            return False
        self.pressure_spin.interpretText()
        value = float(self.pressure_spin.value())
        if self._last_committed_pressure is not None and abs(value - self._last_committed_pressure) < 0.0005:
            return True
        if self._mode == self.MODE_PULL_BACK:
            setter = getattr(self.controller, "set_refuel_vacuum_pressure", None)
        else:
            setter = getattr(self.controller, "set_absolute_refuel_pressure", None)
        if not self._manual_command(f"{self.mode_label.text()} pressure {value:.2f} psi", setter, value):
            return False
        self._last_committed_pressure = value
        self._clear_spinbox_focus()
        return True

    def _commit_pulse_width_spin(self):
        if not self._active():
            return False
        self.pulse_width_spin.interpretText()
        value = int(self.pulse_width_spin.value())
        if value == self._last_committed_pulse_width:
            return True
        setter = getattr(self.controller, "set_refuel_pulse_width", None)
        if not self._manual_command(f"{self.mode_label.text()} pulse width {value} us", setter, value):
            return False
        self._last_committed_pulse_width = value
        self._clear_spinbox_focus()
        return True

    def _pulse_refuel(self):
        self.pulse_count_spin.interpretText()
        self._pulse_refuel_count(int(self.pulse_count_spin.value()))

    def _pulse_refuel_count(self, count):
        if self._commit_pressure_spin() and self._commit_pulse_width_spin():
            self._manual_command(f"{int(count)} refuel pulses in {self.mode_label.text()}",
                                 getattr(self.controller, "refuel_only", None), int(count))

    def _move_to_loading(self):
        self._manual_command("move to loading", getattr(self.controller, "move_to_location", None), "loading")

    def _move_to_camera(self):
        if self._mode == self.MODE_REFILL:
            self._manual_command("move to camera", getattr(self.controller, "move_to_location", None), "camera")

    def _request_close(self, result):
        if self._phase in ("opening", "blocked"):
            super().reject()
            return
        if not self._active():
            return
        exit_mode = getattr(self.controller, "exit_refuel_vacuum_mode", None)
        if not callable(exit_mode):
            self._block("Restore unavailable.")
            return

        def finish():
            self.status_label.setText("Restore commands completed.")
            self.done(result)

        def restore_target():
            self._request_step(
                f"Saved refuel pressure ({self._saved_refuel_pressure:.2f} psi)",
                exit_mode, finish, self._saved_refuel_pressure,
            )

        if self._saved_refuel_pulse_width is None:
            restore_target()
        else:
            self._request_step("Saved pulse width", getattr(self.controller, "set_refuel_pulse_width", None),
                               restore_target, self._saved_refuel_pulse_width)

    def _pause_from_escape(self):
        # Invalidate callbacks before pause can enter a nested operator dialog.
        self._interrupted()
        main_window = getattr(self.parent(), "main_window", None)
        pause = getattr(main_window, "pause_machine", None)
        if not callable(pause):
            pause = getattr(self.controller, "pause_commands", None)
        if not callable(pause) or pause() is False:
            self.status_label.setText("Pause could not be confirmed. Check machine state immediately.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._pause_from_escape()
            event.accept()
            return
        super().keyPressEvent(event)

    def accept(self):
        self._request_close(QtWidgets.QDialog.Accepted)

    def close_for_parent(self):
        """Owner teardown never expresses an operator's intent to restore pressure."""
        self._block("Imaging session closing.")
        super().reject()

    def reject(self):
        if self._phase in ("requesting", "waiting"):
            self._block("Close requested before the transition completed.")
        else:
            self._request_close(QtWidgets.QDialog.Rejected)

    def closeEvent(self, event):
        self.reject()
        # Keep errors visible and wait for deliberate restoration to finish.
        event.setAccepted(not self.isVisible())

    def hideEvent(self, event):
        self._phase = "closed"
        self._step_token = self._pending_command = None
        for signal, slot in self._connections:
            signal.disconnect(slot)
        self._connections.clear()
        super().hideEvent(event)
