"""Bind reviewed pressure actions to their Python recipes. No transport."""

from dataclasses import dataclass
from hashlib import sha256

from .. import app_pressure_report as reference
from ..app_mcu_report import evidence_bytes
from . import cases, replay
from .plans import Plan


@dataclass(frozen=True)
class Trial:
    case: cases.Case
    plan: Plan

    @property
    def steps(self):
        return tuple(stage.expected for stage in self.plan.stages)

    def identity(self):
        return dict(schema=1, case=self.case.name, revision=self.case.revision,
                    check=self.case.check.__name__, check_revision=self.case.check_revision,
                    plan_sha256=sha256(evidence_bytes(self.plan.preview())).hexdigest())

    def preview(self):
        return dict(self.plan.preview(), mode="attended preview", **self.identity())

    def require_binding(self, binding):
        if (binding.get("suite") != reference.SUITE or binding.get("action") != self.case.action
                or evidence_bytes(binding.get("hil")) != evidence_bytes(self.identity())):
            raise ValueError("Pressure grant and reviewed HIL plan differ")

    def confirm(self, events):
        # No instrument summary is available on the Pi. Verify the UART
        # record here and leave the complete check to the postflight owner.
        checks = reference.analyze(events, self.case.action)
        replay.app_observations(self.plan, events, checks)
        return checks


def monitored(action):
    """Dry workers are exclusive to the monitored owner, never the standalone pressure permit."""
    if action == "attended-dry-regulators":
        from .dry_session import trial
        return trial()
    if action == "attended-dry-vacuum":
        from .dry_session import vacuum_trial
        return vacuum_trial()
    return select(action)


def select(action):
    """Resolve from a fixed action, never from a supplied plan, function or case name."""
    if not __debug__:
        raise ValueError("Python assertions disabled for attended pressure checks")
    if action == reference.STARTUP:
        name, fixture, check = "startup", "dry vacuum", cases.test_startup
    elif action == reference.SUSTAINED:
        name, fixture, check = "sustained", "open air", cases.test_sustained
    else:
        raise ValueError("No attended pressure case for this action")
    case = cases.CASES[name]
    if (case.name != name or case.action != action or case.fixture != fixture
            or case.check is not check or not callable(check)):
        raise ValueError("Wrong pressure case, fixture or check")
    trial = Trial(case, case.plan())
    # The app's independent UART allowlist never comes from the recipe.
    # Canonical bytes also distinguish bool/float parameters from integers.
    if (trial.plan.action != action or trial.plan.name != name or trial.plan.fixture != fixture
            or evidence_bytes([vars(s) for s in trial.steps]) !=
            evidence_bytes([vars(s) for s in reference.steps(action)])):
        raise ValueError("Pressure recipe differs from the independent command list")
    return trial
