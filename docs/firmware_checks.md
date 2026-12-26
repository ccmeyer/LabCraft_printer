# Firmware builds and diagnostics

Use [firmware validation](../firmware/AGENTS.md#required-local-validation) to select a build.
The diagnostic and attended procedures below are separate from a local build.
Run command examples from the repository root.

## Firmware Local Checks

Prerequisites:

- CMake available on `PATH`
- STM32CubeIDE installed at `C:\ST\STM32CubeIDE_1.18.1\STM32CubeIDE`, or pass `-CubeIde` to `firmware/scripts/build_firmware_headless.ps1`

The integration gate runs the host firmware tests and builds the Production diagnostics profile with the F446 Debug compiler settings. It publishes the verified binary to `firmware/artifacts/LabCraft_firmware.bin`.

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
```

For Debug Production, Pressure, PressureLimitRefuel and PressureLimitPrint,
the gate uses the [worktree Python environment](windows_worktrees.md)
before copying the binary. It requires at least 2,048 bytes of linked main
stack, checks the actual linker location change separately from the heap,
and matches the initial stack pointer and the current Debug `_sbrk` literal
pool against the image. A different compiler layout requires review.
See the [M9C.5 verification](m9c5_main_stack.md) for the limits of this check.

The Production gate also uses the worktree Python environment
to check the linked ARM listing against the binary and estimate flash, RAM and
task stack margins. It fails on an image mismatch or an exhausted modeled
budget. To inspect the largest estimated call chain for each task after a build,
run

```powershell
.\env\Scripts\python.exe firmware/scripts/check_firmware_resources.py --paths
```

Use these estimates to catch regressions between builds. The check counts
fixed stack frames and known FreeRTOS timer callbacks, with a 208-byte
allowance for a context save. It cannot certify runtime stack use, interrupt
stack headroom, available heap or scheduling latency. See the
[qualification plan](tmc2208_production_reliability_plan.md#45a--correct-stack-risks-vacuum-validation-and-regulator-synchronization).

The firmware scripts resolve the project from the repo checkout, so moved workspaces do not need script edits. If the headless build reports that the project cannot be found, verify the checkout path and rerun the build script with an explicit project path:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 `
  -Config Debug `
  -ProjectDir C:\Users\conar\LabCraft_printer\firmware
```

## Optional diagnostic profiles

For regulator qualification, the Pressure profile adds the existing attended 2149 probe and 2104 workload with trace and home measurements to Production. The [2104 timing checks](pi_development_workflow_plan.md#lab-18-attended-open-air-2104) require verified one-shot completion and microsecond spacing. Historical images without the timing marker cannot start this pilot. Build it in isolation with

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile Pressure
```

### Session recorder

Use **Production** for normal use and routine qualification. It shares the
[v5 performance summary](hil_9e_exit_evidence.md) with Pressure, while
retaining Production's command restrictions. The build verifies both
recorder markers and the absence of bench-only selectors on Production.
Staged profiles and Developer omit the recorder.

The recorder collects bounded counters in RAM from HELLO. Capture USART1
on the separate debug adapter through the matching numbered `[Perf]` end
line. Passive recording adds no periodic traffic. After an orderly
GOODBYE and BYE_DONE it scans task margins and exports the summary. A
missing or stalled logger, new HELLO, CLEAR or second GOODBYE can truncate
the export. A reset can leave no summary. Preserve the available log and
crash evidence. Missing lines, nonzero flags or an unmatched session leave
the affected measurements unverified. Review performance after the run.

#### Connected snapshots

The M56 Production build advertises capability bit 6 in an opted-in
regulator HELLO. A connected application can request an intermediate
measurement without CLEAR, GOODBYE, homing or reconnecting. The existing
shutdown summary still covers the entire session.

| Control | Purpose | Availability |
| --- | --- | --- |
| `GET_DIAGNOSTICS` (0x70), P2 = 0 | Copy current counters, heap, timing maxima and interval counts | Idle command path. Steady pressure regulation can continue. |
| `GET_DIAGNOSTICS` (0x70), P2 = 1 | Include a task stack scan | Idle with regulators inactive |
| `RESET_DIAGNOSTICS` (0x71), P2 = 0 | Mark a new interval and report its baseline | Same idle conditions as a full snapshot |

Use the app control sequence space. A canonical request contains the
opcode, low sequence byte, high-bit SEQ32, P1 with the current regulator
session, and P2, each TLV value four bytes. ACK 0x72 echoes SEQ32 and
reports accepted or busy. Only one reservation can be pending. A conflicting
command or an unserved reservation after 100 ms invalidates it. Never retry
automatically. Malformed or unsupported frames can receive no reply.

An accepted request still needs a complete numbered `[Diag]` report on
USART1. The recorder sends one line per service opportunity on an idle
logger, with a 1.5 s export budget. Stop and session changes can truncate
it. RESET preserves fault history, task and heap low-water marks, pulse
anchors, all session totals and shutdown evidence. Interval counts include
observations completed since the mark. Their first gap can start before it.
Timing maxima remain cumulative.

For physical qualification compare the same workload with and without
checkpoints on the exact candidate. Retain the copy time, scheduler
suspension during the scan, maximum intermediate line formatting and
enqueue time, and elapsed time to the final line. Compare command, status,
regulator and pulse timing against matched runs. The last line and actual
UART delivery are outside the line timing. Validate stop responsiveness,
loss of the debug reader and incomplete reports separately. Offline tests
cannot establish this overhead on LC-001.

#### Profile differences

For arrays, count starts and intervals within each dispensing command.
Production reports zero single-train peak windows. Only Pressure captures
those windows and the extra 2104 trace snapshots. Both profiles keep the
[first rejected reading](hil_6e3d1_rejections.md), the [shutdown vent
window](hil_8e7e_recorder.md) and space for one monitored vacuum exit.
See the [qualification plan](m9_qualification_plan.md#choosing-the-next-check)
for the Production evidence still needed. A v5 marker alone grants no
access to historical trials. Only the reviewed Pressure v5 build can proceed to
[C01](pi_development_workflow_plan.md#c01-on-lc-001),
[C02](pi_development_workflow_plan.md#c02-on-lc-001),
[C03](hil_9k_c03.md), [C04](hil_9m_c04.md) or [D12](hil_9o_d12.md).
Each needs a separate pin and operator grant.
C02 through C04 and D12 check the preceding journal on the same Pi boot.

The ignored output is `firmware/artifacts/pressure/LabCraft_firmware_pressure.bin`. For the M1B.3A variant use

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile PressureHome
```

This produces `firmware/artifacts/pressure/LabCraft_firmware_pressure_home.bin`. All optional profiles leave the tracked Production binary alone. HIL requires a separate reviewed candidate commit with the exact built bytes at the canonical artifact path. Never merge the bench image into the release branch. See the [attended workflow](pi_development_workflow_plan.md#lab-18-attended-open-air-2104).

For [M1B.3B staged automatic home](pi_development_workflow_plan.md#staged-automatic-home), build each fixed bench profile separately.

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile PressureLimitRefuel
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile PressureLimitPrint
```

These produce `LabCraft_firmware_limit_refuel.bin` and `LabCraft_firmware_limit_print.bin` under the ignored `firmware/artifacts/pressure/` directory. Run the standard passive service checks with motor power inhibited before each attended powered trial. Leave both extent switches released. No manual presses are required. The powered test checks for released inputs before homing and monitors the real switches and step limit throughout.

Use `--staged-home print` for 1.0 psi, 2,500 µs and up to 1,300 starts, or `--staged-home refuel` for 0.5 psi, 3,000 µs and up to 1,000 starts. Both request 20 Hz with an 80 s limit including the three pulses after recovery. Use the matching candidate and a separate powered grant. Never combine this with repeats or reduced home.

For the staged print trial only, initial setup accepts 100 ms within 2,512 ±44 sensor counts (about 1.0 ±0.05 psi). Each pulse and post-home readiness still require the normal ±4 counts. Refuel retains its ±8-count tolerance. The Pi and Windows check the setup and recovery readings separately.

To build the full Developer diagnostics with the same compiler settings, select that profile explicitly:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile Developer
```

Developer builds use a fresh temporary CubeIDE project and publish to the ignored `firmware/artifacts/developer/LabCraft_firmware_developer.bin`. The legacy Windows HIL script explicitly builds this profile. Both gates report the profile, size, SHA-256 and paths. The ELF and link map are beside the raw build output. For a standalone Production comparison, pass `-ProductionBuildDirectory <new-external-directory>` to `build_firmware_headless.ps1`. This writes the comparison project and its `artifacts/LabCraft_firmware_production.bin` under that directory.

Both profiles support ordinary SAFE recovery and the app calibration selections 2101–2104 and 2110. The non-actuating service observations use `tools/run_selftest.py` with `--profile SAFE` and `--service-check sample-timing`, `ambient-pressure` or `driver-config`. The collector requires the selected result ID and name from the current run. [Profile measurements and verification](../firmware/docs/audit/production_diagnostic_profile_build.md)

## Device verification

**Authorized tests only.** Use the [shared Pi procedure](pi_development.md) for development.
Confirm the actual machine, fixture, revision and granted operations. Example hosts,
commands and prior approvals confer no authority. Simulation cannot certify hardware.
Run command examples from the repository root.

For powered LC-001 Production selector 2019 use the timed Windows command with `--envelope-candidate`. The Pi owns the run and supervises MCU communication during a Windows disconnect. Windows reconnects to retrieve the original journal. If the Windows command exited, use `-StatusOf` with its original receipt. The operator terminal can rejoin the same UUID and accepts `Y` or `N` followed by Enter at each physical check for the head-free fixture, clearance before long Z travel, and standstill and inhibited motor power before release recovery. Each prompt retains its original deadline. The service manifest also supports offline analysis of the resulting report. Developer motion uses `motion_envelope_v1`. [Attended Production motion procedure](pi_development_workflow_plan.md#attended-production-motion-2019)

For one familiar-head calibration and full print in the visible LC-001 app, use `tools/run_pi_development_hardware.ps1 -Action Operator-Print`. This session uses an isolated copy of the released geometry, one exclusive app handoff, an attended unload and vent check, and verified release recovery. [Operator print procedure](pi_development_workflow_plan.md#attended-production-operator-print)

### Watchdog evidence and no-motion soak

The production firmware creates the watchdog supervisor during startup but
arms IWDG only after the first accepted `HELLO`. The timeout remains 4 seconds,
the supervisor period 100 ms, and healthy recovery requires 10 continuous
seconds. A healthy recovery clears only `pending`; SAFE result `1041` can pass
with `pending=0` while still reporting the last historical fault and late task.

`tools/run_selftest.py` writes two separate nullable fields. A reset report
that matches the HELLO sequence and run ID is stored in
`startup_reset_report` and does not abort SAFE. `reset_report` remains the
fail-closed evidence field for a non-startup report observed during execution.
Firmware sends the startup report at most once per MCU boot, so its absence on
a second SAFE run without an MCU reset is expected.

For the watchdog evidence milestone, do not move any axis or actuate pressure.
After flashing the matching binary, wait at least 15 seconds before the first
HELLO, then run:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile SAFE --out hil_reports/watchdog_soak_initial.json
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile SAFE --out hil_reports/watchdog_soak_same_boot.json
```

After GOODBYE, leave the MCU powered and idle for 30 minutes, then repeat SAFE
to a new report; perform three intervals total. Compare result `1041` metrics
`boot`, `fault_ct`, and `wdg_ct`, and require result `1042` to remain armed with
all required participants live. If a reset reproduces, retain the first
post-reset report before waiting at least 12 seconds and running SAFE again;
the later run must show `pending=0` while preserving the same historical
`fault=wdt` and `wdg_late` evidence. Stop for a reset loop, missing HELLO,
corrupt evidence, or unexplained counter changes.

### Self-test scheduler and pressure-watchdog A/B diagnostic

For cooperative self-tests, each synchronous result/progress transmission and
its one-tick delay execute under a scoped pressure-priority guard. Tick-level
time slicing lets the pressure task interrupt polling UART transmission and
finish an in-progress I2C transaction or recovery without time-slicing the
emitter against the idle task. The orchestrator's original priority is restored
after every frame. Cooperative self-test frames use a local 50 ms UART timeout
to cover that intentional time slicing; normal communication and the no-yield
control retain 25 ms. A failed result transmission latches incomplete evidence.
This is the default for SAFE, FULL, and focused diagnostics;
selector `1039` retains the original high-priority/no-yield behavior, and
ordinary command/status traffic is unchanged.
SAFE adds result `1044 pressure_wdg_context_safe` and final result
`1043 selftest_scheduler_safe`, so an ordinary SAFE run now reports 30 rows.
Result `1043` records result-frame/yield counts, UART blocking time, live
pressure-task gap/age/phase, I2C failure/recovery deltas, and stack headroom.
Result `1044` exposes the checksummed `.noinit` pressure context retained when
the watchdog identifies the pressure task as late. A context is required only
for a still-pending pressure watchdog fault under the same firmware image;
power cycles and flashing a different image may invalidate `.noinit`.

Both rows also report lightweight I2C failure detail as `h`, `r`, `x`, and `e`:
`h=0` means no failed read in the current diagnostic window, while `1`, `2`,
and `3` are the STM32 HAL `ERROR`, `BUSY`, and `TIMEOUT` results; `r` is the
failed receive call's elapsed milliseconds; and `x` is the active or most
recent read-recovery wall time. `e` is the failure-only result of
`HAL_I2C_GetError()`: timeout is 32, acknowledge failure 4, bus error 1, and
arbitration loss 2; combined errors are bitwise sums. The recovery sequence intentionally requests
20 one-tick delays, so `max(0, x-20)` includes scheduling stretch plus its
small GPIO and HAL reinitialization cost. This is not continuous task tracing.
The successful read path adds only two `HAL_GetTick()` reads and a subtraction;
the error-mask read and detail-state writes occur only after an I2C read
failure. Durations saturate and fail evidence closed above 999 ms. No UART logging,
mutex, allocation, new delay, or stack scan was added to the pressure loop.
The global `INCLUDE_uxTaskGetStackHighWaterMark` setting remains disabled.

Selectors `1039` and `1038` run the identical non-destructive SAFE inventory
with no-yield and cooperative scheduling respectively. They do not move axes,
change pressure targets, or actuate valves:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile SAFE --selftest-scheduler-no-yield-suite --timeout-ms 240000 --out hil_reports/selftest_scheduler_a1.json
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile SAFE --selftest-scheduler-cooperative-suite --timeout-ms 240000 --out hil_reports/selftest_scheduler_b1.json
```

Run six arms in `A-B, B-A, A-B` order, waiting at least six seconds after each
arm. Normalize A with `selftest_scheduler_no_yield_v1` and B with
`selftest_scheduler_cooperative_v1`, then compare all reports:

```bash
python3 -m tools.qualification.cli --manifest selftest_scheduler_no_yield_v1 --raw-report <A1.json> --output-root hil_reports/qualification
python3 -m tools.qualification.cli --manifest selftest_scheduler_cooperative_v1 --raw-report <B1.json> --output-root hil_reports/qualification
python3 tools/compare_selftest_scheduler_ab.py \
  <A1.json> <B1.json> <B2.json> <A2.json> <A3.json> <B3.json> \
  --final-safe <final_safe.json> \
  --out hil_reports/selftest_scheduler_ab_comparison.json
```

The cooperative manifest requires `rf=yc=29`, pressure gap and current age no
greater than 125 ms, no I2C failure/recovery delta, complete unsaturated
evidence, and clean host checks. The pressure-sensor watchdog participant has
a 500 ms deadline so one complete recovery retains substantial reset margin;
the 125 ms qualification gates remain unchanged and prevent the larger
watchdog window from accepting degraded normal scheduling. If MSBuild reports
`FileTracker` access denied during local checks,
rerun the firmware script from a normal non-sandboxed PowerShell session.
