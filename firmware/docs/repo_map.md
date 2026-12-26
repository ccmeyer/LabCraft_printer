# Firmware Repo Map

This document maps the `firmware/` directory, startup/runtime entry points, major subsystems, and build/test boundaries.

## SAFE after a retained regulator fault

Production and its Pressure variants can answer one plain SAFE request on
a boot that loaded a valid retained fault. `Comm.cpp` marks only the
collector's exact HELLO and selector-free START shapes. The normal decoder
and wire protocol are unchanged. `SelfTestCommandPolicy::RetainedSafe`
matches the run ID, rejects interleaved work and constructs a fresh
`DiagnosticsRequest` with no FULL, trace, custom or selector options.
Developer keeps its original refusal.

`Orchestrator::runRetainedSafe` runs on the paused task after the ACK and
fault handling. Admission requires idle regulators, printer and home workers,
no imaging task, no competing fault or recovery and an empty command queue.
The SAFE queue check observes its depth while blocked. No work item is
queued, retired or resumed. No fault, clear receipt or homing permission
is modified by SAFE. The normal GOODBYE shutdown remains separate.
Another command cancels a pending check or requests abort while it runs.
Only the negotiated app recovery can release the latch after a settled
CLEAR and verified homing of both regulators. See the
[fixture procedure](../../docs/pi_development_workflow_plan.md#retained-print-limit-recovery-on-lc-001).

## 1) Firmware Directory Structure

- `firmware/Core/Inc/`
  - Project headers (application modules and Cube-generated config headers).
  - Examples: `main.h`, `stm32f4xx_hal_conf.h`, `stm32f4xx_it.h`, `FreeRTOSConfig.h`, `Comm.h`, `Orchestrator.h`, `Stepper.h`, `PressureRegulator.h`, `PressureSensor.h`, `Printer.h`.
- `firmware/Core/Src/`
  - Main application/Cube startup source + module implementations.
  - Key files: `main.c`, `freertos.c`, `stm32f4xx_it.c`, `system_stm32f4xx.c`, `stm32f4xx_hal_msp.c`, plus C++ modules (`Comm.cpp`, `Orchestrator.cpp`, `Stepper.cpp`, `Printer.cpp`, `Pressure*.cpp`, etc.).
- `firmware/Core/Startup/`
  - Startup assembly: `startup_stm32f446zetx.s`.
- `firmware/Drivers/`
  - MCU vendor/device support:
  - `Drivers/CMSIS/`
  - `Drivers/STM32F4xx_HAL_Driver/`
- `firmware/Middlewares/`
  - `Middlewares/Third_Party/FreeRTOS/`
  - `Middlewares/ST/STM32_USB_Device_Library/`
- `firmware/tests_host/`
  - `task_transitions.cmake` selects production control flow for the host-only
    `tests/test_task_transitions.cpp.in` fixture. CMake stops if a section
    boundary disappears. Queue delivery, task timing and physical outputs
    are simulated. No new self-test selector or target sequence is installed.
  - Host unit test harness (CMake + CppUTest).
  - Files: `tests_host/CMakeLists.txt`, `tests_host/main.cpp`, `tests_host/tests/test_smoke.cpp`.
- `firmware/third_party/cpputest/`
  - CppUTest framework used by `tests_host`.
- `firmware/scripts/`
  - `run_fw_checks.ps1`, `run_fw_unit_tests.ps1`, `build_firmware_headless.ps1`.
  - `check_firmware_resources.py` checks the Production listing and binary, task allocations, fixed stack frames and timer callbacks offline. `Core/Inc/FaultLine.h` provides bounded messages for small task stacks.
  - `run_fw_hil_windows.ps1` (Windows launcher for Pi flash + selftest + report pullback).
- `firmware/artifacts/`
  - Intended firmware binary output location.
- Build/IDE metadata present in-tree:
  - `.project`, `.cproject`, `.mxproject`, `.ioc`, `.settings/`, `.metadata/`, `Debug/`, `Debug_Legacy/`.

## 2) Runtime Entry Points and Forever Loops

### Boot/system init

- Reset vector/startup: `firmware/Core/Startup/startup_stm32f446zetx.s`.
- System clock and CMSIS init support: `firmware/Core/Src/system_stm32f4xx.c`.
- Main entry: `firmware/Core/Src/main.c`
  - `int main(void)`
  - `SystemClock_Config(void)`
  - Peripheral init sequence (`MX_GPIO_Init`, `MX_DMA_Init`, `MX_USART*_Init`, `MX_TIM*_Init`, etc.)
  - Module init calls (`MX_LED_Init`, `MX_GRIPPER_Init`, `MX_PRINTER_Init`, `MX_FLASH_Init`, `MX_ORCH_Init`, `MX_LOGGER_Init`, `MX_TMC2208_Init`, `MX_LEDSTRIP_Init`)
  - Creates default RTOS thread: `StartDefaultTask`
  - Starts scheduler: `osKernelStart()`

### Scheduler handoff / superloop

- After `osKernelStart()`, `main.c` has `while (1)` fallback (should not execute during normal RTOS operation).
- `StartDefaultTask(void const * argument)` in `main.c` performs runtime bring-up and then loops forever:
  - Starts heartbeat and pressure sensor stack (`MX_HEARTBEAT_Start`, `MX_PS_Init`)
  - Initializes motion/pressure regulators (`MX_GANTRY_Init`, `MX_STEPPERP_Init`, `MX_PRESSURE_REGP_Init`, optional R channel)
  - Starts comms task (`MX_COMM_Init(&huart2)`)
  - `for(;;) { osDelay(1); }`

### FreeRTOS support hooks

- `firmware/Core/Src/freertos.c`
  - Static allocation hooks: `vApplicationGetIdleTaskMemory`, `vApplicationGetTimerTaskMemory`
  - Periodic runtime statistics and their former TIM5 hooks are disabled. TIM5 is reserved instead for the continuously running 1 MHz X/Y motion-limit debounce service. `configUSE_TRACE_FACILITY` remains enabled only for explicitly invoked diagnostics such as the SAFE RTOS memory-headroom self-test.

### ISR/callback entry points

- Central IRQ file: `firmware/Core/Src/stm32f4xx_it.c`
  - EXTI handlers: `EXTI9_5_IRQHandler`, `EXTI15_10_IRQHandler`
  - Timer IRQ handlers: `TIM1_BRK_TIM9_IRQHandler`, `TIM1_UP_TIM10_IRQHandler`, `TIM2_IRQHandler`, the user-block `TIM5_IRQHandler`, `TIM3_IRQHandler`, `TIM4_IRQHandler`, `TIM6_DAC_IRQHandler`, `TIM7_IRQHandler`, `TIM8_*`, etc.
  - UART IRQ handlers: `USART1_IRQHandler`, `USART2_IRQHandler`
  - DMA IRQ handler: `DMA2_Stream7_IRQHandler`
- HAL callback fan-out in `firmware/Core/Src/main.c`
  - `HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)` -> `MX_FLASH_TriggerCallback` or limit/home handlers (`MX_ATTACH_LIMIT`, `MX_REG_INNER_LIMIT`)
  - `HAL_TIM_OC_DelayElapsedCallback(TIM_HandleTypeDef* htim)` -> flash one-shot path (`MX_FLASH_ONCE`, `MX_FLASH_Acknowledge`)
  - `HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)` -> `HAL_IncTick` and stepper dispatch (`MX_DISPATCH`)
- Additional callback bridge:
  - `firmware/Core/Src/callbacks.cpp`: `HAL_UART_TxCpltCallback` -> comm/logger TX-complete notifications.

## 3) Module Map (Subsystems -> Primary Files)

### Motion (XYZ + syringe steppers, drivers, homing/limits)

- Core classes:
  - `firmware/Core/Inc/Stepper.h`, `firmware/Core/Src/Stepper.cpp`
  - `firmware/Core/Inc/MotionLimitDebouncePolicy.h`
  - `firmware/Core/Inc/MotionLimitDebounceTimer.h`, `firmware/Core/Src/MotionLimitDebounceTimer.cpp` (PG6/PG9 both-edge EXTI, TIM5 CC1/CC2 15 ms deadlines, CC3 diagnostic timing proof, retained confirmation attribution)
  - `firmware/Core/Inc/MotionUnitScale.h`
  - `firmware/Core/Inc/StepperIsrInstrumentation.h`, `firmware/Core/Src/StepperIsrInstrumentation.cpp`
  - `firmware/Core/Inc/StepperInstrumentationReport.h`, `firmware/Core/Src/StepperInstrumentationReport.cpp`
  - `firmware/Core/Inc/NormalizedCosineProfile.h`, `firmware/Core/Src/NormalizedCosineProfile.cpp`
  - `firmware/Core/Inc/DirectStepperProfile.h`, `firmware/Core/Src/DirectStepperProfile.cpp`
  - `firmware/Core/Inc/DirectStepperProfileReport.h`, `firmware/Core/Src/DirectStepperProfileReport.cpp`
  - `firmware/Core/Inc/CoordinatedXyPlanner.h`, `firmware/Core/Src/CoordinatedXyPlanner.cpp`
  - `firmware/Core/Inc/CoordinatedXyExecutor.h`, `firmware/Core/Src/CoordinatedXyExecutor.cpp`
  - `firmware/Core/Inc/CoordinatedXyIsrInstrumentation.h`, `firmware/Core/Src/CoordinatedXyIsrInstrumentation.cpp`
  - `firmware/Core/Inc/CoordinatedXyPerformanceReport.h`, `firmware/Core/Src/CoordinatedXyPerformanceReport.cpp`
  - `firmware/Core/Inc/Gantry.h`, `firmware/Core/Src/Gantry.cpp`
  - `firmware/Core/Inc/TMC2208Driver.h`, `firmware/Core/Src/TMC2208Driver.cpp`
- Key functions:
  - `Stepper::move`, `Stepper::moveTo`, `Stepper::home`, `Stepper::dispatch`, `Stepper::handleExtiFromIsr`
  - `MotionUnitScale` is the pure logical/native boundary for the MRES=3 migration. Public commands, stored positions, targets, speeds, accelerations, homes, and status remain in legacy MRES=2 logical units; native cycle count, rate, and acceleration are divided by two. Odd signed displacements truncate toward zero, and targets/status use the resulting reachable logical coordinate.
  - `Stepper::enableOutputsAssertedForDiagnostics` reads the primary and optional secondary enable GPIO output states for explicit qualification evidence; it does not write either output or participate in production motion.
  - `Stepper::home` accepts a cooperative cancellation token and returns distinct succeeded, failed, or canceled outcomes; every blocking home phase polls the token and restores home-only motion settings before exit. Internal homing moves consume `DirectMoveStartStatus` before waiting: only a started timer may enter the physical wait, a toward-limit `LimitBlocked` start receives one guard-bounded slow release/retry, and every other rejected or repeated start fails the home. TIM2 is left stopped/READY after peripheral initialization so the first X/home or coordinated-XY command owns its start. The wait boundary requires the stepper done event or a terminal direct-move snapshot; zero remaining toggles alone is not completion because the final physical edge precedes timer shutdown and terminal publication by one update. Toward seeks accept a confirmed limit stop as their expected terminal event, while release and final-backoff moves require an exact completed endpoint.
  - `StepperIsrInstrumentation` is the compile-gated, fixed-size X/Y legacy ISR measurement state. `StepperInstrumentationReport` validates completed snapshots and formats compact post-move metrics; neither helper changes timer periods, pulse accounting, or routing.
  - `NormalizedCosineProfile` owns the 257-point Q20 velocity-squared cosine transformed into timer period, reciprocal time-reversed deceleration, Q0.32 quotient/remainder cursor, bounded integer interpolation, and cached current ARR. It has no HAL or FreeRTOS dependency; ISR-callable `currentArr()`/`advance()` do not divide or use floating point. Milestone 5 reaches it through the coordinated planner/executor for normal XY motion.
  - `DirectStepperProfile` adapts that LUT to the independent Stepper toggle-phase contract. Ordinary cosine-profile X/Y/Z moves use it; homing, limit soft stop, P/R, and alternate profiles keep the legacy calculation. `DirectStepperProfileReport` validates exact cursor and optional X/Y ISR coverage for selector `2096`.
  - `CoordinatedXyPlanner` derives a shared X/Y active-edge rate and acceleration, sizes the transformed cosine ramp with a conservative velocity-envelope bound, and emits one cached ARR/DDA axis mask per active edge with exact centered-error endpoint counts. The centered DDA limits each participating axis to floor/ceil master-edge gaps and at most one edge of cross-track error. Preparation may divide and uses a bounded binary search for triangular peak rate; its per-edge cursor has no HAL, FreeRTOS, timer, GPIO, floating-point, division, or allocation dependency.
  - `CoordinatedXyExecutor` is the pure per-axis STEP-phase state machine. Each master event toggles only its selected axes and accounts every DEDGE-active transition as one legacy logical unit. Pause preserves both phases and the cached next event. Cancel, confirmed limit, and post-edge scheduling faults terminate immediately when both pins are low; otherwise they schedule one accounted cleanup falling edge for only the high axes, rebase targets to actual positions, and leave both pins low. Limit remains higher priority than cancel, which remains higher priority than pause.
  - `CoordinatedXyIsrInstrumentation` is the bounded production timing state. It retains master callbacks, active-edge events, per-phase and terminal maxima, complete IRQ/entry/deadline coverage, pending updates/streaks, entry lateness, scheduled timer ticks, duration, DWT wraps, and saturation. `CoordinatedXyPerformanceReport` gates exact master/per-axis active-edge counts, zero cleanup edges during successful moves, zero edge-spacing violations, and complete conditional-rearm evidence.
  - `Gantry::startCoordinatedXY` is the unconditional normal X/Y hardware adapter. It reserves both X/Y steppers, checks position/limit/timer constraints, reads the actual per-axis STEP phases, keeps TIM7 stopped, and drives shared active-edge DDA/LUT events from TIM2. A normal move starts only with matched low STEP outputs. Every physical edge is accounted before the timer schedule decision; service with at most 1,125 ticks remaining, pending UIF, or `CNT > ARR` rebases the next interval from that actual edge. `Stepper` retains direct-axis/homing ownership and forwards X/Y limits to the coordinated cursor.
  - `Gantry::moveTo` and XY-only `moveBy` always use the coordinated executor. The legacy routing switches and fallback are removed; rollback is by a recorded source/artifact identity. Mixed XY+Z `moveBy` remains rejected, while Z-only, direct-axis, homing, and pressure motion keep their own engines. The normal XY `feedHz` argument is still ignored and is tracked as a separate behavior change.
  - `CoordinatedDoneSignal` delivers both XY terminal bits after TIM2 shutdown. If the FreeRTOS timer queue rejects the ISR post, the coordinated waiter publishes both bits once in task context. A new accepted move discards any abandoned fallback before arming TIM2. Normal and diagnostic waits use the same handoff. The terminal reason and endpoint checks still determine the command outcome.
  - Explicit selector `2078` runs the production-scaled camera/home transition: 5 kHz logical positioning, one camera-ratio round trip with 16,832 X and 60,000 Y active edges/60,000 TIM2 callbacks, then a bounded X home with 50 native pulses/101 timer entries. It emits result `2071` under `coordinated_xy_camera_transition_v4`; `fs` identifies the overall stage, while `mf`, `ab`, `am`, and `tm` report the exact coordinated failure mask, the 2,600-cycle active budget, and active/terminal handler maxima.
  - Explicit selector `2099` runs the incident shallow-angle suite under active manifest `coordinated_xy_shallow_edge_v4`: forward/reverse `(17100,4470)`, `(17100,2054)`, and `(100,19574)` vectors plus all axis-swapped forms at requested 10 and 40 kHz active-edge caps. The fixed finite-profile expectations are 10,000 Hz/ARR 8,999/start ARR 44,995 at 10 kHz; at 40 kHz they are 36,986 Hz/ARR 2,432/start ARR 12,160 for 17,100 master edges and 39,571 Hz/ARR 2,273/start ARR 11,365 for 19,574 master edges. Unknown combinations fail closed before the measured move. The suite gates 24 moves, 241,592 active edges per axis, 430,192 master callbacks, no TIM7 activity, cleanup edges, spacing violations, saturation, resets, watchdog events, or timeouts, asserted participating-driver enables, active-handler timing at or below 2,600 core cycles, and no more than 25 logical units of post-tier home drift. A terminal-cycle-only failure is recorded without suppressing later vectors; every other failure remains fail-fast.
  - The shared 2,600-core-cycle active-handler regression budget is the measured active-edge maximum of 2,134 cycles plus approximately 20% margin, rounded up. It is distinct from the 4,500-core-cycle physical interval at 40 kHz; deadline misses, at least 450 timer ticks of measured slack, the 1,125-tick rearm guard, and zero pending-at-rearm remain the scheduling-safety gates. Result `2100` reports 12 terminal samples per rate, per-tier minimum/mean/maximum and over-budget counts, plus the correlated common, shutdown, instrumentation, pre-handler, and full-IRQ breakdown for the worst terminal callback. Its separate 3,500-cycle limit provides about 20% margin over the accepted 2,910-cycle terminal maximum. Stage accounting must be exact, while pre-handler/full-IRQ values remain evidence only. Archived shallow manifests v1-v3 remain available for historical reports.
  - C wrappers used by orchestrator/main: `MX_STEPPERX_Home`, `MX_STEPPERY_Home`, etc.
  - `Gantry::moveBy`, `Gantry::moveTo`

### Print pulse generation / droplet sequencing

- `firmware/Core/Inc/Printer.h`, `firmware/Core/Src/Printer.cpp`
- Key functions:
  - `Printer::enqueue`, `Printer::taskLoop`, `Printer::onCompareMatch`
  - Wrappers: `MX_PRINTER_Enqueue*`, `MX_PRINTER_COMPARE_MATCH`

### Pressure sensing and regulation (including valve behavior)

`PressurePerformance.h` holds the fixed-size timing and counter calculations. `LC_PERFORMANCE_RECORDER` in `DiagnosticProfile.h` selects `PressureProbe` for Production and Pressure independently of command admission. Comm, Orchestrator, PressureSensor, PressureRegulator, Printer and Stepper supply observations. The orchestrator clears the completed GOODBYE after BYE_DONE, then collects the task inventory and exports the [session summary](../../docs/firmware_checks.md#session-recorder) on USART1. Test 2006 measures an internal stop and leaves the session open. The summary has no control authority.
[DiagnosticControl.h](../Core/Inc/DiagnosticControl.h) validates connected
Production requests and owns the single reservation. Orchestrator checks
idleness before calling `PressureProbe::requestSnapshot`.
[DiagnosticSnapshot.h](../Core/Inc/DiagnosticSnapshot.h) holds the interval
origin, counter copy and export deadline. `pumpSnapshot` emits one debug
line at a time. See [connected snapshots](../../docs/firmware_checks.md#connected-snapshots).

[PressureRejection.h](../Core/Inc/PressureRejection.h) stores the first
invalid conversion per Pressure v3–v5 session alongside the existing counters.
The sensor task records it before recovery. Only the shutdown export formats
it. See [HIL-6E.3d.1](../../docs/hil_6e3d1_rejections.md).

[PressureShutdown.h](../Core/Inc/PressureShutdown.h) holds the bounded
[Pressure v4](../../docs/hil_8e7e_recorder.md) shutdown window. Orchestrator
arms the capture, PressureRegulator marks GPIO commands and PressureSensor
supplies existing observations. PressureProbe owns the session, clock,
maximum print gap and debug export. The recorder has no control authority.

[PressureExit.h](../Core/Inc/PressureExit.h) stores the four refuel
conversions and terminal observations for a single monitored vacuum EXIT.
[Pressure v5](../../docs/hil_9e_exit_evidence.md) retains the v4 shutdown
window and adds the [numbered rows](../Core/Inc/PressureExitReport.inc)
at shutdown. The app command and status formats are unchanged.

In the standard Pressure build, [PressurePeaks.h](../Core/Inc/PressurePeaks.h)
records the ending pulses of the largest adjacent and same-valve gaps.
Printer supplies readiness, timer-start and completion observations. The
probe exports [numbered v2 lines](../../docs/hil_6d_timing.md) after BYE_DONE.
The app workload still has no diagnostic cadence row.

For the standard Pressure build, Diagnostics also snapshots the pressure watchdog and probe counters at 2104 idle and on both sides of trace export. Trace chunks use the existing cooperative result priority and timeout. A failed chunk ends export. See [capture and interpretation](../../docs/pi_development_workflow_plan.md#pressure-performance-capture).

In both recorder builds, the receive interrupt marks consecutive collector identity HELLOs in the internal acknowledgment queue. Any other command or failure to queue a HELLO acknowledgment breaks the sequence. When the orchestrator handles a repeat for the same nonzero run within eight seconds of opening the recording, the probe preserves the original generation, clock, counters and error flags. It still measures and sends each acknowledgment. A new HELLO during an active recording outside those conditions marks an interruption. After shutdown, the next greeting starts a new recording. This affects no command, recovery or self-test admission decision.

`PressureFreshnessDiagnostic.cpp` runs the opt-in LC-001 diagnostic (selector 1049). It collects live sensor data and substitutes an in-memory counter for valve timer starts. `PressureFreshnessProbe.h` holds the one-shot mux omission and acquisition interval counters. See the [attended workflow](../../docs/pi_development_workflow_plan.md#attended-lc-001-pressure-freshness-diagnostic).

`PressureCadence.h` owns the run-bound attendance timer and records the 20 queued timer starts for the open-air variant of test 2104. Selector 2149 identifies itself under SAFE. Under FULL it verifies attendance and regulator homing, then returns per-pulse observations. See [attended open-air 2104](../../docs/pi_development_workflow_plan.md#lab-18-attended-open-air-2104).

- Sensors:
  - `firmware/Core/Inc/PressureSensor.h`, `firmware/Core/Src/PressureSensor.cpp`
  - Functions: `PressureSensor::start`, `PressureSensor::taskLoop`, `getControlSample`, `getLatestRaw`, `getAverageRaw`
  - `PressureChannel.h` tracks the last successful, current, plausible reading independently for print and refuel. A failed mux select or I²C receive, non-current sensor status, or plausibility rejection immediately inhibits new pulses on the affected channel. Cached pressure remains available for diagnostics.
  - Pulse admission allows a sample age of up to 20 ms inclusive (two nominal visits per channel on a dual-port board). Queued dispensing also requires the configured number of distinct in-band readings. A simultaneous diagnostic pulse requires both selected channels to qualify before either timer starts. A denied manual one-shot is discarded.
- Regulation:
  - `firmware/Core/Inc/PressureRegulator.h`, `firmware/Core/Src/PressureRegulator.cpp`
  - `PressureTargetPolicy.h` distinguishes the nominal boot reference from the first pressure command per channel. Enabling regulation with no target keeps the control task and sensor supervision running. It does not drive the syringe toward nominal zero or report pressure ready. A queued target survives stop/start. An explicit zero is a real target. The first request after enabling seeds the pressure ramp from the measured value. The normal freshness, readiness and motion checks still apply.
  - In a dual pressure trace, install the refuel target before starting its loop and wait for readiness before enabling print with its own target. Pause both loops before restoring their settings. The focused Pressure image emits a bounded `[PReg] setup` line on an unsuccessful setup. `wait` identifies the channel being set up (0 print, 1 refuel). `lease` is the controller permit timer and `abort` is the combined stop request at cleanup. Interpret `port` and `phase` only with a nonzero regulator `reason`. The `safety` mask uses bit 0 for print and bit 1 for refuel, with 255 for unavailable sensor inventory.
  - Functions: `PressureRegulator::start`, `PressureRegulator::controlLoop`, `notifyPulseStart`, `notifyPulseEnd`, `homeWithValve`, `openValve`, `closeValve`, `handleInnerLimitFromIsr`
- Shared math/helpers:
  - `firmware/Core/Inc/PressureRegulatorMath.h`, `firmware/Core/Src/PressureRegulatorMath.cpp`
  - Includes pressure sample validation, recovery/feedforward math, and deadline-slip helpers used by both runtime code and host tests.
  - `firmware/Core/Inc/PressureQualificationMath.h`, `firmware/Core/Src/PressureQualificationMath.cpp`
  - Includes bounded arithmetic and aggregation helpers for FULL pressure qualification diagnostics and host tests.
  - `firmware/Core/Inc/ValvePulseQualificationMath.h`, `firmware/Core/Src/ValvePulseQualificationMath.cpp`
  - Includes pressure-trace pulse-drop, recovery, deadline-slip, and outlier aggregation helpers for standalone valve characterization diagnostics and host tests.
  - `firmware/Core/Inc/GripperSealQualificationMath.h`, `firmware/Core/Src/GripperSealQualificationMath.cpp`
  - Includes closed-seal pressure-drop, slope, threshold-duration, and repeat-span helpers for the local operator-gated gripper seal suite and host tests.
  - `firmware/Core/Inc/RegulatorProfileCommandPolicy.h`, `firmware/Core/Src/RegulatorProfileCommandPolicy.cpp`
  - Pure command decode and bounds policy for RAM-only runtime regulator recovery/slew/ready profile commands (`0x68`-`0x6C`); host-tested and free of HAL/FreeRTOS dependencies.
- Pressure trace capture:
  - `firmware/Core/Inc/PressureTraceRecorder.h`, `firmware/Core/Src/PressureTraceRecorder.cpp`
  - Records bounded pressure/control samples and events during pressure-focused FULL self-tests.

### Vacuum/gripper/valves

- [Deliberate refuel EXIT](../../docs/hil_9d_vacuum_exit.md) uses
  `RefuelExitGuard` under the sensor publication lock. Each refuel
  acquisition reserves its ID before mux selection. The regulator checks
  consecutive ambient readings before the switch and a valid ordinary
  conversion before venting. The monitored reset and settling precede
  publication. The v4 recorder still receives the same sample and pin data.
- [Vacuum interruption and the required home](../../docs/hil_8e3b1_integration.md)
  use `Orchestrator::vacuumAllows` for queue admission and `vacuumInhibited`
  for new motion and pressure. `vacuumInterrupted` retains the checks for
  cancellation and sensor validation. `PressureRegulator::commitVacuumTarget`
  publishes the target and retires the command under the same lock.
- `Orchestrator::freshHomeStopped` checks the handoff to each home worker
  while the reference is missing. `signalFreshHomeStop` sets cancellation
  tokens checked before vent opening and timer start. The task harness
  covers [vacuum transitions](../tests_host/tests/vacuum_interruption.inc.in)
  and [replacement homes](../tests_host/tests/fresh_home.inc.in).

- `firmware/Core/Inc/Gripper.h`, `firmware/Core/Src/Gripper.cpp`
- Key functions:
  - `Gripper::open`, `Gripper::close`, `Gripper::enableDeferredRefresh`, `Gripper::disableDeferredRefresh`, `Gripper::claimPendingRefreshAfterDispenseWithGateHeld`
  - Explicit open/close commands issue one pulse but do not enable periodic behavior. Deferred expiry is a one-shot timer callback that only marks pending work; it never starts the pump or waits on the shared vacuum gate.
  - After a successful dispense, `Printer` transfers its already-held gate to `Gripper` when pending work is claimed. The deferred pulse starts before print completion is signalled, the interval rearms from pump-off completion, and the next dispense waits through a fixed `3000 ms` cooldown. Motion and other non-dispense commands remain available during that cooldown.
- `firmware/Core/Inc/GripperRefreshPolicy.h`, `firmware/Core/Src/GripperRefreshPolicy.cpp`
  - Pure, host-tested deferred-refresh state policy. It owns enable/disable state, pending-refresh coalescing, pulse-completion timing, and wrap-safe dispense-cooldown calculations without HAL or FreeRTOS dependencies. Production `Gripper`, `Printer`, and `Orchestrator` consume this policy under short critical sections.

### Command/comms and orchestration

- `firmware/Core/Inc/FlashPrintCompletionPolicy.h`, `firmware/Core/Src/FlashPrintCompletionPolicy.cpp`
  - Pure, host-tested imaging print deadline calculation. It retains the existing pulse-duration grace and `1000..30000 ms` base bounds, then adds a saturating startup-delay budget. The production flash task supplies `Gripper::DISPENSE_COOLDOWN_MS`, so a one-droplet 20 Hz imaging print receives `4050 ms` and a valid cooldown wait cannot latch `print_completion_timeout`.

- Serial framing + packet handling:
  - `firmware/Core/Inc/Comm.h`, `firmware/Core/Src/Comm.cpp`
  - Functions: `Comm::begin`, `Comm::onRxByte`, `Comm::onRxBytes`, `Comm::handlePacket`, `Comm::statusTask`
  - HAL hooks in same file: `HAL_UART_RxCpltCallback`, `HAL_UART_ErrorCallback`
- High-level command execution/state machine:
  - `firmware/Core/Inc/Orchestrator.h`, `firmware/Core/Src/Orchestrator.cpp`
  - A busy HELLO holds the old session and requests cancellation in the
    orchestrator task. The next HELLO can establish a session only after
    settlement. Session cleanup cannot acknowledge a regulator fault or
    clear a home, gantry or dispense failure. A transport resume calls
    `PressureRegulator::resumeAfterPause` to preserve the return budget.
    A completed home arms repeat-limit protection when it releases ownership.
  - `firmware/Core/Inc/Diagnostics.h`, `firmware/Core/Src/Diagnostics.cpp`
  - `firmware/Core/Inc/DiagnosticProfile.h` defines production selector admission. The headless build selects production or developer diagnostic coverage.
  - `firmware/Core/Inc/DiagnosticResultEmitter.h`, `firmware/Core/Src/DiagnosticResultEmitter.cpp`
  - `firmware/Core/Inc/CrashWatchdogSelfTestPolicy.h`, `firmware/Core/Src/CrashWatchdogSelfTestPolicy.cpp`
  - `firmware/Core/Inc/WatchdogSupervisor.h`, `firmware/Core/Src/WatchdogSupervisor.c`, `firmware/Core/Inc/WatchdogParticipationPolicy.h`
  - `firmware/Core/Inc/OrchestratorCompletionPolicy.h`, `firmware/Core/Src/OrchestratorCompletionPolicy.cpp`
  - `firmware/Core/Inc/HomeInterruptionPolicy.h`, `firmware/Core/Src/HomeInterruptionPolicy.cpp`
  - `firmware/Core/Inc/RegulatorPausePolicy.h`, `firmware/Core/Src/RegulatorPausePolicy.cpp`
  - `firmware/Core/Inc/SelfTestCommandPolicy.h`
  - Functions: `Orchestrator::begin`, `Orchestrator::_run`, `Orchestrator::executeCommand`, `enqueueFromISR`, `startHomeAsync`, `startRegHomeAsync`, `_flashTaskLoop`
  - Self-test entrypoint: `CMD_SELFTEST_START` remains dispatched from `Orchestrator::executeCommand`, but the SAFE/FULL diagnostic sequence now lives in `DiagnosticsRunner::runSelfTest`. `DiagnosticResultEmitter` owns the byte layout for `CMD_SELFTEST_RESULT` and `CMD_SELFTEST_DONE` payloads.
  - Stack-overflow crash attribution records the active command plus the mapped FreeRTOS task ID and compact task-name prefix so `RESET_REPORT` can identify the overflowing task when possible.
  - `CrashWatchdogSelfTestPolicy` owns the host-tested pass/fail policy and compact metrics for SAFE rows `1041 crash_record_retained_safe` and `1042 watchdog_supervisor_safe`; `DiagnosticsRunner` samples runtime state and emits the unchanged result frames. Row `1041` fails active recovery (`pending=1`, subject only to the existing sticky-status exception) but passes recovered history (`pending=0`) while continuing to report the retained last-fault fields.
  - `Comm::begin` creates the watchdog task before enabling UART RX. The default build delays arming until the first accepted HELLO. Both arming and HELLO acknowledgment require supervisor readiness. The supervisor starts IWDG, waits for configuration transfers and verifies PR and RLR before refreshing and allowing the ACK. [M9C.6](../../docs/m9c6_watchdog_startup.md) covers the failure path and legacy recovery marker. Participant enable/disable transitions atomically publish the mask and initial timestamp. `Watchdog_CheckIn()` updates only the timestamp. Pressure-regulator state transitions own participation changes, while the 5 ms control loop only checks in.
  - `PressureSensorWatchdogTelemetry` records pressure loop gaps, I2C phase/failures/recoveries, completion age, and stack headroom with wrap-safe/saturating host-tested logic. Generation-validated snapshots leave interrupts enabled and fail closed if they intersect an update. When the supervisor identifies `CRASH_TASK_PRESSURE`, it captures this state into a checksummed `.noinit` context before `CrashLog_RecordWatchdogFault()`; the backup-register layout and reset-report wire format are unchanged.
  - `SelfTestSchedulingPolicy` owns result-frame transmit/yield counters, cooperative emission-priority/timeout selection, and SAFE result formatting. `DiagnosticsRunner` wraps each cooperative result/progress transmission plus its one-tick delay in an RAII guard that temporarily lowers only the emitting orchestrator to the pressure task's priority. Tick-level time slicing lets pressure interrupt polling UART output without also sharing CPU with the idle task; the original priority is then restored. `Comm::sendFrameWithTimeout()` gives only cooperative self-test frames a 50 ms cap and returns failure for incomplete evidence; ordinary communication and selector `1039` retain 25 ms. P3 selectors `1039` and `1038` run the ordinary SAFE inventory in no-yield and cooperative modes. Ordinary SAFE and those selectors append `1044 pressure_wdg_context_safe` and `1043 selftest_scheduler_safe`; focused motion result inventories remain unchanged. The pressure-sensor watchdog deadline is 500 ms, while strict cooperative qualification still requires pressure age/gap at or below 125 ms.
  - `PressureSensorWatchdogTelemetry` adds failure-only I2C attribution to those rows: `h` is the failed HAL receive result, `r` its elapsed milliseconds, `x` the active/latest read-recovery wall duration, and `e` the `HAL_I2C_GetError()` bitmask captured before recovery. Normal successful reads add only two tick reads; recovery retains its existing 20 one-tick delays and no continuous tracing or loop-time stack scan is enabled.
  - Custom regulator pressure traces use selector `2110` plus self-test start TLVs `TAG_TRACE_CHANNEL`, `TAG_TRACE_PRESSURE_MPSI`, `TAG_TRACE_PULSE_US`, `TAG_TRACE_PULSE_COUNT`, and `TAG_TRACE_FREQUENCY_HZ`; `Orchestrator` copies them into `DiagnosticsRequest::customPressureTrace`, and `DiagnosticsRunner` validates the RAM-only recipe before calling the shared pressure trace runner.
  - Motion qualification diagnostics `2007 motion_home_repeatability_factory` and `2008 motion_pattern_return_factory` live in `DiagnosticsRunner::runSelfTest`, use existing X/Y homing and gantry motion primitives, and publish compact repeatability metrics for Python-side candidate analysis.
  - Selector `2029` runs operator-gated legacy X/Y timing diagnostics `2020`-`2025`. It uses the existing result frames, requires a 6 kHz equal-axis probe before the 40 kHz vectors, keeps positioning moves at 6 kHz, and reports ISR phase-cycle maxima, exact entries/pulses, pending updates, status cadence, and watchdog age outside the ISR.
  - Selector `2039` runs only explicit SAFE result `2030 profile_lut_cycle_benchmark_safe`. It benchmarks the unused fixed-point profile against the legacy cosine over forward/reverse 258-, 1,000-, and 11,430-interval ramps with per-call PRIMASK save/restore and no motion, GPIO, pressure, valve, or homing access. Ordinary SAFE does not include it.
  - Pressure qualification diagnostics `2201 pressure_hold_leak_factory`, `2202 pressure_target_cycle_repeatability_factory`, and `2203 pressure_motor_position_hysteresis_factory` live in `DiagnosticsRunner::runSelfTest`, use existing print-channel pressure regulator/sensor primitives, restore the baseline target, pause the regulator at exit, and publish compact hold/leak/repeatability/hysteresis metrics for Python-side candidate analysis.
  - Standalone pressure regulator diagnostics `2210`-`2219` and refuel vacuum diagnostics `2220`-`2221` live behind explicit self-test selectors. Refuel vacuum commands and diagnostics use the same async home and `enterVacuumModeAfterHome()` path. `PressureChannel.h` selects the lower raw floor per conversion only for active, uninterrupted refuel vacuum. Normal status, slew and upper limits remain in force. The diagnostics cycle between `-1 psi` and atmosphere and report sensor shift, settling, trace and motor travel. A failed exit fails the diagnostic.
  - Legacy valve pulse diagnostics `2401 print_valve_pulse_drop_repeatability_factory`, `2402 refuel_valve_pulse_drop_repeatability_factory`, and `2403 dual_valve_interaction_factory` are retired from default FULL/factory acceptance runs after producing non-actionable pressure-drop warnings.
  - Standalone valve characterization diagnostics `2473`-`2479` live in `DiagnosticsRunner::runSelfTest`, reuse `PressureTraceRecorder` and `Printer::enqueueWithTimeout`, restore pulse widths/regulator targets through the existing trace runner, and publish trace artifacts for Python-side valve analysis.
  - Gripper seal diagnostics `2501 gripper_seal_closed_decay_factory`, `2502 gripper_seal_hold_duration_factory`, and `2503 gripper_seal_repeatability_factory` live in `DiagnosticsRunner::runSelfTest` behind the explicit selector `2500`; they are not part of default FULL, home P/R regulators through the existing async regulator-home task path so the orchestrator can keep checking into the watchdog, run two unscored conditioning bursts, recharge to `1 psi`, pause regulators during repeated `Printer` diagnostic extended one-pulse print/refuel valve bursts, keep regulator vent valves closed during measurement, keep the gripper closed through firmware execution, emit a normal done frame on setup failures when possible, close pressure paths at exit, and require Python operator-gated teardown plus normal `GOODBYE` shutdown after fixture removal.
  - Operator-gated stress rows `2511` and `2512` use the production `DeferredUntilDispense` path. Row `2511` proves expiry remains non-actuating through idle/direct pressure traces, a successful `Printer::enqueueWithTimeout()` boundary claims exactly one pulse, the timer rearms only after pump-off, and the next dispense is delayed at least `3000 ms`. Row `2512` permits expiry during the motion raster and proves motion/direct diagnostic pulses neither consume pending work nor actuate the gripper. Metrics report mode, pending state, refresh-count delta, pulse-completion tick, and measured cooldown where applicable; every diagnostic exit disables deferred mode.
  - Active manifest `gripper_seal_stress_v2` adds a host-side production-wire layer before selector `2599`: `CLOSE_GRIPPER`, `ENABLE_PRINT_PROFILE(p1=1)`, real `CMD_DISPENSE_PRINT` boundaries, disable, and a 31-second `p1=0` negative window. It consumes existing queue ACK and status-retirement fields only, writes `production_path.json`, and requires `gripper_refresh_production_path` plus the self-test progress watchdog. Archived v1 retains its old metric contract for historical normalization.
  - `SelfTestCommandPolicy` resolves the logical self-test `run_id` and optional timeout TLVs independently from transport `seq32`, keeping HIL self-test compatible with the sliding-window queue-ACK transport.
  - `OrchestratorCompletionPolicy` centralizes the pure “did an interruptible command really finish?” bookkeeping used to decide when executed/retired frontiers may advance after pause-aware waits. Normal ABS_XY retirement additionally requires accepted startup, shared two-bit completion, a completed coordinated terminal reason, and exact endpoint/target agreement. On Resume, an interrupted ABS_XY command is classified before another event-bit wait: a valid terminal-completed coordinated snapshot at the exact retained endpoint retires once without requiring fresh one-shot completion bits, a valid active partial executor waits normally, and every inactive, failed, invalid, or mismatched state follows the existing motion-failure latch. Initial Pause interruption still takes precedence over completion, so a command that finishes while Pause is being honored remains unretired until this Resume classification. Limit, planner, rejection, and mismatch outcomes preserve the completed frontier, terminally advance the retired/current frontier through every already accepted command, drain queued tail work, and latch a fail-closed transport pause. While latched, normal queue entries receive the existing BUSY result; CLEAR and shutdown controls remain available. Pause and intentional clear/shutdown interruption retain their existing resumable or safely cancelable behavior.
  - `RegulatorPausePolicy` owns the host-tested one-shot active-channel snapshot used to stop pressure regulation for manual pause, restore only previously active channels on resume, and discard restoration state on clear or session shutdown.
  - `HomeInterruptionPolicy` owns the host-tested, generation-tagged cancel/restart lifecycle. Orchestrator home workers are persistent static tasks: Pause hard-stops active home axes and closes regulator valves, Resume re-runs interrupted autonomous recovery homes before restarting the interrupted opcode, and a genuine failure remains paused and unretired until Clear.
  - Each persistent X/Y/Z/P/R home worker registers its static stack bounds with `CrashLog`. `Stepper::home` records phase transitions plus task-level checkpoints (`phase_entry`, `before_event_clear`, `before_move`, `waiting_for_move`, `after_move`, `before_limit_sample`, `after_limit_sample`, or `finishing`) and retains the last move-start status plus blocked-start recovery/failure counts in its RAM diagnostic snapshot. There is no per-step or timer-ISR instrumentation, and parallel X/Y or P/R scheduling is unchanged. A genuine home failure still follows the existing paused, unretired home-failure latch until Clear; it is not reclassified as a general gantry terminal fault in this slice.
  - Homing interruption does not add or change any serial opcode, TLV, ACK, or status field; the existing paused flag and non-advancing completion watermark represent a latched failure to the host.
  - Flash session safety lives here: `CMD_INIT_FLASH` / `CMD_STOP_FLASH`, PE8 arm/disarm policy, PE9 output ownership, and fault latch logging (`FLASH_ARMED`, `FLASH_DISARMED`, `FLASH_FAULT`). Active imaging sessions now only hard-fault on `line_high_on_arm`; once armed, duplicate triggers while a flash is already pending are ignored and the task simply waits for PE8 to return low without latching on slow release. Imaging print completion uses `FlashPrintCompletionPolicy` with the full fixed gripper cooldown as startup budget; cancellation and fault-latch behavior remain unchanged after that bounded deadline.

  - `Orchestrator::drainAckQueue()` now flushes deferred `CMD_QUEUE_ACK` traffic from both the main loop and interruptible wait loops so `CMD_PAUSE_AFTER_SEQ32` requests can be acknowledged promptly during long move/dispense commands.
  - Runtime regulator profile calibration entrypoints `CMD_SET_REG_RECOVERY_PROFILE`, `CMD_SET_REG_SLEW_PROFILE`, `CMD_SET_REG_READY_PROFILE`, and `CMD_RESTORE_REG_PROFILE` validate existing `p1/p2/p3` TLVs through `RegulatorProfileCommandPolicy`, apply candidate settings in RAM only, capture a session baseline before the first candidate apply, and restore either that baseline or firmware defaults on request. `CMD_QUERY_REG_PROFILE` is reserved/no-op until a response format is documented.

### Logging/status/indicators

- Logging:
  - `firmware/Core/Inc/Logger.h`, `firmware/Core/Src/Logger.cpp`
  - Functions: `Logger::begin`, `Logger::log`
  - No periodic `LogStats` task is created. The former `vTaskGetRunTimeStats` path was removed because its unbounded formatter overflowed its 512-byte buffer as the task population grew, corrupting adjacent application state and adding periodic scheduler-suspended stack scans.
- Heartbeat:
  - `firmware/Core/Src/Heartbeat.c` (`for(;;)` blink/task loop)
- LED indicators:
  - `firmware/Core/Inc/LEDController.h`, `firmware/Core/Src/LEDController.cpp` (`taskLoop`)
  - `firmware/Core/Inc/LEDStrip.h`, `firmware/Core/Src/LEDStrip.cpp`

### Flash trigger/imaging path

- `firmware/Core/Inc/Flash.h`, `firmware/Core/Src/Flash.cpp`
- `firmware/Core/Inc/FlashOutputState.h`
- `firmware/Core/Inc/FlashSafety.h`, `firmware/Core/Src/FlashSafety.cpp`
- Main integration through callbacks in `main.c` and orchestrator flash task functions.
- `main.c` now re-applies PE8 as `GPIO_MODE_IT_RISING` + `GPIO_PULLDOWN` in the post-GPIO-init user block and logs `PE8_BIAS ...` after logger startup.
- PE9 is kept in a safe idle GPIO-low state unless the flash session is explicitly armed; logs emit `PE9_SAFE_IDLE` and `PE9_ARMED_OUTPUT`, while the hot flash-trigger path intentionally avoids per-trigger logging to protect small task stacks.
- The explicitly invoked self-test RTOS task snapshot uses a bounded 32-entry array and reports `task_total`, `task_cap`, `prnt_hwm_words`, `flashmon_hwm_words`, and `flashmon_present`. Its stack scan is not run periodically.
- Hardware requirement: the PE9 flash-driver trigger net must have an external `10 kOhm` pull-down at the flash-driver input side so the output path never floats when the MCU is not actively driving a flash pulse.

### Non-volatile configuration

- `firmware/Core/Inc/nvm.h`, `firmware/Core/Src/nvm.c`
- Functions: `nvm_load`, `nvm_defaults`, `nvm_save`
- Used early in `main()` before full runtime bring-up.

## 4) Dependencies and Boundaries

## HAL/FreeRTOS-coupled modules (firmware-target only)

- Strong HAL/IRQ/timer/UART/GPIO dependencies:
  - `main.c`, `stm32f4xx_it.c`, `stm32f4xx_hal_msp.c`, `system_stm32f4xx.c`
  - `Stepper.cpp`, `MotionLimitDebounceTimer.cpp`, `Gantry.cpp`, `Printer.cpp`, `PressureSensor.cpp`, `PressureRegulator.cpp`, `Comm.cpp`, `Gripper.cpp`, `LEDStrip.cpp`, `LEDController.cpp`, `Logger.cpp`, `Flash.cpp`, `Heartbeat.c`
- FreeRTOS task/queue/event dependencies are prevalent in:
  - `Orchestrator.cpp`, `Printer.cpp`, `PressureSensor.cpp`, `PressureRegulator.cpp`, `Comm.cpp`, `LEDController.cpp`, `Gripper.cpp`, `Logger.cpp`

## Better candidates for `tests_host` pure-logic extraction

- Packet/frame parsing and command decode logic currently inside `Comm::handlePacket` / RX state handling.
- Command interpretation/state transitions from `Orchestrator::executeCommand` (if HAL calls are wrapped at boundaries).
- Pressure regulator math parts in `PressureRegulator::controlLoop` (clamp/rate-limit/integrator behavior) separated from hardware I/O.
- Stepper trajectory/profile math in `Stepper` if isolated from timer/GPIO register interaction.
- NVM record validation/encoding logic from `nvm.c` (if decoupled from flash write primitives).

Current host tests are minimal: `tests_host/tests/test_smoke.cpp` only verifies test harness operation.

## 5) Build and Test Commands

From repo root:

- Full firmware checks (unit tests + headless build):
  - `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1`
- Host unit tests only:
  - `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_unit_tests.ps1 -Config Debug`
- Headless firmware build only:
  - `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1`
- Full Developer diagnostics (separate artifact):
  - `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile Developer`

Script notes:

- `run_fw_checks.ps1` currently chains:
  1. `firmware/scripts/run_fw_unit_tests.ps1`
  2. `firmware/scripts/build_firmware_headless.ps1` with a [linked main stack check](../../docs/m9c5_main_stack.md) before copying Debug Production, Pressure, PressureLimitRefuel and PressureLimitPrint images.
  3. The existing task and resource check for Production.
- `run_fw_unit_tests.ps1` uses CMake in `firmware/tests_host` and runs `fw_tests*.exe` from `firmware/tests_host/build`.
- `build_firmware_headless.ps1` clean-builds the CubeIDE project. Default Debug updates the tracked Production image. Pressure and PressureHome use isolated projects and distinct files in `artifacts/pressure/`. Developer uses `artifacts/developer/`. [Build commands and output paths](../../README.md#firmware-local-checks)
- PressureLimitRefuel (3) and PressureLimitPrint (4) use distinct, ignored pressure artifacts and the standard passive service suite. `PressureLimitDiagnostic.h` drives the selected vented move and watches the real switch inputs. `PressureLimitTrial.h` sets the fixed per-channel pulse width and budget and tracks origin, timer counts and continuation across Stepper, PressureRegulator and Printer. [Staged qualification](../../docs/pi_development_workflow_plan.md#staged-automatic-home)
- Only PressureHome (`LC_PRESSURE_QUALIFICATION=2`) instantiates `ReducedHomeTrial`. During attended 2149, `Printer.cpp` accounts for paired starts, completions and pause acknowledgement. `PressureRegulator.cpp` checks the early trip and observes the normal step-limit home and recovery. `Diagnostics.cpp` disarms the trial and exports the witness in existing 2104 results. [Bench workflow and limits](../../docs/pi_development_workflow_plan.md#reduced-threshold-automatic-home)
- The same trial owns the temporary print allowance after a refuel trip and latches the first guard observation before cancellation. Only an idle, stopped recorder may supply failed trace chunks. Windows preserves these separately from qualifying traces. No new selector or frame layout is needed.
- `Core/Inc/DiagnosticProfile.h` keeps the Pressure profile on the Production allowlist plus selector 2149. `Core/Inc/PressureQualification.h` observes setup travel and fresh pressure rises. The existing 2148 home and 2104 cadence reports include backoff, pulse position and regulator vent commands. These are controller observations. Physical shaft travel, valve opening and liquid delivery need independent evidence.
- `Core/Inc/PressureCadence.h` calculates paired deadlines from successful starts on the read-only TIM5 clock. `Printer.cpp` waits for idle counters and a one-shot update before completion. `Orchestrator.cpp` checks the host result on initial and resumed waits. [Timing evidence and interruption handling](../../docs/pi_development_workflow_plan.md#lab-18-attended-open-air-2104)

## 7) HIL Host Tooling (Pi camera benchmark)

Production selector 2019 uses the existing motion lease during homing and travel. `ServiceMotionLease` in `Core/Inc/PressureCadence.h` also binds one long-Z clearance to the active run. The timed host session collects build, boot, motion results and a stop indication, then obtains the operator's powered-to-inhibited handoff. [Windows entry point and Pi operator terminal](../../docs/pi_development_workflow_plan.md#attended-production-motion-2019)

- `tools/run_selftest.py`
  - Runs protocol selftest and writes the main JSON report.
  - `--selftest-scheduler-no-yield-suite` and `--selftest-scheduler-cooperative-suite` select P3 values `1039` and `1038`. Both remain SAFE/no-motion; their mode-specific manifests and `tools/compare_selftest_scheduler_ab.py` validate the counterbalanced six-arm experiment.
  - `--motion-timing-suite` selects existing self-test selector `2029`; no protocol layout changes are required.
  - `--profile-lut-benchmark` selects existing P3 selector `2039` and returns only non-motion SAFE result `2030`; `profile_lut_benchmark_v1` supplies the permanent qualification gates.
  - Coordinated XY has three supported focused selectors in addition to the direct-axis LUT and pause/resume selectors. `--coordinated-xy-production-mres3-suite` maps to `2097` and emits `[2087,2088,2089,2090,2098,2106,2107,2105]` under active manifest `coordinated_xy_production_mres3_v7`. In addition to the existing MRES3 timing, driver, debounce, and bounded physical-limit gates, results `2106`/`2107` pause six coordinated XY moves at the 40 kHz application maximum and six direct Z moves at the 30 kHz application maximum. Each case requires a two-second STEP-low stable hold, exactly one bounded TMC ENN rearm with a 130 ms powered settle, a fresh remaining-distance replan starting at 3 kHz, endpoint completion, and no more than 25 logical units of post-run home drift. The qualification performs an unmeasured settling home before each measured reference home so drift is not biased by the MCU's arbitrary boot coordinate, and it opens bounded status windows during XY/Z motion for the host cadence gate. `--motion-pause-resume-suite` maps to focused selector `2109` and emits only those two results under `motion_pause_resume_v1`. Result `2098` retains the running/configured 1 MHz TIM5 and 15,000-16,000 us channel-3 timing gate; result `2105` retains the 3 kHz bounded optical-limit crossings. `MotionLimitDebouncePolicy.h` supplies the host-tested wrap-safe edge policy, while `MotionResumePolicy.h` supplies the shared 3 kHz resume-start, remaining-endpoint, and driver-rearm timing policy.
  - `--direct-xyz-lut-suite` selects production P3 selector `2096` under `FULL` and emits results `2091`-`2095`. It homes Z/XY, runs direct 14,000-logical-unit X/Y moves at 40 kHz, a Z move at 30 kHz, and a 2,000-unit triangular X move at 40 kHz, then homes again. One RAII-guarded status window remains open across the complete bounded row so sub-second move boundaries cannot hide cadence; while that selector-only window is active, the common self-test emitter resumes status after its mandatory per-frame pause. Aggregate result `2095` reports and gates status frames, a 125 ms maximum period, 100 ms watchdog age, alternation, and snapshot validity. `direct_xyz_lut_v1` requires exact MRES=3 native pulses, complete normalized cursor coverage, bounded X/Y active ISR cost with zero pending/saturation evidence, live host status/progress-watchdog checks, legacy-path homes, no P/R displacement, and the production driver configuration.
  - The completed Z speed-ladder experiment selected the retained production profile of 30 kHz logical rate and 140,000 logical steps/s^2. Diagnostic selector `2199`, `ZAxisSpeedLadderReport`, and the Z-only TIM10 entry/exit instrumentation were removed from firmware. Archived manifests v1-v3 and catalog rows `2190`-`2197` remain host-side for raw historical normalization only; they cannot launch hardware.
  - `--coordinated-xy-camera-transition-suite` maps to `2078`, emits `2071`, and is normalized by active manifest `coordinated_xy_camera_transition_v4`. It checks the production-scaled camera-ratio round trip, exact coordinated failure-mask/timing evidence, and immediate bounded X home.
  - `--coordinated-xy-shallow-edge-suite` maps to selector `2099`, emits motion result `2099` and terminal-timing result `2100`, and is normalized by active manifest `coordinated_xy_shallow_edge_v4`. It is the required focused gate before loaded-rack testing of this defect fix.
- `tools/qualification/gripper_refresh_production.py`
  - Uses the existing four-byte P1/P2/P3 TLVs, queue ACKs, `seq32`, alternating status chunks, and `TAG_LAST_RETIRED` to qualify the public gripper-refresh command lifecycle without importing Qt. It first establishes the production `Printer` precondition with a safe 1 psi target and fresh active/ready pressure status, then owns the fixed 30-second expiry waits, 1500 ms fast-dispense gates, `3000..7000 ms` deferred gap, artifact schema, profile-disable/pressure-deregulate/CLEAR cleanup, and no-release safety boundary.
- `firmware/scripts/run_gripper_refresh_hil_windows.ps1`
  - Composes `run_fw_hil_windows.ps1 -Profile FULL` with active `gripper_seal_stress_v2`, forces the `dummy_blocked_head_motion_v1` operator gate, uploads current qualification tooling, uses interactive SSH for support/plate prompts, downloads all selected artifacts, and fails unless ordinary FULL, the production host check, and rows `2510`-`2513` all pass.
  - Superseded coordinated-XY manifests remain in `tools/qualification/manifests/` with `lifecycle: archived`. They are available only for `--raw-report` normalization. Their firmware selectors and `run_selftest.py` launch flags are removed, and archived manifests are not shown in the qualification UI or accepted by campaigns/live runs.
  - Optional camera benchmark mode:
    - `--camera-benchmark`
    - `--camera-benchmark-order auto|pre_selftest|post_selftest` (default `auto`)
    - `--camera-benchmark-mode flash_only|print_then_flash` (default `flash_only`)
    - `--camera-benchmark-preflight-pressure-timeout-ms N`
    - emits host check `camera_flash_benchmark`
    - writes `<out_base>_camera_benchmark.json`
- `tools/camera_flash_benchmark.py`
  - Pi-side camera + GPIO benchmark logic used by `run_selftest.py`.
  - Includes:
    - mode labels (`flash_only` vs `print_then_flash`)
    - print-path machine-ready preflight (`enable motors`, `home XY`, `home pressure regs`, `start regulators`, bounded pressure-ready wait)
    - init diagnostic snapshot and per-cycle GPIO probe metadata
  - For SAFE-profile HIL stability, `print_then_flash` is typically run with `--camera-benchmark-order post_selftest` to avoid affecting selftest memory-headroom metrics.
  - Measures stage timings:
    - trigger -> ack
    - ack -> arm
    - arm -> selected frame
    - end-to-end cycle
- `firmware/hil/flash_and_test.sh`
  - The protected SAFE pilot stages this shell, DFU helper and collector from
    one supervisor commit. See the [pilot contract](../../docs/pi_development_workflow_plan.md#multi-candidate-safe-pilot).
  - Passes camera-benchmark and `--coordinated-xy-shallow-edge-suite` flags through to `run_selftest.py`.
  - Still returns non-zero on flash/selftest failure.
- `firmware/scripts/run_fw_hil_windows.ps1`
  - Adds `-CoordinatedXyShallowEdgeSuite` plus camera-benchmark parameters and pulls the resulting JSON artifacts.

## 6) Protocol / Message Map (Opcodes, Payloads, Direction)

### 6.1 Framing and CRC rules

All protocol traffic uses this wire frame format in `firmware/Core/Src/Comm.cpp`:

- Frame: `[START=0xAA][LEN:1][PAYLOAD:LEN][CRC16_LO][CRC16_HI]`
- CRC function: `Comm::crc16(...)` (Modbus-style CRC16: init `0xFFFF`, polynomial `0xA001`, little-endian CRC bytes on wire).
- Parser state machine: `HAL_UART_RxCpltCallback(...)` with states `WAIT_START`, `WAIT_LEN`, `WAIT_DATA`.
- Payload parse entry: `Comm::handlePacket(const uint8_t* buf, uint8_t len)`.

Command payload is TLV-based after `[cmd, seq8]`:

- `TAG_P1 = 0x01`, `TAG_P2 = 0x02`, `TAG_P3 = 0x03`, `TAG_SEQ32 = 0x10`
- Generic form: `[tag][len][value bytes little-endian]`

### 6.2 Buffer and size constraints

- RX buffer: `Comm::_rxBuf[64]` (`firmware/Core/Inc/Comm.h`)
  - In `HAL_UART_RxCpltCallback`, packet is accepted only if `LEN + 2 <= sizeof(_rxBuf)`.
  - Effective max payload accepted by current parser: **62 bytes** (`LEN <= 62`) because the parser stores payload+CRC in `_rxBuf`.
- TX scratch buffer: `Comm::_txBuf[160]` declared in header (current send path uses local stack buffers in `sendFrame`/`sendAckWithSeq32`).
- Length field is 1 byte (`uint8_t`), so on-wire payload max representable is 255 bytes, but current RX parser cap is smaller (62).
- Each status chunk uses a 208-byte local array. With both negotiated records, chunk 0 uses 187 bytes and chunk 1 uses 201 bytes. Each frame adds four bytes for framing and checksum.

### 6.3 Command opcodes (`Orchestrator::CmdType`) and handling

Common parse path for host->MCU commands:

- Parse: `Comm::handlePacket(...)` in `firmware/Core/Src/Comm.cpp`
- Queue/control dispatch: `Orchestrator::enqueueFromISR(...)` in `firmware/Core/Src/Orchestrator.cpp`
- Normal execution switch: `Orchestrator::executeCommand(...)` in `firmware/Core/Src/Orchestrator.cpp`

| Opcode | Name | Direction | Payload fields (TLV) | Parsed/Handled | Emitted/Serialized |
|---|---|---|---|---|---|
| `0x01` | `CMD_LED` | host->MCU | none currently used | `Comm::handlePacket` -> `Orchestrator::executeCommand` (`CMD_LED`) | n/a |
| `0x02` | `CMD_MOVE_X` | host->MCU | `p1=dir`, `p2=steps`, `p3=freqHz` | `executeCommand` (`Stepper::stepperX()->move`) | n/a |
| `0x03` | `CMD_MOVE_Y` | host->MCU | `p1=dir`, `p2=steps`, `p3=freqHz` | `executeCommand` (`Stepper::stepperY()->move`) | n/a |
| `0x04` | `CMD_MOVE_Z` | host->MCU | `p1=dir`, `p2=steps`, `p3=freqHz` | `executeCommand` (`Stepper::stepperZ()->move`) | n/a |
| `0x05` | `CMD_HOME_X` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`MX_STEPPERX_Home`) | n/a |
| `0x06` | `CMD_HOME_Y` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`MX_STEPPERY_Home`) | n/a |
| `0x07` | `CMD_HOME_Z` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`MX_STEPPERZ_Home`) | n/a |
| `0x08` | `CMD_ENABLE_MOTORS` | host->MCU | none | `executeCommand` | n/a |
| `0x09` | `CMD_DISABLE_MOTORS` | host->MCU | none | `executeCommand` | n/a |
| `0x0A` | `CMD_ABS_X` | host->MCU | `p1=sign/dir`, `p2=targetPos`, `p3=freqHz` | `executeCommand` (`Stepper::moveTo`) | n/a |
| `0x0B` | `CMD_ABS_Y` | host->MCU | `p1=sign/dir`, `p2=targetPos`, `p3=freqHz` | `executeCommand` (`Stepper::moveTo`) | n/a |
| `0x0C` | `CMD_ABS_Z` | host->MCU | `p1=sign/dir`, `p2=targetPos`, `p3=freqHz` | `executeCommand` (`Stepper::moveTo`) | n/a |
| `0x0D` | `CMD_REL_XY` | host->MCU | declared only | no `executeCommand` case in current source | n/a |
| `0x0E` | `CMD_ABS_XY` | host->MCU | `p1=x`, `p2=y`, `p3=freqHz` | `executeCommand` (`Gantry::moveTo`) | n/a |
| `0x10` | `CMD_GRIPPER_OPEN` | host->MCU | none | `executeCommand` (`MX_GRIPPER_Open`) | n/a |
| `0x11` | `CMD_GRIPPER_CLOSE` | host->MCU | none | `executeCommand` (`MX_GRIPPER_Close`) | n/a |
| `0x12` | `CMD_GRIPPER_OFF` | host->MCU | none | `executeCommand` (`MX_GRIPPER_ForceOff`) | n/a |
| `0x20` | `CMD_PRINT` | host->MCU | none | `executeCommand` (`Printer::pulsePrint`) | n/a |
| `0x21` | `CMD_REFUEL` | host->MCU | none | `executeCommand` (`Printer::pulseRefuel`) | n/a |
| `0x22` | `CMD_DISPENSE` | host->MCU | `p1=count`, `p2=rateHz`, `p3=0` or negotiated session | `executeCommand` calls `Printer::enqueue` or `enqueueTracked` | tracked outcome `0x59` |
| `0x23` | `CMD_DISPENSE_PRINT` | host->MCU | `p1=count`, `p2=rateHz` | `executeCommand` (`Printer::enqueue(..., PRINT_ONLY)`) | n/a |
| `0x24` | `CMD_DISPENSE_REFUEL` | host->MCU | `p1=count`, `p2=rateHz` | `executeCommand` (`Printer::enqueue(..., REFUEL_ONLY)`) | n/a |
| `0x30` | `CMD_LEDSTRIP_ON` | host->MCU | none | `executeCommand` (`MX_LEDSTRIP_FadeTo`) | n/a |
| `0x31` | `CMD_LEDSTRIP_OFF` | host->MCU | none | `executeCommand` (`MX_LEDSTRIP_FadeTo`) | n/a |
| `0x40` | `CMD_SET_AXIS_MAXSPEED` | host->MCU | `p1=axis`, `p2=maxHz` | `executeCommand` | n/a |
| `0x41` | `CMD_SET_AXIS_ACCEL` | host->MCU | `p1=axis`, `p2=accel` | `executeCommand` | n/a |
| `0x42` | `CMD_SET_AXIS_PROFILE` | host->MCU | `p1=axis`, `p2=profile` | `executeCommand` | n/a |
| `0x43` | `CMD_HOME_XY` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`startHomeAsync`) | n/a |
| `0x44` | `CMD_HOME_PR_BOTH` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`startRegHomeAsync`) | n/a |
| `0x50` | `CMD_WAIT` | host->MCU | `p1=waitMs` | `executeCommand` (`pauseAwareDelayTicks`) | n/a |
| `0x60` | `CMD_ENABLE_PRINT_PROFILE` | host->MCU | `p1=0`: pressure profile on + deferred refresh off; `p1=1`: pressure profile on + fresh 30 s deferred interval; other values are logged and safely treated as refresh off | `executeCommand` | n/a |
| `0x61` | `CMD_DISABLE_PRINT_PROFILE` | host->MCU | none; disables/clears/stops deferred refresh before pressure teardown | `executeCommand` | n/a |
| `0x62` | `CMD_SET_GRIPPER_PARAMS` | host->MCU | `p1=refreshMs`, `p2=pulseMs` | `executeCommand` | n/a |
| `0x65` | `CMD_REFUEL_VACUUM_ENTER` | host->MCU | `p1=targetRaw`, `p2=prepPositionSteps`, `p3=moveHz` | `executeCommand` (`enterRefuelVacuumModeWithAsyncHome`) | dual-port only |
| `0x66` | `CMD_REFUEL_VACUUM_SET_TARGET` | host->MCU | `p1=targetRaw` | `executeCommand` (`regR().setVacuumTargetSafe`) | dual-port only |
| `0x67` | `CMD_REFUEL_VACUUM_EXIT` | host->MCU | `p1=restoreTargetRaw` | `executeCommand` (`regR().exitVacuumMode`) | dual-port only |
| `0x68` | `CMD_SET_REG_RECOVERY_PROFILE` | host->MCU | chunked recovery config in existing `p1/p2/p3` TLVs | `RegulatorProfileCommandPolicy` -> `PressureRegulator::applyRuntimeRecoveryConfig` | RAM-only candidate |
| `0x69` | `CMD_SET_REG_SLEW_PROFILE` | host->MCU | `p1=channel`, `p2=up/down`, `p3=bypassTicks` | `RegulatorProfileCommandPolicy` -> `PressureRegulator::applyRuntimeSlewConfig` | RAM-only candidate |
| `0x6A` | `CMD_SET_REG_READY_PROFILE` | host->MCU | `p1=channel`, `p2=readyTolRaw`, `p3=consecutiveSamples` | `RegulatorProfileCommandPolicy` -> `PressureRegulator::applyRuntimeReadyConfig` | RAM-only candidate |
| `0x6B` | `CMD_RESTORE_REG_PROFILE` | host->MCU | `p1=channelMask`, `p2=source`, `p3=0` | `executeCommand` restores session baseline or firmware defaults | no persistence |
| `0x6C` | `CMD_QUERY_REG_PROFILE` | host->MCU | reserved | `executeCommand` logs reserved/no-op | response TBD |
| `0xC0` | `CMD_INIT_FLASH` | host->MCU | none | `executeCommand` | n/a |
| `0xC1` | `CMD_STOP_FLASH` | host->MCU | none | `executeCommand` | n/a |
| `0xC2` | `CMD_SET_FLASH_DURATION` | host->MCU | `p1=duration` | `executeCommand` (`Flash::setDurationNs`) | n/a |
| `0xC3` | `CMD_SET_FLASH_DELAY` | host->MCU | `p1=delay` | `executeCommand` (`setFlashDelay`) | n/a |
| `0xC4` | `CMD_SET_IMAGING_DROPLETS` | host->MCU | `p1=droplets` | `executeCommand` (`setImagingDroplets`) | n/a |
| `0xD0` | `CMD_SET_PW_PRINT` | host->MCU | `p1=printPulseUs` | `executeCommand` (`Printer::setPrintPulse`) | n/a |
| `0xD1` | `CMD_SET_PW_REFUEL` | host->MCU | `p1=refuelPulseUs` | `executeCommand` (`Printer::setRefuelPulse`) | n/a |
| `0xE0` | `CMD_PR_PRINT` | host->MCU | `p1=targetPressure` | `executeCommand` (`PressureRegulator::regP`) | n/a |
| `0xE1` | `CMD_PR_REFUEL` | host->MCU | `p1=targetPressure` | `executeCommand` (`PressureRegulator::regR`, if dual-port) | n/a |
| `0xE2` | `CMD_HOME_PRINT` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`regP().homeWithValve`) | n/a |
| `0xE3` | `CMD_HOME_REFUEL` | host->MCU | `p1=fastHz`, `p2=slowHz`, `p3=backoffSteps` | `executeCommand` (`regR().homeWithValve`, if dual-port) | n/a |
| `0xE4` | `CMD_P_VALVE_OPEN` | host->MCU | none | `executeCommand` | n/a |
| `0xE5` | `CMD_P_VALVE_CLOSE` | host->MCU | none | `executeCommand` | n/a |
| `0xE6` | `CMD_R_VALVE_OPEN` | host->MCU | none | `executeCommand` (dual-port only) | n/a |
| `0xE7` | `CMD_R_VALVE_CLOSE` | host->MCU | none | `executeCommand` (dual-port only) | n/a |
| `0xE8` | `CMD_P_REG_START` | host->MCU | none | `executeCommand` | n/a |
| `0xE9` | `CMD_P_REG_STOP` | host->MCU | none | `executeCommand` | n/a |
| `0xEA` | `CMD_R_REG_START` | host->MCU | none | `executeCommand` (dual-port only) | n/a |
| `0xEB` | `CMD_R_REG_STOP` | host->MCU | none | `executeCommand` (dual-port only) | n/a |
| `0xEC` | `CMD_PR_PRINT_REL` | host->MCU | `p1=signBool`, `p2=delta` | `executeCommand` (`regP().setRelativeTargetSafe`) | n/a |
| `0xED` | `CMD_PR_REFUEL_REL` | host->MCU | `p1=signBool`, `p2=delta` | `executeCommand` (`regR().setRelativeTargetSafe`, if dual-port) | n/a |
| `0xEE` | `CMD_RESET_PRINT` | host->MCU | none | `executeCommand` (`regP().resetSyringe`) | n/a |
| `0xEF` | `CMD_RESET_REFUEL` | host->MCU | none | `executeCommand` (`regR().resetSyringe`, if dual-port) | n/a |
| `0xF0` | `CMD_PAUSE` | host->MCU | none | handled early in `enqueueFromISR` (not queued) | n/a |
| `0xF1` | `CMD_RESUME` | host->MCU | none | handled early in `enqueueFromISR` (not queued) | n/a |
| `0xF2` | `CMD_CLEAR` | host->MCU | none | handled early in `enqueueFromISR`; ACK in `_run` | emits `CMD_CLEAR_ACK` |
| `0xF3` | `CMD_HELLO` | host->MCU | none | handled early in `enqueueFromISR`; ACK in `_run` | emits `CMD_HELLO_ACK` |
| `0xF5` | `CMD_GOODBYE` | host->MCU | none | handled early in `enqueueFromISR`; shutdown in `_run` | emits `CMD_BYE_ACK`, later `CMD_BYE_DONE` |
| `0xF4` | `CMD_HELLO_ACK` | MCU->host | `[cmd, seq8]` + optional `TAG_SEQ32` | built in `_run` via `sendAckWithSeq32` | `Comm::sendAckWithSeq32` |
| `0xF6` | `CMD_BYE_ACK` | MCU->host | `[cmd, seq8]` + optional `TAG_SEQ32` | built in `_run` via `sendAckWithSeq32` | `Comm::sendAckWithSeq32` |
| `0xF7` | `CMD_CLEAR_ACK` | MCU->host | `[cmd, seq8]` + optional `TAG_SEQ32` | built in `_run` via `sendAckWithSeq32` | `Comm::sendAckWithSeq32` |
| `0xF8` | `CMD_BYE_DONE` | MCU->host | `[cmd, seq8]` + optional `TAG_SEQ32` | built in `performShutdown` | `Comm::sendAckWithSeq32` |
| `0xF9` | `CMD_RESET_REPORT` | MCU->host | reset-report TLVs (below) | built after `HELLO_ACK` when `ResetReportPolicy` says to report | `Comm::sendResetReport` |
| `0x02` | `CMD_STATUS` | MCU->host | status TLVs (below) | built in `Comm::statusTask` | `Comm::sendFrame` |

### 6.4 Reset report tags (`Comm.h` constants)

`CMD_RESET_REPORT` frames are emitted at most once per MCU boot after the first accepted `HELLO` / `HELLO_ACK` path when retained crash state or reset-cause policy requires a report. A later host session on the same boot therefore receives no startup report. TLV value width is encoded by `len`; all multi-byte numeric fields are little-endian. The Python app treats missing optional tags as backward-compatible absent fields. `tools/run_selftest.py` retains a HELLO-sequence/run-ID-matched frame as nullable top-level `startup_reset_report`, including when it shares a serial read with `HELLO_ACK`; top-level `reset_report` remains reserved for a non-startup report that fails the active run closed.

| Tag ID | Name | Width | Source in firmware |
|---|---|---|---|
| `0x10` | `TAG_RESET_SEQ32` | 4 | host/control sequence attached to the report |
| `0x11` | `TAG_RESET_CAUSE` | 1 | `CrashLogSnapshot.resetCause` classified from retained RCC flags |
| `0x12` | `TAG_RESET_FLAGS` | 4 | `CrashLogSnapshot.flags` retained crash-log flags |
| `0x13` | `TAG_RESET_LAST_FAULT` | 1 | `CrashLogSnapshot.lastFault` |
| `0x14` | `TAG_RESET_LAST_TASK` | 1 | `CrashLogSnapshot.lastTask` |
| `0x15` | `TAG_RESET_BOOT_COUNT` | 4 | `CrashLogSnapshot.bootCount` |
| `0x16` | `TAG_RESET_FAULT_COUNT` | 4 | `CrashLogSnapshot.faultCountTotal` |
| `0x17` | `TAG_RESET_WATCHDOG_COUNT` | 4 | `CrashLogSnapshot.watchdogResetCount` |
| `0x18` | `TAG_RESET_WATCHDOG_STICKY_CT` | 4 | `CrashLogSnapshot.watchdogStickyCount` |
| `0x19` | `TAG_RESET_WATCHDOG_RAW_SR` | 4 | `CrashLogSnapshot.watchdogRawStatus` |
| `0x1A` | `TAG_RESET_UPTIME_MS` | 4 | `CrashLogSnapshot.uptimeMs` |
| `0x1B` | `TAG_RESET_BOOT_STAGE` | 1 | `CrashLogSnapshot.bootStage` |
| `0x1C` | `TAG_RESET_RECOVERY_BOOT` | 1 | `CrashLog_IsWatchdogRecoveryBoot()` result |
| `0x1D` | `TAG_RESET_FAULT_STAGE` | 1 | `CrashLogSnapshot.faultStage` |
| `0x1E` | `TAG_RESET_WATCHDOG_LATE_TASK` | 1 | `CrashLogSnapshot.watchdogLateTask` |
| `0x1F` | `TAG_RESET_ACTIVE_COMMAND` | 1 | `CrashLogSnapshot.activeCommand` |
| `0x20` | `TAG_RESET_RCC_FLAGS` | 4 | optional raw `CrashLogSnapshot.resetFlagsRaw`; Python decodes names from `LPWRRSTF`, `WWDGRSTF`, `IWDGRSTF`, `SFTRSTF`, `PORRSTF`, `PINRSTF`, and `BORRSTF` bits |
| `0x21` | `TAG_RESET_TASK_NAME4` | 4 | optional packed 4-byte prefix of the FreeRTOS task name captured by the stack-overflow hook |
| `0x22` | `TAG_RESET_REG_CONTEXT` | 30 | optional packed `RegulatorTelemetryResetContext` retained in `.noinit` SRAM for non-power reset reports |
| `0x23` | `TAG_RESET_FAULT_CONTEXT` | 132 | optional version-2 Cortex-M exception frame, R0-R12, fault/FPU registers, task stack bounds, and X/Y/Z/P/R homing phases/checkpoints |
| `0x24` | `TAG_RESET_XY_MOTION_CONTEXT` | 60 | optional retained gantry-motion failure record for coordinated XY or direct X/Y/Z: reason/status/state/flags, command sequence and uptime, start/target/end positions, requested/emitted edge counts, and completion bits |

`TAG_RESET_REG_CONTEXT` uses `RegulatorTelemetry.h` flag bits (`active`, `homing`, `resetting`, `motion_hold`, `quiet`, `stepping`, `inactive_hold`, `motion_hold_wdg`, `recovery_hold`) and event codes for start/pause, motion-hold enter/exit, home/reset begin/end, quiet begin/end, inner-limit, step-limit, and safety-home transitions.

### Retained fault context

`CrashLog.c` stores `CrashFaultContextRetained` in the linker `NOLOAD` `.noinit` section. The wrapper contains magic, version, size, and an FNV-1a checksum. Fault entry clears magic first, writes the 132-byte context and checksum, executes a memory barrier, and commits magic last. Boot accepts this context whenever the wrapper validates, including after healthy recovery clears `pending`; the existing 20-register RTC record remains the fallback. A healthy boot preserves it. Power/low-power reset classification and a newer incompatible base fault clear it under the existing retention rules.

HardFault, MemManage, BusFault, and UsageFault use GCC naked entries in `stm32f4xx_it.c`. Their first instructions select MSP or PSP from `EXC_RETURN`, save R4-R11, and pass both stack pointers to the non-returning capture path. R0-R3, R12, LR, PC, and xPSR always begin at the hardware-supplied SP. `EXC_RETURN` bit 4 changes only the validated allocation from 8 to 26 words. A core frame is marked valid only when the complete allocation is within registered stack/linker RAM bounds, xPSR has the Thumb bit, and PC is within linker-defined flash or `.RamFunc` executable bounds. Capture also stores CFSR, HFSR, MMFAR, BFAR, FPCCR, FPCAR, CONTROL, BASEPRI, PRIMASK, and FAULTMASK. Configurable fault enables are unchanged.

The version-2 TLV is little-endian. Bytes 0-3 are version, fault kind, task ID, and active command; bytes 4-5 are 16-bit flags; bytes 6-10 are X/Y/Z/P/R phases; bytes 11-15 are X/Y/Z/P/R checkpoints; and bytes 16-19 are CONTROL, BASEPRI, PRIMASK, and FAULTMASK. The remaining 28 words are `EXC_RETURN`, active SP, MSP, PSP, matched stack low/high, R0-R12, LR, PC, xPSR, CFSR, HFSR, MMFAR, BFAR, FPCCR, and FPCAR. Flags identify semantic core-frame validity, extended FPU allocation, task-stack match, valid MMFAR/BFAR, handler mode, stack-allocation validity, saved R4-R11/FPU state, executable PC, Thumb xPSR, and valid checkpoints. Updated hosts also decode 112-byte version-1 records and apply PC/xPSR plausibility checks; unknown or malformed versions are ignored independently of the rest of the report. The maximum report with regulator plus CPU-fault context is 252 bytes. `INCLUDE_uxTaskGetStackHighWaterMark` remains disabled.

### Retained gantry motion context

`Orchestrator::executeAbsoluteXy()` and the shared direct-axis executor capture `XyMotionFaultContext` only after the completion policy classifies a move as `MotionFailure`. Direct `MOVE_X/Y/Z` and `ABS_X/Y/Z` commands complete only when the Stepper reports `Completed`, its final position equals the canonical command target, and its retained target still agrees. Busy/unavailable/invalid starts, profile faults, confirmed limit stops, resume mismatches, and endpoint mismatches therefore cannot retire as successful commands. Capture occurs before motor cancellation and copies the existing bounded executor snapshot; it does not poll, sample periodically, allocate memory, or reset the board. After capture, the orchestrator cancels motion, drains normal queued work, preserves `Last_completed`, advances `Last_retired` and `Current_command` through `Last_accepted`, clears the in-flight marker, and remains paused until a settled CLEAR. This creates an existing-status terminal signature without adding a status tag or changing the wire protocol.

At direct-move start, an already asserted limit may be escaped only by moving away from its home direction; motion toward an asserted limit is rejected. After that exception, any newly confirmed assertion uses the existing 15 ms debounce and terminally aborts the move regardless of direction. Homing retains its specialized limit lifecycle and is not classified by the Orchestrator as a general gantry fault.

The Python host recognizes the terminal signature only when transport is paused without a pause-after watermark, command depth is zero, accepted/retired/current agree beyond completed, and the first local nonterminal command is `RELATIVE_X/Y/Z`, `ABSOLUTE_X/Y/Z`, or `ABSOLUTE_XY`. It also recognizes a retained latch from the first zero-frontier paused status after HELLO. Detection terminally cancels unsent host work and requires a status-confirmed CLEAR followed by the exact `HOME_Z`, `HOME_XY`, `HOME_PR_BOTH` batch before ordinary commands are released.

`CrashLog.c` retains the wrapper in the existing linker `NOLOAD` `.noinit` SRAM pattern with magic/version/size/FNV-1a validation. Power and low-power resets clear it; a newer XY failure overwrites it. On reset-report selection, a pending valid CPU-fault context takes priority. Otherwise, XY context takes priority over a stale CPU-fault frame, while regulator context may accompany either. This keeps the largest XY report at 180 bytes and prevents CPU-fault plus XY context from exceeding the one-byte payload length. A successful reset-report transmission clears the retained XY record; a failed send preserves it for retry.

The version-1 value remains 60 little-endian bytes: eight one-byte header fields; command sequence and capture uptime; signed start, target, and end X/Y positions; then requested X/Y edges, emitted X/Y edges, and done bits. Coordinated XY retains the original interpretation and leaves the reserved header byte zero. A direct-axis record stores its command opcode in that reserved byte and uses the X position/edge slots as generic single-axis values; reason and terminal value `z_limit` are stable additions. Updated app and self-test decoders expose `command_type`, `axis`, `axis_start`, `axis_target`, and `axis_end` for those records, while ignoring missing, malformed, or unsupported versions without rejecting the base reset report. The host classifies any decoded gantry context as actionable and adds it to reset/debug-bundle evidence. Host black-box schema `host_black_box_v2` also copies the already-bounded `LogReader.message_history` only during failure snapshot creation or reset teardown; there is no additional continuous recorder.

`CrashLog_TriggerHardFaultForTest()` and `CrashLog_TriggerExtendedFrameHardFaultForTest()` are debugger-only: neither has a protocol, command, or UI entrypoint. The extended variant executes `vmov s0, s0` before `udf` to exercise the 26-word FPU frame. On a motion-disabled bench, invoke it from a debugger, reconnect, and export the reset bundle. Preserve the exact ELF and map used for the flashed binary, then resolve the captured PC with:

```powershell
arm-none-eabi-addr2line -e firmware/Debug/LabCraft_firmware.elf -f -C 0x08001235
```

Reset-report tags share numeric values with status tags, for example `0x20` / `0x21`, but the tag namespaces are separated by frame opcode (`CMD_RESET_REPORT` vs `CMD_STATUS`).

### Paired dispense result v1

A dual-port board advertises capability bit `0x20` on the existing regulator
v1 handshake (bit `0x10`). The host opts in for each array command by
echoing the nonzero HELLO session in P3. Use SEQ32 and four-byte parameters
for count (1–65,535), frequency (0–65,535, zero retains the setting) and
session. The ISR refuses out-of-range or mismatched tracked requests without
advancing acceptance. P3 zero keeps ordinary paired operation. Imaging,
single-valve commands, SAFE and manual tests have no new completion contract.

[DispenseReceipt.h](../Core/Inc/DispenseReceipt.h) defines the 20-byte
little-endian status value `<II5HBB`. In order it carries session, sequence,
requested pairs, print starts, verified print completions, refuel starts,
verified refuel completions, versioned phase and terminal reason. The phase
is the last electrical boundary after draining an armed timer. An unverified
start might still have physically fired.

| Phase | State at publication |
| --- | --- |
| 0x10 | Complete pair boundary, including zero pairs |
| 0x11 | Print started, rollover unverified |
| 0x12 | Print verified, refuel has not started |
| 0x13 | Refuel started, rollover unverified |

Reasons 1–6 mean complete, canceled, regulator fault, timer failure, gate
timeout and rejected before start. Zero is internal. A failed start never
increments a counter. A verified rollover requires idle timers and the
update flag. A pause retains the active counters. Both execution and resume
require the same successful receipt to retire a tracked command.

The printer task publishes one terminal SRAM snapshot. A canceled command
still waiting in the orchestrator can report zero starts using its pending
count. Both status chunks repeat the result in the originating session while
it is the last accepted command. The next accepted work implicitly acknowledges
it. The app holds subsequent work until the result is saved and the frontier
confirms completion. CLEAR and a regulator fault can still expose the result.
A fresh session cannot claim the old snapshot. No per-pulse traffic or flash writes.

### 6.5 Status telemetry tags (`Comm.h` constants)

`CMD_STATUS` frames are emitted in `Comm::statusTask()` (alternating chunk 0/chunk 1). TLV value width is encoded by `len` (mostly 2 or 4 bytes).

| Tag ID | Name | Emitted? | Source in firmware |
|---|---|---|---|
| `0x10` | `TAG_LED_TOTAL` | not currently emitted | constant in `Comm.h` |
| `0x11` | `TAG_LED_REMAIN` | not currently emitted | constant in `Comm.h` |
| `0x12` | `TAG_PRINT_P` | yes | `PressureSensor::getPrintPressure()` |
| `0x13` | `TAG_REFUEL_P` | yes | `PressureSensor::getRefuelPressure()` |
| `0x14` | `TAG_TAR_PRINT_P` | yes | `PressureRegulator::regP().getTarget()` |
| `0x15` | `TAG_TAR_REFUEL_P` | yes | `PressureRegulator::regR().getTarget()` (dual-port) |
| `0x20` | `TAG_X_POS` | yes | `Gantry::getPosition().x` |
| `0x21` | `TAG_Y_POS` | yes | `Gantry::getPosition().y` |
| `0x22` | `TAG_Z_POS` | yes | `Gantry::getPosition().z` |
| `0x23` | `TAG_P_POS` | yes | `Stepper::stepperP()->getPosition()` |
| `0x24` | `TAG_R_POS` | yes | `Stepper::stepperR()->getPosition()` (dual-port) |
| `0x25` | `TAG_TAR_X_POS` | yes | `Stepper::stepperX()->getTargetPosition()` |
| `0x26` | `TAG_TAR_Y_POS` | yes | `Stepper::stepperY()->getTargetPosition()` |
| `0x27` | `TAG_TAR_Z_POS` | yes | `Stepper::stepperZ()->getTargetPosition()` |
| `0x28` | `TAG_TAR_P_POS` | not currently emitted | constant in `Comm.h` |
| `0x29` | `TAG_TAR_R_POS` | not currently emitted | constant in `Comm.h` |
| `0x30` | `TAG_DROP_TOTAL` | yes | `Printer::getTotalDispensed()` |
| `0x31` | `TAG_DROP_REMAIN` | yes | `Printer::getRemaining()` |
| `0x32` | `TAG_PRINT_PW` | yes | `Printer::getPrintPulse()` |
| `0x33` | `TAG_REFUEL_PW` | yes | `Printer::getRefuelPulse()` |
| `0x34` | `TAG_DISP_FREQ` | yes | `Printer::getDispenseHz()` |
| `0x40` | `TAG_ACTIVE_P` | yes | `PressureRegulator::regP().isActive()` |
| `0x41` | `TAG_ACTIVE_R` | yes | `PressureRegulator::regR().isActive()` |
| `0x50` | `TAG_CMD_DEPTH` | yes | `Orchestrator::getCommandDepth()` |
| `0x51` | `TAG_LAST_CMD` | yes | `Orchestrator::getLastCmdNum()` |
| `0x52` | `TAG_CURR_CMD` | yes | `Orchestrator::getCurrentCmdNum()` |
| `0x58` | `TAG_REGULATOR_MOTION` | negotiated | `Orchestrator::packRegulatorStatus()` |
| `0x59` | `TAG_DISPENSE_RESULT` | tracked paired result | `Orchestrator::snapshotDispense()` |
| `0x60` | `TAG_FLASH_NUM` | yes | `Flash::getPulses()` |
| `0x61` | `TAG_FLASH_WIDTH` | yes | `Flash::getPulseDuration()` |
| `0x62` | `TAG_FLASH_DELAY` | yes | `Orchestrator::getFlashDelay()` |
| `0x63` | `TAG_FLASH_DROPS` | yes | `Orchestrator::getImagingDroplets()` |
| `0x64` | `TAG_EXT_COUNT` | yes | `Orchestrator::getExtCount()` |
| `0x70` | `TAG_X_MAX_HZ` | yes | `Stepper::stepperX()->maxSpeedHz()` |
| `0x71` | `TAG_Y_MAX_HZ` | yes | `Stepper::stepperY()->maxSpeedHz()` |
| `0x72` | `TAG_Z_MAX_HZ` | yes | `Stepper::stepperZ()->maxSpeedHz()` |
| `0x73` | `TAG_X_ACCEL` | yes | `Stepper::stepperX()->accelStepsPerSec2()` |
| `0x74` | `TAG_Y_ACCEL` | yes | `Stepper::stepperY()->accelStepsPerSec2()` |
| `0x75` | `TAG_Z_ACCEL` | yes | `Stepper::stepperZ()->accelStepsPerSec2()` |
| `0x80` | `TAG_GRIP_PULSE` | yes | `Gripper::getPulseDurationMs()` |
| `0x81` | `TAG_GRIP_REFRESH` | yes | `Gripper::getRefreshPeriodMs()` |
| `0x90` | `TAG_ORCH_STACK_HWM` | yes | `Orchestrator::getOrchStackHwmWords()` |
| `0x91` | `TAG_ORCH_STACK_PHASE` | yes | `Orchestrator::getOrchStackPhase()` |
| `0x92` | `TAG_ORCH_STACK_CMD` | yes | `Orchestrator::getOrchStackCmdNum()` |

### 6.6 Golden vector opportunities for `tests_host`

Pure host-side encode/decode vectors that do not require HAL peripherals:

1. **Frame parser vectors (`Comm` RX state machine + CRC):**
   - Valid frame with `CMD_HELLO`, no TLVs.
   - Valid frame with `CMD_MOVE_X` + TLVs `P1/P2/P3` + `SEQ32`.
   - Corrupt CRC frame (must be ignored).
   - Oversize LEN frame (`LEN=63+`) rejected by current RX bound.
   - Truncated TLV (`tag,len` but short value) should stop parsing safely.

2. **ACK encode vectors (`sendAckWithSeq32`):**
   - `includeSeq32=false` yields payload `[ack, seq8]`.
   - `includeSeq32=true` yields `[ack, seq8, TAG_SEQ32, 4, seq32_le]`.
   - Golden CRC bytes for each payload variant.

3. **Status TLV serialization vectors (`statusTask` payload construction helpers):**
   - Verify TLV byte layout and little-endian encoding for representative signed and unsigned values.
   - Verify chunk split (`CHUNK_0` vs `CHUNK_1`) command byte + tag ordering stability.

4. **Opcode-to-action decode vectors (`Orchestrator::executeCommand` extraction target):**
   - Table-driven tests asserting command -> expected action parameters (e.g., `CMD_SET_AXIS_MAXSPEED`, `CMD_WAIT`, `CMD_PR_PRINT_REL`).
   - Unknown opcode falls into default path without crash.

5. **Session-control vectors:**
   - `CMD_HELLO` triggers ACK intent and state reset behavior.
   - `CMD_GOODBYE` triggers ACK then BYE_DONE path.
   - `CMD_CLEAR` triggers queue reset intent and CLEAR_ACK path.

6. **Pressure self-test/trace vectors:**
   - `tools/run_selftest.py` decodes pressure trace sample/event chunks from `CMD_SELFTEST_RESULT` frames.
   - FULL diagnostic runs can enable raw pressure-trace export with `--pressure-trace`, which writes separate `*_trace_<test_id>.json` artifacts next to the main self-test report.
   - Regulator calibration can request custom selector `2110` through `--pressure-trace-custom` with channel, pressure, pulse width, pulse count, and frequency arguments; fixed selectors `2101`-`2104` remain unchanged.

Notes:

- `Comm.h` declares `onRxByte/onRxBytes`, `txWrite`, and `sendFramed`, but current `Comm.cpp` send/parse paths are through `HAL_UART_RxCpltCallback`, `handlePacket`, `sendFrame`, and `sendAckWithSeq32`.
- `comm_usb_bridge.h` declares USB bridge hooks; implementations are not present in current `Core/Src` tree.
