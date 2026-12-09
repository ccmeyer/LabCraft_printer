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
