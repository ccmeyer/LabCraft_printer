"""Validate the head-free 2002 result from the fixed three-move session."""

if __package__:
    from .pressure_cadence_report import validate_attended_handshake
else:
    from pressure_cadence_report import validate_attended_handshake


def analyze_socket6(report):
    validate_attended_handshake(report)
    rows = report["results"]
    if (report["profile"] != "FULL" or report["aborted"] is not False
            or report.get("reset_report") or report.get("startup_reset_report")
            or report["summary"] != dict(total=3, passed=3, failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != [
                (1006, "fw_build_info"), (1041, "crash_record_retained_safe"), (2196, "socket6_unloaded_motor")]
            or any(r["pass"] is not True for r in rows) or rows[0]["metrics"].get("s6motor") != 1):
        raise ValueError("Incomplete unloaded socket 6 run")
    m = rows[-1]["metrics"]
    expected = dict(n0=800, n1=800, off=1, restore=1, irq=1)
    if (m.get("stage") != "restore" or any(type(m.get(k)) is not int or m[k] != v for k, v in expected.items())
            or any(type(m.get(k)) is not int or not 0 <= m[k] < 1024 for k in ("m0", "m1", "m2"))
            or m["m1"] != (m["m0"] + 512) % 1024 or m["m2"] != m["m0"]):
        raise ValueError("Invalid pulse count, electrical phase or bridge restoration")
    return dict(selector=2196, run_id=report["run_id"], metrics=m)


def analyze_sweep(report, *, paired=False):
    from statistics import median

    validate_attended_handshake(report)
    rows = report["results"]
    rates = (500, 500, 1000, 1000, 2000, 2000) if paired else (500, 1000, 2000)
    selector = 2750 if paired else 2710
    total = 3 + len(rates) * 9
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=total, passed=total, failed=0)
            or len(rows) != total or any(r["pass"] is not True for r in rows)
            or [(r["test_id"], r["name"]) for r in rows[:2]] != [(1006, "fw_build_info"), (1041, "crash_record_retained_safe")]
            or rows[0]["metrics"].get("s6y" if paired else "s6sg") != 1):
        raise ValueError("Incomplete socket 6 sweep or changed firmware")
    cursor = 2
    def row(test_id, name):
        nonlocal cursor
        current = rows[cursor]
        cursor += 1
        if (current["test_id"], current["name"]) != (test_id, name):
            raise ValueError("Out-of-order socket 6 measurement")
        return current["metrics"]

    speeds = []
    previous_phase = None
    for leg, hz in enumerate(rates):
        samples = []
        nominal = 12_000_000 // (hz * 16)
        previous_end = 0
        for i in range(8):
            m = row(selector + 1 + leg * 8 + i, "socket6_sg_sample")
            due = hz * (2 + i) // 5
            if (any(type(m.get(k)) is not int for k in ("hz", "i", "p0", "p1", "sg", "tstep", "drv"))
                    or (m["hz"], m["i"]) != (hz, i) or not due <= m["p0"] <= due + hz // 20
                    or not m["p0"] < m["p1"] < due + hz // 5 or m["p0"] < previous_end + 16
                    or not 0 <= m["sg"] <= 510 or m["sg"] % 2
                    or not nominal * 8 // 10 <= m["tstep"] <= nominal * 12 // 10
                    or not 0 <= m["drv"] <= 0xffffffff or (m["drv"] & 0xc0000f3f) != 0x40000000):
                raise ValueError("Invalid socket 6 sample window, speed, driver mode or SG_RESULT")
            previous_end = m["p1"]
            samples.append(m)
        end = row((2799 if paired else 2735) + leg, "socket6_sg_plateau")
        if (any(type(end.get(k)) is not int for k in ("hz", "n", "samples", "m0", "m1"))
                or end.get("stage") != "ok" or (end["hz"], end["samples"], end["n"]) != (hz, 8, 2 * hz) or not 0 <= end["m0"] < 1024
                or (previous_phase is not None and previous_phase != end["m0"])
                or end["m1"] not in {(end["m0"] + sign * 16 * end["n"]) % 1024 for sign in (-1, 1)}):
            raise ValueError("Invalid socket 6 plateau travel or electrical phase")
        if paired:
            if type(end.get("dir")) is not int or end["dir"] != leg % 2:
                raise ValueError("Wrong Y direction")
            if leg % 2 == 0:
                outward_start = end["m0"]
            elif end["m1"] != outward_start:
                raise ValueError("Y pair did not return to its initial electrical phase")
        previous_phase = end["m1"]
        values = [s["sg"] for s in samples]
        speeds.append(dict(microsteps_per_s=hz, commanded_rpm=hz * 60 / 3200, samples=samples,
                           minimum=min(values), median=median(values), maximum=max(values)))
        if paired:
            speeds[-1]["direction_pin"] = "high" if end["dir"] else "low"
    finish = row(selector, "socket6_y_sweep" if paired else "socket6_sg_sweep")
    if (any(type(finish.get(k)) is not int for k in ("legs", "restore", "off", "irq", "op"))
            or finish != dict(stage="restore", legs=len(rates), restore=1, off=1, irq=1, uart="ok", op=0)):
        raise ValueError("Socket 6 sweep lacks verified disable and restoration")
    return dict(selector=selector, run_id=report["run_id"], speeds=speeds)


