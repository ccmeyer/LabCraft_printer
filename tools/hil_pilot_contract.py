"""Shared, offline-readable contract for the first SAFE multi-candidate pilot."""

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
ATTENDED_2019 = "I authorize one attended Production 2019 on inhibited LC-001"
ATTENDED_STALLGUARD = "I authorize one attended XYZ StallGuard 2019 on LC-001 with motor power initially off"
ATTENDED_TIMING = "I authorize one attended StallGuard 2097 production homing and XY timing run on LC-001 with motor power initially off"
TIMING_BASELINE_IMAGE = "34620808a0fde110df24a7f89dd40d97455f309e747ffb533a0486e6fe5d89aa"
TIMING_OPTIMIZED_IMAGE = "64f24af580ca2a41069b314e15b4933aa040152cec609ae54eab4b18381d251f"
TIMING_FAST_HOME_IMAGE = "a896249a9dc06496bdb100a1e3a313c29e13342dbdcfc652f952b42c466d14e3"
RETIRED_TIMING_IMAGES = (TIMING_BASELINE_IMAGE, TIMING_OPTIMIZED_IMAGE, TIMING_FAST_HOME_IMAGE)
TIMING_IMAGE = "1acb8f135b97b41bcf3e20128bbddeb065626ae57481727fd20aa67f94bd7b8e"
STALLGUARD_IMAGE = "6c1c6d72242c935349a558de033c4c865df2cdd4a2bb82949440705fea7b75b1"
RETIRED_STALLGUARD_IMAGE = "bb6a3f9ee0653acb822262c6d4d9f344892d1de7dfcc3819f73eca26317486bc"
ATTENDED_PRINT = "I authorize one attended printer head calibration and full array on LC-001"
PRINT_IMAGE = "d39162bb1150ceec0331b344221c79e443055f2c987f0cfc43a7f9e88d84daa5"
PRINT_CHECKOUT = "/home/labcraft/LabCraft_printer-dev"
PRINT_PYTHON = "/home/labcraft/LabCraft_printer/env/bin/python"
PRINT_BINDING = "/home/labcraft/.config/LabCraft/operator-print-fe439433.json"
PRINT_RECOVERY = "I confirm the head is unloaded, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
ATTENDED_2002 = "I authorize one attended head-free 2002 on LC-001"
SIX_DRIVER_IMAGE = "8a1ff6cbfa9d999f9d973775d44613672d22747176b6365b625eb524f0a1eca6"
SIX_MOTION = "I authorize one attended six-driver 2019 on LC-001 with motor power initially off"
SIX_PRESSURE = "I authorize one attended six-driver open-air 2104 on LC-001 with motor power initially off"
SIX_PRESSURE_RECOVERY = "I confirm LC-001 is vented and stationary with Z supported and motor power inhibited for regulator release recovery"
SIX_GRANTS = {"attended-2019": SIX_MOTION, "attended-2104": SIX_PRESSURE}
ATTENDED_2104 = "I authorize one attended open-air 2104 on LC-001"
LC001_UART = "/dev/ttyAMA0"
SOCKET6_IMAGE = "e822c764d3549e62965bf09294d82df25175c228c9c5254ebd142c58311d64cd"
SOCKET6_CONFIRMATION = "I authorize one attended motor-disconnected socket 6 configuration check on LC-001"
# Immutable optimized leg of the matched LAB-84 measurement.
LC001_OPTIMIZED_SESSION = "46a905c8-38b6-47ce-9a41-5c514cfa0f01"
LC001_OPTIMIZED_REPORT_SHA = "340cdf3b86145faf5aa53ce3469a51fe5bbf18c5c9bef1eda3eae497626b5b13"


