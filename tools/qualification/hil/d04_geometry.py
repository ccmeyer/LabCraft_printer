"""Read-only D04 geometry preparation. All inputs are external inventory snapshots."""

from dataclasses import dataclass
import re

from .batch import require
from .d04 import HOME_XYZ, PLATE, WELLS

SLOTS = 5
SOURCES = ("Locations.json", "Plates.json", "Obstacles.json")
CORNERS = ("top_left", "top_right", "bottom_right", "bottom_left")


def _xyz(point):
    require(isinstance(point, dict) and set(point) == set("XYZ")
            and all(type(v) is int for v in point.values()), "Expected integral XYZ")
    return tuple(point[k] for k in "XYZ")


@dataclass(frozen=True)
class Geometry:
    machine_uuid: str
    store_id: str
    configuration: tuple
    anchors: tuple
    slot: tuple
    pause: tuple
    corners: tuple
    targets: tuple
    travel: str

    def compare(self, controller, route):
        """Check the model used by the app before releasing each simulated phase."""
        self.check_model(controller)
        require(route.seat == self.slot and route.plate.plate == PLATE
                and route.plate.approach[-1] == self.pause and route.plate.targets == self.targets
                and route.home == HOME_XYZ, "Route differs from inventory")

    def check_model(self, controller):
        """Revalidate calibration and travel before opening the transport, then at handoffs."""
        from MachineDataVerification import canonical_value_sha256

        model = controller.model
        rack, plate = model.rack_model, model.well_plate
        locations = model.location_model
        require(rack.get_num_slots() == SLOTS and rack.calibration_applied
                and tuple(_xyz(rack.calibrations[k]) for k in ("rack_position_Left", "rack_position_Right"))
                == self.anchors and _xyz(rack.get_slot_coordinates(0)) == self.slot,
                "Rack calibration differs from inventory")
        require(plate.check_calibration_applied() and plate.get_current_plate_name() == PLATE
                and plate.get_plate_dimensions() == (16, 24)
                and tuple(_xyz(plate.calibrations[k]) for k in CORNERS) == self.corners
                and _xyz(locations.get_location_dict("pause")) == self.pause
                and all(_xyz(controller._get_normalized_array_well_coordinates(plate.get_well(name))) == point
                        for name, point in self.targets),
                "Plate or approach differs from inventory")
        require(self.travel == canonical_value_sha256(dict(boundaries=locations.get_boundaries(),
                                                           obstacles=locations.get_obstacles())),
                "Travel configuration differs from inventory")


def review(inventory, history, status):
    """Compare two captures against the configured store in the matched Status report.

    This is an offline consistency check. The live application must revalidate
    the configuration and decide every saved-target request independently.
    """
    from ConfigurationSafetyPolicy import parse_safety_bounds
    from MachineDataTransactions import CURRENT_VERIFIED_STATES
    from MachineDataVerification import canonical_value_sha256
    from Model import RackModel, WellPlate

    pi = status["pi"]
    data = pi["development_machine_data"]
    store = data["selected"]
    config = pi["workflow_config"]
    development = pi["development_worktree"]
    local = status["local"]
    require(status["action"] == "status" and not status["blockers"]
            and local["clean"] is True and local["head_reachable_from_upstream"] is True
            and local["head"] == development["head"]
            and all(development[k] is True for k in ("clean", "detached", "registered"))
            and data["selection_source"] == "configured" and config["valid"] is True
            and store["valid"] is True and config["payload"]["development_machine_data_root"] == store["path"]
            and config["payload"]["development_store_id"] == store["store_id"]
            and config["payload"]["machine_id"] == store["machine_id"] == "LC-001",
            "Unverified development binding")
    require(inventory["source"] == "development" and inventory["pending"] is False
            and all(inventory[k] == history[k] == store[k] for k in ("machine_id", "machine_uuid", "store_id")),
            "Wrong inventory identity or unresolved rack transfer")
    hashes = inventory["hashes"]
    require(hashes == history["hashes"] and all(re.fullmatch("[0-9a-f]{64}", hashes[k]) for k in SOURCES),
            "Configuration changed between reads")
    locations = inventory["locations"]
    require(len(inventory["plate"]) == 1, "Expected one shallow plate calibration")
    plate = inventory["plate"][0]
    require(plate["name"] == PLATE and plate["rows"] == 16 and plate["columns"] == 24
            and plate["default"] is True and type(plate["spacing"]) in (int, float) and plate["spacing"] > 0,
            "Review selected plate")
    corners = plate["calibrations"]
    # WellPlate.get_coords currently uses insertion order for the XY transform.
    require(set(corners) == set(CORNERS) and all(tuple(corners[k]) == tuple("XYZ") for k in CORNERS),
            "Review plate corner axes")
    anchors = {k: locations["rack_position_" + k] for k in ("Left", "Right")}
    for key, value in (("rack:primary", anchors), ("plate:" + PLATE, corners),
                       ("location:pause", locations["pause"]), ("location:home", locations["home"])):
        row = history["targets"][key]
        source = "Plates.json" if key.startswith("plate:") else "Locations.json"
        require(row["verified"] is True and row["state"] in CURRENT_VERIFIED_STATES
                and row["kind"] == key.split(":")[0] and row["source"] == "config/" + source
                and row["source_file_sha256"] == hashes[source]
                and row["value_sha256"] == canonical_value_sha256(value), f"Unverified target {key}")

    bounds = parse_safety_bounds(inventory["obstacles"])
    for point in (*locations.values(), *corners.values()):
        _xyz(point)
        bounds.require_endpoint(point)
    bounds.require_endpoint(dict(zip("XYZ", HOME_XYZ)))
    require(_xyz(locations["home"]) == (500, 500, 500) and anchors["Left"] != anchors["Right"],
            "Review Home or rack anchors")
    rack = RackModel(SLOTS, locations)
    slot = _xyz(bounds.require_endpoint(rack.get_slot_coordinates(0)))
    # No machine-data path or persistent configuration is supplied to the model.
    grid = WellPlate([plate], None)
    targets = tuple((k, _xyz(bounds.require_endpoint(grid.get_well(k).get_coordinates()))) for k in WELLS)
    require(len({v[:2] for _, v in targets}) == len(WELLS), "Overlapping wells")
    return Geometry(store["machine_uuid"], store["store_id"], tuple(hashes[k] for k in SOURCES),
                    tuple(map(_xyz, anchors.values())), slot, _xyz(locations["pause"]),
                    tuple(_xyz(corners[k]) for k in CORNERS), targets,
                    canonical_value_sha256(inventory["obstacles"]))
