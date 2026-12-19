"""Analyze a completed, open-air 2104 collector report offline."""

import argparse
import json
from pathlib import Path

if __package__:
    from .hil_pilot_contract import STAGED_SETTINGS
else:
    from hil_pilot_contract import STAGED_SETTINGS


TRACE_FILE = "pressure-trace-2104.json"
TRACE_NAME = "pressure_recovery_trace_dual_interleaved"
# PressureQualificationMath at 1.0/0.5 psi and the per-port defaultReadyTolRaw.
HOME_BANDS = ((2512, 4), (2075, 8))
# Only the initial staged print setup gets the wider (~0.05 psi) allowance.
STAGED_SETUP_TOLERANCE = (44, 8)
PRINT_LIMIT, REFUEL_LIMIT, PARTNER_LIMIT = 12750, 7400, 13150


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


def _timer_evidence(rows):
    """Preserve the exact failing transition even when the MCU also rejected it."""
    gaps = []
    previous_us = first_us = None
    for i, row in enumerate(rows):
        m = row["metrics"]
        if "start_us" not in m or "done" not in m:
            raise ValueError(f"Missing timer completion or microsecond evidence for pulse {i + 1}")
        if (type(m["done"]) is not int or m["done"] != 1
                or any(type(m.get(key)) is not int or not 0 <= m[key] <= 0xffffffff
                       for key in ("start_us", "start"))):
            raise ValueError(f"Unverified timer completion or timestamp for pulse {i + 1}")
        now = m["start_us"]
        if first_us is None:
            first_us = now
        if previous_us is not None:
            gap = (now - previous_us) % (2**32)
            if not 25000 <= gap <= 90000000:
                source, target = ("print", "refuel") if i % 2 else ("refuel", "print")
                raise ValueError(f"Invalid spacing before pulse {i + 1}: {source} {i} at {previous_us} us "
                                 f"to {target} {i + 1} at {now} us ({gap} us)")
            gaps.append(gap)
        previous_us = now
        # TIM5 and the HAL tick have independent origins and wrap independently.
        since_first = (m["start"] - rows[0]["metrics"]["start"]) % (2**32)
        elapsed_us = (now - first_us) % (2**32)
        if abs(elapsed_us - since_first * 1000) > 2000:
            raise ValueError(f"Inconsistent timer clocks for pulse {i + 1}")
    return gaps


