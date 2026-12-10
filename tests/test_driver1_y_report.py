import pytest

from tools.qualification.driver1_y_report import check_debug, check_frame, check_queue, score_search_contact


BOOT = "PE8_BIAS pull=2 line=0 exti=rising"
READY = "[Driver1Y] setup=ready uart=ok op=0 SGTHRS=20 TCOOLTHRS=1000"
SHARED = "[Driver1Y] shared2208=transmitted"
TRIP = "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"
Y = "[Driver1Y] dispatch=y seq=6"
XY = "[Driver1Y] dispatch=xy seq=6"
STOP_Y = "[Driver1Y] PG15 timer-stop seq=6 x=0 y=1100"
STOP_XY = "[Driver1Y] PG15 timer-stop seq=6 x=73 y=1100"


def search_capture(rate, after, diag):
    raw = 3180
    confirmed = raw + round(rate * 0.015)
    y = raw + 708 + after
    reason = "PG15 DIAG" if diag else "no DIAG at edge cap"
    source = "PG15" if diag else "guard"
    return ["[YSearch] armed seq=6 SGTHRS=30 TCOOLTHRS=1000", XY,
            f"[YSearch] speed seq=6 TSTEP={round(1500000/rate)} stealth=1",
            f"[YTiming] seq=6 raw={raw} confirmed={confirmed} hz={rate} "
            f"switch_us={round((708+after)*1e6/rate)} contact_us={round(after*1e6/rate) if after>=0 else 0xffffffff}",
            f"[Driver1Y] {source} timer-stop seq=6 x={round(256*y/5160)} y={y}",
            f"[Driver1Y] fault={reason}; position invalid; reset and re-home required"]


@pytest.mark.parametrize("rate", [2000, 7589])
@pytest.mark.parametrize("after,diag,expected", [(-1, True, "early"), (0, True, "hit"), (64, True, "hit"),
    (65, True, "late"), (127, True, "late"), (128, True, None), (127, False, None), (128, False, "miss")])
def test_frame_search_scores_electrical_stop_distance_and_elapsed_time(rate, after, diag, expected):
    capture = search_capture(rate, after, diag)
    if expected is None:
        with pytest.raises(ValueError):
            score_search_contact(capture, 6, 708, 30, rate)
    else:
        result = score_search_contact(capture, 6, 708, 30, rate)
        assert result["result"] == expected and result["edges_after_expected_contact"] == after


@pytest.mark.parametrize("index,old,new", [(2, "750", "190"), (2, "stealth=1", "stealth=0"),
    (3, "hz=2000", "hz=1600"), (3, "confirmed=3210", "confirmed=3181"),
    (3, "contact_us=10000", "contact_us=60000"), (4, "PG15", "guard")])
def test_incomplete_or_contradictory_search_receipts_are_rejected(index, old, new):
    capture = search_capture(2000, 20, True)
    capture[index] = capture[index].replace(old, new)
    with pytest.raises(ValueError):
        score_search_contact(capture, 6, 708, 30, 2000)


def test_stop_within_edge_window_but_outside_time_window_is_late():
    capture = search_capture(2000, 63, True)
    capture[3] = capture[3].replace("contact_us=31500", "contact_us=32100")
    assert score_search_contact(capture, 6, 708, 30, 2000)["result"] == "late"


def test_before_switch_diag_is_early_and_not_a_contact_witness():
    capture = ["[YSearch] armed seq=6 SGTHRS=30 TCOOLTHRS=1000", XY,
               "[YTiming] seq=6 raw=0 confirmed=0 hz=0 switch_us=4294967295 contact_us=4294967295",
               "[Driver1Y] PG15 timer-stop seq=6 x=5 y=100", TRIP]
    result = score_search_contact(capture, 6, 708, 30, 7589)
    assert result["result"] == "early" and result["expected_contact_to_stop_us"] is None


def test_observed_contact_trace_is_calibration_evidence():
    # LC-001, session 967196e6, command 20. The operator witnessed frame contact.
    capture = ["[YSearch] armed seq=20 SGTHRS=30 TCOOLTHRS=1000", "[Driver1Y] dispatch=xy seq=20",
               "[YSearch] speed seq=20 TSTEP=753 stealth=1",
               "[YTiming] seq=20 raw=3181 confirmed=3211 hz=2000 switch_us=353518 contact_us=4294967295",
               "[Driver1Y] PG15 timer-stop seq=20 x=193 y=3889", TRIP]
    original = score_search_contact(capture, 20, 800, 30, 2000)
    assert original["result"] == "early" and original["edges_after_crossing"] == 708
    # The earlier binary only stamped edge +800. Qualification needs fresh +708 timing.
    with pytest.raises(ValueError, match="Missing bounded expected-contact timing"):
        score_search_contact(capture, 20, 708, 30, 2000)


