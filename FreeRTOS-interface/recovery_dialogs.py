from PySide6 import QtCore, QtWidgets
from PySide6.QtWidgets import QMessageBox


class XyMotionRecoveryDialog(QtWidgets.QDialog):
    """Non-modal, state-driven recovery guide for a terminal gantry failure."""

    def __init__(self, main_window, controller):
        super().__init__(main_window)
        self.main_window = main_window
        self.controller = controller
        self._state = "idle"
        self._previous_state = None
        self._report = {}

        self.setWindowTitle("Gantry Motion Stopped")
        self.setModal(False)
        self.setWindowModality(QtCore.Qt.NonModal)
        self.setMinimumWidth(560)

        layout = QtWidgets.QVBoxLayout(self)
        self.summary_label = QtWidgets.QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(self.summary_label)

        self.detail_label = QtWidgets.QLabel()
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.detail_label)

        self.instruction_label = QtWidgets.QLabel()
        self.instruction_label.setWordWrap(True)
        layout.addWidget(self.instruction_label)

        self.feedback_label = QtWidgets.QLabel()
        self.feedback_label.setWordWrap(True)
        self.feedback_label.setStyleSheet("color: #8B0000; font-weight: 600;")
        self.feedback_label.hide()
        layout.addWidget(self.feedback_label)

        button_row = QtWidgets.QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QtWidgets.QPushButton("Close (Recovery Remains Required)")
        self.close_button.clicked.connect(self.hide)
        button_row.addWidget(self.close_button)
        self.primary_button = QtWidgets.QPushButton()
        self.primary_button.clicked.connect(self._run_primary_action)
        button_row.addWidget(self.primary_button)
        layout.addLayout(button_row)

    def update_report(self, report):
        self._report = dict(report or {})
        summary = self._report.get("summary") or (
            "Gantry motion stopped before reaching its commanded endpoint."
        )
        self.summary_label.setText(str(summary))

        failed_seq32 = self._report.get("failed_command_number")
        failed_command_type = self._report.get("failed_command_type")
        failed_axis = self._report.get("failed_axis")
        if failed_seq32 is None:
            command_detail = (
                "A retained gantry motion-failure latch was detected after reconnecting."
            )
        else:
            type_text = str(failed_command_type or "gantry motion")
            axis_text = f" ({failed_axis} axis)" if failed_axis else ""
            command_detail = (
                f"Failed command: {type_text}{axis_text}, sequence {failed_seq32}."
            )
        log_path = self._report.get("black_box_log_path")
        log_error = self._report.get("black_box_log_error")
        if log_path:
            log_detail = f"Black-box log: {log_path}"
        elif log_error:
            log_detail = f"Black-box log save failed: {log_error}"
        else:
            log_detail = "Black-box log: not available"
        self.detail_label.setText(
            f"{command_detail}\n\nThe MCU did not reset, and canceled commands will not resume.\n\n{log_detail}"
        )

    def set_recovery_state(self, state):
        state = str(state or "idle")
        previous_state = self._state
        self._previous_state = previous_state
        self._state = state
        self.feedback_label.hide()

        if state == "clear_required":
            self.instruction_label.setText(
                "Keep clear of the gantry. Inspect the X/Y/Z travel and limit switches, release any "
                "unexpectedly asserted switch, then confirm the inspection below."
            )
            self.primary_button.setText("I Checked the Machine — Clear Queue")
            self.primary_button.setEnabled(True)
            if previous_state == "clear_pending":
                self._show_feedback(
                    "Clear Queue was not confirmed by a settled, unpaused MCU. Check the connection "
                    "and machine, then try again."
                )
        elif state == "clear_pending":
            self.instruction_label.setText(
                "The Clear request was sent. Waiting for the MCU to confirm an empty, settled, "
                "unpaused command queue."
            )
            self.primary_button.setText("Clearing Queue…")
            self.primary_button.setEnabled(False)
        elif state == "home_required":
            self.instruction_label.setText(
                "Clear Queue was confirmed. Make sure the motion envelope is clear, then run the "
                "required full-machine Home."
            )
            self.primary_button.setText("Home Machine")
            self.primary_button.setEnabled(True)
        elif state == "home_in_progress":
            self.instruction_label.setText(
                "Full-machine homing is in progress. Keep clear of the motion envelope."
            )
            self.primary_button.setText("Homing…")
            self.primary_button.setEnabled(False)
        else:
            self.primary_button.setEnabled(False)
            self.hide()

    def _show_feedback(self, message):
        self.feedback_label.setText(str(message or "Recovery action could not be started."))
        self.feedback_label.show()

    def _run_primary_action(self):
        if self._state == "clear_required":
            self.primary_button.setEnabled(False)
            self.primary_button.setText("Sending Clear Request…")
            request_clear = getattr(self.controller, "clear_xy_motion_recovery", None)
            if not callable(request_clear) or request_clear() is False:
                self.primary_button.setText("I Checked the Machine — Clear Queue")
                self.primary_button.setEnabled(True)
                self._show_feedback(
                    "The Clear request could not be sent. Verify the MCU connection and try again."
                )
        elif self._state == "home_required":
            self.primary_button.setEnabled(False)
            self.primary_button.setText("Starting Home…")
            request_home = getattr(self.controller, "home_machine", None)
            if not callable(request_home) or request_home() is False:
                self.primary_button.setText("Home Machine")
                self.primary_button.setEnabled(True)
                self._show_feedback(
                    "The full Home could not be queued. Verify the connection and recovery state, "
                    "then try again."
                )


