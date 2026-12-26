"""Offline pressure timing reference and bounded shutdown evidence."""

import struct

# Start and gap in us, ordinal, four wait totals in ms, sample age in ms, reason mask.
# Channel is implicit in the strictly alternating, print-first workload.
SAMPLE = struct.Struct("<II5H2B")
LIMITS = {"adjacent": 75000, "print": 110000, "refuel": 110000}


def peak_windows(pulses, *, pairs):
    """Keep the earliest maximum per interval class, with both legs for a same-port gap.

    The input is either verified 2104 telemetry or synthetic test data. It must
    never be manufactured from the sustained recorder's aggregate histogram.
    """
    if type(pairs) is not int or pairs not in (10, 200):
        raise ValueError("Expected one reference workload")
    peaks = {key: dict(count=0, over=0, maximum_us=0) for key in LIMITS}
    previous = None
    for ordinal, row in enumerate(pulses, 1):
        port = (ordinal - 1) % 2
        fields = ("start_us", "ch", "done", "fresh", "reg_ms", "stale_ms", "mixed_ms",
                  "other_ms", "start_age", "mask")
        if (ordinal > pairs * 2 or any(type(row.get(k)) is not int for k in fields)
                or row["ch"] != port or row["done"] != 1 or row["fresh"] != 1
                or not 0 <= row["start_age"] <= 20 or not 0 < row["mask"] < 16 or not row["mask"] & 1):
            raise ValueError(f"Unverified pulse {ordinal}")
        gap = (row["start_us"] - previous["start_us"]) % (2**32) if previous else 0
        if previous and not 25000 <= gap <= 90000000:
            raise ValueError(f"Invalid adjacent interval ending at pulse {ordinal}")
        current = dict(start_us=row["start_us"], gap_us=gap, ordinal=ordinal,
                       reg_ms=row["reg_ms"], stale_ms=row["stale_ms"], mixed_ms=row["mixed_ms"],
                       other_ms=row["other_ms"], start_age=row["start_age"], mask=row["mask"])
        try:
            SAMPLE.pack(*current.values())
        except struct.error as exc:
            raise ValueError(f"Pulse {ordinal} cannot fit the proposed record") from exc

        def observe(key, duration, records):
            peak = peaks[key]
            peak["count"] += 1
            peak["over"] += int(duration > LIMITS[key])
            if duration > peak["maximum_us"]:
                peak.update(maximum_us=duration, ending_pulses=records)

        if previous:
            observe("adjacent", gap, [current])
            if ordinal >= 3:
                observe("refuel" if port else "print", previous["gap_us"] + gap, [previous, current])
        previous = current
    if previous is None or previous["ordinal"] != pairs * 2:
        raise ValueError("Truncated pulse train")
    return peaks


def short_reference(report):
    """Analyze the original short diagnostic separately from sustained app traffic."""
    from ... import pressure_cadence_report as cadence
    result = cadence.analyze(report)
    if result.get("completed_timers") != 20 or "staged_limit" in result:
        raise ValueError("Expected a full ten-pair diagnostic")
    return peak_windows((r["metrics"] for r in report["results"][4:]), pairs=10)


