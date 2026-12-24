"""Qt controls for paired trials and manual refuel checks."""

from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut

from ApplicationComposition import SIMULATION_RUNTIME_CONTEXT


class ManualRefuelCheckDialog(QtWidgets.QDialog):
    DEFAULT_TRIAL_DROPLETS = 5
    SOURCE = "manual_refuel_check_dialog"
    OUTCOME_BLOCKED_MESSAGE = "Run a paired trial before recording a result."
    BUTTON_STYLE_COLORS = {
        "increase_strong": ("dark_blue", "#063f99", "#ffffff"),
        "increase_soft": ("light_blue", "#275fb8", "#ffffff"),
        "decrease_soft": ("red", "#a92222", "#ffffff"),
        "decrease_strong": ("dark_red", "#8a0303", "#ffffff"),
        "stable": ("green", "#1c591e", "#ffffff"),
        "done": ("dark_blue", "#063f99", "#ffffff"),
        "neutral": ("dark_gray", "#4d4d4d", "#ffffff"),
    }

    def __init__(
        self,
        parent,
        model,
        controller,
        *,
        simulation_outcome_callback=None,
        expected_calibration_fingerprint=None,
    ):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self.simulation_outcome_callback = (
            simulation_outcome_callback
            if callable(simulation_outcome_callback)
            else None
        )
        self.expected_calibration_fingerprint = (
            None
            if expected_calibration_fingerprint is None
            else str(expected_calibration_fingerprint)
        )
        if self.simulation_outcome_callback is not None:
            runtime_context = getattr(parent, "runtime_context", None)
            if runtime_context is not SIMULATION_RUNTIME_CONTEXT:
                raise RuntimeError(
                    "Simulated manual-refuel recording requires canonical simulation runtime."
                )
        self.color_dict = dict(getattr(parent, "color_dict", {}) or {})
        self.trial_count = 0
        self.last_trial_droplet_count = None
        self._shortcut_handles = []

        self.setWindowTitle("Manual Refuel Check")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._build_ui()
        self._setup_shortcuts()
        self._update_outcome_buttons_enabled()

    def _resolve_button_color(self, role):
        color_key, fallback, text = self.BUTTON_STYLE_COLORS.get(
            role,
            self.BUTTON_STYLE_COLORS["neutral"],
        )
        return str(self.color_dict.get(color_key) or fallback), str(text)

    @staticmethod
    def _shift_color(hex_color, amount):
        color = QColor(str(hex_color))
        if not color.isValid():
            color = QColor("#4d4d4d")
        amount = max(-1.0, min(1.0, float(amount)))
        channels = []
        for channel in (color.red(), color.green(), color.blue()):
            if amount >= 0:
                shifted = channel + (255 - channel) * amount
            else:
                shifted = channel * (1 + amount)
            channels.append(int(max(0, min(255, round(shifted)))))
        return QColor(*channels).name()

    def _button_style(self, role):
        fill, text = self._resolve_button_color(role)
        top = self._shift_color(fill, 0.28)
        hover_fill = self._shift_color(fill, 0.10)
        hover_top = self._shift_color(fill, 0.36)
        pressed_fill = self._shift_color(fill, -0.18)
        pressed_top = self._shift_color(fill, -0.06)
        return (
            "QPushButton {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {top}, stop:1 {fill});"
            f"color: {text};"
            "border: 1px solid #4d4d4d;"
            "border-radius: 4px;"
            "padding: 6px 8px;"
            "font-weight: 600;"
            "}"
            "QPushButton:hover {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {hover_top}, stop:1 {hover_fill});"
            "}"
            "QPushButton:pressed {"
            f"background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {pressed_top}, stop:1 {pressed_fill});"
            "padding-top: 7px;"
            "padding-bottom: 5px;"
            "}"
            "QPushButton:disabled {"
            "background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #777777, stop:1 #555555);"
            "color: #aaaaaa;"
            "border: 1px solid #444444;"
            "}"
        )

    def _apply_button_style(self, button, role):
        button.setProperty("manual_refuel_style_role", role)
        button.setStyleSheet(self._button_style(role))

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.synthetic_refuel_banner = None
        if self.simulation_outcome_callback is not None:
            self.synthetic_refuel_banner = QtWidgets.QLabel(
                "SIMULATED MANUAL REFUEL — NO PHYSICAL FLUID OBSERVATION"
            )
            self.synthetic_refuel_banner.setObjectName("syntheticManualRefuelBanner")
            self.synthetic_refuel_banner.setWordWrap(True)
            self.synthetic_refuel_banner.setStyleSheet(
                "font-weight: bold; color: #1f2937; background: #f59e0b; padding: 8px;"
            )
            layout.addWidget(self.synthetic_refuel_banner)

        self.status_label = QtWidgets.QLabel(
            "Step 1: move to loading and center the visible channel level."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        center_group = QtWidgets.QGroupBox("1. Center level")
        center_layout = QtWidgets.QVBoxLayout(center_group)
        center_help = QtWidgets.QLabel(
            "Use Move to Loading, Refuel Only, and Print Only until the fluid level is near the middle of the channel."
        )
        center_help.setWordWrap(True)
        center_layout.addWidget(center_help)
        move_row = QtWidgets.QHBoxLayout()
        self.move_loading_button = QtWidgets.QPushButton("Move to Loading")
        self.move_loading_button.clicked.connect(self.move_to_loading)
        move_row.addWidget(self.move_loading_button)
        move_row.addStretch(1)
        center_layout.addLayout(move_row)
        control_panel_layout = QtWidgets.QHBoxLayout()
        control_panel_layout.setSpacing(12)

        pulse_grid = QtWidgets.QGridLayout()
        self.pulse_grid = pulse_grid
        pulse_grid.setHorizontalSpacing(8)
        pulse_grid.setVerticalSpacing(6)
        self.increase_level_label = QtWidgets.QLabel("Increase level")
        self.increase_level_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.decrease_level_label = QtWidgets.QLabel("Decrease level")
        self.decrease_level_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.refuel_20_button = QtWidgets.QPushButton("Refuel only 20 pulses (z)")
        self.refuel_5_button = QtWidgets.QPushButton("Refuel only 5 pulses (x)")
        self.print_only_5_button = QtWidgets.QPushButton("Print only 5 pulses (c)")
        self.print_only_20_button = QtWidgets.QPushButton("Print only 20 pulses (v)")
        self._apply_button_style(self.refuel_20_button, "increase_strong")
        self._apply_button_style(self.refuel_5_button, "increase_soft")
        self._apply_button_style(self.print_only_5_button, "decrease_soft")
        self._apply_button_style(self.print_only_20_button, "decrease_strong")
        self.refuel_5_button.clicked.connect(lambda: self.refuel_only(5))
        self.refuel_20_button.clicked.connect(lambda: self.refuel_only(20))
        self.print_only_5_button.clicked.connect(lambda: self.print_only(5))
        self.print_only_20_button.clicked.connect(lambda: self.print_only(20))
        pulse_grid.addWidget(self.increase_level_label, 0, 0)
        pulse_grid.addWidget(self.refuel_20_button, 0, 1)
        pulse_grid.addWidget(self.refuel_5_button, 1, 1)
        pulse_grid.addWidget(self.print_only_5_button, 2, 1)
        pulse_grid.addWidget(self.decrease_level_label, 3, 0)
        pulse_grid.addWidget(self.print_only_20_button, 3, 1)
        pulse_grid.setColumnStretch(1, 1)
        control_panel_layout.addLayout(pulse_grid, 3)

        self.center_level_divider = QtWidgets.QFrame()
        self.center_level_divider.setFrameShape(QtWidgets.QFrame.VLine)
        self.center_level_divider.setFrameShadow(QtWidgets.QFrame.Plain)
        self.center_level_divider.setStyleSheet("color: #94a3b8;")
        control_panel_layout.addWidget(self.center_level_divider)

        pressure_layout = QtWidgets.QVBoxLayout()
        self.pressure_layout = pressure_layout
        pressure_layout.setSpacing(6)
        pressure_buttons = [
            ("+1.0 psi (4)", 1.0, "increase_strong"),
            ("+0.1 psi (3)", 0.1, "increase_soft"),
            ("-0.1 psi (2)", -0.1, "decrease_soft"),
            ("-1.0 psi (1)", -1.0, "decrease_strong"),
        ]
        self.refuel_pressure_buttons = []
        for label, delta, role in pressure_buttons:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _checked=False, value=delta: self.adjust_refuel_pressure(value))
            self._apply_button_style(button, role)
            self.refuel_pressure_buttons.append(button)
            pressure_layout.addWidget(button)
        control_panel_layout.addLayout(pressure_layout, 2)
        center_layout.addLayout(control_panel_layout)
        layout.addWidget(center_group)

        trial_group = QtWidgets.QGroupBox("2. Run paired trial")
        trial_outer_layout = QtWidgets.QVBoxLayout(trial_group)
        trial_help = QtWidgets.QLabel(
            "Run paired print/refuel droplets and watch whether the channel level stays stable, rises, or falls."
        )
        trial_help.setWordWrap(True)
        trial_outer_layout.addWidget(trial_help)
        trial_layout = QtWidgets.QHBoxLayout()
        trial_layout.addWidget(QtWidgets.QLabel("Droplets:"))
        self.trial_droplets_spin = QtWidgets.QSpinBox()
        self.trial_droplets_spin.setRange(1, 1000)
        self.trial_droplets_spin.setValue(self.DEFAULT_TRIAL_DROPLETS)
        self.trial_droplets_spin.setKeyboardTracking(False)
        trial_layout.addWidget(self.trial_droplets_spin)
        self.run_trial_button = QtWidgets.QPushButton("Run Trial")
        self.run_trial_button.clicked.connect(lambda _checked=False: self.run_paired_trial())
        trial_layout.addWidget(self.run_trial_button)
        trial_outer_layout.addLayout(trial_layout)
        layout.addWidget(trial_group)

        outcome_group = QtWidgets.QGroupBox("3. Record result")
        outcome_outer_layout = QtWidgets.QVBoxLayout(outcome_group)
        self.outcome_help_label = QtWidgets.QLabel(self.OUTCOME_BLOCKED_MESSAGE)
        self.outcome_help_label.setWordWrap(True)
        outcome_outer_layout.addWidget(self.outcome_help_label)
        outcome_button_layout = QtWidgets.QVBoxLayout()
        self.outcome_button_layout = outcome_button_layout
        outcome_button_layout.setSpacing(6)
        self.stable_button = QtWidgets.QPushButton("Stable")
        self.level_rose_button = QtWidgets.QPushButton("Level moved up")
        self.level_fell_button = QtWidgets.QPushButton("Level moved down")
        self.unclear_button = QtWidgets.QPushButton("Unclear")
        self._apply_button_style(self.stable_button, "stable")
        self._apply_button_style(self.level_rose_button, "increase_soft")
        self._apply_button_style(self.level_fell_button, "decrease_soft")
        self._apply_button_style(self.unclear_button, "neutral")
        self.outcome_buttons = [
            self.stable_button,
            self.level_rose_button,
            self.level_fell_button,
            self.unclear_button,
        ]
        self.stable_button.clicked.connect(lambda: self.record_outcome("passed", "stable"))
        self.level_rose_button.clicked.connect(lambda: self.record_outcome("failed", "level_rose"))
        self.level_fell_button.clicked.connect(lambda: self.record_outcome("failed", "level_fell"))
        self.unclear_button.clicked.connect(lambda: self.record_outcome("unclear", "unclear"))
        for button in self.outcome_buttons:
            outcome_button_layout.addWidget(button)
        outcome_outer_layout.addLayout(outcome_button_layout)
        layout.addWidget(outcome_group)

        self.shortcut_help_label = QtWidgets.QLabel(
            "Shortcuts: Refuel only 20 pulses (z), Refuel only 5 pulses (x), "
            "Print only 5 pulses (c), Print only 20 pulses (v), "
            "+1.0 psi (4), +0.1 psi (3), -0.1 psi (2), -1.0 psi (1), "
            "w/e/r/t paired trial 1/5/10/20, Esc pause."
        )
        self.shortcut_help_label.setWordWrap(True)
        layout.addWidget(self.shortcut_help_label)

        close_row = QtWidgets.QHBoxLayout()
        close_row.addStretch(1)
        self.close_button = QtWidgets.QPushButton("Close")
        self.close_button.clicked.connect(self.accept)
        self._apply_button_style(self.close_button, "neutral")
        close_row.addWidget(self.close_button)
        layout.addLayout(close_row)

    def _setup_shortcuts(self):
        shortcut_bindings = [
            ("1", lambda: self.adjust_refuel_pressure(-1.0)),
            ("2", lambda: self.adjust_refuel_pressure(-0.1)),
            ("3", lambda: self.adjust_refuel_pressure(0.1)),
            ("4", lambda: self.adjust_refuel_pressure(1.0)),
            ("z", lambda: self.refuel_only(20)),
            ("x", lambda: self.refuel_only(5)),
            ("c", lambda: self.print_only(5)),
            ("v", lambda: self.print_only(20)),
            ("w", lambda: self.run_paired_trial(1)),
            ("e", lambda: self.run_paired_trial(5)),
            ("r", lambda: self.run_paired_trial(10)),
            ("t", lambda: self.run_paired_trial(20)),
        ]
        for key_sequence, callback in shortcut_bindings:
            shortcut = QShortcut(QKeySequence(key_sequence), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda cb=callback: self._run_manual_shortcut(cb))
            self._shortcut_handles.append(shortcut)

        self.shortcut_pause = QShortcut(QKeySequence("Esc"), self)
        self.shortcut_pause.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_pause.activated.connect(self._pause_from_escape)
        self._shortcut_handles.append(self.shortcut_pause)

    def _manual_shortcuts_enabled(self):
        if self.trial_droplets_spin.hasFocus():
            return False
        focus_widget = QtWidgets.QApplication.focusWidget()
        if focus_widget is None:
            return True
        return not (
            focus_widget is self.trial_droplets_spin
            or self.trial_droplets_spin.isAncestorOf(focus_widget)
        )

    def _run_manual_shortcut(self, callback):
        if not self._manual_shortcuts_enabled():
            return False
        callback()
        return True

    def _update_outcome_buttons_enabled(self):
        enabled = self.trial_count > 0
        message = (
            "A paired trial has been queued. Wait for it to finish, then record how the channel level changed."
            if enabled
            else self.OUTCOME_BLOCKED_MESSAGE
        )
        self.outcome_help_label.setText(message)
        tooltip = "" if enabled else self.OUTCOME_BLOCKED_MESSAGE
        for button in self.outcome_buttons:
            button.setEnabled(enabled)
            button.setToolTip(tooltip)

    def _queue_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        if not callable(checker):
            self.status_label.setText("Command queue status is unavailable.")
            return False
        try:
            idle = bool(checker())
        except Exception:
            idle = False
        if not idle:
            self.status_label.setText("Commands are still running. Wait for the queue to finish.")
        return idle

    def _queue_action(self, method_name, *args, success_message):
        if not self._queue_idle():
            return False
        method = getattr(self.controller, method_name, None)
        if not callable(method):
            self.status_label.setText(f"{method_name} is unavailable.")
            return False
        result = method(*args, manual=True)
        if result is False:
            self.status_label.setText(f"Failed to queue {success_message.lower()}.")
            return False
        self.status_label.setText(success_message)
        return True

    def move_to_loading(self):
        return self._queue_action("move_to_location", "loading", success_message="Queued move to loading.")

    def refuel_only(self, count):
        return self._queue_action(
            "refuel_only",
            int(count),
            success_message=f"Queued {int(count)} refuel-only pulses.",
        )

    def print_only(self, count):
        return self._queue_action(
            "print_only",
            int(count),
            success_message=f"Queued {int(count)} print-only pulses.",
        )

    def adjust_refuel_pressure(self, delta):
        return self._queue_action(
            "set_relative_refuel_pressure",
            float(delta),
            success_message=f"Queued refuel pressure change {float(delta):+.1f} psi.",
        )

    def run_paired_trial(self, count=None):
        if count is None:
            count = int(self.trial_droplets_spin.value())
        else:
            count = int(count)
            self.trial_droplets_spin.setValue(count)
        if self._queue_action(
            "print_droplets",
            count,
            success_message=f"Queued paired trial with {count} droplets. Watch the level, then record the result.",
        ):
            self.trial_count += 1
            self.last_trial_droplet_count = count
            self._update_outcome_buttons_enabled()
            return True
        return False

    def record_outcome(self, status, judgment):
        if self.trial_count <= 0:
            self.status_label.setText(self.OUTCOME_BLOCKED_MESSAGE)
            self.outcome_help_label.setText(self.OUTCOME_BLOCKED_MESSAGE)
            return False
        if not self._queue_idle():
            return False
        recorder = self.simulation_outcome_callback
        if recorder is None:
            recorder = getattr(self.controller, "record_manual_refuel_check_outcome", None)
        if not callable(recorder):
            self.status_label.setText("Manual refuel check recording is unavailable.")
            return False
        if self.simulation_outcome_callback is not None:
            result = recorder(
                status,
                expected_calibration_fingerprint=(
                    self.expected_calibration_fingerprint
                ),
                operator_judgment=judgment,
                trial_droplet_count=self.last_trial_droplet_count,
                trial_count=self.trial_count,
            )
        else:
            result = recorder(
                status,
                self.SOURCE,
                operator_judgment=judgment,
                trial_droplet_count=self.last_trial_droplet_count,
                trial_count=self.trial_count,
            )
        if isinstance(result, dict) and result.get("ok") is False:
            self.status_label.setText(str(result.get("message") or "Failed to record manual refuel check."))
            return False
        if status == "passed":
            self.status_label.setText(
                "Manual refuel check passed. Close this window and start the print array again."
            )
            self.close_button.setText("Done")
            self._apply_button_style(self.close_button, "done")
            self.close_button.setDefault(True)
            self.close_button.setFocus()
        elif judgment == "level_rose":
            self.status_label.setText(
                "Recorded level moved up. Decrease refuel pressure, re-center the level if needed, and retest."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        elif judgment == "level_fell":
            self.status_label.setText(
                "Recorded level moved down. Increase refuel pressure, re-center the level if needed, and retest."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        else:
            self.status_label.setText(
                "Recorded unclear manual refuel check. Re-center the level and run another paired trial."
            )
            self.close_button.setText("Close")
            self._apply_button_style(self.close_button, "neutral")
            self.close_button.setDefault(False)
        return True

    def _pause_from_escape(self):
        parent = self.parent()
        pause = getattr(parent, "pause_machine", None)
        if callable(pause):
            pause()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
            return
        main_window = getattr(parent, "main_window", None)
        pause = getattr(main_window, "pause_machine", None)
        if callable(pause):
            pause()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
            return
        pause_commands = getattr(self.controller, "pause_commands", None)
        if callable(pause_commands):
            pause_commands()
            self.status_label.setText("Pause requested. Manual refuel check remains open.")
        else:
            self.status_label.setText("Pause shortcut is unavailable in manual refuel check.")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._pause_from_escape()
            event.accept()
            return
        super().keyPressEvent(event)