class PauseActionDialog(QMessageBox):
    RESUME = "resume"
    KEEP_PAUSED = "keep_paused"
    REQUEST_CLEAR = "request_clear"
    REQUEST_SAFE_STOP = "request_safe_stop"

    def __init__(self, parent=None, *, array_active=False, array_action_state=None):
        super().__init__(parent)
        self.array_action_state = dict(array_action_state or {})
        self.array_active = bool(
            self.array_action_state.get("array_active", array_active)
        )
        self.setIcon(QMessageBox.Warning)
        self.resume_button = None
        self.safe_stop_button = None

        if self.array_active:
            self.setWindowTitle("Print Array Paused Immediately")
            safe_stop_action = self.array_action_state.get("safe_stop_action") or "finish"
            if safe_stop_action == "retry":
                safe_stop_text = "Retry Safe Stop"
                safe_stop_explanation = (
                    "The watermark state is uncertain. Retry Safe Stop reconciles the same frozen "
                    "well boundary; full-array resume is unavailable because a latent watermark may exist."
                )
            elif safe_stop_action == "finalize":
                safe_stop_text = "Resume Safe-Stop Finalization"
                safe_stop_explanation = (
                    "Well work and lookahead clearing are complete. Resume Safe-Stop Finalization "
                    "continues only the existing park and finalization sequence."
                )
            elif safe_stop_action == "continue":
                safe_stop_text = "Continue Safe Stop"
                safe_stop_explanation = (
                    "Continue Safe Stop reconciles the frozen well boundary and resumes only as "
                    "needed to finish that safe-stop sequence."
                )
            else:
                safe_stop_text = "Finish Current Well and Stop"
                safe_stop_explanation = (
                    "Finish Current Well and Stop arms the current well boundary while paused, "
                    "briefly resumes only through that boundary, clears lookahead, parks, and leaves "
                    "the experiment resumable."
                )
            can_resume_entire_array = bool(
                self.array_action_state.get("can_resume_entire_array", True)
            )
            resume_explanation = (
                " Resume Entire Array continues the existing full queue."
                if can_resume_entire_array
                else ""
            )
            self.setText(
                "The command queue is paused immediately, and the current well may be incomplete.\n\n"
                f"{safe_stop_explanation}{resume_explanation} Keep Paused makes no further command "
                "change. Clearing the queue permanently aborts this experiment and it cannot be resumed."
            )
            self.safe_stop_button = self.addButton(
                safe_stop_text,
                QMessageBox.ActionRole,
            )
            if can_resume_entire_array:
                self.resume_button = self.addButton(
                    "Resume Entire Array",
                    QMessageBox.ActionRole,
                )
            clear_text = "Abort Array and Clear Queue…"
        else:
            self.setWindowTitle("Machine Paused")
            self.setText(
                "Machine commands are paused. Resume Commands continues queued work. "
                "Keep Paused makes no further command change. Clearing the command queue cancels "
                "queued commands and they cannot be resumed."
            )
            clear_text = "Clear Command Queue…"
            self.resume_button = self.addButton(
                "Resume Commands",
                QMessageBox.ActionRole,
            )

        self.keep_paused_button = self.addButton("Keep Paused", QMessageBox.RejectRole)
        self.clear_queue_button = self.addButton(clear_text, QMessageBox.DestructiveRole)
        self.setDefaultButton(self.keep_paused_button)
        self.setEscapeButton(self.keep_paused_button)

    def action_for_button(self, button):
        if button is self.safe_stop_button:
            return self.REQUEST_SAFE_STOP
        if button is self.resume_button:
            return self.RESUME
        if button is self.clear_queue_button:
            return self.REQUEST_CLEAR
        return self.KEEP_PAUSED

    def exec_action(self):
        self.exec()
        return self.action_for_button(self.clickedButton())


class ClearQueueConfirmationDialog(QMessageBox):
    def __init__(self, parent=None, *, array_active=False):
        super().__init__(parent)
        self.array_active = bool(array_active)
        self.setIcon(QMessageBox.Critical)

        if self.array_active:
            self.setWindowTitle("Abort Print Array?")
            self.setText(
                "Clearing the command queue will permanently abort this print-array experiment. "
                "The current well may be incomplete or uncertain, and this experiment cannot be resumed.\n\n"
                "Abort the array and clear the queue?"
            )
            confirm_text = "Abort Array and Clear Queue"
        else:
            self.setWindowTitle("Clear Command Queue?")
            self.setText(
                "Clearing the command queue cancels all queued commands. They cannot be resumed.\n\n"
                "Clear the command queue?"
            )
            confirm_text = "Clear Command Queue"

        self.keep_paused_button = self.addButton("Keep Paused", QMessageBox.RejectRole)
        self.confirm_button = self.addButton(confirm_text, QMessageBox.DestructiveRole)
        self.setDefaultButton(self.keep_paused_button)
        self.setEscapeButton(self.keep_paused_button)

    def confirmed_for_button(self, button):
        return button is self.confirm_button

    def exec_confirmed(self):
        self.exec()
        return self.confirmed_for_button(self.clickedButton())
