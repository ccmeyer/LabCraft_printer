# Six TMC2209 consolidation on LC-001

## Scope and reproducibility

The starting point is `6ae9437e` on `codex/six-driver-uart`. The comparison starts at integration commit `4e4f428a`. The 69 commits changed 102 files, with 15,171 insertions and 477 deletions. Reproduce the inventory with `git diff --numstat 4e4f428a 6ae9437e` and `git log --reverse --oneline 4e4f428a..6ae9437e`. Source counts include tests, documentation and tooling. Use linked images for resource decisions.

### Baseline measured at 6ae9437e

Debug, STM32CubeIDE 1.18.1, same linker script and optimization settings for each build. Use `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug` for Production and the host suite (621 passed). Use `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile SixDriver` and repeat with `Developer`. The tracked starting binary is a special qualification build. These builds are offline comparisons only.

| Original profile | Flash .bin | .data | size bss | Linked RAM | Flash free |
| --- | ---: | ---: | ---: | ---: | ---: |
| Production, shared 2208 | 312368 | 1608 | 95592 | 97200 | 80848 |
| Developer, shared 2208 | 374544 | 1608 | 95600 | 97208 | 18672 |
| SixDriver, leased 2209 | 348208 | 1728 | 96160 | 97888 | 45008 |

Bytes. The linker allows 393216 flash and 131072 RAM. Binary length includes padding. RAM is GNU size data + bss including NOLOAD sections and linker reservations. This does not measure peak stack use or RTOS heap consumption. Rebuilt images contain a fresh timestamp.

### Experiment archive

The exact source, original test cases and fixture instructions remain available with `git show <commit>:<path>`. Historical binaries and grants have no authority on the rewired printer. Preserve external HIL evidence and the original branch.

| Reference | Purpose | Disposition |
| --- | --- | --- |
| 61944960 through 8e38e03a | Disabled socket checkout, pull-up-free single-wire transport and TIM11 | Keep transport, stop reasons, CRC and timeout tests |
| 630c7f99, 9626bd2b, 07d260ad | Unloaded motor, speed and sensitive DIAG proof | Archive motion recipes. Keep pending-edge and UART failure tests |
| 5a29b998 through 878a2d1f | Selector 2750, temporary Y reroute, sled, foam, manual scoring and free moves | Archive fixtures, keep normal-load false-stop coverage in 2019 |
| db9f4520 through 246c37a7 | DRIVER1, shared bus, padded and home-side trials | Keep latched stop, queue retirement and direct/coordinated tests. Remove frame exemptions |
| 71f70431 through 8ffc5835 | Dual X, threshold searches and supported Z proof | Preserve separate DIAG sources and holding behavior. Revisit deliberate contact only in a separate attended engineering build |
| 9ede52bc, 970390e9, 123e5a01 | Native UART, reset reports, XYZ protection | Extend to six private lines. Keep boot evidence and overhead counters |
| 90c45f25 through f0c37892 | 2097 timing, interrupt optimization, production homing | Keep normal timer path, 25-unit bound, homing vs drift separation, camera and motion manifest alignment |
| b685792a through 6ae9437e | P/R isolation, 2148, 2104, 2019, Pi continuity | Keep individual home evidence, pressure freshness, staged test targets and motion failure diagnostics |

### Design decisions

- One fixed socket map and one command-task UART owner. Verify every identity and cross-check counters with all bridges disabled. No UART polling while moving. Keep MRES 3, double edge, original currents and timings. Both X drivers use 24, Y uses 20 and Z uses 16. P and R have both StallGuard registers cleared.
- Keep native application operation separate from single-fixture HIL. A service lease cannot grant application operation. A fault blocks further dispatch and preserves Z holding phase. Reinitialize and home after recovery. Keep the 2208 build explicit, with no automatic driver fallback.
- Retire temporary target paths via Git history. Keep the active evidence readers, leases, Windows prompts and recovery checks. Archive fixture-specific scoring with the corresponding firmware. Review candidate bytes and the hardware scope before admitting a new session.
- Hardware qualification remains separate. Repeat at least ten XY home cycles with switch release and per-axis diagnostics because the earlier Y event remains unexplained. Then qualify 2019, 2097, 2148/2104, application reconnect and Clear Queue, trace export, head calibration and a full array. Confirm stack margin, no UART activity in motion and no false trips. Physical threshold performance is still provisional. Keep motor power inhibited on the old released image with the isolated wiring.

