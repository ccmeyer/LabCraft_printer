"""Python recipes and additional checks. Never call a controller from this module."""

from dataclasses import dataclass
from typing import Callable

from .. import app_pressure_report as reference
from .plans import Builder


def sustained(p):
    p.home_regulators()
    p.set_pressure(print_psi=1.0, refuel_psi=0.5)
    p.enable_regulation()
    p.set_widths(print_us=1300, refuel_us=3000)
    p.dispense(pairs=200, rate_hz=20, timeout_s=30)
    p.disable_regulation()


def test_sustained(run):
    progress = run.stage("dispense").progress
    assert progress[-1] == (200, 0)
    assert all(done + left == 200 for done, left in progress)

    assert run.perf.starts == (200, 200)
    assert run.perf.adjacent.count == 399
    assert run.perf.adjacent.min_us >= 25_000
    for gaps in (run.perf.print_gaps, run.perf.refuel_gaps):
        assert gaps.count == 199
        assert gaps.min_us >= 50_000


def startup(p):
    p.home_regulators()
    p.enable_regulation()
    p.set_pressure(print_psi=1.0)
    p.set_pressure(refuel_psi=0.5)
    p.disable_regulation()
    p.set_pressure(print_psi=0.75)
    p.enable_regulation()
    p.enter_refuel_vacuum(psi=-1.0)
    p.set_refuel_vacuum(psi=0.0)
    p.exit_refuel_vacuum(psi=0.5)
    p.disable_regulation()


def test_startup(run):
    enabled = run.stage("enable")
    assert set(enabled.print_steps) == {250}
    assert set(enabled.refuel_steps) == {250}
    assert set(run.stage("print").refuel_steps) == {250}
    assert run.perf.starts == (0, 0)


def cycle_print_pressure(p):
    p.home_regulators()
    p.enable_regulation()
    for _ in range(3):
        p.set_pressure(print_psi=1.0)
        p.set_pressure(print_psi=0.75)
    p.disable_regulation()


def test_cycle_print_pressure(run):
    changes = run.stages("set_pressure")
    assert len(changes) == 6
    for change in changes:
        assert set(change.refuel_steps) == {250}


def test_interrupted_well(run):
    well = run.well("A1")
    result = well.receipt
    assert result.requested == 10
    assert (result.print_completed, result.refuel_completed) == (6, 5)
    assert result.phase == "between_valves"
    assert result.reason == "cancelled"
    assert well.saved_result == result
    assert well.completion_credits == 0
    assert run.following_well_dispatches == 0


def test_valve_summary(run):
    print_row = run.result(2473)
    refuel_row = run.result(2474)
    total = run.result(2475)
    for key in ("pulses", "timeout", "ready", "fresh_to", "sc", "ec"):
        expected = print_row.metrics[key] + refuel_row.metrics[key]
        assert total.metrics[key] == expected, f"2475 {key} expected {expected}, got {total.metrics[key]}"
    assert total.passed == (print_row.passed and refuel_row.passed)


@dataclass(frozen=True)
class Case:
    name: str
    fixture: str
    recipe: Callable
    check: Callable
    action: str | None = None
    revision: int = 1
    check_revision: int = 1

    def plan(self):
        p = Builder()
        self.recipe(p)
        return p.freeze(self.name, self.fixture, self.action)


CASES = {
    c.name: c for c in (
        Case("startup", "dry vacuum", startup, test_startup, reference.STARTUP),
        Case("sustained", "open air", sustained, test_sustained, reference.SUSTAINED),
        Case("cycle", "simulation only", cycle_print_pressure, test_cycle_print_pressure),
    )
}
