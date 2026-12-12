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


def test_driver0_irq_and_step_timer_hold_the_actual_z_bridge_and_share_the_queue_fault():
    module = "Driver1Y.cpp"
    irq = body(module, 'extern "C" void EXTI1_IRQHandler(void) {\n    if (EXTI->PR')
    assert irq.index("zProof.observe(true)") < irq.index("EXTI->PR = GPIO_PIN_1")
    assert "GPIO_PIN_1" in body(module, "bool zSignal()")
    edge = body(module, "bool ZProof_Edge()")
    assert edge.index("__disable_irq()") < edge.index("zProof.edge(zSignal()") < edge.index("__set_PRIMASK")
    assert "HAL_GPIO_TogglePin(GPIOF, GPIO_PIN_13)" in edge
    assert "GPIO_PIN_14" in body(module, "bool zHolding()")
    tick = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert "_axis == Z_AXIS && Driver1Y_Faulted()" in tick
    assert "if (!ZProof_Edge()) return;" in tick
    assert "disableMotor" not in body("Stepper.cpp", "void Stepper::stop()")
    assert "Phase::Fault) return true" in body(module, "bool Driver1Y_Faulted()")


def test_normal_gantry_arms_all_diags_and_stops_z_without_lowering_step():
    source = (SRC / "Driver1Y.cpp").read_text()
    assert 'extern "C" void EXTI1_IRQHandler(void) { xDiagIrq(); }' in source
    assert "gpio.Pin |= GPIO_PIN_1;" in body("Driver1Y.cpp", "void Driver1Y_Init()")
    assert "GantryUart::sources(GPIOE->IDR, GPIOG->IDR, EXTI->PR)" in body("Driver1Y.cpp", "void observeXDiag()")
    check = body("Driver1Y.cpp", "bool GantryGuard_Verify()")
    assert "xRouteReady()" in check and "GantryUart::idle()" in check
    assert "transfers == armedTransfers" in check and "interrupts == armedInterrupts" in check
    tick = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert "LC_Z_PROOF || LC_GANTRY_STALLGUARD" in tick
    assert "[&] { stop(); }, [] {}" in tick
    assert tick.index("if (!Driver1Y_Ready())") < tick.index("HAL_GPIO_TogglePin(_stepPort, _stepPin)")
    assert "GPIO_PIN_14" not in body("Driver1Y.cpp", "void inhibitXY()")
    queue = (SRC / "Orchestrator.cpp").read_text(encoding="utf-8")
    start = queue.index("const bool usesZ = cmd.cmd == CMD_HOME_Z")
    assert queue.index("GantryGuard_Prepare()", start) < queue.index("xQueueReceive(_cmdQueue", start)
    runner = (SRC / "Diagnostics.cpp").read_text(encoding="utf-8")
    assert runner.index("!GantryGuard_Prepare()") < runner.index("_motionSessionLease.beginService")
    assert "sg_clear_%u" in runner and "sg_fault_%u" in runner


def test_driver1_exti_cuts_actual_xy_enables_preserving_y_home_and_other_exti():
    vector = body("stm32f4xx_it.c", "void EXTI15_10_IRQHandler(void)")
    assert "Driver1Y_DiagIRQ();" in vector
    assert "HAL_GPIO_EXTI_IRQHandler(GPIO_PIN_14);" in vector
    irq = body("Driver1Y.cpp", "void Driver1Y_DiagIRQ()")
    assert irq.index("interlock.trip(inhibitXY)") < irq.index("__HAL_GPIO_EXTI_CLEAR_IT(GPIO_PIN_15)")
    cut = body("Driver1Y.cpp", "void inhibitXY()")
    assert {"GPIOF->BSRR = GPIO_PIN_15;", "GPIOG->BSRR = GPIO_PIN_5;",
            "GPIOA->BSRR = GPIO_PIN_0;"} <= {line.split("//")[0].strip() for line in cut.splitlines()}
    y = body("Stepper.cpp", 'extern "C" void MX_STEPPERY_Init(void)')
    assert "&htim7" in y and "s2.attachLimitSwitch(GPIOG, GPIO_PIN_9);" in y