def read_windows(take, identity, pairs, starts, gaps, tails):
    """Decode the peak block shared by v2 and later recorders. The calling verifier binds and numbers all lines."""
    requested, done, *over = map(int, take(r"peaks pairs=(\d+) done=(\d+) over=(\d+),(\d+),(\d+)"))
    if requested != pairs or done != 2 * pairs or starts != [pairs, pairs]:
        raise ValueError("Wrong peak workload or incomplete timers")
    if not pairs:
        if any(over) or any(gaps[name]["n"] for name in ("phase", "pulseP", "pulseR")):
            raise ValueError("Unexpected peaks outside a train")
        return {}

    rows = []
    seen = {}
    for slot in range(5):
        fields = take(f"peak {slot} {identity}" + r" pulse=(\d+) start_us=(\d+) gap_us=(\d+)"
                      r" ms=(\d+),(\d+),(\d+),(\d+) age=(\d+) mask=(\d+)")
        n, start, gap, reg, stale, mixed, other, age, mask = map(int, fields)
        if (not 2 <= n <= done or not 0 <= start < 2**32
                or not 25000 <= gaps["phase"]["min_us"] <= gap <= gaps["phase"]["max_us"] <= 90000000
                or age > 20 or not mask & 1 or mask > 15
                or any(value > 65535 or (value and not mask & bit)
                       for value, bit in zip((reg, stale, mixed, other), (2, 4, 8, 1)))
                or (reg + stale + mixed + other) * 1000 > gap + 2000):
            raise ValueError(f"Invalid pressure peak slot {slot}")
        row = dict(ordinal=n, start_us=start, gap_us=gap, reg_ms=reg, stale_ms=stale,
                   mixed_ms=mixed, other_ms=other, start_age=age, mask=mask)
        if seen.setdefault(n, row) != row:
            raise ValueError("Disagreement between overlapping peak windows")
        rows.append(row)

    # Within the bounded workload there can be at most one TIM5 rollover.
    # Check timing even if two retained pulses are in different windows.
    known = sorted(seen)
    for a, b in zip(known, known[1:]):
        elapsed = (seen[b]["start_us"] - seen[a]["start_us"]) % 2**32
        unknown = b - a - 1
        remainder = elapsed - seen[b]["gap_us"]
        if not unknown * gaps["phase"]["min_us"] <= remainder <= unknown * gaps["phase"]["max_us"]:
            raise ValueError("Peak timestamps disagree with measured intervals")

    result = {}
    for index, (key, metric) in enumerate(zip(LIMITS, ("phase", "pulseP", "pulseR"))):
        legs = rows[2 * index - 1:2 * index + 1] if index else rows[:1]
        end = legs[-1]["ordinal"]
        if index and (end != legs[0]["ordinal"] + 1 or end % 2 != index % 2):
            raise ValueError(f"Wrong {key} pulse order")
        peak = sum(x["gap_us"] for x in legs)
        limit = LIMITS[key]
        summary = gaps[metric]
        count = (pairs if index else 2 * pairs) - 1
        # The recorder floors its mean in microseconds. Even this lower
        # bound on the sum must fit below the next whole mean.
        minimum_sum = ((count - over[index]) * summary["min_us"]
                       + over[index] * max(limit + 1, summary["min_us"]))
        if over[index]:
            minimum_sum += peak - max(limit + 1, summary["min_us"])
        if (summary["n"] != count or summary["min_us"] < (50000 if index else 25000)
                or minimum_sum >= (summary["mean_us"] + 1) * count
                or peak != summary["max_us"] or over[index] > tails[metric]
                or bool(over[index]) != (peak > limit)
                or (over[index] == count) != (summary["min_us"] > limit)):
            raise ValueError(f"Inconsistent {key} peak summary")
        result[key] = dict(count=count, over=over[index], maximum_us=peak, ending_pulses=legs)
    return result


