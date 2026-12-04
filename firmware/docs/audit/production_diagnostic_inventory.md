# Which diagnostics belong on a customer's printer?

**Baseline.** This audit covers the dual-port Octopus F446 integration image at `7f9f997a`. Its 371,672-byte binary leaves 21,544 bytes in the 384 KiB application partition. I matched the source registry to the artifact and found all 100 descriptor names, then traced how a request reaches each measurement and how the host consumes it. For the released baseline, the `v1.3.1` and `v1.3.4` tags reference the same firmware binary Git blob, `ad4384ce34ffd71df1cd0803fe3839de5f9655b1`. Their registry has 95 entries. The integration image adds 1050–1054 and new meanings for selected motion and pressure runs. This is an offline audit of built code and its consumers. [Registry and implementation](../../Core/Src/Diagnostics.cpp#L109) · [application flash partition](../../STM32F446ZETX_FLASH.ld#L48) · [board variants](../../Core/Inc/BoardConfig.h)

**Recommendation.** Keep diagnostics that let a technician decide what to inspect on this machine, the checks that certify recovery, and the pressure calibration features the app already offers. Make compiler/timer benchmarks, fault injection, gain searches and extended factory stress recipes available in the developer image. The developer image can run the complete catalog. Two images from the same sources are sufficient for the first experiment. There is no evidence here that a build per suite or a general rewrite is needed.

| Decision for a registered entry | Count | Meaning |
| --- | ---: | --- |
| Keep | 51 | Ship the current capability, including its existing host contract. Fixture-dependent service tests remain explicitly selected and attended. |
| Share | 7 | Keep the useful observation or recipe and its public result contract. Candidates for sharing collection, execution or reporting are identified below. |
| Extract | 3 | Keep the small, actionable observation. Its current suite or prerequisites limit its utility in the field. Retain the existing path until the replacement works. |
| Dev | 39 | Compile the engineering or extended factory recipe into the developer image. Preserve its tests and evidence there. |

These counts are decisions about registered entries. Some share one execution, one entry can generate dozens of results, and a single selector can mix service and developer coverage. The number of entries is a poor predictor of bytes saved.

## What a technician could diagnose

| Symptom | First check to retain | Escalation and limits of the evidence |
| --- | --- | --- |
| Print or refuel sensor appears dead or stuck | Combine the useful portions of 1054 and 2210 into a non-actuating, independently reported P/R check. For each port report successful acquisitions, age of last valid sample, largest interval, rejects/fault and ambient level/span. Mark unavailable evidence explicitly. | 1054 currently requires both ports fresh before measuring and selector 1049 stops at the first failure. 2210 samples the cached control value and can pass locally on presence, absence of a latched fault and completion. A flat ambient trace could be healthy, frozen or stale. First establish fresh acquisitions. If a live sensor appears unresponsive, use an attended known pressure change on that channel and an independent reference if calibration is in question. [Acquisition test](../../Core/Src/PressureFreshnessDiagnostic.cpp) · [idle measurement](../../Core/Src/Diagnostics.cpp#L7951) · [host thresholds](../../../tools/qualification/manifests/pressure_regulator_v1.json) |
| Gantry loses position | Start with 2007 to establish switch repeatability. Use 2010 for drift after long travel, 2011 after repeated reversals, or 2015 for Z. Report axis, trigger displacement, spread and return error relative to the reference home. | These are open-loop axes. Returning the commanded step counter to zero provides weak evidence. Re-encountering the physical switch supplies an independent reference. Drift can also come from a belt, pulley, loose switch or drive. Equal and opposite missed steps can cancel. Use a measured displacement or witness mark if attribution matters. [Motion measurement](../../Core/Src/Diagnostics.cpp#L5840) · [XY limits and analysis](../../../tools/qualification/manifests/xy_motion_v1.json) |
| Pressure cannot settle or drops during a hold | Use the relevant channel's target response, closed-fixture hold, position hysteresis or vacuum shift. Compare commanded pressure, measured pressure, regulator travel and timeouts. | Fixture, starting pressure and channel matter. An open-air 2104 cadence run has a different pressure load from a closed leak test. [Pressure fixture](../../../tools/qualification/manifests/pressure_regulator_v1.json) · [refuel vacuum](../../../tools/qualification/manifests/refuel_vacuum_v1.json) |
| Valve commands succeed but flow appears wrong | 2004/2005 show command/state and pulse acceptance. Use 2473/2474 with the specified fixture to check for the pressure response, then compare channels with 2475. | Host trace analysis supplies repeatability, linearity and channel balance. These are pressure proxies. Direct pulse width, optical output and droplet quality need independent observations. [Valve fixture and analysis](../../../tools/qualification/manifests/valve_characterization_v1.json) |
| Gripper loses its seal | Keep 2501–2503 with the dummy-head fixture for decay, hold and reseating repeatability. | Separate the firmware's successful execution from the host's interpretation of pressure decay. A post-motion failure can still be investigated with developer suite 2599. [Seal fixture](../../../tools/qualification/manifests/gripper_seal_v1.json) |
| Reset, communication failure or loss of readiness | Keep ordinary SAFE, build identity, retained crash evidence, watchdog context and live resource measurements. Use the host app-to-MCU suite for real reconnect and Clear Queue behavior. | Local frame construction and parsing do not verify the real UART path or desktop recovery. [SAFE validator](../../../tools/firmware_safe_hil.py#L20) · [app-to-MCU runner](../../../tools/qualification/app_mcu_suite.py) |

**How to read a motion result.** On 2010/2011 the MCU can report PASS with measurable drift. It checks completion, timeouts, cable guards and bounds. The XY manifest evaluates drift and span per axis against 25 steps and return error against 10 steps. Those rules have candidate status, so exceeding a threshold produces a host warning. A useful service screen should show the measured displacement, axis and warning alongside completion. This also explains why dropping the Pi-side analysis would weaken diagnosis even if the MCU rows were preserved. [MCU pass predicates](../../Core/Src/MotionQualificationMath.cpp#L190) · [XY thresholds](../../../tools/qualification/manifests/xy_motion_v1.json) · [warning semantics](../../../tools/qualification/analyzers.py#L12)

## Registered entries

Read each ID as a **result or descriptor**, not a command that can necessarily run in isolation. The selection table below records the actual entry points. The baseline SHA-256 is `d18f9f9d15f94521fa59c74fb2c21bd550bec6ecabfa3d03791eb0198d33e8c9`. Source behavior takes precedence over descriptions in the [host catalog](../../../tools/qualification/test_catalog.py).

### SAFE, communications and pressure freshness

[Standard SAFE implementation](../../Core/Src/Diagnostics.cpp#L9696) · [terminal watchdog checks](../../Core/Src/Diagnostics.cpp#L11619) · [freshness probe](../../Core/Src/PressureFreshnessDiagnostic.cpp)

| ID | Firmware name | Decision | Measurement and overlap |
| ---: | --- | --- | --- |
| 1001 | `comm_crc_known_vector` | Keep | Computes CRC on a known byte vector and compares with 0x4B37. Useful for the recovery receipt. No cable traffic is exercised. |
| 1002 | `comm_frame_roundtrip` | Keep | Builds and parses a frame locally and checks its contents. Shared protocol smoke coverage. |
| 1010 | `session_hello_ack` | Keep | Encodes and parses HELLO_ACK locally. The app reconnect test additionally exercises the UART and desktop state machine. |
| 1011 | `session_goodbye_ack` | Keep | Encodes and parses the goodbye acknowledgement. It covers a different stage from session completion. |
| 1012 | `session_goodbye_done` | Keep | Checks the local goodbye-done response. This is the final handshake stage. |
| 1003 | `status_frame_shape` | Share | Reports seeing both status chunks. Its tag count is a constant. A passing 1020 establishes this predicate over the very same observation window. Keep the receipt row. |
| 1013 | `clear_queue_ack` | Keep | Resets the MCU command queue, checks its depth and round-trips CLEAR_ACK locally. The app test additionally verifies what the host does when queue depth is absent. |
| 1020 | `status_chunk_alternation_safe` | Keep | Requires at least two of each live status chunk and zero alternation errors. Supplies the stronger presence check for 1003. |
| 1021 | `status_cadence_safe` | Keep | Checks mean status period and maximum jitter in the same window. Correct ordering alone cannot establish timing. |
| 1004 | `uptime_counter_read` | Keep | Checks that the system tick advances. Cheap evidence that supports the standard receipt. |
| 1005 | `flash_config_readonly` | Keep | Reads imaging-strobe configuration and counters. The row always passes. Keep as telemetry within SAFE. |
| 1007 | `flash_imaging_burst_diag_safe` | Keep | Notifies the imaging task up to five times with a zero-droplet setup and checks wake, done, ACK and timeout counters. A missing task takes a skip/pass path. No optical measurement. |
| 1006 | `fw_build_info` | Keep | Emits the running firmware build information. Used in ordinary SAFE and candidate identity checks. |
| 1030 | `uart_recovery_after_noise_safe` | Keep | Feeds noise followed by a valid frame to a local parser. Covers resynchronization. Physical UART faults require a transport check. |
| 1040 | `rtos_memory_headroom_safe` | Keep | Reads live RTOS heap and task stack high-water marks and checks minimums. Useful after resource exhaustion. |
| 1041 | `crash_record_retained_safe` | Keep | Reads retained crash/reset evidence subject to build configuration. Preserve across resets and for service reports. |
| 1042 | `watchdog_supervisor_safe` | Keep | Reports and checks watchdog supervisor state subject to build configuration. Useful when investigating a reset. |
| 1043 | `selftest_scheduler_safe` | Keep | At SAFE completion checks self-test scheduling and pressure-task watchdog observations. Preserve the ordinary cooperative path. |
| 1044 | `pressure_wdg_context_safe` | Keep | Validates retained pressure-task watchdog context when the reset record calls for it. Different evidence from live scheduler health. |
| 1050 | `pressure_nack_print` | Dev | Injects a failed acquisition on the print port, checks denial and recovery using counted eligible starts. |
| 1051 | `pressure_nack_refuel` | Dev | Same injection on refuel. Channel isolation requires both tests in development. |
| 1052 | `pressure_silence_print` | Dev | Focuses acquisition on refuel until print samples expire, then verifies denial, independent healthy channel and recovery. |
| 1053 | `pressure_silence_refuel` | Dev | Focuses on print to exercise refuel expiry and recovery. A distinct regression case from a failed read. |
| 1054 | `pressure_round_robin` | Extract | Observes both live channels for one second, checks sample counts and timing. Extract from 1049 for independent sensor diagnosis, including when one port never starts. |

### Motion, limits and performance

[Basic motion](../../Core/Src/Diagnostics.cpp#L10108) · [XY travel and envelope](../../Core/Src/Diagnostics.cpp#L5840) · [cycle benchmark and pause/resume](../../Core/Src/Diagnostics.cpp#L2785) · [coordinated and direct timing](../../Core/Src/Diagnostics.cpp#L3719)

| ID | Firmware name | Decision | Measurement and overlap |
| ---: | --- | --- | --- |
| 2001 | `motion_home_cycle_full` | Keep | Homes X, Y and pressure regulators P and R on the dual-port target. A failure on that path is useful before any long-travel test. Z uses a different test. |
| 2002 | `motion_absolute_move_bounds_full` | Keep | Ordinary FULL runs bounded XY moves and checks reported positions and bounds. Preserve this quick check. The explicitly selected completion-rejection variant belongs in development. |
| 2007 | `motion_home_repeatability_factory` | Keep | Repeats XY homing and summarizes trigger spread, backoff/return errors and timeouts. Provides a switch-repeatability baseline before attributing travel errors to lost steps. |
| 2008 | `motion_pattern_return_factory` | Share | Runs a short XY pattern followed by diagnostic rehoming across repetitions. Shares return-to-reference evidence with 2010/2011. Keep a short service recipe and its factory row. |
| 2010 | `motion_xy_long_travel_factory` | Keep | Long XY travel with reference homes and repeated return measurements. Exposes position loss under long travel and reports separate X/Y errors. |
| 2011 | `motion_xy_raster_repeatability_factory` | Keep | Repeated well-like raster with physical rehoming and drift/return metrics. Repeated reversals exercise a different symptom from a long traverse. |
| 2012 | `motion_xy_reverse_travel_factory` | Share | Reverse-travel pattern with guard checks and reference-home comparison. Preserve its recipe for direction-specific errors using the same measurement code. |
| 2013 | `motion_xy_diagonal_factory` | Share | Diagonal paths checked against a reference home. Preserve the distinct coupled-axis condition within the motion family. |
| 2014 | `motion_384_plate_raster_factory` | Dev | 384-position plate-style raster and rehome. Keep as an extended factory/developer workload. 2011 supplies a shorter field raster, with different travel and duty cycle. |
| 2015 | `motion_z_long_travel_factory` | Keep | Exercises long Z travel and rehomes Z to measure return error. XY evidence says nothing about a slipping Z axis. |
| 2016 | `motion_limit_triggered_home_fact` | Keep | Exercises X/Y/Z homing starting with the relevant limit asserted. Keep switch-release and rehome evidence. This differs from a physical limit crossed during a normal move. |
| 2020 | `motion_timing_low_xy` | Dev | Low-rate XY timing baseline for comparison with other timing patterns. |
| 2021 | `motion_timing_x_only` | Dev | X-only timing workload isolates the X execution path. |
| 2022 | `motion_timing_y_only` | Dev | Y-only timing workload isolates the Y execution path. |
| 2023 | `motion_timing_equal_xy` | Dev | Equal-component XY timing workload measures coordinated stepping. |
| 2024 | `motion_timing_camera_ratio` | Dev | Camera-route axis ratio exercises asymmetric XY timing. |
| 2025 | `motion_timing_short_tri` | Dev | Short triangular motion profile exercises acceleration and deceleration without sustained cruise. |
| 2030 | `profile_lut_cycle_benchmark_safe` | Dev | Benchmarks profile lookup-table calculation against the legacy reference with MCU cycle measurements. Useful when changing motion math. |
| 2071 | `coord_xy_camera_home_transition` | Dev | Runs the coordinated camera-to-home transition workload, recording transition and motion evidence. Retain for changes to coordinated motion. |
| 2087 | `coord_xy_prod_mres3_motion` | Dev | Exercises production microstep settings across coordinated XY motion tiers and collects movement and return evidence. Short field motion tests can localize a machine travel failure. |
| 2088 | `coord_xy_prod_mres3_irq_path` | Dev | Collects interrupt-path evidence during that same motion. Useful for investigating timer ownership and execution cost. |
| 2089 | `coord_xy_prod_conditional_rearm` | Dev | Checks conditional timer rearm behavior under coordinated stepping. Shares the workload with 2087/2088 but asserts a distinct invariant. |
| 2090 | `tmc2208_production_mres3_config` | Extract | Checks the TMC2208 initialization snapshot, configured microstep/double-edge values and write counters within a motion campaign. Preserve these service observations. Shaft position, motor slip and electrical register readback require different evidence. |
| 2098 | `coord_xy_limit_debounce` | Dev | Exercises limit debounce and edge confirmation within the coordinated-motion campaign. Retain regression coverage and the runtime protection. |
| 2106 | `coord_xy_pause_resume_replan` | Dev | Pauses coordinated XY in flight, checks hold and fresh-plan resume. Both the standalone and integrated suites call the same qualification helper. |
| 2107 | `direct_z_pause_resume_replan` | Dev | Repeats pause/hold/resume on the direct Z path. Uses the same helper for both entry points. A passing XY result cannot stand in for Z. |
| 2105 | `coord_xy_physical_limit_crossing` | Dev | Deliberately crosses physical X/Y limits and checks axis attribution, bounded stopping and recovery. Keep as attended engineering qualification. 2016 is a different service check. |
| 2099 | `coord_xy_shallow_edge_distribution` | Dev | Measures active edge distribution on shallow XY trajectories. The selector has the same number as this result. |
| 2100 | `coord_xy_terminal_timing` | Dev | Checks handler timing at the terminal edge on the shallow trajectory. Shares the run with 2099. |
| 2091 | `direct_lut_x_cruise` | Dev | Direct lookup-table X cruise timing/trajectory check. Distinct from coordinated XY timing. |
| 2092 | `direct_lut_y_cruise` | Dev | Direct lookup-table Y cruise timing/trajectory check. |
| 2093 | `direct_lut_z_cruise` | Dev | Direct lookup-table Z cruise timing/trajectory check. |
| 2094 | `direct_lut_x_triangular` | Dev | Runs a short triangular direct X move to exercise a different portion of the profile. |
| 2095 | `direct_lut_isolation` | Dev | Verifies routing and isolation of the direct-axis profile from other moves and homing. |

### Regulators, vacuum, valves and safe stop

[Default pressure, pulse and shutdown](../../Core/Src/Diagnostics.cpp#L10418) · [vacuum and per-port regulator suites](../../Core/Src/Diagnostics.cpp#L7092) · [valve characterization](../../Core/Src/Diagnostics.cpp#L8936)

| ID | Firmware name | Decision | Measurement and overlap |
| ---: | --- | --- | --- |
| 2003 | `pressure_regulator_step_response_full` | Keep | Commands a print-regulator target change and assesses pressure and settling. Useful first powered check after ambient sensor diagnosis. |
| 2201 | `pressure_hold_leak_factory` | Share | Legacy print hold/leak recipe uses a five-second hold. 2212 uses a fresh-home, longer hold with different conditions. Share sampling and execution only after matching both receipts. |
| 2202 | `pressure_target_cycle_repeatability_factory` | Share | Legacy three-cycle print target repeatability. Shares a measurement with 2214. Preserve the original target policy, settling conditions and metrics. |
| 2203 | `pressure_motor_position_hysteresis_factory` | Share | Legacy print regulator position approached from both directions. Shares a hysteresis measurement with 2216 under different setup and limits. |
| 2210 | `pressure_sensor_idle_stability_factory` | Extract | Samples both control readings for ten seconds and reports mean, span, drift, rejects and latched faults. Extract as an ambient service check and add independent evidence of newly acquired samples. |
| 2211 | `pressure_regulator_home_repeatability_factory` | Keep | Repeats P/R regulator homing and measures trigger spread, drift and timeouts. Localizes mechanical regulation faults. |
| 2212 | `pressure_hold_leak_print_factory` | Keep | Measures print closed-loop hold, pressure change and regulator travel. Interpret under the specified closed fixture. |
| 2213 | `pressure_hold_leak_refuel_factory` | Keep | Same hold measurement on refuel. Independent plumbing and drive make this necessary. |
| 2214 | `pressure_target_cycle_print_factory` | Keep | Cycles print targets and records settling and repeatability using production slew behavior. |
| 2215 | `pressure_target_cycle_refuel_factory` | Keep | Same target-cycle measurement on refuel. Localizes channel asymmetry. |
| 2216 | `pressure_motor_hysteresis_print_factory` | Keep | Approaches the print target from opposite directions and compares regulator positions. |
| 2217 | `pressure_motor_hysteresis_refuel_factory` | Keep | Refuel equivalent of 2216 for backlash or direction-dependent behavior on its own drive. |
| 2218 | `pressure_step_ladder_print_factory` | Keep | Steps print through the 1/2/3 psi ladder and records settling at each target. Distinguishes range-dependent problems. |
| 2219 | `pressure_step_ladder_refuel_factory` | Keep | Runs the ladder on refuel with separate measurements. Both ladders require the rated fixture. |
| 2220 | `refuel_vacuum_sensor_shift_factory` | Keep | Measures refuel sensor shift during the fixture's vacuum operation. Useful when refuel fails while positive pressure is normal. |
| 2221 | `refuel_vacuum_cycle_repeatability_factory` | Keep | Repeats vacuum cycles and measures spread/recovery. A single successful shift cannot establish repeatability. |
| 2004 | `valve_actuation_sequence_full` | Keep | Commands port valves in sequence and reads the regulator's valve state. A quick control-path check with no independent flow measurement. |
| 2005 | `print_refuel_pulse_integrity_full` | Keep | Requests print/refuel pulses, counts accepted starts and reports configured pulse widths. Cannot establish actual opening duration or droplet ejection. |
| 2473 | `valve_char_print_2psi_repeat_linearity` | Keep | Print-valve width sweep at 2 psi measures pressure response, repeatability and linearity with the valve fixture. Gives physical evidence beyond 2004/2005. |
| 2474 | `valve_char_refuel_2psi_repeat_linearity` | Keep | Refuel-valve counterpart. Its pressure response can localize a fault to the other valve or plumbing. |
| 2475 | `valve_char_channel_balance_2psi` | Keep | Compares channel response from the two preceding measurements. Keep the derived row and inspect its host analysis alongside per-port results. |
| 2476 | `valve_gap_print_1500us_2psi` | Dev | Print-valve gap sweep at fixed pulse width and pressure measures recovery between pulses. |
| 2477 | `valve_gap_refuel_1500us_2psi` | Dev | Refuel counterpart to the gap sweep. Useful for characterizing pulse spacing. |
| 2478 | `valve_gap_print_control_2psi` | Dev | Print control cases vary pulse width at short/long gaps to interpret 2476. |
| 2479 | `valve_gap_refuel_control_2psi` | Dev | Refuel control cases for 2477. Standard port response covers the initial customer symptom. |
| 2006 | `emergency_abort_and_safe_stop_full` | Keep | Calls firmware shutdown during X motion and pressure regulation, then checks elapsed time, disable and valve state. Keep for attended service/acceptance. Physical E-stop integrity needs its own evidence. |

### Gripper, app calibration and gain searches

[Gripper stress](../../Core/Src/Diagnostics.cpp#L1253) · [seal measurement](../../Core/Src/Diagnostics.cpp#L2338) · [trace acquisition](../../Core/Src/Diagnostics.cpp#L8697) · [gain sweep](../../Core/Src/Diagnostics.cpp#L11081) · [app presets](../../../FreeRTOS-interface/RegulatorCalibrationRunner.py#L63)

| ID | Firmware name | Decision | Measurement and overlap |
| ---: | --- | --- | --- |
| 2501 | `gripper_seal_closed_decay_factory` | Keep | Measures short closed-gripper pressure decay with the specified dummy-head fixture. Firmware reports setup success and measurements for host interpretation. |
| 2502 | `gripper_seal_hold_duration_factory` | Keep | Measures how long the same seal holds over a longer interval. Provides evidence for a slow leak. |
| 2503 | `gripper_seal_repeatability_factory` | Keep | Repeats the seal measurement to expose intermittent seating or sealing faults. |
| 2510 | `gripper_static_pressure_matrix_factory` | Dev | Static gripper pressure matrix across setpoints. Keep the extended stress campaign for factory/developer use. |
| 2511 | `gripper_refresh_hold_3psi_factory` | Dev | Examines gripper refresh behavior at 3 psi, including timing and pressure response. Addresses refresh logic beyond the simple seal test. |
| 2512 | `gripper_motion_raster_3psi_factory` | Dev | Runs loaded gripper raster at 3 psi with motion/refresh observations. Covers a distinct interaction for development. |
| 2513 | `gripper_post_motion_seal_compare_factory` | Dev | Compares seal performance before and after motion in the stress run. Reuses fixture physics with different evidence. |
| 2101 | `pressure_recovery_trace_print_single` | Keep | App calibration preset for one print pulse. Exposes the isolated transient and can export the trace. |
| 2102 | `pressure_recovery_trace_print_repeated` | Keep | App preset for repeated print pulses. Measures recovery across a train. |
| 2103 | `pressure_recovery_trace_refuel_repeated` | Keep | App preset for repeated refuel pulses. Isolates the refuel channel. |
| 2104 | `pressure_recovery_trace_dual_interleaved` | Keep | Ordinary app preset for alternating print/refuel pulses, with optional sample/event export. Its separate LAB-18 cadence variant has a different result contract. |
| 2110 | `pressure_recovery_trace_custom` | Keep | App-specified pressure trace recipe. Shares the acquisition/export implementation with presets while accepting custom parameters. |
| 2301 | `pressure_sweep_core` | Dev | Core gain sweep compares two parameter sets on one rapid print scenario. Emits scored combination rows and a summary. |
| 2302 | `pressure_sweep_extended` | Dev | Extended tuning grid exercises eight print, refuel and paired scenarios. Hardware is real, but the result ranks tuning choices. |
| 2303 | `pressure_sweep_focused` | Dev | Focused tuning grid compares four parameter sets on three scenarios around a prior candidate. Its result numbers can also denote gripper tests. |
| 2304 | `pressure_sweep_micro` | Dev | Micro-tuning grid compares six nearby configurations on three scenarios. Preserve as a reproducible engineering recipe. |

## Selectors, generated results and host dependencies

The MCU decodes FULL from P1, pressure diagnostics/export from P2, and a selector from P3. Plain SAFE and ordinary FULL use selector zero with different behavior. Preserve the profile, selector, flags, result name and run identity when comparing evidence. [Command decode](../../Core/Src/Orchestrator.cpp#L2296) · [selector dispatch](../../Core/Src/Diagnostics.cpp#L275) · [Pi collector](../../../tools/run_selftest.py) · [host qualification manifests](../../../tools/qualification/manifests)

| Entry point | Rows or additional behavior | Production decision and consumer |
| --- | --- | --- |
| Plain SAFE, selector 0 | Executes the 19 ordinary SAFE rows and reports explicit non-actuation for 2001–2008 and 2201–2203. Exactly 30 distinct IDs. | Preserve all 30, their gate metrics and terminal result. Release recovery and the app transport manifest depend on them. [Exact contract](../../../tools/firmware_safe_hil.py#L20) |
| Ordinary FULL, selector 0 | Protocol and health checks plus the basic motion, regulator, pulse, valve and shutdown sequence. 1043/1044 are terminal SAFE checks. | Keep the basic factory/service contract. Factory v0–v3 are host manifests over evolving evidence. The required fixture and permission for FULL still apply. [Factory v3](../../../tools/qualification/manifests/factory_acceptance_v3.json) |
| 1038 / 1039 | Cooperative / no-yield scheduling variants of the same SAFE checks. No separate set of test bodies. | Keep ordinary cooperative scheduling. Explicit A/B schedule selection belongs in development. |
| 1049 | SAFE emits build and crash evidence, then 1050–1054 in order while preceding checks pass. | Keep the injection suite in development. Extract a passive service entry for 1054 and the useful metrics from 2210. |
| 2002 explicitly selected | SAFE returns build, crash and a non-actuating 2002 probe. Attended FULL homes Z/X/Y, runs the three-move sequence, injects one completion-delivery rejection and checks recovery and the succeeding move. | Development regression for LAB-94. The ordinary FULL 2002 and its ordinary SAFE gate remain. [Selected motion implementation](../../Core/Src/Diagnostics.cpp#L1011) |
| 2009 / 2019 | 2010–2011 / 2012–2016, respectively. Gate or failure rows can replace measurements if a prerequisite fails. | Keep reference-home field measurements. Moving 2014 to the developer image requires separating the recipe from 2019 and updating its manifest. Keep the existing route until then. |
| 2029 / 2039 / 2078 | 2020–2025 motion timing / 2030 SAFE lookup-table CPU benchmark / 2071 camera transition. | Developer image. The active camera transition v4 manifest still needs 2071 there. |
| 2096 / 2099 | 2091–2095 direct X/Y/Z lookup-table checks / 2099–2100 shallow-edge and terminal timing. | Developer image. The shallow-edge v4 workload remains useful engineering evidence. |
| 2097 / 2109 | 2097 emits 2087, 2088, 2089, 2090, 2098, 2106, 2107, 2105. 2109 runs just the shared 2106/2107 helper. In 2097, physical crossing follows debounce and pause/resume gates and an operator resume. | Keep both development entry points for targeted and integrated qualification. Extract useful TMC config/write evidence for service. Dropping only the standalone selector saves little while 2097 references the helper. [Active MRES3 v7 contract](../../../tools/qualification/manifests/coordinated_xy_production_mres3_v7.json) |
| 2299 / 2298 | 2210–2219 regulator characterization / 2220–2221 refuel vacuum. | Keep with the specified fixtures. Make ambient sensor diagnosis independently callable before undertaking these sequences. |
| 2499 / 2498 | 2473–2475 valve response and balance / 2476–2479 gap sweeps and controls. | Keep 2499 for field service with fixture and host analysis. Move 2498 to development. |
| 2500 / 2599 | 2501–2503 dummy-head seal / 2510–2513 stress including refresh, pressure and motion interactions. | Keep 2500 for service. Keep the active stress v2 recipe on the developer image for deeper investigation. |
| 2101–2104 / 2110, with pressure diagnostics | Built-in presets and custom app trace. The ordinary path can export per-channel samples and events and emit the existing trace metrics. | Keep all five entry points, validation, bounds, cleanup and export. The app selects these IDs explicitly. Reusing one runner already avoids five independent implementations. [Calibration runner](../../../FreeRTOS-interface/RegulatorCalibrationRunner.py#L63) |
| 2149 | SAFE returns a 2149 fixture probe. Attended FULL with trace flag off returns 2148 homing evidence, the open-air 2104 cadence summary and up to twenty queued-pulse rows 2150–2169. Each pulse reports channel, age/freshness at start and reasons for waiting. | Developer regression for LAB-18. Keep ordinary 2104 for calibration. The cadence run does not export the ordinary raw trace. A pass cannot replace the outstanding end-to-end export check. [Cadence emitter](../../Core/Src/Diagnostics.cpp#L9579) · [host interpretation](../../../tools/pressure_cadence_report.py) |
| 2301 | Two configurations × one scenario. Combination IDs 2310–2311 and summary 2391. | Move MCU sweep recipe, scoring and conditional export to development. |
| 2302 | Six configurations × eight scenarios. Combination IDs 2410–2457 and summary 2491. | Same decision. Keep reproducible extended coverage. |
| 2303 | Four configurations × three scenarios. Combination IDs 2510–2521 and summary 2591. | Same decision. IDs 2510–2513 also denote gripper stress results under 2599. Use selector and result name to distinguish them. |
| 2304 | Six configurations × three scenarios. Combination IDs 2610–2627 and summary 2691. | Same decision. For all four sweeps these are maximum planned rows. Abort, timeout or prerequisites can shorten a run. The app's custom recipe offers a route to host-driven searches, but matching the old score, time budget, baseline restoration and trace selection would need verification. [Sweep definitions and emission](../../Core/Src/Diagnostics.cpp#L11136) |
| Progress, trace transport and completion | ID 0 progress messages, repeated trace chunks/events under the measurement ID, and the final summary are transport evidence. | Preserve these for the measurements and operations each image supports. They add no independent test case to the count. |

The compiled controller also contains the production logic the tests exercise. In particular, pressure freshness gating, limit debounce, timer completion recovery, watchdog/crash capture, bounded motion, signal timing and safe stop belong in **both** images. The proposed cut includes test-only injection paths or stimuli and test-only report formatting. Remove a hook only after checking all its production callers.

### What was superseded

* **One direct implication.** In the same status sampling window, passing 1020 implies the two chunk-presence checks in 1003. Reuse evidence and keep both receipt rows. A passing 1020 does not establish 1021's cadence bound.
* **One already-shared implementation.** Integrated and standalone pause/resume call the same helper for 2106/2107. The short path is valuable for targeted HIL, and removing its menu entry would leave the major code linked.
* **Three concrete pressure consolidation candidates.** Pair 2201/2212, 2202/2214 and 2203/2216. Compare each one's starting target, homing, settle timeout, sample window, fields and pass thresholds before sharing its implementation. For example, 2201 holds for five seconds and 2212 for fifteen. Retain the refuel counterparts, which exercise separate hardware. [Legacy recipes](../../Core/Src/Diagnostics.cpp#L10523) · [two-port recipes](../../Core/Src/Diagnostics.cpp#L7566)
* **Nested coverage with different diagnostic value.** 2008 and 2010–2014 all move and compare a return position. A bad reference home, axis-specific drive slip and extended raster failure call for different interventions. Share measurement/report code, retain the quick baseline and a physical reference, and put the full plate workload on the developer image.
* **Historical-only coverage.** Archived normal-XY routing (2050–2057), legacy 20/40 kHz paths and Z-speed-ladder manifests describe older campaigns. These IDs have no corresponding dedicated result producers in this integration runner. Earlier versions of camera transition, shallow-edge and MRES3 manifests also reuse current IDs. Removing archived JSON, Python analyses or the desktop and CppUTest suites reclaims zero MCU flash. Similarly the host app-to-MCU suite is useful additional coverage with no separate MCU suite body. [Manifest history](../../../tools/qualification/manifests) · [app suite](../../../tools/qualification/app_mcu_suite.py) · [host tests](../../tests_host)

## Measured flash and next decision

A previous offline experiment linked alternate request selections at the same integration commit. The all-suites control reproduced the tracked binary SHA-256. The table gives **whole linked-image** results. These variants specialized requests for sizing and were never qualified as customer images. The local evidence file is `%LOCALAPPDATA%/LabCraft/qualification/per-file-opt/7f9f997a-4715d5/suites-df53c7/comparison.json`.

| Measured selection | Image bytes | Bytes recovered | Free flash | Linked RAM |
| --- | ---: | ---: | ---: | ---: |
| All current suites | 371,672 | 0 | 21,544 | 97,192 |
| Exclude three coordinated-motion selectors (2078, 2097, 2099) | 355,664 | 16,008 | 37,552 | 97,192 |
| Plain SAFE plus the five app calibration selections | 277,976 | 93,696 | 115,240 | 97,192 |
| Plain SAFE only | 258,672 | 113,000 | 134,544 | 97,000 |

The three-selector experiment included the bundled 2090 driver observation. Preserving a small service equivalent will change the exact saving. The 93,696-byte reduction also removes useful motion, pressure, valve and gripper diagnostics. **The proposed service-capable image has no measured byte count yet.** Shared helpers, data tables and format strings make per-row estimates non-additive.

1. **Size the proposed image offline first.** From the same commit and compiler settings, link all-suites and service-capable profiles. Start with the three measured motion selectors, preserve a standalone driver observation, then measure the remaining developer groups as whole groups. Record actual image bytes, flash remaining, static RAM, largest diagnostic stack frames and shared symbols. Keep the full developer build available as the control.
2. **Preserve existing consumers.** Initially keep mixed selectors intact where splitting them would change a contract. Reject unavailable selectors explicitly before **any** default FULL flow, homing or actuation. Use existing error reporting and host-side build/profile knowledge first. Test the full request tuple, particularly 2002 and both meanings of 2104. A hidden menu item alone does not remove linked code. Preserve recovery's exact 30 SAFE rows and existing calibration requests/exports.
3. **Prove parity and diagnostic usefulness.** Run both images through the firmware gate and compare retained result IDs, metrics, thresholds and trace files using offline replay. Exercise a dead port, stale port and healthy peer independently. For motion, verify how reported switch displacement and repeatability distinguish home scatter from post-travel drift. In the next appropriately fixtured, attended qualification, verify ordinary SAFE, the app presets/trace export and representative retained field paths on the **production-profile** binary. Continue engineering regressions on the developer image. Keep the accepted full image available for rollback.

A shared production/service build and one full developer build are the proposed starting point. Decide whether more optimization is needed once the first service-capable link shows the actual headroom alongside the upcoming detector and driver work.
