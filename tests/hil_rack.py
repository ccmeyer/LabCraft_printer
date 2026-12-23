"""Disposable rack, real controller/queue, captured writes and synthetic status.

The peer models execution in queue order. Issuing a frame can precede
retirement of several earlier frames, including an approach move.
"""

import time
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as mfr
from Model import Model, PrinterHead, RackModel, StockSolution
from View import PreprogrammedSequencesTab, RackBox
from test_array_positioning import build_launch
from test_regulator_motion_recovery import _outcome, _terminal, machine
from tools.qualification.hil.array_observer import snapshot


HOME = dict(X=500, Y=500, Z=500)
SEAT = dict(X=5000, Y=5000, Z=8000)
PARK = dict(X=6000, Y=1500, Z=5000)
CAMERA = dict(X=12000, Y=13000, Z=6000)
SEQUENCE = "pickup_slot_imager_return"


@pytest.fixture
def rack_run(experiment_model_factory, machine, fake_serial_main, tmp_path, request):
    controller = build_launch(experiment_model_factory, machine, replicates=4)
    # Use real interruption persistence, isolated from the experiment and every machine.
    controller.machine_data_paths.metadata_root = tmp_path / "metadata"
    controller.machine_data_paths.metadata_root.mkdir()
    try:
        yield RackRun(controller, fake_serial_main, geometry=deepcopy(getattr(request, "param", None)))
    finally:
        machine._gripper_idle_timer.stop()


def deliver_status(board, status):
    """Stamp direct simulator reports when a test is exercising reader identity."""
    if isinstance(board.reader, mfr.SerialReader):
        board.reader.stamp_frame(status, "status")
    board.update_status(status)
    board.pump_send_queue()


def report_active_position(board, seq, position):
    """The second status half has XYZ and regulator activity, without depth."""
    active = _terminal(seq=seq, completed=seq, print_active=1, refuel_active=1, **position)
    active.pop("cmd_depth")
    deliver_status(board, active)


