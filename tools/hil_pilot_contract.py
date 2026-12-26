"""Shared, offline-readable contract for the first SAFE multi-candidate pilot."""

import hashlib
import json
import math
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
M1B_PRESSURE_IMAGE = "1179ab8fb3149be0d6cea49b5d0ba80aebdaaf66463b1b40bb40868a60bdff3b"
M45_PRESSURE_IMAGE = "4fe749c405a9f508bd01737e87966b4514f642fbe5b07cfac7a9edfafa3a11d3"
M45_EXPORT_IMAGE = "c4cbfbf3a6cee1f5c8e58f3e25616e174ba5700f52aad071645aeb71fac31bf9"
M45_STARTUP_IMAGE = "d7362bfee9ca79e177a4d88ada5c42c1c8c91eca2e2860a3ff3ddcb81de5eb49"
M45_RECOVERY_IMAGE = "3dc1377d58ce77f0aa8f47f59c90f8a3b13ec81cf91cdfd8f73482b81b84511f"
M45_RECORDER_IMAGE = "e54b60458ae62bbdff3816c35f026f1ac8fb9113b7f25ab9d8e4ae0d87d91de9"
ATTENDED_REGULATORS = "I authorize one attended Clear Queue and Rehome Regulators recovery for the retained print limit on LC-001"
# The Pressure logger exports for at most one second after BYE_DONE.
PERF_DRAIN_S = 1.1
REDUCED_HOME_IMAGE = "d89c55cbfdaf12fcb274a35f018b00b3341c23b995671097ad1586677255276a"
STAGED_IMAGES = {
    "refuel": "4b5470528b0268065b7ac252dbb7d9e1591dc6645a8bd35cad4263c79161af4e",
    "print": "535af26f47bce95851da024c0fb35988acf5e73b2bd3c41a820aab5ce03f5e4f",
}
# Pressure (psi), valve width (us), total starts including the three after recovery.
STAGED_SETTINGS = {"print": (1.0, 2500, 1300), "refuel": (0.5, 3000, 1000)}
RECOVER_2019 = "I confirm LC-001 is stationary with Z supported and motor power inhibited for release-only recovery"
ATTENDED_2019 = "I authorize one attended Production 2019 on inhibited LC-001"
ATTENDED_PRINT = "I authorize one attended printer head calibration and full array on LC-001"
ATTENDED_PICKUP = "I authorize one attended Water96 setup, slot 1 pickup and return without dispensing on LC-001"
ATTENDED_CALIBRATION = "I authorize one attended slot 1 Water96 pickup with 200 uL, imager calibration only, return and park without array printing on LC-001"
ATTENDED_ARRAY = "I authorize one attended slot 1 Water96 pickup with 200 uL, imager calibration, one 96-well array with Pause and Resume, return and park on LC-001"
WATER96_ACTIONS = ("attended-print", "attended-pickup", "attended-calibration", "attended-array")
# Water96 uses the Production build from 20d88956. Retain 2e30cb53 for release recovery.
# This contract is also embedded in the remote worker without checkout imports.
M56_IMAGE = "4a43a6b3e47b273169e29d291458c58e5f1da3cc1a95b0151ffa72a036a309b3"
M56_STAMP = "Dec 25 2026 23:44:57"
PRINT_IMAGE = M56_IMAGE
LEGACY_PRINT_IMAGE = "ca226aafe54094f5095d28a4edf03cb4d195c02e604c0d8e9c47d669f7822da9"
PRINT_CHECKOUT = "/home/labcraft/LabCraft_printer-dev"
PRINT_PYTHON = "/home/labcraft/LabCraft_printer/env/bin/python"
PRINT_BINDING = "/home/labcraft/.config/LabCraft/operator-print-fe439433.json"
PRINT_RECOVERY = "I confirm the head is unloaded, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
PICKUP_RECOVERY = "I confirm the Water head is back in slot 1, the gripper is empty and clear, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
CALIBRATION_RECOVERY = "I confirm calibration has stopped, the Water head is in slot 1, the gripper is empty and clear, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
ARRAY_RECOVERY = "I confirm array printing has stopped, the Water head is in slot 1, the gripper is empty and clear, LC-001 is vented and stationary, Z is safe and motor power is inhibited for release recovery"
ATTENDED_2002 = "I authorize one attended head-free 2002 on LC-001"
ATTENDED_2104 = "I authorize one attended open-air 2104 on LC-001"
LC001_UART = "/dev/ttyAMA0"
# Immutable optimized leg of the matched LAB-84 measurement.
LC001_OPTIMIZED_SESSION = "46a905c8-38b6-47ce-9a41-5c514cfa0f01"
LC001_OPTIMIZED_REPORT_SHA = "340cdf3b86145faf5aa53ce3469a51fe5bbf18c5c9bef1eda3eae497626b5b13"


APP_PRESSURE = {
    "attended-startup": "I authorize one attended regulator startup and dry refuel vacuum to -1 psi on LC-001",
    "attended-sustained": "I authorize one attended 200-pair open-air dispense at 20 Hz on LC-001",
}


# Exact Pressure build from the integrated HIL-6E source. A rebuild requires review.
HIL6E_RECORDER_IMAGE = "147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79"
HIL6E_RECORDER_STAMP = "Dec 19 2026 20:17:16"
HIL6E_V3_IMAGE = "243197a4cbf303c88d5d31838c65ea4828a4053cac856cde8686acc5780ad71e"
HIL6E_V3_STAMP = "Dec 20 2026 01:08:49"


# "passive_startup" names the non-actuating first SAFE exchange in receipts,
# including the one before a powered workload. Keep the original 3a schema.
# This status has no optional app extensions. Require a complete chunk from the
# pinned Comm.cpp layout, including an idle queue and cleared pause state.
PILOT_RECOVERY_RESERVE_S = 600
PASSIVE_STARTUP_TIMEOUT_US = 1_000_000
_STATUS_TAIL = (
    (0x52, 4), (0x51, 4), (0x53, 4), (0x54, 4), (0x55, 4), (0x56, 1), (0x57, 1),
    (0x90, 2), (0x91, 1), (0x92, 4),
)
_PASSIVE_STATUS = {
    "queue": (
        (0x12, 2), (0x13, 2), (0x14, 2), (0x15, 2), (0x30, 4), (0x31, 4),
        (0x32, 2), (0x33, 2), (0x34, 2), *((tag, 4) for tag in range(0x70, 0x76)),
        (0x50, 4), *_STATUS_TAIL,
    ),
    "position": (
        *((tag, 4) for tag in range(0x20, 0x28)), (0x60, 4), (0x61, 4), (0x62, 4),
        (0x63, 2), (0x64, 4), (0x40, 2), (0x41, 2), (0x80, 4), (0x81, 4), *_STATUS_TAIL,
    ),
}


def passive_status_chunk(payload):
    if len(payload) < 2 or payload[0] != 0x02:
        raise ValueError("Expected status after HELLO_ACK")
    kind = "queue" if payload[1] == 0x12 else "position"
    offset = 1
    for tag, width in _PASSIVE_STATUS[kind]:
        if payload[offset:offset + 2] != bytes((tag, width)):
            raise ValueError("Unexpected status field or width")
        offset += 2
        if 0x50 <= tag <= 0x57 and any(payload[offset:offset + width]):
            raise ValueError("Controller is busy or paused")
        offset += width
    if offset != len(payload):
        raise ValueError("Incomplete or extended status")
    return kind


def verify_passive_startup(check, run_id):
    if not isinstance(check, dict) or check.get("name") != "passive_startup_status" or check.get("pass") is not True:
        raise ValueError("Missing passive startup check")
    details = check.get("details")
    if (type(run_id) is not int or not isinstance(details, dict) or type(details.get("run_id")) is not int
            or details["run_id"] != run_id or type(details.get("wait_us")) is not int
            or not 0 <= details["wait_us"] < PASSIVE_STARTUP_TIMEOUT_US
            or not isinstance(details.get("status_payloads"), list)
            or len(details["status_payloads"]) not in (1, 2)
            or any(not isinstance(p, str) or len(p) not in (264, 292) for p in details["status_payloads"])):
        raise ValueError("Invalid passive startup binding or deadline")
    chunks = [passive_status_chunk(bytes.fromhex(p)) for p in details["status_payloads"]]
    if chunks not in (["queue"], ["position", "queue"]):
        raise ValueError("Missing ordered idle queue status")
    return details


def peak_recorder(image):
    """Only these exact builds have the reviewed startup, cost and peak records."""
    if image == HIL6E_RECORDER_IMAGE:
        return 2, HIL6E_RECORDER_STAMP
    if image == HIL6E_V3_IMAGE:
        return 3, HIL6E_V3_STAMP
    return None


def pressure_profile(action, image, *, production_service=False):
    """Derive the first SAFE and recorder policy after independent fixture admission.

    The pinned images have the plain two-chunk status layout above. Neither a
    recorder version alone nor an unrelated pilot carrying it opts into this.
    """
    if ((action == "safe-pilot" and production_service and image in (INHIBITED_IMAGE, C01_IMAGE))
            or (action == "attended-c02" and image == C01_IMAGE and c02_image_ready())
            or (action == "attended-c03" and image == C01_IMAGE and c03_image_ready())
            or (action == "attended-c04" and image == C01_IMAGE and c04_image_ready())
            or (action == "attended-d12" and image == C01_IMAGE and d12_image_ready())
            or (action in ("attended-d03", "attended-d04") and image == C01_IMAGE and d03_image_ready())):
        version = 3 if image == INHIBITED_IMAGE else C01_RECORDER if image == C01_IMAGE else V4_RECORDER
        return dict(cp2102_capture=True, recorder_version=version,
                    candidate_waits_for_idle_status=True)
    pressure = (action in APP_PRESSURE or action == "attended-2104"
                or (action == "safe-pilot" and production_service))
    capture = pressure and performance_image(image)
    return dict(cp2102_capture=capture, recorder_version=recorder_version(image) if capture else None,
                candidate_waits_for_idle_status=pressure and peak_recorder(image) is not None)


def verify_candidate_startup(stage, prior_run_id):
    """Bind the idle status to the first SAFE, never a probe, retest or release."""
    safe = stage.get("safe_validation") or {}
    captured = stage.get("collector_evidence") or {}
    if (not isinstance(safe, dict) or not isinstance(captured, dict)
            or stage.get("role") != "candidate-1"
            or (stage.get("artifact_sha256") not in monitored_images()
                and peak_recorder(stage.get("artifact_sha256")) is None)
            or safe.get("profile") != "SAFE" or safe.get("status") != "passed"
            or safe.get("result_count") != 30 or not captured.get("sha256")
            or safe.get("report_sha256") != captured["sha256"]
            or any(type(row.get("run_id")) is not int or row["run_id"] != prior_run_id
                   for row in (safe, captured))):
        raise ValueError("Startup evidence differs from the first candidate SAFE")
    return verify_passive_startup(stage.get("passive_startup"), prior_run_id)


def campaign_startup(remote, action, image, *, production_service=False):
    """Recompute the policy locally. A missing remote field must never opt out."""
    profile = pressure_profile(action, image, production_service=production_service)
    if not profile["candidate_waits_for_idle_status"]:
        return {}
    key = "production_service" if production_service else action.replace("-", "_")
    stages = remote.get("stages")
    probe = remote.get(key)
    if (not isinstance(stages, list) or not stages or not isinstance(stages[0], dict)
            or not isinstance(probe, dict)):
        raise ValueError("Missing candidate SAFE or pressure workload")
    if stages[0].get("artifact_sha256") != image:
        raise ValueError("First SAFE image differs from the pressure campaign")
    return {"passive_startup": verify_candidate_startup(stages[0], probe.get("prior_run_id"))}


def verify_peak_restoration(remote, release, final_state):
    """Same restoration evidence for live assessment and archived app replay."""
    stages = remote["stages"]
    if ([s["role"] for s in stages] != ["candidate-1", "released-restore"]
            or stages[-1]["artifact_sha256"] != release or any(s["status"] != "passed" for s in stages)
            or remote["final_evidence_verified"] is not True or remote["final_firmware_role"] != "released"
            or remote["bench_exit"]["result"]["restored"] is not True
            or not final_state or remote["firmware_state_after"]["sha256"] != final_state
            or remote["bench_exit"]["result"]["released_state_sha256"] != final_state):
        raise ValueError("Unverified pressure release restoration")


