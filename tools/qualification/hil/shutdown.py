"""Validate the fixed Pressure v4 shutdown window in a completed capture."""

REASONS = (None, "rail_low", "rail_high", "spike", "acquisition", "sensor_status")
PINS = (None, False, True)


def require(ok):
    if not ok:
        raise ValueError("Inconsistent Pressure v4 shutdown evidence")


def _visit(port, stamp, word, previous, committed, reason, pin, prior):
    require(word <= 0xffff and max(previous, committed) <= 0x3fff)
    if prior:
        require(previous == prior["committed_raw"])
    low = 1200 if port == 0 else 240  # Outer refuel envelope includes vacuum.
    if reason == 4:
        require(word == 0 and committed == previous)
    elif reason == 5:
        require(word >> 14 and committed == previous)
    else:
        require(word <= 0x3fff)
        step = previous and abs(word - previous) > 250
        if reason == 0:
            # A large accepted step is possible only on a qualified falling vent.
            require(low <= word <= 7000 and word == committed)
            if step:
                require(pin == 2 and previous > 1725 and 1550 <= word < previous
                        and (not prior or prior["reason"] is None))
        else:
            # A streak can rebase the committed value. The observation still failed.
            require(committed in (previous, word))
            if reason == 1:
                require(word < 1200)
            elif reason == 2:
                require(word > 7000)
            else:
                require(step and low <= word <= 7000)
    return dict(timer_us=stamp, incoming_raw=None if reason == 4 else word,
                previous_raw=previous, committed_raw=committed, reason=REASONS[reason], pin_high=PINS[pin])


def read_shutdown(take, identity, elapsed, gaps, rejects, first, points, build):
    """The caller fixes the image and identities before consuming any rows."""
    fields = take("vent " + identity + r" origin_us=(\d+) end_us=(\d+) open_us=(\d+),(\d+)"
                  r" close_us=(\d+),(\d+) gap_us=(\d+),(\d+)")
    origin, end, op, other, cp, cr, start, finish = map(int, fields)

    def offset(stamp):
        require(0 <= stamp <= 0xffffffff)
        return (stamp - origin) & 0xffffffff

    # The session is shorter than one TIM5 wrap. Use the same 2 ms coarse
    # clock tolerance as PressurePerformance::elapsed. Zero is a valid stamp.
    duration = offset(end)
    require(offset(origin) == 0 and elapsed <= 4_000_000 and abs(duration - elapsed * 1000) <= 2000)
    require(offset(op) <= offset(other) < offset(cp) <= offset(cr) <= duration)
    # The second opening precedes a 500-tick delay at 1 kHz. Allow
    # tick phase and the recorder's coarse-clock tolerance.
    require(offset(cp) - offset(other) >= 498_000)
    if points:
        require(points[-1]["ms"] * 1000 <= offset(op) + 2000)
    left, right = offset(start), offset(finish)
    require(left < right <= duration and right - left == gaps["freshP"]["max_us"])
    for point in points:
        # The earliest maximum must be visible at every later snapshot.
        if point["gap0_us"] == right - left:
            require(right <= point["ms"] * 1000 + 2000)
        else:
            require(right >= point["ms"] * 1000 - 2000)
    rejection = None
    if first:
        rejection = offset(first["timer_us"])
        require(rejection <= duration and abs(rejection - 1000 * first["elapsed_ms"]) <= 2000)
        if not first["port"]:
            require(rejection not in (left, right))
        for point in points:
            if point["ms"] < first["elapsed_ms"]:
                require(not (point["rejects0"] or point["rejects1"]))
            if point["ms"] > first["elapsed_ms"]:
                require(point[f"rejects{first['port']}"] > 0)

    ports = []
    for port, (opened, closed) in enumerate(((op, cp), (other, cr))):
        visits, ticks = [], []
        metric = gaps["freshR" if port else "freshP"]
        require(metric["n"] * metric["mean_us"] <= duration)
        for slot in range(6):
            fields = take(f"visit {identity} port={port} slot={slot}" +
                          r" us=(\d+) raw=(\d+),(\d+),(\d+) reason=([0-5]) pin=([0-2])")
            visit = _visit(port, *map(int, fields), visits[-1] if visits else None)
            t = offset(visit["timer_us"])
            require((not ticks or ticks[-1] < t) and t < offset(closed))
            require((t < offset(opened)) == (slot < 2))
            visits.append(visit)
            ticks.append(t)

        failed = [t for t, v in zip(ticks, visits) if v["reason"]]
        accepted = [t for t, v in zip(ticks, visits) if not v["reason"]]
        require(len(failed) <= rejects[port] and len(accepted) <= metric["n"] + 1)
        require(all(metric["min_us"] <= b - a <= metric["max_us"]
                    for a, b in zip(accepted, accepted[1:])))
        if not port:
            # No accepted print visit may lie inside the claimed longest gap.
            require(not any(left < t < right for t in accepted))
            for t in (left, right):
                if ticks[0] <= t <= ticks[-1]:
                    require(t in accepted)
        if failed:
            require(first and failed[0] >= rejection)
            for t in failed:
                if t == rejection:
                    require(first["port"] == port)
        # A slot cannot contain two visits. If the first failed visit lies
        # outside this window it needs its own entry in the rejection count.
        if first and first["port"] == port:
            if ticks[0] <= rejection <= ticks[-1]:
                require(rejection in failed)
                visit = visits[ticks.index(rejection)]
                require(all(visit[k] == first[k] for k in ("reason", "previous_raw", "incoming_raw")))
                require(visit["committed_raw"] == first["previous_raw"])
                if first["operation"] == "select":
                    require(visit["pin_high"] is None)
            else:
                require(len(failed) < rejects[port])
        ports.append(dict(port=port, open_us=opened, close_us=closed, visits=visits))

    result = dict(image_sha256=build[0], build_stamp=build[1], origin_us=origin, end_us=end,
                  ports=ports, print_gap_us=[start, finish])
    if first:
        p = ports[first["port"]]
        result.update(first_rejection_from_open_us=rejection - offset(p["open_us"]),
                      first_rejection_in_print_gap=first["port"] == 0 and left < rejection < right)
    return result


