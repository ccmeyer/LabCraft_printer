"""Qt controls for weighing samples during stream capture."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication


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


class StreamCaptureMassEntryDialog(QtWidgets.QDialog):
    def __init__(self, parent, *, controller, model):
        super().__init__(parent)
        self.controller = controller
        self.model = model
        self._shortcut_handles = []
        self._app_event_filter_installed = False

        self.setWindowTitle("Stream Capture Mass Entry")
        self.setModal(True)
        self.resize(460, 320)
        self.setFocusPolicy(Qt.StrongFocus)

        layout = QtWidgets.QVBoxLayout(self)

        self.status_label = QtWidgets.QLabel(
            "Measure the waste tube mass, inspect the printer head state, and complete the session."
        )
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.summary_label = QtWidgets.QLabel("Session: -")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.shortcut_hint_label = QtWidgets.QLabel(
            "Available shortcuts: 1/2/3/4, z/x/c/v/t, =, -"
        )
        self.shortcut_hint_label.setWordWrap(True)
        layout.addWidget(self.shortcut_hint_label)

        form = QtWidgets.QFormLayout()
        self.ending_mass_spin = QtWidgets.QDoubleSpinBox()
        self.ending_mass_spin.setDecimals(4)
        self.ending_mass_spin.setRange(-100000.0, 100000.0)
        self.ending_mass_spin.setSingleStep(0.01)
        self.ending_mass_spin.setValue(0.0)
        self.ending_mass_spin.setKeyboardTracking(False)
        form.addRow("Ending Mass (mg):", self.ending_mass_spin)
        layout.addLayout(form)

        self.balance_status_label = QtWidgets.QLabel("")
        self.balance_status_label.setWordWrap(True)
        layout.addWidget(self.balance_status_label)

        self.balance_progress_label = QtWidgets.QLabel("")
        self.balance_progress_label.setWordWrap(True)
        layout.addWidget(self.balance_progress_label)

        self.balance_preview_label = QtWidgets.QLabel("")
        self.balance_preview_label.setWordWrap(True)
        layout.addWidget(self.balance_preview_label)

        self.balance_warning_label = QtWidgets.QLabel("")
        self.balance_warning_label.setWordWrap(True)
        self.balance_warning_label.setStyleSheet(
            "color: #b45309; font-weight: 600;"
        )
        layout.addWidget(self.balance_warning_label)

        balance_button_row = QtWidgets.QHBoxLayout()
        self.read_ending_mass_button = QtWidgets.QPushButton(
            "Sample Placed - Read Ending Mass"
        )
        self.read_ending_mass_button.clicked.connect(
            self._request_ending_balance_mass
        )
        balance_button_row.addWidget(self.read_ending_mass_button)

        self.cancel_ending_mass_button = QtWidgets.QPushButton("Cancel Reading")
        self.cancel_ending_mass_button.clicked.connect(
            self._cancel_ending_balance_mass
        )
        balance_button_row.addWidget(self.cancel_ending_mass_button)

        self.retry_ending_mass_button = QtWidgets.QPushButton("Read Again")
        self.retry_ending_mass_button.clicked.connect(
            self._retry_ending_balance_mass
        )
        balance_button_row.addWidget(self.retry_ending_mass_button)
        layout.addLayout(balance_button_row)

        self.manual_ending_mass_button = QtWidgets.QPushButton(
            "Enter Ending Mass Manually"
        )
        self.manual_ending_mass_button.clicked.connect(
            self._use_manual_ending_mass
        )
        layout.addWidget(self.manual_ending_mass_button)

        button_row = QtWidgets.QHBoxLayout()
        self.discard_button = QtWidgets.QPushButton("Discard Run")
        self.discard_button.setMinimumHeight(32)
        self.discard_button.clicked.connect(self._discard)
        button_row.addWidget(self.discard_button)

        self.complete_button = QtWidgets.QPushButton("Save Row And Return To Camera")
        self.complete_button.setMinimumHeight(32)
        self.complete_button.clicked.connect(self._complete)
        button_row.addWidget(self.complete_button)
        layout.addLayout(button_row)

        self._install_shortcuts()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._app_event_filter_installed = True

    def _install_shortcuts(self):
        for key_sequence, callback in (
            ("1", lambda: self.controller.set_relative_refuel_pressure(-1, manual=True)),
            ("2", lambda: self.controller.set_relative_refuel_pressure(-0.1, manual=True)),
            ("3", lambda: self.controller.set_relative_refuel_pressure(0.1, manual=True)),
            ("4", lambda: self.controller.set_relative_refuel_pressure(1, manual=True)),
            ("z", lambda: self.controller.refuel_only(20)),
            ("x", lambda: self.controller.refuel_only(5)),
            ("c", lambda: self.controller.print_only(5)),
            ("v", lambda: self.controller.print_only(20)),
            ("t", lambda: self.controller.print_droplets(20)),
            ("=", lambda: self._adjust_refuel_pulse_width(500)),
            ("-", lambda: self._adjust_refuel_pulse_width(-500)),
        ):
            shortcut = QShortcut(QKeySequence(key_sequence), self, activated=callback)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            self._shortcut_handles.append(shortcut)

    def _adjust_refuel_pulse_width(self, delta: int):
        getter = getattr(getattr(self.model, "machine_model", None), "get_refuel_pulse_width", None)
        try:
            current = int(getter()) if callable(getter) else int(getattr(self.model.machine_model, "refuel_pulse_width", 0))
        except Exception:
            current = 0
        target = max(0, int(current) + int(delta))
        self.controller.set_refuel_pulse_width(target, manual=True)

    def update_state(self, state: dict, *, rep_value: int, notes: str):
        status = str(state.get("status") or "idle")
        request_status = str(
            state.get("balance_request_status") or "inactive"
        )
        status_message = str(state.get("status_message") or "")
        dataset_run_id = str(state.get("dataset_run_id") or state.get("timecourse_run_id") or "-")
        capture_mode = str(state.get("capture_mode") or "timecourse")
        capture_process = str(state.get("dataset_process_name") or state.get("capture_process_name") or "-")
        printed_count = state.get("printed_capture_count")
        background_count = state.get("background_capture_count")
        flow_rate = state.get("flow_rate_nl_per_us")
        tail_start = state.get("tail_start_delay_from_emergence_us")
        predicted_duration = state.get("predicted_stream_duration_us")
        predicted_volume = state.get("predicted_volume_nl")
        segmented_tail_start = state.get("segmented_tail_start_delay_from_emergence_us")
        segmented_predicted_duration = state.get("segmented_predicted_stream_duration_us")
        segmented_predicted_volume = state.get("segmented_predicted_volume_nl")
        segmented_volume_delta = state.get("segmented_predicted_volume_delta_from_runtime_nl")
        self.status_label.setText(status_message or "Enter ending mass and inspect the printer head.")
        summary_text = (
            f"Session: {state.get('session_id') or '-'}\n"
            f"Capture Run: {dataset_run_id}\n"
            f"Mode: {capture_mode} | Process: {capture_process}\n"
            f"Num printed: {printed_count if printed_count is not None else '-'} | "
            f"Background captures: {background_count if background_count is not None else '-'}\n"
            f"Rep: {int(rep_value)} | Notes: {notes or '-'}"
        )
        if capture_mode == "online_stream":
            summary_text += (
                "\n"
                f"Flow rate: {flow_rate if flow_rate is not None else '-'} nL/us | "
                f"Tail start: {tail_start if tail_start is not None else '-'} us | "
                f"Duration: {predicted_duration if predicted_duration is not None else '-'} us | "
                f"Volume: {predicted_volume if predicted_volume is not None else '-'} nL"
            )
            if any(
                value is not None
                for value in (
                    segmented_tail_start,
                    segmented_predicted_duration,
                    segmented_predicted_volume,
                )
            ):
                summary_text += (
                    "\n"
                    f"Segmented tail: {segmented_tail_start if segmented_tail_start is not None else '-'} us | "
                    f"Segmented duration: {segmented_predicted_duration if segmented_predicted_duration is not None else '-'} us | "
                    f"Segmented volume: {segmented_predicted_volume if segmented_predicted_volume is not None else '-'} nL"
                )
                if segmented_volume_delta is not None:
                    summary_text += f" | Delta: {segmented_volume_delta} nL"
        self.summary_label.setText(summary_text)
        capture = dict(state.get("ending_mass_capture") or {})
        candidate_mass = capture.get("stable_mass_mg")
        ending_mass = state.get("ending_mass_mg")
        if (
            status == "awaiting_ending_balance_confirmation"
            and candidate_mass not in (None, "")
        ):
            ending_mass = candidate_mass
        if ending_mass is not None and not self._mass_editor_has_focus():
            self.ending_mass_spin.setValue(float(ending_mass))

        balance_states = {
            "awaiting_ending_balance_ready",
            "awaiting_ending_balance_mass",
            "awaiting_ending_balance_confirmation",
        }
        balance_mode = status in balance_states
        active = (
            status == "awaiting_ending_balance_mass"
            and request_status in {"requesting", "waiting", "cancelling"}
        )
        retryable = (
            status
            in {
                "awaiting_ending_balance_mass",
                "awaiting_ending_balance_confirmation",
            }
            and request_status
            in {"stable_candidate", "timeout", "cancelled", "error", "rejected"}
        )
        confirming = (
            status == "awaiting_ending_balance_confirmation"
            and request_status == "stable_candidate"
        )

        balance_message = str(state.get("balance_status_message") or "")
        self.balance_status_label.setText(balance_message)
        progress = dict(state.get("balance_progress") or {})
        if progress:
            elapsed_s = float(int(progress.get("elapsed_ms") or 0)) / 1000.0
            samples = int(progress.get("retained_sample_count") or 0)
            latest_mass = progress.get("latest_mass_mg", "?")
            stability = (
                "stable" if progress.get("latest_device_stable") else "unstable"
            )
            self.balance_progress_label.setText(
                f"{elapsed_s:.1f} s | {samples} retained samples | "
                f"{latest_mass} mg ({stability})"
            )
        else:
            self.balance_progress_label.setText("")

        self.balance_preview_label.setText("")
        self.balance_warning_label.setText("")
        if confirming and candidate_mass not in (None, ""):
            starting_mass = float(state.get("starting_mass_mg") or 0.0)
            candidate_value = float(candidate_mass)
            mass_change = candidate_value - starting_mass
            printed_value = state.get("printed_capture_count")
            try:
                printed_count = int(printed_value)
            except (TypeError, ValueError):
                printed_count = 0
            mass_per_print = (
                mass_change / printed_count if printed_count > 0 else None
            )
            evidence = dict(capture.get("evidence") or {})
            duration_s = float(int(evidence.get("window_duration_ns") or 0)) / 1e9
            preview = (
                f"Starting: {starting_mass:.4f} mg | Ending: {candidate_value:.4f} mg\n"
                f"Mass change: {mass_change:.4f} mg | "
                f"Printed: {printed_count if printed_count > 0 else '-'} | "
                f"Mass/print: "
                f"{f'{mass_per_print:.4f} mg' if mass_per_print is not None else '-'}\n"
                f"Evidence: {int(evidence.get('sample_count') or 0)} samples, "
                f"{duration_s:.2f} s, span {evidence.get('span_mg', '-')} mg, "
                f"SD {evidence.get('population_standard_deviation_mg', '-')} mg, "
                f"slope {evidence.get('fitted_slope_mg_per_second', '-')} mg/s"
            )
            self.balance_preview_label.setText(preview)
            if mass_change <= 0:
                self.balance_warning_label.setText(
                    "Warning: ending mass does not exceed starting mass. "
                    "Verify sample placement. Saving remains available for diagnostic data."
                )

        for widget in (
            self.balance_status_label,
            self.balance_progress_label,
            self.balance_preview_label,
            self.balance_warning_label,
            self.read_ending_mass_button,
            self.cancel_ending_mass_button,
            self.retry_ending_mass_button,
            self.manual_ending_mass_button,
        ):
            widget.setVisible(balance_mode)
        self.balance_progress_label.setVisible(balance_mode and bool(progress))
        self.balance_preview_label.setVisible(confirming)
        self.balance_warning_label.setVisible(
            confirming and bool(self.balance_warning_label.text())
        )
        self.read_ending_mass_button.setVisible(
            status == "awaiting_ending_balance_ready"
        )
        self.cancel_ending_mass_button.setVisible(active)
        self.cancel_ending_mass_button.setEnabled(
            active and request_status != "cancelling"
        )
        self.retry_ending_mass_button.setVisible(retryable)
        self.manual_ending_mass_button.setVisible(balance_mode)
        self.ending_mass_spin.setEnabled(not balance_mode)
        self.complete_button.setText(
            "Same Tube Reinstalled - Confirm Ending Mass & Save"
            if confirming
            else "Save Row And Return To Camera"
        )
        self.complete_button.setVisible((not balance_mode) or confirming)
        self.complete_button.setEnabled((not balance_mode) or confirming)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, lambda: self.complete_button.setFocus(Qt.OtherFocusReason))

    def closeEvent(self, event):
        self._remove_app_event_filter()
        super().closeEvent(event)

    def _remove_app_event_filter(self):
        if not self._app_event_filter_installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._app_event_filter_installed = False

    def _mass_editor_widgets(self):
        widgets = [self.ending_mass_spin]
        try:
            line_edit = self.ending_mass_spin.lineEdit()
        except Exception:
            line_edit = None
        if line_edit is not None:
            widgets.append(line_edit)
        return tuple(widget for widget in widgets if widget is not None)

    def _mass_editor_has_focus(self):
        focus_widget = QApplication.focusWidget()
        return any(focus_widget is widget for widget in self._mass_editor_widgets())

    def _widget_is_inside_mass_editor(self, obj):
        current = obj
        while current is not None:
            if any(current is widget for widget in self._mass_editor_widgets()):
                return True
            current = getattr(current, "parentWidget", lambda: None)()
        return False

    def _commit_and_clear_mass_editor_focus(self):
        try:
            self.ending_mass_spin.interpretText()
        except Exception:
            pass
        try:
            line_edit = self.ending_mass_spin.lineEdit()
        except Exception:
            line_edit = None
        if line_edit is not None:
            line_edit.clearFocus()
        self.ending_mass_spin.clearFocus()

    def eventFilter(self, obj, event):
        if (
            self.isVisible()
            and event is not None
            and event.type() == QtCore.QEvent.MouseButtonPress
            and self._mass_editor_has_focus()
            and not self._widget_is_inside_mass_editor(obj)
        ):
            self._commit_and_clear_mass_editor_focus()
        return super().eventFilter(obj, event)

    def _complete(self):
        parent = self.parent()
        if parent is None:
            return
        handler = getattr(parent, "_complete_stream_gravimetric_capture_from_popup", None)
        if callable(handler) and handler(float(self.ending_mass_spin.value())):
            self.accept()

    def _invoke_parent_handler(self, name):
        parent = self.parent()
        if parent is None:
            return False
        handler = getattr(parent, name, None)
        return bool(callable(handler) and handler())

    def _request_ending_balance_mass(self):
        self._invoke_parent_handler("_request_stream_gravimetric_ending_mass")

    def _retry_ending_balance_mass(self):
        self._invoke_parent_handler("_retry_stream_gravimetric_ending_mass")

    def _cancel_ending_balance_mass(self):
        self._invoke_parent_handler("_cancel_stream_gravimetric_ending_mass")

    def _use_manual_ending_mass(self):
        self._invoke_parent_handler("_use_manual_stream_gravimetric_ending_mass")

    def _discard(self):
        parent = self.parent()
        if parent is None:
            return
        handler = getattr(parent, "_discard_stream_gravimetric_capture_from_popup", None)
        if callable(handler) and handler():
            self.accept()
