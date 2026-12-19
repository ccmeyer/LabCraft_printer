import re
from pathlib import Path

import Machine_FreeRTOS as mfr


def _firmware_cmd_map():
    text = Path("firmware/Core/Inc/Orchestrator.h").read_text(encoding="utf-8")
    pairs = re.findall(r"\b(CMD_[A-Z0-9_]+)\s*=\s*0[xX]([0-9A-Fa-f]+)", text)
    return {name: int(hexv, 16) for name, hexv in pairs}


def _last_numeric_define(text, name):
    matches = re.findall(rf"^\s*#define\s+{re.escape(name)}\s+(\d+)\s*$", text, re.MULTILINE)
    assert matches, f"Missing firmware define: {name}"
    return int(matches[-1])


def test_shared_command_codes_match_firmware_header():
    fw = _firmware_cmd_map()
    shared = {
        "RELATIVE_X": "CMD_MOVE_X",
        "RELATIVE_Y": "CMD_MOVE_Y",
        "RELATIVE_Z": "CMD_MOVE_Z",
        "ABSOLUTE_X": "CMD_ABS_X",
        "ABSOLUTE_Y": "CMD_ABS_Y",
        "ABSOLUTE_Z": "CMD_ABS_Z",
        "ABSOLUTE_XY": "CMD_ABS_XY",
        "OPEN_GRIPPER": "CMD_GRIPPER_OPEN",
        "CLOSE_GRIPPER": "CMD_GRIPPER_CLOSE",
        "GRIPPER_OFF": "CMD_GRIPPER_OFF",
        "DISPENSE": "CMD_DISPENSE",
        "DISPENSE_PRINT": "CMD_DISPENSE_PRINT",
        "DISPENSE_REFUEL": "CMD_DISPENSE_REFUEL",
        "SET_AXIS_MAXSPEED": "CMD_SET_AXIS_MAXSPEED",
        "SET_AXIS_ACCEL": "CMD_SET_AXIS_ACCEL",
        "HOME_XY": "CMD_HOME_XY",
        "HOME_PR_BOTH": "CMD_HOME_PR_BOTH",
        "WAIT": "CMD_WAIT",
        "ENABLE_PRINT_PROFILE": "CMD_ENABLE_PRINT_PROFILE",
        "DISABLE_PRINT_PROFILE": "CMD_DISABLE_PRINT_PROFILE",
        "SET_GRIPPER_PARAMS": "CMD_SET_GRIPPER_PARAMS",
        "REFUEL_VACUUM_ENTER": "CMD_REFUEL_VACUUM_ENTER",
        "REFUEL_VACUUM_SET_TARGET": "CMD_REFUEL_VACUUM_SET_TARGET",
        "REFUEL_VACUUM_EXIT": "CMD_REFUEL_VACUUM_EXIT",
        "SET_REG_RECOVERY_PROFILE": "CMD_SET_REG_RECOVERY_PROFILE",
        "SET_REG_SLEW_PROFILE": "CMD_SET_REG_SLEW_PROFILE",
        "SET_REG_READY_PROFILE": "CMD_SET_REG_READY_PROFILE",
        "RESTORE_REG_PROFILE": "CMD_RESTORE_REG_PROFILE",
        "QUERY_REG_PROFILE": "CMD_QUERY_REG_PROFILE",
    }

    for py_name, fw_name in shared.items():
        assert mfr.CMD_MAP[py_name] == fw[fw_name], f"Mismatch: {py_name} vs {fw_name}"


