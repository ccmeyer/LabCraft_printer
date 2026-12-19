from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_selftest_scheduler_selectors_and_default_cooperative_mode_are_local():
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    assert "selectedDiagnosticId == 1039u" in diagnostics
    assert "selectedDiagnosticId == 1038u" in diagnostics
    assert "runSelfTestSchedulerNoYieldSuite" in diagnostics
    assert "SelfTestResultSchedulingMode::NoYield" in diagnostics
    assert ": SelfTestResultSchedulingMode::Cooperative" in diagnostics
    assert "vTaskDelay(pdMS_TO_TICKS(1u))" in diagnostics
    priority_guard = diagnostics.index("ScopedSelfTestEmissionPriority emissionPriority")
    transmit = diagnostics.index("comm->sendFrameWithTimeout(", priority_guard)
    delay = diagnostics.index("vTaskDelay(pdMS_TO_TICKS(1u))", transmit)
    assert priority_guard < transmit < delay


def test_pressure_hello_retry_preserves_recording_and_still_sends_ack():
    source = _read("firmware/Core/Src/Orchestrator.cpp")
    receive = source[source.index("BaseType_t Orchestrator::enqueueFromISR("):source.index("case CMD_GOODBYE:")]
    assert receive.index("_probeHello.observe(") < receive.index("switch (cmd.cmd)")
    assert "cmd.cmd == CMD_HELLO && cmd.identityFrame && cmd.hasSeq32 && cmd.seq32 != 0" in receive
    assert "ack.adjacentIdentityHello = adjacentHello" in receive
    assert "if (queued != pdPASS) _probeHello.observe(false)" in receive
    drain = source[source.index("void Orchestrator::drainAckQueue()"):]
    assert drain.index("ack.adjacentIdentityHello") < drain.index("PressureProbe::latency(true, ack.created)")
    assert drain.index("PressureProbe::latency(true, ack.created)") < drain.index("sendAckWithSeq32(")
    probe = _read("firmware/Core/Src/PressureProbe.cpp")
    begin = probe[probe.index("void begin("):probe.index("void tracePoint(")]
    retry = begin.index("action == HelloSequence::Action::Retry")
    assert retry < begin.index("return;") < begin.index("collecting = false")
    for mutation in ("std::memset", "++generation", "opened = now()", "session = id"):
        assert begin.index("return;") < begin.index(mutation)
    assert "if (action == HelloSequence::Action::Interrupt) data.errors |= Interrupted;" in begin


def test_pressure_trace_transmission_yields_to_sensor_and_stops_on_failure():
    source = _read("firmware/Core/Src/Diagnostics.cpp")
    chunk = source[source.index("auto sendTraceChunk ="):source.index("auto exportTrace =")]
    assert chunk.index("#if LC_PRESSURE_QUALIFICATION == 1") < chunk.index("ScopedSelfTestEmissionPriority")
    assert "traceSendFailed = framePayloadLen == 0 || !comm->sendFrameWithTimeout(" in chunk
    assert "SelfTestScheduling_SelectTransmitTimeoutMs(resultSchedulingMode)" in chunk
    assert chunk.index("#else") < chunk.index("comm->sendFrame(")
    for kind in ("SAMPLES", "EVENTS"):
        start = source.index("sendTraceChunk(testId, name, pass, TRACE_KIND_" + kind)
        assert "if (traceSendFailed) return false;" in source[start:source.index("vTaskDelay(exportYieldTicks)", start)]
    first = source.index("if (idle) PressureProbe::tracePoint")
    before = source.index("TracePoint::BeforeExport", first)
    assert first < before < source.index("!exportTrace(2104", before) < source.index("TracePoint::AfterExport")


def test_scheduler_results_are_safe_only_and_emitted_before_done():
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    label = diagnostics.index("selftest_done:")
    context = diagnostics.index('sendResult(1044u, "pressure_wdg_context_safe"', label)
    scheduler = diagnostics.index('sendResult(1043u, "selftest_scheduler_safe"', context)
    done = diagnostics.index("DiagnosticResultEmitter::buildDonePayload", scheduler)
    assert label < context < scheduler < done
    assert "if (!request.fullProfile" in diagnostics[label:context]


