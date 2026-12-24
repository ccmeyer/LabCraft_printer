"""Qt controls for weighing samples during stream capture."""

from PySide6 import QtCore, QtWidgets


class ExperimentalBalanceConnectionGroup(QtWidgets.QGroupBox):
    """Explicit connection controls for the opt-in HPB balance service."""

    _BUSY_STATES = {"connecting", "streaming", "disconnecting"}
    _PORT_LABEL_MAX_CHARS = 56

    @classmethod
    def _compact_port_display_label(cls, label):
        text = str(label or "")
        if len(text) <= cls._PORT_LABEL_MAX_CHARS:
            return text
        separator = " ... "
        remaining = cls._PORT_LABEL_MAX_CHARS - len(separator)
        leading = remaining // 2
        trailing = remaining - leading
        return f"{text[:leading]}{separator}{text[-trailing:]}"

    def __init__(self, controller, *, preselected_port="", parent=None):
        super().__init__("Experimental Balance", parent)
        self.controller = controller
        self._preselected_port = str(preselected_port or "").strip()
        self._state = "disconnected"
        self._stream_capture_status = "idle"

        layout = QtWidgets.QGridLayout(self)
        layout.setColumnStretch(1, 1)
        self.port_combo = QtWidgets.QComboBox()
        self.port_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.port_combo.setMinimumContentsLength(18)
        self.port_combo.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.refresh_button = QtWidgets.QPushButton("Refresh")
        self.connection_button = QtWidgets.QPushButton("Connect")
        self.connection_state_label = QtWidgets.QLabel("Disconnected")
        self.connection_state_label.setWordWrap(True)
        self.last_reading_label = QtWidgets.QLabel("Last reading: —")
        self.stream_opt_in_checkbox = QtWidgets.QCheckBox(
            "Use connected balance for stream capture"
        )
        self.measurement_status_label = QtWidgets.QLabel(
            "Starting-mass measurement: inactive"
        )
        self.measurement_status_label.setWordWrap(True)
        self.measurement_progress_label = QtWidgets.QLabel("")
        self.measurement_progress_label.setWordWrap(True)
        self.candidate_mass_label = QtWidgets.QLabel("Candidate starting mass: —")
        self.use_previous_mass_button = QtWidgets.QPushButton(
            "Use Previous Ending Mass"
        )
        self.measure_new_mass_button = QtWidgets.QPushButton(
            "Measure New Starting Mass"
        )
        self.start_reading_button = QtWidgets.QPushButton(
            "Sample Placed - Read Starting Mass"
        )
        self.cancel_reading_button = QtWidgets.QPushButton("Cancel Reading")
        self.retry_reading_button = QtWidgets.QPushButton("Read Again")
        self.manual_starting_mass_button = QtWidgets.QPushButton(
            "Use Manual Starting Mass"
        )
        self.confirm_starting_mass_button = QtWidgets.QPushButton(
            "Same Tube Reinstalled - Confirm Starting Mass & Return to Camera"
        )
        self.confirm_starting_return_button = QtWidgets.QPushButton(
            "Same Tube Reinstalled - Return to Camera"
        )

        layout.addWidget(QtWidgets.QLabel("Balance port:"), 0, 0)
        layout.addWidget(self.port_combo, 0, 1)
        layout.addWidget(self.refresh_button, 0, 2)
        layout.addWidget(self.connection_button, 1, 0, 1, 3)
        layout.addWidget(self.connection_state_label, 2, 0, 1, 3)
        layout.addWidget(self.last_reading_label, 3, 0, 1, 3)
        layout.addWidget(self.stream_opt_in_checkbox, 4, 0, 1, 3)
        layout.addWidget(self.measurement_status_label, 5, 0, 1, 3)
        layout.addWidget(self.measurement_progress_label, 6, 0, 1, 3)
        layout.addWidget(self.candidate_mass_label, 7, 0, 1, 3)
        layout.addWidget(self.use_previous_mass_button, 8, 0, 1, 3)
        layout.addWidget(self.measure_new_mass_button, 9, 0, 1, 3)
        layout.addWidget(self.start_reading_button, 10, 0, 1, 3)
        layout.addWidget(self.cancel_reading_button, 11, 0, 1, 3)
        layout.addWidget(self.retry_reading_button, 12, 0, 1, 3)
        layout.addWidget(self.manual_starting_mass_button, 13, 0, 1, 3)
        layout.addWidget(self.confirm_starting_mass_button, 14, 0, 1, 3)
        layout.addWidget(self.confirm_starting_return_button, 15, 0, 1, 3)

        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connection_button.clicked.connect(self._toggle_connection)
        self.port_combo.currentIndexChanged.connect(self._update_controls)
        self.port_combo.currentIndexChanged.connect(
            self._update_selected_port_tooltip
        )
        self.stream_opt_in_checkbox.toggled.connect(self._toggle_stream_opt_in)
        self.use_previous_mass_button.clicked.connect(
            getattr(controller, "use_previous_stream_gravimetric_starting_mass", lambda: None)
        )
        self.measure_new_mass_button.clicked.connect(
            getattr(controller, "measure_new_stream_gravimetric_starting_mass", lambda: None)
        )
        self.start_reading_button.clicked.connect(
            getattr(controller, "start_stream_gravimetric_starting_mass", lambda: None)
        )
        self.cancel_reading_button.clicked.connect(
            controller.cancel_stream_gravimetric_starting_mass
        )
        self.retry_reading_button.clicked.connect(
            controller.retry_stream_gravimetric_starting_mass
        )
        self.manual_starting_mass_button.clicked.connect(
            controller.use_manual_stream_gravimetric_starting_mass
        )
        self.confirm_starting_mass_button.clicked.connect(
            controller.confirm_stream_gravimetric_starting_mass
        )
        self.confirm_starting_return_button.clicked.connect(
            getattr(controller, "confirm_stream_gravimetric_starting_return_ready", lambda: None)
        )
        controller.experimental_balance_connection_changed.connect(
            self._on_connection_changed
        )
        controller.experimental_balance_reading_received.connect(
            self._on_reading_received
        )
        controller.experimental_balance_stream_opt_in_changed.connect(
            self._on_stream_opt_in_changed
        )

        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(
            bool(controller.experimental_balance_stream_opt_in)
        )
        self.stream_opt_in_checkbox.blockSignals(False)

        self.refresh_ports()
        cached_reading = controller.get_experimental_balance_last_reading()
        if cached_reading is not None:
            self._on_reading_received(cached_reading)
        cached_snapshot = controller.get_experimental_balance_connection_snapshot()
        if cached_snapshot is not None:
            self._on_connection_changed(cached_snapshot)
        else:
            self._update_controls()
        self.update_stream_capture_state({"status": "idle"})

    @staticmethod
    def _state_name(snapshot) -> str:
        state = getattr(snapshot, "state", "disconnected")
        return str(getattr(state, "value", state)).casefold()

    def refresh_ports(self):
        if self._state in self._BUSY_STATES:
            return
        previous = str(self.port_combo.currentData() or "")
        descriptors = self.controller.list_experimental_balance_ports()
        self.port_combo.clear()
        for descriptor in descriptors:
            display_label = str(descriptor.display_label)
            self.port_combo.addItem(
                self._compact_port_display_label(display_label),
                descriptor.device_path,
            )
            self.port_combo.setItemData(
                self.port_combo.count() - 1,
                display_label,
                QtCore.Qt.ItemDataRole.ToolTipRole,
            )
        preferred = self._preselected_port or previous
        if preferred:
            index = self.port_combo.findData(preferred)
            if index >= 0:
                self.port_combo.setCurrentIndex(index)
        self._update_selected_port_tooltip()
        self._update_controls()

    def _update_selected_port_tooltip(self, *_args):
        full_label = self.port_combo.itemData(
            self.port_combo.currentIndex(),
            QtCore.Qt.ItemDataRole.ToolTipRole,
        )
        self.port_combo.setToolTip(str(full_label or ""))

    def _toggle_connection(self):
        if self._state in {"streaming", "error"}:
            self.controller.disconnect_experimental_balance()
            return
        if self._state == "disconnected":
            selected = str(self.port_combo.currentData() or "").strip()
            if selected:
                self.controller.connect_experimental_balance(selected)

    def _on_connection_changed(self, snapshot):
        self._state = self._state_name(snapshot)
        detail = str(getattr(snapshot, "detail", "") or "").strip()
        labels = {
            "disconnected": "Disconnected",
            "connecting": "Connecting…",
            "streaming": "Streaming",
            "disconnecting": "Disconnecting…",
            "error": "Error",
            "closed": "Closed",
        }
        text = labels.get(self._state, self._state.title())
        self.connection_state_label.setText(
            f"{text}: {detail}" if detail else text
        )
        self._update_controls()

    def _on_reading_received(self, reading):
        mass = getattr(reading, "mass_mg", getattr(reading, "display_value", "?"))
        stability = "stable" if bool(getattr(reading, "device_stable", False)) else "unstable"
        self.last_reading_label.setText(
            f"Last reading: {mass} mg ({stability})"
        )

    def _toggle_stream_opt_in(self, checked):
        if self.controller.set_experimental_balance_stream_opt_in(bool(checked)):
            return
        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(
            bool(self.controller.experimental_balance_stream_opt_in)
        )
        self.stream_opt_in_checkbox.blockSignals(False)

    def _on_stream_opt_in_changed(self, enabled):
        self.stream_opt_in_checkbox.blockSignals(True)
        self.stream_opt_in_checkbox.setChecked(bool(enabled))
        self.stream_opt_in_checkbox.blockSignals(False)
        self._update_controls()

    def update_stream_capture_state(self, state):
        state = dict(state or {})
        self._stream_capture_status = str(state.get("status") or "idle")
        request_status = str(state.get("balance_request_status") or "inactive")
        message = str(state.get("balance_status_message") or "").strip()
        self.measurement_status_label.setText(
            message
            or f"Starting-mass measurement: {request_status.replace('_', ' ')}"
        )
        progress = dict(state.get("balance_progress") or {})
        if progress:
            elapsed_s = float(int(progress.get("elapsed_ms") or 0)) / 1000.0
            samples = int(progress.get("retained_sample_count") or 0)
            mass = progress.get("latest_mass_mg", "?")
            stability = (
                "stable" if progress.get("latest_device_stable") else "unstable"
            )
            self.measurement_progress_label.setText(
                f"{elapsed_s:.1f} s | {samples} retained samples | "
                f"{mass} mg ({stability})"
            )
        else:
            self.measurement_progress_label.setText("")
        capture = dict(state.get("starting_mass_capture") or {})
        candidate_mass = capture.get("stable_mass_mg")
        self.candidate_mass_label.setText(
            "Candidate starting mass: —"
            if candidate_mass in (None, "")
            else f"Candidate starting mass: {candidate_mass} mg"
        )

        waiting = (
            self._stream_capture_status == "awaiting_starting_balance_mass"
            and request_status in {"requesting", "waiting", "cancelling"}
        )
        retryable = (
            self._stream_capture_status
            in {
                "awaiting_starting_balance_mass",
                "awaiting_starting_balance_confirmation",
            }
            and request_status
            in {"stable_candidate", "timeout", "cancelled", "error", "rejected"}
        )
        pending = self._stream_capture_status in {
            "awaiting_starting_balance_mass",
            "awaiting_starting_balance_confirmation",
        }
        confirming = (
            self._stream_capture_status == "awaiting_starting_balance_confirmation"
            and request_status == "stable_candidate"
        )
        choosing = self._stream_capture_status == "awaiting_starting_baseline_choice"
        ready = self._stream_capture_status == "awaiting_starting_balance_ready"
        return_ready = self._stream_capture_status == "awaiting_starting_camera_return_ready"
        baseline_mass = state.get("reusable_baseline_mass_mg")
        if choosing and baseline_mass not in (None, ""):
            self.candidate_mass_label.setText(
                f"Previous verified ending mass: {baseline_mass} mg"
            )
        self.use_previous_mass_button.setVisible(choosing)
        self.use_previous_mass_button.setEnabled(choosing and self._state == "streaming")
        self.measure_new_mass_button.setVisible(choosing)
        self.measure_new_mass_button.setEnabled(choosing)
        self.start_reading_button.setVisible(ready)
        self.start_reading_button.setEnabled(ready and self._state == "streaming")
        self.cancel_reading_button.setVisible(waiting)
        self.cancel_reading_button.setEnabled(
            waiting and request_status != "cancelling"
        )
        self.retry_reading_button.setVisible(retryable)
        self.retry_reading_button.setEnabled(
            retryable and self._state == "streaming"
        )
        self.manual_starting_mass_button.setVisible(pending or ready)
        self.manual_starting_mass_button.setEnabled(pending or ready)
        self.confirm_starting_mass_button.setVisible(confirming)
        self.confirm_starting_mass_button.setEnabled(confirming)
        self.confirm_starting_return_button.setVisible(return_ready)
        self.confirm_starting_return_button.setEnabled(return_ready)
        self.candidate_mass_label.setVisible(confirming or choosing)
        self.measurement_status_label.setVisible(
            pending or ready or choosing or return_ready
        )
        self.measurement_progress_label.setVisible(pending and bool(progress))
        self._update_controls()

    def _update_controls(self, *_args):
        busy = self._state in self._BUSY_STATES
        self.port_combo.setEnabled(not busy and self._state == "disconnected")
        self.refresh_button.setEnabled(not busy and self._state == "disconnected")
        if self._state in {"streaming", "error"}:
            self.connection_button.setText("Disconnect")
            self.connection_button.setEnabled(True)
        elif self._state == "disconnected":
            self.connection_button.setText("Connect")
            self.connection_button.setEnabled(self.port_combo.currentData() is not None)
        elif self._state == "connecting":
            self.connection_button.setText("Connecting…")
            self.connection_button.setEnabled(False)
        elif self._state == "disconnecting":
            self.connection_button.setText("Disconnecting…")
            self.connection_button.setEnabled(False)
        else:
            self.connection_button.setText("Connect")
            self.connection_button.setEnabled(False)
        opt_in_checked = self.stream_opt_in_checkbox.isChecked()
        self.stream_opt_in_checkbox.setEnabled(
            self._stream_capture_status == "idle"
            and (self._state == "streaming" or opt_in_checked)
        )
        if not self.retry_reading_button.isHidden():
            self.retry_reading_button.setEnabled(self._state == "streaming")