@pytest.mark.parametrize("rate", [2000, 7589])
@pytest.mark.parametrize("after,expected,accurate", [
    (-21, "early", False), (-20, "hit", True), (-1, "hit", True), (0, "hit", True),
    (20, "hit", True), (21, "hit", False), (65, "late", False), (128, "miss", False)])
def test_contact_tolerance_and_prompt_cutoff_are_independent(rate, after, expected, accurate):
    row = score_search_contact(search_capture(rate, after, after != 128), 6, 708, 30, rate, tolerance=20)
    assert row["result"] == expected and row["within_contact_tolerance"] == accurate
    assert row["edges_after_expected_contact"] == after
    if after < 0:
        assert row["expected_contact_to_stop_us"] is None


@pytest.mark.parametrize("old,new", [("confirmed=3210", "confirmed=0"), ("switch_us=344000", "switch_us=1"),
                                    ("contact_us=4294967295", "contact_us=0")])
def test_near_side_requires_confirmed_crossing_and_real_optical_timing(old, new):
    capture = search_capture(2000, -20, True)
    capture[3] = capture[3].replace(old, new)
    with pytest.raises(ValueError):
        score_search_contact(capture, 6, 708, 30, 2000, tolerance=20)


def test_recorded_frame_recipe_must_match_its_own_cutoff():
    hello = "[YFrame] hello=123 boot=2 inputs=0"
    crossing = "[YFrame] crossing=3200 gap=800 peak=2000"
    dispatch = "[Driver1Y] dispatch=xy seq=5"

    def capture(suffix, x, y):
        return [hello, READY, SHARED, dispatch, XY, crossing + suffix,
                f"[Driver1Y] PG15 timer-stop seq=6 x={x} y={y}", TRIP]

    old = capture("", 233, 4020)
    assert check_frame(old, hello, 6, 800, legacy=True)["edges_after_expected_contact"] == 20
    with pytest.raises(ValueError, match="qualified optical crossing"):
        check_frame(old, hello, 6, 800)
    new = capture(" margin=1000", 198, 4000)
    assert check_frame(new, hello, 6, 800)["edges_after_expected_contact"] == 0
    with pytest.raises(ValueError, match="qualified optical crossing"):
        check_frame(new, hello, 6, 800, legacy=True)


def test_driver1_log_requires_live_setup_and_qualified_fault_for_each_path():
    check_debug([BOOT, READY, Y, STOP_Y, TRIP], move=6, x_edges=0, y_edges=3000)
    check_debug([BOOT, READY, SHARED, XY, STOP_XY, TRIP], move=6, x_edges=200, y_edges=3000)
    for bad in ([READY, SHARED, TRIP], [BOOT, READY, SHARED], [BOOT, READY, TRIP],
                [BOOT, READY, "[Driver1Y] shared2208=failed", TRIP],
                [BOOT, READY, SHARED, "[Gantry] motion failure latched reason=planner"],
                [BOOT, READY, SHARED, XY, BOOT, STOP_XY, TRIP], [BOOT, TRIP, READY, SHARED],
                [BOOT, READY, SHARED, XY, STOP_Y, TRIP],
                [BOOT, READY, SHARED, XY, STOP_XY.replace("seq=6", "seq=5"), TRIP],
                [BOOT, READY, SHARED, XY, STOP_XY.replace("1100", "3000"), TRIP],
                [BOOT, READY, SHARED, XY, STOP_XY, TRIP, Y.replace("seq=6", "seq=7")]):
        with pytest.raises(ValueError):
            check_debug(bad, move=6, x_edges=200, y_edges=3000)
    with pytest.raises(ValueError):
        check_debug([BOOT, READY, SHARED, Y, STOP_Y, TRIP], move=6, x_edges=0, y_edges=3000)


def status(rx, current, completed, accepted, retired, depth, paused):
    return dict(rx=rx, generation=1, Current_command=current, Last_completed=completed,
                Last_accepted=accepted, Last_retired=retired, cmd_depth=depth, Transport_paused=paused)


def test_queue_retirement_preserves_last_successful_command():
    idle = status(10, 5, 5, 5, 5, 0, 0)
    pending = status(12, 6, 5, 7, 5, 1, 0)
    tripped = status(14, 7, 5, 7, 7, 0, 1)
    check_queue([idle, pending, tripped], move=6)
    for invalid in ([idle, tripped], [idle, pending], [idle, pending, dict(tripped, Last_completed=6)],
                    [idle, pending, dict(tripped, Transport_paused=0)], [idle, pending, dict(tripped, rx=10)],
                    [idle, pending, dict(tripped, generation=2)],
                    [idle, pending, status(13, 7, 5, 7, 6, 0, 0), tripped],
                    [idle, pending, tripped, dict(tripped, rx=16, Transport_paused=0)]):
        with pytest.raises(ValueError):
            check_queue(invalid, move=6)