def app_recording_evidence(remote, action, image, release, final_state):
    """Postflight only. Decoding a known recorder never admits its image to a pilot."""
    stage = remote["stages"][0]
    if action not in APP_PRESSURE or stage["artifact_sha256"] != image:
        raise ValueError("Wrong app action or recorder image")
    build = None
    if image == SHUTDOWN_REVIEW_BUILD[0]:
        version = 4
        build = (image, stage.get("live_build_stamp"))
        if build != SHUTDOWN_REVIEW_BUILD:
            raise ValueError("Unexpected live v4 recorder build")
    else:
        app_pressure_preview(action, image)
        version = stage_recorder_version(stage)
    startup = {}
    if version >= 2:
        verify_peak_restoration(remote, release, final_state)
        prior = remote[action.replace("-", "_")]["prior_run_id"]
        startup["passive_startup"] = verify_candidate_startup(stage, prior)
    return version, build, startup


def app_pressure_preview(action, image):
    if action not in APP_PRESSURE or (image != M45_RECORDER_IMAGE and peak_recorder(image) is None):
        raise ValueError("App pressure checks require the reviewed recorder image")
    work = (["enable before targets, independent 1.0/0.5 psi, stop, preset 0.75 psi print, restart",
             "dry refuel home, vented positioning at 20000, -1 psi, ambient, reset and restore 0.5 psi"]
            if action == "attended-startup" else
            ["preset 1.0/0.5 psi, enable, 1300/3000 us", "one 200-pair open-air command at 20 Hz, 30 s host deadline"])
    return ["candidate SAFE", "app connect and regulator home", *work,
            "stop, shutdown and vent", "same-image SAFE witness", "release SAFE"]


C02_CONFIRMATION = "I authorize a read-only watchdog option check and one attended open-air C02 at 20 Hz on LC-001"
APP_CASES = {"c03": "attended-startup", "c04": "attended-sustained", "d12": "attended-dry-regulators",
             "d03": "attended-dry-vacuum"}
APP_SCOPES = (*APP_CASES, "d04")
APP_PLAN_SHA256 = {
    "d03": "2d79184f6f98b1e245876ee771e5f63a43e0fa94f45f002a6b6bd28b72e93dac",
    "d12": "78558cfbc1802a8d2683395e35ac4bf1b6830ff31c0c0fac79e1440662903cab",
    "c03": "580a74f615e576beb1396fa7fde3c2207e64c97304b27213f2c017cda698f9d2",
    "c04": "d08b6c7ce082e6998cc5243d12750fa3ecedca08178c2b92aecc15ed4ed91ee6",
}
APP_OBSERVER_S = 1150
D12_WORKER_S = 450  # 375 s of stages plus connection, shutdown and process overhead.
D12_OBSERVER_S = 1260
APP_CONFIRMATIONS = {
    "d04": "I confirm the D04 Water setup is ready and I am at the Pi screen. I authorize a read-only watchdog option check and one attended D04 Water pickup, 40-pair print with Pause and Resume, and return to slot 1 on LC-001",
    "d03": "I authorize a read-only watchdog option check and one attended D03 dry refuel vacuum hold at -1 psi for 60 seconds on LC-001",
    "d12": "I authorize a read-only watchdog option check and one attended dry D01 and D02 session with setpoints up to 4.5 psi on LC-001",
    "c03": "I authorize a read-only watchdog option check and one attended C03 startup and dry refuel vacuum to -1 psi on LC-001",
    "c04": "I authorize a read-only watchdog option check and one attended 200-pair open-air C04 at 20 Hz on LC-001",
}
ATTENDED_FIXTURES = {
    **{"attended-" + k: ("attended_" + k + "_id", v) for k, v in APP_CONFIRMATIONS.items()},
    "attended-c02": ("attended_c02_id", C02_CONFIRMATION),
    **{name: (name.replace("-", "_") + "_id", phrase) for name, phrase in APP_PRESSURE.items()},
    "attended-regulators": ("attended_regulators_id", ATTENDED_REGULATORS),
    "attended-print": ("attended_print_id", ATTENDED_PRINT),
    "attended-pickup": ("attended_pickup_id", ATTENDED_PICKUP),
    "attended-calibration": ("attended_calibration_id", ATTENDED_CALIBRATION),
    "attended-array": ("attended_array_id", ATTENDED_ARRAY),
    "attended-2002": ("attended_2002_id", ATTENDED_2002),
    "attended-2019": ("attended_2019_id", ATTENDED_2019),
    "attended-2104": ("attended_2104_id", ATTENDED_2104),
}


def staged_description(channel):
    psi, width, starts = STAGED_SETTINGS[channel]
    return (f"stage {channel} vented at 70000, {psi} psi, {width} us at 20 Hz, "
            f"first limit then 3 pulses after recovery, {starts} starts or 80 s maximum")


def pressure_confirmation(count, reduced_home=False, staged_home=None):
    if type(count) is not int or not 1 <= count <= 10:
        raise ValueError("Choose 1 to 10 open-air trains")
    if type(reduced_home) is not bool or (reduced_home and count > 2):
        raise ValueError("Reduced home permits refuel once or refuel then print")
    if staged_home is not None:
        if reduced_home or count != 1 or staged_home not in ("print", "refuel"):
            raise ValueError("Staged home permits exactly one selected regulator")
        psi, width, starts = STAGED_SETTINGS[staged_home]
        return (f"I authorize one attended {staged_home} limit trial staged at 70000 on LC-001 "
                f"at {psi} psi and {width} us with at most {starts} starts in 80 seconds")
    if reduced_home:
        if count == 1:
            return "I authorize one attended reduced-threshold refuel home during 2104 on LC-001"
        return "I authorize two attended reduced-threshold 2104 trains, refuel then print, on LC-001"
    if count == 1:
        return ATTENDED_2104
    return f"I authorize {count} attended open-air 2104 trains on one image on LC-001"


def production_action(request):
    action = request.get("action")
    if action in WATER96_ACTIONS:
        return action
    if action == "safe-pilot":
        if request.get("app_mcu_id"):
            return "app-mcu"
        if request.get("production_service_id"):
            return "production-service"
    return None


def check_production_binding(request, image, release_commit, release_image):
    if image != M56_IMAGE or request["action"] == "restore-released":
        return
    if (not production_action(request) or request.get("released_tag") != "v1.3.1"
            or release_commit != INHIBITED_TAG_COMMIT or release_image != INHIBITED_RELEASE):
        raise ValueError("M56 requires a dedicated Production session and pinned v1.3.1 restoration")


def check_print_binding(request, image, release_commit, release_image, *, replay_array=False):
    """Apply the same Water96 binding before SSH and before the Pi accepts a session."""
    recovery = request.get("action") == "restore-released" or (
        replay_array and request.get("action") == "attended-array")
    if (request.get("workflow_config") != PRINT_BINDING or request.get("development_repo") != PRINT_CHECKOUT
            or request.get("shared_python") != PRINT_PYTHON
            or not (image == PRINT_IMAGE or (recovery and image == LEGACY_PRINT_IMAGE))):
        raise ValueError("Water96 requires the pinned Production image, app checkout and print fixture binding")
    if (request.get("released_tag") != "v1.3.1" or release_commit != INHIBITED_TAG_COMMIT
            or release_image != INHIBITED_RELEASE):
        raise ValueError("Water96 requires the verified v1.3.1 restoration commit and image")


_PICKUP_REQUEST = ["homed", "prepared", "pickup_requested"]
_HELD_STEPS = [*_PICKUP_REQUEST, "held"]
_CALIBRATED_STEPS = [*_HELD_STEPS, "calibrated"]
_RETURN_AND_PARK = ["returned", "parked", "complete"]
PICKUP_STEPS = [*_HELD_STEPS, "returned", "complete"]
CALIBRATION_STEPS = [*_CALIBRATED_STEPS, *_RETURN_AND_PARK]
ARRAY_STEPS = [*_CALIBRATED_STEPS, "printed", *_RETURN_AND_PARK]
IMAGER_TIMEOUT = "Water96 pickup stopped: unacknowledged imager trigger"
NO_MEASUREMENT = "Water96 pickup stopped: no eligible fresh measurement"
PREFLIGHT_REJECTED = "Water96 pickup stopped: array preflight rejected"
START_REFUSED = "Water96 pickup stopped: Start Array refused before dispatch"
INTERRUPTED_PHASES = {"failed": "available", "cleanup_verified": "unload", "return_requested": "unload",
                      "returned": "park", "parked": "done"}
INTERRUPTED_STEPS = [*_HELD_STEPS, *INTERRUPTED_PHASES]
PREFLIGHT_STEPS = [*_CALIBRATED_STEPS, *INTERRUPTED_PHASES]
PICKUP_HOME = {"HELLO", "ENABLE_MOTORS", "HOME_Z", "HOME_XY", "HOME_PR_BOTH"}
PICKUP_RACK = {"OPEN_GRIPPER", "CLOSE_GRIPPER", "ABSOLUTE_X", "ABSOLUTE_Y", "ABSOLUTE_Z", "ABSOLUTE_XY"}
_REGULATOR_PAIRS = (
    ("REGULATE_PRESSURE_P", "DEREGULATE_PRESSURE_P"),
    ("REGULATE_PRESSURE_R", "DEREGULATE_PRESSURE_R"),
)
_PRINT_PAIRS = (("ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE"), *_REGULATOR_PAIRS)
CALIBRATION_PAIRS = (("START_READ_CAMERA", "STOP_READ_CAMERA"), *_PRINT_PAIRS)
CALIBRATION_COMMANDS = {
    "SET_WIDTH_F", "SET_DELAY_F", "SET_IMAGE_DROPLETS",
    "SET_WIDTH_P", "SET_WIDTH_R", "ABSOLUTE_PRESSURE_P", "ABSOLUTE_PRESSURE_R",
    "CLOSE_GRIPPER", "WAIT", "RELATIVE_X", "RELATIVE_Y", "RELATIVE_Z",
}.union(*CALIBRATION_PAIRS)
ARRAY_ONCE = {"PAUSE", "RESUME", "CLOSE_GRIPPER"}.union(*_PRINT_PAIRS)
ARRAY_COMMANDS = ARRAY_ONCE | {"DISPENSE", "WAIT"} | (PICKUP_RACK - {"OPEN_GRIPPER"})
ARRAY_EVIDENCE = ("credits", "pauses", "resumes", "paused_credits", "total_droplets", "trace_sha256")


def _check_imager_measurement(row, capture):
    if (capture.get("finished") is not True or not 0 < capture["droplets"] <= capture["triggers"]
            or row.get("simulated") is not False
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("stock_id", "calibration_id"))
            or not all(isinstance(row.get(k), str) and re.fullmatch(r"[0-9a-f]{64}", row[k])
                       for k in ("image_sha256", "plan_sha256"))
            or not all(type(row.get(k)) in (float, int) and math.isfinite(row[k]) and row[k] > 0
                       for k in ("measured_nl", "effective_nl"))
            or type(row.get("drops_per_well")) is not int or row["drops_per_well"] <= 0):
        raise ValueError("Missing physical imager calibration evidence")


def _interrupted_pickup(prefix, failed):
    """Match the preceding stages and exact failure to the expected receipt and shutdown."""
    reason, code = failed.get("reason"), failed.get("reason_code")
    if prefix == _HELD_STEPS:
        if (reason == IMAGER_TIMEOUT and "reason_code" not in failed) or (
                reason == NO_MEASUREMENT and code == "invalid_measurement"):
            return reason, INTERRUPTED_STEPS, CALIBRATION_PAIRS
    if prefix == _CALIBRATED_STEPS and (
            (reason == PREFLIGHT_REJECTED and code in ("pressure_mismatch", "pulse_width_mismatch"))
            or (reason == START_REFUSED and code == "start_refused")):
        # The imager and print profile were already stopped before preflight.
        return reason, PREFLIGHT_STEPS, _REGULATOR_PAIRS
    raise ValueError("Unrecognized Water96 recovery boundary")


def _check_sweep_rejection(proof):
    if (not isinstance(proof, dict) or set(proof) != {"run_id", "invalid"}
            or not isinstance(proof["run_id"], str) or not proof["run_id"].strip()
            or not isinstance(proof["invalid"], list) or not proof["invalid"]):
        raise ValueError("Missing rejected Water96 sweep")
    previous = 0
    for row in proof["invalid"]:
        if (not isinstance(row, dict) or set(row) != {"pressure_psi", "invalid_reason"}
                or type(row["pressure_psi"]) not in (int, float) or not math.isfinite(row["pressure_psi"])
                or row["pressure_psi"] <= previous
                or not isinstance(row["invalid_reason"], str) or not row["invalid_reason"].strip()):
            raise ValueError("Invalid or repeated Water96 rejection evidence")
        previous = row["pressure_psi"]


