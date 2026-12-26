"""Offline Water96 interruption schedules."""

import pytest


def test_water96_scenario_uses_completed_credits():
    from tools.qualification.hil.water96_scenario import Water96Scenario, well_threshold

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