def analyze(report):
    rows = report["results"]
    staged = bool(rows and {"limit_2104", "l_port"} & rows[0]["metrics"].keys())
    ids = [1006, 1041, 2148, 2104, *range(2150, 2153 if staged else 2170)]
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or [row["test_id"] for row in rows] != ids):
        raise ValueError("Incomplete or unsuccessful open-air pressure run")
    gaps = [] if staged else _timer_evidence(rows[4:])
    if (any(row["pass"] is not True for row in rows)
            or report["summary"] != {"total": len(ids), "passed": len(ids), "failed": 0}):
        raise ValueError("Incomplete or unsuccessful open-air pressure run")
    validate_attended_handshake(report)
    stamp = rows[0]["metrics"].get("build_epoch")
    boot = rows[1]["metrics"].get("boot")
    if (rows[0]["name"] != "fw_build_info" or not isinstance(stamp, str) or not stamp
            or len(stamp) != rows[0]["metrics"].get("version_len") or rows[1]["name"] != "crash_record_retained_safe"
            or type(boot) is not int or not 0 < boot <= 0xffffffff):
        raise ValueError("Missing candidate build or boot witness")
    summary = rows[3]["metrics"]
    qualified = rows[0]["metrics"].get("pr_qual") == 1
    if staged:
        try:
            result = _staged_limit(report)
        except KeyError as exc:
            raise ValueError(f"Missing staged observation {exc}") from exc
        return dict(status="complete", build_stamp=stamp, boot=boot, home_ms=rows[2]["metrics"]["home_ms"],
                    min_start_gap_us=summary["min_us"], completed_timers=summary["done"], staged_limit=result)
    if qualified:
        home = verify_train(report)
    if (rows[2]["metrics"].get("channels") != 2 or [summary[k] for k in ("idle", "count", "complete")] != [1, 20, 1]
            or summary.get("limit") != "none"):
        raise ValueError("Missing regulator home, command completion or idle teardown")

    channels = {name: {"starts": 0, "worst_schedule_slip_ms": 0, "worst_nominal_slip_ms": 0, "max_start_age_ms": 0,
                       "freshness_only_holds": 0, "freshness_only_ms": 0, "fresh_but_unready_ms": 0,
                       "overlapping_or_unknown_ms": 0} for name in ("print", "refuel")}
    first_due = rows[4]["metrics"]["due"]
    previous_start = None
    for i, row in enumerate(rows[4:]):
        m = row["metrics"]
        if not all(type(v) is int and 0 <= v <= 0xffffffff for v in m.values()):
            raise ValueError("Malformed timing observation")
        duration = (m["start"] - m["first"]) % (2**32)
        waits = [m[k] for k in ("other_ms", "reg_ms", "stale_ms", "mixed_ms")]
        late = (m["start"] - m["due"]) % (2**32)
        elapsed = (m["start"] - first_due) % (2**32)
        if (m["ch"] != i % 2 or m["fresh"] != 1 or m["start_age"] > 20 or m["valid"] not in (0, 1)
                or row["name"] != "queued_pulse" or not (0 < m["mask"] < 16 and m["mask"] & 1)
                or any(wait and not (m["mask"] & (1 << k)) for k, wait in enumerate(waits))
                or abs(sum(waits) - duration) > 1 or duration > late + 2 * (i % 2) or late > 90000 or elapsed > 90000
                or (previous_start is not None and elapsed <= previous_start)):
            raise ValueError(f"Inconsistent evidence for pulse {i + 1}")
        previous_start = elapsed
        ch = channels["refuel" if i % 2 else "print"]
        if qualified:
            # Software position and the GPIO command at the timer start.
            ch.setdefault("positions", []).append(m["pos"])
        ch["starts"] += 1
        ch["worst_schedule_slip_ms"] = max(ch["worst_schedule_slip_ms"], late)
        ch["worst_nominal_slip_ms"] = max(ch["worst_nominal_slip_ms"], elapsed - 25 * i)
        ch["max_start_age_ms"] = max(ch["max_start_age_ms"], m["start_age"])
        ch["freshness_only_holds"] += bool(m["mask"] & 4)
        ch["freshness_only_ms"] += m["stale_ms"]
        ch["fresh_but_unready_ms"] += m["reg_ms"]
        ch["overlapping_or_unknown_ms"] += m["mixed_ms"]
    if qualified:
        for name, ch in channels.items():
            port = name[0]
            ch["home"] = dict(start_steps=home[port + "_pos"], seek_steps=home[port + "_seek"],
                              release_steps=home[port + "_rel"], release_ms=home[port + "_ms"],
                              end_steps=home[port + "_end"])
            ch["setup_ms"] = dict(first_position_change=summary[port + "m"], rise_1_count=summary[port + "1"],
                                  rise_5_counts=summary[port + "5"], settled=summary[port + "_setup"])
    result = {"channels": channels, "build_stamp": stamp, "boot": boot, "home_ms": rows[2]["metrics"].get("home_ms"),
              "min_start_gap_us": min(gaps), "completed_timers": len(gaps) + 1,
              "first_due_to_last_start_ms": previous_start, "print_setup_ms": summary["p_setup"],
              "refuel_setup_ms": summary["r_setup"], "status": "complete"}
    build = rows[0]["metrics"]
    if "home_2104" in build or "h_port" in build or any(
            k.startswith("h_") for row in rows[4:] for k in row["metrics"]):
        result["automatic_home"] = _automatic_home(rows)
    return result