class RackRun:
    def __init__(self, controller, serial, *, geometry=None):
        self.controller = c = controller
        self.board = board = c.machine
        self.pending = c.machine_data_paths.metadata_root / "rack-transfer.pending"
        self.experiment = c.model.experiment_model
        self.mm = mm = c.model.machine_model
        self.wire = serial
        self.position = HOME.copy()
        self.last = 40
        self.dispatches = []
        self.grips = []
        self.receipts = []
        self.credits = []
        save = c._record_array_progress

        def progress(**values):
            result = save(**values)
            if result is not False:
                credit = (values["well_id"], values["stock_id"], values["target_droplets"])
                self.credits.append((credit, snapshot(self.experiment)))
            return result

        c._record_array_progress = progress

        # Keep the disposable plan's calibrated stock binding, but start
        # the actual exercise with a normal head in slot 1, gripper empty.
        binding = c.model.rack_model.gripper_printer_head
        stock = StockSolution(binding.get_stock_id(), "Water", 1.0, "x")
        stock.printing_mode = binding.get_printing_mode()
        self.head = PrinterHead(stock)
        self.head.printer_head_id = binding.printer_head_id
        self.head.current_volume = 20.0
        self.head.target_droplet_volume = 10.0
        if geometry is None:
            self.rack = RackModel(3, {
                "rack_position_Left": dict(SEAT, Y=3000),
                "rack_position_Right": dict(SEAT, Y=11000),
            })
        else:
            self.rack = RackModel(5, geometry["locations"])
            plate = c.model.well_plate
            plate.current_plate_data = geometry["plate"][0]
            plate.calibrations = plate.current_plate_data["calibrations"]
            plate.apply_calibration_data()
            c.model.location_model.get_boundaries = lambda: geometry["obstacles"]["boundaries"]
            c.model.location_model.get_obstacles = lambda: geometry["obstacles"]["obstacles"]
            from ConfigurationSafetyPolicy import (
                ConfigurationChangeGuard, load_configuration_change_policy, parse_safety_bounds,
            )
            c.configuration_safety_guard = ConfigurationChangeGuard(
                load_configuration_change_policy(), parse_safety_bounds(geometry["obstacles"]))
        c.model.rack_model = self.rack
        self.rack.update_slot_with_printer_head(0, self.head)
        self.rack.confirm_slot(0)
        if geometry is None:
            assert self.rack.get_slot_coordinates(0) == SEAT
        self.transfers = []
        self.rack.gripper_updated.connect(lambda: self.transfers.append(
            (self.last, self.position.copy(), self.rack.gripper_printer_head)))
        self.ui = SimpleNamespace(controller=c, model=c.model, rack_model=self.rack,
                                  update_all_slots=Mock(), popup_message_signal=Mock(),
                                  update_unassigned_printer_heads=Mock())
        self.click = RackBox.create_combined_button_callback(self.ui, 0)

        locations = geometry["locations"] if geometry else {"pause": dict(PARK, Z=10000), "camera": CAMERA}
        c.model.location_model.get_location_dict.side_effect = lambda name: locations.get(name.lower())
        c.saved_target_authorizer = Mock()
        c.saved_target_authorizer.authorize.return_value = SimpleNamespace(allowed=True)
        c._seq_state = "idle"
        c._seq_timer = Mock()
        c._sequence_builders = {SEQUENCE: c._seq_pickup_slot_imager_return}
        for name in ("sequence_started", "sequence_error", "sequence_completed",
                     "sequence_state_changed", "sequence_countdown_s"):
            setattr(c, name, Mock())

        # Use the app's status -> model -> retirement path so a late
        # gripper callback cannot be replaced by a test inventory update.
        c.expected_location = mm.current_location = "Home"
        c.expected_position = HOME.copy()
        mm.update_reported_position(HOME)
        c.model.update_state = Model.update_state.__get__(c.model)
        c.model.droplet_camera_model = Mock()
        c.model.machine_state_updated = Mock()
        board.status_updated.connect(lambda status: c.handle_status_update(status))
        mm.command_numbers_updated.connect(lambda: c.update_command_numbers())
        board.command_queue.commands_completed.connect(lambda: c._begin_position_reconciliation())
        board.command_queue.commands_completed.connect(lambda: c._on_commands_completed_for_sequence())
        board.gripper_open.connect(mm.open_gripper)
        board.gripper_closed.connect(mm.close_gripper)
        board.error_occurred.connect(lambda message: c.handle_error(message))
        board.ser = serial
        board._write_frame = mfr.Machine._write_frame.__get__(board)
        send = serial.write

        def capture(frame):
            if frame[2] == mfr.CMD_MAP["DISPENSE"]:
                self.dispatches.append((bytes(frame), snapshot(self.experiment)))
            return send(frame)

        serial.write = capture
        self.report()
        assert c._array_recovery_boundary()

    @property
    def queue(self):
        return self.board.command_queue.queue

    @property
    def sent(self):
        return [mfr.CMD_NAME_BY_CODE[frame[2]].upper() for frame in self.wire.writes]

    def sequence(self):
        tab = SimpleNamespace(controller=self.controller, delay_spin=Mock(), pickup_slot_spin=Mock())
        tab.delay_spin.value.return_value = 0
        tab.pickup_slot_spin.value.return_value = 1
        PreprogrammedSequencesTab._run_pickup_sequence(tab)

    def report(self, receipt=None, *, completed=None, **fields):
        status = _terminal(receipt, seq=self.last, completed=self.last if completed is None else completed,
                           **self.position, __host_rx_monotonic_ns=time.monotonic_ns(), **fields)
        deliver_status(self.board, status)

    def retire(self, *, pause=False, duplicate=False):
        cmd = self.queue[0]
        assert cmd.status in ("Sent", "Accepted") and cmd.frame in self.wire.writes
        assert cmd.command_number == self.last + 1
        kind = cmd.command_type
        if cmd.status == "Sent":
            self.board._on_queue_ack(cmd.command_number, {"ack_result": "accepted"})
        if pause:
            assert self.controller.pause_commands()
        self.last = cmd.command_number
        receipt = None
        if kind == "HOME_Z":
            self.position["Z"] = HOME["Z"]
        elif kind == "HOME_XY":
            self.position.update(X=HOME["X"], Y=HOME["Y"])
        elif kind == "ABSOLUTE_XY":
            self.position.update(X=cmd.param1, Y=cmd.param2)
        elif kind == "ABSOLUTE_Z":
            self.position.update(Z=cmd.param2)
        elif kind in ("OPEN_GRIPPER", "CLOSE_GRIPPER"):
            self.grips.append((kind, self.position.copy()))
        elif kind == "DISPENSE":
            receipt = _outcome(seq=self.last)
            self.receipts.append(receipt)
        for _ in range(2 if duplicate else 1):
            self.report(receipt, Transport_paused=int(pause), Pause_watermark_reached=0)
        return kind

    def drain(self):
        for _ in range(50):
            if not self.queue:
                break
            self.retire()
        assert not self.queue and self.board.check_if_all_completed()
        self.report()
        assert not self.queue

    def inventory(self, loaded):
        rack = self.rack
        slot = None if loaded else self.head
        grip = self.head if loaded else None
        assert rack.slots[0].printer_head is rack.expected_slot_printer_heads[0] is slot
        assert rack.gripper_printer_head is rack.expected_gripper_printer_head is grip
        assert rack.gripper_slot_number == rack.expected_gripper_slot_number == (0 if loaded else None)
        assert rack.slots[0].locked == loaded
