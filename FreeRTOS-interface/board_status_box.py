from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QGroupBox


class BoardStatusBox(QGroupBox):
    '''
    A widget to display the status of the machine board.
    Displays a grid with the label of the variable from the board and the value of the variable.
    Includes the cycle count and max cycle time for the board.
    '''
    def __init__(self, main_window, model, controller):
        super().__init__('STATUS')
        self.main_window = main_window
        self.color_dict = self.main_window.color_dict
        self.model = model
        self.controller = controller

        prof = getattr(self.main_window, "profile", None)
        self.legacy_mode = prof.name == "legacy" if prof else True

        self.init_ui()

        # Connect model signals to the update methods
        self.model.machine_state_updated.connect(self.update_status)
        self.model.location_model.locations_updated.connect(self.update_status)
        self.model.machine_model.machine_paused.connect(self.update_status)
        self.model.machine_model.home_status_signal.connect(self.update_status)
        if self.legacy_mode:
            self.model.calibration_model.mass_updated_signal.connect(self.update_status)

    def init_ui(self):
        """Initialize the user interface."""
        self.layout = QtWidgets.QGridLayout(self)
        self.layout.setContentsMargins(8, 4, 8, 6)
        self.layout.setHorizontalSpacing(10)
        self.layout.setVerticalSpacing(2)

        self.labels = {
            'Homed': QLabel('False'),
            'Paused': QLabel('False'),
            'Location': QLabel('Unknown'),
            'Cycle Count': QLabel('0'),
            'Current Micros': QLabel('0'),
            # 'Mass': QLabel('0'),
            # 'Stable': QLabel('False')
        }
        if hasattr(self.model, "droplet_camera_model"):
            self.labels['Flash Session'] = QLabel('Disarmed')
            self.labels['Flash Fault'] = QLabel('None')
        if self.legacy_mode:
            self.labels['Mass'] = QLabel('0')
            self.labels['Stable'] = QLabel('False')

        self.status_name_labels = {}
        compact_items = [
            item for item in self.labels.items() if item[0] != 'Flash Fault'
        ]
        for index, (label, value) in enumerate(compact_items):
            row = index // 2
            pair_column = (index % 2) * 2
            label_label = QLabel(label)
            label_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.status_name_labels[label] = label_label
            self.layout.addWidget(label_label, row, pair_column)
            self.layout.addWidget(value, row, pair_column + 1)

        if 'Flash Fault' in self.labels:
            row = (len(compact_items) + 1) // 2
            fault_label = QLabel('Flash Fault')
            fault_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            fault_value = self.labels['Flash Fault']
            fault_value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.status_name_labels['Flash Fault'] = fault_label
            self.layout.addWidget(fault_label, row, 0)
            self.layout.addWidget(fault_value, row, 1, 1, 3)

        self.layout.setColumnStretch(1, 1)
        self.layout.setColumnStretch(3, 1)

        self.setLayout(self.layout)

    def update_status(self):
        """Update the labels with the current board status."""
        self.labels['Location'].setText(self.model.machine_model.current_location)
        self.labels['Homed'].setText(str(self.model.machine_model.motors_homed))
        self.labels['Paused'].setText(str(self.model.machine_model.paused))
        self.labels['Cycle Count'].setText(str(self.model.machine_model.cycle_count))
        self.labels['Current Micros'].setText(str(self.model.machine_model.current_micros))
        cam = getattr(self.model, "droplet_camera_model", None)
        if cam is not None and 'Flash Session' in self.labels:
            armed_getter = getattr(cam, "get_flash_session_armed", None)
            fault_getter = getattr(cam, "get_flash_fault_latched", None)
            reason_getter = getattr(cam, "get_flash_fault_reason_display", None)
            armed = bool(armed_getter()) if callable(armed_getter) else bool(getattr(cam, "flash_session_armed", False))
            fault_latched = bool(fault_getter()) if callable(fault_getter) else bool(getattr(cam, "flash_fault_latched", False))
            if callable(reason_getter):
                reason_text = str(reason_getter())
            else:
                reason_text = str(getattr(cam, "flash_fault_reason", "") or "None")
            self.labels['Flash Session'].setText('Armed' if armed else 'Disarmed')
            self.labels['Flash Fault'].setText(reason_text if fault_latched else 'None')

        if self.legacy_mode:
            self.labels['Mass'].setText(str(self.model.calibration_model.get_current_mass()))
            self.labels['Stable'].setText(str(self.model.calibration_model.is_mass_stable()))