def _automatic_home(rows):
    """Independently replay the one-shot witness, including HAL tick wrap."""
    build = rows[0]["metrics"]
    port = build.get("h_port")
    if (type(port) is not int or port not in (0, 1) or port != rows[2]["metrics"].get("trace_ch")
            or any(build.get(k) != 1 for k in ("home_2104", "pr_qual", "trace_2104")) or "timer_2104" in build):
        raise ValueError("Missing or mismatched automatic home identity")
    pulses = [r["metrics"] for r in rows[4:]]
    # Older captures do not advertise the interrupted print allowance.
    summary = rows[3]["metrics"]
    cap_after = summary.get("pcap", PRINT_LIMIT)
    if any(k in summary for k in ("why", "fault", "was")):
        raise ValueError("Unexpected failure fields in completed automatic home")
    if "pcap" in summary and (type(cap_after) is not int or cap_after != (PARTNER_LIMIT if port else PRINT_LIMIT)):
        raise ValueError("Unexpected automatic home travel allowance")
    fields = ({"h_after", "h_limit", "h_pos"}, {"h_trip", "h_pause"}, {"h_close", "h_vent"},
              {"h_ready", "h_age"}, {"h_raw", "h_from"}, {"h_seek", "h_end"}, {"h_rel", "h_ms"})
    h = {}
    for i, m in enumerate(pulses):
        values = {k: v for k, v in m.items() if k.startswith("h_")}
        if values.keys() != (fields[i] if i < len(fields) else set()):
            raise ValueError("Incomplete automatic home witness")
        h.update(values)
    anchor = pulses[port]["pos"]
    low, high, cap = (5800, 6800, REFUEL_LIMIT) if port else (11000, 12200, PRINT_LIMIT)
    after = h["h_after"]
    if (after not in range(4, 17, 2) or not low <= anchor <= high or h["h_limit"] != anchor + 120
            or not h["h_limit"] <= h["h_pos"] <= cap or not 0 < h["h_from"] <= cap
            or not h["h_seek"] or h["h_rel"] not in range(400, 6401, 400) or h["h_end"] != 100
            or h["h_pause"] != 1 or h["h_vent"] != 1):
        raise ValueError("Invalid automatic home trip, pause or switch release")
    for i, m in enumerate(pulses):
        ceiling = REFUEL_LIMIT if i % 2 else cap_after if i >= after else PRINT_LIMIT
        if m["pos"] > ceiling:
            raise ValueError("Excessive automatic home travel")

    def elapsed(tick):
        return (tick - pulses[0]["start"]) % (2**32)
    trip, closed, ready = (elapsed(h[k]) for k in ("h_trip", "h_close", "h_ready"))
    restart = elapsed(pulses[after]["start"])
    selected = elapsed(pulses[after + port]["start"])
    target, tolerance = HOME_BANDS[port]
    if (not elapsed(pulses[after - 1]["start"]) < trip < closed <= restart
            or not closed < ready <= selected or h["h_age"] > 20 or h["h_age"] >= ready - closed
            or abs(h["h_raw"] - target) > tolerance or not 0 < h["h_ms"] <= closed - trip
            or elapsed(pulses[-1]["start"]) >= 12000):
        raise ValueError("Invalid automatic home timing, vent closure or fresh pressure recovery")
    return dict(channel=("print", "refuel")[port], completed_pairs=after // 2, first_steps=anchor,
                home_ms=closed - trip, recovery_ms=ready - closed, next_selected_ms=selected - ready,
                partner_started_before_ready=restart < ready, witness=h)