def analyze_y_profile(report):
    validate_attended_handshake(report)
    rows = report["results"]
    moves = []
    expected = [(1006, "fw_build_info"), (1041, "crash_record_retained_safe")]
    for leg in range(4):
        phases = (0, 2) if leg < 2 else (0, 1, 2)
        expected.extend((2751 + leg * 3 + phase, "socket6_y_sample") for phase in phases)
        expected.append((2799 + leg, "socket6_y_move"))
    expected.append((2750, "socket6_y_profile"))
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=17, passed=17, failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != expected or any(r["pass"] is not True for r in rows)
            or type(rows[0]["metrics"].get("s6yp")) is not int or rows[0]["metrics"]["s6yp"] != 1):
        raise ValueError("Incomplete production-profile Y motion or changed firmware")
    records = iter(r["metrics"] for r in rows[2:])
    previous = None
    for leg in range(4):
        edges, peak, ramp = (720, 7589, 360) if leg < 2 else (4800, 10000, 625)
        samples = []
        limits = (0, ramp, edges - ramp, edges)
        for phase, (start, end) in enumerate(zip(limits, limits[1:])):
            if start == end:
                continue
            m = next(records)
            if any(type(m.get(k)) is not int for k in ("leg", "phase", "p0", "p1", "dt", "ref", "sg")):
                raise ValueError("Missing Y sample fields")
            span = m["p1"] - m["p0"]
            if ((m["leg"], m["phase"]) != (leg, phase) or m["p0"] < start + (end - start) // 5
                    or span < 32 or m["p1"] >= end or not 0 < m["ref"] <= 0xffffffff
                    or abs(m["dt"] - m["ref"]) > m["ref"] // 20 or not 0 <= m["sg"] <= 510 or m["sg"] % 2
                    or not peak * 0.19 <= 180_000_000 * span / m["ref"] <= peak * 1.001
                    or (phase == 1 and m["ref"] != 18000 * span)):
                raise ValueError("Invalid Y sampling phase, measured speed or SG_RESULT")
            hz = 180_000_000 * span / m["dt"]
            samples.append(dict(m, phase_name=("acceleration", "cruise", "deceleration")[phase],
                                active_edges_per_s=hz, motor_rpm=hz * 60 / 6400))
        m = next(records)
        if (any(type(m.get(k)) is not int for k in ("dir", "n", "peak", "ramp", "m0", "m1", "drv"))
                or (m["dir"], m["n"], m["peak"], m["ramp"], m.get("stage")) != (leg % 2, edges, peak, ramp, "ok")
                or not 0 <= m["drv"] <= 0xffffffff or m["drv"] & 0xc0000f3f != 0x40000000
                or not 0 <= m["m0"] < 1024 or (previous is not None and m["m0"] != previous)
                or m["m1"] not in {(m["m0"] + sign * 8 * edges) % 1024 for sign in (-1, 1)}
                or (leg % 2 and m["m1"] != moves[-1]["m0"])):
            raise ValueError("Invalid Y direction, edge budget, driver state or electrical return")
        previous = m["m1"]
        moves.append(dict(m, samples=samples))
    finish = next(records)
    terminal = dict(stage="restore", legs=4, restore=1, off=1, irq=1, uart="ok", op=0)
    if finish != terminal or any(type(finish[k]) is not type(v) for k, v in terminal.items()):
        raise ValueError("Y motion lacks confirmed bridge disable and restoration")
    return dict(selector=2750, run_id=report["run_id"], moves=moves)