SOCKET6_MOTOR_IMAGE = "23fccf9f656bed439caeb05910e8f94b8ac51a444af801a6387417cc8cff6161"
SOCKET6_SWEEP_IMAGE = "21fb9e967507059454ba351f5d704e522ad80d86c982cb239a12ab67d7f3d856"
SOCKET6_Y_IMAGE = "a72155429fe06aa9395e77cc889f15a1dba72ede4dbafdde47751f30e4f1c7c1"
SOCKET6_Y_SEARCH_IMAGE = "23e9cdc32e0d242f6863b7866d89da969950e9e266913fbee613cb1a51337bcc"
SOCKET6_Y_FREE_IMAGE = "411b1f473c7e209e61b84b296ee3ce87526f1eee246a6dab0df2cf7cabeecc1c"
SOCKET6_Y_FREE_CONFIRMATION = "I authorize the attended SGTHRS 20 free-space Y moves on socket 6 with motor power initially off"
SOCKET6_Y_REPEAT_CONFIRMATION = "I authorize the attended 16 to 24 socket 6 Y repeat comparison with motor power initially off"
SOCKET6_Y_SEARCH_CONFIRMATION = "I authorize the attended 30 mm socket 6 Y threshold search on LC-001 with motor power initially off"
SOCKET6_Y_CONFIRMATION = "I authorize one attended 20 mm dense-foam Y pull through socket 6 with motor power initially off"
SOCKET6_Y_CONTACT_CONFIRMATION = "I authorize one attended Y pull starting in contact with the padded frame stop on socket 6 with motor power initially off"
SOCKET6_DIAG_IMAGE = "b5ab477b7cfae383fef4ea86f7926236cdf035575180931557ad566e6d56c3a8"
SOCKET6_DIAG_CONFIRMATION = "I authorize the attended hands-clear socket 6 DIAG stop test with motor power initially off"
SOCKET6_SWEEP_CONFIRMATION = "I authorize the attended unloaded socket 6 speed sweep with motor power initially off"
SOCKET6_MOTOR_CONFIRMATION = "Motor power is off for the unloaded socket 6 test"
SOCKET6_MOTOR_RECOVERY = "I confirm socket 6 motor power is physically off and reset is safe for release recovery"
DRIVER1_IMAGE = "c00266a5e9569549116f8978bec90da3886d2372d13ee9124f86198b039135ac"
DRIVER1_CONFIRMATION = "I authorize the attended DRIVER1 Y frame-stop trial with 1000 edges after expected contact and motor power initially off"
DRIVER1_SEARCH_GAP_EDGES = 708
DRIVER1_SEARCH_CONFIRMATION = "I authorize the attended two-speed DRIVER1 Y threshold search on LC-001 with motor power initially off"
X_SEARCH_CONFIRMATION = "I authorize the attended dual-X extended frame threshold search on LC-001 with motor power initially off"
X_SEARCH_IMAGE = "6b378fe5542fe1692ba082cd37c05e69fc8f82e1e97e6eb25c2e5aa61f54cefb"
PREVIOUS_X_PROOF_IMAGES = ("d8e8929386be6dcd47c971b4a4483df473f369084032928c06109a5273854e18",
                           "7804e09e6403b096f680233f7ae6798c1fe4634a7a99767e8c6586e6bd8dc1e4",
                           "2042df47df57ec24b633f6a8993349d28120f6009656c0ef1a3171d34edb8f7b")
DUAL_X_CONFIRMATION = "I authorize the attended dual-X free-space DIAG checks on LC-001 with motor power initially off"
NATIVE_GANTRY_CONFIRMATION = "I authorize the attended native gantry UART and dual-X free-space checks on LC-001 with motor power initially off"
NATIVE_GANTRY_IMAGE = "8da25715801eb80c2af7c1d9a7f966be81253744f6d7bccf56dc0a33afa269fc"
Z_PROOF_CONFIRMATION = "I authorize the attended supported DRIVER0 Z free-space DIAG check on LC-001 with motor power initially off"
Z_PROOF_IMAGE = "10087775952ee2dbc0e48c3e94834e9fe82348220b34f7d82fc8cbde1ca17d05"
Z_PROOF_RECOVERY = "I confirm Z is independently supported, all axes are stationary and motor power is off for release recovery"
DUAL_X_IMAGE = "6fbf405f9bf7858589ceb5782e07ae75460156152202979a97310d0973a5ecc2"
DRIVER1_RECOVERY = "I confirm DRIVER1 and both X drives are stationary with motor power off for release recovery"


ATTENDED_FIXTURES = {
    "attended-driver1": ("attended_driver1_id", DRIVER1_CONFIRMATION),
    "attended-socket6": ("attended_socket6_id", SOCKET6_MOTOR_CONFIRMATION),
    "attended-print": ("attended_print_id", ATTENDED_PRINT),
    "attended-2002": ("attended_2002_id", ATTENDED_2002),
    "attended-2019": ("attended_2019_id", ATTENDED_2019),
    "attended-2097": ("attended_2097_id", ATTENDED_TIMING),
    "attended-2104": ("attended_2104_id", ATTENDED_2104),
}


def driver1_images(x_search, dual_x_proof, z_proof=False, native_gantry=False):
    if native_gantry:
        return (NATIVE_GANTRY_IMAGE,) if dual_x_proof and not (x_search or z_proof) else ()
    if z_proof:
        return (Z_PROOF_IMAGE,)
    if x_search:
        return (X_SEARCH_IMAGE,)
    if dual_x_proof:
        return (DUAL_X_IMAGE, *PREVIOUS_X_PROOF_IMAGES, X_SEARCH_IMAGE)
    return (DRIVER1_IMAGE,)