def _staged_limit(report):
    rows = report["results"]
    build = rows[0]["metrics"]
    port = build.get("l_port")
    if (type(port) is not int or port not in (0, 1) or rows[2]["name"] != "pressure_home"
            or any(build.get(k) != 1 for k in ("limit_2104", "attended_2104", "pr_qual", "trace_2104"))
            or {"home_2104", "timer_2104", "h_port"} & build.keys()):
        raise ValueError("Wrong staged build or channel")
    home = verify_train(report, staged=True)
    m, a, b, c = (r["metrics"] for r in rows[3:])
    if (home["channels"] != 2 or home["trace_ch"] != port
            or any(type(n) is not int or not 0 <= n <= 0xffffffff for r in rows[3:] for n in r["metrics"].values())
            or any(r["name"] != "queued_pulse" or r["metrics"]["ch"] != port for r in rows[4:])):
        raise ValueError("Invalid staged measurements")
    target, tolerance = HOME_BANDS[port]
    channel = ("print", "refuel")[port]
    _, _, max_starts = STAGED_SETTINGS[channel]
    if (m["idle"] != 1 or m["complete"] != 1 or m["fault"] or m["phase"] != 8 or m["stage"] != 70000
            or not 0 < m["after"] <= max_starts - 3 or m["after"] + 3 != m["count"] or m["count"] != m["done"]
            or not 50000 <= m["min_us"] <= 15000000 or m["age"] > 20 or not 0 < m["run"] <= 80000
            or not 0 < m["sc"] < 512 or not 0 < m["ec"] < 192 or not 1550 <= a["ambient"] <= 1725
            or not 0 < a["move"] <= 25021 or not 100 <= a["setup"] <= 15001
            or abs(a["settled"] - target) > STAGED_SETUP_TOLERANCE[port] or not 70000 <= a["first"] < 95000
            or not a["first"] <= a["trip"] == a["stop"] <= 100000):
        raise ValueError("Incomplete staged travel, timer or idle evidence")
    if m["origin"] == 2:
        matched = (b["raw"] == b["confirm"] == 1 and b["edge"] == a["trip"] < 100000
                   and (a["at"] - b["edge_at"]) % (2**32) <= 150 and not (b["step"] or b["limit"] or b["limit_at"]))
    else:
        matched = (m["origin"] == b["step"] == 1 and b["limit"] == a["trip"] == 100000
                   and (a["at"] - b["limit_at"]) % (2**32) <= 150 and not (b["raw"] or b["confirm"] or b["edge"] or b["edge_at"]))
    if not matched:
        raise ValueError("Ambiguous or missing natural trigger")
    closed = (c["close"] - a["at"]) % (2**32)
    recovered = (c["ready"] - c["close"]) % (2**32)
    delay = (a["start"] - c["ready"]) % (2**32)
    if (b["release"] != 1 or c["pause"] != 1 or c["vent"] != 1 or not c["seek"]
            or c["rel"] not in range(400, 6401, 400) or c["end"] != 100 or not 0 < closed <= 12000
            or not c["fresh"] < recovered <= 10000 or c["fresh"] > 20 or delay >= 10000
            or abs(c["sample"] - target) > tolerance):
        raise ValueError("Missing home, switch release or fresh recovery")
    for i, pulse in enumerate((a, b, c)):
        if pulse["age"] > m["age"] or not 0 < pulse["pos"] < 20000:
            raise ValueError("Stale or out-of-range continuation")
        if i:
            prior = (a, b)[i-1]
            gap = (pulse["start_us"] - prior["start_us"]) % (2**32)
            dt = (pulse["start"] - prior["start"]) % (2**32)
            if not m["min_us"] <= gap <= 15000000 or abs(dt * 1000 - gap) > 2000:
                raise ValueError("Invalid continuation timing")
    if (c["start"] - a["at"]) % (2**32) > m["run"]:
        raise ValueError("Continuation exceeds train time")
    return dict(channel=channel, origin="switch" if m["origin"] == 2 else "step",
                first_steps=a["first"], stop_steps=a["stop"], completed_before=m["after"],
                home_ms=closed, recovery_ms=recovered, next_selected_ms=delay, continuation=[a, b, c])


