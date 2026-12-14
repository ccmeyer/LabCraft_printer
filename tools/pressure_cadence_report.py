"""Analyze a completed, open-air 2104 collector report offline."""

import argparse
import json
from pathlib import Path


def validate_attended_handshake(report):
    checks = report["host_checks"]
    required = {"hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done"}
    run_id = report["run_id"]
    correlated = [c["name"] for c in checks if c["name"] in required and c["details"].get("run_id") == run_id]
    if (type(run_id) is not int or sorted(correlated) != sorted(required)
            or any(c["pass"] is not True for c in checks)):
        raise ValueError("Missing or failed host check")
    details = {c["name"]: c["details"] for c in checks if c["name"] in required}
    ack = details["selftest_start_ack"]
    if (ack.get("transport_mode") != "queue_ack" or ack.get("reason") != "ok"
            or type(ack.get("seq32")) is not int or ack.get("observed_seq32") != ack["seq32"]
            or details["goodbye_done"].get("observed_seq32") != run_id):
        raise ValueError("Missing correlated start or shutdown acknowledgement")


def analyze(report):
    rows = report["results"]
    ids = [1006, 1041, 2148, 2104, *range(2150, 2170)]
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or [row["test_id"] for row in rows] != ids
            or any(row["pass"] is not True for row in rows)
            or report["summary"] != {"total": 24, "passed": 24, "failed": 0}):
        raise ValueError("Incomplete or unsuccessful open-air pressure run")
    validate_attended_handshake(report)
    stamp = rows[0]["metrics"].get("build_epoch")
    boot = rows[1]["metrics"].get("boot")
    if (rows[0]["name"] != "fw_build_info" or not isinstance(stamp, str) or not stamp
            or len(stamp) != rows[0]["metrics"].get("version_len") or rows[1]["name"] != "crash_record_retained_safe"
            or type(boot) is not int or not 0 < boot <= 0xffffffff):
        raise ValueError("Missing candidate build or boot witness")
    summary = rows[3]["metrics"]
    if (rows[2]["metrics"].get("channels") != 2 or [summary[k] for k in ("idle", "count", "complete")] != [1, 20, 1]
            or summary.get("limit") != "none"):
        raise ValueError("Missing regulator home, command completion or idle teardown")

    channels = {name: {"starts": 0, "worst_schedule_slip_ms": 0, "worst_nominal_slip_ms": 0, "max_start_age_ms": 0,
                       "freshness_only_holds": 0, "freshness_only_ms": 0, "fresh_but_unready_ms": 0,
                       "overlapping_or_unknown_ms": 0} for name in ("print", "refuel")}
    first_due = rows[4]["metrics"]["due"]
    previous_start = None
    first_us = previous_us = None
    gaps_us = []
    for i, row in enumerate(rows[4:]):
        m = row["metrics"]
        if not all(type(v) is int and 0 <= v <= 0xffffffff for v in m.values()):
            raise ValueError("Malformed timing observation")
        if m.get("done") != 1 or "start_us" not in m:
            raise ValueError(f"Missing timer completion or microsecond evidence for pulse {i + 1}")
        if first_us is None:
            first_us = m["start_us"]
        if previous_us is not None:
            gap = (m["start_us"] - previous_us) % (2**32)
            if not 25000 <= gap <= 90000000:
                raise ValueError(f"Invalid pulse spacing before pulse {i + 1} ({gap} us)")
            gaps_us.append(gap)
        previous_us = m["start_us"]
        duration = (m["start"] - m["first"]) % (2**32)
        waits = [m[k] for k in ("other_ms", "reg_ms", "stale_ms", "mixed_ms")]
        late = (m["start"] - m["due"]) % (2**32)
        elapsed = (m["start"] - first_due) % (2**32)
        # TIM5 and the HAL millisecond tick have independent origins and wrap.
        since_first = (m["start"] - rows[4]["metrics"]["start"]) % (2**32)
        elapsed_us = (m["start_us"] - first_us) % (2**32)
        if abs(elapsed_us - since_first * 1000) > 2000:
            raise ValueError(f"Inconsistent timer clocks for pulse {i + 1}")
        # Refuel preparation may begin two ticks before its firing deadline.
        prep_ms = 2 if i % 2 else 0
        if (m["ch"] != i % 2 or m["fresh"] != 1 or m["start_age"] > 20 or m["valid"] not in (0, 1)
                or row["name"] != "queued_pulse" or not (0 < m["mask"] < 16 and m["mask"] & 1)
                or any(wait and not (m["mask"] & (1 << k)) for k, wait in enumerate(waits))
                or abs(sum(waits) - duration) > 1 or duration > late + prep_ms or late > 90000 or elapsed > 90000
                or (previous_start is not None and elapsed <= previous_start)):
            raise ValueError(f"Inconsistent evidence for pulse {i + 1}")
        previous_start = elapsed
        ch = channels["refuel" if i % 2 else "print"]
        ch["starts"] += 1
        ch["worst_schedule_slip_ms"] = max(ch["worst_schedule_slip_ms"], late)
        ch["worst_nominal_slip_ms"] = max(ch["worst_nominal_slip_ms"], elapsed - 25 * i)
        ch["max_start_age_ms"] = max(ch["max_start_age_ms"], m["start_age"])
        ch["freshness_only_holds"] += bool(m["mask"] & 4)
        ch["freshness_only_ms"] += m["stale_ms"]
        ch["fresh_but_unready_ms"] += m["reg_ms"]
        ch["overlapping_or_unknown_ms"] += m["mixed_ms"]
    return {"channels": channels, "build_stamp": stamp, "boot": boot, "home_ms": rows[2]["metrics"].get("home_ms"),
            "min_start_gap_us": min(gaps_us), "completed_timers": len(rows) - 4,
            "first_due_to_last_start_ms": previous_start, "print_setup_ms": summary["p_setup"],
            "refuel_setup_ms": summary["r_setup"], "status": "complete"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(analyze(json.loads(args.report.read_bytes())), indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(2, f"Invalid pressure report: {exc}\n")