def test_ack_and_control_codes_match_firmware_header():
    fw = _firmware_cmd_map()
    assert mfr.HELLO == fw["CMD_HELLO"]
    assert mfr.HELLO_ACK == fw["CMD_HELLO_ACK"]
    assert mfr.GOODBYE == fw["CMD_GOODBYE"]
    assert mfr.BYE_ACK == fw["CMD_BYE_ACK"]
    assert mfr.CLEAR_QUEUE == fw["CMD_CLEAR"]
    assert mfr.CLEAR_ACK == fw["CMD_CLEAR_ACK"]
    assert mfr.BYE_DONE == fw["CMD_BYE_DONE"]
    assert mfr.RESET_REPORT == fw["CMD_RESET_REPORT"]
    assert mfr.CMD_QUEUE_ACK == fw["CMD_QUEUE_ACK"]
    assert mfr.PAUSE_AFTER_SEQ32 == fw["CMD_PAUSE_AFTER_SEQ32"]
    assert mfr.RECOVER_REGULATORS == fw["CMD_RECOVER_REGULATORS"]


def test_regulator_motion_status_matches_firmware_and_fits_both_chunks():
    header = Path("firmware/Core/Inc/Comm.h").read_text(encoding="utf-8")
    assert f"TAG_REGULATOR_MOTION = 0x{mfr.TAG_REGULATOR_MOTION:02X}" in header
    assert "TRANSPORT_CAP_REGULATOR_MOTION = (1u << 4)" in header
    assert mfr.TRANSPORT_CAP_REGULATOR_MOTION == 16
    assert not (mfr.REQUIRED_TRANSPORT_CAPS & mfr.TRANSPORT_CAP_REGULATOR_MOTION)
    code = Path("firmware/Core/Src/Comm.cpp").read_text(encoding="utf-8")
    for chunk in ("CHUNK_0", "CHUNK_1"):
        body = code.split(f"case {chunk}: {{", 1)[1].split("sendFrame(_huart, payload, idx)", 1)[0]
        capacity = int(re.search(r"uint8_t payload\[(\d+)\]", body)[1])
        actual = 1 + 4 * body.count("appendU16(payload")
        actual += 3 * body.count("appendU8(payload") + 6 * body.count("appendU32(payload")
        assert body.count("TAG_REGULATOR_MOTION") == 1
        assert body.count("TAG_DISPENSE_RESULT") == 1
        assert f"TAG_DISPENSE_RESULT = 0x{mfr.TAG_DISPENSE_RESULT:02X}" in header
        assert "TRANSPORT_CAP_DISPENSE_RESULT = (1u << 5)" in header
        assert mfr.TRANSPORT_CAP_DISPENSE_RESULT == 32
        actual += 2 + mfr.REGULATOR_STATUS_V1.size + 2 + mfr.DispenseResult.WIRE.size
        assert actual <= capacity <= 255


def test_fault_context_reset_tag_matches_firmware_header():
    text = Path("firmware/Core/Inc/Comm.h").read_text(encoding="utf-8")
    match = re.search(r"TAG_RESET_FAULT_CONTEXT\s*=\s*0[xX]([0-9A-Fa-f]+)", text)
    assert match is not None
    assert mfr.TAG_RESET_FAULT_CONTEXT == int(match.group(1), 16)


def test_fault_context_v2_version_and_wire_size_match_firmware_header():
    text = Path("firmware/Core/Inc/CrashFaultContext.h").read_text(encoding="utf-8")
    version = re.search(r"CRASH_FAULT_CONTEXT_VERSION\s+(\d+)u", text)
    wire_size = re.search(r"CRASH_FAULT_CONTEXT_WIRE_SIZE\s+(\d+)u", text)
    assert version is not None
    assert wire_size is not None
    assert mfr.FAULT_CONTEXT_VERSION == int(version.group(1))
    assert mfr.FAULT_CONTEXT_WIRE_SIZE == int(wire_size.group(1))