def test_pressure_deadline_has_recovery_margin_without_changing_i2c_or_task_priority():
    watchdog = _read("firmware/Core/Src/WatchdogSupervisor.c")
    watchdog_header = _read("firmware/Core/Inc/WatchdogSupervisor.h")
    pressure = _read("firmware/Core/Src/PressureSensor.cpp")
    scheduling = _read("firmware/Core/Inc/SelfTestSchedulingPolicy.h")
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    assert "#define WATCHDOG_PRESSURE_TASK_DEADLINE_MS 500u" in watchdog_header
    assert "case CRASH_TASK_PRESSURE: return WATCHDOG_PRESSURE_TASK_DEADLINE_MS;" in watchdog
    assert "constexpr uint32_t kPressureI2cTimeoutMs = 20u;" in pressure
    assert "tskIDLE_PRIORITY+1" in pressure
    assert "SELFTEST_COOPERATIVE_EMISSION_PRIORITY = 1u" in scheduling
    assert "SELFTEST_NO_YIELD_TX_TIMEOUT_MS = 25u" in scheduling
    assert "SELFTEST_COOPERATIVE_TX_TIMEOUT_MS = 50u" in scheduling
    assert "configUSE_PREEMPTION != 1" in diagnostics
    assert "configUSE_TIME_SLICING != 1" in diagnostics

    comm = _read("firmware/Core/Src/Comm.cpp")
    normal_send = comm[comm.index("void Comm::sendFrame"):
                       comm.index("bool Comm::sendFrameWithTimeout")]
    assert "kCommTxTimeoutMs" in normal_send


def test_pressure_stack_headroom_is_sampled_only_at_diagnostic_snapshot():
    config = _read("firmware/Core/Inc/FreeRTOSConfig.h")
    pressure = _read("firmware/Core/Src/PressureSensor.cpp")
    assert "#define INCLUDE_uxTaskGetStackHighWaterMark     0" in config
    loop = pressure[pressure.index("void PressureSensor::taskLoop()"):
                    pressure.index("uint32_t PressureSensorWatchdog_BeginDiagnosticWindow")]
    assert "uxTaskGetStackHighWaterMark" not in loop
    snapshot = pressure[pressure.index("uint32_t PressureSensorWatchdog_GetSnapshot"):
                        pressure.index("void MX_PS_Init")]
    assert "vTaskGetInfo" in snapshot


def test_i2c_failure_timing_is_lightweight_and_failure_only():
    pressure = _read("firmware/Core/Src/PressureSensor.cpp")
    loop = pressure[pressure.index("void PressureSensor::taskLoop()"):
                    pressure.index("HAL_StatusTypeDef PressureSensor::selectPort")]
    receive = loop.index("HAL_I2C_Master_Receive(")
    failure = loop.index("if (readStatus != HAL_OK)", receive)
    detail = loop.index("PressureSensorWatchdogTelemetry_NoteReadFailure", failure)
    assert "const uint32_t readStartMs = HAL_GetTick();" in loop[:receive]
    assert "const uint32_t readTick = HAL_GetTick();" in loop[receive:failure]
    assert "const uint32_t readElapsedMs = readTick - readStartMs;" in loop[receive:failure]
    assert "_channels[port].observe(readStatus == HAL_OK, word, readTick" in loop[receive:failure]
    select_failure = loop.index("if (selectPort(port) != HAL_OK)")
    assert "_channels[port].reject(RejectReason::Acquisition)" in loop[select_failure:loop.index("I2C1_BusRecovery()", select_failure)]
    assert receive < failure < detail
    assert "Logger::instance" not in loop[failure:detail]

    telemetry = _read("firmware/Core/Inc/PressureSensorWatchdogTelemetry.h")
    assert "PRESSURE_SENSOR_WDG_RECOVERY_DELAY_TICKS 20u" in telemetry
    assert "PRESSURE_SENSOR_WDG_DURATION_MAX_MS 999u" in telemetry
    assert "const uint32_t readHalError = HAL_I2C_GetError(_hi2c);" in loop[failure:]


def test_pressure_fault_snapshot_is_captured_before_crash_record():
    watchdog = _read("firmware/Core/Src/WatchdogSupervisor.c")
    capture = watchdog.index("CrashLog_CapturePressureSensorContext(&pressureContext)")
    record = watchdog.index("CrashLog_RecordWatchdogFault(late)")
    assert capture < record


def test_scheduler_cli_selectors_are_mutually_exclusive(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/run_selftest.py"),
            "--selftest-scheduler-no-yield-suite",
            "--selftest-scheduler-cooperative-suite",
            "--out",
            str(tmp_path / "unused.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "not allowed with argument" in result.stderr


def test_existing_motion_selector_inventory_is_not_changed_by_scheduler_rows():
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    scheduler_gate = diagnostics.index("if (!request.fullProfile", diagnostics.index("selftest_done:"))
    assert "runCoordinatedXySingleIrqSuite" not in diagnostics[scheduler_gate:scheduler_gate + 300]
    manifest = _read("tools/qualification/manifests/coordinated_xy_single_irq_v1.json")
    assert '"expected_test_ids": [2064, 2072, 2073, 2074]' in manifest