def verify_train(report, ordinal=None, *, staged=False):
    """Pressure builds start on refuel and switch the recorder after each success."""
    home = report["results"][2]["metrics"]
    summary = report["results"][3]["metrics"]
    if (report["results"][0]["metrics"].get("pr_qual") != 1
            or type(home.get("trace_ch")) is not int or home["trace_ch"] not in (0, 1)
            or (ordinal is not None and home["trace_ch"] != ordinal % 2)):
        raise ValueError("Missing or unexpected pressure recorder channel")
    if type(home.get("home_ms")) is not int or not 0 <= home["home_ms"] <= 0xffffffff:
        raise ValueError("Missing home timing")
    for port in ("p", "r"):
        for field in ("pos", "seek", "rel", "ms", "end"):
            value = home.get(f"{port}_{field}")
            if type(value) is not int or not -(2**31) <= value < 2**31 or (field != "pos" and value < 0):
                raise ValueError("Incomplete pressure home evidence")
        if not 0 < home[f"{port}_rel"] <= 6400 or home[f"{port}_rel"] % 400:
            raise ValueError("Unexpected pre-fine backoff")
        if home[f"{port}_end"] != 100:
            raise ValueError("Unexpected final home backoff")
        if home[f"{port}_ms"] > home["home_ms"]:
            raise ValueError("Release time exceeds total home time")
        if staged:
            continue
        setup = summary.get(port + "_setup")
        if type(setup) is not int or not 0 <= setup <= 0xffffffff:
            raise ValueError("Missing setup duration")
        for suffix in ("m", "1", "5"):
            value = summary.get(port + suffix)
            if type(value) is not int or not -1 <= value <= setup:
                raise ValueError("Invalid setup observation")
        if summary[port + "5"] >= 0 and not 0 <= summary[port + "1"] <= summary[port + "5"]:
            raise ValueError("Pressure rise timestamps out of order")
    if staged:
        return home
    for pulse in report["results"][4:]:
        m = pulse["metrics"]
        if (type(m.get("pos")) is not int or not 0 <= m["pos"] < 100000
                or type(m.get("vent")) is not int or m["vent"] != 0):
            raise ValueError("Missing position, travel boundary or vent open at pulse start")
    return home


def assess_vented_staging(traces, channel, *, proposed_position, verified_travel,
                          stopping_allowance, setup_allowance):
    """Screen a proposed Test 5 position offline. Never emit or authorize a move.

    All input bounds are in controller steps from the same verified home.
    Setup allowance must independently bound repressurization and settling.
    Measurements at home can disprove a bound, but cannot establish it near end of travel.
    """
    limit = 100000  # PressureRegulator::_stepLimit, unchanged in qualification.
    if channel not in ("print", "refuel") or not traces:
        raise ValueError("Select one measured regulator")
    bounds = (proposed_position, verified_travel, stopping_allowance, setup_allowance)
    if not all(type(value) is int and 0 < value <= 0x7fffffff for value in bounds):
        raise ValueError("Missing positive, independently verified travel bounds")
    if limit + stopping_allowance >= verified_travel:
        raise ValueError("Insufficient overrun margin at the automatic home threshold")
    if proposed_position + setup_allowance >= limit:
        raise ValueError("Repressurization could trigger homing before the first pulse")
    seen = set()
    starts, trains = [], []
    for trace in traces:
        if (trace["recorded_channel"] != channel or trace["run_id"] in seen
                or trace["build_stamp"] != traces[0]["build_stamp"] or trace["boot"] != traces[0]["boot"]):
            raise ValueError("Mixed or duplicate staging evidence")
        seen.add(trace["run_id"])
        positions = trace["pulse_positions"][channel]
        end = trace["home"][channel[0] + "_end"]
        if (len(positions) != 10 or end != 100
                or not all(type(v) is int and end <= v < limit for v in positions)
                or positions[-1] <= positions[0]):
            raise ValueError("Missing or inconclusive forward travel evidence")
        starts.append(positions[0] - end)
        trains.append(positions[-1] - positions[0])
    if max(starts) >= setup_allowance:
        raise ValueError("Setup allowance does not cover the measured travel with margin")
    return dict(channel=channel, observations=len(seen), maximum_observed_setup=max(starts),
                minimum_observed_train_travel=min(trains), remaining_after_setup_bound=limit - proposed_position - setup_allowance,
                physical_verification_required=True)


