import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _read(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def _function_body(source, signature, next_signature):
    start = source.index(signature)
    end = source.index(next_signature, start)
    return source[start:end]


def test_retained_safe_is_a_boot_only_identity_check_outside_work_dispatch():
    source = _read("firmware/Core/Src/Orchestrator.cpp")
    assert source.count("_retainedSafe.restored();") == 1
    assert "retainedRegulatorFault.load(" in source.split("_retainedSafe.restored();")[0]
    receive = _function_body(source, "BaseType_t Orchestrator::enqueueFromISR(", "void Orchestrator::pauseCurrent(")
    assert receive.index("_retainedSafe.observe(") < receive.index("case CMD_HELLO:")
    admission = _function_body(receive, "if (cmd.cmd == CMD_SELFTEST_START && cmd.identityFrame", "ACK_RESULT_BUSY")
    assert "retainedSafeIdle() && !uxQueueMessagesWaitingFromISR(_cmdQueue)" in admission
    assert "if (result != pdPASS) _retainedSafe.close();" in admission
    for forbidden in ("xQueueSend", "_lastAcceptedCmdNum", "_nextExpectedCmdNum", "beginRecovery"):
        assert forbidden not in admission
    service = _function_body(source, "bool Orchestrator::retainedSafeIdle()", "void Orchestrator::_run()")
    for guard in ("Latch::State::Blocked", "!_regulatorFault.session", "!_hasInFlightCommand",
                  "!_flashTaskHandle", "getCommandDepth() == 0", "waitForHomesSettled(0)",
                  "!_gantryMotionFailureLatched", "!_dispenseFailureLatched", "!_clearRequested"):
        assert guard in service
    assert service.index("drainAckQueue()") < service.index("_retainedSafe.take(")
    assert service.index("if (!admitted) return;") < service.index("DiagnosticsRunner::runSelfTest")
    for forbidden in ("executeCommand(", "_paused =", "retire", "recoverRegulators(", "xQueueReset(",
                      "finishRecovery(", "retainedRegulatorFault.", "fullProfile", "selectedDiagnosticId"):
        assert forbidden not in service
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    assert "if (!Orchestrator::regulatorBlocked()) xQueueReset(_cmdQueue);" in diagnostics


def test_homing_start_policy_is_bounded_and_direction_aware():
    policy = _read("firmware/Core/Inc/StepperLimitPolicy.h")
    host_tests = _read("firmware/tests_host/tests/test_stepper_limit_policy.cpp")

    assert "enum class HomeMoveStartKind" in policy
    assert "enum class HomeMoveStartAction" in policy
    assert "classifyHomeMoveStart(" in policy
    assert "movingTowardLimit &&" in policy
    assert "!retryAlreadyUsed" in policy
    assert "HomingTowardBlockedLimitGetsOneReleaseRetry" in host_tests
    assert "HomingDoesNotRetryAwayOrNonLimitStartFailures" in host_tests


def test_every_internal_home_move_consumes_start_status_before_waiting():
    source = _read("firmware/Core/Src/Stepper.cpp")
    home = _function_body(
        source,
        "HomeInterruptionPolicy::Outcome Stepper::home(",
        "bool Stepper::waitUntilDone(",
    )
    release = _function_body(
        source,
        "bool Stepper::_backOffLimitUntilReleased(",
        "void Stepper::_resetMoveLimitState()",
    )

    start_assignment = "result.startStatus = move(direction, steps, freqHz, 0u);"
    assert start_assignment in home
    assert home.index(start_assignment) < home.index("waitUntilDone(timeoutMs, cancelToken)")
    assert "classifyHomeMoveStart(" in home
    assert "HomeMoveStartAction::WaitForMotion" in home
    assert "xEventGroupClearBits(Orchestrator::getDoneEvents(), _doneBit);" in home

    release_assignment = "const DirectMoveStartStatus startStatus =\n        move("
    assert release_assignment in release
    assert release.index(release_assignment) < release.index(
        "waitUntilDone(timeoutMs, cancelToken)"
    )
    assert "startAction != StepperLimitPolicy::HomeMoveStartAction::WaitForMotion" in release


def test_homing_retries_only_toward_phases_and_validates_terminal_state():
    source = _read("firmware/Core/Src/Stepper.cpp")
    home = _function_body(
        source,
        "HomeInterruptionPolicy::Outcome Stepper::home(",
        "bool Stepper::waitUntilDone(",
    )

    assert "HomeMoveStartAction::ReleaseAndRetry" in home
    assert "blockedStartRecoveryCount++" in home
    assert "retryAlreadyUsed = true;" in home
    assert "_backOffLimitUntilReleased(" in home
    assert '"coarse seek"' in home
    assert '"probe"' in home
    assert '"fine seek"' in home
    assert '"final backoff"' in home

    assert "(terminalCompleted && endpointMatches) || terminalLimitAborted" in home
    assert "terminalCompleted && endpointMatches" in home
    assert "canceledWithRestore()" in home


def test_release_moves_require_a_completed_exact_endpoint():
    source = _read("firmware/Core/Src/Stepper.cpp")
    release = _function_body(
        source,
        "bool Stepper::_backOffLimitUntilReleased(",
        "void Stepper::_resetMoveLimitState()",
    )

    assert "terminal.state == DirectMoveState::Completed" in release
    assert "terminal.terminalReason == DirectMoveTerminalReason::Completed" in release
    assert "terminal.endPosition == terminal.targetPosition" in release
    assert "_pos == terminal.targetPosition" in release
    assert "HomeInterruptionPolicy::cancellationRequested(cancelToken)" in release
    assert "move(!_homeTowardLimitDir, stepThisMove, freqHz, 0u)" in release
    assert "StepperLimitPolicy::runReleaseSearch(" in release
    assert "chunkSteps, releaseGuardSteps, shouldMove, canceled, startMove, waitForMove, confirmRelease" in " ".join(release.split())
    assert "_confirmReleasedForNextApproach(cancelToken)" in release


def test_regulator_pre_fine_replay_matches_production_guard_and_failure_path():
    regulator = _read("firmware/Core/Inc/PressureRegulator.h")
    assert re.search(r"\bkHomeBackoffDefault\s*=\s*400[uU]?\s*;", regulator)
    source = _read("firmware/Core/Src/Stepper.cpp")
    home = _function_body(source, "HomeInterruptionPolicy::Outcome Stepper::home(", "bool Stepper::waitUntilDone(")
    assert "StepperLimitPolicy::releaseSearchGuardSteps(releaseChunkSteps)" in home
    assert "releaseGuardSteps = _homeGuardSteps;" in home
    pre_fine = _function_body(home, "Phase::PreFineRelease", "Phase::FineSeek")
    assert 'if (!_backOffLimitUntilReleased(releaseChunkSteps, slowHz, releaseGuardSteps, true, "pre-fine release"' in pre_fine
    assert "return finishOutcome(cancellationRequested() ? Outcome::Canceled : Outcome::Failed);" in pre_fine


def test_regulator_checks_progress_and_stable_final_release_only_on_pressure_axes():
    stepper = _read("firmware/Core/Src/Stepper.cpp")
    home = _function_body(stepper, "HomeInterruptionPolicy::Outcome Stepper::home(", "bool Stepper::waitUntilDone(")
    assert "const bool regulator = _axis == P_AXIS || _axis == R_AXIS;" in home
    assert "regulator && !_sampleLimitLevelStable(false, cancelToken).stable" in home
    assert home.index("Phase::FinalBackoff") < home.index("Reason::SwitchNotReleased")
    assert "checkRegulatorProgress(progress, _lastFreqHz, true)" in stepper
    assert "_directMoveSnapshot.emittedEdges = _directMoveEmittedOffset + done;" in stepper
    assert "_directMoveEmittedOffset + _totalToggles" not in stepper
    assert "TIM_CR1_CEN" in stepper and "TIM_DIER_UIE" in stepper
    regulator = _read("firmware/Core/Src/PressureRegulator.cpp")
    verify = _function_body(regulator, "PressureRegulator::moveAndVerify(", "bool PressureRegulator::resetSyringe(")
    assert verify.index("stationaryResult(") < verify.index("_stepper->moveTo(")
    assert "RegulatorMotion::finiteResult(" in verify
    assert "checkRegulatorProgress(progress, rate, true)" in verify
    assert "checkRegulatorProgress(_driveProgress, _lastRateHz, false)" in regulator
    assert "if (started != Stepper::DirectMoveStartStatus::Started)" in regulator
    assert "RegulatorMotion::Phase::SyringeReset" in regulator
    assert "RegulatorMotion::Phase::VacuumPrep" in regulator


def test_regulator_interlock_guards_queue_waits_and_final_valve_admission():
    source = _read("firmware/Core/Src/Orchestrator.cpp")
    receive = _function_body(source, "BaseType_t Orchestrator::enqueueFromISR(", "void Orchestrator::pauseCurrent(")
    hello = _function_body(receive, "case CMD_HELLO:", "case CMD_GOODBYE:")
    assert "_regulatorFault.hello(" in hello and "_regulatorFault.blocked()" in hello
    assert "_regulatorFault.invalidate()" in _function_body(receive, "case CMD_GOODBYE:", "case CMD_PAUSE:")
    resume = _function_body(receive, "case CMD_RESUME:", "case CMD_RECOVER_REGULATORS:")
    assert resume.count("_resumeRequested = true;") == 1
    assert (
        "if (!_regulatorFault.blocked() && !_vacuumClearRequired && !_clearRequested && "
        "!_shutdownRequested && !_clearing) _resumeRequested = true;"
    ) in " ".join(resume.split())
    assert receive.rindex("_regulatorFault.blocked()") < receive.index("ACK_RESULT_BUSY")
    run = _function_body(source, "void Orchestrator::_run()", "void Orchestrator::executeCommand(")
    assert "_regulatorFault.cleared(clearSettled && !_autonomousHomeFailureRequested, _regulatorClearPending)" in run
    assert "if (!sessionDrain && clearSettled && !_shutdownRequested) _vacuumClearRequired = false;" in run
    assert "_paused = _vacuumClearRequired || sessionDrain || !clearSettled || _regulatorFault.blocked();" in run
    assert run.index("if (_regulatorFault.blocked() || _sessionDrain != SessionDrain::None) continue;") < run.index("executeCommand(cmd)")
    vacuum = _function_body(source, "void Orchestrator::retireVacuumCommandLocked(",
                            "void Orchestrator::retireIfRegulatorsHealthy(")
    assert "o->retireIfRegulatorsHealthy();" in vacuum
    assert source.count("retireIfRegulatorsHealthy();") == 3
    retire = _function_body(source, "void Orchestrator::retireIfRegulatorsHealthy(", "void Orchestrator::performShutdown(")
    assert (
        retire.index("if (!_regulatorFault.blocked())")
        < retire.index("if (_vacuumHomeRequired &&")
        < retire.index("!homeCommandSucceeded(")
        < retire.index("_vacuumHomeRequired = false;")
        < retire.index("retireCurrentCommand(")
    )
    for signature, end in (("waitForBit(", "waitForBits("), ("waitForBits(", "drainAckQueue(")):
        wait = _function_body(source, "bool Orchestrator::" + signature, "Orchestrator::" + end)
        assert "return !_regulatorFault.blocked();" in wait
    printer = _read("firmware/Core/Src/Printer.cpp")
    assert "bool allowStart = !Orchestrator::regulatorBlocked()" in printer
    recovery = _function_body(source, "void Orchestrator::recoverRegulators()", "void Orchestrator::executeCommand(")
    assert "waitForHomesSettled(0)" in recovery and "HAL_GetTick() - started < 30000u" in recovery
    assert recovery.count(".verifiedRecoveryReference()") == 2
    assert "getCommandDepth() == 0" in recovery
    assert "resumeDispense" not in recovery and "resumePressureRegulators" not in recovery
    assert recovery.index("validateSensors(false)") < recovery.index("startRegHomeAsync(")
    assert recovery.index("validateSensors(true)") < recovery.index("finishRecovery(")
    assert "sensor->isSafetyFaultLatched(port)" in recovery
    assert "clearSafetyFault" not in recovery


def test_vacuum_correction_checks_enable_pins_and_timer_admission():
    regulator = _read("firmware/Core/Src/PressureRegulator.cpp")
    loop = _function_body(regulator, "void PressureRegulator::controlLoop()",
                          "uint32_t PressureRegulator::computeRecoveryBoostHz()")
    assert "_stepper->move(" not in loop and "_stepper->enableMotor(" not in loop
    assert "const bool approach = _sensorPort == 1u && sensor->refuelExit().approaching();" in loop
    assert loop.index("approach && vacuumArmInhibitedLocked()") < loop.index("if (inhibit")
    assert loop.count("startControlMove(") == 1
    start = _function_body(regulator, "PressureRegulator::startControlMove(",
                           "bool PressureRegulator::vacuumArmInhibitedLocked()")
    assert (start.index("if (approach)") < start.index("taskENTER_CRITICAL()")
            < start.index("const bool permitted = !vacuumArmInhibitedLocked()")
            < start.index("if (permitted) _stepper->enableMotor()") < start.index("taskEXIT_CRITICAL()")
            < start.index("if (!permitted) return Stepper::DirectMoveStartStatus::VacuumCanceled")
            < start.index("return _stepper->move("))
    assert re.search(r"return _stepper->move\([^;]+, approach\);", start)
    stepper = _read("firmware/Core/Src/Stepper.cpp")
    move = _function_body(stepper, "Stepper::move(bool direction", "Stepper::_moveWithInitialRate(")
    assert "return _moveWithInitialRate(direction, steps, freqHz, accelSteps, 0u, vacuumMove);" in move
    arm = _function_body(stepper, "Stepper::_moveWithInitialRate(", "if (!armed) {")
    assert (arm.index("if (vacuumMove) taskENTER_CRITICAL()")
            < arm.index("pinsAllowed = !vacuumMove || !PressureRegulator::vacuumArmInhibitedLocked()")
            < arm.index("if (pinsAllowed)") < arm.index("HAL_GPIO_WritePin(_dirPort,")
            < arm.index("HAL_GPIO_WritePin(_enPort,") < arm.index("if (vacuumMove) taskEXIT_CRITICAL()")
            < arm.rindex("taskENTER_CRITICAL()")
            < arm.index("vacuumCanceled = admitted && vacuumMove && (!pinsAllowed || PressureRegulator::vacuumArmInhibitedLocked())")
            < arm.index("armed = admitted && !vacuumCanceled && HAL_TIM_Base_Start_IT(")
            < arm.rindex("taskEXIT_CRITICAL()"))


def test_pressure_response_checks_precede_drive_and_cover_both_waiters():
    regulator = _read("firmware/Core/Src/PressureRegulator.cpp")
    loop = regulator.split("void PressureRegulator::controlLoop()", 1)[1]
    assert loop.index("_response.observe(") < loop.index("if (inhibit") < loop.index("startControlMove(dir, requestedHz, approach)")
    assert "_response.afterBoundary(controlSample" in loop
    assert "if (_response.awaitingReturn" in regulator and "Failure::RepeatedHome" in regulator
    assert "pressureFailed(evidence)" in loop
    assert "regulator->continuePressureWait(pressureWait)" in _read("firmware/Core/Src/Orchestrator.cpp")
    printer = _read("firmware/Core/Src/Printer.cpp")
    assert "reg.continuePressureWait(pressureWait)" in printer
    assert "regulator->pressurePathAvailable() && freshPressure(port)" in printer
    sensor = _read("firmware/Core/Src/PressureSensor.cpp")
    assert "regulator->ventCommand().opening(readTick)" in sensor and "regulator->isValveOpen()" in sensor


def test_start_without_a_command_supervises_pressure_without_moving_or_claiming_ready():
    source = _read("firmware/Core/Src/PressureRegulator.cpp")
    assert "_startup.waiting = (targetPressure == _minTarget)" in source
    publish = _function_body(source, "void PressureRegulator::updateRequestedTarget(",
                             "void PressureRegulator::updateTargetTransitionMonitor(")
    assert publish.index("taskENTER_CRITICAL") < publish.index("seedFromMeasurement(nowMs)") < publish.index(
        "_startup.publish(") < publish.index("_response.begin(") < publish.index("taskEXIT_CRITICAL")
    for start, end in (("start(", "pause("), ("pause(", "enterMotionHold(")):
        body = _function_body(source, "PressureRegulator::" + start, "PressureRegulator::" + end)
        assert "_startup.publish" not in body and "_startup.waiting =" not in body
    loop = source.split("void PressureRegulator::controlLoop()", 1)[1]
    assert "const bool waiting = _startup.waiting;" in loop
    assert "!waiting && !safety && inReadyBand" in loop
    assert loop.index("_response.observe(") < loop.index("const bool inhibit = waiting") < loop.index(
        "if (inhibit") < loop.index("xEventGroupSetBits(") < loop.index("startControlMove(dir, requestedHz, approach)")
    assert "_active && !_startup.waiting, _vent.open" in source


def test_dual_trace_starts_refuel_first_and_stops_both_before_restoring_targets():
    source = _read("firmware/Core/Src/Diagnostics.cpp")
    trace = _function_body(source, "auto runPressureTraceCase =", "auto runDualPressureTrace =")
    assert "reg.start(" not in trace and "secondaryReg->start(" not in trace
    assert trace.index("*secondaryReg, secTarget, true,") < trace.index("waitBitsWithTimeout(") < trace.index(
        "reg, targetRaw, secondaryReadyOk,") < trace.index("printer->enqueueWithTimeout(")
    assert "secondaryReadyOk && readyOk && permitted()" in trace
    assert trace.index("reg.pause();") < trace.index("reg.restoreTraceTarget(")
    assert trace.index("secondaryReg->pause();") < trace.index("reg.restoreTraceTarget(")
    assert trace.index("secondaryReg->pause();") < trace.index("secondaryReg->restoreTraceTarget(")
    assert "orchestrator._pressureSessionLease.live(" in trace and "fault.reason" in trace


def test_homing_waits_for_a_terminal_move_not_only_zero_remaining_toggles():
    source = _read("firmware/Core/Src/Stepper.cpp")
    wait = _function_body(
        source,
        "bool Stepper::waitUntilDone(",
        "Stepper::LimitStableSample Stepper::_sampleLimitStable(",
    )

    assert "if ((result & _doneBit) != 0u)" in wait
    assert "const DirectMoveSnapshot snapshot = getLastDirectMoveSnapshot();" in wait
    assert "snapshot.state == DirectMoveState::Completed" in wait
    assert "terminal && _togglesRemaining == 0u" in wait
    assert "if (_togglesRemaining == 0u)" not in wait
    assert "while (_togglesRemaining != 0u)" not in wait


def test_full_hil_home_gate_reports_start_and_terminal_diagnostics():
    diagnostics = _read("firmware/Core/Src/Diagnostics.cpp")
    home_gate_start = diagnostics.index('"motion_home_cycle_full"', 1000)
    home_gate = diagnostics[home_gate_start:]

    assert "getLastHomeDiagnosticSnapshot()" in home_gate
    assert '"x_pos=%ld;x_phase=%u;x_out=%u;x_start=%u;x_rec=%lu;x_fail=%lu;x_to=%lu;"' in home_gate
    assert '"y_pos=%ld;y_phase=%u;y_out=%u;y_start=%u;y_rec=%lu;y_fail=%lu;y_to=%lu"' in home_gate


def test_x_motion_timer_is_not_started_during_peripheral_initialization():
    main = _read("firmware/Core/Src/main.c")
    tim2_init = _function_body(
        main,
        "static void MX_TIM2_Init(void)\n{",
        "static void MX_TIM3_Init(void)",
    )

    assert "HAL_TIM_Base_Init(&htim2)" in tim2_init
    assert "HAL_TIM_Base_Start_IT(&htim2)" not in tim2_init
    assert "__HAL_TIM_ENABLE_IT(&htim2" not in tim2_init


def test_rejected_start_restores_live_target_but_keeps_forensic_target():
    source = _read("firmware/Core/Src/Stepper.cpp")
    reject_start = source.index(
        "StepperLimitPolicy::DirectStartDecision::RejectAssertedTowardLimit"
    )
    reject_end = source.index(
        "return DirectMoveStartStatus::LimitBlocked;", reject_start
    )
    reject = source[reject_start:reject_end]

    snapshot_target = source.rfind(
        "_directMoveSnapshot.targetPosition = _targetPos;", 0, reject_start
    )
    assert snapshot_target >= 0
    assert "_targetPos = _pos;" in reject
