"""Dry recipes with no standalone permits. Only D01+D02 has a monitored adapter."""

from dataclasses import dataclass
from hashlib import sha256

from .. import app_pressure_report as app
from ..app_mcu_report import evidence_bytes
from .plans import Plan, Stage

PROFILES = ("D01", "D02", "D01+D02", "D03")
AMBIENT = (app.AMBIENT, app.AMBIENT)
HOME = app.steps(app.STARTUP)[0]
SOURCE = "synthetic-dry-v1"
DIRECT_EXIT_REVIEW = (
    "Proposed MCU return to ambient is simulated only. Production behavior awaits owner review. "
    "Pressure v4 cannot establish the raw handoff, reset and settling evidence."
)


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

    def change(port, label, raw, *, hold=0, pause=False):
        index = "PR".index(port)
        if abs(raw - targets[index]) > 3000:
            raise ValueError("Dry target would be clamped by firmware")
        targets[index] = raw
        command = ("ABSOLUTE_PRESSURE_" + port, raw, 0, 0)
        step = app.Step(f"{label}-{port}", (command,), True, tuple(targets), 12 + hold)
        return DryStage("set_pressure", step, hold_s=hold, pause_correction=pause)

    yield change("P", "working", app.PRINT)
    yield change("R", "working", app.REFUEL, hold=15)
    for port, working, trim in (("P", app.PRINT, 2521), ("R", app.REFUEL, 2084)):
        yield change(port, "low", 1900)
        yield change(port, "return", working)
        yield change(port, "trim", trim)
        yield change(port, "undo", working)
        # Bridge both directions via 2 psi to stay within the 3,000-count step limit.
        yield change(port, "rise", 3386, pause=port == "R")
        yield change(port, "high", 6007)
        yield change(port, "reverse", 3386)
        yield change(port, "recover", working)
    yield change("P", "ambient", app.AMBIENT)
    yield change("R", "ambient", app.AMBIENT)
    yield DryStage("toggle_regulation", app.Step("stop", app.OFF, False, AMBIENT))


def issue_positive(controller, name):
    """Fixed D01/D02 controller calls, independent of the expected raw frame bytes."""
    if name in ("home", "rehome"):
        return controller.home_regulators()
    if name == "reset-P":
        return controller.reset_print_syringe()
    if name == "reset-R":
        return controller.reset_refuel_syringe()
    if name in ("enable", "stop"):
        return controller.toggle_regulation()
    label, port = name.split("-")
    setter = {"P": controller.set_absolute_print_pressure, "R": controller.set_absolute_refuel_pressure}[port]
    working = 1.0 if port == "P" else 0.5
    psi = {"working": working, "low": 0.30, "return": working, "trim": working + 0.01,
           "undo": working, "rise": 2.0, "high": 5.0, "reverse": 2.0, "recover": working,
           "ambient": 0.0}[label]
    return setter(psi)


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
    return describe(plan(profile))


def describe(recipe):
    profile = recipe.name
    result = recipe.preview()
    result.update(source=SOURCE, authority="offline only", provisional=True,
                  revision=2 if "D02" in profile else 1,
                  observations=["app UART", "synthetic status samples on a virtual clock"],
                  sessions=1, controls=[])
    if profile == "D03":
        from .dry_exit import SOURCE as exit_source
        result.update(revision=2, exit_evidence=exit_source)
        result["observations"].append("one synthetic EXIT record with four raw R acquisitions")
    for row, stage in zip(result["stages"], recipe.stages, strict=True):
        row.update(hold_after_settling_s=stage.hold_s)
        if stage.pause_correction:
            result["controls"] = ["PAUSE", "RESUME"]
            row["during_correction"] = result["controls"]
    return result


def plan_digest(recipe):
    return sha256(evidence_bytes(describe(recipe))).hexdigest()


def identity(profile):
    return dict(source=SOURCE, profile=profile, plan_sha256=plan_digest(plan(profile)))