def _check_recovery_guard(guard, stage, *, preflight, legacy, terminal_failure, attempted):
    # Timeout receipts predate the attempt flags. Conflicting flags still veto return.
    default = False if legacy else None
    if guard.get("apply_attempted", default) is not preflight or guard.get("start_attempted", default) is not attempted:
        raise ValueError("Uncertain calibration application or print start")
    # The original M48 app recorded only the timeout. It cannot advance.
    if legacy and terminal_failure and "recovery" not in guard:
        return
    if guard.get("recovery") != INTERRUPTED_PHASES[stage]:
        raise ValueError("Missing interrupted pickup authorization")
    if guard.get("camera_stopped") is not (preflight or stage != "failed"):
        raise ValueError("Unverified host camera state at interruption")


def check_pickup(steps, *, complete=True, calibration=False, printing=False):
    """Validate the same ordered observations at the operator window and both supervisors."""
    if not isinstance(steps, list) or not steps or not all(isinstance(row, dict) for row in steps):
        raise ValueError("Missing pickup evidence")
    stages = [row.get("stage") for row in steps]
    if printing and not calibration:
        raise ValueError("Water96 array requires imager calibration")
    expected = ARRAY_STEPS if printing else CALIBRATION_STEPS if calibration else PICKUP_STEPS
    # A recovery prefix can clear the rack at park. It can never complete a print.
    interruption = None
    shutdown = ()
    if printing and not complete and "failed" in stages:
        index = stages.index("failed")
        interruption, expected, shutdown = _interrupted_pickup(stages[:index], steps[index])
    preflight = interruption in (PREFLIGHT_REJECTED, START_REFUSED)
    refused_start = interruption == START_REFUSED
    refusal = None
    if not complete and stages == [*_PICKUP_REQUEST, "refused"]:
        if not steps[-1].get("reason"):
            raise ValueError("Missing pickup refusal reason")
    elif stages != (expected if complete else expected[:len(stages)]):
        raise ValueError("Missing or reordered pickup decision")
    assignment = None
    rejection = None
    previous = {}
    capture = None
    for row in steps:
        stage = row["stage"]
        if stage not in ("homed", "failed", "complete", "refused"):
            identity = (row.get("plan_id"), row.get("head_id"), row.get("slot"), row.get("volume_ul"))
            plan, head, slot, volume = identity
            if (not all(isinstance(v, str) and v.strip() for v in (plan, head))
                    or type(slot) is not int or slot != 1 or type(volume) not in (float, int)
                    or not math.isfinite(volume) or volume <= 0 or (calibration and volume != 200)
                    or (assignment and assignment != identity)):
                raise ValueError("Pickup assignment or volume changed")
            assignment = identity
        guard = row.get("guard")
        recovering = interruption and stage in INTERRUPTED_PHASES
        if (not isinstance(guard, dict) or guard.get("failure", True) != (interruption if recovering else None)
                or ("calibration" in guard) != calibration):
            raise ValueError("Missing or failed pickup command guard")
        if recovering:
            _check_recovery_guard(guard, stage, preflight=preflight, legacy=interruption == IMAGER_TIMEOUT,
                                  attempted=refused_start,
                                  terminal_failure=stage == stages[-1] == "failed")
        if recovering and refused_start:
            proof = guard.get("start_refusal")
            if (not isinstance(proof, dict) or set(proof) != {"blocker", "command_number"}
                    or not isinstance(proof["blocker"], str) or not proof["blocker"].strip()
                    or type(proof["command_number"]) is not int or proof["command_number"] <= 0
                    or (refusal is not None and proof != refusal)):
                raise ValueError("Missing or changed Start refusal")
            refusal = proof
        elif "start_refusal" in guard:
            raise ValueError("Unexpected Start refusal")
        if recovering and interruption == NO_MEASUREMENT:
            proof = guard.get("sweep_rejection")
            _check_sweep_rejection(proof)
            if stage == "failed":
                rejection = proof
            elif proof != rejection:
                raise ValueError("Rejected Water96 sweep changed during return")
        elif "sweep_rejection" in guard:
            raise ValueError("Unexpected rejected Water96 sweep")
        writes = guard.get("writes")
        settled = (["load", "unload"] if stage in ("returned", "parked", "complete")
                   else ["load"] if recovering or stage in ("held", "calibrated", "printed") else [])
        required = PICKUP_HOME | ({"OPEN_GRIPPER", "CLOSE_GRIPPER"} if settled else set())
        allowed = PICKUP_HOME | (PICKUP_RACK if settled else set())
        if calibration:
            counts = guard["calibration"]
            if (not isinstance(counts, dict) or type(counts.get("finished")) is not bool
                    or not all(type(counts.get(k)) is int for k in ("triggers", "droplets"))):
                raise ValueError("Invalid calibration counters")
            if stage == "calibrated":
                _check_imager_measurement(row, counts)
                capture = counts
            if stage == "failed" and not preflight:
                if (counts["finished"] or counts["triggers"] <= 0
                        or (rejection and len(rejection["invalid"]) > counts["droplets"])
                        or not 0 <= counts["droplets"] <= counts["triggers"]):
                    raise ValueError("Invalid pre-application sweep counters")
                capture = counts
            if counts != (capture or dict(triggers=0, droplets=0, finished=False)):
                raise ValueError("Calibration capture occurred outside the confirmed grip")
            if capture:
                allowed.update(CALIBRATION_COMMANDS)
                required.add("SET_IMAGE_DROPLETS")
                required.update(start for start, _ in CALIBRATION_PAIRS)
                if stage != "failed":
                    required.update(stop for _, stop in CALIBRATION_PAIRS)
            if printing and not interruption and stage in ("printed", "returned", "parked", "complete"):
                allowed.update(ARRAY_COMMANDS)
        if stage == "complete":
            required.add("GOODBYE")
            allowed.add("GOODBYE")
        if (guard.get("settled") != settled or not isinstance(writes, dict) or not required <= writes.keys() <= allowed
                or not all(type(n) is int and n > 0 for n in writes.values())
                or any(writes.get(k, 0) < n for k, n in previous.items())):
            raise ValueError("Unverified pickup commands or withdrawal")
        if calibration and previous:
            changed = {k for k, count in writes.items() if count != previous.get(k)}
            if changed & PICKUP_HOME:
                raise ValueError("Unexpected reconnect, enable or repeated Home")
            if stage == "failed":
                if preflight and changed != {start for start, _ in shutdown}:
                    raise ValueError("Unexpected command before Water96 print preflight")
                if "OPEN_GRIPPER" in changed or any(writes[start] != writes.get(stop, 0) + 1 for start, stop in shutdown):
                    raise ValueError("Unexpected device state at Water96 interruption")
            if stage == "cleanup_verified" and (changed != {stop for _, stop in shutdown}
                    or any(writes[start] != writes[stop] for start, stop in CALIBRATION_PAIRS)):
                raise ValueError("Unverified camera, profile or regulator cleanup")
            if stage == "return_requested" and changed:
                raise ValueError("Unexpected command before confirmed return")
            if stage == "calibrated":
                if "OPEN_GRIPPER" in changed:
                    raise ValueError("Gripper opened before the return")
                if any(writes[start] != writes[stop] for start, stop in CALIBRATION_PAIRS):
                    raise ValueError("Unclosed camera, regulator or print profile")
            if printing and stage in ("printed", "returned"):
                if not changed.intersection({"ABSOLUTE_X", "ABSOLUTE_Y", "ABSOLUTE_XY"}):
                    raise ValueError(f"Missing horizontal travel commands at {stage}")
                if stage == "returned" and not {"OPEN_GRIPPER", "CLOSE_GRIPPER"} <= changed:
                    raise ValueError("Missing gripper commands during Water96 return")
            if stage == "printed":
                measured = steps[stages.index("calibrated")]
                totals = dict(credits=96, pauses=1, resumes=1, total_droplets=96 * measured["drops_per_well"])
                if (not changed <= ARRAY_COMMANDS or writes.get("DISPENSE") != 96
                        or any(writes.get(k, 0) != previous.get(k, 0) + 1 for k in ARRAY_ONCE)
                        or any(type(row.get(k)) is not int or row[k] != n for k, n in totals.items())
                        or type(row.get("paused_credits")) is not int or not 48 <= row["paused_credits"] < 96
                        or not isinstance(row.get("trace_sha256"), str) or not re.fullmatch("[0-9a-f]{64}", row["trace_sha256"])):
                    raise ValueError("Unverified Water96 array commands, credits or Pause and Resume")
            if stage == "returned" and not changed <= PICKUP_RACK:
                raise ValueError("Unexpected calibration command during return")
            if stage == "parked":
                if not changed or not changed <= PICKUP_RACK - {"OPEN_GRIPPER", "CLOSE_GRIPPER"}:
                    raise ValueError("Expected only park movement after return")
                for key in ("target_xyz", "reported_xyz"):
                    position = row.get(key)
                    if (not isinstance(position, dict) or set(position) != set("XYZ")
                            or any(type(v) is not int for v in position.values())
                            or position != row["target_xyz"]):
                        raise ValueError("Unverified Home Position endpoint")
            if stage == "complete" and changed != {"GOODBYE"}:
                raise ValueError("Expected shutdown after park")
        previous = writes


def check_stranded_array(report, *, archived_start=False):
    """Check a closed session before release admission. This supplies no clearance."""
    trial = report["operator_array"]
    steps = trial["steps"]
    prefix = _CALIBRATED_STEPS if archived_start else _HELD_STEPS
    if [row["stage"] for row in steps] != [*prefix, "failed"]:
        raise ValueError("Missing failed pre-print Water96 session")
    if archived_start:
        # Never admit this post-click failure to the live cleanup state machine.
        check_pickup(steps[:-1], complete=False, calibration=True, printing=True)
        failed = steps[-1]
        observed = failed["observed"]
        loaded = observed["loaded_array"]
        reason = ("Unexpected dialog Print Array Unavailable. Complete fault recovery and homing, "
                  "then wait for an idle machine and a confirmed empty queue.")
        if (failed["reason"] != reason or failed["guard"]["failure"] != "Water96 pickup stopped: " + reason
                or any(k.startswith("DISPENSE") or k in ("PAUSE", "RESUME")
                       for row in steps for k in row["guard"]["writes"])
                or observed["array_state"] != "idle" or observed["command_depth"] != 0
                or observed["watermark_uncertain"] is not False or loaded["state"] != "not_started"
                or loaded["completed_well_count"] != 0 or loaded["target_well_count"] != 96
                or loaded["remaining_droplets"] != 960 or loaded["target_droplets"] != 960):
            raise ValueError("Unverified Water96 Start refusal")
    else:
        check_pickup(steps, complete=False, calibration=True, printing=True)
        if steps[-1].get("reason") != IMAGER_TIMEOUT:
            raise ValueError("Missing failed pre-print Water96 session")
    stages = report["stages"]
    recovery_images = (LEGACY_PRINT_IMAGE,) if archived_start else (LEGACY_PRINT_IMAGE, PRINT_IMAGE)
    if (report["action"] != "attended-array" or report["status"] != "failed"
            or trial["status"] != "failed" or "water96" in trial or "experiment" in trial
            or len(stages) != 1 or stages[0]["role"] != "candidate-1" or stages[0]["status"] != "passed"
            or stages[0].get("cleanup_unverified") or stages[0]["artifact_sha256"] not in recovery_images
            or stages[0]["safe_validation"]["profile"] != "SAFE" or stages[0]["safe_validation"]["status"] != "passed"
            or stages[0]["rom_identity"]["policy"] != LC001_WIRED_POLICY
            or stages[0]["rom_identity"]["predecessor_sha256"] != INHIBITED_RELEASE
            or report["final_firmware_role"] != "development" or report["firmware_state_after"]["role"] != "development"
            or report["firmware_state_transitions"][-1:] != [report["firmware_state_after"]]):
        raise ValueError("Missing failed pre-print Water96 session or candidate evidence")


