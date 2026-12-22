"""Pressure v5 decoding for a single candidate. Contains no run authority."""

from hashlib import sha256

from tools import hil_pilot_contract as contract, pressure_performance_log as perf
from .. import app_pressure_report as app
from .batch import require
from .dry_exit import MASK, check_observations


# The offline entry point checks the binary independently of session policy.
BUILD = contract.EXIT_REVIEW_BUILD
ORDER = ("C01", "C02", "C03", "C04", "D01+D02", "D03")
# Fixed one-based positions in the existing command plans, including both ON commands.
EXIT = {"C03": (13, app.AMBIENT), "D03": (9, app.VACUUM)}
UINT = r"(0|[1-9][0-9]{0,9})"


def _positive(value):
    return type(value) is int and 0 < value <= MASK


def _terminal(take, identity, case, session, shutdown, fresh):
    """Offsets start at the MCU request. They are independent of the host ACK."""
    def row(name, pattern):
        values = tuple(map(int, take(f"{name} {identity} " + pattern.replace("{}", UINT))))
        require(all(x <= MASK for x in values), "Out-of-range EXIT field")
        return values

    sequence, prior = EXIT[case]
    request, fence, continuity, rejects = row(
        "request", f"session={session} seq={sequence} " + "ms={} fence={} "
        + f"prior={prior} saved={app.REFUEL} " + "continuity={} rejects={}")
    require(request >= (60000 if case == "D03" else 1), "Impossible EXIT request time")
    slots = []
    for i in range(4):
        serial, start, end, raw, vacuum, reason = row(
            "read", f"slot={i} " + "serial={} ms={},{} raw={} vacuum={} reason={}")
        require(vacuum in (0, 1) and reason == 0, "Invalid EXIT acquisition")
        slots.append(dict(id=serial, start_ms=start, end_ms=end, raw=raw,
                          mode="vacuum" if vacuum else "normal", result="valid"))

    switch, handoff, opened, arm, origin, timeout = row(
        "reset", "switch={} handoff={} open={} high=1 arm={} from={} rate=40000 timeout={}")
    terminal, requested, emitted, close, boundary, ticks = row(
        "settle", "observed={} target=500 end=500 edges={},{} reason=0 close={} fence={} "
        "low=1 waits=50 ticks={} ok=1")
    decision, latest = row(
        "outcome", "stage=9 stop=0 fault=0 interrupted_travel=0 finished=1 decision={} latest={} "
        + f"restored={app.REFUEL} retired=1")
    require(500 < origin <= 0x7fffffff and requested % 2 == 0, "Wrong reset direction or edge parity")
    motion = dict(open_ms=opened, arm_ms=arm, terminal_ms=terminal, close_ms=close, close_fence=boundary,
                  from_steps=origin, requested=requested, emitted=emitted, settle_ticks=ticks,
                  timeout_ms=timeout, rate_hz=40000, end=500)
    result = check_observations(slots, fence, handoff, switch, motion, decision, latest, board_clock=True)
    # HELLO gives HAL and TIM5 the same session origin. Compare offsets, never
    # absolute timer values or synthetic status clocks. Shutdown must come last.
    first_open = (shutdown["ports"][0]["open_us"] - shutdown["origin_us"]) & MASK
    require(decision < 36000 and (request + decision) * 1000 <= first_open + 2000,
            "Late EXIT or overlap with shutdown")
    require(0 < ((latest - fence) & MASK) <= fresh["n"] + 1, "EXIT exceeds acquisition inventory")
    # The two R visits before the shutdown opening are consecutive.
    # The final EXIT sample must precede both or be one of them. On a
    # clean R stream the first visit also carries its predecessor's raw.
    post = slots[3]
    time_us = (request + post["end_ms"]) * 1000
    before = shutdown["ports"][1]["visits"][:2]
    times = [(v["timer_us"] - shutdown["origin_us"]) & MASK for v in before]
    gap = times[0] - time_us
    minimum = fresh["min_us"]
    earlier = gap + 2000 >= minimum and (gap + 2000 >= 2 * minimum or post["raw"] == before[0]["previous_raw"])
    matches = any(abs(time_us - t) <= 2000 and post["raw"] == visit["incoming_raw"]
                  for t, visit in zip(times, before, strict=True))
    require(earlier or matches, "EXIT contradicts pre-vent R observations")

    # Every accepted sample contributes a TIM5 interval. The fences count
    # starts, so allow one in-flight conversion either side of a fence.
    def span(start_id, end_id, elapsed_ms, slack):
        count = (end_id - start_id) & MASK
        require((count - slack) * fresh["min_us"] - 2000 <= 1000 * elapsed_ms
                <= (count + slack) * fresh["max_us"] + 2000,
                "EXIT contradicts refuel sampling intervals")

    for a, b in zip(slots, slots[1:]):
        span(a["id"], b["id"], b["end_ms"] - a["end_ms"], 0)
    span(fence, slots[0]["id"], slots[0]["end_ms"], 1)
    span(slots[2]["id"], boundary, close - slots[2]["end_ms"], 1)
    span(boundary, latest, slots[3]["end_ms"] - close, 1)
    return dict(**result, session=session, sequence=sequence, prior=prior, restored=app.REFUEL,
                request_ms=request, request_fence=fence, continuity=continuity, prior_rejects=rejects,
                samples=slots, handoff_id=handoff, motion=motion, latest_id=latest)


