"""Offline D04 water round trip. Pure projection and byte checks, no device API."""

from dataclasses import dataclass

from .array_fixture import Preview, WATER_COUNTS, leg, preview, project, water_settings
from .array_observer import Recipe, finish_history, snapshot
from .batch import require

PLATE = "shallow-384_well_plate"
WELLS = ("A1", "B1", "C1", "D1")
# The fixed D04 Home requests 1000 per axis. The final backoff is one quarter.
# The separate calibrated "home" waypoint is never commanded during startup.
HOME_XYZ = (250, 250, 250)
OPEN = ("OPEN_GRIPPER", 0, 0, 0)
CLOSE = ("CLOSE_GRIPPER", 0, 0, 0)


@dataclass(frozen=True)
class Route:
    recipe: Recipe
    frontier: int
    plate: Preview
    home: tuple
    seat: tuple
    withdrawn: tuple
    pickup: tuple
    printing: tuple
    returning: tuple

    @property
    def commands(self):
        return self.pickup + self.printing + self.returning

    def endpoints(self):
        """Expected position at each fully retired sequence, including the idle entry."""
        x, y, z = self.home
        yield self.home
        for code, a, b, _ in self.commands:
            if code == "ABSOLUTE_XY":
                x, y = a, b
            elif code == "ABSOLUTE_Z":
                z = b
            yield x, y, z

    @property
    def seated(self):
        # The final command before pickup Close is the move into the seat.
        return tuple(self.endpoints())[len(self.pickup) - 2]

    @property
    def boundaries(self):
        start = len(self.pickup)
        parked = start + len(self.printing)
        return {0: ("ready", self.home), start: ("loaded", self.plate.origin),
                parked: ("parked", tuple(self.endpoints())[parked]),
                len(self.commands): ("returned", self.withdrawn)}


def _xyz(point):
    return tuple(point[k] for k in "XYZ")


def check_fixture(controller):
    model = controller.model
    model.require_array_projection()
    rack = model.rack_model
    slot = rack.slots[0]
    head = slot.printer_head
    require(slot.confirmed and not slot.locked and head is not None and not head.is_calibration_chip()
            and rack.expected_slot_printer_heads[0] is head and rack.expected_gripper_printer_head is None
            and head.get_reagent_name() == "Water" and head.get_printing_mode() == "droplet"
            and rack.gripper_printer_head is None and not controller.rack_recovery_required()
            and all(s.printer_head is None or s.printer_head.printer_head_id != head.printer_head_id
                    for s in rack.slots[1:]),
            "Expected confirmed slot 1 Water head and empty gripper")
    require(model.well_plate.get_current_plate_name() == PLATE, "Expected shallow 384-well plate")
    return head


def plan(controller, profile, bounds, generation, hello):
    """Freeze the disposable model's slot, travel and saved plan before pickup."""
    head = check_fixture(controller)
    water_settings(controller, profile)
    model = controller.model
    mm = model.machine_model
    home = _xyz(bounds.validate_endpoint(controller.expected_position))
    boundary = controller._array_recovery_boundary()
    require(str(controller.expected_location).lower() == "home" and mm.motors_are_homed()
            and home == HOME_XYZ == _xyz(mm.get_current_position_dict()) and mm.motors_are_enabled()
            and boundary is not None and not controller._rack_in_use(), "Expected idle Home")
    (session, frontier), _epoch = boundary
    require(generation and all(type(n) is int and 0 < n < 2**32 for n in (session, hello))
            and type(frontier) is int and 0 <= frontier < 2**32, "Missing D04 identity")
    plate, seat, position, pickup, printing, returning = project_path(controller, head, bounds, home, session)
    require(frontier + len(pickup) + len(printing) + len(returning) < 2**32, "Review sequence wrap")
    recipe = Recipe(snapshot(model.experiment_model), plate.mapped, plate.stock, session, generation, hello)
    return Route(recipe, frontier, plate, home, seat, position, pickup, printing, returning)