def analyze_y_free(report):
    validate_attended_handshake(report)
    rows = report["results"]
    inventory = [(1006, "fw_build_info"), (1041, "crash_record_retained_safe")]
    inventory.extend((2751 + i, "socket6_y_free_leg") for i in range(16))
    inventory.append((2750, "socket6_y_free"))
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=19, passed=19, failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != inventory or any(r["pass"] is not True for r in rows)
            or type(rows[0]["metrics"].get("s6free")) is not int or rows[0]["metrics"]["s6free"] != 1):
        raise ValueError("Incomplete free-space Y sequence; inspect the recorded legs and first stop")
    moves = []
    for i, row in enumerate(rows[2:-1]):
        m = row["metrics"]
        short = i % 4 < 2
        edges, peak, planned_cycles = (720, 7589, 32670648) if short else (4800, 19595, 84613368)
        numeric = "i dir n peak dt ref ts drv m0 m1 irq".split()
        if (any(type(m.get(k)) is not int for k in numeric)
                or (m["i"], m["dir"], m["n"], m["peak"], m["irq"], m.get("stage")) != (i, i % 2, edges, peak, 0, "ok")
                or not 0 < m["ts"] <= 1000 or not 0 <= m["drv"] <= 0xffffffff
                or m["drv"] & 0xc0000f3f != 0x40000000 or m["ref"] != planned_cycles
                or abs(m["dt"] - m["ref"]) > m["ref"] // 20
                or not (0 <= m["m0"] < 1024 and 0 <= m["m1"] < 1024)
                or (m["m1"] - m["m0"]) % 1024 not in ((8*edges) % 1024, (-8*edges) % 1024)
                or (moves and m["m0"] != moves[-1]["m1"]) or (i % 2 and m["m1"] != moves[-1]["m0"])):
            raise ValueError(f"Invalid free-space Y evidence on leg {i+1}")
        moves.append(m)
    terminal = dict(stage="restore", legs=16, restore=1, off=1, irq=1, uart="ok", op=0, thr=20, cool=1000, neutral=1)
    finish = rows[-1]["metrics"]
    if finish != terminal or any(type(finish[k]) is not type(v) for k, v in terminal.items()):
        raise ValueError("Free-space Y thresholds or recovery unverified")
    return dict(selector=2750, threshold=20, moves=moves, diag_trips=0)