def check_image(image):
    require(type(image) is bytes and (sha256(image).hexdigest(), contract.pilot_build_stamp(image)) == BUILD,
            "Wrong offline Pressure v5 build")


def review(data, *, image, case, boot, runs, regulator_session=None):
    """Supply independent binary, boot and UART identities, never values inferred from the log."""
    require(type(data) is bytes and case in ORDER, "Invalid review input")
    check_image(image)
    result = _decode(data, BUILD, case, boot, runs, regulator_session)
    return dict(**result, case=case, boot=boot, status="review", physical_qualification=False)


def decode_qualification(data, build, boot, runs, *, c02):
    """The supervisor supplies the verified installation and UART identities."""
    require(type(data) is bytes and build == contract.EXIT_REVIEW_BUILD, "Wrong qualification Pressure v5 build")
    return _decode(data, build, "C02" if c02 else "C01", boot, runs, None)


def decode_app(data, build, boot, runs, case, regulator_session):
    """The bound app plan supplies the case, build, SAFE boot and UART identities."""
    ready = {"C03": contract.c03_image_ready, "C04": contract.c04_image_ready,
             "D01+D02": contract.d12_image_ready, "D03": contract.d03_image_ready}
    require(type(data) is bytes and build == contract.EXIT_REVIEW_BUILD and case in ready and ready[case](),
            "Wrong app Pressure v5 build")
    return _decode(data, build, case, boot, runs, regulator_session)


def _decode(data, build, case, boot, runs, regulator_session):
    require(_positive(boot) and isinstance(runs, (tuple, list)) and len(runs) == (6 if case == "C01" else 3)
            and all(map(_positive, runs)), "Invalid boot or HELLO inventory")
    require(_positive(regulator_session) if case in EXIT else regulator_session is None,
            "Missing or unexpected regulator session")

    def read(take, identity, generation, shutdown, fresh):
        expected = int(generation == 2 and case in EXIT)
        take(f"exit {identity} boot={boot} count={expected}")
        return _terminal(take, identity, case, regulator_session, shutdown, fresh) if expected else None

    return perf._decode(data, tuple(runs), open_air=case == "C02", export_points=case == "C02",
                        app_pairs=None if case in ("C01", "C02") else app.PAIRS if case == "C04" else 0,
                        recorder_version=5, recorder_build=build, exit_reader=read)
