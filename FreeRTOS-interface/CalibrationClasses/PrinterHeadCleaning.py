"""Qt workflow for cleaning a printer head and returning to its saved position."""

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, QTimer


class PrinterHeadCleaningDialog(QtWidgets.QDialog):
    """Modal, stateful handoff for cleaning the bottom of the printer head."""

    PHASE_CONFIRM = "confirm"
    PHASE_MOVING_TO_LOADING = "moving_to_loading"
    PHASE_AT_LOADING = "at_loading"
    PHASE_RETURNING = "returning"
    PHASE_RECOVERY_ERROR = "recovery_error"

    def __init__(self, parent, model, controller, return_checkpoint, read_camera_was_armed):
        super().__init__(parent)
        self.model = model
        self.controller = controller
        self.return_checkpoint_id = str(return_checkpoint["checkpoint_id"])
        self.saved_position = {
            axis: int(return_checkpoint["position"][axis])
            for axis in ("X", "Y", "Z")
        }
        self.read_camera_was_armed = bool(read_camera_was_armed)
        self.phase = self.PHASE_CONFIRM
        self._move_token = 0
        self._completion_observed_token = None
        self._pending_failure_reason = None
        self._allow_close = False
        self._cleanup_done = False

        self.setObjectName("printerHeadCleaningDialog")
        self.setWindowTitle("Clean Printer Head")
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._build_ui()

        self._monitor_timer = QTimer(self)
        self._monitor_timer.setInterval(100)
        self._monitor_timer.timeout.connect(self._monitor_state)
        self._monitor_timer.start()
        self.finished.connect(self._cleanup)
        self._render_phase()

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("printerHeadCleaningStatusLabel")
        self.status_label.setWordWrap(True)
        status_font = self.status_label.font()
        status_font.setBold(True)
        self.status_label.setFont(status_font)
        layout.addWidget(self.status_label)

        self.position_label = QtWidgets.QLabel(
            "Return position: "
            f"X {self.saved_position['X']}, "
            f"Y {self.saved_position['Y']}, "
            f"Z {self.saved_position['Z']}"
        )
        self.position_label.setObjectName("printerHeadCleaningPositionLabel")
        self.position_label.setWordWrap(True)
        layout.addWidget(self.position_label)

        self.detail_label = QtWidgets.QLabel()
        self.detail_label.setObjectName("printerHeadCleaningDetailLabel")
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        self.confirm_row = QtWidgets.QWidget()
        confirm_layout = QtWidgets.QHBoxLayout(self.confirm_row)
        confirm_layout.setContentsMargins(0, 0, 0, 0)
        confirm_layout.addStretch(1)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.setObjectName("printerHeadCleaningCancelButton")
        self.move_to_loading_button = QtWidgets.QPushButton("Move to Loading Position")
        self.move_to_loading_button.setObjectName("printerHeadCleaningMoveButton")
        self.move_to_loading_button.setDefault(True)
        confirm_layout.addWidget(self.cancel_button)
        confirm_layout.addWidget(self.move_to_loading_button)
        layout.addWidget(self.confirm_row)

        self.loading_row = QtWidgets.QWidget()
        loading_layout = QtWidgets.QHBoxLayout(self.loading_row)
        loading_layout.setContentsMargins(0, 0, 0, 0)
        self.exit_imager_button = QtWidgets.QPushButton("Exit Imager — Stay at Loading")
        self.exit_imager_button.setObjectName("printerHeadCleaningExitButton")
        self.return_button = QtWidgets.QPushButton("Return to Previous Imager Position")
        self.return_button.setObjectName("printerHeadCleaningReturnButton")
        self.return_button.setDefault(True)
        loading_layout.addWidget(self.exit_imager_button)
        loading_layout.addWidget(self.return_button)
        layout.addWidget(self.loading_row)

        self.cancel_button.clicked.connect(self.reject)
        self.move_to_loading_button.clicked.connect(self._move_to_loading)
        self.return_button.clicked.connect(self._request_return)
        self.exit_imager_button.clicked.connect(self._exit_imager)

    def _parent_dialog(self):
        return self.parent()

    def _commands_idle(self):
        parent = self._parent_dialog()
        checker = getattr(parent, "_head_cleaning_commands_idle", None)
        return bool(callable(checker) and checker())

    def _return_is_available(self):
        parent = self._parent_dialog()
        checker = getattr(parent, "_head_cleaning_motion_ready", None)
        if not callable(checker):
            return False, "Machine readiness cannot be verified."
        return checker(require_idle=True)

    def _render_phase(self):
        confirm = self.phase == self.PHASE_CONFIRM
        choices = self.phase in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}
        self.confirm_row.setVisible(confirm)
        self.loading_row.setVisible(choices)

        if confirm:
            self.status_label.setText("Move the printer head to the loading position for cleaning?")
            self.detail_label.setText(
                "Imaging will pause during the move. The saved XYZ position shown above will be used "
                "when you return."
            )
        elif self.phase == self.PHASE_MOVING_TO_LOADING:
            self.status_label.setText("Moving to the loading position…")
            self.detail_label.setText(
                "Keep clear of the machine. Cleaning options will appear only after motion completes."
            )
        elif self.phase == self.PHASE_AT_LOADING:
            self.exit_imager_button.setText("Exit Imager — Stay at Loading")
            self.status_label.setText("Printer head is at the loading position.")
            self.detail_label.setText(
                "Clean the bottom of the printer head as needed. When finished, clear all hands and "
                "tools before returning to the saved imager position."
            )
        elif self.phase == self.PHASE_RETURNING:
            self.status_label.setText("Returning to the saved imager position…")
            self.detail_label.setText("Keep clear of the machine until motion completes.")
        else:
            self.exit_imager_button.setText("Exit Imager — Stay at Current Position")
            self.status_label.setText("Printer-head cleaning motion needs operator attention.")
            self.detail_label.setText(str(self._pending_failure_reason or "Motion did not complete."))

        self._refresh_action_availability()

    def _refresh_action_availability(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        ready, reason = self._return_is_available()
        self.return_button.setEnabled(bool(ready))
        self.return_button.setToolTip("" if ready else str(reason))
        self.exit_imager_button.setEnabled(True)

    def _disarm_imaging(self):
        if not self.read_camera_was_armed:
            return True
        parent = self._parent_dialog()
        setter = getattr(parent, "_set_stream_capture_read_camera_enabled", None)
        if not callable(setter):
            self._enter_recovery_error("Droplet imaging could not be paused safely.")
            return False
        try:
            setter(False)
        except Exception as exc:
            self._enter_recovery_error(f"Droplet imaging could not be paused safely: {exc}")
            return False
        return True

    def _begin_move(self, phase, name, *, completion, dispatcher=None):
        self.phase = phase
        self._pending_failure_reason = None
        self._move_token += 1
        token = self._move_token
        self._completion_observed_token = None
        self._render_phase()
        try:
            callback = lambda: completion(token)
            if dispatcher is None:
                mover = getattr(self.controller, "move_to_location", None)
                if not callable(mover):
                    self._enter_recovery_error(
                        "The move-to-location command is unavailable."
                    )
                    return False
                result = mover(name, manual=True, on_complete=callback)
            else:
                result = dispatcher(callback)
        except Exception as exc:
            self._pending_failure_reason = f"Could not queue the move: {exc}"
            if self._commands_idle():
                self._enter_recovery_error(self._pending_failure_reason)
            return False
        if result is False:
            self._pending_failure_reason = (
                "The complete motion route could not be queued. The printer may have moved partway."
            )
            if self._commands_idle():
                self._enter_recovery_error(self._pending_failure_reason)
            return False
        return True

    def _move_to_loading(self):
        if self.phase != self.PHASE_CONFIRM:
            return
        self.phase = self.PHASE_MOVING_TO_LOADING
        self._render_phase()
        if not self._disarm_imaging() or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._begin_move(
            self.PHASE_MOVING_TO_LOADING,
            "loading",
            completion=self._on_loading_complete,
        )

    def _on_loading_complete(self, token):
        if token != self._move_token or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._completion_observed_token = token
        QTimer.singleShot(0, lambda token=token: self._finish_loading_move(token))

    def _finish_loading_move(self, token):
        if token != self._move_token or self.phase != self.PHASE_MOVING_TO_LOADING:
            return
        self._completion_observed_token = None
        self.phase = self.PHASE_AT_LOADING
        self._pending_failure_reason = None
        self._render_phase()

    def _confirm_clear_to_return(self):
        message_box = QtWidgets.QMessageBox(self)
        message_box.setIcon(QtWidgets.QMessageBox.Warning)
        message_box.setWindowTitle("Clear the printer before returning")
        message_box.setText(
            "Remove all hands, wipes, and tools from the printer, then return to the saved imager position."
        )
        return_button = message_box.addButton(
            "Return to Previous Position", QtWidgets.QMessageBox.AcceptRole
        )
        cancel_button = message_box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        message_box.setDefaultButton(cancel_button)
        message_box.exec()
        return message_box.clickedButton() is return_button

    def _request_return(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        ready, reason = self._return_is_available()
        if not ready:
            self.return_button.setToolTip(str(reason))
            return
        if not self._confirm_clear_to_return():
            return
        returner = getattr(
            self.controller,
            "return_to_printer_head_cleaning_checkpoint",
            None,
        )
        if not callable(returner):
            self._enter_recovery_error(
                "The Controller-owned cleaning return command is unavailable."
            )
            return
        self._begin_move(
            self.PHASE_RETURNING,
            "camera",
            completion=self._on_return_complete,
            dispatcher=lambda callback: returner(
                self.return_checkpoint_id,
                on_complete=callback,
            ),
        )

    def _on_return_complete(self, token):
        if token != self._move_token or self.phase != self.PHASE_RETURNING:
            return
        self._completion_observed_token = token
        QTimer.singleShot(0, lambda token=token: self._finish_return_move(token))

    def _finish_return_move(self, token):
        if token != self._move_token or self.phase != self.PHASE_RETURNING:
            return
        self._completion_observed_token = None
        parent = self._parent_dialog()
        restorer = getattr(parent, "_finish_head_cleaning_return", None)
        if callable(restorer):
            restorer(self.read_camera_was_armed)
        self._allow_close = True
        self.accept()

    def _enter_recovery_error(self, reason):
        if self.phase == self.PHASE_CONFIRM:
            return
        self._completion_observed_token = None
        self.phase = self.PHASE_RECOVERY_ERROR
        self._pending_failure_reason = (
            f"{str(reason or 'Motion did not complete.')} "
            "Do not assume the printer is at the loading or saved imager position. Keep clear until motion stops."
        )
        self._render_phase()

    def handle_controller_error(self, title, message):
        if self.phase in {
            self.PHASE_MOVING_TO_LOADING,
            self.PHASE_AT_LOADING,
            self.PHASE_RETURNING,
        }:
            detail = ": ".join(part for part in (str(title or ""), str(message or "")) if part)
            self._enter_recovery_error(detail or "The controller reported a motion error.")

    def handle_transport_fault(self, report=None):
        if self.phase == self.PHASE_CONFIRM:
            return
        summary = "Command transport became untrusted during the cleaning workflow."
        if isinstance(report, dict) and report.get("summary"):
            summary = str(report["summary"])
        self._enter_recovery_error(summary)

    def _monitor_state(self):
        if self.phase in {self.PHASE_MOVING_TO_LOADING, self.PHASE_RETURNING}:
            if self._commands_idle():
                # The motion callback defers its UI transition out of the queue
                # handler. Do not mistake that short handoff window for a lost callback.
                if self._completion_observed_token == self._move_token:
                    return
                reason = self._pending_failure_reason or (
                    "The command queue became idle without confirming the requested destination."
                )
                self._enter_recovery_error(reason)
            return
        if self.phase == self.PHASE_AT_LOADING:
            parent = self._parent_dialog()
            checker = getattr(parent, "_head_cleaning_motion_ready", None)
            if callable(checker):
                ready, reason = checker(require_idle=False)
                if not ready:
                    self._enter_recovery_error(reason)
                    return
        self._refresh_action_availability()

    def _exit_imager(self):
        if self.phase not in {self.PHASE_AT_LOADING, self.PHASE_RECOVERY_ERROR}:
            return
        parent = self._parent_dialog()
        closer = getattr(parent, "_exit_imager_from_head_cleaning", None)
        if not callable(closer):
            self._enter_recovery_error("The droplet imager could not be closed.")
            return
        self.hide()
        if not closer(self):
            self.show()
            self.raise_()
            self.activateWindow()
            self._render_phase()

    def close_for_parent(self):
        self._allow_close = True
        self._cleanup()
        self.done(QtWidgets.QDialog.Rejected)

    def _cleanup(self, *_args):
        if self._cleanup_done:
            return
        self._cleanup_done = True
        # Invalidate both late motion callbacks and UI updates already queued in Qt.
        self._move_token += 1
        self._completion_observed_token = None
        self._monitor_timer.stop()
        releaser = getattr(
            self.controller,
            "release_printer_head_cleaning_checkpoint",
            None,
        )
        if callable(releaser):
            try:
                releaser(self.return_checkpoint_id)
            except Exception:
                pass

    def reject(self):
        if self.phase != self.PHASE_CONFIRM and not self._allow_close:
            return
        self._allow_close = True
        super().reject()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.phase == self.PHASE_CONFIRM:
                self.reject()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.phase != self.PHASE_CONFIRM and not self._allow_close:
            event.ignore()
            return
        self._allow_close = True
        self._cleanup()
        super().closeEvent(event)