## Consolidated builds

The tracked Debug image now targets the [six private TMC2209 lines](lc001_gantry_stallguard_wiring.md#six-independent-tmc2209-uarts) in application mode. The name Production describes the diagnostic subset. The image has only been tested offline. The original branch, deployed release and physical printer remain unchanged. The host changes below apply to new qualification commits only.

| Debug hardware and diagnostics | Flash .bin | .data | size bss | Linked RAM | Flash free | RAM free |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Native2209 Production | 332368 | 1656 | 96072 | 97728 | 60848 | 33344 |
| Native2209 SixDriver | 335448 | 1656 | 96072 | 97728 | 57768 | 33344 |
| Native2209 Developer | 376096 | 1656 | 96072 | 97728 | 17120 | 33344 |
| Native2209 GantryTiming | 329744 | 1656 | 96328 | 97984 | 63472 | 33088 |
| Legacy2208 Production | 312264 | 1608 | 95592 | 97200 | 80952 | 33872 |
| Legacy2208 Developer | 374496 | 1608 | 95600 | 97208 | 18720 | 33864 |

All sizes in bytes. Same toolchain, Debug optimization and memory regions as the baseline.

- **Equivalent six-driver qualification.** SixDriver saves 12,760 flash and 160 linked RAM bytes versus the original SixDriver. This includes the removal of experimental firmware. The size of deleted source alone does not predict the linked savings.
- **Tracked binary.** Native application Production saves 15,840 flash and 160 RAM bytes versus the prior tracked qualification build. These images serve different purposes. The full savings cannot be attributed to cleanup alone.
- **Application comparison.** The previous default Production build used shared TMC2208s. Upgrading to native Production costs 20,000 flash and 528 RAM bytes versus that build. There was no general six-driver application baseline. Developer has just 17,120 free flash bytes. Keep expensive instrumentation in focused profiles.
- **Continuity.** Rebuilding Production and Developer for the old wiring saves 104 and 48 flash bytes respectively, with unchanged RAM.

### Ownership and verification

The default gate is `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug`. Only the default Production image updates the tracked path. To reproduce the additional images use `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile SixDriver` and substitute `Developer` or `GantryTiming`. Use `-HardwareProfile Legacy2208` only with Production or Developer for the old wiring. These comparison images go under the ignored `firmware/artifacts/developer/` directory. The legacy Windows launcher explicitly requests Legacy2208 Developer.

- The [command task](../Core/Src/Orchestrator.cpp) examines the queued command before dispatch. The first app command requiring the motors opens the application scope with every bridge disabled. It rechecks cancellation before dispatch. Disable and shutdown discard that checkout. The next activation requires another successful checkout. Passive SAFE and probes do not open this scope.
- [MotorGuard](../Core/Src/MotorGuard.cpp) and [SixDriverPolicy](../Core/Inc/SixDriverPolicy.h) check all identities before writing, verify individual register writes, and compare all six final counters, including wraparound. The shared TIM11 transport releases the line and stops its interrupts between frames. Continued readiness checks use DIAG levels, pending bits, routing and unchanged UART counts. No continuous serial polling is required.
- The first setup failure or DIAG trip latches a fault. A DIAG stop inhibits both X bridges, Y and P/R. Z stops stepping without a final cleanup transition. Queued work cannot restart motion through Clear Queue or reconnect. A regulator drive fault also blocks pressure pulses. Normal optical limits stay active. No experimental frame-contact exemption remains.
- The [selector policy](../Core/Inc/DiagnosticProfile.h) retains SAFE, 1054, 2210, pressure calibration and trace selections 2101–2104 and 2110. Native 2019 uses a separate service scope on a fresh boot. Native builds reject unnamed FULL, old driver-config 2090 and experimental selectors. Legacy benchmarks 2078 and 2099 remain on Legacy2208 Developer. The native timing check is 2097 on GantryTiming.
- SixDriver admits only the 2019 gantry or 2149 regulator suite per boot in addition to non-actuating checks. Selector 2149 includes independent 2148 home evidence, R then P readiness and the 2104 pulse train. GantryTiming isolates the instrumented 2097 sequence. Neither fixture image admits normal application motion.

The final Debug gate passed 563 C++ host tests. The smaller suite retires experiment-only cases and retains the applicable wire, counter, isolation, interlock, queue, step timing, home, configuration and lease regressions. The two disjoint Python groups passed 244 and 227 tests (471 total). They exercise firmware bindings, build selection, motion contracts and simulated host sessions. The PowerShell argument test ran as an offline dry run outside the sandbox after the sandbox denied script execution. No hardware or live Pi workflow ran.

Reproduce with the worktree test helper from the repository root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_motor_guard_bindings.py','tests/test_attended_pressure.py','tests/test_service_motion.py')
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_build_firmware_headless.py','tests/test_run_selftest_trace.py','tests/test_coordinated_xy_performance_contract.py','tests/test_qualification_suites.py','tests/test_run_selftest_camera_benchmark.py','tests/test_hil_safe_pilot.py','tests/test_timed_safe_pilot.py')
```

The Milestone 2 Production binary at `1bd41dfa` has SHA-256 `e806d6b17b734f583719b1ed1c82573608a808cb24c1956c46d46abb1b7d2132`. The generated Debug binary and staged artifact matched byte for byte. A rebuild includes a new timestamp.

All six builds linked successfully. The three existing warnings are an unused watchdog diagnostic and two C++17 extension warnings in `callbacks.cpp`. Inspection with `arm-none-eabi-nm -C` found MotorGuard and no TMC2208, Socket6, Driver1Y, Driver1Search, FrameStop or DualX symbols in any native ELF. The legacy builds contain TMC2208 symbols and omit MotorGuard. The compiler's static frame for `DiagnosticsRunner::runSelfTest` is 3,120 bytes for both SixDriver builds, 3,112 for native Production, 3,712 for native Developer and 2,680 for GantryTiming. These are single-function frames. Verify task high-water marks and timing on target.

### Next gates and rollback

Keep the development branch local until publication is requested. Use separate reviewed qualification commits and the [six-driver procedure](../../docs/pi_development_workflow_plan.md#six-driver-qualification-on-lc-001) for physical work. A successful offline build does not establish driver communication, mechanical stall detection, motion quality or application behavior. Include the repeat-home campaign above before accepting the Y result. Continue to require fresh attended authorization and verified release recovery.

For source rollback use the retained revision `6ae9437e` and its matched artifact. That artifact is a single-suite qualification image. For physical recovery use the approved released bytes and SAFE checks with motor power inhibited. The old release requires the original harness for powered use. No new test authorizations are implied.

## Milestone 3 host and HIL consolidation

The [timed Windows command](../../tools/run_timed_safe_pilot.py) uses the [PowerShell entry point](../../tools/run_pi_development_firmware.ps1) and [Pi supervisor](../../tools/pi_development_firmware.py). The [shared contract](../../tools/hil_pilot_contract.py) binds each action to one grant, session UUID and qualification image. The [collector](../../tools/attended_pressure.py) consumes one action-specific permit before sending FULL START. A lost reply cannot authorize a second start. The Pi owns the machine, monitors the MCU and retains the report. The operator can rejoin the original terminal. Rejoining preserves the original deadlines.

| Workload | Retained evidence | Windows replay |
| --- | --- | --- |
| SixDriver 2019 | Per-axis home failures, reversals, diagonals, live long-Z clearance, triggered-switch homes, DIAG and standstill | [Motion checks](../../tools/service_motion.py) |
| GantryTiming 2097 | Home repeatability versus post-move drift, 25-unit limit, twelve legs, timer restarts, interrupt timing, DIAG and standstill | [Timing checks](../../tools/service_motion.py) |
| SixDriver 2149 | Both 2148 home records, R then P readiness, 2104 alternating train and pressure freshness | [Pressure checks](../../tools/pressure_cadence_report.py) |

All three require matching SAFE, selector probe and FULL build/boot witnesses. Verify six independent IFCNT deltas, 156 transfers and the final idle record against the suite's row sequence. An MCU fault, missing evidence, wrong image, changed boot, stale permit or incorrect power handoff fails qualification. A failed test remains failed even if release recovery succeeds. SAFE-only campaigns, operator print, transport, passive diagnostics and the separate 2002 regression keep their own image and fixture requirements. Their old hardware assumptions require review before use on a changed machine.

### Image custody

These SHA-256 pins identify the reviewed offline Debug qualification builds. They are eligible only when the exact bytes are reviewed and committed at `firmware/artifacts/LabCraft_firmware.bin` on a matching qualification revision. Publishing and attended operation still require separate authorization. The consolidated application branch carries Production. A different timestamp changes the binary and requires a new image review.

| Profile | SHA-256 |
| --- | --- |
| SixDriver | `11407413e104a9cd8de79a49fa52128966942c9fe2b63519b1d4b79ec3f8f23c` |
| GantryTiming | `c0cc5c91e03a0b556e51519f66b3e127158140e8a4596ec8633d55634ed390dc` |

### 2104 pulse spacing

The `32f4e34b` LC-001 trace had eight intervals shorter than 25 ms. Refuel starts at 26,699 and 26,844 ms were followed by print starts at 26,699 and 26,846 ms. The original millisecond data cannot establish the exact physical overlap. The [new 2104 checks](../../docs/pi_development_workflow_plan.md#lab-18-attended-open-air-2104) require verified timer completion and microsecond spacing on each transition.

Replaying the recorded poll-to-start waits with simulated timer completion gave a minimum gap of 25,000 microseconds. First to last start took 784 ms in that model, compared with 553 ms recorded. Pressure recovery may change with the new spacing. Measure it again on the attended fixture. The revised SixDriver Debug image uses 337,400 bytes of flash and 97,912 bytes of linked RAM. The previous SixDriver image remains recognized for recovery of its original session only. Use `32f4e34b` for historical analysis, and restore the exact released image with motor power inhibited after the rerun.

### Archive and rollback

Use `git show 1bd41dfa:tools/y_threshold_search.py` to inspect the old Pi search. The same snapshot contains `tools/qualification/driver1_y_run.py`, `driver1_y_report.py`, `dual_x_run.py` and the associated tests and wrapper flags. For the matched pre-consolidation firmware and historical host source use `6ae9437e`. The [experiment archive](#experiment-archive) identifies earlier fixtures and revisions. Historical evidence belongs with the originating revision. Do not rerun these workflows on the six-driver harness.

The launchers no longer accept socket 6, mixed DRIVER1, dual-X/Z proof, shared-bus, temporary UART, manual threshold, frame-contact or repeated pull options. Historical session IDs, power-gate records and recovery-only checks remain readable for reconciliation. Preserve external session records. To roll back this tooling change, use `1bd41dfa` and its matched artifact offline. Do not use an old checkout to infer installed firmware or to retry an interrupted flash.

### Offline verification

The Debug gate passed all 563 firmware host tests. The rebuilt Production artifact has SHA-256 `72ea0188736dc0186880f9cb4ce7e694942fd978a5c3eeb1ddcc919c1ec2e51b`. Only the embedded timestamp differs from `1bd41dfa`. Flash remains 332,368 bytes and linked RAM remains 97,728 bytes. The three known compiler warnings remain.

Both qualification builds matched their reviewed digests, boot flags, selector probes and ready/idle markers. The timed command and PowerShell wrapper independently refused Production for all three powered fixtures in offline previews. No live printer state was queried or changed.

The focused simulated sessions cover interrupted START, a wrong fixture permit, lost observer replies, expiry, failed setup, home faults, missing UART or motion evidence, changed boot and recovery refusal. Reproduce them from the repository root with the worktree environment.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_service_motion.py','tests/test_attended_pressure.py','tests/test_timed_safe_pilot.py')
```

The separate `tests/test_pi_development_firmware.py` provenance checks compare the working binary with Git HEAD. Run them on the completed milestone commit after every timestamped rebuild. A staged binary alone cannot satisfy the identity check.

## Milestone 4 repeated XY homing

The first physical check is [home-only 2097](../../docs/pi_development_workflow_plan.md#repeated-xy-homing-on-lc-001). Build with `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile GantryHome`. This isolated build uses the existing timing probes for the fine seek, a dedicated non-actuating selector response and the same six-driver controller. The application and the twelve-leg timing test keep their original paths. No driver configuration, home rates, limit logic or control messages change.

The reviewed Debug image `LabCraft_firmware_gantry_home.bin` is 328,024 bytes with 97,984 bytes of linked RAM. Its SHA-256 is `0e37b6cbc35746ae2457f59b03b9cca493daa28fbf810a64adce47ff1f76a07f`. Only an exact tracked qualification revision is eligible. The consolidation branch keeps Production. Roll back the source and tooling together to `30a909ae` if necessary. Hardware recovery always uses the prevalidated released image, inhibited power and strict SAFE.

The first XY home verifies release and establishes the origin. A successful repeat must finish with both switches clear and both logical positions at +250. The MCU stops at the first failed attempt or span above 25 units. Ten scored repeats with per-axis records are required for a pass. Keep any incomplete trace and investigate before another session. The earlier Y incident remains unexplained pending physical evidence.

## Complete change inventory

Paths are relative to the repository at 6ae9437e. The action applies to the changed portion of each file.

| File | Added / removed | Action |
| --- | ---: | --- |
| `README.md` | 54 / 4 | Preserve history and distinguish current wiring and build contracts |
| `docs/pi_development_workflow_plan.md` | 157 / 3 | Preserve history and distinguish current wiring and build contracts |
| `firmware/Core/Inc/Comm.h` | 11 / 0 | Remove interim shared-bus or fixture-only path |
| `firmware/Core/Inc/CoordinatedXyPlanner.h` | 11 / 2 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/CoordinatedXyTimerSchedulePolicy.h` | 4 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/DiagnosticProfile.h` | 21 / 1 | Keep service evidence and SAFE, retire prototype selectors |
| `firmware/Core/Inc/Driver1FrameStop.h` | 65 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Driver1Measurement.h` | 69 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Driver1Search.h` | 98 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Driver1Y.h` | 78 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/Driver1YPolicy.h` | 121 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/DualXQualification.h` | 67 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Gantry.h` | 13 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/GantryHomeTrace.h` | 126 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/GantryTestHome.h` | 29 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/GantryUart.h` | 90 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/GantryUartPolicy.h` | 79 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/MotionBounds2002.h` | 4 / 2 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/OpenAirPressure.h` | 26 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/Orchestrator.h` | 6 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/PressureRegulator.h` | 12 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/RegulatorDrive.h` | 59 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/RegulatorHome.h` | 95 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/SixDriverPolicy.h` | 60 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/Socket6Config.h` | 66 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/Socket6Diag.h` | 142 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Socket6Motor.h` | 89 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Socket6Pilot.h` | 36 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Socket6Progress.h` | 35 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Socket6Sweep.h` | 128 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Socket6Uart.h` | 162 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/Socket6YProfile.h` | 273 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Inc/Stepper.h` | 49 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/TmcFrameTimer.h` | 116 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Inc/XyHomeTrace.h` | 70 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/XyStepTiming.h` | 97 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Inc/ZStallGuardProof.h` | 55 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Src/Comm.cpp` | 51 / 1 | Remove interim shared-bus or fixture-only path |
| `firmware/Core/Src/CoordinatedXyExecutor.cpp` | 11 / 1 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/CrashLog.c` | 28 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/Diagnostics.cpp` | 717 / 234 | Keep service evidence and SAFE, retire prototype selectors |
| `firmware/Core/Src/Driver1Y.cpp` | 854 / 0 | Extract permanent communication, checkout or stop logic |
| `firmware/Core/Src/Gantry.cpp` | 112 / 5 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/MotionLimitDebounceTimer.cpp` | 9 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/Orchestrator.cpp` | 187 / 14 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/PressureRegulator.cpp` | 65 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/Printer.cpp` | 9 / 1 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/Socket6Pilot.cpp` | 720 / 0 | Archive temporary target trial via Git |
| `firmware/Core/Src/Stepper.cpp` | 222 / 5 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/TMC2208Driver.cpp` | 45 / 0 | Remove interim shared-bus or fixture-only path |
| `firmware/Core/Src/main.c` | 19 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/Core/Src/stm32f4xx_it.c` | 10 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/artifacts/LabCraft_firmware.bin` | - / - | Rebuild from consolidated Production |
| `firmware/docs/driver1_y_stallguard.md` | 126 / 0 | Preserve history and distinguish current wiring and build contracts |
| `firmware/docs/lc001_gantry_stallguard_sockets.svg` | 62 / 0 | Preserve history and distinguish current wiring and build contracts |
| `firmware/docs/lc001_gantry_stallguard_wiring.md` | 144 / 0 | Preserve history and distinguish current wiring and build contracts |
| `firmware/docs/repo_map.md` | 34 / 2 | Preserve history and distinguish current wiring and build contracts |
| `firmware/docs/socket6_tmc2209_pilot.md` | 191 / 0 | Preserve history and distinguish current wiring and build contracts |
| `firmware/scripts/build_firmware_headless.ps1` | 53 / 5 | Separate hardware from diagnostic selection |
| `firmware/scripts/run_fw_checks.ps1` | 1 / 1 | Separate hardware from diagnostic selection |
| `firmware/tests_host/CMakeLists.txt` | 4 / 0 | Port live regression coverage, archive fixture-only cases |
| `firmware/tests_host/tests/test_coordinated_done_signal.cpp` | 8 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/tests_host/tests/test_coordinated_xy_performance_report.cpp` | 6 / 6 | Keep and verify in consolidated runtime or host suite |
| `firmware/tests_host/tests/test_coordinated_xy_planner.cpp` | 161 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/tests_host/tests/test_driver1_y.cpp` | 968 / 0 | Port live regression coverage, archive fixture-only cases |
| `firmware/tests_host/tests/test_gantry_home_trace.cpp` | 163 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/tests_host/tests/test_regulator_drive.cpp` | 326 / 0 | Keep and verify in consolidated runtime or host suite |
| `firmware/tests_host/tests/test_socket6_config.cpp` | 1124 / 0 | Port live regression coverage, archive fixture-only cases |
| `tests/test_attended_pressure.py` | 677 / 14 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_coordinated_xy_performance_contract.py` | 28 / 5 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_driver1_y_bindings.py` | 197 / 0 | Replace target bindings with native guard checks |
| `tests/test_driver1_y_report.py` | 153 / 0 | Archived in Git at `1bd41dfa` |
| `tests/test_driver1_y_run.py` | 408 / 0 | Archived in Git at `1bd41dfa` |
| `tests/test_dual_x_qualification.py` | 404 / 0 | Archived in Git at `1bd41dfa` |
| `tests/test_hil_safe_pilot.py` | 41 / 0 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_qualification_analyzers.py` | 3 / 3 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_qualification_runner.py` | 3 / 3 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_qualification_suites.py` | 7 / 5 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_run_selftest_camera_benchmark.py` | 4 / 0 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_run_selftest_trace.py` | 65 / 0 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_service_motion.py` | 302 / 24 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_timed_safe_pilot.py` | 4 / 2 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tests/test_x_threshold_search.py` | 199 / 0 | Archived in Git at `1bd41dfa` |
| `tests/test_y_threshold_search.py` | 194 / 0 | Archived in Git at `1bd41dfa` |
| `tools/attended_pressure.py` | 258 / 9 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/camera_flash_benchmark.py` | 10 / 11 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/hil_pilot_contract.py` | 216 / 1 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/motion_completion_report.py` | 290 / 0 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/pi_development_firmware.py` | 534 / 76 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/qualification/driver1_y_report.py` | 354 / 0 | Archived in Git at `1bd41dfa` |
| `tools/qualification/driver1_y_run.py` | 521 / 0 | Archived in Git at `1bd41dfa` |
| `tools/qualification/dual_x_run.py` | 373 / 0 | Archived in Git at `1bd41dfa` |
| `tools/qualification/manifests/coordinated_xy_camera_transition_v4.json` | 1 / 1 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/qualification/manifests/coordinated_xy_camera_transition_v5.json` | 52 / 0 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/qualification/manifests/coordinated_xy_production_mres3_v7.json` | 1 / 1 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/qualification/manifests/motion_envelope_service_v1.json` | 1 / 1 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/qualification/manifests/motion_envelope_v1.json` | 1 / 1 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/run_pi_development_firmware.ps1` | 40 / 2 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/run_selftest.py` | 78 / 5 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/run_timed_safe_pilot.py` | 29 / 6 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/service_motion.py` | 302 / 20 | Retained host coverage and evidence, reviewed in Milestone 3 |
| `tools/y_threshold_search.py` | 318 / 0 | Archived in Git at `1bd41dfa` |
