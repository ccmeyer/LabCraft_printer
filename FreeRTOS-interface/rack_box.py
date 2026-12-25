from PySide6 import QtCore, QtGui
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class ClickableLabel(QLabel):
    doubleClicked = QtCore.Signal()

    def mouseDoubleClickEvent(self, event):
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)


class VolumeDialog(QDialog):
    def __init__(self, initial_volume, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Volume")
        self.setModal(True)
        self.color_dict = parent.color_dict
        # Define the size of the window
        self.setFixedSize(200, 100)

        # Layout and SpinBox for volume input
        layout = QVBoxLayout(self)
        self.volume_spinbox = QDoubleSpinBox()
        self.volume_spinbox.setDecimals(2)
        self.volume_spinbox.setRange(0.0, 1000.0)  # Set range according to your requirements
        if initial_volume:
            self.volume_spinbox.setValue(initial_volume)
        else:
            self.volume_spinbox.setValue(0.0)

        # Set spinbox color to dark gray
        self.volume_spinbox.setStyleSheet(f"background-color: {self.color_dict['black']};")
        layout.addWidget(self.volume_spinbox)

        # Save button
        save_button = QPushButton("Update volume")
        save_button.clicked.connect(self.accept)  # Close dialog with accept state
        layout.addWidget(save_button)

    def get_volume(self):
        return self.volume_spinbox.value()


class RackBox(QGroupBox):
    """
    A widget to display the reagent rack and the gripper.

    Each slot can contain 0 or 1 printer head. The reagent loaded in the printer head is displayed as a label, and the color of the slot changes to match the printer head color.
    - There is a button below the label to confirm the correct printer head is loaded.
    - There is a button to load the printer head into the gripper of the machine.
    - If the gripper is loaded, the button will unload the gripper to the empty slot.
    - The gripper section shows the printer head currently held by the gripper.
    """
    popup_message_signal = QtCore.Signal(str,str)
    def __init__(self,main_window, model, controller):
        super().__init__("RACK")
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.rack_model = model.rack_model
        self.controller = controller
        self._rack_calibration_session_token = None
        self._rack_calibration_dialog = None
        self._rack_calibration_manual_chip_loaded = False
        self._rack_calibration_origin_slot_number = None
        self.init_ui()
        self.current_volume = 0

        # Connect model signals to the update methods
        self.rack_model.slot_updated.connect(self.update_all_slots)
        self.rack_model.gripper_updated.connect(self.update_gripper)
        self.model.machine_model.machine_state_updated.connect(self.update_button_states)
        self.model.machine_model.gripper_state_changed.connect(self.update_gripper_state)
        self.model.experiment_loaded.connect(self.update_all_slots)
        self.controller.array_complete.connect(self.update_all_slots)
        self.controller.update_slots_signal.connect(self.update_all_slots)
        transfer_signal = getattr(controller, "rack_transfer_changed", None)
        if transfer_signal is not None:
            transfer_signal.connect(self.update_all_slots)
        rack_state_signal = getattr(
            self.controller, "rack_calibration_state_changed", None
        )
        if rack_state_signal is not None:
            rack_state_signal.connect(self._on_rack_calibration_state_changed)
        self.popup_message_signal.connect(self.main_window.popup_message)

        self.update_button_states(self.model.machine_model.is_connected())

    def init_ui(self):
        """Initialize the user interface."""
        main_layout = QHBoxLayout(self)
        self.setLayout(main_layout)

        # Gripper section
        gripper_widget = QWidget()
        gripper_layout = QVBoxLayout(gripper_widget)
        self.gripper_label = QLabel("Gripper Empty")
        self.gripper_label.setAlignment(Qt.AlignCenter)
        self.gripper_label.setMinimumWidth(100)
        self.gripper_label.setTextFormat(Qt.PlainText)

        gripper_layout.addWidget(self.gripper_label)

        # Add a clickable label to show the volume of the printer head in the gripper
        self.gripper_volume_label = ClickableLabel("---")
        self.gripper_volume_label.setToolTip("Double click to change the volume")
        self.gripper_volume_label.doubleClicked.connect(self.create_volume_dialog_callback(-1))
        self.gripper_volume_label.setAlignment(Qt.AlignCenter)
        self.gripper_volume_label.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
        self.gripper_volume_label.setMaximumHeight(20)
        gripper_layout.addWidget(self.gripper_volume_label)

        self.gripper_state = QLabel("Closed")
        self.gripper_state.setToolTip("Last commanded gripper state. Head retention is not sensed.")
        self.gripper_state.setAlignment(Qt.AlignCenter)
        self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
        self.gripper_state.setMaximumHeight(20)
        gripper_layout.addWidget(self.gripper_state)

        # Add a button to trigger the rack calibration
        self.calibrate_button = QPushButton("Calibrate Rack")
        self.calibrate_button.clicked.connect(self.open_rack_calibration_dialog)
        gripper_layout.addWidget(self.calibrate_button)
        self.review_rack_button = QPushButton("Review Rack")
        self.review_rack_button.clicked.connect(self.review_rack)
        gripper_layout.addWidget(self.review_rack_button)
        self.return_reviewed_button = QPushButton("Return to original slot")
        self.return_reviewed_button.clicked.connect(self.return_reviewed_head)
        gripper_layout.addWidget(self.return_reviewed_button)

         # Add a spacer to separate slots and gripper visually
        spacer = QSpacerItem(20, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)

        self.slot_widgets = []

        # Create UI for each slot in the rack
        slots_layout = QHBoxLayout()
        for slot in self.rack_model.slots:
            slot_widget = QGroupBox(f'Slot {slot.number+1}')
            slot_layout = QVBoxLayout(slot_widget)
            slot_label = QLabel("Empty")
            slot_label.setAlignment(Qt.AlignCenter)

            volume_label = ClickableLabel(f"---")
            volume_label.setToolTip(f"Double click to change the volume")
            volume_label.doubleClicked.connect(self.create_volume_dialog_callback(slot.number))
            volume_label.setAlignment(Qt.AlignCenter)
            volume_label.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
            volume_label.setMaximumHeight(20)

            combined_button = QPushButton("Confirm")
            combined_button.clicked.connect(self.create_combined_button_callback(slot.number))

            swap_combobox = QComboBox()
            swap_combobox.addItem("Swap")
            swap_combobox.currentIndexChanged.connect(self.create_swap_callback(slot.number, swap_combobox))

            slot_layout.addWidget(slot_label)
            slot_layout.addWidget(volume_label)
            slot_layout.addWidget(combined_button)
            slot_layout.addWidget(swap_combobox)

            slots_layout.addWidget(slot_widget)
            # self.slot_widgets.append((slot_label, confirm_button, load_button, swap_combobox))
            self.slot_widgets.append((slot_label, volume_label, combined_button, swap_combobox))

         # Add a spacer to separate slots and table visually
        spacer_right = QSpacerItem(20, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)

        # Table for unassigned printer heads
        self.unassigned_table = QTableWidget()
        self.unassigned_table.setColumnCount(1)
        self.unassigned_table.setHorizontalHeaderLabels(["Stock"])
        self.unassigned_table.verticalHeader().setVisible(False)  # Hide the index column
        self.unassigned_table.setMinimumWidth(100)
        self.unassigned_table.setFocusPolicy(Qt.NoFocus)  # Remove focus from the table
        self.unassigned_table.setEditTriggers(QAbstractItemView.NoEditTriggers)  # Disable editing
        self.unassigned_table.setSelectionMode(QAbstractItemView.NoSelection)  # Disable selection

        # Add slots, spacer, and gripper to the main layout
        main_layout.addWidget(gripper_widget)
        main_layout.addItem(spacer)
        main_layout.addLayout(slots_layout)
        main_layout.addItem(spacer_right)
        main_layout.addWidget(self.unassigned_table)

        # Initial population of unassigned printer heads
        self.update_unassigned_printer_heads()
        self.update_all_slots()

    def review_rack(self):
        def confirm(slot, head):
            prompt = QMessageBox(self)
            prompt.setWindowTitle("Check the rack before Home")
            prompt.setIcon(QMessageBox.Warning)
            prompt.setTextFormat(QtCore.Qt.PlainText)
            prompt.setText(f"Check head {head} and slot {slot}.\n\n"
                           "If the head or gripper is still engaged, cancel. Follow the approved "
                           "physical recovery procedure or contact support. Disable Motors alone "
                           "does not verify isolation or grip.\n\n"
                           "Confirm only with the machine stopped and the entire Home path clear. "
                           "Select the verified location of this head. If unsure, cancel. "
                           "This check requests no motion.")
            empty = prompt.addButton("In slot · gripper empty", QMessageBox.ActionRole)
            loaded = prompt.addButton("Securely held · slot empty", QMessageBox.ActionRole)
            cancel = prompt.addButton(QMessageBox.Cancel)
            prompt.setDefaultButton(cancel)
            prompt.setEscapeButton(cancel)
            prompt.exec()
            return {empty: "empty", loaded: "loaded"}.get(prompt.clickedButton())

        if self.controller.review_rack_transfer(confirm):
            self.popup_message_signal.emit(
                "Rack checked", "When clear, select Home. The warning stays until Home is verified. "
                "After a restart or change of assignment, a matching ID cannot verify the contents. "
                "If prompted, return the head and check assignments and volumes before confirming slots.")

    def return_reviewed_head(self):
        def confirm(slot, head):
            conflicts = self.controller.get_rack_status().get("conflicting_slots", ())
            warning = ""
            if conflicts:
                warning = (f"The same ID appears elsewhere in the rack ({', '.join(map(str, conflicts))}). "
                           "Verify the physical locations and correct assignments before reconfirming. ")
            return QMessageBox.warning(
                self, "Return head with unverified contents",
                f"Return head {head} to slot {slot}? {warning}"
                "This moves the gantry and operates the gripper. All slots will need confirmation. "
                "Confirm the head is securely held, the original slot is empty, the route is clear "
                "and everyone is clear of the machine.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes

        self.controller.return_reviewed_head(confirm)

    def open_rack_calibration_dialog(self):
        """Open the rack calibration dialog."""
        if getattr(self.controller, "_rack_in_use", lambda: False)():
            self.popup_message_signal.emit("Rack Unavailable", "Finish the transfer or use Review Rack first.")
            return False
        if self._rack_calibration_session_token is not None:
            self.main_window.popup_message(
                "Rack Calibration Active",
                "Wait for the current rack calibration to finish or cancel it.",
            )
            return False
        if not self._rack_calibration_machine_ready():
            return False

        gripper_head = self._rack_calibration_gripper_printer_head()
        if gripper_head is not None:
            if not self._is_rack_calibration_chip(gripper_head):
                self.main_window.popup_message(
                    "Calibration Chip Required",
                    "Please remove the current printer head and load the calibration chip before calibrating the rack.",
                )
                return False
            return self._run_guided_rack_calibration(manual_chip_loaded=False)

        chip, origin_slot_number, message = self._rack_calibration_chip_origin()
        if message:
            self.main_window.popup_message("Calibration Chip Required", message)
            return False

        response = self.main_window.popup_yes_no(
            "Manual Calibration Chip Load",
            "The rack calibration chip is not currently in the gripper. Open the gripper so you can insert the calibration chip manually?",
        )
        if self.main_window._is_no_response(response):
            return False

        return self._begin_manual_rack_calibration_chip_load(origin_slot_number)

    def _rack_calibration_machine_ready(self):
        machine_model = getattr(self.model, "machine_model", None)
        motors_enabled = getattr(machine_model, "motors_are_enabled", None)
        motors_homed = getattr(machine_model, "motors_are_homed", None)
        if not callable(motors_enabled) or not callable(motors_homed):
            self.main_window.popup_message(
                "Motors Not Enabled or Homed",
                "Motor status is unavailable. Please reconnect before calibrating the rack.",
            )
            return False
        if not motors_enabled() or not motors_homed():
            self.main_window.popup_message(
                "Motors Not Enabled or Homed",
                "Please enable and home the motors before calibrating the rack.",
            )
            return False
        return True

    def _rack_calibration_gripper_printer_head(self):
        getter = getattr(self.rack_model, "get_gripper_printer_head", None)
        if callable(getter):
            return getter()
        return getattr(self.rack_model, "gripper_printer_head", None)

    def _is_rack_calibration_chip(self, printer_head):
        checker = getattr(printer_head, "is_calibration_chip", None)
        return bool(callable(checker) and checker())

    def _rack_calibration_chip_origin(self):
        manager = getattr(self.model, "printer_head_manager", None)
        getter = getattr(manager, "get_calibration_chip", None)
        chip = getter() if callable(getter) else None
        if chip is None:
            return None, None, "The calibration chip is unavailable."
        if not self._is_rack_calibration_chip(chip):
            return None, None, "The configured calibration chip is not marked as a calibration chip."

        finder = getattr(self.rack_model, "find_slot_for_printer_head", None)
        origin_slot_number = finder(chip) if callable(finder) else None
        if origin_slot_number is None:
            slots = getattr(self.rack_model, "slots", None)
            if slots is None:
                get_all_slots = getattr(self.rack_model, "get_all_slots", None)
                slots = get_all_slots() if callable(get_all_slots) else None
            if slots is not None:
                for slot_number, slot in enumerate(slots):
                    if getattr(slot, "printer_head", None) is chip:
                        origin_slot_number = slot_number
                        break
        if origin_slot_number is None:
            return chip, None, "The calibration chip is not assigned to a rack slot."
        return chip, int(origin_slot_number), ""

    def _begin_manual_rack_calibration_chip_load(self, origin_slot_number):
        def after_open():
            self.main_window.popup_message(
                "Insert Calibration Chip",
                "Insert the calibration chip into the gripper, then click OK to close the gripper.",
            )
            self.controller.complete_manual_calibration_chip_load(
                origin_slot_number=origin_slot_number,
                on_loaded=lambda: self._run_guided_rack_calibration(
                    manual_chip_loaded=True,
                    origin_slot_number=origin_slot_number,
                ),
            )

        return self.controller.begin_manual_calibration_chip_load(
            origin_slot_number=origin_slot_number,
            on_open=after_open,
        )

    def _run_guided_rack_calibration(self, manual_chip_loaded=False, origin_slot_number=None):
        preflight_getter = getattr(
            self.controller, "rack_calibration_entry_preflight", None
        )
        starter = getattr(self.controller, "begin_rack_calibration_entry", None)
        if not callable(preflight_getter) or not callable(starter):
            self.main_window.popup_message(
                "Rack Calibration Unavailable",
                "The guarded rack-calibration entry workflow is unavailable.",
            )
            return False
        preflight = preflight_getter()
        if not preflight.get("allowed"):
            self.main_window.popup_message(
                "Rack Calibration Not Started",
                preflight.get("message", "Rack calibration preflight failed."),
            )
            return False

        manual_first = not bool(preflight.get("verified"))
        if manual_first:
            choice = self.main_window.popup_choice(
                "Unverified Rack Calibration",
                "The stored rack anchors are not authorized. Calibration will raise "
                "to safe Z=500, travel to the Left-anchor X clearance, and stop. "
                "You must manually descend and align the first anchor.",
                ["Calibrate from Safe Height", "Cancel"],
                default="Cancel",
            )
            if choice != "Calibrate from Safe Height":
                return False

        self.calibrate_button.setEnabled(False)
        self.calibrate_button.setText("Staging Rack Safely...")
        self._rack_calibration_manual_chip_loaded = bool(manual_chip_loaded)
        self._rack_calibration_origin_slot_number = origin_slot_number
        result = starter(manual_first=manual_first)
        if result is False:
            self._reset_rack_calibration_launch_ui()
            self._rack_calibration_manual_chip_loaded = False
            self._rack_calibration_origin_slot_number = None
            return False
        self._rack_calibration_session_token = result["session_token"]
        self._on_rack_calibration_state_changed(result)
        return True

    def _reset_rack_calibration_launch_ui(self):
        self.calibrate_button.setText("Calibrate Rack")
        self.calibrate_button.setEnabled(True)

    def _on_rack_calibration_state_changed(self, snapshot):
        if not isinstance(snapshot, dict):
            return
        token = snapshot.get("session_token")
        if token != self._rack_calibration_session_token:
            return
        dialog = self._rack_calibration_dialog
        if dialog is not None:
            handler = getattr(dialog, "handle_controller_state", None)
            if callable(handler):
                handler(snapshot)
        state = snapshot.get("state")
        if state in {"manual_first_point", "automatic_points"} and dialog is None:
            QtCore.QTimer.singleShot(
                0,
                lambda expected_token=token: self._open_staged_rack_calibration_dialog(
                    expected_token
                ),
            )
        elif state in {"failed", "cancelled"} and dialog is None:
            manual_chip_loaded = self._rack_calibration_manual_chip_loaded
            self._rack_calibration_session_token = None
            self._rack_calibration_manual_chip_loaded = False
            self._rack_calibration_origin_slot_number = None
            self._reset_rack_calibration_launch_ui()
            finisher = getattr(
                self.controller, "finish_rack_calibration_session", None
            )
            if callable(finisher):
                finisher(token, accepted=False)
            if manual_chip_loaded:
                self.main_window.popup_message(
                    "Calibration Chip Remains Loaded",
                    "The interrupted rack calibration left the calibration chip in "
                    "the gripper. Remove or return it through the normal rack controls.",
                )

    def _open_staged_rack_calibration_dialog(self, session_token):
        if (
            session_token != self._rack_calibration_session_token
            or self._rack_calibration_dialog is not None
        ):
            return
        snapshot_getter = getattr(
            self.controller, "_rack_calibration_session_snapshot", None
        )
        snapshot = snapshot_getter() if callable(snapshot_getter) else {}
        if snapshot.get("session_token") != session_token or snapshot.get("state") not in {
            "manual_first_point",
            "automatic_points",
        }:
            return
        dialog = self.main_window.create_rack_calibration_dialog(
            self.model,
            self.controller,
            session_token=session_token,
            manual_first=bool(snapshot.get("manual_first")),
        )
        self._rack_calibration_dialog = dialog
        accepted = dialog.exec() == QDialog.Accepted
        finisher = getattr(
            self.controller, "finish_rack_calibration_session", None
        )
        if callable(finisher):
            finished = finisher(session_token, accepted=accepted)
            if finished is False:
                accepted = False
        self._rack_calibration_dialog = None
        self._rack_calibration_session_token = None
        self._reset_rack_calibration_launch_ui()

        if accepted:
            print("Rack calibration completed successfully.")
            commit = getattr(self.controller, "commit_rack_calibration", None)
            identity_getter = getattr(self.main_window, "request_configuration_identity", None)
            prepare = getattr(self.controller, "prepare_rack_calibration_change", None)
            reviewer = getattr(self.main_window, "review_guarded_configuration_proposal", None)
            if callable(prepare) and callable(reviewer) and getattr(self.controller, "configuration_safety_guard", None) is not None:
                proposal = prepare()
                if not proposal or not reviewer(proposal, title="Save Rack Calibration"):
                    self.model.rack_model.discard_temp_calibrations()
                else:
                    self.model.rack_model.discard_temp_calibrations()
            elif callable(commit) and callable(identity_getter):
                identity = identity_getter(
                    "Save Rack Calibration",
                    "Save the Left and Right rack anchors as one audited change?",
                )
                if identity is None:
                    self.model.rack_model.discard_temp_calibrations()
                elif not commit(operator=identity[0], reason=identity[1]):
                    self.model.rack_model.discard_temp_calibrations()
            else:
                self.model.rack_model.update_calibration_data()
        else:
            print("Rack calibration was canceled or failed.")
            self.model.rack_model.discard_temp_calibrations()

        manual_chip_loaded = self._rack_calibration_manual_chip_loaded
        origin_slot_number = self._rack_calibration_origin_slot_number
        self._rack_calibration_manual_chip_loaded = False
        self._rack_calibration_origin_slot_number = None
        if manual_chip_loaded:
            self._prompt_manual_rack_calibration_chip_cleanup(origin_slot_number)
        return accepted

    def _prompt_manual_rack_calibration_chip_cleanup(self, origin_slot_number):
        if not self._rack_calibration_cleanup_chip_ready(silent_if_empty=True):
            return False

        options = ["Drop Off in Rack", "Manual Remove", "Leave in Gripper"]
        chooser = getattr(self.main_window, "popup_choice", None)
        if callable(chooser):
            choice = chooser(
                "Calibration Chip Cleanup",
                "The calibration chip is still in the gripper.",
                options,
                default="Drop Off in Rack",
            )
        else:
            response = self.main_window.popup_yes_no(
                "Calibration Chip Cleanup",
                "Drop the calibration chip back into its original rack slot?",
            )
            choice = "Leave in Gripper" if self.main_window._is_no_response(response) else "Drop Off in Rack"

        if choice == "Drop Off in Rack":
            return self._drop_off_manual_rack_calibration_chip(origin_slot_number)
        elif choice == "Manual Remove":
            return self._begin_manual_rack_calibration_chip_removal()
        return True

    def _rack_calibration_cleanup_failure(self, message):
        self.main_window.popup_message("Calibration Chip Cleanup", message)
        return False

    def _rack_calibration_cleanup_chip_ready(self, silent_if_empty=False):
        gripper_head = self._rack_calibration_gripper_printer_head()
        if gripper_head is None:
            if not silent_if_empty:
                self._rack_calibration_cleanup_failure(
                    "There is no calibration chip in the gripper to clean up.",
                )
            return False
        if not self._is_rack_calibration_chip(gripper_head):
            self._rack_calibration_cleanup_failure(
                "The gripper is not holding a calibration chip. Cleanup was not started.",
            )
            return False
        return True

    def _resolve_manual_rack_calibration_origin_slot(self, origin_slot_number):
        if origin_slot_number is None:
            origin_slot_number = getattr(self.rack_model, "gripper_slot_number", None)
        if origin_slot_number is None:
            return None, "Cannot drop off the calibration chip automatically because its origin slot is unknown."

        raw_slot_number = origin_slot_number
        try:
            origin_slot_number = int(origin_slot_number)
        except (TypeError, ValueError):
            return None, f"Calibration chip origin slot '{raw_slot_number}' is invalid."

        slots = getattr(self.rack_model, "slots", None)
        if slots is None:
            get_all_slots = getattr(self.rack_model, "get_all_slots", None)
            slots = get_all_slots() if callable(get_all_slots) else None
        if slots is not None and not 0 <= origin_slot_number < len(slots):
            return None, f"Calibration chip origin slot {origin_slot_number} is out of range."
        return origin_slot_number, ""

    def _drop_off_manual_rack_calibration_chip(self, origin_slot_number):
        if not self._rack_calibration_cleanup_chip_ready():
            return False

        origin_slot_number, message = self._resolve_manual_rack_calibration_origin_slot(origin_slot_number)
        if message:
            return self._rack_calibration_cleanup_failure(message)

        dropper = getattr(self.controller, "drop_off_printer_head", None)
        if not callable(dropper):
            return self._rack_calibration_cleanup_failure(
                "Controller does not support automatic calibration chip dropoff.",
            )

        result = dropper(origin_slot_number, manual=True)
        if result is not True:
            return self._rack_calibration_cleanup_failure(
                "Failed to queue automatic calibration chip dropoff.",
            )
        return True

    def _begin_manual_rack_calibration_chip_removal(self):
        if not self._rack_calibration_cleanup_chip_ready():
            return False

        mover = getattr(self.controller, "move_to_location", None)
        if not callable(mover):
            return self._rack_calibration_cleanup_failure(
                "Cannot move to home before manual calibration chip removal.",
            )

        begin_removal = getattr(self.controller, "begin_manual_calibration_chip_removal", None)
        complete_removal = getattr(self.controller, "complete_manual_calibration_chip_removal", None)
        if not callable(begin_removal) or not callable(complete_removal):
            return self._rack_calibration_cleanup_failure(
                "Controller does not support manual calibration chip removal.",
            )

        failure_reported = {"value": False}

        def report_failure(message):
            failure_reported["value"] = True
            self._rack_calibration_cleanup_failure(str(message or "Manual calibration chip removal failed."))

        def after_home():
            failure_reported["value"] = False
            result = begin_removal(on_open=after_open, on_failed=report_failure)
            if result is False and not failure_reported["value"]:
                report_failure("Failed to queue opening the gripper for calibration chip removal.")

        def after_open():
            self.main_window.popup_message(
                "Remove Calibration Chip",
                "Hold the calibration chip, remove it from the gripper, then click OK to close the gripper.",
            )
            failure_reported["value"] = False
            result = complete_removal(on_failed=report_failure)
            if result is False and not failure_reported["value"]:
                report_failure("Failed to queue closing the gripper after calibration chip removal.")

        if mover("home", manual=True, on_complete=after_home) is False:
            return self._rack_calibration_cleanup_failure(
                "Failed to queue the move home before manual calibration chip removal.",
            )
        return True

    def update_button_states(self, machine_connected):
        """Update the button states based on the machine connection state."""
        for _, _, combined_button, _ in self.slot_widgets:
            combined_button.setEnabled(machine_connected)

    def open_volume_dialog(self,volume):
        # Open the VolumeDialog with the current volume
        dialog = VolumeDialog(volume, self)
        if dialog.exec_():  # Check if the dialog was accepted
            # Update volume and label text after user saves
            new_volume = dialog.get_volume()
            return new_volume


    def create_volume_dialog_callback(self, slot_number):
        """Create a callback function that access the printer head loaded at the specified slot and passes the current volume of the
        of the printer head to the volume dialogue."""
        def volume_dialog_callback():
            if self.controller._rack_controls_blocked():
                return
            if slot_number == -1:
                current_printer_head = self.rack_model.gripper_printer_head
            else:
                slot = self.rack_model.slots[slot_number]
                current_printer_head = slot.printer_head
            if current_printer_head:
                current_volume = current_printer_head.get_current_volume()
                new_volume = self.open_volume_dialog(current_volume)
                if new_volume is not None and not self.controller._rack_controls_blocked():
                    current_printer_head.set_absolute_volume(new_volume)
                    self.update_all_slots()
        return volume_dialog_callback


    def create_combined_button_callback(self, slot_number):
        """Create a callback function for the combined Confirm/Load/Unload button."""
        def combined_button_action():
            if not self.model.machine_model.motors_are_enabled():
                self.popup_message_signal.emit("Motors Not Enabled","Please enable and home the motors before picking up printer heads")
                return
            elif not self.model.machine_model.motors_are_homed():
                self.popup_message_signal.emit("Motors Not Homed","Please home the motors before picking up printer heads")
                return
            slot = self.rack_model.slots[slot_number]
            if not slot.confirmed:
                # Confirm the slot
                self.controller.confirm_slot(slot_number)
            elif slot.locked:
                # Unload the printer head
                self.controller.drop_off_printer_head(slot_number,manual=True)
            else:
                # Load the printer head
                self.controller.pick_up_printer_head(slot_number,manual=True)
            self.update_all_slots()
        return combined_button_action

    def create_dropdown_change_callback(self, slot_number):
        """Create a callback function for handling dropdown changes."""
        return lambda: self.on_dropdown_change(slot_number)

    def on_dropdown_change(self, slot_number):
        """Handle changes in the dropdown menu."""
        dropdown = self.slot_widgets[slot_number][2]
        selected_text = dropdown.currentText()
        if selected_text:
            other_slot_number = self.find_slot_by_printer_head_text(selected_text)
            if other_slot_number is not None:
                self.controller.swap_printer_heads_between_slots(slot_number, other_slot_number)


    def create_swap_callback(self, slot_number, combobox):
        """Create a callback function for swapping a slot."""
        def swap_printer_head():
            selected_text = combobox.currentText()
            if selected_text != "Swap":
                printer_head_manager = self.model.printer_head_manager
                # Check if the selected printer head is unassigned
                for printer_head in printer_head_manager.get_unassigned_printer_heads():
                    if selected_text == printer_head.get_display_stock_name():
                        self.controller.swap_printer_head(slot_number, printer_head)
                        self.update_all_slots()  # Update all dropdowns after swapping
                        self.update_unassigned_printer_heads()  # Update the table to reflect the change
                        return

                # Check if the selected printer head is in another slot
                for i, slot in enumerate(self.rack_model.slots):
                    if i != slot_number and slot.printer_head:
                        slot_text = f"Slot {i+1}: {slot.printer_head.get_display_stock_name()}"
                        if selected_text == slot_text:
                            self.controller.swap_printer_heads_between_slots(slot_number, i)
                            self.update_all_slots()  # Update all dropdowns after swapping
                            self.update_unassigned_printer_heads()  # Update the table to reflect the change
                            return
        return swap_printer_head

    def update_all_slots(self, *_args):
        """Update all slots in the rack."""
        for slot_number in range(len(self.rack_model.slots)):
            self.update_slot(slot_number)

        self.update_gripper()
        self.update_unassigned_printer_heads()

    def update_slot(self, slot_number):
        """Update the UI for a specific slot."""
        slot = self.rack_model.slots[slot_number]
        label, volume_label, combined_button, swap_combobox = self.slot_widgets[slot_number]

        if slot.printer_head:
            printer_head = slot.printer_head
            if not printer_head.is_calibration_chip():
                complete = printer_head.check_complete(self.model.well_plate)
            else:
                complete = False
            label.setText(printer_head.get_display_stock_name(new_line=True))
            color = QtGui.QColor(printer_head.color)
            color.setAlphaF(0.7)
            rgba_color = f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"
            if complete:
                border_color = 'white'
                label.setStyleSheet(f"background-color: {rgba_color}; border: 2px solid {border_color}; color: white;")
            else:
                label.setStyleSheet(f"background-color: {rgba_color}; color: white;")

            # print(f'slot: {slot_number} locked: {slot.locked} confirmed: {slot.confirmed}')
            if slot.confirmed and not slot.locked:
                combined_button.setText("Load")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_blue']}; color: white;")
            elif slot.locked:
                combined_button.setText("Unload")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
            else:
                combined_button.setText("Confirm")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")
        else:
            label.setText("Empty")
            label.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")
            if slot.locked:
                combined_button.setText("Unload")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
            else:
                combined_button.setText("Confirm")
                combined_button.setStyleSheet(f"background-color: {self.color_dict['dark_gray']}; color: white;")

        # Update dropdown options
        self.update_dropdown(slot_number, swap_combobox)
        swap_combobox.setEnabled(not slot.is_locked())

        # Update the volume label
        if slot.printer_head:
            volume = slot.printer_head.get_current_volume()
            if volume is None:
                volume_label.setText("---")
            else:
                volume_label.setText(f"{round(volume,2)} uL")
        else:
            volume_label.setText("---")

        # Update the button's functionality
        combined_button.clicked.disconnect()
        combined_button.clicked.connect(self.create_combined_button_callback(slot_number))

    def update_dropdown(self, slot_number, dropdown):
        """
        Update the dropdown for a specific slot with all available printer heads.
        """
        dropdown.blockSignals(True)
        dropdown.clear()
        dropdown.addItem("Swap")

        # Add all unassigned printer heads
        for printer_head in self.model.printer_head_manager.get_unassigned_printer_heads():
            dropdown.addItem(printer_head.get_display_stock_name())

        # Add all printer heads in other slots
        for i, slot in enumerate(self.rack_model.get_all_slots()):
            if i != slot_number and slot.printer_head:
                dropdown.addItem(f"Slot {i+1}: {slot.printer_head.get_display_stock_name()}")

        dropdown.blockSignals(False)

    def update_gripper(self):
        """Update the UI when the gripper state changes."""
        status = self.controller.get_rack_status()
        state = status["state"]
        review = state in ("inspection_required", "home_required", "reviewed_return")
        self.review_rack_button.setVisible(review)
        self.return_reviewed_button.setVisible(state == "reviewed_return")
        self.gripper_state.setVisible(state in ("empty", "loaded"))
        slot = status.get("slot")
        color = status.get("color", "none")
        volume = status.get("volume_uL")
        if state == "loaded":
            label = status["stock"]
            if slot is not None:
                label += f"\nFrom slot {slot}"
        elif state == "reviewed_return":
            label = f"Contents unverified\nReturn to slot {slot}"
            if status["conflicting_slots"]:
                conflicts = ", ".join(map(str, status["conflicting_slots"]))
                label += f"\nSame ID in slots {conflicts}"
        else:
            label = {
                "empty": "Gripper Empty",
                "loading": f"Loading from slot {slot}",
                "unloading": f"Unloading to slot {slot}",
                "pickup_and_return": f"Pickup and return\nSlot {slot}",
                "inspection_required": "Inspection required\nHead or clearance unverified",
                "home_required": "Home required",
                "homing": "Home in progress",
            }[state]
        self.gripper_label.setText(label)
        self.gripper_label.setStyleSheet(f"background-color: {color}; color: white;")
        self.gripper_volume_label.setText("---" if volume is None else f"{round(volume, 2)} uL")

    def update_unassigned_printer_heads(self):
        """Update the table with unassigned printer heads."""
        unassigned_printer_heads = self.model.printer_head_manager.get_unassigned_printer_heads()
        self.unassigned_table.setRowCount(len(unassigned_printer_heads))

        for row, printer_head in enumerate(unassigned_printer_heads):
            if not printer_head.is_calibration_chip():
                complete = printer_head.check_complete(self.model.well_plate)
            else:
                complete = True
            color = printer_head.get_color()
            color = QtGui.QColor(color)
            color.setAlphaF(0.5)

            text_name = printer_head.get_display_stock_name()
            if printer_head.is_calibration_chip():
                text_name = f"Calibration"
            reagent_item = QTableWidgetItem(text_name)
            reagent_item.setTextAlignment(Qt.AlignCenter)
            if complete:
                font_color = self.color_dict['light_gray']
                font = reagent_item.font()
                font.setBold(False)  # Make the text bold
                reagent_item.setFont(font)  # Set the font
            else:
                font_color = self.color_dict['white']
                font = reagent_item.font()
                font.setBold(True)  # Make the text bold
                reagent_item.setFont(font)  # Set the font
            reagent_item.setForeground(QtGui.QBrush(QtGui.QColor(font_color)))  # Set the text color
            reagent_item.setBackground(QtGui.QBrush(QtGui.QColor(color)))

            self.unassigned_table.setItem(row, 0, reagent_item)

    def toggle_load(self, slot_number):
        """Toggle loading/unloading between the slot and gripper."""
        slot = self.rack_model.slots[slot_number]
        if slot.printer_head is None and self.rack_model.gripper_printer_head:
            self.controller.drop_off_printer_head(slot_number)
        elif slot.printer_head and self.rack_model.gripper_printer_head is None:
            self.controller.pick_up_printer_head(slot_number)

    def update_gripper_state(self, gripper_state):
        """Update the gripper state label."""
        if gripper_state == True:
            self.gripper_state.setText("Open")
            self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['dark_red']}; color: white;")
        else:
            self.gripper_state.setText("Closed")
            self.gripper_state.setStyleSheet(f"background-color: {self.color_dict['darker_gray']}; color: white;")
