"""Dry regulator recipes for the offline peer only. No live actions or permits."""

from dataclasses import dataclass
from hashlib import sha256

from .. import app_pressure_report as app
from ..app_mcu_report import evidence_bytes
from .plans import Plan, Stage

PROFILES = ("D01", "D02", "D01+D02", "D03")
AMBIENT = (app.AMBIENT, app.AMBIENT)
HOME = app.steps(app.STARTUP)[0]
SOURCE = "synthetic-dry-v1"


@dataclass(frozen=True)
class DryStage(Stage):
    hold_s: int = 0
    pause_correction: bool = False


def _motion():
    # Starting at 250 makes each move to 500 observable.
    yield DryStage("home_regulators", HOME)
    yield DryStage("reset_print_syringe", app.Step("reset-P", (("RESET_P", 0, 0, 0),), False, AMBIENT))
    yield DryStage("reset_refuel_syringe", app.Step("reset-R", (("RESET_R", 0, 0, 0),), False, AMBIENT))
    yield DryStage("home_regulators", app.Step("rehome", HOME.commands, False, AMBIENT, 36))


def _positive():
    yield DryStage("toggle_regulation", app.Step("enable", app.ON, True, AMBIENT))
    targets = list(AMBIENT)
    # Exercise a correction in each direction. Simulation examples only.
    for label, raw in (("low", app.REFUEL), ("middle", app.PRESET), ("high", app.PRINT),
                       ("reverse", app.PRESET), ("ambient", app.AMBIENT)):
        for i, port in enumerate("PR"):
            targets[i] = raw
            command = ("ABSOLUTE_PRESSURE_" + port, raw, 0, 0)
            step = app.Step(f"{label}-{port}", (command,), True, tuple(targets))
            yield DryStage("set_pressure", step, hold_s=1, pause_correction=step.name == "middle-P")
    yield DryStage("toggle_regulation", app.Step("stop", app.OFF, False, AMBIENT))


def _pull_back():
    saved = (app.PRESET, app.REFUEL)
    vacuum = (app.PRESET, app.VACUUM)
    width = ("SET_WIDTH_R", 3000, 0, 0)
    yield DryStage("home_regulators", HOME)
    yield DryStage("preset", app.Step("preset", (("ABSOLUTE_PRESSURE_P", app.PRESET, 0, 0),
                                                ("ABSOLUTE_PRESSURE_R", app.REFUEL, 0, 0),
                                                width), False, saved))
    yield DryStage("toggle_regulation", app.Step("enable-both", app.ON, True, saved))
    enter = ("REFUEL_VACUUM_ENTER", app.VACUUM, 20000, 5000)
    dwell = 60
    yield DryStage("pull_back", app.Step("vacuum", (enter,), True, vacuum, 45 + dwell), hold_s=dwell)
    # Restore/Close is callback-driven. The saved width retires before direct exit.
    exit_mode = ("REFUEL_VACUUM_EXIT", app.REFUEL, 0, 0)
    yield DryStage("restore_close", app.Step("restore", (width, exit_mode), True, saved, 36))
    yield DryStage("toggle_regulation", app.Step("stop", app.OFF, False, saved))


def plan(profile):
    if profile not in PROFILES:
        raise ValueError("Unknown dry simulation profile")
    if profile == "D03":
        return Plan(profile, "rated dry vacuum fixture", tuple(_pull_back()), None)
    stages = list(_motion()) if profile != "D02" else [DryStage("home_regulators", HOME)]
    if profile != "D01":
        # In the combined profile, D01's verified second home supplies D02's entry.
        stages.extend(_positive())
    return Plan(profile, "head-free dry regulators", tuple(stages), None)


def preview(profile):
    recipe = plan(profile)
    result = recipe.preview()
    result.update(source=SOURCE, authority="offline only", revision=1, provisional=True,
                  observations=["app UART", "synthetic status samples on a virtual clock"],
                  sessions=1, controls=[])
    for row, stage in zip(result["stages"], recipe.stages, strict=True):
        row.update(hold_after_settling_s=stage.hold_s)
        if stage.pause_correction:
            result["controls"] = ["PAUSE", "RESUME"]
            row["during_correction"] = result["controls"]
    return result


def identity(profile):
    return dict(source=SOURCE, profile=profile, plan_sha256=sha256(evidence_bytes(preview(profile))).hexdigest())