def validate_driver1_gap(gap, search):
    if type(search) is not bool or type(gap) is not int:
        raise ValueError("Require an integer DRIVER1 gap and a boolean search flag")
    if search:
        if gap != DRIVER1_SEARCH_GAP_EDGES:
            raise ValueError(f"DRIVER1 search requires the observed {DRIVER1_SEARCH_GAP_EDGES}-edge gap")
    elif gap % 2 or not 800 <= gap <= 1800:
        raise ValueError("Require measured optical-to-frame gap in active Y edges (even, 800-1800)")


def fixture_grant(action, request, *, preview=False):
    gap = request.get("driver1_frame_gap_edges")
    frame_search = request.get("driver1_threshold_search", False)
    z_proof = request.get("z_proof", False)
    if type(z_proof) is not bool or (z_proof and (action != "attended-driver1" or gap is not None or
            frame_search or request.get("dual_x_proof") or request.get("x_threshold_search"))):
        raise ValueError("Z proof requires its own supported free-space fixture")
    x_search = request.get("x_threshold_search", False)
    if type(x_search) is not bool or (x_search and (action != "attended-driver1" or gap is not None or
                                                    frame_search or request.get("dual_x_proof"))):
        raise ValueError("X frame search requires its own fixture and independent X contact bounds")
    dual_x = request.get("dual_x_proof", False)
    native = request.get("native_gantry", False)
    if type(native) is not bool or (native and not dual_x):
        raise ValueError("Native gantry UART requires the dual-X free-space proof")
    if type(dual_x) is not bool or (dual_x and (action != "attended-driver1" or gap is not None or frame_search)):
        raise ValueError("Dual-X requires its own free-space fixture without a Y frame search or gap")
    if type(frame_search) is not bool or (frame_search and action != "attended-driver1"):
        raise ValueError("DRIVER1 search needs its own attended fixture")
    if action == "attended-driver1" and not (dual_x or x_search or z_proof):
        validate_driver1_gap(gap, frame_search)
    elif gap is not None:
        raise ValueError("Frame gap only applies to the DRIVER1 fixture")
    sweep = request.get("socket6_sweep", False)
    if type(sweep) is not bool or (sweep and action != "attended-socket6"):
        raise ValueError("The unloaded speed sweep needs its own socket 6 fixture grant")
    diag = request.get("socket6_diag_stop", False)
    if type(diag) is not bool or (diag and (action != "attended-socket6" or sweep)):
        raise ValueError("The DIAG stop test needs its own socket 6 fixture grant")
    y_sweep = request.get("socket6_y_sweep", False)
    if type(y_sweep) is not bool or (y_sweep and (action != "attended-socket6" or sweep or diag)):
        raise ValueError("The installed Y sweep needs its own exclusive fixture grant")
    contact = request.get("socket6_y_start_in_contact", False)
    if type(contact) is not bool or (contact and not y_sweep):
        raise ValueError("Start in contact requires the installed Y fixture")
    search = request.get("socket6_y_threshold_search", False)
    if type(search) is not bool or (search and (not y_sweep or contact)):
        raise ValueError("The Y threshold search requires its own exclusive fixture grant")
    repeat = request.get("socket6_y_repeat", False)
    if type(repeat) is not bool or (repeat and not search):
        raise ValueError("Y repeat comparison requires the numbered search fixture")
    free = request.get("socket6_y_free", False)
    if type(free) is not bool or (free and (not y_sweep or search or contact)):
        raise ValueError("Free-space production moves require their own centered Y fixture")
    selected = [(key, phrase) for key, phrase in ATTENDED_FIXTURES.values() if request.get(key) is not None]
    if not selected and action not in ATTENDED_FIXTURES:
        return None
    if selected != [ATTENDED_FIXTURES.get(action)]:
        raise ValueError("Conflicting attended fixture or missing session ID")
    key, phrase = selected[0]
    if action in SIX_GRANTS and request.get("attended_confirmation") == SIX_GRANTS[action]:
        phrase = SIX_GRANTS[action]
    elif action == "attended-2019" and request.get("attended_confirmation") == ATTENDED_STALLGUARD:
        phrase = ATTENDED_STALLGUARD
    elif native:
        phrase = NATIVE_GANTRY_CONFIRMATION
    elif z_proof:
        phrase = Z_PROOF_CONFIRMATION
    elif x_search:
        phrase = X_SEARCH_CONFIRMATION
    elif dual_x:
        phrase = DUAL_X_CONFIRMATION
    elif frame_search:
        phrase = DRIVER1_SEARCH_CONFIRMATION
    elif free:
        phrase = SOCKET6_Y_FREE_CONFIRMATION
    elif repeat:
        phrase = SOCKET6_Y_REPEAT_CONFIRMATION
    elif search:
        phrase = SOCKET6_Y_SEARCH_CONFIRMATION
    elif y_sweep:
        phrase = SOCKET6_Y_CONTACT_CONFIRMATION if contact else SOCKET6_Y_CONFIRMATION
    elif sweep:
        phrase = SOCKET6_SWEEP_CONFIRMATION
    elif diag:
        phrase = SOCKET6_DIAG_CONFIRMATION
    session = request[key]
    if (not isinstance(session, str) or str(UUID(session)) != session or request.get("bench_mode") is not True
            or (not preview and request.get("attended_confirmation") != phrase)):
        raise ValueError("Invalid attended fixture session grant")
    return session