def project_path(controller, head, bounds, home, session=None):
    """Review endpoint rounding before a connection. Only plan() binds commands to a session."""
    from Controller import PLATE_DOCK_SAFE_Z, PLATE_DOCK_X_OFFSET

    rack = controller.model.rack_model
    seat = _xyz(bounds.validate_endpoint(rack.get_slot_coordinates(0)))
    x, y, z = seat
    outer, inner = (x + 9000, y, z), (x + 3000, y, z)
    position = home

    def move(point):
        nonlocal position
        position, steps = leg(controller, bounds, position, point)
        return tuple(("ABSOLUTE_XY", *values, 30000) if axes == "XY" else
                     ("ABSOLUTE_Z", 1, *values, 30000) for axes, values in steps)

    pickup = (OPEN, *move(outer), *move(seat))
    # Preserve the saved slot for authorization. Compare the actual
    # endpoints using the same displacement quantization as the MCU.
    seated = position
    pickup += (CLOSE, *move(inner))
    plate = project(controller, head, bounds, position)
    require(tuple(n for n, _ in plate.mapped) == WELLS, "Expected A1 through D1 in order")
    printing = [CLOSE]
    for point in plate.approach:
        printing.extend(move(point))
    printing.append(("ENABLE_PRINT_PROFILE", 1, 0, 0))
    for i, (_, point) in enumerate(plate.targets):
        printing.extend(move(point))
        require(position == plate.mapped[i][1], "Changed well projection")
        if not i:
            printing.append(("WAIT", 200, 0, 0))
        printing.append(("DISPENSE", 10, 20, session))
    printing.append(("DISABLE_PRINT_PROFILE", 0, 0, 0))
    for point in plate.parking:
        printing.extend(move(point))
    px, py, _ = position
    returning = (*move((px, py, PLATE_DOCK_SAFE_Z)),
                 *move((px + PLATE_DOCK_X_OFFSET, py, PLATE_DOCK_SAFE_Z)),
                 *move(inner), *move(seat))
    require(position == seated, "Different pickup and return seats after rounding")
    returning += (OPEN, *move(outer), CLOSE)
    return plate, seat, position, pickup, tuple(printing), returning


def observe_boundary(route, controller, profile, bounds, name):
    """Require final app state as well as wire evidence at each handoff."""
    model = controller.model
    rack = model.rack_model
    loaded = name in ("loaded", "parked")
    slot = rack.slots[0]
    head = rack.gripper_printer_head if loaded else slot.printer_head
    require(head and head.printer_head_id == route.plate.head and head.get_stock_id() == route.plate.stock
            and rack.expected_gripper_printer_head is rack.gripper_printer_head
            and rack.expected_slot_printer_heads[0] is slot.printer_head
            and head.get_reagent_name() == "Water" and slot.locked == loaded
            and (slot.printer_head if loaded else rack.gripper_printer_head) is None
            and rack.gripper_slot_number == (0 if loaded else None)
            and _xyz(rack.get_slot_coordinates(0)) == route.seat and not controller.rack_recovery_required()
            and not controller._rack_in_use() and controller.machine.check_if_all_completed()
            and controller.get_array_run_state() == "idle" and model.well_plate.get_current_plate_name() == PLATE,
            "Unverified head, rack or queue at handoff")
    if name == "loaded":
        require(preview(controller, profile, bounds) == route.plate, "Changed plate, route or calibration")
    position = _xyz(controller.expected_position)
    require(position == _xyz(model.machine_model.get_current_position_dict()), "Handoff position mismatch")
    return name, position, snapshot(model.experiment_model)


def water_status(row):
    """D04 uses positive regulation on both channels throughout this trace."""
    require(tuple(row.get(k) for k in ("Tar_print", "Tar_refuel", "Print_width", "Refuel_width", "Disp_freq"))
            == (*WATER_COUNTS, 1300, 3000, 20), "Changed Water telemetry")
    require(all(1200 <= row.get(k, 0) < 6007 for k in ("Pressure_P", "Pressure_R")),
            "Pressure outside non-vacuum envelope")