def test_dual_x_side_vector_and_timer_share_the_same_physical_interlock():
    for irq in ("EXTI2_IRQHandler", "EXTI3_IRQHandler"):
        assert "xDiagIrq()" in body("Driver1Y.cpp", f'extern "C" void {irq}(void)')
    handler = body("Driver1Y.cpp", "void xDiagIrq()")
    assert handler.index("observeXDiag()") < handler.index("EXTI->PR = pending")
    observe = body("Driver1Y.cpp", "void observeXDiag()")
    assert "DualX::sources(GPIOE->IDR, EXTI->PR)" in observe
    assert "xTrip = mask; inhibitXY();" in observe
    assert "observeXDiag()" in body("Driver1Y.cpp", "bool Driver1Y_Ready()")
    assert "Driver1Y_RecordStoppedEdges(DRIVER_DIRECT_X" in body("Stepper.cpp", "void Stepper::_stepTick()")
    source = (SRC / "Driver1Y.cpp").read_text()
    assert "rightPad{GPIOD, 3}, leftPad{GPIOE, 6}" in source
    assert "constexpr uint8_t leftAddress = 1;" in source
    writer = body("TMC2208Driver.cpp", "bool sendOnPrintSocket(")
    assert "if (disabled)" in writer and "DualX::transmit2208(line, packet, bitCycles)" in writer
    assert "GPIOF->BSRR" in body("TMC2208Driver.cpp", "struct SharedPdn")


def test_native_pins_and_shared_timer_do_not_leave_an_idle_irq_or_usart6_transmitter():
    source = (SRC / "Driver1Y.cpp").read_text()
    assert "rightPad{GPIOC, 6}, leftPad{GPIOC, 7}" in source
    assert "constexpr uint8_t leftAddress = 0;" in source
    assert "zPad{GPIOC, 4}" in source and "yPad{GPIOD, 11}" in source
    setup = body("Driver1Y.cpp", "void Driver1Y_Init()")
    assert "native.Pin = GPIO_PIN_4 | GPIO_PIN_6 | GPIO_PIN_7;" in setup
    assert "native.Mode = GPIO_MODE_INPUT;" in setup
    init = body("main.c", "static void MX_USART6_UART_Init(void)\n{")
    assert init.index("#if LC_GANTRY_UART") < init.index("return;") < init.index("HAL_UART_Init")
    assert "GantryUart::irq();" in body("Driver1Y.cpp", "void TIM1_TRG_COM_TIM11_IRQHandler(")
    timer = (SRC.parent / "Inc" / "TmcFrameTimer.h").read_text()
    bus = (SRC.parent / "Inc" / "GantryUart.h").read_text()
    assert bus.index("if (available) owner = &line") < bus.index("ok = operation()") < bus.index("owner = nullptr;", bus.index("ok = operation()"))
    assert "waitMinimum(*this, cycles, [] { vTaskDelay(1); })" in bus
    assert timer.index("NVIC_DisableIRQ(uartIRQ)") < timer.index("NVIC_ClearPendingIRQ(uartIRQ)") < timer.index("__HAL_RCC_TIM11_CLK_DISABLE()")
    assert "if (_axis != X_AXIS && _axis != Y_AXIS) return true;" in body("Stepper.cpp", "bool Stepper::_driver1BlocksStart()")