def check_array_receipt(result):
    """Compare the admitted pass with the replay and experiment reopened after exit."""
    steps = result.get("steps")
    check_pickup(steps, calibration=True, printing=True)
    stages = {row["stage"]: row for row in steps}
    measured, printed = stages["calibrated"], stages["printed"]
    replay, experiment = result.get("water96"), result.get("experiment")
    if (result.get("status") != "passed" or not isinstance(replay, dict) or not isinstance(experiment, dict)
            or replay.get("status") != "passed" or replay.get("check") != "water96-array-v1"
            or not isinstance(experiment.get("experiment"), str) or not experiment["experiment"]
            or replay.get("experiment") != experiment["experiment"]
            or replay.get("head") != measured["head_id"] or replay.get("measured_nL") != measured["measured_nl"]
            or any(row.get("plan_id") != measured["plan_id"] or row.get("planned_wells") != 96
                   or row.get("calibration_records") != [measured["calibration_id"]]
                   or not isinstance(row.get("sha256"), dict) for row in (experiment, replay))):
        raise ValueError("Water96 replay differs from the calibrated experiment")
    for name in ("experiment_design.json", "execution_plan.json", "execution_calibrations.json", "progress.json"):
        digest = experiment["sha256"].get(name)
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) or replay["sha256"].get(name) != digest:
            raise ValueError("Water96 replay differs from the completed files")
    targets = {f"{r}{c}": measured["drops_per_well"] for r in "ABCDEFGHIJKLMNOP" for c in range(1, 7)}
    if (replay.get("droplets") != targets or any(type(n) is not int for n in replay["droplets"].values())
            or any(type(replay.get(k)) is not type(printed[k]) or replay[k] != printed[k] for k in ARRAY_EVIDENCE)):
        raise ValueError("Water96 replay differs from the admitted print")


def fixture_grant(action, request, *, preview=False):
    count = request.get("pressure_trains", 1)
    reduced = request.get("reduced_home", False)
    staged = request.get("staged_home")
    pressure_phrase = pressure_confirmation(count, reduced, staged)
    if (reduced or staged or count != 1) and action != "attended-2104":
        raise ValueError("Pressure train repetitions require their own attended 2104 grant")
    selected = [(key, phrase) for key, phrase in ATTENDED_FIXTURES.values() if request.get(key) is not None]
    if not selected and action not in ATTENDED_FIXTURES:
        return None
    if selected != [ATTENDED_FIXTURES.get(action)]:
        raise ValueError("Conflicting attended fixture or missing session ID")
    key, phrase = selected[0]
    if action == "attended-2104":
        phrase = pressure_phrase
    session = request[key]
    if (not isinstance(session, str) or str(UUID(session)) != session or request.get("bench_mode") is not True
            or (not preview and request.get("attended_confirmation") != phrase)):
        raise ValueError("Invalid attended fixture session grant")
    return session


