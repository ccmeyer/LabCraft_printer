"""Offline review of the water fixture using a disposable application model.

No connection, command, configuration write or admission. Coordinates here
are model predictions. They cannot establish physical clearance.
"""

from dataclasses import dataclass
from math import isfinite

from .array_observer import snapshot
from .array_replay import validate_layout
from .batch import require


@dataclass(frozen=True)
class Preview:
    plan_id: str
    revision: int
    plate: str
    stock: str
    head: str
    calibration: str
    origin: tuple[int, int, int]
    approach: tuple[tuple[int, int, int], ...]
    targets: tuple[tuple[str, tuple[int, int, int]], ...]
    mapped: tuple[tuple[str, tuple[int, int, int]], ...]
    moves: tuple[tuple[str, tuple[int, ...]], ...]

    @property
    def parking(self):
        return self.approach[-1], self.approach[-2]

    @property
    def fixed_height(self):
        return len({xyz[2] for _, xyz in self.targets}) == 1


# Water - droplet as sent by Machine.convert_to_raw_pressure. The
# reported model converts integer counts back to four decimal places.
WATER_COUNTS = (2162, 1900)
WATER_REPORTED = tuple(round((v - 1638) / 13107 * 15, 4) for v in WATER_COUNTS)


def water_preset(profile):
    require((profile["id"], profile["material"], profile["mode"]) ==
            ("water_droplet", "water", "droplet"), "Expected the Water - droplet preset")
    requested = (profile["print_pressure"], profile["refuel_pressure"],
                 profile["print_pulse_width"], profile["refuel_pulse_width"])
    require(requested == (0.6, 0.3, 1300, 3000), "Review changed Water - droplet settings or requested rate")
    return requested


def water_settings(controller, profile):
    mm = controller.model.machine_model
    requested = water_preset(profile)
    targets = (mm.get_target_print_pressure(), mm.get_target_refuel_pressure(),
               mm.get_print_pulse_width(), mm.get_refuel_pulse_width())
    require(targets in (requested, (*WATER_REPORTED, 1300, 3000))
            and mm.get_dispense_frequency_hz() == mm.get_reported_dispense_frequency_hz() == 20,
            "Review changed Water - droplet settings or requested rate")
    require(mm.regulating_print_pressure and mm.regulating_refuel_pressure
            and isfinite(mm.get_current_print_pressure())
            and isfinite(mm.get_current_refuel_pressure()), "Missing regulator observations")


def _settings(controller, profile):
    water_settings(controller, profile)
    imaging = controller.get_print_array_imaging_calibration_preflight()
    require(imaging["ok"] and imaging["record"], "Applied imaging calibration required")
    check = controller.get_print_array_refuel_check_preflight()
    require(check["ok"] and check["code"] == "not_required", "Expected droplet refuel preflight")
    return imaging["record"]


def leg(controller, bounds, origin, point):
    """Predict one absolute move and check each intermediate endpoint."""
    from MotionPositionContract import canonicalize_position

    position = dict(zip("XYZ", origin))
    requested = bounds.validate_endpoint(dict(zip("XYZ", point)))
    end = canonicalize_position(position, requested)["canonical_position"]
    moves = []
    # Up before XY, down after XY. Include wells for which the application
    # normally trusts the calibrated plate.
    for axes in (("Z", "XY") if end["Z"] < position["Z"] else ("XY", "Z")):
        if all(position[k] == end[k] for k in axes):
            continue
        next_point = dict(position, **{k: end[k] for k in axes})
        bounds.validate_endpoint(next_point)
        require(not controller.check_collision(position, next_point),
                "Review route against configured bounds and obstacles")
        moves.append((axes, tuple(end[k] for k in axes)))
        position = next_point
    return tuple(end[k] for k in "XYZ"), tuple(moves)


def _route(controller, bounds, origin, approach, targets):
    moves, mapped = [], []
    route = [(None, p) for p in approach] + list(targets) + [(None, p) for p in reversed(approach[-2:])]
    for well, point in route:
        origin, steps = leg(controller, bounds, origin, point)
        moves.extend(steps)
        if well:
            mapped.append((well, origin))
    require(len({p[:2] for _, p in mapped}) == 4, "Wells overlap after coordinate rounding")
    return tuple(mapped), tuple(moves)