def test_shared_setup_uses_boot_driver_and_all_installed_enable_inputs_before_x():
    gpio = body("Driver1Y.cpp", "bool installedBridgesDisabled()")
    for port, pins in (("a", "GPIO_PIN_0"), ("f", "GPIO_PIN_14 | GPIO_PIN_15 | GPIO_PIN_1"),
                       ("g", "GPIO_PIN_5 | GPIO_PIN_2")):
        assert f"uint32_t {port} = {pins};" in gpio
        assert f"(GPIO{port.upper()}->IDR & GPIO{port.upper()}->ODR & {port}) == {port}" in gpio
    setup = body("Driver1Y.cpp", "void Driver1Y_PrepareShared()")
    assert "shared.apply(TMC2208Driver::instance()" in setup
    assert "Driver1Y_Ready() && installedBridgesDisabled()" in setup
    assert "interlock.failSharedSetup()" in setup
    run = body("Orchestrator.cpp", "void Orchestrator::_run()")
    assert run.index("Driver1Y_Prepare();") < run.index("if (usesX && !Driver1Y_SharedReady())")
    assert run.index("Driver1Y_PrepareShared();") < run.index("xQueueReceive(_cmdQueue, &cmd")
    x_commands = run.split("const bool usesX =")[1].split(";")[0]
    assert "cmd.cmd == CMD_MOVE_Y" not in x_commands
    assert "cmd.cmd == CMD_ABS_XY" in x_commands and "cmd.cmd == CMD_HOME_XY" in x_commands
    enable = body("Stepper.cpp", "bool Stepper::_driver1BlocksStart()")
    assert "if (Driver1Y_SharedSending()) return true;" in enable
    assert "!Driver1Y_Ready() || !Driver1Y_SharedReady()" in enable


def test_timer_witness_is_written_by_the_terminal_motion_path_and_logged_in_task_context():
    step = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert step.index("stopDirectIfBlocked") < step.index("Driver1Y_RecordStoppedEdges(DRIVER1_DIRECT_Y")
    coord = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert coord.index("if (driver1Tripped)") < coord.index("const uint32_t stopY") < coord.index("Driver1Y::trippedXyTick")
    assert coord.index("if (status == CoordinatedXyExecutor::TickStatus::Faulted)") < coord.index("Driver1Y_RecordStoppedEdges(DRIVER1_COORD_XY, stopX, stopY)")
    record = body("Driver1Y.cpp", "void Driver1Y_RecordStoppedEdges(")
    assert "path == activePath && moveSeq && !stoppedSeq" in record and "interlock.diagTripped()" in record
    assert "Logger" not in record
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert dispatch.index("serviceDriver1Fault()") < dispatch.index("Driver1Y_BeginMoveWitness") < dispatch.index("switch(cmd.cmd)")
    assert "Driver1Y_LogStoppedEdges()" in body("Orchestrator.cpp", "bool Orchestrator::serviceDriver1Fault()")


def test_both_ordinary_timer_paths_apply_the_tested_stop_before_emitting_steps():
    step = body("Stepper.cpp", "void Stepper::_stepTick()")
    assert step.index("stopDirectIfBlocked") < step.index("HAL_GPIO_TogglePin(")
    assert "stop();" in step and "_writeCoordinatedStep(false)" in step
    coord = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert "const bool driver1Tripped = !Driver1Y_Ready();" in coord
    assert coord.index("Driver1Y::trippedXyTick") < coord.index("_writeCoordinatedStep(true)")
    assert "CoordinatedXyExecutor::onTimerUpdate(" in coord
    enable = body("Stepper.cpp", "void Stepper::enableMotor()")
    assert enable.index("taskENTER_CRITICAL()") < enable.index("_driver1BlocksStart()") < enable.index("GPIO_PIN_RESET")
    assert enable.rindex("taskEXIT_CRITICAL()") > enable.rindex("GPIO_PIN_RESET")


