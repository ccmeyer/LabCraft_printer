"""HIL-10A. Invented, sloped geometry. No LC-001 data, network or hardware."""

from time import monotonic_ns

import pytest

import Machine_FreeRTOS as mcu
from MachineDataVerification import canonical_value_sha256
from hil_rack import machine, rack_run
from test_hil_array_fixture import profile
from test_hil_d04 import Peer, rehearse
from tools.qualification.hil import array_observer as obs, d04, d04_geometry, d04_replay


def inputs():
    # The odd seat and four sloping wells exercise both directions of
    # truncation. Coordinates are deliberately independent of the machine.
    locations = dict(home=dict.fromkeys("XYZ", 500), pause=dict(X=16000, Y=1500, Z=10000),
                     rack_position_Left=dict(X=5001, Y=3000, Z=8001),
                     rack_position_Right=dict(X=5001, Y=15000, Z=8001))
    plate = dict(name=d04.PLATE, rows=16, columns=24, spacing=10, default=True, calibrations={
        side: dict(X=x, Y=y, Z=z) for side, x, y, z in (
            ("top_left", 9000, 2000, 10000), ("top_right", 9000, 13000, 10000),
            ("bottom_left", 2000, 2000, 9982), ("bottom_right", 2000, 13000, 9982))})
    travel = dict(boundaries=dict(min=dict.fromkeys("XYZ", 0), max=dict.fromkeys("XYZ", 20000)),
                  obstacles=[])
    hashes = {key: canonical_value_sha256(document) for key, document in
              zip(d04_geometry.SOURCES, (locations, [plate], travel), strict=True)}
    identity = dict(machine_uuid="mock-machine", machine_id="LC-001", store_id="mock-store")
    inventory = dict(**identity, source="development", pending=False, locations=locations,
                     plate=[plate], obstacles=travel, hashes=hashes)
    history = dict(**identity, hashes=hashes.copy(), targets={})
    values = {"location:home": locations["home"], "location:pause": locations["pause"],
              "rack:primary": {k: locations["rack_position_" + k] for k in ("Left", "Right")},
              "plate:" + d04.PLATE: plate["calibrations"]}
    for key, value in values.items():
        source = "Plates.json" if key.startswith("plate:") else "Locations.json"
        history["targets"][key] = dict(verified=True, state="operator_verified", kind=key.split(":")[0],
                                       value_sha256=canonical_value_sha256(value), source="config/" + source,
                                       source_file_sha256=hashes[source])
    payload = dict(machine_id="LC-001", development_store_id=identity["store_id"],
                   development_machine_data_root="/mock-development")
    pi = dict(development_worktree=dict(clean=True, registered=True, detached=True, head="mock"),
              development_machine_data=dict(selection_source="configured",
                                            selected=dict(**identity, valid=True, path="/mock-development")),
              workflow_config=dict(valid=True, payload=payload))
    status = dict(action="status", blockers=[], pi=pi,
                  local=dict(clean=True, head="mock", head_reachable_from_upstream=True))
    return inventory, history, status


@pytest.mark.parametrize("case", ["blocked", "discovered", "revision", "store", "machine", "file", "pending", "missing",
                                  "changed", "revoked", "source", "axes", "other_plate", "bounds"])
def test_reject_unbound_geometry(case):
    data, history, status = inputs()
    rack = history["targets"]["rack:primary"]
    if case == "blocked":
        status["blockers"].append("blocked")
    if case == "discovered":
        status["pi"]["development_machine_data"]["selection_source"] = "discovered"
    if case == "revision":
        status["local"]["head"] = "other"
    if case == "store":
        data["store_id"] = "other"
    if case == "machine":
        history["machine_uuid"] = "other"
    if case == "file":
        data["hashes"]["Obstacles.json"] = "b" * 64
    if case == "pending":
        data["pending"] = True
    if case == "missing":
        data["plate"] = []
    if case == "changed":
        data["locations"]["rack_position_Left"]["X"] += 1
    if case == "revoked":
        rack["state"] = "revoked_pending_verification"
    if case == "source":
        rack["source_file_sha256"] = "c" * 64
    if case == "axes":
        p = data["plate"][0]["calibrations"]["top_left"]
        p["X"] = p.pop("X")
    if case == "other_plate":
        data["plate"][0]["default"] = False
    if case == "bounds":
        data["obstacles"]["boundaries"]["max"]["X"] = 7000
    with pytest.raises(ValueError):
        d04_geometry.review(data, history, status)