def compare_trace(session, trace):
    """Require a complete, independently supplied MCU-time trace for this same train."""
    pairs = session["starts"][0]
    if (type(trace.get("run_id")) is not int or type(trace.get("generation")) is not int
            or trace["run_id"] != session["run_id"] or trace["generation"] != session["generation"]):
        raise ValueError("Wrong peak reference session")
    pulses = trace["pulses"]
    if peak_windows(pulses, pairs=pairs) != session["peak_windows"]:
        raise ValueError("Peak windows differ from the full trace")
    if session.get("recorder_version") in (4, 5):
        # C02 exports an idle snapshot. C04 must finish strictly before vent.
        window = session["shutdown"]
        origin = window["origin_us"]
        limit = (session["export"]["idle"]["ms"] * 1000 + 2000 if pairs == 10 else
                 (window["ports"][0]["open_us"] - origin) % 2**32 - 1)
        ticks = [(pulse["start_us"] - origin) % 2**32 for pulse in pulses]
        if ticks != sorted(ticks) or ticks[-1] > limit:
            raise ValueError("Pulse train outside the recorded pre-shutdown interval")
    for metric, series in (("phase", pulses), ("pulseP", pulses[::2]), ("pulseR", pulses[1::2])):
        intervals = [(b["start_us"] - a["start_us"]) % 2**32 for a, b in zip(series, series[1:])]
        if session["intervals"][metric] != dict(n=len(intervals), min_us=min(intervals),
                                                mean_us=sum(intervals) // len(intervals), max_us=max(intervals)):
            raise ValueError(f"{metric} distribution differs from the full trace")


# StackType_t words for the pinned HIL-6E build. The offline resource check
# uses bytes. Home workers appear only after the first home in this boot.
STACK_WORDS = {
    "MotorInit": 256, "Heartbeat": 192, "Pressure": 256, "PRNT": 384,
    "PRegP": 1024, "PRegR": 1024, "Status": 512, "Wdog": 384, "LED": 192,
    "LEDFade": 192, "Orch": 5120, "IDLE": 192, "Tmr Svc": 256,
    "HomeX": 768, "HomeY": 768, "HomeZ": 768, "HomePR_P": 768, "HomePR_R": 768,
}


def recorder_costs(measured, size, drain_s):
    """Summarize all verified shutdown generations. Offline fixtures have no measured drain."""
    version = measured["sessions"][0]["recorder_version"]
    if version not in (4, 5) or any(row["recorder_version"] != version for row in measured["sessions"]):
        raise ValueError("Mixed recorder costs")
    return dict(version=version, bytes=size, drain_s=drain_s, generations=[
        dict(run=row["run_id"], generation=row["generation"], elapsed_ms=row["elapsed_ms"],
             visits=sum(len(p["visits"]) for p in row["shutdown"]["ports"]),
             max_us={k: row["intervals"][k]["max_us"] for k in ("freshP", "freshR", "dispatch", "ackwait")},
             update_us=row["update_max_us"], critical_us=row["critical_max_us"], scan_us=row["scan_us"],
             free_words=row["stack_words"], minimum_heap_bytes=row["minimum_heap_bytes"],
             **(dict(updates=row["updates"], arm_decisions=row["critical_counts"]["arm"]) if version == 5 else {}))
        for row in measured["sessions"]])


def screen_memory(session, *, allocations=STACK_WORDS):
    """Report provisional headroom concerns after collection."""
    review = []
    prefix = f"Generation {session['generation']}"
    for name, free in session["stack_words"].items():
        allocated = allocations[name]
        if free > allocated:
            raise ValueError(f"{prefix} impossible free stack for {name}")
        if 4 * free < allocated:
            review.append(f"{prefix} {name} only {free}/{allocated} words free")
    if session["minimum_heap_bytes"] < 12000:
        review.append(f"{prefix} minimum heap {session['minimum_heap_bytes']} bytes")
    return review


def screen_campaign(sessions, trains=(), *, app=False):
    """Screen a verified peak capture. Keep excursions distinct from invalid evidence."""
    from statistics import median

    if len(sessions) != (3 if app else 1 + 2 * len(trains) if trains else 6):
        raise ValueError("Incomplete peak campaign")
    review, spans = [], []
    vent_spike = None
    version = sessions[0]["recorder_version"]
    for gen, session in enumerate(sessions, 1):
        if (version not in (2, 3, 4, 5) or session["generation"] != gen or session["recorder_version"] != version
                or (version >= 4) != ("shutdown" in session)
                or (version == 5) != ("vacuum_exit" in session)):
            raise ValueError("Mixed recorder generations")
        prefix = f"Generation {gen}"
        review.extend(screen_memory(session))
        if app and gen == 2:
            # replay.observations applies the app budgets, including status and ACK.
            continue
        active = bool(trains) and gen >= 3 and gen % 2 == 1
        gaps = session["intervals"]
        sensor = 15000 if active else 20000
        limits = dict(freshP=sensor, freshR=sensor, dispatch=12000, ackwait=60000,
                      update=5, critical=25, stack_scan=5000)
        maxima = {key: row["max_us"] for key, row in gaps.items() if row["n"]}
        maxima.update(update=session["update_max_us"], critical=max(session["critical_max_us"].values()),
                      stack_scan=session["scan_us"])
        if active:
            raw = trains[(gen - 3) // 2]
            pulses = [r["metrics"] for r in raw["results"][4:]]
            compare_trace(session, dict(run_id=raw["run_id"], generation=gen, pulses=pulses))
            if version in (4, 5) and not app and len(trains) == 1:
                from .shutdown import c02_vent_spike
                vent_spike = c02_vent_spike(sessions, sensor)
                if vent_spike:
                    # Screen the cumulative pre-vent interval separately.
                    # The recorder and receipt retain the actual maximum.
                    maxima["freshP"] = vent_spike["through_export_gap_us"]
            spans.append((pulses[-1]["start_us"] - pulses[0]["start_us"]) % 2**32)
            limits.update(loopP=6000, loopR=6000, phase=LIMITS["adjacent"],
                          pulseP=LIMITS["print"], pulseR=LIMITS["refuel"])
        for key, limit in limits.items():
            if maxima.get(key, 0) > limit:
                review.append(f"{prefix} {key} peak {maxima[key]} us exceeds {limit} us")
    result = dict(review=review)
    if vent_spike:
        result["vent_spike"] = vent_spike
    if spans:
        result.update(matched_trains=len(spans), spans_us=spans, median_us=median(spans))
        if any(span * 95 > 619914 * 100 for span in spans):
            review.append(f"Short train outside 5% rate budget. Median {median(spans)} us, spans {spans} us")
    return result