def analyze_foam_pull(report):
    validate_attended_handshake(report)
    due = (100, 450, 770, 850, 930, 1010, 1090, 1170, 1250, 1330, 1410, 1490, 1570, 1650, 1730, 1810, 1890)
    rows = report["results"]
    expected = [(1006, "fw_build_info"), (1041, "crash_record_retained_safe")]
    expected.extend((2751 + i, "socket6_y_load_sample") for i in range(len(due)))
    expected.extend(((2799, "socket6_y_move"), (2750, "socket6_y_foam")))
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=len(expected), passed=len(expected), failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != expected or not all(r["pass"] is True for r in rows)
            or type(rows[0]["metrics"].get("s6foam")) is not int or rows[0]["metrics"]["s6foam"] != 1):
        raise ValueError("Incomplete loaded Y trace or incorrect candidate")
    end_pos = end_time = 0
    samples = []
    for i, target in enumerate(due):
        m = rows[2+i]["metrics"]
        if any(type(m.get(k)) is not int for k in ("i", "phase", "p0", "p1", "t0", "dt", "ref", "sg")):
            raise ValueError("Incomplete loaded Y sample")
        span = m["p1"] - m["p0"]
        if ((m["i"], m["phase"]) != (i, 1) or not target <= m["p0"] <= target + 6
                or m["p0"] < end_pos or m["p1"] >= 1975 or span < 32 or not 0 < m["ref"] <= 0xffffffff
                or not 0 < m["dt"] or abs(m["dt"] - m["ref"]) > m["ref"] // 20
                or not 0 <= m["sg"] <= 510 or m["sg"] % 2
                or not (m["p0"] - 1) * 89500 <= m["t0"] <= (m["p0"] - 1) * 90500 + 25 * 360000
                or not end_time <= m["t0"] < m["t0"] + m["dt"] <= 1120 * 180000
                or m["ref"] != 90000 * span):
            raise ValueError("Invalid load sample timing, phase, speed or SG_RESULT")
        samples.append(dict(m, phase_name="cruise", commanded_start_mm=m["p0"]/100, commanded_end_mm=m["p1"]/100,
                            start_ms=m["t0"]/180000, end_ms=(m["t0"] + m["dt"])/180000,
                            rpm=180_000_000 * span * 60 / (6400 * m["dt"])))
        end_pos, end_time = m["p1"], m["t0"] + m["dt"]
    move, finish = (r["metrics"] for r in rows[-2:])
    if (any(type(move.get(k)) is not int for k in ("dir", "n", "peak", "ramp", "m0", "m1", "drv", "win", "dt"))
            or (move["dir"], move["n"], move["peak"], move["ramp"], move.get("stage")) != (0, 2000, 2000, 25, "ok")
            or not end_time <= move["dt"] < 1120 * 180000
            or not 1099 * 89500 <= move["win"] < 600 * 180000
            or not 899 * 89500 <= move["dt"] - move["win"] < 900 * 90500 + 25 * 360000
            or not 0 <= move["drv"] <= 0xffffffff or move["drv"] & 0xc0000f3f != 0x40000000
            or not 0 <= move["m0"] < 1024 or not 0 <= move["m1"] < 1024
            or (move["m1"] - move["m0"]) % 1024 not in (16000 % 1024, -16000 % 1024)):
        raise ValueError("Invalid loaded Y direction, edge budget, phase or moving driver status")
    terminal = dict(stage="restore", legs=1, restore=1, off=1, irq=1, uart="ok", op=0)
    if finish != terminal or any(type(finish[k]) is not type(v) for k, v in terminal.items()):
        raise ValueError("Loaded Y pull lacks confirmed disable and restoration")
    return dict(selector=2750, run_id=report["run_id"], move=move, samples=samples,
                phase_delta=(move["m1"] - move["m0"]) % 1024,
                guarded_window_ms=move["win"] / 180000, travel_ms=move["dt"] / 180000)


def analyze_y_search(report, trial):
    validate_attended_handshake(report)
    rows = report["results"]
    inventory = [(1006, "fw_build_info"), (1041, "crash_record_retained_safe"),
                 (2799, "socket6_y_search_move"), (2750, "socket6_y_search")]
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=4, passed=4, failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != inventory or any(r["pass"] is not True for r in rows)
            or rows[0]["metrics"].get("s6search") != 1):
        raise ValueError("Missing Y search capability or complete pull evidence")
    m, end = (r["metrics"] for r in rows[-2:])
    if (set(m) != set("i thr arm tstep sg drv n held at irq cut off neutral".split())
            or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in m.values())
            or (m["i"], m["thr"]) != (trial.number, trial.threshold) or not 100 <= m["arm"] <= 500
            or not 600 <= m["tstep"] <= 900 or m["sg"] > 510 or m["sg"] % 2
            or m["drv"] & 0xc0000f3f != 0x40000000 or m["held"] != m["n"]
            or (m["off"], m["neutral"]) != (1, 1)):
        raise ValueError("Wrong Y threshold, motion window or stop evidence")
    trip = m["irq"] == 1
    if trip:
        if not m["arm"] < m["at"] == m["n"] < 3000 or not 0 < m["cut"] <= 45000:
            raise ValueError("Invalid Y DIAG cut or continued STEP")
    elif (m["n"], m["irq"], m["at"], m["cut"]) != (3000, 0, 0, 0):
        raise ValueError("Incomplete Y pull without DIAG")
    expected = dict(stage="restore", legs=1, restore=1, off=1, irq=1, uart="ok", op=0)
    if end != expected or any(type(end[k]) is not type(v) for k, v in expected.items()):
        raise ValueError("Y pull did not restore the driver")
    return dict(selector=2750, run_id=report["run_id"], trip=trip, **m)


