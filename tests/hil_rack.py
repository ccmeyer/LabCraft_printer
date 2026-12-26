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
from View import RackBox
from rack_transfer_helpers import (
    HOME, PARK, SEAT, install_rack, run_pickup_sequence, update_position, wire_rack_controller,
)
from test_array_positioning import build_launch
from test_regulator_motion_recovery import _outcome, _terminal, machine
from tools.qualification.hil.array_observer import snapshot


@pytest.fixture
def rack_run(experiment_model_factory, machine, fake_serial_main, tmp_path, request):
    controller = build_launch(experiment_model_factory, machine, replicates=4)
    return capture_rack(controller, fake_serial_main, tmp_path, request)


def capture_rack(controller, fake_serial_main, tmp_path, request):
    # Use real interruption persistence, isolated from the experiment and every machine.
    controller.machine_data_paths.metadata_root = tmp_path / "metadata"
    controller.machine_data_paths.metadata_root.mkdir()
    request.addfinalizer(controller.machine._gripper_idle_timer.stop)
    return RackRun(controller, fake_serial_main, geometry=deepcopy(getattr(request, "param", None)))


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
        self.mm = c.model.machine_model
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

        if geometry is not None:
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
        self.rack, self.head, self.ui = install_rack(c, geometry=geometry)
        self.head.target_droplet_volume = 10.0
        self.transfers = []
        self.rack.gripper_updated.connect(lambda: self.transfers.append(
            (self.last, self.position.copy(), self.rack.gripper_printer_head)))
        self.click = RackBox.create_combined_button_callback(self.ui, 0)

        c.saved_target_authorizer = Mock()
        c.saved_target_authorizer.authorize.return_value = SimpleNamespace(allowed=True)
        wire_rack_controller(c, serial)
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

    def tracked_dispatches(self):
        """Pair captured commands and terminal replies with the saved credits."""
        from tools.qualification.hil.tracked import Dispatch

        return [(frame, Dispatch(before, after, (raw,), (credit,), 0))
                for (frame, before), raw, (credit, after) in
                zip(self.dispatches, self.receipts, self.credits, strict=True)]

    def sequence(self):
        run_pickup_sequence(self.controller)

    def report(self, receipt=None, *, completed=None, **fields):
        fields.setdefault("session", self.board._regulator_session)
        status = _terminal(receipt, seq=self.last, completed=self.last if completed is None else completed,
                           **self.position, __host_rx_monotonic_ns=time.monotonic_ns(), **fields)
        deliver_status(self.board, status)

    def retire(self, *, pause=False, duplicate=False, watermark=False):
        cmd = self.queue[0]
        assert cmd.status in ("Sent", "Accepted", "Executing") and cmd.frame in self.wire.writes
        assert cmd.command_number == self.last + 1
        kind = cmd.command_type
        if cmd.status == "Sent":
            self.board._on_queue_ack(cmd.command_number, {"ack_result": "accepted"})
        if pause:
            assert self.controller.pause_commands()
        self.last = cmd.command_number
        receipt = None
        update_position(self.position, cmd)
        if kind in ("OPEN_GRIPPER", "CLOSE_GRIPPER"):
            self.grips.append((kind, self.position.copy()))
        elif kind == "DISPENSE":
            count = cmd.param1
            receipt = _outcome(session=self.board._regulator_session, seq=self.last,
                               requested=count, counts=(count,) * 4)
            self.receipts.append(receipt)
        for _ in range(2 if duplicate else 1):
            self.report(receipt, Transport_paused=int(pause or watermark), Pause_watermark_reached=int(watermark))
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