def c02_vent_spike(sessions, visit_limit_us):
    """Classify only a decoded v4/v5 C02 after the full train matches its trace."""
    if [s["rejects"] for s in sessions] != [[0, 0], [0, 0], [1, 0]]:
        return None
    full = sessions[-1]
    event = full["first_rejection"]
    window = full["shutdown"]
    # Export snapshots are cumulative. Keep the dispensing gap limit intact.
    after = full["export"]["after"]
    opened = (window["ports"][0]["open_us"] - window["origin_us"]) % 2**32
    if (opened <= after["ms"] * 1000 + 2000  # Allow for the recorder's coarse clock.
            or event["port"] != 0 or event["reason"] != "spike" or event["regulating"]
            or event["starts"] != [10, 10] or event["elapsed_ms"] <= after["ms"]
            or not 0 < after["gap0_us"] <= visit_limit_us
            or any(point[key] for point in full["export"].values()
                   for key in ("rejects0", "rejects1", "select", "read", "recover", "hal"))
            or not window["first_rejection_in_print_gap"]):
        return None

    visits = window["ports"][0]["visits"]
    drop, spike, recovery, following = visits[2:]
    # Only the second visit after opening can qualify. The normal decoder
    # already matched the rejection word, retained value and timer to this slot.
    if (spike["timer_us"] != event["timer_us"] or spike["reason"] != "spike"
            or not all(v["pin_high"] is True for v in visits[2:])
            or not 1550 <= drop["committed_raw"] < spike["incoming_raw"] < drop["previous_raw"]
            or spike["incoming_raw"] - drop["committed_raw"] > 300
            or max(recovery["committed_raw"], following["committed_raw"]) >= spike["incoming_raw"]
            or window["print_gap_us"] != [drop["timer_us"], recovery["timer_us"]]):
        return None
    # A missed reading is different from an on-time reading the MCU filtered.
    if any((b["timer_us"] - a["timer_us"]) % 2**32 > visit_limit_us
           for a, b in zip(visits, visits[1:])):
        return None
    return dict(run_id=full["run_id"], from_open_us=window["first_rejection_from_open_us"],
                rise_raw=spike["incoming_raw"] - drop["committed_raw"],
                recovered_raw=recovery["committed_raw"], gap_us=full["intervals"]["freshP"]["max_us"],
                through_export_gap_us=after["gap0_us"], rejection=event)


def check_sustained(shutdown, windows, gaps):
    """Bound the 400 starts by the app recording and first vent on the same timer."""
    origin = shutdown["origin_us"]
    vent = (shutdown["ports"][0]["open_us"] - origin) % 2**32
    phase = gaps["phase"]
    # The recorded mean rounds down. The five peak rows give individual
    # timestamps, including the exact interval ending at each retained pulse.
    require(phase["n"] == 399 and phase["n"] * phase["mean_us"] < vent)
    for window in windows.values():
        for row in window["ending_pulses"]:
            tick = (row["start_us"] - origin) % 2**32
            require((row["ordinal"] - 2) * phase["min_us"] + row["gap_us"] <= tick)
            require(tick + (400 - row["ordinal"]) * phase["min_us"] < vent)


def check_train(shutdown, points, windows, gaps):
    """Keep the pulse observations before idle and shutdown on the same clock."""
    origin = shutdown["origin_us"]
    idle = points[0]["ms"] * 1000 + 2000
    for window in windows.values():
        for row in window["ending_pulses"]:
            tick = (row["start_us"] - origin) & 0xffffffff
            # A C02 train has 20 alternating starts. Bound even the starts
            # outside the five retained peak records by the observed minimum.
            minimum = gaps["phase"]["min_us"]
            require((row["ordinal"] - 1) * minimum <= tick)
            require(tick + (20 - row["ordinal"]) * minimum <= idle)
