"""Build finite plans without opening any transport or importing Qt."""

from dataclasses import dataclass, replace

from .. import app_pressure_report as reference


@dataclass(frozen=True)
class Stage:
    operation: str
    expected: reference.Step


@dataclass(frozen=True)
class Plan:
    name: str
    fixture: str
    stages: tuple[Stage, ...]
    action: str | None

    def preview(self):
        return {
            "case": self.name,
            "fixture": self.fixture,
            "mode": "offline",
            "observations": ["app pressure events", "three-session Pressure summary"],
            "commands": sum(len(s.expected.commands) for s in self.stages),
            "stage_budget_s": sum(s.expected.timeout for s in self.stages),
            "stages": [
                dict(ordinal=i, operation=s.operation, **vars(s.expected))
                for i, s in enumerate(self.stages, 1)
            ],
        }


# Deliberately small vocabulary. The app remains responsible for unit conversion.
# These raw targets form an independent expectation for the bytes the app sends.
_TARGETS = {0.5: 2075, 0.75: 2293, 1.0: 2512}


class Builder:
    def __init__(self):
        self._stages = []
        self._targets = (1638, 1638)
        self._active = self._vacuum = self._dispensed = False
        self._widths = None

    def _add(self, operation, name, commands, timeout=12):
        if len(self._stages) >= 64:
            raise ValueError("Plan exceeds 64 stages")
        if not self._stages and operation != "home_regulators":
            raise ValueError("Home must come first")
        if self._dispensed and operation != "disable_regulation":
            raise ValueError("Only shutdown may follow a dispense")
        if any(stage.expected.name == name for stage in self._stages):
            name = f"{name}-{len(self._stages) + 1}"
        step = reference.Step(name, tuple(commands), self._active, self._targets, timeout)
        self._stages.append(Stage(operation, step))

    def home_regulators(self):
        if self._stages:
            raise ValueError("Unexpected additional home")
        self._add("home_regulators", "home", [("HOME_PR_BOTH", 10000, 1000, 1000)], 36)

    def enable_regulation(self):
        if self._active:
            raise ValueError("Regulation already enabled")
        restart = any(s.operation == "enable_regulation" for s in self._stages)
        self._active = True
        name = "restart" if restart else "enable" if self._targets == (1638, 1638) else "enable-both"
        self._add("enable_regulation", name, [(f"REGULATE_PRESSURE_{p}", 0, 0, 0) for p in "PR"])

    def disable_regulation(self):
        if not self._active or self._vacuum:
            raise ValueError("Expected active regulation outside vacuum")
        self._active = False
        self._add("disable_regulation", "pause", [(f"DEREGULATE_PRESSURE_{p}", 0, 0, 0) for p in "PR"])

    def set_pressure(self, *, print_psi=None, refuel_psi=None):
        if self._vacuum:
            raise ValueError("Exit vacuum before setting positive pressure")
        targets = list(self._targets)
        commands = []
        for i, psi in enumerate((print_psi, refuel_psi)):
            if psi is None:
                continue
            if type(psi) not in (int, float) or psi not in _TARGETS:
                raise ValueError("Unsupported pressure target in psi")
            targets[i] = _TARGETS[psi]
            commands.append((f"ABSOLUTE_PRESSURE_{'PR'[i]}", targets[i], 0, 0))
        if not commands:
            raise ValueError("Missing pressure target")
        self._targets = tuple(targets)
        name = "print" if print_psi is not None else "refuel"
        if not self._active:
            name = "preset-both" if len(commands) == 2 else "preset"
        self._add("set_pressure", name, commands)

    def enter_refuel_vacuum(self, *, psi):
        if self._vacuum or not self._active or psi != -1.0:
            raise ValueError("Invalid vacuum entry")
        self._vacuum = True
        self._targets = (self._targets[0], 764)
        self._add("enter_refuel_vacuum", "vacuum", [("REFUEL_VACUUM_ENTER", 764, 20000, 5000)], 45)

    def set_refuel_vacuum(self, *, psi):
        if not self._vacuum or type(psi) not in (int, float) or psi != 0:
            raise ValueError("Expected return to ambient")
        self._targets = (self._targets[0], 1638)
        self._add("set_refuel_vacuum", "ambient", [("REFUEL_VACUUM_SET_TARGET", 1638, 0, 0)])

    def exit_refuel_vacuum(self, *, psi):
        if not self._vacuum or self._targets[1] != 1638 or psi != 0.5:
            raise ValueError("Expected ambient before vacuum exit")
        self._vacuum = False
        self._targets = (self._targets[0], 2075)
        self._add("exit_refuel_vacuum", "restore", [("REFUEL_VACUUM_EXIT", 2075, 0, 0)], 36)

    def set_widths(self, *, print_us, refuel_us):
        if (not self._active or self._vacuum or type(print_us) is not int or type(refuel_us) is not int
                or (print_us, refuel_us) != (1300, 3000)):
            raise ValueError("Expected the paired reference widths in microseconds")
        self._widths = (print_us, refuel_us)
        self._add("set_widths", "widths", [("SET_WIDTH_P", print_us, 0, 0), ("SET_WIDTH_R", refuel_us, 0, 0)])

    def dispense(self, *, pairs, rate_hz, timeout_s):
        if (not self._active or self._vacuum or self._widths is None or self._targets != (2512, 2075)
                or any(type(v) is not int for v in (pairs, rate_hz, timeout_s))
                or (pairs, rate_hz, timeout_s) != (200, 20, 30)):
            raise ValueError("Expected the sustained reference workload")
        self._add("dispense", "dispense", [("DISPENSE", pairs, rate_hz, 0)], timeout_s)
        self._dispensed = True

    def freeze(self, name, fixture, action):
        if not self._stages or self._stages[-1].operation != "disable_regulation":
            raise ValueError("Plan must finish with regulation disabled")
        last = self._stages[-1]
        stages = (*self._stages[:-1], Stage(last.operation, replace(last.expected, name="stop")))
        if action is not None and tuple(s.expected for s in stages) != reference.steps(action):
            raise ValueError("Plan differs from the independent app command list")
        return Plan(name, fixture, stages, action)
