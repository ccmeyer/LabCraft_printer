"""Offline Pressure v5 replay for a single candidate. Contains no run authority."""

from hashlib import sha256

from tools import hil_pilot_contract as contract, pressure_performance_log as perf
from .. import app_pressure_report as app
from .batch import require
from .dry_exit import MASK, check_observations


# This is a local analysis identity. No admission checks import it.
BUILD = ("fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
         "Dec 21 2026 18:37:59")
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
    result = check_observations(slots, fence, handoff, switch, motion, decision, latest, tick_slack=2)
    # HELLO gives HAL and TIM5 the same session origin. Compare offsets, never
    # absolute timer values or synthetic status clocks. Shutdown must come last.
    first_open = (shutdown["ports"][0]["open_us"] - shutdown["origin_us"]) & MASK
    require(decision < 36000 and (request + decision) * 1000 <= first_open + 2000,
            "Late EXIT or overlap with shutdown")
    require(0 < ((latest - fence) & MASK) <= fresh["n"] + 1, "EXIT exceeds acquisition inventory")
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


def review(data, *, image, case, boot, runs, regulator_session=None):
    """Supply independent binary, boot and UART identities, never values inferred from the log."""
    require(type(data) is bytes and type(image) is bytes and case in ORDER, "Invalid review input")
    require((sha256(image).hexdigest(), contract.pilot_build_stamp(image)) == BUILD,
            "Wrong offline Pressure v5 build")
    require(_positive(boot) and isinstance(runs, (tuple, list)) and len(runs) == (6 if case == "C01" else 3)
            and all(map(_positive, runs)), "Invalid boot or HELLO inventory")
    require(_positive(regulator_session) if case in EXIT else regulator_session is None,
            "Missing or unexpected regulator session")

    def read(take, identity, generation, shutdown, fresh):
        expected = int(generation == 2 and case in EXIT)
        take(f"exit {identity} boot={boot} count={expected}")
        return _terminal(take, identity, case, regulator_session, shutdown, fresh) if expected else None

    result = perf._decode(data, tuple(runs), open_air=case == "C02", export_points=case == "C02",
                          app_pairs=None if case in ("C01", "C02") else app.PAIRS if case == "C04" else 0,
                          recorder_version=5, recorder_build=BUILD, exit_reader=read)
    return dict(**result, case=case, boot=boot, status="review", physical_qualification=False)
