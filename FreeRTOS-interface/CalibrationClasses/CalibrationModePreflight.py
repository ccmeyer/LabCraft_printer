"""Present calibration settings choices for the imaging dialog."""

from PySide6 import QtWidgets


class CalibrationModePreflightDialog(QtWidgets.QDialog):
    ACTION_CANCEL = "cancel"
    ACTION_APPLY_PROFILE = "apply_profile"
    ACTION_REVIEW_SETTINGS = "review_settings"
    ACTION_SET_PULSE_WIDTH = "set_pulse_width"
    ACTION_CONTINUE_ANYWAY = "continue_anyway"
    ACTION_SWITCH_TAB = "switch_tab"

    def __init__(self, parent=None, *, preflight=None):
        super().__init__(parent)
        self.preflight = dict(preflight or {})
        self.action = self.ACTION_CANCEL
        self._selected_profile = None
        self._profile_summary_label = None
        self._profile_combo = None

        self.setWindowTitle("Calibration Settings Check")
        self.setModal(True)
        self.resize(560, 260)
        self._init_ui()

    @staticmethod
    def _normalize_mode(mode):
        value = str(mode or "").strip().lower()
        return value if value in ("droplet", "stream") else "droplet"

    @classmethod
    def _mode_label(cls, mode):
        return "Stream" if cls._normalize_mode(mode) == "stream" else "Droplet"

    @staticmethod
    def _format_pulse_width(value):
        try:
            return f"{int(value)} us"
        except Exception:
            return "-"

    @classmethod
    def _profile_summary(cls, profile):
        profile = dict(profile or {})
        try:
            print_pressure = float(profile["print_pressure"])
            refuel_pressure = float(profile["refuel_pressure"])
            print_pw = int(profile["print_pulse_width"])
            refuel_pw = int(profile["refuel_pulse_width"])
        except Exception:
            return "Selected profile settings could not be read."
        return (
            f"Print: {print_pressure:.2f} psi, {print_pw} us | "
            f"Refuel: {refuel_pressure:.2f} psi, {refuel_pw} us"
        )

    def _init_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        requested_mode = self.preflight.get("requested_mode")
        head_mode = self.preflight.get("head_mode")
        current_pw = self.preflight.get("current_print_pulse_width_us")
        expected_pw = self.preflight.get("expected_print_pulse_width_us")
        minimum_pw = self.preflight.get("minimum_print_pulse_width_us")
        maximum_pw = self.preflight.get("maximum_print_pulse_width_us")
        code = str(self.preflight.get("code") or "")
        profiles = list(self.preflight.get("matching_profiles") or [])

        message = str(self.preflight.get("message") or "Calibration settings should be reviewed before continuing.")
        message_label = QtWidgets.QLabel(message)
        message_label.setWordWrap(True)
        message_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(message_label)

        expected_description = self._format_pulse_width(expected_pw)
        if minimum_pw is not None and maximum_pw is not None:
            expected_description = (
                f"{self._format_pulse_width(minimum_pw)} to "
                f"{self._format_pulse_width(maximum_pw)}"
            )
        details = QtWidgets.QLabel(
            f"Requested: {self._mode_label(requested_mode)} calibration\n"
            f"Loaded head: {self._mode_label(head_mode) if head_mode else '-'}\n"
            f"Current print pulse width: {self._format_pulse_width(current_pw)}\n"
            f"Expected print pulse width: {expected_description}"
        )
        details.setWordWrap(True)
        layout.addWidget(details)

        profile_selection_codes = {
            "head_mode_mismatch",
            "pulse_width_mismatch",
            "synthetic_pulse_width_out_of_range",
        }
        if code in profile_selection_codes and profiles:
            self._profile_combo = QtWidgets.QComboBox()
            for profile in profiles:
                profile_data = dict(profile)
                self._profile_combo.addItem(
                    str(profile_data.get("name") or profile_data.get("id") or "Print Profile"),
                    profile_data,
                )
            self._profile_combo.currentIndexChanged.connect(self._refresh_profile_summary)
            layout.addWidget(QtWidgets.QLabel("Compatible print profile:"))
            layout.addWidget(self._profile_combo)
            self._profile_summary_label = QtWidgets.QLabel("")
            self._profile_summary_label.setWordWrap(True)
            layout.addWidget(self._profile_summary_label)
            self._refresh_profile_summary()

        button_row = QtWidgets.QHBoxLayout()
        button_row.addStretch(1)

        def add_button(text, action, *, default=False):
            button = QtWidgets.QPushButton(text)
            if default:
                button.setDefault(True)
            button.clicked.connect(lambda _checked=False, selected_action=action: self._finish(selected_action))
            button_row.addWidget(button)
            return button

        if code == "head_mode_mismatch" and profiles:
            requested_label = self._mode_label(requested_mode)
            add_button(
                f"Apply Selected {requested_label} Profile and Calibrate in {requested_label} Mode",
                self.ACTION_APPLY_PROFILE,
                default=True,
            )
            add_button(f"Switch to {self._mode_label(head_mode)} Tab", self.ACTION_SWITCH_TAB)
            add_button("Continue with Current Settings", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "head_mode_mismatch":
            add_button(f"Switch to {self._mode_label(head_mode)} Tab", self.ACTION_SWITCH_TAB, default=True)
            add_button("Continue with Current Settings", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "pulse_width_mismatch" and profiles:
            add_button("Apply Selected Profile and Continue", self.ACTION_APPLY_PROFILE, default=True)
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS)
            add_button("Continue Anyway", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "synthetic_pulse_width_out_of_range" and profiles:
            add_button("Apply Selected Profile and Continue", self.ACTION_APPLY_PROFILE, default=True)
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "synthetic_pulse_width_out_of_range":
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS, default=True)
            add_button("Set Pulse Width Only and Continue", self.ACTION_SET_PULSE_WIDTH)
            add_button("Cancel", self.ACTION_CANCEL)
        elif code == "pulse_width_mismatch":
            add_button("Review Settings", self.ACTION_REVIEW_SETTINGS, default=True)
            add_button("Set Pulse Width Only and Continue", self.ACTION_SET_PULSE_WIDTH)
            add_button("Continue Anyway", self.ACTION_CONTINUE_ANYWAY)
            add_button("Cancel", self.ACTION_CANCEL)
        else:
            add_button("Cancel", self.ACTION_CANCEL, default=True)

        layout.addLayout(button_row)

    def _refresh_profile_summary(self):
        if self._profile_combo is None or self._profile_summary_label is None:
            return
        profile = self._profile_combo.currentData()
        self._selected_profile = dict(profile) if isinstance(profile, dict) else None
        self._profile_summary_label.setText(self._profile_summary(self._selected_profile))

    def _finish(self, action):
        self.action = str(action or self.ACTION_CANCEL)
        if self.action == self.ACTION_CANCEL:
            self.reject()
        else:
            self.accept()

    def selected_action(self):
        return str(self.action or self.ACTION_CANCEL)

    def selected_profile(self):
        if self._profile_combo is not None:
            profile = self._profile_combo.currentData()
            return dict(profile) if isinstance(profile, dict) else None
        return dict(self._selected_profile) if isinstance(self._selected_profile, dict) else None
