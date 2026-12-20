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
    """Decode only a v2 shutdown block. The calling verifier binds and numbers all lines."""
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
    for metric, series in (("phase", pulses), ("pulseP", pulses[::2]), ("pulseR", pulses[1::2])):
        intervals = [(b["start_us"] - a["start_us"]) % 2**32 for a, b in zip(series, series[1:])]
        if session["intervals"][metric] != dict(n=len(intervals), min_us=min(intervals),
                                                mean_us=sum(intervals) // len(intervals), max_us=max(intervals)):
            raise ValueError(f"{metric} distribution differs from the full trace")