# This recorder is exclusive to the inhibited pair. Never add it to the
# historical recorder list, which also grants eligibility for powered tests.
INHIBITED_SOURCE = "ec1986d7663bb84d19b5b7ed45a400d37acbac09"
INHIBITED_IMAGE = "27a1ea7689bae197589112429aa39faaa718d27e3d7d5a0f4ec118ea49e13e25"
INHIBITED_STAMP = "Dec 20 2026 19:05:21"
# Retiring a candidate must never make it eligible for a general pilot.
RETIRED_INHIBITED_IMAGE = "fe1853709d5446168c7cc971f924eb096fccabffb8320e418ab81f6a2f3bf450"
# HIL-8E.1 review artifact. Deny standalone use even if someone stages the bytes.
POWERED_REVIEW_IMAGE = "98add47a9cb75a89155df721acc362e3ee2f2c4a71beb5ed35c8f34c196103a0"
# Both supervisors import the same C01 through C04, D12 and D03 build identity. A digest
# reservation denies use even when a generic pilot only asks for a stamp.
EXIT_REVIEW_SOURCE = "3b7358cb12d4db85c6889f532e533aa055850aa9"
EXIT_REVIEW_BUILD = ("fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                     "Dec 21 2026 18:37:59")
# V4 replay is bound to the final build. The preview remains offline.
SHUTDOWN_REVIEW_BUILD = ("ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397",
                         "Dec 21 2026 12:40:07")
SHUTDOWN_PREVIEW_IMAGE = "1ddb5a41f74d17826323c16c9f943800f44ba71ce883bac408997caa984145e6"
# A separately approved policy-only commit can name its exact staged parent.
INHIBITED_PARENT = None

# The C01 pin can enable one motor-inhibited suite only. C02 requires a
# separate review of that session and its own exclusive bench pin.
C01_SOURCE = EXIT_REVIEW_SOURCE
C01_IMAGE, C01_STAMP = EXIT_REVIEW_BUILD
C01_RECORDER = 5
# The offline pair model and archived reviews retain their original v4 evidence.
V4_SOURCE = "8f375cf7e407f2e8422144cf2a7c4d9d9b00b081"
V4_IMAGE, V4_STAMP = SHUTDOWN_REVIEW_BUILD
V4_RECORDER = 4
C01_PARENT = None
C02_PARENT = None
C03_PARENT = None
C04_PARENT = None
D12_PARENT = None
D03_PARENT = None
# HIL-9J owner-reviewed timing flags. This record never replaces the original
# v4 rejected-sample review used by the historical app chain below.
C03_PRIOR = dict(session="7d5d5c0f-fc74-4fdf-9486-388fbac4a80d",
                 commit="f696237661d59016348c6a43c089ad9d9aef647a",
                 image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                 grant="d4cfc05d8edc16e7dace3f19e0f70180d5b435744cf9b0e370e4e91a74603ecf",
                 report="4fba5d0ab21289c6f7d0991402b70c67bbb2f7e700d8ab252bfece20a5acb32c",
                 service="ef80cc1363efc5d63974dad26e34a3e27c9523e32c8ae2fe4842476f91636034",
                 receipt="b0d9b19a753817ee5896853fb48261357486dd8ce89cd4b569544a9482c3aebe",
                 state="b81944b880ad2c0fb6c1a8ef7c6c4cacc674429e47ae47e31bf4cd5b00881af5",
                 replay="2b399c39c8e558217ab18f44d7f8265652ac51f14a4b93d181b63ea50683c5a8")
C03_PRIOR_FLAGS = ("Generation 3 phase peak 77925 us exceeds 75000 us",
                   "Generation 3 pulseR peak 111291 us exceeds 110000 us")

# Owner decision in docs/hil_8e7g_c02.md. This is a specific failed journal
# with a verified restoration, never a generic "failed but restored" rule.
C02_REVIEW = dict(session="f9e0b777-533b-4983-a8b1-a42f603a8378",
                  commit="0dcbebd562efb19cc78ca26c8f056a8b5c92b8d4",
                  image="ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397",
                  grant="d17f21ac6cdc7fe138e831ea56047d8affbac42f206c3e2ca2c7c6d2eaed4a7d",
                  report="d0f23ebbbda023e5f67f49c2eec8b4fb8f6b9367405d6d11617bb1b87a9767fe",
                  state="e3ff90342fa7b322b9b8844a36452c27e9a7fd8c1350e3366b76edf7867d09f2",
                  replay="fbddb65d622e4405a318f6c2951195c3017c00a6c8bab26508c85ad9ad34f8db")
# HIL-9L functional evidence accepted for this failed v5 journal only.
# The v4 C03_REVIEW and C04_REVIEW below are historical only.
C04_PRIOR = dict(session="ec2e30a4-6aeb-4796-bf2d-0ed3a2ed5a2f",
                 commit="ad18449af9571c9a83e283478cfdb7e47d9f56d9",
                 image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                 grant="c781a9e1bae048b5eeb272a1882c1557ccc1cdc72c7dd85e13e214454b6bd07a",
                 report="145b924e90ba6c21808b7a651ae93aba816a031ddd9910943908ec8f06cba08d",
                 service="27889cad9188cf1a71e0ad06ef6f86c722f56ab489a1615ad5086a09d46af8e1",
                 app="f969e269599714e969d6bb9b0c3e48001f5fff1df31f000f47075fcbe6f1f507",
                 state="b813fe575bba15f8017cd0fcdb1170e2564988e7ff27707f44225b8b60061b91",
                 replay="ad1b0809db6e3147c3fcbbd69c528f5bb64db4520b6c5a099c3e9d29513716f5")

# C03 passed on this exact v4 image. See the C03 review in docs/pi_development_workflow_plan.md.
C03_REVIEW = dict(session="f9d6187b-47bf-4ce4-8649-67cf1365c1f0",
                  commit="809675beceaa2df88ee0080c34e8d23c84f9fbaa",
                  image="ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397",
                  grant="780f57da815eb99be7c9c9b412d2ea9ea22070a86ae9bc714dc4ee8d7bf5bbb9",
                  report="0f1a0694f38692f15e25bf718019b41f19171a88e410acd71c900d7b8b72581c",
                  state="020001a495f635be333028fceaaa13174d37e32560a5280b2f6ca9563126945b",
                  replay="291ea29f9b5187fa70e0878577f11cec33203c0575662ecdb29d8ad3508d1352")
# C04 functional evidence accepted by owner, with one timing review retained.
C04_REVIEW = dict(session="c9205329-fb01-495c-98f8-9c4363cb8515",
                  commit="eff75a549f166afdd56c272aa9e23fb8a5471438",
                  image="ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397",
                  grant="b920e9f8149df756c58fd378b1a6d8dce409f3d61429707288e3bf8a6fa3e4d6",
                  report="ecb763b1f85019563efc64884fe59bd3cd590d867dc707f2a6852016733e507d",
                  state="be57c495c2e5e9d8e1cdb50269996a466e2593ca4255e3ffce7f3a5d7354c58f",
                  receipt="ae5fd583ed85ed56d05cfa336641ae4143a6d14d5eb8e3b290a4ee2dcbade022",
                  replay="4205a9110d25db1b48e0e3c39124be1bc301f9c35b787e8dc60c4d2858e96a8c")
# HIL-9N. Only this closed v5 C04 with its timing review and original receipt.
D12_PRIOR = dict(session="29aba26c-a0ea-4213-b6f4-8eba7a4f30e6",
                 commit="7dfdb11291897fa1f2971f2fbf0ea6ed081af04d",
                 image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                 grant="0c48fc0fcc6c366d92eb3927a45f70fa5466b270a7b83a49fb1c05ff403f1203",
                 report="fb821c39ceac0ab2679b67d254544d030683258013fa503193a1a0bab87be6b2",
                 receipt="18fcb932be5bf212021a4a66508633c2476d7d63ef6bfe3974575eb5e297593c",
                 state="feb7e3a20291fc09ea845cf18080f48a51b947af7170dc420ee8923391a2e1e4",
                 replay="eec4089905940077c87401d82d613d908c23ba66f0522a23a2baa981843bf992",
                 service="cb40c0ee3dfc93cdece939c717a7092d044e8da44d40985a25b8e1ef9c9ceb6b")
# HIL-9P closed D12. Owner accepted function with the host arrival flag preserved.
D03_PRIOR = dict(session="3f1541cb-99fa-4c5a-9fb6-412ada997ce3",
                 commit="783aa112689d6d57b581f4ab05b331f206a57281",
                 image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                 grant="6cc5e9631c3626d01b96ba88bbabd17290d0e88b29bddf7b82efbd50a28ac740",
                 report="f8517dece2feab63ea0f3924f8f56fde7ce14c231cc24f3266ee028ce0c24619",
                 receipt="013a088269ab8e6edc16ab4cdfdcc4a5e40be7b4caad546f753b2c666bd78e00",
                 state="8f6cebe60c89d7eea0d05e881d9cdefcdeafbb99b2280e263b761b9a45f10ae9",
                 replay="f8833044dd71e3f2dba7338b9bb8c22ba80c23e24045225ed5c5f9e6e97ea255",
                 service="7c1f5a32bb9d57e5d2e5254c61dfda34aeecd6ff27a631229449432e06451ccc")
# Never release the previous C01/C02 build to standalone pilots.
RETIRED_C01_IMAGE = "3a57e9dea37aa0069d9163b4e644e7a6093f3bf7f0792c657468c3d57f29ef4e"
# Bind powered review independently of future changes to the passive build.
# HIL-9H closed C01 and restored v1.3.1 revision 772. See docs/hil_9i_c02.md.
C02_PRIOR_BUILD = ("fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
                   "Dec 21 2026 18:37:59")
C02_PRIOR = dict(session="9c2beff2-4d58-450c-8a7e-6490db9ce8fd",
                 commit="e1ea3f022604720b77ed89e2a16164f1814f3ec9",
                 grant="11eeb8fda368e56cc0d2a4c27a5ca47ad1fcefeaa9fce135fbbd6d098e91aaa1",
                 service="3069b1d9bbb4385fb7a9b1c87490bbea90ffb3bf8b8186acadb3dba21dfcf99f",
                 state="10b72269278c00511a317e86a2b699ab7a4ed5ad8aebe00f6e629f8054bef354",
                 report="f85f8177754cad78a41b855a006ce00bd1967974f752dccbb43dad95cdc0964e")
C02_SUITE = "c02-open-air"
C01_CONFIRMATION = ("I authorize a read-only watchdog option check and one passive C01 Production suite "
                    "with motor power inhibited on LC-001")
INHIBITED_CONFIRMATION = ("I authorize a read-only watchdog option check, two passive Production "
                          "suites and one application reset with motor power inhibited on LC-001")
INHIBITED_TAG_COMMIT = "7349a5492f096c2537ecc07a632016c1b625fbb9"
INHIBITED_RELEASE_STAMP = "Oct 16 2026 13:41:34"
INHIBITED_RELEASE = "ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45"


def monitored_images():
    """Images with an existing lock, observer and watchdog workflow. Grants are separate."""
    return INHIBITED_IMAGE, C01_IMAGE, V4_IMAGE


def reserved_pair_image(digest):
    """Keep the current and retired pair images out of all standalone grants."""
    return digest in (EXIT_REVIEW_BUILD[0], INHIBITED_IMAGE, RETIRED_INHIBITED_IMAGE, POWERED_REVIEW_IMAGE, C01_IMAGE,
                      RETIRED_C01_IMAGE, C02_PRIOR_BUILD[0], SHUTDOWN_REVIEW_BUILD[0], SHUTDOWN_PREVIEW_IMAGE)


def c02_image_ready():
    """A future C01 build needs its own powered review."""
    return c01_image_ready() and EXIT_REVIEW_BUILD == C02_PRIOR_BUILD


def c03_image_ready():
    return (c02_image_ready() and isinstance(C03_PRIOR, dict)
            and C03_PRIOR.get("image") == C01_IMAGE)


def c04_image_ready():
    return (c03_image_ready() and isinstance(C04_PRIOR, dict)
            and C04_PRIOR.get("image") == C01_IMAGE)


def d12_image_ready():
    return (c04_image_ready() and isinstance(D12_PRIOR, dict)
            and D12_PRIOR.get("image") == C01_IMAGE)


def d03_image_ready():
    return (d12_image_ready() and isinstance(D03_PRIOR, dict)
            and D03_PRIOR.get("image") == C01_IMAGE)


def v4_image_ready():
    return V4_RECORDER == 4 and (V4_IMAGE, V4_STAMP) == SHUTDOWN_REVIEW_BUILD


def reserved_message(digest):
    if digest == EXIT_REVIEW_BUILD[0]:
        return "Pressure v5 is reserved for C01 through C04, D12, D03 and D04 qualification"
    if digest == V4_IMAGE:
        return "Pressure image reserved for separately reviewed v4 qualification"
    if digest == RETIRED_C01_IMAGE:
        return "Retired Pressure v3 image reserved for historical qualification"
    if digest in (SHUTDOWN_REVIEW_BUILD[0], SHUTDOWN_PREVIEW_IMAGE):
        return "Pressure v4 is restricted to offline shutdown review"
    return "Image reserved for the inhibited pair"


def check_inhibited_stage(repo, stage, git_text, *, image):
    """Stage exactly one Pressure image over the reviewed HIL implementation."""
    artifact = "firmware/artifacts/LabCraft_firmware.bin"
    if image not in monitored_images():
        raise ValueError("Unknown inhibited source")
    source = {C01_IMAGE: C01_SOURCE, V4_IMAGE: V4_SOURCE, INHIBITED_IMAGE: INHIBITED_SOURCE}[image]
    parents = git_text(repo, "rev-list", "--parents", "-1", stage).split()
    if (len(parents) != 2 or parents[0] != stage
            or git_text(repo, "diff", "--no-renames", "--name-only", parents[1], stage) != artifact
            or (image != INHIBITED_IMAGE and (
                git_text(repo, "merge-base", source, parents[1]) != source
                or git_text(repo, "diff", "--name-only", source, stage, "--", "FreeRTOS-interface")
                or git_text(repo, "tag", "--points-at", stage)))
            or git_text(repo, "diff", "--name-only", source, stage, "--", "firmware",
                        ":(exclude)" + artifact)):
        raise ValueError("Different inhibited source or bench files")


# Water is reviewed separately from all powered or dry profiles. The host-only
# trial is allowed to inspect an unpinned stage. It cannot issue a candidate.
D04_PARENT = None
D04_RECIPE = "8d06169ffcbb0e64e0bc5270b6969cb8f120cf4589c16b6a288b5c4595d24466"
D04_APP_SOURCE = "4853f71f07e84a2fc2e1500a20bdf30f336cdc4e"
D04_HELPER_SHA256 = "8840ee2820ea075bfeb957250986cfdec4c115409367fd5f70d8ff0adec32f8f"
D04_OBSERVER_S = 390 + 900 + 340 + 30
D04_PRIOR = dict(
    session="519712df-2bef-40a2-a16d-97c8c975bcb7",
    image="fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a",
    commit="bb7f59ed8f640d695dc639c5444bf3adc994c685",
    report="398d47ca4a77ad14010e76b22236d2c83b52003a1a4992d5e062b9492c30958d",
    grant="ed605d94079421eb4653acbfd4d1bb10fdeee37c5c132cad80714413c2164c67",
    receipt="cdd7877ae0ff09118d91f3a1f34d5beb17c2519fc009e84ae92e4b18c39b3b33",
    replay="1a5d86ce670752824608d73bb7467a2617dcccb79a74520237a9da7516f079e3",
    d03_state="eb02c85bd52cb1d7ade59b0c725603397b80baf4a7289eec87293542a7733807",
    state="65eabcf43cce24c46ad179c432ae0a503bbd4a0a202e6f7ef8d7ff2fe9c5181c",
    service="8f36fb6fd0882e57c6475ce4b12113b842d32dd9d42d164e3d27036608a204d4",
)


def check_water_source(repo, stage, git_text):
    """One binary-only stage. The application and v5 firmware have different bases."""
    artifact = "firmware/artifacts/LabCraft_firmware.bin"
    parents = git_text(repo, "rev-list", "--parents", "-1", stage).split()
    if (len(parents) != 2 or parents[0] != stage
            or git_text(repo, "diff", "--no-renames", "--name-only", parents[1], stage) != artifact
            or git_text(repo, "merge-base", D04_APP_SOURCE, parents[1]) != D04_APP_SOURCE
            or git_text(repo, "merge-base", EXIT_REVIEW_SOURCE, D04_APP_SOURCE) != EXIT_REVIEW_SOURCE
            or git_text(repo, "diff", "--name-only", D04_APP_SOURCE, stage, "--", "FreeRTOS-interface")
            or git_text(repo, "diff", "--name-only", EXIT_REVIEW_SOURCE, stage, "--",
                        "firmware", ":(exclude)" + artifact)
            or git_text(repo, "tag", "--points-at", stage)):
        raise ValueError("Different D04 app, firmware or stage")
    return parents[1]


def water_stage_review(repo, stage, git_text, git_bytes):
    """Same evidence on Windows and in the isolated Pi inventory worker."""
    if (not re.fullmatch("[0-9a-f]{40}", stage) or not d03_image_ready()
            or any(pin is not None for pin in (INHIBITED_PARENT, C01_PARENT, C02_PARENT))
            or D04_PARENT not in (None, stage)
            or any(app_parent(key) is not None for key in APP_CASES)):
        raise ValueError("Expected an exclusive unpinned Water stage")
    base = check_water_source(repo, stage, git_text)
    image = git_bytes(repo, stage + ":firmware/artifacts/LabCraft_firmware.bin")
    helper = hashlib.sha256(git_bytes(repo, stage + ":tools/lc001_bench.py")).hexdigest()
    if ((hashlib.sha256(image).hexdigest(), pilot_build_stamp(image)) != EXIT_REVIEW_BUILD
            or helper != D04_HELPER_SHA256):
        raise ValueError("Different Water image or bench helper")
    return dict(stage=stage, base=base, app=D04_APP_SOURCE, firmware=EXIT_REVIEW_SOURCE,
                recorder=EXIT_REVIEW_BUILD[0], helper=helper, admitted=False)


def water_lock_review(repo, commit, image, git_text, git_bytes):
    if D04_PARENT is not None:
        if image != EXIT_REVIEW_BUILD[0]:
            raise ValueError("Different pinned Water image")
        check_inhibited_source(repo, commit, git_text, git_bytes, app_scope="d04")
        return water_stage_review(repo, D04_PARENT, git_text, git_bytes)
    # The older v5 stages must match the original application. Never fall back
    # to a dry stage if a Water application or its helper cannot be verified.
    if image == EXIT_REVIEW_BUILD[0] and git_text(
            repo, "diff", "--name-only", EXIT_REVIEW_SOURCE, commit, "--", "FreeRTOS-interface"):
        return water_stage_review(repo, commit, git_text, git_bytes)
    return None


def check_water_uart(result, reservation, boot, previous=None):
    node = result.get("node")
    if (result.get("idle") is not True or not boot or result.get("boot_id") != boot
            or not reservation or result.get("reservation") != reservation or result.get("port") != LC001_UART
            or type(node) is not list or len(node) != 3 or not all(type(n) is int and n > 0 for n in node)
            or (previous is not None and node != previous)):
        raise ValueError("Wrong UART holder evidence")
    return node.copy()


# One reviewed HIL-10R refusal before any installation. The journal digest
# covers the full failed verdict, empty stages, unchanged release and access.
D04_REFUSAL = dict(
    session="8f29ac81-1848-4491-bee9-dd404ad211ac",
    boot="366b1a07-e671-454e-b267-540efaf224a0",
    grant="6ed6d26c9f762696bc87a60e37358d49a38c2a678d47e4d9ff5c21fef7facedc",
    recovery="6837a9009583307bd27817dc1e3c82183839b60b0f3c350652fb16c19856fa36",
    report="c0515d83b669614a1c7988d844b39892b57f82c8225b6c920f34204c691d4a68",
)


def _water_digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _water_refusal(db, row, boot):
    pin = D04_REFUSAL
    if (boot != pin["boot"] or row[:5] != (pin["session"], pin["grant"], boot, "closed", 0)
            or _water_digest(json.loads(row[5])) != pin["report"]
            or db.execute("SELECT recovery FROM sessions WHERE id=?", (row[0],)).fetchone() != (pin["recovery"],)):
        raise ValueError("Changed D04 pre-installation refusal")

    _water_no_work(db, row[0])


def _water_no_work(db, session, *, attendance=True):
    # Only attended cancellations have a contact row. Check the database separately
    # from the sealed report, including rack tables if subsequently created.
    tables = {name for name, in db.execute("""SELECT m.name FROM sqlite_master m
              JOIN pragma_table_info(m.name) p WHERE m.type='table' AND p.name='session'""")}
    required = {"requests", "dfu_permits", "lc001_readbacks", "lc001_watchdog_v1",
                "inhibited_work_v1", "inhibited_contact_v1"}
    if not required.issubset(tables):
        raise ValueError("Incomplete D04 refusal journal")
    for table in tables:
        if not re.fullmatch(r"[a-zA-Z0-9_]+", table):
            raise ValueError("Unexpected D04 journal table")
        count, = db.execute(f'SELECT count(*) FROM "{table}" WHERE session=?', (session,)).fetchone()
        if count != int(attendance and table == "inhibited_contact_v1"):
            raise ValueError("Unexpected work in D04 refusal journal")


# Both reports are sealed. The interrupted test stays failed and the
# separate release-only session is the source of today's released state.
D04_RECOVERY = (
    ("0dd92a58-91a0-4c4c-840e-cf93c5fcac60", "closed",
     "0ecf9cec68dc11c2d2a839d1b2e41737d942163fbd12942b7268426aeeb6d1c1",
     "991b6315f0b105c02fe72c37126000af4eec03fe813378f720e2ca401673f897"),
    ("9c1fffcc-8024-4b91-ab23-aa970294b206", "reconciled",
     "80c4be81d7d4ddf5ef2e7e7360f9ca4797fc5aa80b6b3389017f295694b08649",
     "3c04e167ef631ea536cd640314ecc6cdcc8a0ca0285121b8e1a472818263d707"),
)


# Exact no-flash cancellation followed by verified host access restoration.
D04_HOST_EXIT = (
    ("26efcf4f-ccab-5a3f-8afc-61e8511c36f1", "closed",
     "a95f67ac2b8324a27de7f7a5fc96f33390a48b281eed0529fb9acc154d63c211",
     "e7442552cd5bcba20d979e09e708b013c22061d13b57ce1d9af8a5b9c9498f09"),
    ("965ec53e-fb75-44fc-a491-cdfeaaf5b43d", "reconciled",
     "b56a13331d2bf3beeca2decf2e5084c83b3f2ebefa7b0392ade631964dfadda7",
     "a44a9afd8e8e9363b1d7bf0038be4a613112b5ca36f3ae58dfbaf606cb87eaab"),
)


def _water_recovery(db, rows, boot):
    inspection = None
    for session, state, grant, expected in D04_HOST_EXIT + D04_RECOVERY:
        row = next(rows, None)
        if (not row or row[:5] != (session, grant, boot, state, 0)
                or db.execute("SELECT recovery FROM sessions WHERE id=?", (session,)).fetchone()
                != (D04_REFUSAL["recovery"],)):
            raise ValueError("Missing reviewed D04 recovery")
        report = json.loads(row[5])
        if _water_digest(report) != expected:
            raise ValueError("Changed D04 recovery journal")
        if session == D04_RECOVERY[0][0]:
            inspection = report["fixture_inspection"]
    _water_no_work(db, D04_HOST_EXIT[0][0], attendance=False)
    _water_no_work(db, D04_HOST_EXIT[1][0])
    release, stopped = (item[0] for item in D04_RECOVERY)
    saved = db.execute("SELECT receipt FROM d04_fixture_inspection_v1 WHERE session=? AND recovery=?",
                       (stopped, release)).fetchone()
    if (not saved or _water_digest(json.loads(saved[0])) != _water_digest(inspection)
            or db.execute("SELECT clearance FROM hil_rack_hold_v1 WHERE session=?", (stopped,)).fetchall()
            != [(_water_digest(inspection),)]
            or db.execute("SELECT stage,decision FROM d04_confirmation_v1 WHERE session=?", (stopped,)).fetchall()
            != [("fixture", None)]
            or db.execute("SELECT state,receipt FROM inhibited_work_v1 WHERE session=?", (stopped,)).fetchall()
            != [("interrupted", None)]
            or db.execute("SELECT id,kind,state FROM requests WHERE session=?", (stopped,)).fetchall()
            != [("candidate-1", "candidate", "complete")]
            or db.execute("SELECT id,kind,state FROM requests WHERE session=?", (release,)).fetchall()
            != [("close", "restore", "complete")]):
        raise ValueError("Changed D04 interruption or release evidence")


def water_prior_row(db, boot, session=None):
    """Check the exact reviewed Water history, newest first."""
    rows = iter(db.execute("""SELECT id,binding,boot,state,close_requested,report FROM sessions
                              ORDER BY rowid DESC"""))
    if session is not None:
        current = next(rows, None)
        if not current or current[0] != session or current[2:5] != (boot, "open", 0):
            raise ValueError("Invalid current Water session")
    _water_recovery(db, rows, boot)
    refusal = next(rows, None)
    if not refusal or refusal[0] != D04_REFUSAL["session"]:
        raise ValueError("Missing D04 pre-installation refusal")
    _water_refusal(db, refusal, boot)
    return next(rows, None)


def water_predecessor(db, boot):
    """Preflight checks the sealed D03 report. Entry still replays it in full."""
    row = water_prior_row(db, boot)
    prior = D04_PRIOR
    if not row or row[:5] != (prior["session"], prior["grant"], boot, "closed", 0):
        raise ValueError("Missing D03 on this Pi boot")
    report = json.loads(row[5])
    if (_water_digest(report) != prior["report"]
            or report["attended_d03"]["parent"]["pi_boot"] != boot):
        raise ValueError("Changed D03 report or Pi boot")
    return prior["report"]


def check_water_trial(trial, review, reservation):
    entry = trial["entry"]["result"]
    boot = entry["boot_id"]
    if (trial["inhibited_observer"].get("water_stage") != review
            or trial["contention"]["result"]["boot_id"] != boot
            or trial.get("water_prior") != D04_PRIOR["report"]
            or trial["exit"]["result"]["released_state_sha256"] != D04_PRIOR["state"]
            or trial["exit"]["result"]["restored"] is not True):
        raise ValueError("Changed Water lock trial")
    check_water_uart(trial["water_uart"]["result"], reservation, boot)


def check_inhibited_source(repo, commit, git_text, git_bytes, *, c01=False, c02=False, app_scope=None):
    """Both ends verify the staged revision plus one reviewed parent pin."""
    if c01 and (C02_PARENT is not None or INHIBITED_PARENT is not None):
        raise ValueError("C01 requires an exclusive bench pin")
    if c02 and (c01 or not c02_image_ready() or C01_PARENT is not None or INHIBITED_PARENT is not None):
        raise ValueError("C02 requires an exclusive bench pin")
    if app_scope is not None:
        if c01 or c02 or not app_ready(app_scope):
            raise ValueError("Unreviewed or conflicting app qualification")
        parent = app_parent(app_scope)
    else:
        if any(app_parent(key) is not None for key in APP_SCOPES):
            raise ValueError("Exclusive app qualification pin")
        parent = C02_PARENT if c02 else C01_PARENT if c01 else INHIBITED_PARENT
    policy = "tools/hil_pilot_contract.py"
    if (not isinstance(parent, str) or not re.fullmatch("[a-f0-9]{40}", parent)
            or git_text(repo, "rev-list", "--parents", "-1", commit).split() != [commit, parent]
            or git_text(repo, "diff", "--no-renames", "--name-only", parent, commit) != policy):
        raise ValueError("Different inhibited source, parent or bench files")
    image = app_build(app_scope)[0] if app_scope else C01_IMAGE if c01 or c02 else INHIBITED_IMAGE
    if app_scope == "d04":
        water_stage_review(repo, parent, git_text, git_bytes)
    else:
        check_inhibited_stage(repo, parent, git_text, image=image)
    if (c01 or c02 or app_scope) and git_text(repo, "tag", "--points-at", commit):
        raise ValueError("Qualification requires an untagged bench commit")
    base = git_bytes(repo, f"{parent}:{policy}")
    key = "C02_PARENT" if c02 else "C01_PARENT" if c01 else "INHIBITED_PARENT"
    if app_scope:
        key = app_scope.upper() + "_PARENT"
    marker = f"\n{key} = None\n".encode()
    pin = f'\n{key} = "{parent}"\n'.encode()
    if base.count(marker) != 1 or git_bytes(repo, f"{commit}:{policy}") != base.replace(marker, pin):
        raise ValueError("Unexpected inhibited bench policy change")


# The F446 ROM exposes one 16-byte option block. No caller supplies a
# selector, address, length, bit position or dfu-util modifier.
def watchdog_option_policy():
    return dict(tool="/usr/bin/dfu-util", alt=1, address="0x1FFFC000", size=16, samples=2,
                required="WDG_SW=1", serial="STM32FxSTM32", port="3-1")


def check_option_descriptor(lines, devnum):
    """Require the exact F446 flash and option layout on the same USB device."""
    if type(devnum) is not int or not 1 <= devnum <= 127:
        raise ValueError("Invalid watchdog USB device number")
    header = (f'Found DFU: [0483:df11] ver=2200, devnum={devnum}, cfg=1, intf=0, '
              'path="3-1", alt=')
    expected = [header + f'{alt}, name="{name}", serial="STM32FxSTM32"'
                for alt, name in enumerate(("@Internal Flash /0x08000000/04*016Kg,01*064Kg,03*128Kg",
                                            "@Option Bytes /0x1FFFC000/01*016 e"))]
    if type(lines) is not list or len(lines) != 2 or any(
            type(line) is not str or not line.isascii() or len(line) > 256
            or " ".join(line.split()) != spec for line, spec in zip(lines, expected)):
        raise ValueError("Wrong or ambiguous STM32F446 option descriptor")


def check_watchdog_option(proof, session, boot, devnum, candidate, predecessor):
    """Recompute eligibility from both original uploads at admission and replay."""
    fields = {"session", "boot", "request", "candidate", "predecessor", "devnum", "policy",
              "descriptors", "samples", "wdg_sw", "observed_utc", "sha256"}
    if not isinstance(proof, dict) or set(proof) != fields:
        raise ValueError("Missing or malformed watchdog option evidence")
    if (proof["session"] != session or proof["boot"] != boot or proof["request"] != "candidate-1"
            or proof["candidate"] != candidate or proof["predecessor"] != predecessor
            or candidate not in monitored_images() or predecessor != INHIBITED_RELEASE
            or type(devnum) is not int or proof["devnum"] != devnum
            or json.dumps(proof["policy"], sort_keys=True) != json.dumps(watchdog_option_policy(), sort_keys=True)):
        raise ValueError("Watchdog option evidence belongs to a different installation")
    check_option_descriptor(proof["descriptors"], proof["devnum"])
    check_option_samples(proof)
    if type(proof["observed_utc"]) is not str or not proof["observed_utc"].endswith("+00:00"):
        raise ValueError("Invalid watchdog observation time")
    observed = datetime.fromisoformat(proof["observed_utc"])
    if observed.tzinfo != timezone.utc or observed.isoformat() != proof["observed_utc"]:
        raise ValueError("Noncanonical watchdog observation time")
    return observed


def check_option_samples(proof):
    """Check the raw option bytes only. Installation binding is checked separately."""
    samples = proof["samples"]
    if (type(samples) is not list or len(samples) != 2 or samples[0] != samples[1]
            or type(samples[0]) is not str or not re.fullmatch(r"[0-9a-f]{32}", samples[0])):
        raise ValueError("Short, malformed or inconsistent watchdog option reads")
    block = bytes.fromhex(samples[0])
    if hashlib.sha256(block).hexdigest() != proof["sha256"]:
        raise ValueError("Watchdog option block digest changed")
    # RM0390 tables 8 and 9. Reserved storage is opaque. An erased or
    # protected RDP byte cannot corroborate the completed flash readback.
    if block[1] != 0xAA or block[0] & 0x10:
        raise ValueError("Unexpected STM32F446 USER or protection byte")
    if type(proof["wdg_sw"]) is not int or proof["wdg_sw"] != (block[0] >> 5) & 1:
        raise ValueError("Watchdog mode disagrees with raw option block")
    if not proof["wdg_sw"]:
        raise ValueError("WDG_SW=0: hardware watchdog start, candidate refused")


def c01_image_ready():
    return (C01_RECORDER == 5 and C01_SOURCE == EXIT_REVIEW_SOURCE
            and (C01_IMAGE, C01_STAMP) == EXIT_REVIEW_BUILD)


def inhibited_plan(candidate, *, c01=False):
    """Only this fixed order. No remote recipe, GPIO, wait or repetition inputs."""
    build = candidate["sha256"], candidate["build_stamp"]
    reviewed = (build == EXIT_REVIEW_BUILD and c01_image_ready() if c01
                else build == (INHIBITED_IMAGE, INHIBITED_STAMP))
    parent = C01_PARENT if c01 else INHIBITED_PARENT
    suite = "passive suite + SAFE witness + drain"
    sequence = ["verify watchdog options before install + pin reset + idle SAFE", suite]
    if not c01:
        sequence.extend(["one pin reset without download + idle SAFE", suite])
    sequence.append("restore release + SAFE + independent status")
    reset = dict(count=0 if c01 else 1, expected="pin", expected_id=2)
    if not c01:
        reset.update(chip="gpiochip0", boot=24, reset=23, boot_high=True,
                     reset_low=False, pulse_ms=200, mode="application")
    count = 1 if c01 else 2
    return dict(profile="c01-passive-v1" if c01 else "inhibited-pair-v3", candidate=dict(candidate),
                watchdog_option=watchdog_option_policy(),
                watchdog=dict(arm_result="armed", enabled=1, live_n=4, req_n=4, raw_sr=0,
                              sticky_ct=0, recovery_boot=0, late_task="none"),
                source=C01_SOURCE if c01 else INHIBITED_SOURCE, parent=parent, reviewed_image=reviewed,
                admitted=bool(reviewed and all(app_parent(key) is None for key in APP_SCOPES) and isinstance(parent, str) and re.fullmatch("[a-f0-9]{40}", parent)
                              and (not c01 or (C02_PARENT is None and INHIBITED_PARENT is None))),
                machine=LC001_MACHINE_UUID, usb="3-1", port=LC001_UART, bench=LC001_WIRED_POLICY,
                fixture=("motor power inhibited throughout, unchanged wiring, both sensors and CP2102, "
                         "stationary, ambient, switches released, clear, empty gripper, head-free, no reagent, "
                         "safe reset and vent, no viewers, attended with E-stop"),
                release=["v1.3.1", INHIBITED_RELEASE], downloads=2, max_attempts=1,
                maximum_s=2700, reserve_s=PILOT_RECOVERY_RESERVE_S, install_s=390, reset_s=0 if c01 else 390,
                items=[dict(case="production_service_v1", checks=["sample-timing", "ambient-pressure",
                            "driver-config", "reject-1049"], seconds=570) for _ in range(count)],
                reset=reset, recorder=C01_RECORDER if c01 else 3, observers=count, generations_per_boot=6, pairs=0,
                sequence=sequence)


def c02_preview(candidate):
    """One fixed powered fixture with the same install and release policy as C01."""
    plan = inhibited_plan(candidate, c01=True)
    plan["reviewed_image"] = plan["reviewed_image"] and c02_image_ready()
    plan.update(profile=C02_SUITE, parent=C02_PARENT, prior=dict(C02_PRIOR),
                admitted=bool(plan["reviewed_image"] and C01_PARENT is None and INHIBITED_PARENT is None
                              and all(app_parent(key) is None for key in APP_SCOPES)
                              and isinstance(C02_PARENT, str) and re.fullmatch("[a-f0-9]{40}", C02_PARENT)),
                requires="Owner-reviewed C01 pass and verified restoration on this image",
                fixture=("Both regulators powered, free to home, switches released, ambient, both outlets open "
                         "to air, no heads or reagent, empty gripper, unchanged wiring, both sensors and CP2102, "
                         "clear travel, safe reset and vent, no viewers, attended with E-stop"),
                items=[dict(case=C02_SUITE, selector=2149, seconds=570)],
                resets=0, attempts=1, generations_per_boot=3, pairs=10, requested_hz=20,
                targets_psi=[1.0, 0.5], widths_us=[1300, 3000],
                sequence=["verify C01 and restored state", "watchdog option reads", "idle SAFE", "2149 SAFE",
                          "one 2149 FULL with 2104 trace", "restore release + SAFE + independent status"])
    return plan


def app_parent(scope):
    return {"c03": C03_PARENT, "c04": C04_PARENT, "d12": D12_PARENT, "d03": D03_PARENT, "d04": D04_PARENT}[scope]


def app_prior(scope):
    return {"c03": C03_PRIOR, "c04": C04_PRIOR, "d12": D12_PRIOR, "d03": D03_PRIOR, "d04": D04_PRIOR}[scope]


def app_build(scope):
    if scope not in APP_SCOPES:
        raise ValueError("Unknown app qualification")
    return EXIT_REVIEW_BUILD


def app_image_ready(scope):
    ready = {"c03": c03_image_ready, "c04": c04_image_ready, "d12": d12_image_ready, "d03": d03_image_ready, "d04": d03_image_ready}
    return scope in ready and ready[scope]()


def app_ready(scope):
    if not app_image_ready(scope):
        return False
    prior = app_prior(scope)
    extra = "app" if scope == "c04" else "receipt"
    return bool(isinstance(prior, dict) and prior.get("image") == app_build(scope)[0]
                and all(isinstance(prior.get(k), str) and re.fullmatch("[0-9a-f]{64}", prior[k])
                        for k in ("report", "state", "grant", "replay", "service", extra))
                and re.fullmatch("[0-9a-f]{40}", prior.get("commit", ""))
                and re.fullmatch("[0-9a-f-]{36}", prior.get("session", ""))
                and all(v is None for v in (INHIBITED_PARENT, C01_PARENT, C02_PARENT))
                and all(app_parent(key) is None for key in APP_SCOPES if key != scope)
                and isinstance(app_parent(scope), str) and re.fullmatch("[0-9a-f]{40}", app_parent(scope)))


def water_plan(candidate):
    plan = inhibited_plan(candidate, c01=True)
    item = dict(case="tracked-water-v1", seconds=900, recipe_sha256=D04_RECIPE)
    plan.update(profile="d04", parent=D04_PARENT, admitted=False, app_source=D04_APP_SOURCE, prior=dict(D04_PRIOR),
                reviewed_image=plan["reviewed_image"] and d03_image_ready()
                and candidate["sha256"] == D04_PRIOR["image"], items=[item], pairs=40,
                observer_s=D04_OBSERVER_S, helper_sha256=D04_HELPER_SHA256,
                fixture="Attended, empty gripper, normal Water head in slot 1 with 200 uL and nominal "
                        "10 nL per drop, empty shallow 384, confirm A1 orientation and clear travel, "
                        "both sensors and CP2102, E-stop in reach",
                sequence=["confirm Water readiness in chat and watch the Pi for first Open",
                          "watchdog samples, one conditional v5 installation, idle SAFE",
                          "one app connection, Home, regulate, confirm first Open, pick up from slot 1",
                          "tracked A1 to D1 with Pause and Resume during B1, collect D05 observations",
                          "park, return to slot 1, confirm clearance, retire app, closing SAFE",
                          "hold for inspection if uncertain, otherwise restore release and verify SAFE"])
    plan["admitted"] = plan["reviewed_image"] and app_ready("d04")
    return plan


def check_water_status(request):
    """Check the sealed Status subset before a session can start, including on Windows."""
    try:
        status = request["d04"]["status"]
        pi = status["pi"]
        data = pi["development_machine_data"]
        selected = data["selected"]
        config = pi["workflow_config"]["payload"]
        config_sha = hashlib.sha256(json.dumps(config, ensure_ascii=False, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
        head = request["expected_commit"]
        operator = request["operator"]
        valid = (set(status) == {"action", "local", "pi", "blockers"}
                 and set(pi) == {"development_worktree", "workflow_config", "firmware_state", "development_machine_data"}
                 and set(pi["workflow_config"]) == {"valid", "payload"}
                 and set(data) == {"selected", "selection_source"}
                 and set(selected) == {"machine_uuid", "store_id", "path", "machine_id", "valid",
                                       "source_machine_data_root"}
                 and request["bench_sha256"] == D04_HELPER_SHA256 and operator.isprintable()
                 and operator == operator.strip() and operator.casefold() != "simulated"
                 and status["action"] == "status" and status["blockers"] == []
                 and status["local"] == dict(head=head, clean=True, head_reachable_from_upstream=True)
                 and pi["development_worktree"] == dict(head=head, detached=True, registered=True, clean=True)
                 and pi["workflow_config"]["valid"] is True and config_sha == request["workflow_config_canonical_sha256"]
                 and data["selection_source"] == "configured" and selected["valid"] is True
                 and selected["machine_id"] == config["machine_id"] == "LC-001"
                 and selected["machine_uuid"] == LC001_MACHINE_UUID
                 and selected["store_id"] == config["development_store_id"]
                 and selected["path"] == config["development_machine_data_root"]
                 and pi["firmware_state"] == dict(valid=True, production_ready=True, role="released",
                                                   sha256=D04_PRIOR["state"]))
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Incomplete Water Status") from exc
    if not valid:
        raise ValueError("Different Water Status, helper or operator")


def app_plan(candidate, scope):
    """One fixed application, no reset or second command sequence."""
    if scope == "d04":
        if not app_ready(scope):
            raise ValueError("D04 is preview-only")
        return water_plan(candidate)
    startup = scope == "c03"
    plan = inhibited_plan(candidate, c01=True)
    plan["reviewed_image"] = plan["reviewed_image"] and app_image_ready(scope)
    action = APP_CASES[scope]
    prior = app_prior(scope)
    name = action.removeprefix("attended-")
    identity = dict(schema=1, case=name, revision=1, check="test_" + name, check_revision=1,
                    plan_sha256=APP_PLAN_SHA256[scope])
    fixture = "dry refuel path safe for -1 psi" if startup else "both outlets unobstructed and open to air"
    work = ("one startup, stop and restart, dry vacuum and return to +0.5 psi" if startup else
            "one 200-pair dispense at requested 20 Hz, 1.0/0.5 psi and 1300/3000 us, 30 s host deadline")
    plan.update(profile=scope, parent=app_parent(scope), prior=dict(prior) if prior else None,
                admitted=bool(plan["reviewed_image"] and app_ready(scope)),
                fixture=("Both regulators powered, free to home, switches released, ambient, " + fixture +
                         ", no heads or reagent, empty gripper, unchanged wiring, both sensors and CP2102, "
                         "clear travel, safe reset and vent, no viewers, attended with E-stop"),
                items=[dict(case=name, action=action, hil=identity, seconds=720)], generations_per_boot=3,
                pairs=0 if startup else 200, attempts=1, resets=0, observer_s=APP_OBSERVER_S,
                sequence=["verify reviewed predecessor and restoration", "watchdog option reads", "idle SAFE",
                          "app connect and home both regulators", work, "stop, shutdown and vent",
                          "same-boot SAFE witness and drain", "restore release + SAFE + independent status"])
    if scope == "d03":
        identity.update(check="check_dry_vacuum")
        plan.update(pairs=0,
                    fixture=("Both regulators powered, free to home, switches released, initially ambient, "
                             "dry refuel path approved for -1 psi for 60 s and direct return to +0.5 psi, "
                             "sensor limits -2 to +5 psi, earlier refuel stop at reported -1.6 psi, "
                             "no heads or reagent, empty gripper, "
                             "unchanged wiring, sensors and CP2102, clear travel, safe reset and vent, "
                             "no viewers, attended with E-stop"),
                    sequence=["verify owner-reviewed D12 and restoration", "watchdog option reads", "idle SAFE",
                              "home both, preset +0.75/+0.5 psi and 3000 us refuel width, enable",
                              "Pull Back, hold settled -1 psi refuel with +0.75 psi print for 60 s",
                              "Restore/Close, retire saved width then direct EXIT to +0.5 psi",
                              "stop, shutdown and vent", "same-boot SAFE witness and drain",
                              "restore release + SAFE + independent status"])
        plan["items"][0].update(commands=11, controls=[], stages=6, stage_budget_s=213, hold_s=60)
    elif scope == "d12":
        identity.update(revision=3, check="check_dry_regulators", check_revision=2)
        plan.update(pairs=0, observer_s=D12_OBSERVER_S,
                    fixture=("Both regulators powered, free to home, initially ambient, switches released, "
                             "both dry paths approved for 4.5 psi setpoints with transient margin, "
                             "confirmed pressure stop limits and safe venting, no heads or reagent, "
                             "empty gripper, unchanged wiring, sensors and CP2102, clear travel, "
                             "safe reset, no viewers, attended with E-stop"),
                    sequence=["verify owner-reviewed C04 and restoration", "watchdog option reads", "idle SAFE",
                              "D01 dual home, reset print, reset refuel, dual home at ambient",
                              "D02 enable, hold 1.0/0.5 psi for 15 s, exercise 0.30 to 4.5 psi and trims",
                              "pause during refuel correction to 2 psi, resume once, complete progression",
                              "return to ambient, disable, shutdown and vent", "same-boot SAFE witness and drain",
                              "restore release + SAFE + independent status"])
        plan["items"][0].update(seconds=D12_WORKER_S + 380, worker_s=D12_WORKER_S, commands=28,
                                controls=["PAUSE", "RESUME"], stages=26, stage_budget_s=375)
    return plan


def monitored_scope(request):
    if "d04" in request or request.get("action") == "attended-d04":
        if not app_ready("d04"):
            raise ValueError("D04 is preview-only")
        if "d04" not in request or request.get("action") != "attended-d04":
            raise ValueError("Missing Water action or plan")
    selected = {"c01", "inhibited_pair", "c02", *APP_SCOPES}.intersection(request)
    if len(selected) > 1:
        raise ValueError("Choose one qualification grant")
    return next(iter(selected), None)


def qualification_plan(candidate, *, c01=False, c02=False, app_scope=None):
    if app_scope is not None:
        if c01 or c02 or app_scope not in APP_SCOPES:
            raise ValueError("Choose one app qualification")
        return app_plan(candidate, app_scope)
    if c01 and c02:
        raise ValueError("Choose one qualification grant")
    return c02_preview(candidate) if c02 else inhibited_plan(candidate, c01=c01)


def check_inhibited_request(request):
    scope = monitored_scope(request)
    app = scope in APP_SCOPES
    powered = app or scope == "c02"
    action = "attended-" + scope if powered else "safe-pilot"
    key, confirmation = ATTENDED_FIXTURES[action] if powered else (
        "production_service_id", C01_CONFIRMATION if scope == "c01" else INHIBITED_CONFIRMATION)
    c02 = scope == "c02"
    c01 = scope == "c01"
    required = set("""action windows_transaction_id retest_of_transaction_id machine_uuid production_repo
        development_repo shared_python workflow_config workflow_config_canonical_sha256 remote_session_root
        operator port expected_commit expected_production_head expected_production_branch artifact_relative_path
        development_artifact_sha256 released_tag released_tag_commit released_artifact_sha256 firmware_state_path
        pilot_candidates pilot_expires_utc production_service_id attended_confirmation bench_mode
        pilot_target_policy bench_sha256""".split()) | {scope}
    if powered:
        required.remove("production_service_id")
        required.add(key)
    if (not scope or set(request) != required or not isinstance(request["pilot_candidates"], list)
            or len(request["pilot_candidates"]) != 1):
        raise ValueError(f"Unexpected {scope.upper()} session scope" if powered else "Unexpected inhibited session scope")
    candidate, = request["pilot_candidates"]
    pair = request[scope]
    if (not isinstance(candidate, dict) or set(candidate) != {"commit", "sha256", "build_stamp"}
            or not isinstance(candidate["commit"], str) or not re.fullmatch("[0-9a-f]{40}", candidate["commit"])):
        raise ValueError(f"Invalid {scope.upper()} candidate" if powered else "Invalid inhibited candidate")
    plan = qualification_plan(candidate, c01=c01, c02=c02, app_scope=scope if app else None)
    keys = {"plan", "released_state"}
    if scope == "d04":
        keys.add("status")
        check_water_status(request)
    if (not plan["admitted"]
            or not isinstance(pair, dict) or set(pair) != keys
            or not isinstance(pair["released_state"], str) or not re.fullmatch("[0-9a-f]{64}", pair["released_state"])
            or json.dumps(pair["plan"], sort_keys=True) != json.dumps(plan, sort_keys=True)
            or request["retest_of_transaction_id"] is not None or request["action"] != action
            or (powered and pair["released_state"] != plan["prior"]["state"])
            or request[key] != request["windows_transaction_id"]
            or request["bench_mode"] is not True or request["machine_uuid"] != LC001_MACHINE_UUID
            or request["development_repo"] != PRINT_CHECKOUT or request["shared_python"] != PRINT_PYTHON
            or request["port"] != LC001_UART or request["released_tag"] != "v1.3.1"
            or request["pilot_target_policy"] != LC001_WIRED_POLICY
            or not isinstance(request["operator"], str) or not request["operator"].strip()
            or request["attended_confirmation"] != confirmation
            or request["released_tag_commit"] != INHIBITED_TAG_COMMIT
            or request["artifact_relative_path"] != "firmware/artifacts/LabCraft_firmware.bin"
            or request["released_artifact_sha256"] != INHIBITED_RELEASE
            or request["development_artifact_sha256"] != candidate["sha256"]
            or request["expected_commit"] != candidate["commit"]):
        raise ValueError(f"Unapproved {scope.upper()} build, plan or fixture" if powered else "Unapproved inhibited build, plan or fixture")


def idle_session_id(request):
    service = request.get("production_service_id")
    return request.get("app_mcu_id") if service is None else service


def requires_windows_heartbeat(request):
    return request.get("action") in ("attended-2002", "attended-2104", "attended-c02", "attended-c03", "attended-c04", "attended-d12", "attended-d03", "attended-d04", "attended-regulators", *APP_PRESSURE) or bool(idle_session_id(request))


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


def measures_trace_export(digest):
    return (digest in (M45_EXPORT_IMAGE, M45_STARTUP_IMAGE, M45_RECOVERY_IMAGE, M45_RECORDER_IMAGE)
            or peak_recorder(digest) is not None)


def performance_image(digest):
    return digest == M45_PRESSURE_IMAGE or measures_trace_export(digest)


def recorder_version(digest):
    if not performance_image(digest):
        raise ValueError("Unapproved recorder digest")
    pin = peak_recorder(digest)
    return pin[0] if pin else 1


def stage_recorder_version(stage):
    version = recorder_version(stage["artifact_sha256"])
    pin = peak_recorder(stage["artifact_sha256"])
    if pin and stage.get("live_build_stamp") != pin[1]:
        raise ValueError(f"Unexpected live v{version} recorder build")
    return version


def service_image_allowed(digest, *, inhibited_pair=False, c01=False):
    if c01:
        return bool(not inhibited_pair and C02_PARENT is None and INHIBITED_PARENT is None
                    and all(app_parent(key) is None for key in APP_SCOPES)
                    and c01_image_ready() and digest == C01_IMAGE and isinstance(C01_PARENT, str)
                    and re.fullmatch("[a-f0-9]{40}", C01_PARENT))
    if inhibited_pair:
        return INHIBITED_PARENT is not None and digest == INHIBITED_IMAGE
    # The passive suite may also qualify this exact Production-based bench build.
    return performance_image(digest) or digest in (
        PRODUCTION_SERVICE_IMAGE, M56_IMAGE, M1B_PRESSURE_IMAGE, REDUCED_HOME_IMAGE, *STAGED_IMAGES.values())


def check_pressure_profile(data, count, reduced_home=False, staged_home=None):
    pressure_confirmation(count, reduced_home, staged_home)
    digest = hashlib.sha256(data).hexdigest()
    if digest == V4_IMAGE:
        raise ValueError(reserved_message(digest))
    if digest == EXIT_REVIEW_BUILD[0] or b"begin v=5 id=" in data:
        raise ValueError(reserved_message(EXIT_REVIEW_BUILD[0]))
    if any(marker in data for marker in (b"begin v=4 id=", b"[Perf] %u vent id=", b"[Perf] %u visit id=")):
        raise ValueError("Pressure v4 is restricted to offline shutdown review")
    if reserved_pair_image(digest):
        raise ValueError("Inhibited pair image cannot run open-air tests")
    if b"begin v=3 id=" in data or b"[Perf] %u reject id=" in data:
        if digest != HIL6E_V3_IMAGE:
            raise ValueError("Unreviewed v3 pressure image")
    elif (b"begin v=2 id=" in data or b"peaks pairs=" in data) and digest != HIL6E_RECORDER_IMAGE:
        raise ValueError("Unreviewed v2 pressure image")
    if b"pressure_session_probe" not in data or b"trace_2104=1" not in data:
        raise ValueError("Open-air 2104 requires the reviewed pressure trace build")
    if staged_home:
        marker = b"limit_2104=1;l_port=" + (b"1" if staged_home == "refuel" else b"0")
        if (hashlib.sha256(data).hexdigest() != STAGED_IMAGES[staged_home] or marker not in data
                or b"pr_qual=1" not in data or b"home_2104=" in data or b"timer_2104=" in data
                or b"pressure_sweep_summary_s2301" in data):
            raise ValueError("Staged home requires the exact reviewed image for this regulator")
        return
    if b"limit_2104=" in data:
        raise ValueError("Staged image requires its own attended grant")
    if reduced_home:
        if (hashlib.sha256(data).hexdigest() != REDUCED_HOME_IMAGE or b"home_2104=1" not in data
                or b"pr_qual=1" not in data or b"timer_2104=" in data or b"pressure_sweep_summary_s2301" in data):
            raise ValueError("Reduced home requires the exact reviewed PressureHome image")
        return
    if b"home_2104=" in data or b"timer_2104=1" not in data:
        raise ValueError("Open-air 2104 requires the verified valve timer build")
    if count > 1 and (b"pr_qual=1" not in data or b"pressure_sweep_summary_s2301" in data):
        raise ValueError("Multiple trains require the Pressure profile")


def pilot_images(commits, read_image, release, *, single_candidate=False, pressure_freshness=False, production_service=False,
                 production_action=None,
                 pressure_trains=None, reduced_home=False, staged_home=None, inhibited_pair=False, c01=False, c02=False, app_scope=None):
    if reserved_pair_image(hashlib.sha256(release).hexdigest()):
        raise ValueError("A reserved bench image cannot be a recovery release")
    if app_scope is not None and (app_scope not in APP_SCOPES or c02 or inhibited_pair or c01 or production_service
                                  or not single_candidate or pressure_freshness or pressure_trains is not None
                                  or reduced_home or staged_home is not None):
        raise ValueError("A pressure app requires its own exclusive grant")
    if c02 and (inhibited_pair or c01 or production_service or not single_candidate or pressure_freshness
                or pressure_trains is not None or reduced_home or staged_home is not None):
        raise ValueError("C02 requires an exclusive one-train session")
    if inhibited_pair and c01:
        raise ValueError("Choose one passive grant")
    if (inhibited_pair or c01) and (not production_service or not single_candidate or pressure_freshness
                           or pressure_trains is not None or reduced_home or staged_home):
        raise ValueError("Inhibited pair requires its exclusive passive service")
    if staged_home is not None and (pressure_trains is None or not single_candidate or production_service or pressure_freshness):
        raise ValueError("Staged home requires a dedicated 2104 grant")
    if reduced_home and pressure_trains is None:
        raise ValueError("Reduced home requires attended 2104")
    expected = 1 if single_candidate or pressure_freshness or production_service else 2
    if (len(commits) != expected or len(set(commits)) != expected
            or not all(re.fullmatch(r"[0-9a-f]{40}", item) for item in commits)):
        raise ValueError(f"Pilot requires {expected} distinct full candidate commit IDs")
    images = []
    stamps = {pilot_build_stamp(release)}
    for commit in commits:
        data = read_image(commit)
        digest = hashlib.sha256(data).hexdigest()
        # Production shares the v5 export format with the restricted Pressure build.
        if digest == M56_IMAGE:
            if (production_action not in (*WATER96_ACTIONS, "app-mcu", "production-service")
                    or production_service != (production_action == "production-service")
                    or not single_candidate or pressure_freshness or pressure_trains is not None
                    or inhibited_pair or c01 or c02 or app_scope is not None
                    or hashlib.sha256(release).hexdigest() != INHIBITED_RELEASE
                    or pilot_build_stamp(data) != M56_STAMP):
                raise ValueError("M56 requires a dedicated Water96 or idle Production grant and v1.3.1 release")
        elif b"begin v=5 id=" in data and not ((c01 or c02 or app_scope in APP_SCOPES) and digest == C01_IMAGE):
            raise ValueError(reserved_message(EXIT_REVIEW_BUILD[0]))
        if pressure_trains is not None:
            check_pressure_profile(data, pressure_trains, reduced_home, staged_home)
        stamp = pilot_build_stamp(data)
        if stamp in stamps:
            raise ValueError("The two candidates and release require distinguishable build stamps")
        stamps.add(stamp)
        images.append({"commit": commit, "sha256": digest, "build_stamp": stamp})
    if inhibited_pair or c01 or c02 or app_scope:
        if (not qualification_plan(images[0], c01=c01, c02=c02, app_scope=app_scope)["admitted"]
                or hashlib.sha256(release).hexdigest() != INHIBITED_RELEASE):
            raise ValueError("Unexpected inhibited candidate or release")
    else:
        for row in images:
            if reserved_pair_image(row["sha256"]):
                raise ValueError(reserved_message(row["sha256"]))
    if production_service and not service_image_allowed(images[0]["sha256"], inhibited_pair=inhibited_pair, c01=c01):
        raise ValueError("The candidate differs from the pinned service images")
    return images


def verify_staged_passive_session(db, current, candidate, port, boot):
    """Under exclusive custody, require the preceding closed service session on this Pi."""
    import json

    row = db.execute("SELECT id,state,close_requested,boot,report FROM sessions WHERE id<>? ORDER BY rowid DESC LIMIT 1",
                     (current,)).fetchone()
    if not row or row[1:4] != ("closed", 0, boot):
        raise ValueError("Missing closed passive session on this Pi boot")
    report = json.loads(row[4] or "{}")
    service = report.get("production_service", {})
    observed = service.get("service_report", {})
    binding = observed.get("binding", {})
    checks = observed.get("host_checks", [])
    expected = ("sample-timing", "ambient-pressure", "driver-config", "reject-1049")
    if (report.get("status") != "passed" or report.get("final_evidence_verified") is not True
            or report.get("bench_exit", {}).get("result", {}).get("restored") is not True
            or service.get("status") != "passed" or observed.get("status") != "passed" or observed.get("session") != row[0]
            or binding.get("machine_uuid") != LC001_MACHINE_UUID or binding.get("commit") != candidate["commit"]
            or binding.get("image") != candidate["sha256"] or candidate["sha256"] != STAGED_IMAGES[port]
            or report.get("final_firmware_role") != "released"
            or observed.get("suite") != "production_service_v1" or binding.get("suite") != observed["suite"]
            or tuple(c.get("name") for c in checks) != expected or not all(c.get("pass") is True for c in checks)):
        raise ValueError("Staged home requires the preceding verified passive service and restoration on this image")
    return row[0]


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
    if not PILOT_RECOVERY_RESERVE_S < remaining <= 2700:
        raise ValueError("Pilot expiry must allow the 600 s recovery reserve and be within 45 minutes")
    return remaining
