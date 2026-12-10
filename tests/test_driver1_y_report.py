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


@pytest.mark.parametrize("crossing,y,tripped,expected", [
    (3208, 4007, True, "early"), (3208, 4008, True, "hit"),
    (3208, 5007, True, "hit"), (3208, 5008, False, "miss"),
    (0, 5008, False, None), (3208, 5007, False, None),
    (3208, 5008, True, None), (3320, 4100, True, None),
])
def test_frame_search_scores_the_electrical_boundary(crossing, y, tripped, expected):
    reason = "PG15 DIAG" if tripped else "no DIAG at edge cap"
    source = "PG15" if tripped else "guard"
    capture = ["[YSearch] armed seq=6 SGTHRS=24 TCOOLTHRS=1000", XY,
               "[YSearch] speed seq=6 TSTEP=745 stealth=1",
               f"[YFrame] crossing={crossing} gap=800 peak=2000 margin=1000",
               f"[Driver1Y] {source} timer-stop seq=6 x={round(256*y/5160)} y={y}",
               f"[Driver1Y] fault={reason}; position invalid; reset and re-home required"]
    if expected is None:
        with pytest.raises(ValueError):
            score_search_contact(capture, 6, 800, 24)
    else:
        result = score_search_contact(capture, 6, 800, 24)
        assert result["result"] == expected and result["edges_after_expected_contact"] == y-crossing-800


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
