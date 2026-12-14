"""Check the STM32/RTOS bindings not linked into the native motion-policy tests."""
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / "firmware" / "Core" / "Src"


def body(file, signature):
    source = (SRC / file).read_text(encoding="utf-8")
    start = source.index("{", source.index(signature))
    depth = 1
    for end in range(start + 1, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if not depth:
            return source[start + 1:end]
    raise AssertionError(f"Unterminated {signature}")


def test_native_pins_and_shared_timer_do_not_leave_an_idle_irq_or_usart6_transmitter():
    source = (SRC / "MotorGuard.cpp").read_text()
    assert "rightPad{GPIOC, 6}, leftPad{GPIOC, 7}" in source
    assert "printPad{GPIOF, 2}, refuelPad{GPIOE, 4}" in source
    assert "zPad{GPIOC, 4}" in source and "yPad{GPIOD, 11}" in source
    setup = body("MotorGuard.cpp", "void MotorGuard_Init()")
    assert "native.Pin = GPIO_PIN_4 | GPIO_PIN_6 | GPIO_PIN_7;" in setup
    assert "native.Mode = GPIO_MODE_INPUT;" in setup
    init = body("main.c", "static void MX_USART6_UART_Init(void)\n{")
    assert init.index("#if LC_SIX_DRIVER_UART") < init.index("return;") < init.index("HAL_UART_Init")
    assert "MotorUart::irq();" in body("MotorGuard.cpp", "void TIM1_TRG_COM_TIM11_IRQHandler(")
    timer = (SRC.parent / "Inc" / "TmcFrameTimer.h").read_text()
    bus = (SRC.parent / "Inc" / "MotorUart.h").read_text()
    assert bus.index("if (available) owner = &line") < bus.index("ok = operation()") < bus.index("owner = nullptr;", bus.index("ok = operation()"))
    assert "waitMinimum(*this, cycles, [] { vTaskDelay(1); })" in bus
    assert timer.index("NVIC_DisableIRQ(uartIRQ)") < timer.index("NVIC_ClearPendingIRQ(uartIRQ)") < timer.index("__HAL_RCC_TIM11_CLK_DISABLE()")


def test_timer_witness_is_written_by_the_terminal_motion_path_and_logged_in_task_context():
    step = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert step.index("stopDirectIfBlocked") < step.index("MotorGuard_RecordStoppedEdges(MOTOR_DIRECT_Y")
    coord = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert coord.index("if (motorGuardTripped)") < coord.index("const uint32_t stopY") < coord.index("MotorGuard::trippedXyTick")
    assert coord.index("if (status == CoordinatedXyExecutor::TickStatus::Faulted)") < coord.index("MotorGuard_RecordStoppedEdges(MOTOR_COORD_XY, stopX, stopY)")
    record = body("MotorGuard.cpp", "void MotorGuard_RecordStoppedEdges(")
    assert "path == activePath && moveSeq && !stoppedSeq" in record and "interlock.diagTripped()" in record
    assert "Logger" not in record
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert dispatch.index("serviceMotorGuardFault()") < dispatch.index("MotorGuard_BeginMoveWitness") < dispatch.index("switch(cmd.cmd)")
    assert "MotorGuard_LogStoppedEdges()" in body("Orchestrator.cpp", "bool Orchestrator::serviceMotorGuardFault()")


def test_both_ordinary_timer_paths_apply_the_tested_stop_before_emitting_steps():
    step = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert step.index("stopDirectIfBlocked") < step.index("HAL_GPIO_TogglePin(")
    assert "stop();" in step and "_writeCoordinatedStep(false)" in step
    coord = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert "const bool motorGuardTripped = !MotorGuard_Ready();" in coord
    assert coord.index("MotorGuard::trippedXyTick") < coord.index("_writeCoordinatedStep(true)")
    assert "CoordinatedXyExecutor::onTimerUpdate(" in coord
    enable = body("Stepper.cpp", "void Stepper::enableMotor()")
    assert enable.index("taskENTER_CRITICAL()") < enable.index("_motorGuardBlocksStart()") < enable.index("GPIO_PIN_RESET")
    assert enable.rindex("taskEXIT_CRITICAL()") > enable.rindex("GPIO_PIN_RESET")


def test_queued_and_dequeued_normal_commands_and_clear_resume_reconnect():
    enqueue = body("Orchestrator.cpp", "BaseType_t Orchestrator::enqueueFromISR(")
    assert enqueue.index("_gantryMotionFailureLatched || MotorGuard_Faulted()") < enqueue.index("xQueueSendFromISR(_cmdQueue")
    assert "_paused = _gantryMotionFailureLatched || MotorGuard_Faulted()" in enqueue
    run = body("Orchestrator.cpp", "void Orchestrator::_run()")
    assert run.index("xQueueReceive(_cmdQueue") < run.index("executeCommand(cmd)")
    assert "_paused = !clearSettled || MotorGuard_Faulted()" in run
    assert "if (_gantryMotionFailureLatched || MotorGuard_Faulted())" in run
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert dispatch.index("if (serviceMotorGuardFault()) return") < dispatch.index("_hasInFlightCommand = true")
    service = body("Orchestrator.cpp", "bool Orchestrator::serviceMotorGuardFault()")
    assert "blockFaultedDispatch(MotorGuard_Faulted()" in service and "latchGantryMotionFailure(context)" in service
    latch = body("Orchestrator.cpp", "void Orchestrator::latchGantryMotionFailure(")
    assert "xQueueReset(_cmdQueue)" in latch and "retireFailedAcceptedCommands" in latch
    clear = body("Orchestrator.cpp", "void Orchestrator::clearGantryMotionFailure()")
    assert "_gantryMotionFailureLatched = MotorGuard_Faulted()" in clear
    retire = body("Orchestrator.cpp", "void Orchestrator::retireCompletedCommand()")
    assert retire.index("if (!MotorGuard_Faulted())") < retire.index("retireCurrentCommand(")



def test_pending_or_high_diag_always_stops_both_x_y_and_regulators_but_holds_z():
    source = (SRC / "MotorGuard.cpp").read_text()
    for pin in (1, 2, 3):
        assert "portEDiagIrq()" in body("MotorGuard.cpp", f"void EXTI{pin}_IRQHandler(void)")
    assert "observeDiag()" in body("MotorGuard.cpp", "void portEDiagIrq()")
    assert "observeDiag()" in body("MotorGuard.cpp", "void MotorGuard_DiagIRQ()")
    irq = body("MotorGuard.cpp", "void observeDiag()")
    assert "MotorUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR)" in irq
    assert "interlock.trip" in irq and "inhibitHorizontalAndRegulators()" in irq
    assert "observeDiag()" in body("MotorGuard.cpp", "bool MotorGuard_Ready()")
    inhibit = body("MotorGuard.cpp", "void inhibitHorizontalAndRegulators()")
    for port, bit in (("A", 0), ("G", 5), ("F", 15), ("G", 2), ("F", 1)):
        assert f"GPIO{port}->BSRR = GPIO_PIN_{bit};" in inhibit
    assert "GPIO_PIN_14" not in inhibit
    assert "GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3 | GPIO_PIN_15" in source
    tick = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert "MotorGuard_RecordStoppedEdges(MOTOR_DIRECT_X" in tick
    assert tick.index("_axis == Z_AXIS") < tick.index("stopDirectIfBlocked(true") < tick.index("[] {}")
    assert "disableMotor" not in body("Stepper.cpp", "void Stepper::stop()")
    assert "GPIO_PIN_9" in body("Stepper.cpp", 'extern "C" void MX_STEPPERY_Init(void)')


def test_only_an_idle_disabled_system_can_begin_motor_io():
    check = body("MotorGuard.cpp", "static bool checkout()")
    assert check.index("installedBridgesDisabled()") < check.index("SixDriver::checkout(")
    assert "&z, &bus, &r, &l, &print, &refuel" in check
    assert check.count(", 0, configurationGuard)") == 6
    assert "installedBridgesDisabled()" in body("MotorGuard.cpp", "const char *configurationGuard(")
    verify = body("MotorGuard.cpp", "bool MotorGuard_Verify()")
    for evidence in ("routeReady()", "MotorUart::idle()", "transfers == armedTransfers",
                     "interrupts == armedInterrupts", "interlock.failVerification()"):
        assert evidence in verify
    run = body("Orchestrator.cpp", "void Orchestrator::_run()")
    assert run.index("xQueuePeek(_cmdQueue, &cmd") < run.index("SixDriver_OpenApplication()") < run.index("xQueueReceive(_cmdQueue, &cmd")
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert dispatch.index("MotorGuard_Verify()") < dispatch.index("switch(cmd.cmd)")
    assert "SixDriver_DisableApplication()" in dispatch
    assert "SixDriver_DisableApplication()" in body("Orchestrator.cpp", "void Orchestrator::performShutdown(")
    assert "MotorGuard_RegulatorFault()" in (SRC / "PressureRegulator.cpp").read_text(encoding="utf-8")
    assert "MotorGuard_Ready()" in body("Printer.cpp", "bool Printer::startPressurePulses(")


def test_native_app_and_qualification_are_separate_and_retain_limits():
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert "#if LC_LEASED_DRIVERS" in dispatch and "cmd.cmd != CMD_SELFTEST_START" in dispatch
    gate = body("Stepper.cpp", "bool Stepper::_motorGuardBlocksStart()")
    for term in ("SixDriver_Allows(regulator)", "MotorGuard_Ready()", "pressureSessionLive()", "motionSessionLive()"):
        assert term in gate
    start = body("Gantry.cpp", "CoordinatedStartStatus Gantry::startCoordinatedXY(")
    assert "xMove.target < 0 || yMove.target < 0" in start
    timer = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert timer.count("_takeConfirmedLimitFromIsr()") == 2
    assert "FrameTick" not in timer
    for name in ("Gantry.cpp", "Orchestrator.cpp", "MotorGuard.cpp"):
        source = (SRC / name).read_text(encoding="utf-8")
        assert "SearchOwned" not in source and "ArmFrame" not in source


def test_queued_valves_require_current_timer_evidence_before_completion():
    low = body("Printer.cpp", "bool startValveTimer(")
    assert low.index("TIM_EGR_UG") < low.index("TIM_FLAG_UPDATE") < low.index("TIM_SR_UIF") < low.index("HAL_TIM_PWM_Start")
    pulse = body("Printer.cpp", "bool Printer::pulseNormal(")
    assert pulse.index("valveTimersIdle()") < pulse.index("configureTimerPrint()") < pulse.index("startPressurePulses(")
    launch = body("Printer.cpp", "bool Printer::startPressurePulses(")
    assert launch.index("isCommandCancelled(") < launch.index("startEligiblePressurePulses(") < launch.index("_pairedClock.started(TIM5->CNT)")
    assert "if (started && requireReady)" in launch
    task = body("Printer.cpp", "void Printer::taskLoop()")
    assert task.index("waitForWindow(spacingUs, !print)") < task.index("reg.beginDispenseQuiet(")
    assert task.index("reg.beginDispenseQuiet(") < task.index("waitForWindow(spacingUs, false)") < task.index("pulsePrint(true, row)")
    assert task.index("scheduleFlashIn(") < task.index("finishQueuedPulse(_htimPrint)") < task.index("finishQueuedPulse(_htimRefuel)")
    assert task.index("waitForWindow(0u, false)") < task.index("TIM_SR_UIF") < task.index(".completed = done")
    assert task.index("finishQueuedPulse(_htimRefuel)") < task.index("_totalDispensed++")
    assert task.index("MotorGuard_ValveTimerFault()") < task.rindex("xEventGroupSetBits(")
    assert "interlock.failVerification()" in body("MotorGuard.cpp", "void pressureHardwareFault(")
    assert "inhibitHorizontalAndRegulators()" in body("MotorGuard.cpp", "void pressureHardwareFault(")
