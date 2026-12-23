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
    # D03 ended on its original release. Water starts on the verified recovery.
    dry = dict(PRIOR, state=PRIOR["d03_state"])
    app_qualification.check_predecessor_report(db, session, boot, dict(profile="d04", prior=dry),
                                               contract.EXIT_REVIEW_BUILD)


def recipe():
    return dict(plate=d04.PLATE, slot=1, profile="Water", wells=list(d04.WELLS), pairs_per_well=10,
                hz=20, pause_during="B1", resources="D05", sensor_stop_psi=[-2, 5],
                startup=[asdict(s) for s in d04_session.START], shutdown=[asdict(s) for s in d04_session.END])


def check_recipe():
    require(digest(recipe()) == contract.D04_RECIPE, "Changed Water recipe")


def preview(candidate):
    check_recipe()
    plan = contract.water_plan(candidate)
    plan.update(parent=None, admitted=False, prior=dict(PRIOR))
    plan["items"][0]["recipe"] = recipe()
    return plan


check_stage = contract.check_water_source
