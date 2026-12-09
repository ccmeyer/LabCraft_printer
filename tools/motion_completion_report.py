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


def analyze_sweep(report):
    from statistics import median

    validate_attended_handshake(report)
    rows = report["results"]
    if (report["profile"] != "FULL" or report["aborted"] is not False or report.get("reset_report")
            or report.get("startup_reset_report") or report["summary"] != dict(total=30, passed=30, failed=0)
            or len(rows) != 30 or any(r["pass"] is not True for r in rows)
            or [(r["test_id"], r["name"]) for r in rows[:2]] != [(1006, "fw_build_info"), (1041, "crash_record_retained_safe")]
            or rows[0]["metrics"].get("s6sg") != 1):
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
    for leg, hz in enumerate((500, 1000, 2000)):
        samples = []
        nominal = 12_000_000 // (hz * 16)
        previous_end = 0
        for i in range(8):
            m = row(2711 + leg * 8 + i, "socket6_sg_sample")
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
        end = row(2735 + leg, "socket6_sg_plateau")
        if (any(type(end.get(k)) is not int for k in ("hz", "n", "samples", "m0", "m1"))
                or end.get("stage") != "ok" or (end["hz"], end["samples"], end["n"]) != (hz, 8, 2 * hz) or not 0 <= end["m0"] < 1024
                or (previous_phase is not None and previous_phase != end["m0"])
                or end["m1"] not in {(end["m0"] + sign * 16 * end["n"]) % 1024 for sign in (-1, 1)}):
            raise ValueError("Invalid socket 6 plateau travel or electrical phase")
        previous_phase = end["m1"]
        values = [s["sg"] for s in samples]
        speeds.append(dict(microsteps_per_s=hz, commanded_rpm=hz * 60 / 3200, samples=samples,
                           minimum=min(values), median=median(values), maximum=max(values)))
    finish = row(2710, "socket6_sg_sweep")
    if (any(type(finish.get(k)) is not int for k in ("legs", "restore", "off", "irq", "op"))
            or finish != dict(stage="restore", legs=3, restore=1, off=1, irq=1, uart="ok", op=0)):
        raise ValueError("Socket 6 sweep lacks verified disable and restoration")
    return dict(selector=2710, run_id=report["run_id"], speeds=speeds)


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
