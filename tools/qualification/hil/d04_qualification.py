"""Closed D04 preview and read-only review of the previous dry session."""

from dataclasses import asdict

from tools import hil_pilot_contract as contract
from . import app_qualification, d04, d04_session
from .batch import digest, require

# Reviewed HIL integration including R1, R2, R1.1 and the guarded updater.
APP_SOURCE = "4853f71f07e84a2fc2e1500a20bdf30f336cdc4e"
PRIOR = dict(
    session="519712df-2bef-40a2-a16d-97c8c975bcb7",
    image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
    commit="bb7f59ed8f640d695dc639c5444bf3adc994c685",
    report="398d47ca4a77ad14010e76b22236d2c83b52003a1a4992d5e062b9492c30958d",
    grant="ed605d94079421eb4653acbfd4d1bb10fdeee37c5c132cad80714413c2164c67",
    receipt="cdd7877ae0ff09118d91f3a1f34d5beb17c2519fc009e84ae92e4b18c39b3b33",
    replay="1a5d86ce670752824608d73bb7467a2617dcccb79a74520237a9da7516f079e3",
    state="eb02c85bd52cb1d7ade59b0c725603397b80baf4a7289eec87293542a7733807",
    service="8f36fb6fd0882e57c6475ce4b12113b842d32dd9d42d164e3d27036608a204d4",
)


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
                fixture="Attended, empty gripper, calibrated water head in slot 1, shallow 384, "
                        "confirmed orientation and travel, both sensors and CP2102, E-stop in reach",
                sequence=["watchdog samples, one conditional v5 installation, idle SAFE",
                          "one app connection, Home, regulate, confirm first Open, pick up from slot 1",
                          "tracked A1 to D1 with Pause and Resume during B1, collect D05 observations",
                          "park, return to slot 1, confirm clearance, retire app, closing SAFE",
                          "hold for inspection if uncertain, otherwise restore release and verify SAFE"])
    return plan


def check_stage(repo, stage, git_text):
    """Only a binary-only stage over the reviewed app and unchanged v5 firmware."""
    artifact = "firmware/artifacts/LabCraft_firmware.bin"
    parents = git_text(repo, "rev-list", "--parents", "-1", stage).split()
    require(len(parents) == 2 and parents[0] == stage
            and git_text(repo, "diff", "--no-renames", "--name-only", parents[1], stage) == artifact
            and git_text(repo, "merge-base", APP_SOURCE, parents[1]) == APP_SOURCE
            and git_text(repo, "merge-base", contract.EXIT_REVIEW_SOURCE, APP_SOURCE) == contract.EXIT_REVIEW_SOURCE
            and not git_text(repo, "diff", "--name-only", APP_SOURCE, stage, "--", "FreeRTOS-interface")
            and not git_text(repo, "diff", "--name-only", contract.EXIT_REVIEW_SOURCE, stage, "--",
                             "firmware", ":(exclude)" + artifact)
            and not git_text(repo, "tag", "--points-at", stage), "Different D04 app, firmware or stage")