def analyze_diag_stop(report, *, require_counter=False):
    validate_attended_handshake(report)
    rows = report["results"]
    inventory = [(1006, "fw_build_info"), (1041, "crash_record_retained_safe"),
                 (2741, "socket6_diag_leg"), (2742, "socket6_diag_leg"), (2740, "socket6_diag_stop")]
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=5, passed=5, failed=0)
            or [(r["test_id"], r["name"]) for r in rows] != inventory
            or any(r["pass"] is not True for r in rows) or rows[0]["metrics"].get("s6diag") != 1):
        raise ValueError("Incomplete socket 6 DIAG stop evidence")

    control, trip, finish = (r["metrics"] for r in rows[2:])
    fields = set("thr sg tstep drv arm n held edges at cycles latch off".split())
    for threshold, leg in ((32, control), (96, trip)):
        if (set(leg) != fields or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in leg.values())
                or leg["thr"] != threshold or not 64 < leg["sg"] <= 192 or leg["sg"] % 2
                or not 300 <= leg["tstep"] <= 450 or leg["drv"] & 0xc0000f3f != 0x40000000
                or not 800 <= leg["arm"] <= 1200 or leg["off"] != 1 or leg["n"] != leg["held"]):
            raise ValueError("Invalid DIAG steady-speed window or bridge stop")
    if (control["n"] != 4000 or any(control[k] for k in ("edges", "at", "cycles", "latch"))
            or trip["edges"] != 1 or trip["latch"] != 1 or trip["at"] != trip["n"]
            or not trip["arm"] < trip["at"] <= trip["arm"] + 200 or not 0 < trip["cycles"] <= 45000):
        raise ValueError("Unexpected control trip, missing physical stop or late pulses")
    expected = dict(stage="restore", restore=1, thresholds=1, off=1, irq=1, uart="ok", op=0)
    counters = {}
    if require_counter or any(k in finish for k in ("ic", "base", "end")):
        start = finish.get("ic")
        if type(start) is not int or not 0 <= start <= 255:
            raise ValueError("Invalid initial socket 6 UART write counter")
        expected.update(ic=start, base=(start + 4) % 256, end=(start + 13) % 256)
        counters["write_counter"] = dict(initial=start, baseline=expected["base"], final=expected["end"])
    if finish != expected or any(type(finish[k]) is not type(v) for k, v in expected.items()):
        raise ValueError("Unverified socket 6 restoration")
    return dict(selector=2740, run_id=report["run_id"], control=control, trip=trip,
                irq_entry_to_bridge_off_us=trip["cycles"] / 180, **counters)


def analyze(report):
    rows = report["results"]
    if (report["profile"] != "FULL" or report["aborted"] is not False
            or report.get("reset_report") or report.get("startup_reset_report")
            or report["summary"] != {"total": 3, "passed": 3, "failed": 0}
            or [(r["test_id"], r["name"]) for r in rows] != [
                (1006, "fw_build_info"), (1041, "crash_record_retained_safe"),
                (2002, "motion_absolute_move_bounds_full")]
            or any(r["pass"] is not True for r in rows)):
        raise ValueError("Missing head-free motion evidence or unsuccessful run")
    validate_attended_handshake(report)
    stamp = rows[0]["metrics"].get("build_epoch")
    boot = rows[1]["metrics"].get("boot")
    m = rows[2]["metrics"]
    wanted = dict(home=3, legs=3, normal=5, inject=2, recover=2, ep=7, stop=7)
    if (not isinstance(stamp, str) or not stamp or rows[0]["metrics"].get("version_len") != len(stamp)
            or rows[0]["metrics"].get("motion_2002") != 1 or type(boot) is not int or boot < 1
            or any(type(m.get(k)) is not int or m[k] != v for k, v in wanted.items())
            or any(type(m.get(k)) is not int or not 0 < m[k] <= 3500 for k in ("t0", "t1", "t2"))):
        raise ValueError("Invalid home, ordered completion path, timing, or MCU identity")
    return dict(wanted, terminal_cycles=[m[k] for k in ("t0", "t1", "t2")], build_stamp=stamp, boot=boot)
