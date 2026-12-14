"""Shared Windows and Pi rules for SAFE, attended qualification and recovery."""

import hashlib
import re
from datetime import datetime, timezone
from uuid import UUID, uuid5


PILOT_STAMP = re.compile(rb"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ 0-3][0-9] [0-9]{4} [0-2][0-9]:[0-5][0-9]:[0-5][0-9](?=\x00)")
PILOT_GUARD_FILES = ("FreeRTOS-interface/App.py", "tools/update_and_restart.py",
                     "FreeRTOS-interface/dfu_update.py", "tools/pi_hil_session.py")
PILOT_SAFE_SOURCES = ("firmware/Core/Src/Diagnostics.cpp", "firmware/Core/Src/Orchestrator.cpp")
LC001_MACHINE_UUID = "29e9ecec-9fed-48e4-be7d-69d8e40bdea7"
LC001_WIRED_POLICY = "lc001-wired-readback-v1"
APP_MCU_CONFIRMATION = "I authorize the attended app-to-MCU transport suite on idle LC-001"
PRODUCTION_SERVICE_CONFIRMATION = "I authorize the attended passive Production checks on idle LC-001"
PRODUCTION_SERVICE_IMAGE = "6b934b22bf6bd60e366454e432694883a816a50e6eb916e64d501ea725fd9fca"
RECOVER_2019 = "I confirm LC-001 is stationary with Z supported and motor power inhibited for release-only recovery"
# Historical pinned builds remain eligible for release-only recovery.
PREVIOUS_TIMING_IMAGE = "1acb8f135b97b41bcf3e20128bbddeb065626ae57481727fd20aa67f94bd7b8e"
ATTENDED_PRINT = "I authorize one attended printer head calibration and full array on LC-001"
PRINT_IMAGE = "d39162bb1150ceec0331b344221c79e443055f2c987f0cfc43a7f9e88d84daa5"
PRINT_CHECKOUT = "/home/labcraft/LabCraft_printer-dev"
PRINT_PYTHON = "/home/labcraft/LabCraft_printer/env/bin/python"
PRINT_BINDING = "/home/labcraft/.config/LabCraft/operator-print-fe439433.json"
PRINT_RECOVERY = "I confirm the head is unloaded, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
ATTENDED_2002 = "I authorize one attended head-free 2002 on LC-001"
PREVIOUS_SIX_IMAGE = "bbc549711ca2e5d265a0a10304f007cada6ac16c7b9416d910e47aec69ab52d1"
# Measured Debug qualification builds. Only the exact tracked bytes at
# the pushed session HEAD are eligible. Never read ignored build outputs here.
SIX_DRIVER_IMAGE = "11407413e104a9cd8de79a49fa52128966942c9fe2b63519b1d4b79ec3f8f23c"
PRE_SPACING_SIX_IMAGE = "9c94bfa2cad1a6bc67c517c3de5d97b415548e21af9453d91641c2a3d3c4fa79"
TIMING_IMAGE = "c0cc5c91e03a0b556e51519f66b3e127158140e8a4596ec8633d55634ed390dc"
HOME_IMAGE = "0e37b6cbc35746ae2457f59b03b9cca493daa28fbf810a64adce47ff1f76a07f"
SIX_HOME = "I authorize one attended six-driver XY repeat-home check on LC-001 with motor power initially off"
SIX_MOTION = "I authorize one attended six-driver 2019 on LC-001 with motor power initially off"
SIX_PRESSURE = "I authorize one attended six-driver open-air 2104 on LC-001 with motor power initially off"
SIX_PRESSURE_RECOVERY = "I confirm LC-001 is vented and stationary with Z supported and motor power inhibited for regulator release recovery"
SIX_TIMING = "I authorize one attended six-driver 2097 on LC-001 with motor power initially off"
SIX_GRANTS = {"attended-2019": SIX_MOTION, "attended-2097": SIX_TIMING, "attended-2104": SIX_PRESSURE,
              "attended-xy-home": SIX_HOME}
LC001_UART = "/dev/ttyAMA0"
# Immutable optimized leg of the matched LAB-84 measurement.
LC001_OPTIMIZED_SESSION = "46a905c8-38b6-47ce-9a41-5c514cfa0f01"
LC001_OPTIMIZED_REPORT_SHA = "340cdf3b86145faf5aa53ce3469a51fe5bbf18c5c9bef1eda3eae497626b5b13"


# Recovery only. No start commands or permits exist for these historical fixtures.
SOCKET6_MOTOR_RECOVERY = "I confirm socket 6 motor power is physically off and reset is safe for release recovery"
Z_PROOF_IMAGE = "10087775952ee2dbc0e48c3e94834e9fe82348220b34f7d82fc8cbde1ca17d05"
Z_PROOF_RECOVERY = "I confirm Z is independently supported, all axes are stationary and motor power is off for release recovery"
DRIVER1_RECOVERY = "I confirm DRIVER1 and both X drives are stationary with motor power off for release recovery"