def test_home_backoff_must_fit_travel_even_when_saved_waypoint_fits():
    data, history, status = inputs()
    data["obstacles"]["boundaries"]["min"]["X"] = 300
    digest = canonical_value_sha256(data["obstacles"])
    data["hashes"]["Obstacles.json"] = history["hashes"]["Obstacles.json"] = digest
    with pytest.raises(ValueError, match="X=250"):
        d04_geometry.review(data, history, status)


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
def test_rounded_slot_and_sloped_plate(rack_run, profile, tmp_path, qtbot, experiment_model_factory):
    run = rack_run
    reviewed = d04_geometry.review(*inputs())
    route, events, reopened = rehearse(run, profile, run.controller.configuration_safety_guard,
                                       tmp_path, qtbot, experiment_model_factory, geometry=reviewed)
    result = d04_replay.assess(route, events, reopened)
    assert not result["admitted"] and not result["physical_qualification"]
    assert route.seat == (5001, 5000, 8001) and route.seated == (5002, 5000, 8000)
    seat = dict(zip("XYZ", route.seated))
    assert run.transfers == [(45, seat, run.head), (73, seat, None)]
    assert route.plate.origin == (8000, 5000, 8000)
    assert route.returning[2] == ("ABSOLUTE_XY", 8002, 5000, 30000)
    assert [xyz[2] for _, xyz in route.plate.mapped] == [10000, 10000, 9998, 9998]
    assert [row["sequence"] for row in result["printing"]["wells"]] == [56, 58, 61, 63]
    assert len(route.commands) == 35 and result["printing"]["between_wells"]
    assert reopened.decode()[0].state.value == "completed"


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
@pytest.mark.parametrize("fault", ["reader", "session", "stale", "missing", "command", "travel", "ack",
                                   "paused", "pressure", "slot", "calibration"])
def test_collector_latches_failure_before_pickup(rack_run, fault, profile):
    run = rack_run
    trace = obs.Observer()
    peer = Peer(run, profile, run.controller.configuration_safety_guard, None, trace,
                d04_geometry.review(*inputs()))
    peer.status()
    collector = peer.capture
    first = mcu.build_frame(mcu.CMD_MAP["OPEN_GRIPPER"], 41, p1=0, p2=0, p3=0)
    action = lambda: collector.handoff("ready")
    if fault == "reader":
        run.board.reader = None
    if fault == "session":
        run.board._regulator_session += 1
    if fault == "stale":
        seq, _, xyz = collector.idle[False]
        collector.idle[False] = (seq, monotonic_ns() - 3_000_000_000, xyz)
    if fault == "missing":
        del collector.idle[True]
    if fault == "travel":
        run.controller.model.location_model.get_obstacles = lambda: [dict(corner1=dict.fromkeys("XYZ", 0),
                                                                          corner2=dict.fromkeys("XYZ", 5))]
    if fault == "slot":
        run.rack.calibrations["rack_position_Left"]["X"] += 10
    if fault == "calibration":
        run.controller.model.well_plate.calibrations["bottom_right"]["Z"] -= 1
    if fault in ("command", "paused", "ack", "pressure"):
        collector.handoff("ready")
        if fault == "command":
            action = lambda: collector.before_write(first[:-1])
        elif fault == "paused":
            # Unexpected Pause now stops on delivery, before a write is attempted.
            with pytest.raises(ValueError, match="Pause outside B1"):
                peer.status(paused=True)
            action = lambda: collector.before_write(first)
        elif fault == "ack":
            from test_recovery_reader_boundaries import _ack
            action = lambda: peer.feed(_ack(mcu.CMD_QUEUE_ACK, 41))
        else:
            frame = dict(Regulator_motion=dict(session=123, fault_id=0), Pause_watermark_reached=0,
                         Transport_paused=0, cmd_depth=0, Pressure_P=6007, Pressure_R=1900, Tar_print=2162,
                         Tar_refuel=1900, Print_width=1300, Refuel_width=3000, Disp_freq=20)
            peer.reader.stamp_frame(frame, "status")
            action = lambda: collector.delivery(frame)
    with pytest.raises(ValueError):
        action()
    assert collector.failure and trace.events[-1].kind == "error"
    with pytest.raises(ValueError, match="collection stopped"):
        collector.before_write(first)
    assert not peer.port.writes and not run.pending.exists() and not run.queue


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
@pytest.mark.parametrize("fault", ["well", "rack", "obstacle", "pending", "incomplete", "operator"])
def test_stop_after_pickup(rack_run, fault, profile):
    run = rack_run
    model = run.controller.model
    peer = Peer(run, profile, run.controller.configuration_safety_guard, None, obs.Observer(),
                d04_geometry.review(*inputs()))
    peer.handoff("ready")
    peer.pickup()
    peer.drain(None)
    peer.status()
    run.inventory(True)
    assert len(peer.port.writes) == 6
    if fault == "well":
        model.well_plate.get_well("B1").assign_coordinates(9000, 2300, 10000)
    if fault == "rack":
        run.rack.calibrations["rack_position_Right"]["Y"] += 1
    if fault == "obstacle":
        model.location_model.get_boundaries()["max"]["Y"] += 1
    if fault == "pending":
        # No physical file or recovery operation. Exercise the refusal.
        run.controller.rack_recovery_required = lambda: True
    if fault == "operator":
        peer.capture.stop("Clearance uncertain")
        peer.capture.stop("Do not overwrite the original observation")
        assert peer.capture.failure == "Clearance uncertain"
    if fault == "incomplete":
        peer.capture.idle.clear()
    with pytest.raises(ValueError):
        peer.capture.handoff("loaded")
    with pytest.raises(ValueError, match="collection stopped"):
        peer.capture.before_write(mcu.build_frame(mcu.CMD_MAP["CLOSE_GRIPPER"], 47, p1=0, p2=0, p3=0))
    assert len(peer.port.writes) == 6 and not run.queue and not run.credits
    run.inventory(True)
