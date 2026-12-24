"""Exercise admitted-app observations against the normal window in simulation."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer

from ApplicationComposition import ApplicationComponents
from rack_transfer_helpers import rack_app
from test_hil_rack_array import WELLS, active_dispense, finish_water_in_app, loaded_water
from tools.virtual_workflows.array_status import snapshot


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize("rack_app", [3.0], indirect=True, ids=["qt"])
def test_inspect_status_across_immediate_pause(loaded_water, experiment_model_factory):
    water = loaded_water
    array = water.array
    ctx = array.context
    app = ApplicationComponents(ctx.model, ctx.machine, ctx.controller, ctx.view)
    ready = array.inspect_status()
    assert ready["text"] == "Start Array" and ready["enabled"] and ready["connected"]
    assert ready["homed"] and ready["motors_enabled"]
    assert ready["loaded_array"]["stock_id"] == water.stock
    assert ready["loaded_array"]["target_well_count"] == len(WELLS)

    array.start()
    current = active_dispense(array, "B1")
    assert array.inspect_status()["loaded_array"]["completed_well_count"] == 1
    array.choose_pause_action("Keep Paused")
    array.wait_until(lambda: current.status == "Completed", "B1 credit")

    # A passive status read must not process a queued callback or advance the pass.
    turn = []
    QTimer.singleShot(0, lambda: turn.append(True))
    held = array.inspect_status()
    assert held == json.loads(json.dumps(snapshot(app), allow_nan=False))
    assert not turn
    assert held["array_state"] == "running" and held["paused"] and held["transport_paused"]
    assert held["pause_button"]["enabled"] and held["pause_button"]["visible"]
    assert held["loaded_array"]["completed_well_count"] == 2
    assert held["loaded_array"]["remaining_droplets"] == 20

    array.choose_pause_action("Resume Entire Array")
    finish_water_in_app(water, experiment_model_factory, WELLS)
    done = array.inspect_status()
    assert turn and not done["paused"] and not done["transport_paused"]
    assert done["array_state"] == "idle" and done["loaded_array"]["state"] == "no_head"
    assert ready["loaded_array"]["completed_well_count"] == 0

    # Production may still be waiting for a fresh status pair after Resume.
    app.machine = SimpleNamespace(operator_pause_held=True)
    waiting = snapshot(app)
    assert waiting["operator_pause_held"] and not waiting["transport_paused"]

    # A disconnected model must not expose stale transport counters as current.
    water.controls.disconnect()
    lost = array.inspect_status()
    assert not lost["connected"] and lost["transport_paused"] is None
    assert lost["last_retired_command_num"] is None and lost["command_depth"] is None
    assert lost["homed"] is None and lost["motors_enabled"] is None
