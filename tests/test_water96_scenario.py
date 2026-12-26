"""Offline Water96 interruption schedules."""

import pytest

from tools.qualification.hil.water96_scenario import Water96Scenario, _check_boundaries, well_threshold


def test_water96_scenario_uses_completed_credits():
    assert well_threshold("B6") == 7 and well_threshold("B1") == 12
    assert Water96Scenario((1, 7, 95)).pauses == (1, 7, 95)
    assert Water96Scenario(stop_after=1).stop_after == 1
    assert Water96Scenario().pauses == ()
    for pauses in ([1], (True,), (1.0,), (0,), (96,), (7, 7), (8, 7)):
        with pytest.raises(ValueError):
            Water96Scenario(pauses)
    for stop in (True, 7.0, 0, 96):
        with pytest.raises(ValueError):
            Water96Scenario(stop_after=stop)
    with pytest.raises(ValueError):
        Water96Scenario((1,), stop_after=7)
    for well in ("P1", "Z1"):
        with pytest.raises(ValueError):
            well_threshold(well)


def test_simulation_boundaries_require_distinct_requested_and_actual_credits():
    continuous = dict(pauses=[], stop_after=None, final_credits=96)
    _check_boundaries(Water96Scenario(), continuous)
    first, second = dict(requested=7, actual=8), dict(requested=12, actual=12)
    stopped = dict(continuous, stop_after=first)
    _check_boundaries(Water96Scenario(stop_after=7), stopped)
    scenario = Water96Scenario((7, 12))
    _check_boundaries(scenario, dict(continuous, pauses=[first, second]))
    for pauses in ([first], [second, first], [first, second, second],
                   [dict(first, actual=12), second], [dict(first, actual=6), second],
                   [first, dict(second, actual=96)], [first, dict(second, actual=12.0)]):
        with pytest.raises(ValueError, match="interruption"):
            _check_boundaries(scenario, dict(continuous, pauses=pauses))
    with pytest.raises(ValueError, match="interruption"):
        _check_boundaries(Water96Scenario(), stopped)
    with pytest.raises(ValueError, match="Incomplete"):
        _check_boundaries(Water96Scenario(stop_after=7), dict(stopped, final_credits=95))