def verify_six_fixture(action, sha256, confirmation, *, preview=False):
    six = sha256 == SIX_DRIVER_IMAGE
    if six and action not in SIX_GRANTS:
        raise ValueError("Six-driver qualification requires its own 2019 or 2104 fixture")
    if not preview or confirmation:
        if (six and confirmation != SIX_GRANTS[action]) or (not six and confirmation in SIX_GRANTS.values()):
            raise ValueError("Six-driver image and fixture confirmation disagree")
    return six


def verify_motion_image(sha256, confirmation, *, timing=False):
    if timing:
        if sha256 != TIMING_IMAGE or confirmation != ATTENDED_TIMING:
            raise ValueError("Wrong image or grant for attended 2097")
        return True
    if verify_six_fixture("attended-2019", sha256, confirmation):
        return True
    guarded = sha256 == STALLGUARD_IMAGE
    if (sha256 in (NATIVE_GANTRY_IMAGE, RETIRED_STALLGUARD_IMAGE, *RETIRED_TIMING_IMAGES, TIMING_IMAGE)
            or confirmation != (ATTENDED_STALLGUARD if guarded else ATTENDED_2019)):
        raise ValueError("Wrong image for the attended 2019 fixture")
    return guarded


def idle_session_id(request):
    service = request.get("production_service_id")
    return request.get("app_mcu_id") if service is None else service


def socket6_grant(request, *, preview=False):
    session = request.get("socket6_id")
    if session is None:
        return None
    conflicting = ("app_mcu_id", "production_service_id", "pressure_freshness_id", "timed_pilot_id",
                   "comparison_id", "comparison_leg", "close_of", "status_of", "retest_of", "recovery_of",
                   *(field for field, _ in ATTENDED_FIXTURES.values()))
    if (request["action"] != "safe-pilot" or request.get("bench_mode") is not True
            or not isinstance(session, str) or str(UUID(session)) != session
            or request.get("windows_transaction_id", session) != session or request.get("port") != LC001_UART
            or request.get("released_tag") != "v1.3.1"
            or request.get("machine_uuid", request.get("pilot_machine_uuid")) != LC001_MACHINE_UUID
            or any(request.get(field) is not None for field in conflicting)
            or (not preview and request.get("attended_confirmation") != SOCKET6_CONFIRMATION)):
        raise ValueError("Socket 6 requires its own single-use attended LC-001 fixture grant")
    return session


def socket6_evidence(raw):
    ids = [1006, 1041, 1096]
    rows = raw["results"]
    if (raw["profile"] != "SAFE" or raw["aborted"] is not False or raw.get("startup_reset_report")
            or raw.get("reset_report") or raw.get("operator_interactions") or [r["test_id"] for r in rows] != ids
            or any(r["pass"] is not True for r in rows) or rows[2]["name"] != "socket6_tmc2209_config"
            or raw["summary"] != {"total": 3, "passed": 3, "failed": 0}):
        raise ValueError("Incomplete socket 6 SAFE inventory")
    m = rows[2]["metrics"]
    if (set(m) != set("io orig test end c0 c1 c2 restore irq diag edges".split())
            or not all(type(v) is int and 0 <= v <= 0xffffffff for v in m.values())
            or m["io"] & 0xff00009d != 0x21000001 or m["orig"] ^ 0x100 != m["test"] or m["end"] != m["orig"]
            or m["c0"] > 255 or m["c1"] != (m["c0"] + 1) % 256 or m["c2"] != (m["c0"] + 2) % 256
            or m["restore"] != 1 or m["irq"] != 1 or m["diag"] or m["edges"]):
        raise ValueError("Invalid socket 6 driver or idle DIAG evidence")
    return {"status": "passed", "selector": 1096, "metrics": m}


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