ATTENDED_FIXTURES = {
    "attended-print": ("attended_print_id", ATTENDED_PRINT),
    "attended-2002": ("attended_2002_id", ATTENDED_2002),
    **{action: (action.replace("-", "_") + "_id", phrase) for action, phrase in SIX_GRANTS.items()},
}


def fixture_grant(action, request, *, preview=False):
    # A stale request must not silently degrade to an ordinary SAFE pilot.
    if action in ("attended-driver1", "attended-socket6") or any(
            key.startswith(("socket6", "driver1", "attended_socket6", "attended_driver1")) or
            key in ("dual_x_proof", "x_threshold_search", "z_proof", "native_gantry")
            for key in request):
        raise ValueError("Retired motor fixture")
    selected = [(key, phrase) for key, phrase in ATTENDED_FIXTURES.values() if request.get(key) is not None]
    if not selected and action not in ATTENDED_FIXTURES:
        return None
    if selected != [ATTENDED_FIXTURES.get(action)]:
        raise ValueError("Conflicting attended fixture or missing session ID")
    key, phrase = selected[0]
    session = request[key]
    if (not isinstance(session, str) or str(UUID(session)) != session or request.get("bench_mode") is not True
            or (not preview and request.get("attended_confirmation") != phrase)):
        raise ValueError("Invalid attended fixture session grant")
    return session


def six_image(action):
    if action not in SIX_GRANTS:
        raise ValueError("Unknown six-driver fixture")
    if action == "attended-xy-home":
        return HOME_IMAGE
    return TIMING_IMAGE if action == "attended-2097" else SIX_DRIVER_IMAGE


def six_pressure_recovery_image(sha256):
    return sha256 in (SIX_DRIVER_IMAGE, PRE_SPACING_SIX_IMAGE, PREVIOUS_SIX_IMAGE)


def verify_six_fixture(action, sha256, confirmation, *, preview=False):
    if action not in SIX_GRANTS:
        if six_pressure_recovery_image(sha256) or sha256 in (TIMING_IMAGE, HOME_IMAGE) or confirmation in SIX_GRANTS.values():
            raise ValueError("A six-driver fixture requires its own action")
        return False
    if sha256 != six_image(action):
        raise ValueError("Wrong image for the six-driver fixture")
    if (not preview or confirmation) and confirmation != SIX_GRANTS[action]:
        raise ValueError("Six-driver image and fixture confirmation disagree")
    return True


def six_sequence(action):
    check = {
        "attended-2019": "2019 app homing, XY reversals, diagonals, live long-Z clearance and triggered home",
        "attended-xy-home": "2097 Z clearance, one settling XY home and ten scored XY homes, no travel legs",
        "attended-2097": "2097 app homing, baseline homes, isolated X/Y/diagonal pairs, six combined legs and repeat home",
        "attended-2104": "2148 P/R homes, R then P readiness, ten alternating open-air 2104 pairs",
    }[action]
    recovery = "confirm standstill and inhibited motor power"
    if action == "attended-2104":
        recovery += " with both channels vented"
    return ["candidate SAFE", "confirm fixture and motor power", "SAFE capability probe",
            "six isolated UARTs with all bridges disabled", check, "verify UART idle", recovery, "release SAFE"]



def idle_session_id(request):
    service = request.get("production_service_id")
    return request.get("app_mcu_id") if service is None else service


def requires_windows_heartbeat(request):
    if idle_session_id(request) or request.get("action") == "attended-2002":
        return True
    if request.get("action") != "attended-2104":
        return False
    # Only the six-driver fixture has both local power gates and a single-use
    # pressure permit. Windows observes its detached Pi owner like 2019.
    # This selects the transport only. session_grant still verifies the request.
    return not (request.get("bench_mode") is True
                and request.get("attended_confirmation") == SIX_PRESSURE
                and request.get("development_artifact_sha256") == SIX_DRIVER_IMAGE
                and request.get("attended_2104_id")
                and request["attended_2104_id"] == request.get("windows_transaction_id"))


def candidate_grant(request, max_attempts):
    return {"request": request, "candidates": [[r["commit"], r["sha256"]] for r in request["pilot_candidates"]],
            "max_attempts": max_attempts, "restore_on_close": True}


def record_heartbeat_gap(evidence, started, previous, observed, **details):
    gap = observed - previous
    if gap > 1.5:
        evidence["gaps"].append(dict(gap_s=gap, elapsed_s=observed - started,
                                     observed_monotonic_s=observed, **details))
    return gap


def comparison_session(campaign, leg):
    if type(leg) is not int or leg not in (1, 2, 3) or str(UUID(campaign)) != campaign:
        raise ValueError("Expected a campaign UUID and legacy roundtrip 1, 2 or 3")
    return str(uuid5(UUID(campaign), f"legacy-roundtrip-{leg}"))