def preview(controller, profile, bounds):
    """Describe a standard plate entry, one fresh stock and normal park.

    Pass the selected preset and an independent ConfigurationChangeGuard.
    This deliberately doesn't prepare a pass or populate the Controller's
    pending print authorization. The normal app must still check everything.
    """
    model = controller.model
    em = model.experiment_model
    model.require_array_projection()
    head = model.rack_model.get_gripper_printer_head()
    require(model.rack_model.get_gripper_info() is not None and head is not None
            and head.get_printing_mode() == "droplet", "Expected a loaded droplet head")
    require(controller.machine.supports_dispense_results is True
            and controller._array_recovery_boundary() is not None and not em.has_interrupted_dispense()
            and controller.get_loaded_array_control_state()["state"] == "not_started",
            "Expected a fresh tracked array")
    record = _settings(controller, profile)
    # A seated, balance or unknown origin needs its own route review.
    location = str(controller.expected_location).strip().lower()
    require(location == "home" or location.startswith("slot-"), "Review alternate entry route")
    origin = bounds.validate_endpoint(controller.expected_position)
    require(bounds.validate_endpoint(model.machine_model.get_current_position_dict()) == origin, "Origin mismatch")
    result = project(controller, head, bounds, tuple(origin[k] for k in "XYZ"))
    require((result.stock, result.head, result.calibration) ==
            (record["stock_id"], record["printer_head_id"], record["record_id"]),
            "Stock, head or calibration binding changed")
    return result


def project(controller, head, bounds, origin):
    """Predict the geometry without claiming the head is loaded or preflights passed."""
    from Controller import (ARRAY_GENTLE_ACCEL_ENABLED, ARRAY_PAUSE_DEPARTURE_SETTLE_MS,
                            ARRAY_ROW_START_OVERSHOOT_STEPS, PLATE_DOCK_SAFE_Z, PLATE_DOCK_X_OFFSET)

    model = controller.model
    em = model.experiment_model
    stock = head.get_stock_id()
    require(model.well_plate.check_calibration_applied(), "Missing plate calibration")
    require(not getattr(controller, "_array_gentle_accel_enabled", ARRAY_GENTLE_ACCEL_ENABLED)
            and getattr(controller, "_array_row_start_overshoot_steps", ARRAY_ROW_START_OVERSHOOT_STEPS) == 0
            and getattr(controller, "_array_pause_departure_settle_ms", ARRAY_PAUSE_DEPARTURE_SETTLE_MS) == 200,
            "Review changed acceleration, row entry or settle settings")

    def point(raw):
        normalized = bounds.validate_endpoint(raw)
        return tuple(normalized[axis] for axis in "XYZ")

    wells = controller._get_array_remaining_wells(stock)
    targets = tuple((w.well_id, point(controller._get_normalized_array_well_coordinates(w))) for w in wells)
    plan = validate_layout(snapshot(em), targets, stock)
    require(plan == em.get_execution_plan_snapshot() and plan.state.value in {"prepared", "active"}
            and plan.plate.name == model.well_plate.get_current_plate_name()
            and all(w.get_remaining_droplets(stock) == w.get_target_droplets(stock) == 10 for w in wells),
            "Runtime projection differs from the fresh saved plan")
    binding = next(s for s in plan.stocks if s.stock_id == stock)
    require(binding.printing_mode == "droplet" and binding.printer_head_id
            and binding.printer_head_id == head.printer_head_id and binding.calibration_record_key,
            "Stock, head or calibration binding changed")
    x, y, z = pause = point(model.location_model.get_location_dict("pause"))
    approach = (point(dict(X=origin[0], Y=origin[1], Z=PLATE_DOCK_SAFE_Z)),
                point(dict(X=x + PLATE_DOCK_X_OFFSET, Y=y, Z=PLATE_DOCK_SAFE_Z)),
                point(dict(X=x, Y=y, Z=PLATE_DOCK_SAFE_Z)),
                point(dict(X=x, Y=y, Z=z - 5000)), pause)
    if approach[0] == origin:
        approach = approach[1:]
    mapped, moves = _route(controller, bounds, origin, approach, targets)
    return Preview(plan.plan_id, plan.plan_revision, plan.plate.name, stock, binding.printer_head_id,
                   binding.calibration_record_key, origin, approach, targets, mapped, moves)