def test_xy_motion_context_tag_version_and_wire_size_match_firmware_headers():
    comm = Path("firmware/Core/Inc/Comm.h").read_text(encoding="utf-8")
    context = Path("firmware/Core/Inc/XyMotionFaultContext.h").read_text(encoding="utf-8")
    tag = re.search(r"TAG_RESET_XY_MOTION_CONTEXT\s*=\s*0[xX]([0-9A-Fa-f]+)", comm)
    version = re.search(r"XY_MOTION_FAULT_CONTEXT_VERSION\s+(\d+)u", context)
    wire_size = re.search(r"XY_MOTION_FAULT_CONTEXT_WIRE_SIZE\s+(\d+)u", context)
    assert tag is not None
    assert version is not None
    assert wire_size is not None
    assert mfr.TAG_RESET_XY_MOTION_CONTEXT == int(tag.group(1), 16)
    assert mfr.XY_MOTION_CONTEXT_VERSION == int(version.group(1))
    assert mfr.XY_MOTION_CONTEXT_WIRE_SIZE == int(wire_size.group(1))


def test_maximum_v2_reset_report_fits_one_byte_payload_length():
    base_report_bytes = 86
    regulator_tlv_bytes = 2 + 30
    fault_context_tlv_bytes = 2 + mfr.FAULT_CONTEXT_WIRE_SIZE
    maximum_report_bytes = base_report_bytes + regulator_tlv_bytes + fault_context_tlv_bytes
    assert maximum_report_bytes == 252
    assert maximum_report_bytes <= 255

    xy_context_tlv_bytes = 2 + mfr.XY_MOTION_CONTEXT_WIRE_SIZE
    maximum_xy_report_bytes = base_report_bytes + regulator_tlv_bytes + xy_context_tlv_bytes
    assert maximum_xy_report_bytes == 180
    assert maximum_xy_report_bytes <= 255


def test_periodic_runtime_stats_are_disabled_in_production_firmware():
    config = Path("firmware/Core/Inc/FreeRTOSConfig.h").read_text(encoding="utf-8")
    logger = (
        Path("firmware/Core/Inc/Logger.h").read_text(encoding="utf-8")
        + Path("firmware/Core/Src/Logger.cpp").read_text(encoding="utf-8")
    )

    assert _last_numeric_define(config, "configGENERATE_RUN_TIME_STATS") == 0
    assert _last_numeric_define(config, "configUSE_STATS_FORMATTING_FUNCTIONS") == 0
    assert _last_numeric_define(config, "configUSE_TRACE_FACILITY") == 1
    assert _last_numeric_define(config, "INCLUDE_uxTaskGetStackHighWaterMark") == 0
    for token in ("vTaskGetRunTimeStats", "LogStats", "startRunTimeStatsTask"):
        assert token not in logger


def test_explicit_rtos_memory_selftest_has_bounded_task_capacity():
    diagnostics = Path("firmware/Core/Src/Diagnostics.cpp").read_text(encoding="utf-8")
    assert "kSelfTestTaskSnapshotCap = 32u" in diagnostics
    assert diagnostics.count("uxTaskGetSystemState(") == 1
    assert 'strcmp(taskName, "LogStats")' not in diagnostics


def test_legacy_logstats_crash_task_id_remains_available():
    crash_log = Path("firmware/Core/Inc/CrashLog.h").read_text(encoding="utf-8")
    crash_codec = Path("firmware/Core/Src/CrashLogCodec.c").read_text(encoding="utf-8")
    assert "CRASH_TASK_LOG_STATS" in crash_log
    assert 'case CRASH_TASK_LOG_STATS: return "logstats";' in crash_codec
    assert 'strcmp(taskName, "LogStats") == 0' in crash_codec


def test_gripper_firmware_does_not_software_trigger_flash_exti():
    text = Path("firmware/Core/Src/Gripper.cpp").read_text(encoding="utf-8")
    for token in (
        "EXTI8_SoftwareTrigger",
        "EXTI->SWIER",
        "MX_FLASH_TriggerCallback",
        "flashNotifyFromISR",
    ):
        assert token not in text
    assert "xEventGroupSetBits(eg, BIT_GRIPPER_DONE)" in text
