"""Offline sizing experiment for delayed pulses. No transport or firmware format."""

import struct

from ... import pressure_cadence_report as cadence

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
    result = cadence.analyze(report)
    if result.get("completed_timers") != 20 or "staged_limit" in result:
        raise ValueError("Expected a full ten-pair diagnostic")
    return peak_windows((r["metrics"] for r in report["results"][4:]), pairs=10)