def test_queued_and_dequeued_normal_commands_and_clear_resume_reconnect():
    enqueue = body("Orchestrator.cpp", "BaseType_t Orchestrator::enqueueFromISR(")
    assert enqueue.index("bool blocked = _gantryMotionFailureLatched || Driver1Y_Faulted()") < enqueue.index("if (blocked)") < enqueue.index("xQueueSendFromISR(_cmdQueue")
    assert "Driver1Y_SearchRetired(_lastExecutedCmdNum, _lastRetiredCmdNum, blocked)" in enqueue
    assert "_paused = _gantryMotionFailureLatched || Driver1Y_Faulted()" in enqueue
    run = body("Orchestrator.cpp", "void Orchestrator::_run()")
    assert run.index("xQueueReceive(_cmdQueue") < run.index("executeCommand(cmd)")
    assert "serviceDriver1Marker(marker)" in run
    assert run.index("xQueueReceive(_cmdQueue, &cmd") < run.index("serviceDriver1Marker(cmd)") < run.index("_inFlight = cmd")
    assert "_paused = !clearSettled || Driver1Y_Faulted()" in run
    assert "if (_gantryMotionFailureLatched || Driver1Y_Faulted())" in run
    dispatch = body("Orchestrator.cpp", "void Orchestrator::executeCommand(")
    assert dispatch.index("if (serviceDriver1Fault()) return") < dispatch.index("_hasInFlightCommand = true")
    service = body("Orchestrator.cpp", "bool Orchestrator::serviceDriver1Fault()")
    assert "blockFaultedDispatch(Driver1Y_Faulted()" in service and "latchGantryMotionFailure(context)" in service
    latch = body("Orchestrator.cpp", "void Orchestrator::latchGantryMotionFailure(")
    assert "xQueueReset(_cmdQueue)" in latch and "retireFailedAcceptedCommands" in latch
    clear = body("Orchestrator.cpp", "void Orchestrator::clearGantryMotionFailure()")
    assert "_gantryMotionFailureLatched = Driver1Y_Faulted()" in clear
    retire = body("Orchestrator.cpp", "void Orchestrator::retireCompletedCommand()")
    assert retire.index("if (!Driver1Y_Faulted())") < retire.index("retireCurrentCommand(")


def test_frame_override_is_one_shot_and_only_consumes_the_selected_axis_on_the_coordinated_timer():
    start = body("Gantry.cpp", "CoordinatedStartStatus Gantry::startCoordinatedXY(")
    assert start.index("if (!Driver1Y_FrameSpeedAllowed(plan.masterRateHz))") < start.index("_tryReserveCoordinated()")
    assert "needsFrameGuard = yMove.target < 0" in start
    assert "(Driver1Y_XSearchActive() && xMove.target < 0)" in start
    assert start.index("needsFrameGuard && !Driver1Y_ArmFrame") < start.index("_prepareCoordinatedAxis(")
    arm = body("Driver1Y.cpp", "bool Driver1Y_ArmFrame(")
    assert all(s in arm for s in ("frameSession", "frame.nextSetup == 7", "homed", "moveSeq == 6", "taskENTER_CRITICAL()"))
    tick = body("Gantry.cpp", "bool Gantry::_handleCoordinatedTim2BodyFromIsr()")
    assert tick.index("_takeConfirmedLimitFromIsr()") < tick.index("Driver1Y_FrameTick") < tick.index("CoordinatedXyExecutor::onTimerUpdate")
    assert "xLimitConfirmed, yLimitConfirmed)) xLimitConfirmed = false" in tick
    assert "yLimitConfirmed, xLimitConfirmed)) yLimitConfirmed = false" in tick
    assert tick.index("if (Driver1Y_XSearchActive())") < tick.index("xLimitConfirmed, yLimitConfirmed))")
    assert tick.index("_writeCoordinatedStep(false)") < tick.index("Driver1Y_FrameEdgeEmitted(")
    assert "Driver1Y_FrameTick" not in body("Stepper.cpp", "void Stepper::_stepTick()")
    assert "Driver1Y_SearchOwned() ? feedHz : 0u" in body("Gantry.cpp", "CoordinatedStartStatus Gantry::moveTo(")
    assert "inhibitXY();" in body("Driver1Y.cpp", "static void failFrame(")
    control = body("Orchestrator.cpp", "BaseType_t Orchestrator::enqueueFromISR(")
    assert all(name in control.split("Driver1Y_CancelFrameSession();")[0] for name in
               ("CMD_HELLO", "CMD_GOODBYE", "CMD_PAUSE", "CMD_CLEAR"))
    assert "Driver1Y_EndFrame();" in body("Gantry.cpp", "void Gantry::_pauseCoordinatedTask()")