def safe_boot_count(payload):
    rows = [r for r in payload["results"] if r["test_id"] == 1041]
    if len(rows) != 1 or rows[0].get("pass") is not True or rows[0]["name"] != "crash_record_retained_safe":
        raise ValueError("Missing SAFE retained MCU boot witness")
    boot = rows[0]["metrics"].get("boot")
    if type(boot) is not int or not 0 < boot <= 0xffffffff:
        raise ValueError("Invalid retained MCU boot counter")
    return boot


def pilot_build_stamp(image):
    found = PILOT_STAMP.findall(image)
    if len(found) != 1:
        raise ValueError("Pilot image must contain one unambiguous firmware build stamp")
    stamp = found[0].decode("ascii")
    # Check the numeric fields independent of the host locale.
    month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(stamp[:3]) + 1
    datetime(int(stamp[7:11]), month, int(stamp[4:6]), int(stamp[12:14]), int(stamp[15:17]), int(stamp[18:20]))
    return stamp


def pilot_images(commits, read_image, release, *, single_candidate=False, pressure_freshness=False, production_service=False):
    expected = 1 if single_candidate or pressure_freshness or production_service else 2
    if (len(commits) != expected or len(set(commits)) != expected
            or not all(re.fullmatch(r"[0-9a-f]{40}", item) for item in commits)):
        raise ValueError(f"Pilot requires {expected} distinct full candidate commit IDs")
    images = []
    stamps = {pilot_build_stamp(release)}
    for commit in commits:
        data = read_image(commit)
        stamp = pilot_build_stamp(data)
        if stamp in stamps:
            raise ValueError("The two candidates and release require distinguishable build stamps")
        stamps.add(stamp)
        images.append({"commit": commit, "sha256": hashlib.sha256(data).hexdigest(), "build_stamp": stamp})
    if production_service and images[0]["sha256"] != PRODUCTION_SERVICE_IMAGE:
        raise ValueError("The candidate differs from the measured Production image")
    return images


def pressure_freshness_evidence(raw):
    """Verify the opt-in collector separately from both strict firmware-state SAFE proofs."""
    ids = [1006, 1041, 1050, 1051, 1052, 1053, 1054]
    rows = raw["results"]
    if (raw["profile"] != "SAFE" or raw["aborted"] is not False
            or [r["test_id"] for r in rows] != ids or any(r["pass"] is not True for r in rows)
            or any(raw["summary"][k] != n for k, n in (("total", 7), ("passed", 7), ("failed", 0)))):
        raise ValueError("Incomplete pressure diagnostic inventory")
    for row in rows[2:]:
        test_id, m = row["test_id"], row["metrics"]
        if not all(type(v) is int and 0 <= v <= 0xffffffff for v in m.values()):
            raise ValueError("Invalid pressure diagnostic measurement")
        if test_id == 1054:
            ok = (1000 <= m["window"] <= 1300 and 49 <= m["pn"] <= 1300 and 49 <= m["rn"] <= 1300 and m["pair"] == 2
                  and m["plate"] == m["rlate"] == 0 and 0 < min(m["pmax"], m["rmax"])
                  and max(m["pmax"], m["rmax"]) <= 20)
        else:
            ok = (m["ch"] == (test_id - 1050) % 2 and m["ok"] == 1 and m["pair"] == m["deny"] == 0
                  and 0 < (m["new"] - m["pre"]) % (2**32) < 1000)
            if test_id < 1052:
                ok = (ok and m["pre"] == m["post"] and m["age"] <= 20 and m["reads"] == m["rec"] == 1
                      and m["err"] == 4 and 0 < m["ms"] <= 300)
            else:
                ok = ok and 20 < m["age"] < 250 and m["other"] == 1
        if not ok:
            raise ValueError(f"Invalid pressure freshness evidence in row {test_id}")
    return {"status": "passed", "profile": "SAFE", "selector": 1049, "result_count": 7, "results": rows}


def pilot_live_stamp(raw, expected):
    rows = [row for row in raw["results"] if row.get("test_id") == 1006]
    if len(rows) != 1:
        raise ValueError("Missing or duplicate live SAFE build result 1006")
    row = rows[0]
    metrics = row.get("metrics") or {}
    if (row.get("name") != "fw_build_info" or row.get("pass") is not True
            or metrics.get("build_epoch") != expected or metrics.get("version_len") != len(expected)):
        raise ValueError("Live SAFE build witness differs from the staged image")
    return expected


def pilot_seconds_left(expires):
    deadline = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    if deadline.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Pilot expiry must be absolute UTC")
    remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
    if not 600 < remaining <= 2700:
        raise ValueError("Pilot expiry must allow the 600 s recovery reserve and be within 45 minutes")
    return remaining