def _decode_streams(report, *, passed):
    """The existing chunk verdict must agree with the requested evidence path."""
    if __package__:
        from . import run_selftest as uart
    else:
        import run_selftest as uart

    run = report["run_id"]
    row = report["results"][3]
    counts = row["metrics"]
    if (not 0 < run <= 0xffffffff or row["name"] != TRACE_NAME[:32]
            or report["results"][0]["metrics"].get("trace_2104") != 1):
        raise ValueError("Missing attended 2104 trace identity")
    # V1 wire record sizes, recorder capacities and 80-byte export chunks from Diagnostics.cpp.
    streams = {uart.TRACE_KIND_SAMPLES: ("samples", uart.TRACE_FORMAT_SAMPLE_V1, counts.get("sc"), 20, 512),
               uart.TRACE_KIND_EVENTS: ("events", uart.TRACE_FORMAT_EVENT_V1, counts.get("ec"), 8, 192)}
    for name, _, count, _, capacity in streams.values():
        if type(count) is not int or not 0 < count <= capacity:
            raise ValueError(f"Invalid captured {name} count: {count}")
    parts = {kind: {} for kind in streams}
    for encoded in report["trace_frames_hex"]:
        frame = bytes.fromhex(encoded)
        fields = uart.parse_tlvs(frame[2:])
        if (frame[:1] != bytes([uart.CMD_SELFTEST_RESULT]) or sum(2 + len(v) for v in fields.values()) != len(frame) - 2
                or fields.get(uart.TAG_TEST_ID) != (2104).to_bytes(2, "little")
                or fields.get(uart.TAG_NAME) != TRACE_NAME.encode() or fields.get(uart.TAG_PASS) != bytes([passed])
                or fields.get(uart.TAG_RUN_ID) != run.to_bytes(4, "little")):
            raise ValueError("Malformed or unrelated 2104 trace frame")
        kind = uart._tlv_u8(fields, uart.TAG_TRACE_KIND)
        if kind not in streams:
            raise ValueError("Unexpected 2104 trace kind")
        name, fmt, count, size, _ = streams[kind]
        total = (count * size + 79) // 80
        index_bytes = fields.get(uart.TAG_TRACE_CHUNK_INDEX, b"")
        index = int.from_bytes(index_bytes, "little")
        chunk = fields.get(uart.TAG_TRACE_PAYLOAD, b"")
        if (fields.get(uart.TAG_TRACE_FORMAT) != bytes([fmt]) or len(index_bytes) != 2 or index >= total
                or fields.get(uart.TAG_TRACE_CHUNK_TOTAL) != total.to_bytes(2, "little")
                or len(chunk) != min(80, count * size - index * 80)):
            raise ValueError(f"Invalid {name} chunk header or length at index {index}")
        if parts[kind].setdefault(index, chunk) != chunk:
            raise ValueError(f"Conflicting {name} chunk at index {index}")
    artifact = {"chunks": {}}
    for kind, (name, fmt, count, size, _) in streams.items():
        expected = range((count * size + 79) // 80)
        missing = set(expected).difference(parts[kind])
        if missing:
            raise ValueError(f"Missing {name} chunks: {sorted(missing)}")
        artifact[name] = uart.decode_trace_payload(kind, fmt, b"".join(parts[kind][i] for i in expected))
        if len(artifact[name]) != count:
            raise ValueError(f"Decoded {name} count differs from the MCU count")
        artifact["chunks"][name] = len(expected)
    return artifact


def decode_export(report):
    """A qualification trace always requires the full passing train."""
    cadence = analyze(report)
    run = report["run_id"]
    counts = report["results"][3]["metrics"]
    home = report["results"][2]["metrics"]
    # Legacy LAB-95 images exported print only.
    channel = home.get("trace_ch", 0)
    if type(channel) is not int or channel not in (0, 1):
        raise ValueError("Invalid recorded pressure channel")
    artifact = dict(test_id=2104, selector=2149, recorded_channel=("print", "refuel")[channel], name=TRACE_NAME, run_id=run, build_stamp=cadence["build_stamp"],
                    boot=cadence["boot"], summary=counts, chunks={})
    artifact["timer_starts_us"] = [row["metrics"]["start_us"] for row in report["results"][4:]]
    artifact["completed_timers"] = cadence["completed_timers"]
    if "staged_limit" in cadence:
        artifact.update(home=dict(home), staged_limit=cadence["staged_limit"])
        artifact["continuation_starts_us"] = artifact.pop("timer_starts_us")
        artifact.update(_decode_streams(report, passed=True))
        _verify_home_trace(artifact, channel)
        return artifact
    if "automatic_home" in cadence:
        if counts["sc"] >= 512 or counts["ec"] >= 192:
            raise ValueError("Automatic home recorder reached capacity")
        artifact["automatic_home"] = cadence["automatic_home"]
    if "trace_ch" in home and report["results"][0]["metrics"].get("pr_qual") != 1:
        raise ValueError("Missing Pressure qualification capability")
    if "trace_ch" in home:
        artifact["home"] = dict(home)
        artifact["pulse_positions"] = {port: row["positions"] for port, row in cadence["channels"].items()}
    artifact.update(_decode_streams(report, passed=True))
    if "automatic_home" in artifact:
        _verify_home_trace(artifact, channel)
    return artifact


def failure_evidence(report):
    """Recover a failed 2104 snapshot independently of any qualification verdict."""
    rows = report["results"]
    if (len(rows) < 4 or len(rows) > 24 or report["profile"] != "FULL"
            or report["aborted"] is not False or report.get("reset_report") or report.get("startup_reset_report")
            or [r["test_id"] for r in rows] != [1006, 1041, 2148, 2104, *range(2150, 2150 + len(rows) - 4)]
            or rows[3]["pass"] is not False or not all(r["pass"] is True for r in rows[:3])):
        raise ValueError("Missing failed automatic home report")
    validate_attended_handshake(report)
    failures = sum(row["pass"] is False for row in rows)
    if (not all(type(row["pass"]) is bool for row in rows)
            or report["summary"] != dict(total=len(rows), passed=len(rows)-failures, failed=failures)):
        raise ValueError("Uncorrelated automatic home failure counts")
    build, boot, home, m = (row["metrics"] for row in rows[:4])
    channel = build.get("h_port")
    if (any(build.get(k) != 1 for k in ("home_2104", "trace_2104", "pr_qual"))
            or type(channel) is not int or channel not in (0, 1) or channel != home.get("trace_ch")
            or rows[3]["name"] != TRACE_NAME[:32] or m.get("complete") != 0 or m.get("idle") not in (0, 1)
            or (m["idle"] and m.get("count") != len(rows) - 4)):
        raise ValueError("Mismatched automatic home failure identity")
    evidence = dict(status="failed", run_id=report["run_id"], build_stamp=build["build_epoch"],
                    boot=boot["boot"], recorded_channel=("print", "refuel")[channel], summary=m,
                    home=home, pulses=rows[4:], trace_status="absent")
    if m.get("limit") == "guard" or "why" in m:
        keys = ("ch", "pos", "at", "age", "valid", "live", "started", "done", "was", "cap", "after")
        if (m.get("fault") != 1 or m.get("phase") != 5 or m.get("limit") != "guard"
                or any(type(m.get(k)) is not int for k in keys) or m["ch"] not in (0, 1)
                or m["valid"] not in (0, 1) or m["live"] not in (0, 1)
                or not 0 <= m["done"] <= m["started"] <= m["count"] <= 20
                or (m["after"] and m["after"] not in range(4, 17, 2)) or m["after"] > m["done"]
                or m["started"] - m["done"] > 1 or not 0 <= m["at"] <= 0xffffffff
                or not 0 <= m["age"] <= 0xffffffff or not 1 <= m["was"] <= 4):
            raise ValueError("Invalid first guard snapshot")
        expected = REFUEL_LIMIT if m["ch"] else PARTNER_LIMIT if channel and m["after"] else PRINT_LIMIT
        reasons = {"lease": not m["live"], "invalid": not m["valid"], "stale": m["age"] > 20,
                   "low": m["pos"] < 0, "high": m["pos"] > expected}
        if (m["cap"] != expected or not reasons.get(m.get("why"), m.get("why") in
                ("sensor", "safety", "vent", "missing", "anchor", "wiring", "inner", "switch"))):
            raise ValueError("Inconsistent first guard reason or travel")
        evidence["guard"] = dict(reason=m["why"], channel=("print", "refuel")[m["ch"]],
                                 **{k: m[k] for k in keys})
    if report.get("trace_frames_hex"):
        try:
            if m["idle"] != 1:
                raise ValueError("No idle proof")
            evidence.update(_decode_streams(report, passed=False))
            evidence["trace_status"] = "capacity" if m["sc"] == 512 or m["ec"] == 192 else "captured"
        except (KeyError, ValueError, TypeError) as exc:
            # Keep the first fault even if the export itself was interrupted.
            evidence.update(trace_status="unusable", trace_error=str(exc))
    return evidence


def _verify_home_trace(trace, port):
    events = trace["events"]
    staged = "staged_limit" in trace
    width = STAGED_SETTINGS[("print", "refuel")[port]][1] if staged else (1300, 3000)[port]
    valves = [e for e in events if e["event_type"] in (2, 3)]
    if (events[0]["event_type"] != 0 or events[-1]["event_type"] != 1
            or [e["event_type"] for e in valves] != [2, 3] * (3 if staged else 10)
            or any(e["value0"] != width for e in valves)
            or any(b["dt_ms"] < a["dt_ms"] for a, b in zip(valves, valves[1:]))):
        raise ValueError("Missing or inconsistent automatic home valve trace")
    starts = trace["continuation_starts_us"] if staged else trace["timer_starts_us"][port::2]
    if any(abs((t - starts[0]) % (2**32) - 1000 * (e["dt_ms"] - valves[0]["dt_ms"])) > 2000
           for t, e in zip(starts, valves[::2])):
        raise ValueError("Automatic home valve trace differs from the timer starts")
    info = trace["staged_limit" if staged else "automatic_home"]
    index = 0 if staged else info["completed_pairs"] * 2
    target, tolerance = HOME_BANDS[port]
    restarted = valves[index]["dt_ms"]
    # Look for the pressure loss after the vent closed. The regulator task
    # cannot record samples while it is executing the return stroke.
    closed = restarted - info["next_selected_ms"] - info["recovery_ms"]
    if staged and abs(closed - info["home_ms"]) > 2:
        raise ValueError("Staged trace and automatic home timestamps differ")
    if not any(closed <= s["dt_ms"] < restarted and s["target"] == target and not s["flags"] & 0x20
               and 0 < s["control_pressure"] < target - tolerance for s in trace["samples"]):
        raise ValueError("No measured pressure loss before automatic home recovery")


def trace_bytes(artifact):
    return (json.dumps(artifact, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_bytes())
        result = analyze(report)
        if "trace_frames_hex" in report:
            result["verified_trace_chunks"] = decode_export(report)["chunks"]
        print(json.dumps(result, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(2, f"Invalid pressure report: {exc}\n")