class Guard:
    """One-way check of predicted writes. Call before committing each simulated TX."""

    def __init__(self, route, first):
        require(first == route.frontier, "Unexpected idle sequence")
        self.route = route
        self.first = first
        self.index = 0
        self.control = 0
        self.samples = {}
        self.pending_b1 = None
        self.awaiting_position = False
        self.regulation_held = False
        self.endpoints = tuple(route.endpoints())
        self.open = False
        self.pause_at = [i + 1 for i, op in enumerate(route.commands) if op[0] == "DISPENSE"][1]

    def observe(self, row, rx):
        """Track both status halves at B1, separately from queue acceptance."""
        paused = row["Transport_paused"]
        depth = "cmd_depth" in row
        require(not paused or self.index == self.pause_at and self.control in (1, 2),
                "Pause outside B1")
        if not depth:
            active = row.get("print_active"), row.get("refuel_active")
            # Orchestrator pauses both regulators at the dispense boundary.
            require(active == (1, 1) or paused and active == (0, 0), "Regulation inactive")
            if active == (0, 0):
                self.regulation_held = True
            elif not paused and self.control == 2 and self.regulation_held:
                seq = self.first + self.pause_at
                require(row["Current_command"] == row["Last_accepted"] == seq
                        and tuple(row[k] for k in "XYZ") == self.route.plate.mapped[1][1],
                        "Wrong B1 restart position")
                self.regulation_held = False
        seq = self.first + self.index
        if not depth and all(row[k] == seq for k in
                             ("Current_command", "Last_completed", "Last_accepted", "Last_retired")):
            require(tuple(row[k] for k in "XYZ") == self.endpoints[self.index], "Wrong retired position")
            if "Dispense_result" in row:
                self.awaiting_position = False
        if self.index != self.pause_at or self.control == 2:
            return
        if (paused != self.control or row["Current_command"] != seq
                or row["Last_accepted"] != seq or row.get("cmd_depth", 0)):
            self.samples.clear()
            return
        if not depth:
            require(tuple(row[k] for k in "XYZ") == self.route.plate.mapped[1][1], "Wrong B1 position")
        retired = row["Last_retired"]
        if retired != seq - 1 or row["Last_completed"] != retired or "Dispense_result" in row:
            self.samples.clear()
            return
        if paused and not depth and active != (0, 0):
            self.samples.clear()
            return
        self.samples[depth] = rx

    def in_flight(self, now):
        return len(self.samples) == 2 and all(0 <= now - t < 2_500_000_000 for t in self.samples.values())

    def resume(self, now, saved, count):
        if count == 1:
            require(self.in_flight(now) and self.pending_b1 is not None and saved == self.pending_b1,
                    "Unverified pending B1 at Resume")
        else:
            require(count == 2, "Resume before B1 saved")

    def boundary(self, name, position):
        require(not self.open and self.route.boundaries.get(self.index) == (name, position),
                "Unexpected handoff or endpoint")
        self.open = name != "returned"

    def check(self, frame):
        import Machine_FreeRTOS as mcu

        require(self.open, "No verified handoff")
        if self.index == self.pause_at and self.control < 2:
            code = ("PAUSE", "RESUME")[self.control]
            require(frame == mcu.build_frame(mcu.CMD_MAP[code], 0, p1=0, p2=0, p3=0),
                    "Expected B1 Pause then Resume")
            if not self.control:
                self.samples.clear()
            self.control += 1
            return
        require(not self.regulation_held, "Next command before regulator restart")
        require(not self.awaiting_position, "Next command before verified dispense endpoint")
        code, a, b, c = self.route.commands[self.index]
        self.awaiting_position = code == "DISPENSE"
        expected = mcu.build_frame(mcu.CMD_MAP[code], self.first + self.index + 1, p1=a, p2=b, p3=c)
        require(frame == expected, f"Unexpected frame at {self.index + 1}, expected {code}")
        self.index += 1
        self.open = self.index not in self.route.boundaries


def run_offline(peer, history, wait):
    """One synthetic round trip, kept separate from the replay assertions.

    The mock link starts the busy lookup at the first dispense write and
    delivers the Pause request after B1 acceptance, before its retirement.
    No automatic retry, recovery, Home or return after a failed step.
    """
    history.start("idle")
    peer.status()
    wait()
    peer.handoff("ready")
    peer.pickup()
    peer.drain(wait)
    peer.handoff("loaded")
    peer.start_array()
    peer.drain(wait, pause_after=2)
    peer.handoff("parked")
    peer.return_head()
    peer.drain(wait)
    peer.handoff("returned")
    finish_history(history, wait)
