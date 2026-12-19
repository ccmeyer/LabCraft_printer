"""Fixed, head-free checks on the measured Production diagnostic profile."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from .app_mcu_report import evidence_bytes

SUITE = "production_service_v1"
EXPECTED = {"sample-timing": (1054, "pressure_round_robin"),
            "ambient-pressure": (2210, "pressure_sensor_idle_stability_f"),
            "driver-config": (2090, "tmc2208_production_mres3_config"),
            "reject-1049": (1049, "unsupported_diagnostic")}
CASES = tuple(EXPECTED)


def validate_case(case, raw, exit_code):
    reject = case == "reject-1049"
    selector, name = EXPECTED[case]
    run_id = raw["run_id"]
    if (type(run_id) is not int or not 0 < run_id <= 0xffffffff or raw["profile"] != "SAFE"
            or raw["aborted"] is not False or raw["startup_reset_report"] or raw["reset_report"]
            or raw.get("reset_capture") or raw["operator_interactions"]
            or exit_code != (2 if reject else 0) or len(raw["results"]) != 1
            or raw["summary"] != {"total": 1, "passed": int(not reject), "failed": int(reject)}):
        raise ValueError(f"{case}: incomplete SAFE result or unexpected verdict")
    checks = raw["host_checks"]
    if not all(check["pass"] is True for check in checks):
        raise ValueError(f"{case}: collector or handshake failure")
    for required in ("hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done"):
        matches = [c["details"] for c in checks if c["name"] == required]
        if (len(matches) != 1 or matches[0]["run_id"] != run_id
                or (required == "selftest_start_ack" and (matches[0]["transport_mode"] != "queue_ack"
                    or matches[0]["ack_result"] != "accepted" or matches[0]["observed_seq32"] != matches[0]["seq32"]))
                or (required == "goodbye_done" and matches[0].get("observed_seq32") != run_id)):
            raise ValueError(f"{case}: missing correlated {required}")
    if not reject and [c["details"] for c in checks if c["name"] == "service_result_identity"] != [{"selector": selector}]:
        raise ValueError(f"{case}: missing collector selector identity")
    row, = raw["results"]
    metrics = row["metrics"]
    expected_pass = not reject
    if row["test_id"] != selector or row["name"] != name or row["pass"] is not expected_pass:
        raise ValueError(f"{case}: wrong selector, name or verdict")
    if reject:
        watchdog = [c["details"] for c in checks if c["name"] == "selftest_progress_watchdog"]
        if (metrics != {"gate": "production_selector"} or len(watchdog) != 1
                or watchdog[0]["selftest_frames_seen"] != 2 or watchdog[0]["progress_count"] != 0):
            raise ValueError("Missing explicit Production selector rejection")
    else:
        if not all(type(n) is int and 0 <= n <= 0xffffffff for n in metrics.values()):
            raise ValueError(f"{case}: invalid measurement")
        if case == "driver-config":
            if metrics != dict(init=1, mr=3, dd=1, gc=0xc1, cc=0x33000053, tx=4, tf=0):
                raise ValueError("Unexpected TMC2208 initialization snapshot")
        else:
            minimum = 490 if case == "ambient-pressure" else 49
            for port, ok in enumerate(("p_ok", "r_ok")):
                if (metrics[ok] != 1 or metrics[f"n{port}"] < minimum or metrics[f"age{port}"] > 20
                        or not 0 < metrics[f"gap{port}"] <= 20 or metrics[f"rej{port}"] or metrics[f"flt{port}"]
                        or metrics[f"raw{port}"] > 0x3fff or metrics[f"span{port}"] > 0x3fff):
                    raise ValueError(f"{case}: unhealthy pressure port {port}")
    return {"name": case, "pass": True, "details": {"selector": selector, "run_id": run_id, **metrics}}


def analyze(cases, image=None):
    if [c["case"] for c in cases] != list(CASES) or len({c["raw"]["run_id"] for c in cases}) != len(CASES):
        raise ValueError("Incomplete, reordered or repeated Production service runs")
    if __package__ == "qualification":
        from hil_pilot_contract import STAGED_IMAGES
    else:
        from tools.hil_pilot_contract import STAGED_IMAGES

    rows = [validate_case(c["case"], c["raw"], c["exit_code"]) for c in cases]
    metrics = rows[1]["details"]
    if image in STAGED_IMAGES.values():
        if (metrics.get("sw") != 5 or metrics.get("lp") != int(image == STAGED_IMAGES["refuel"])
                or any(not 100 <= metrics.get(key, 0) < 45000 for key in ("ph", "rh"))):
            raise ValueError("Missing independent print and refuel switch checks")
    elif {"sw", "lp", "ph", "rh"} & metrics.keys():
        raise ValueError("Unexpected staged switch checks")
    return rows


def switch_window(permit):
    from tools import hil_pilot_contract as contract, pi_hil_session as hil

    if permit.binding["suite"] != SUITE or permit.binding["image"] not in contract.STAGED_IMAGES.values():
        raise ValueError("Unexpected manual switch window")
    with permit.db:
        permit.check()
        permit.db.execute("CREATE TABLE IF NOT EXISTS switch_checks(session TEXT PRIMARY KEY, started REAL)")
        permit.db.execute("INSERT INTO switch_checks VALUES(?,?)", (permit.session, hil.hil_clock()))


def collect(permit, session, folder):
    from tools import hil_pilot_contract as contract, run_selftest as uart

    bound = permit.binding
    if (bound["suite"] != SUITE or not contract.service_image_allowed(bound["image"])
            or bound["machine_uuid"] != contract.LC001_MACHINE_UUID):
        raise ValueError("Wrong Production service permit or image")
    report = dict(session=session, suite=SUITE, binding=bound, cases=[], status="failed", host_checks=[])
    try:
        for case in CASES:
            permit.check()
            path = folder / (case + ".json")
            selection = ["--pressure-freshness-suite"] if case == "reject-1049" else ["--service-check", case]
            switches = case == "ambient-pressure" and bound["image"] in contract.STAGED_IMAGES.values()
            if switches:
                selection += ["--progress-timeout-ms", "60000", "--activity-timeout-ms", "75000"]
            args = uart.build_parser().parse_args(["--profile", "SAFE", "--port", contract.LC001_UART,
                "--baud", "115200", "--timeout-ms", "75000" if switches else "30000", "--checkpoint-reset", "--fast-fail-on-missing-hello",
                "--out", str(path), *selection])
            started = time.monotonic()
            try:
                code = uart.run(args, service_permit=permit)
            finally:
                if switches and permit.db.execute("SELECT 1 FROM sqlite_master WHERE name='switch_checks'").fetchone():
                    with permit.db:
                        permit.db.execute("UPDATE switch_checks SET started=NULL WHERE session=?", (session,))
            raw = json.loads(path.read_bytes())
            report["cases"].append(dict(case=case, raw=raw, exit_code=code, started_monotonic_s=started,
                                        finished_monotonic_s=time.monotonic()))
            if path.with_name(path.name + ".reset.json").exists():
                raise ValueError(f"{case}: reset checkpoint present")
            validate_case(case, raw, code)
        report["host_checks"] = analyze(report["cases"], bound["image"])
        permit.check()
        report["status"] = "passed"
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        report["error"] = str(exc)
    finally:
        with (folder / "production-service.json").open("xb") as stream:
            stream.write(evidence_bytes(report))
    return 0 if report["status"] == "passed" else 2


def main():
    from tools import pi_hil_session as hil
    from .app_mcu_session import Permit
    session = sys.argv[1]
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        permit = Permit(db, session, os.environ.pop("LABCRAFT_SERVICE_PERMIT"))
        return collect(permit, session, Path(permit.binding["folder"]))


if __name__ == "__main__":
    sys.exit(main())
