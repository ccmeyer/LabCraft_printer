"""Closed D04 preview and read-only review of the previous dry session."""

from dataclasses import asdict

from tools import hil_pilot_contract as contract
from . import app_qualification, d04, d04_session
from .batch import digest, require

# Reviewed HIL integration including R1, R2, R1.1 and the guarded updater.
APP_SOURCE = contract.D04_APP_SOURCE
PRIOR = contract.D04_PRIOR


def check_previous(db, session, boot):
    """Match the exact owner-reviewed D03 exception without creating a pass receipt."""
    require(contract.d03_image_ready() and PRIOR["image"] == contract.EXIT_REVIEW_BUILD[0],
            "Unreviewed D03 image")
    app_qualification.check_predecessor_report(db, session, boot, dict(profile="d04", prior=PRIOR),
                                               contract.EXIT_REVIEW_BUILD)


def recipe():
    return dict(plate=d04.PLATE, slot=1, profile="Water", wells=list(d04.WELLS), pairs_per_well=10,
                hz=20, pause_during="B1", resources="D05", sensor_stop_psi=[-2, 5],
                startup=[asdict(s) for s in d04_session.START], shutdown=[asdict(s) for s in d04_session.END])


def preview(candidate):
    plan = contract.inhibited_plan(candidate, c01=True)
    water = recipe()
    item = dict(case="tracked-water-v1", seconds=900, recipe=water, recipe_sha256=digest(water))
    plan.update(profile="d04", parent=None, admitted=False, app_source=APP_SOURCE, prior=dict(PRIOR),
                reviewed_image=plan["reviewed_image"] and contract.d03_image_ready()
                and candidate["sha256"] == PRIOR["image"], items=[item], pairs=40,
                observer_s=contract.D04_OBSERVER_S, helper_sha256=contract.D04_HELPER_SHA256,
                fixture="Attended, empty gripper, normal Water head in slot 1 with 200 uL and nominal "
                        "10 nL per drop, empty shallow 384, confirm A1 orientation and clear travel, "
                        "both sensors and CP2102, E-stop in reach",
                sequence=["watchdog samples, one conditional v5 installation, idle SAFE",
                          "one app connection, Home, regulate, confirm first Open, pick up from slot 1",
                          "tracked A1 to D1 with Pause and Resume during B1, collect D05 observations",
                          "park, return to slot 1, confirm clearance, retire app, closing SAFE",
                          "hold for inspection if uncertain, otherwise restore release and verify SAFE"])
    return plan


check_stage = contract.check_water_source
