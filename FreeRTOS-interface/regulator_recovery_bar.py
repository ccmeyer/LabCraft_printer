"""Show the current regulator fault and request explicit operator confirmation."""

from PySide6 import QtCore, QtWidgets


class RegulatorRecoveryBar(QtWidgets.QToolBar):
    def __init__(self, main_window, controller):
        super().__init__("Regulator recovery", main_window)
        self._main_window = main_window
        self._controller = controller
        self.setObjectName("regulatorRecoveryBanner")
        self.setMovable(False)
        self.setFloatable(False)
        self.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        self.toggleViewAction().setEnabled(False)
        self.setStyleSheet(
            "QToolBar {background: #7a2018; padding: 5px;}"
            "QLabel {color: white; font-weight: 600; padding: 4px 12px;}"
        )
        self.label = QtWidgets.QLabel(self)
        self.label.setWordWrap(True)
        self.label.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.button = QtWidgets.QPushButton(self)
        self.button.clicked.connect(self._confirm)
        self.addWidget(self.label)
        # The toolbar reapplies the action's visibility when it lays out its widgets.
        self._button_action = self.addWidget(self.button)
        self.hide()

    @QtCore.Slot(str)
    def show_state(self, state):
        if state == "idle":
            self.hide()
            self._main_window.statusBar().showMessage(
                "Regulators homed. Printing remains stopped. Home the machine and review the interrupted well.", 20000
            )
            return
        report = self._controller.regulator_recovery_snapshot()
        if not report:
            return
        instructions = {
            "clear_required": "Inspect the regulator before clearing the stopped queue.",
            "clear_pending": "Waiting for the printer to confirm an empty queue.",
            "home_required": "Queue cleared. Check both pressure readings and syringes before homing.",
            "home_pending": "Waiting for the printer to begin homing. Keep clear.",
            "homing": "Homing the regulators. Keep clear.",
            "unavailable": "Recovery unverified. Reconnect with compatible firmware.",
        }
        self.label.setText(
            f"{report['regulator'].capitalize()} regulator stopped during {report['phase']}. "
            f"{report['failure_reason'].capitalize()}. {instructions[state]}"
        )
        self.button.setText("Clear Queue" if state == "clear_required" else "Rehome Regulators")
        self._button_action.setVisible(state in ("clear_required", "home_required"))
        self.show()

    def _confirm(self):
        snapshot = self._controller.regulator_recovery_snapshot()
        state = snapshot.get("state")
        if state not in ("clear_required", "home_required"):
            return
        prompt = (
            "Discard all pending commands? This will keep the printer stopped. "
            "Any interrupted well still needs review."
            if state == "clear_required" else
            "Check fresh pressure readings and home both regulator syringes now? "
            "Check that they are free to move, venting is safe and everyone is clear. "
            "Both readings must settle near ambient. Pressure control and printing will remain stopped."
        )
        answer = QtWidgets.QMessageBox.question(
            self._main_window, "Regulator recovery", prompt,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        )
        if answer == QtWidgets.QMessageBox.Yes and not self._controller.confirm_regulator_recovery(snapshot):
            self._main_window.popup_message("Recovery unconfirmed", "Check the connection and the current recovery instructions.")
