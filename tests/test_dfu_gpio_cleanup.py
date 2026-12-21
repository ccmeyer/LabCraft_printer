"""No GPIO. Use ordinary open file handles as the chip descriptors."""
from contextlib import contextmanager
import sys

import pytest

import dfu_update as dfu
from tests.fakes.gpio import fake_gpio


@pytest.fixture(params=[1, 2], ids=["gpiod1", "gpiod2"])
def gpio(request, tmp_path, monkeypatch):
    return fake_gpio(request.param, tmp_path, monkeypatch)


def assert_closed(gpio):
    assert len(gpio.handles) == 2
    assert all(handle.closed for handle in gpio.handles)
    assert [op for op in gpio.calls if op[0] == "close"] in (
        [("close", 24), ("close", 23)], [("close", 23), ("close", 24)])


def test_reset_in_a_long_lived_owner_closes_both_handles_before_return(gpio):
    owner = dfu.BootReset()
    with owner as pins:
        pins.set_boot_enabled(False)
        pins.pulse_reset(low_ms=200)
    # Keep owner and pins live. Destructors and cyclic GC cannot be prerequisites.
    assert_closed(gpio)
    assert gpio.calls == [
        ("acquire", 24, "dfu_boot", 0), ("acquire", 23, "dfu_reset", 0),
        ("set", 24, 0), ("set", 23, 1), ("sleep", .2), ("set", 23, 0),
        ("set", 24, 0), ("release", 24), ("close", 24), ("release", 23), ("close", 23),
    ]


@pytest.mark.parametrize("offset", [24, 23])
def test_partial_acquisition_rolls_back_without_reset(gpio, offset):
    gpio.fail = ("request", offset)
    with pytest.raises(OSError, match="request failed") as failure:
        with dfu.BootReset():
            pytest.fail("unexpected entry")
    assert failure.traceback
    assert all(h.closed for h in gpio.handles)
    assert [c[1] for c in gpio.calls if c[0] == "close"] == ([24] if offset == 24 else [23, 24])
    assert [c[1] for c in gpio.calls if c[0] == "release"] == ([] if offset == 24 else [24])
    assert not any(c[:2] == ("set", 23) for c in gpio.calls)


@pytest.mark.parametrize("fault", [("set", 24), ("release", 24), ("release", 23), ("close", 24), ("close", 23)])
def test_cleanup_errors_are_visible_and_cannot_skip_the_other_handle(gpio, fault):
    gpio.fail = fault
    with pytest.raises(OSError, match="failed"):
        with dfu.BootReset():
            pass
    assert_closed(gpio)
    assert [c[1] for c in gpio.calls if c[0] == "release"] == [24, 23]


def test_interrupted_dfu_disables_boot_and_closes_both_handles(gpio):
    with pytest.raises(KeyboardInterrupt):
        with dfu.BootReset(boot_active_high=False, reset_active_low=True) as pins:
            pins.set_boot_enabled(True)
            raise KeyboardInterrupt
    assert_closed(gpio)
    assert ("acquire", 23, "dfu_reset", 1) in gpio.calls
    assert [c for c in gpio.calls if c[0] == "set"] == [("set", 24, 0), ("set", 24, 1)]


def test_reset_board_uses_guard_and_keeps_pulse_timing(gpio, monkeypatch):
    @contextmanager
    def guard():
        assert not gpio.handles
        yield
        assert_closed(gpio)
        gpio.calls.append(("guard-exit",))
    monkeypatch.setattr(dfu, "hil_dfu_access", guard)
    dfu.reset_board(pulse_ms=200, verbose=False)
    assert gpio.calls[-1] == ("guard-exit",)
    assert [c for c in gpio.calls if c[0] == "sleep"] == [("sleep", .02), ("sleep", .2)]


def test_line_lookup_or_settings_failure_closes_the_chip(gpio, monkeypatch):
    if gpio.api == 1:
        gpio.fail = ("lookup", 24)
    else:
        def fail():
            raise OSError("settings failed")
        monkeypatch.setattr(sys.modules["gpiod"], "LineSettings", fail)
    with pytest.raises(OSError, match="failed"):
        dfu._make_output_line("gpiochip0", 24)
    assert len(gpio.handles) == 1 and gpio.handles[0].closed
    assert len(gpio.calls) == 1 and gpio.calls[0][0] == "close"


def test_nested_entry_cannot_replace_owned_handles(gpio):
    owner = dfu.BootReset()
    with owner:
        with pytest.raises(RuntimeError, match="already acquired"):
            with owner:
                pytest.fail("unexpected entry")
        assert len(gpio.handles) == 2 and not any(h.closed for h in gpio.handles)
    assert_closed(gpio)
    with owner:
        pass
    assert len(gpio.handles) == 4 and all(h.closed for h in gpio.handles)
    assert [c[1] for c in gpio.calls if c[0] == "close"] == [24, 23, 24, 23]
