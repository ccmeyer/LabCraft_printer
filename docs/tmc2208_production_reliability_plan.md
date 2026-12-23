# TMC2208 production reliability and experiment recovery

**Target** — v1.3.5, one coordinated application and firmware update for deployed TMC2208 printers. The version is a planning target. TMC2209 development stays on its separate branch.

**Release tracking** — [LAB-98](https://linear.app/labcraft-workspace/issue/LAB-98/qualify-v135-for-tmc2208-production-reliability-and-experiment) in [MCU and control platform reliability](https://linear.app/labcraft-workspace/project/mcu-and-control-platform-reliability-f91606b26f51), under the Linear milestone **v1.3.5 — TMC2208 Production Reliability and Experiment Recovery**.

**Git baseline** — `codex/tmc2208-production-reliability` starts at `4e4f428a722fc9d376822ad1a6570ee5e6cef264` from `origin/codex/control-platform-reliability`. This identifies the source inherited by the branch. Determine the firmware actually installed from machine-specific evidence.

## Working agreement

Milestone 0 establishes the branch, Linear tracking and this plan. It ends before 1A. No environment setup, baseline runs, candidate build, Pi activity or release operation is part of planning.

Linear owns status, priority, dependencies, decisions, blockers and evidence references. This document owns the technical requirements and verification matrix. Update it when a requirement or recovery decision changes. Keep customer files, machine identifiers, raw logs and test reports outside Git and Linear. Use synthetic fixtures for regressions.

1. Start one numbered section on the owner's instruction. Review the issue, applicable [repository rules](../AGENTS.md) and current branch. Identify expected files, verification and rollback before editing.
2. Keep each coherent fix reviewable. Record the commit, artifact identity where applicable, test outcomes and unresolved limits in the issue.
3. Distinguish implementation, offline verification, attended qualification and release acceptance. Record which checks remain open and who must perform them. A passing build alone cannot establish physical behavior.
4. Hand off the results and stop before the next section. If the owner defers a physical check, link it to the qualification issue and keep that requirement open.
5. For the remaining milestones, prefer Python-driven HIL through the production command interface and reuse MCU diagnostics. Retain existing HIL coverage and acceptance criteria. Add a firmware-resident sequence only when the required timing, internal observation or hardware protection cannot be achieved that way. Flag substantial new firmware test requirements for owner review before implementation, explaining the gap, resource cost and verification plan.

## Why this release is needed

The following evidence is a redacted engineering summary. It establishes reproduction targets without depending on a customer's archive.

| Observation | What the evidence establishes | What remains open |
| --- | --- | --- |
| Automatic refuel home during an array | The switch was initially released. At pre-fine release the input was still asserted after 6,400 software-accounted backoff steps. Firmware canceled dispensing and latched a failure. The application remained waiting with pressure near zero. | Normal retraction sound and subsequent recovery cannot verify physical reversal. Separate stopping distance, input behavior, ineffective movement and task timing. The trigger was near the travel limit. |
| Interrupted pass | The progress record credited 17 of 86 wells. Two commands were pending. The next command was queued about 41 ms after the fault latch. | The last credited well may have been prematurely completed. Actual delivery at the boundary is unknown. |
| Recovery via editable copy | A hard abort ended the original plan. The copy resumed 69 wells and eventually marked all 114 complete. All 984 well and stock targets matched the final original plan despite the copy lacking that plan and its resume record. | Reproduce the editor transition that allowed the mixed state. Completed records alone cannot settle physical delivery. |
| Calibration | Measurements survived, but the copy had no applied records and subsequent array requests used the calibration override. The reported exception names an unexpected `execution_context` argument. | Separate the editable application defect from the policy for already printed stock. Individual later exception messages were unavailable. |
| Two later connection losses | Both exceeded the 2.5 s valid-frame timeout. The first had a responsive UI. The second coincided with a 7.4 s Qt heartbeat gap and synchronous history validation. Both bundles reused startup reset evidence and earlier logs. Flash counters continued across both incidents. | The evidence favors session loss over reboot. Neither byte loss nor a UI stall explains both events conclusively. A shifted synthetic stream reproduced loss of frame alignment. |

### Existing work to carry forward

Use the existing issues for their established scope. Review integration evidence again for this release, including any changes since the starting commit.

| Existing work | Release use |
| --- | --- |
| [LAB-18](https://linear.app/labcraft-workspace/issue/LAB-18) and [LAB-95](https://linear.app/labcraft-workspace/issue/LAB-95) | Fresh pressure acquisition and pressure trace export support 1B and 4. Fresh samples can still be implausibly flat. |
| [LAB-19](https://linear.app/labcraft-workspace/issue/LAB-19) and [LAB-20](https://linear.app/labcraft-workspace/issue/LAB-20) | Preserve explicit queue-clear evidence and retained gantry fault handling. Test the regulator latch independently in 3B and 6B. |
| [LAB-33](https://linear.app/labcraft-workspace/issue/LAB-33) and [LAB-74](https://linear.app/labcraft-workspace/issue/LAB-74) | Reconcile earlier findings against the branch and attach the applicable regression and acceptance results. The release parent tracks the combined customer update. |

## Engineering milestones

Follow the sequence below. The prerequisites listed for each issue are technical dependencies. Bring forward measurements needed for diagnosis while keeping 8 responsible for integrated support reporting.

**Baseline handoff.** Close baseline collection at 1B.3B with the failed print return recorded below. Proceed to 2A and retain the separate handoff for 2B. Use the existing traces for 3A and 4. Defer the outstanding print return and 1B.3C switch trials to the combined hardware qualification in 9. These remain release requirements. No further standalone baseline campaign is planned.

### 1A — Establish the TMC2208 application and firmware baseline

[LAB-99](https://linear.app/labcraft-workspace/issue/LAB-99/1a-establish-the-tmc2208-application-and-firmware-baseline) · Follows milestone 0 and a separate instruction to begin

Use the [Windows worktree guide](windows_worktrees.md) to verify the independent environment. Inventory differences from v1.3.4, identify the relevant firmware profile and artifact, and capture the existing focused application and firmware checks before behavior changes. Record failures separately from new regressions.

Agree on the identity, phase, outcome and persistence of interrupted work before implementing dependent features. Flag proposed device protocol or parsing changes for explicit authorization. Identify missing telemetry and specify how to compare any instrumented build to the unmodified reference.

### 1B — Measure TMC2208 regulator and automatic homing behavior

[LAB-100](https://linear.app/labcraft-workspace/issue/LAB-100/1b-measure-tmc2208-regulator-and-automatic-homing-behavior) · Requires 1A

Verify customer-equivalent TMC2208 wiring, build provenance and recoverability before an attended baseline. Distinguish manual syringe reset from an automatic home during dispensing. Record normal noise, step progression, pressure response latency and settling by channel, target range and load. Measure switch transitions, reversal and dispensing timing. Keep observations from different builds separate.

Record repeats, outliers and unavailable measurements. Use these traces to propose bounds for review before tuning. A non-actuating SAFE check cannot supply these measurements.

#### 1B.1 — Offline preparation

Use the Production-based Pressure build for the [attended 2104 workflow](pi_development_workflow_plan.md#lab-18-attended-open-air-2104). Retain Production on the integration branch. Compare flash space for Production, Pressure and Developer. Exercise the grant, trace export, interrupted series and released recovery with simulated hardware. Do not change control thresholds, induce faults on hardware or count a simulated run as a measurement.

#### 1B.2 — Original attended baseline

Retain the original passive and first open-air runs as the pre-fix baseline. The passive checks passed. The open-air collector rejected start 19 because it shared a millisecond with start 18 after a pressure wait. Keep that verdict and the original evidence. It does not establish electrical overlap or explain the customer's automatic-home failure.

#### 1B.2A — Enforce paired spacing and verify timer completion locally

[LAB-115](https://linear.app/labcraft-workspace/issue/LAB-115/1b2a-enforce-paired-pulse-spacing-and-verify-valve-timer-completion-on) · Local verification only

Adapt the scheduler from `232fdc21` to the existing TMC2208 timers and fault handling. Leave the shared PDN wiring and driver setup unchanged. Measure each paired interval from the previous successful start, check pressure again after refuel preparation, and verify stopped counters and rollover before crediting completion. Preserve flash timing and the pressure recovery trigger. A failed timer must stop progression through both normal and resumed commands. Clear only after cancellation settles and the timers are idle.

Extend 2104 and its reader. Reproduce compressed starts, wrap, late readiness, loss of freshness, timer failures and cancellation offline. Verify the three Debug profiles. Retain only the matching Production binary in integration. Hand off for review without a Pi sync, bench candidate or physical run.

The Windows builds passed 522 firmware host tests per profile. Production has 77,872 bytes of flash free, Pressure has 73,840 and Developer has 15,608. The offline regression uses starts 17–19 from 1B.2 at 8,280, 8,283 and 8,283 ms. With the first of those starts held fixed and ideal timing, the next two would be due no earlier than 8,305 and 8,330 ms. These are test expectations. See 1B.2B for the hardware measurements.

#### 1B.2B — Repeat the attended baseline with corrected timing

[LAB-116](https://linear.app/labcraft-workspace/issue/LAB-116/1b2b-qualify-repaired-pulse-spacing-and-repeat-the-tmc2208-pressure) · Requires 1B.2A and a separate owner handoff

Bind the reviewed Pressure image for the bench, verify the fixture, installed identity and recovery, and obtain separate fresh grants for inhibited passive checks and one head-free train. Require 20 completed timers, all 19 intervals at least 25,000 µs at 20 Hz, fresh starts and idle teardown. Review the first train before any repeats. Verify electrical edges independently where possible and record gaps. Compare throughput, jitter, release backoff, first software movement, pressure response, settling and sample ages with 1B.2. Obtain repeats for both recorder channels. Keep idle, commanded home, manual reset and loaded observations separate. Restore exact released firmware plus SAFE and verify final status after each session.

The corrected LC-001 baseline passed five attended trains with 100 timer completions and 95 intervals. The shortest was 25,113 µs. Sample age at start was at most 8 ms. First-to-last starts spanned 548–706 ms. The 10 recorded position sequences include three refuel and two print detailed pressure traces. These measurements qualify the MCU timing on the open-air fixture. Electrical edges and mechanical travel were not measured independently.

#### 1B.3 — Test 5, automatic home during dispensing

[LAB-117](https://linear.app/labcraft-workspace/issue/LAB-117/1b3-qualify-automatic-homing-during-dispensing-on-the-corrected) · Requires 1B.2B. Review and authorize each stage separately.

##### 1B.3A — Early step-limit home

[LAB-118](https://linear.app/labcraft-workspace/issue/LAB-118/1b3a-verify-automatic-syringe-homing-at-reduced-travel-during-a-paired) · Windows implementation and validation, then attended qualification

Use the isolated [PressureHome profile](pi_development_workflow_plan.md#reduced-threshold-automatic-home) on the shared-PDN TMC2208 fixture. Home both syringes normally and settle at 1.0 psi print and 0.5 psi refuel. The selected regulator can enter the existing automatic `StepLimit` path once, at least 120 accounted steps beyond its first pulse position, between completed pairs 2–8. All ten recorded 1B.2B trajectories cross this offset in time. Keep the normal 100,000-step check, physical switches and pressure safety active. No position rewrite, manual reset or staging move.

Require a verified pause, vent GPIO, return to the home switch, release and fine approach, closure, pressure loss and fresh recovery, followed by the correct next pulse. Verify 20 completed timers, all 19 gaps ≥25,000 µs, idle teardown and intact evidence. Stop the series on any failure. Record when the other channel can resume. Step counts, GPIO and timer evidence cannot establish actual shaft travel, valve motion or liquid delivery.

After reviewing the exact bench image, qualify passive service with motor power inhibited. Use a fresh attended grant for one refuel train. Review its trace and operator observations before a separate grant for two trains on one flash, refuel then print. Restore exact released firmware, SAFE 30/30 and normal host access after each session and verify independent final status. Keep 1B.3A open until all three sessions pass.

**First hardware attempt.** The passive suite passed on `83ed8f42`. During collector run `2912918595`, the early refuel home began after pair three. The return took 916 ms. Refuel recovered in 1,230 ms and fired 3 ms later. All 20 timer records passed, but a guard failed before the diagnostic acknowledged completion. The operator noticed nothing unusual and could not distinguish the reset. The release was restored and verified. The repeat pair was withheld.

**Revised local trial.** The final print start was 12,742 steps, eight below the diagnostic ceiling. The failed build recorded neither a specific guard reason nor a continuous trace. An overrun is plausible and remains unconfirmed. During this interruption print advanced 674 steps between pulse starts, versus 300–360 in five ordinary trials. Allow another 400 print steps only after the refuel trip. Keep the original setup, refuel and print-home limits. Record the first guard failure before cancellation and retain failed traces when export is safe. Even a failure after 20 timer completions stops the series. Review the revised image and repeat the passive and single-refuel sessions before seeking approval for a pair.

**Revised qualification passed.** On `fd0645c2` the passive suite and three early-home trains passed. Both refuel homes and the print home recovered. All 60 timers completed and all 57 intervals met the minimum (shortest 25,106 µs). Two print starts exceeded the old diagnostic ceiling in the single refuel trial. This supports the suspected overrun but cannot identify the previous fault retrospectively. Each session ended on verified released firmware and SAFE 30/30.

##### 1B.3B — Determine which limit trips first, independently per regulator

[LAB-119](https://linear.app/labcraft-workspace/issue/LAB-119) · Requires 1B.3A. The owner confirms stopping clearance. The switch positions are unknown and may differ. No separate mechanical survey is planned.

Use the [staged qualification procedure](pi_development_workflow_plan.md#staged-automatic-home). Earlier inhibited checks verified the independent print PG13 and refuel PG14 inputs on this fixture. The operator no longer needs to reach or press the switches. Retain the standard passive service checks with motor power inhibited and verify release restoration before the separate powered grant. Both inputs must be released before initial homing. Keep the real switch and software travel protections active.

Qualify refuel first, then print under separate grants. Home both, open the selected vent, verify ambient pressure and advance the selected regulator to absolute position 70,000. Monitor the motion independently while regulation is paused. Verify completion before closing the vent and settling. Drive only the selected outlet at requested 20 Hz. Keep the real 100,000-step trigger and switch active. Record the first raw signal, confirmed switch, threshold observation, stopping position, actual home origin, recovery and next pulse. Abort on a trip during staging or setup, an unexpected input, unsafe pressure, stale data, stalled progress, lost authority or an exhausted bound. Require a single natural home under load, fresh recovery, timed continuation and idle teardown. Restore exact release, SAFE 30/30 and independent final status after each session.

Report both origins independently and preserve ambiguity if order cannot be resolved. A software-first result leaves the switch position unknown. Controller steps do not measure the mechanical stop or delivered volume.

**Print setup revision.** A 2,507-count reading at the end of the initial dwell stopped the first print trial before any pulse. Allow 100 ms at 2,512 ±44 counts for staged print setup only. Restart that interval on an ordinary miss within the original 15 s budget. Keep the 95,000-step cutoff through the first pulse start. Require the usual ±4 counts for every print pulse and post-home readiness. Refuel retains ±8 counts. Verify the setup and recovery bands separately in replay.

**Print pulse revision.** The previous print train completed 1,000 pulses at 1.0 psi and 1,300 µs without triggering either limit. Keep the 1.0 psi target, use 2,500 µs print pulses and allow 1,300 starts including three after recovery. Refuel retains 0.5 psi, 3,000 µs and 1,000 starts. The 80 s train deadline applies to both.

**Baseline results.** Both regulators reached 100,000 controller steps before any observed extent signal. Both switch positions remain unknown. Refuel on `d69e82e8` completed 624 pulses, homed, confirmed home-switch release after 800 accounted backoff steps, regained pressure and completed three more pulses.

Print on `2ff02054` passed the hands-off passive checks. During the powered trial all 451 pulses completed before the step trigger. Dispensing paused and the vent output asserted. A diagnostic pressure check canceled the return after 40 accounted reverse steps. The report identifies neither the channel nor the failed check. A rejected reading during venting is possible. The trial ended before the home-switch release phase implicated in the customer incident. Print recovery and resumption remain unverified. Both sessions ended on verified released firmware and SAFE 30/30. See LAB-119 for the records.

##### 1B.3C — Qualify any remaining trigger per regulator

[LAB-120](https://linear.app/labcraft-workspace/issue/LAB-120) · Deferred to 9 with separate attended authority

Credit a fully witnessed natural home only for its actual origin and regulator. If a switch wins, consider a lower diagnostic threshold with a reviewed margin for that channel. If the software limit wins, review an early switch fixture. Never increase or bypass a limit to force contact. Compare pause, switch release, reversal, fresh recovery and next pulse for each remaining path. Production thresholds stay unchanged pending separate evidence and review. Exclude deliberate overpressure, jams and leaks.

### 2A — Fix execution_context errors when applying imaging calibrations

[LAB-101](https://linear.app/labcraft-workspace/issue/LAB-101/2a-fix-execution-context-errors-when-applying-imaging-calibrations) · Requires 1A

Trace the editable and locked execution paths in [Model.py](../FreeRTOS-interface/Model.py). Keep context validation at the execution boundary. Pass only supported arguments to the recording function. Reject an unexpected nonempty or stale context.

Demonstrate the failure and fix on an editable copy and untouched later stock. Cover one stock, two stocks and fill. A failed apply must retain the selected result and previous record. A retry must persist once and survive reload. Keep historical runs read-only.

### 2B — Record and apply mid-run recalibration at confirmed well boundaries

[LAB-102](https://linear.app/labcraft-workspace/issue/LAB-102/2b-record-and-apply-mid-run-recalibration-at-confirmed-well-boundaries) · Requires 2A

Permit an operator-confirmed change after dispensing has stopped, the queue is reconciled and no unresolved intent remains. Show old and new volumes, affected wells, count changes, concentration warnings and volume budgets. Validate the experiment revision, head, stock and settings again at commit. Record any replacement head explicitly.

Keep earlier counts and estimates immutable. Save the reason, time, identity, measurement reference and effective boundary. Recompute outstanding whole-droplet instructions including shared stocks and fill. Preserve history across save, reload and export. Test cancellation, failed writes and suspect delivery after a dry head. Defer within-well changes to 6B.

**Operator workflow.** Stop at a completed well and wait for the connected printer to finish clearing its queue. Leave the same execution active. Select a new measurement in Droplet Imaging and choose Apply. The review compares the heads and volumes and shows per-well counts, projected concentrations and printed volumes against the budget. Enter a reason, confirm the measurement and any replacement head, and apply to the remaining wells. Cancel leaves the selected measurement available. A changed queue, head, setting, result or checkpoint requires a fresh review. An interrupted allocation, unresolved command or missing prior head binding blocks the change.

If the head may have run dry, flag the affected completed wells during review. A blank list with the warning checked flags all completed wells for that stock. The plate shows an orange outline and a delivery warning for that stock after reload. Counts and estimated concentrations cannot establish liquid delivery. The app does not reprint flagged wells.

**Storage and rollback.** The first confirmed change creates a version 2 execution plan. Untouched plans stay at version 1. Each immutable revision records the completed well IDs for the stock, any new delivery flags, reason, time, old and new head IDs, volume estimates and measurement references. A missing prior measurement means the nominal estimate was used. Settings remain in the referenced calibration records. The earliest boundary covering a well fixes that stock's estimate. Later flags accumulate. The key CSV separates distinct ejection volumes, the concentration key uses each well's estimates and `calibration_boundaries.csv` exports the change history and settings.

Failed publication restores the previous files and runtime, or blocks further work if restoration fails. Before deployment the application change can be reverted independently. Older applications reject version 2. Updates and rollback from this build require `execution_plan_boundaries_v2` even before the first change. Keep the full experiment directory and a compatible build for any run with a recorded change. Never strip history or replace live progress with a pre-change copy. The combined qualification in 9 still needs to verify the stopped pass, head exchange and resumed print on the machine.

### 2C — Keep calibration history lookup off the Qt main thread

[LAB-103](https://linear.app/labcraft-workspace/issue/LAB-103/2c-keep-calibration-history-lookup-off-the-qt-main-thread) · Requires 1A

Profile [stream calibration startup](../FreeRTOS-interface/CalibrationClasses/Model.py) through [history lookup](../FreeRTOS-interface/CalibrationMemoryAggregator.py) and record validation. Move expensive lookup off the Qt thread. Bound repeated work and invalidate any cache when its authoritative inputs change.

Use empty, representative, growing and damaged synthetic histories with simultaneous status traffic. Measure reads, validation time, heartbeat gaps and valid-frame delivery. Preserve integrity checks and prior selection. Cancel safely on disconnect or experiment switch and reject stale worker results. Keep the existing silence timeout.

**Operator workflow.** During “Checking calibration history” the online stream process has opened its recording but has not requested settings or started acquisition. Stop cancels the lookup without sending restore commands. Disconnecting or switching experiments discards the pending result. If the session, execution plan, head, stock, target settings, eligibility or history changes, check the current setup and start calibration again. Refresh Recommendation retries the dialog lookup. A pending or failed lookup disables the previous recommended seed.

**Implementation.** A [single background worker](../FreeRTOS-interface/CalibrationHistoryLookup.py) groups each experiment index by session once per request. It validates the referenced records with the existing reader, selects the stream prior and uses the same records for any required recommendation rebuild. Concurrent dialog refreshes share the pending job. Each new request reads the history again. The worker checks file metadata for changes and stages derived files separately. Qt checks the active request and store revision before publishing. Cancellation takes effect between reads, so a slow file can delay a fresh lookup. It does not block Stop.

**Local verification and rollback.** [Simulated serial tests](../tests/test_stream_history_responsiveness.py) compare synchronous first and repeat reads with worker lookups, including a rebuild, a damaged recording and a deliberately delayed validation. The external pytest directory contains `stream_history_profile.json` with timing, validation and frame counts. A callback delay can explain UI unresponsiveness. Its role in the customer's two disconnects remains unproven. Repeat under representative Pi load in 9 with the original 2.5-second silence timeout. Revert the 2C application commit to return to synchronous lookup. Preserve all calibration records and execution plans. No data migration or firmware change is required.

### 3A — Investigate TMC2208 regulator reversal and home switch release

[LAB-104](https://linear.app/labcraft-workspace/issue/LAB-104/3a-investigate-tmc2208-regulator-reversal-and-home-switch-release) · Requires 1B

Trace [regulator homing](../firmware/Core/Src/PressureRegulator.cpp) and [switch release](../firmware/Core/Src/Stepper.cpp). Start offline with the customer's refuel input still asserted after 6,400 accounted backoff steps. Compare the retained traces for both channels. Separate requested movement, software-accounted edges, physical observation and switch input. Record coarse detection, stopping distance, direction change, stable release, final position and pressure recovery where available. Carry missing physical comparisons to 9.

Simulate switch bounce, delayed or absent release, rejected movement, timeouts and cancellation. Preserve the travel guard. Document a supported explanation or the limits of reproduction. A repeatable failure-handling test is required even if the original physical event does not recur.

**Offline result.** [The 3A investigation](tmc2208_home_release_investigation.md) reproduced the refusal to start fine approach after 16 completed 400-step chunks without release. The customer log records one autonomous refuel failure. All 33 completed homes in the retained 1B reports released after 400 or 800 accounted steps. The staged print return ended before release. No recording proves physical reversal or isolates the cause of the customer's high input. The shared release loop retains the guard, debounce and final confirmation. Keep physical comparisons in 9 and fault reporting and recovery in 3B.

### 3B — Verify regulator motion and report latched homing failures

[LAB-105](https://linear.app/labcraft-workspace/issue/LAB-105/3b-verify-regulator-motion-and-report-latched-homing-failures) · Requires 3A

For finite movement check acceptance, terminal reason, expected endpoint and phase-specific switch behavior. For active continuous regulation check timer activity and advancing steps. Handle zero movement, pauses and intentional stops. Shared TMC2208 UART wiring precludes relying on individual driver replies. Generated steps cannot prove plunger movement.

Route a latched home fault through [Orchestrator.cpp](../firmware/Core/Src/Orchestrator.cpp), transport and controller to the operator. Identify channel and failed phase. Stop dispatch, capture the interrupted command and end waits for unreachable completion. Exercise HELLO, CLEAR, resume and disconnect separately. Only a verified recovery may restore readiness.

**Implemented and tested locally.** [The motion policy](../firmware/Core/Inc/RegulatorMotionPolicy.h) checks timer and interrupt enablement and advancing STEP counts. The provisional stall window is the greater of 100 ms and four rounded-up step periods. Deliberate pauses, direction changes and print quiet intervals start a fresh window when stepping restarts. Reset and vacuum positioning require an accepted move, successful termination, matching step counts and endpoint, an idle drive and a released home input. A stationary request must already be idle with that input released. Regulator homing requires stable release after the existing final backoff. Travel allowances are unchanged.

The controller latches the first failure and blocks commands, new pulses and resume. The app stops the array even during a pending soft stop. Only confirmed prior work in the current session can receive completion credit. The interrupted well remains uncertain. The [operator procedure](print_recovery.md#when-a-regulator-stops) requires separate confirmations for queue clear and regulator homing. Recovery never restarts printing. The full machine home remains invalid.

**Negotiated protocol v1.** The owner authorized the firmware and app parsing changes for this milestone. Existing framing, checksums and normal queued commands are unchanged.

- HELLO with SEQ32, P1 `0x52454701`, P2 a fresh nonzero 32-bit session value and P3 the app's remembered fault ID or zero opts into HELLO_ACK capability `0x10`. Legacy hosts receive the previous status layout. Older firmware can operate normally without the new capability but cannot report or release this interlock. The app keeps a known fault blocked across a downgrade.
- Both negotiated status chunks carry tag `0x58`, 31 bytes in little-endian order (`<7B6I`). Seven bytes give version, state, regulator (0 print, 1 refuel, 2 unknown after reset), phase, reason, interrupted opcode and whether the fault arose in this session. Six 32-bit values give fault ID, interrupted sequence, previous completion, session, clear sequence and recovery request sequence. Zero indicates no fault, command or receipt where applicable. Phase and reason values follow the linked policy. State 0 is idle or verified success with matching receipts, 1 blocked, 2 cleared but inhibited, 3 homing. Missing or invalid negotiated evidence stops normal reconciliation.
- A settled CLEAR must report state 2 with the matching clear sequence, paused transport, zero depth, no pause watermark and equal accepted, current and retired counters in one frame. Recovery control `0x45` takes exactly SEQ32, P1 fault ID, P2 session and P3 clear sequence, each four bytes. It earns no command credit. The controller accepts a fresh request only while cleared and idle. Both workers must home successfully with final position, idle timer, closed valve and released switch checks. The controller waits up to 30 s for the workers. The app allows 35 s and requires matching success, an unpaused empty queue and unchanged retired and completed counters. A timeout never triggers an automatic retry.
- HELLO, disconnect and interruption invalidate recovery permission. A checked SRAM record can preserve the fault across a warm reset. The app can reassert a remembered fault if the board lost it. Neither method guarantees persistence after simultaneous power loss and app exit. Earlier-session counters cannot complete current work.

**Verification and rollback.** Local checks cover motion and latch policies, matching C++ and Python wire examples, stale and malformed data, lost acknowledgments, mixed versions, reconnect, failed recovery, interrupted arrays and the two operator confirmations. See LAB-105 for build sizes and evidence. In milestone 9, check normal reversals and final switch release on both regulators, the timing allowance, real reset retention and reconnection, idle queue, explicit rehoming and absence of automatic pressure or print restart. Use attended hardware authority and verified release restoration. Roll back the app, firmware source and tracked binary together.

### 4 — Detect ineffective pressure control and bound regulator recovery

[LAB-106](https://linear.app/labcraft-workspace/issue/LAB-106/4-detect-ineffective-pressure-control-and-bound-regulator-recovery) · Requires 1B, 3B

Separate invalid or stale readings, missing drive, ineffective or wrong-way response and slow convergence. When the valve is commanded closed and movement is expected, compare fresh pressure trends with direction and generated travel after measured response lag. Account for venting, settling, dispensing, pauses, reversals and small corrections. Enforce elapsed-time and travel bounds even with intermittent progress.

Test the expected drop during intentional venting separately from closed-valve recovery. Preserve sensor communication, overpressure and travel protections throughout. Require fresh pressure before dispensing. Retain the first failed check, channel, sample age, incoming and previous readings and time relative to the vent command so a diagnostic stop can be distinguished from a failed home.

Inhibit pulses and further commands, limit drive under existing protections, retain diagnostics and permit passive checks first. Require operator acknowledgement before bounded active recovery. Persistent faults stay latched. Require stable readiness, reconciled progress and explicit resume. No automatic board-reset loop.

**Local implementation.** The [response monitor](../firmware/Core/Inc/PressureResponsePolicy.h) runs alongside the 3B STEP and timer checks. The limits below are provisional. They use LC-001 open-air observations from the five 1B.2B runs, the three passing 1B.3A runs and the staged refuel return. These trials do not cover loaded heads, the full pressure range or all vacuum settings.

| Measurement or limit | Print | Refuel |
| --- | ---: | ---: |
| Setup target and span from nominal ambient | 1.0 psi, 874 raw counts | 0.5 psi, 437 raw counts |
| Latest five-count rise during setup | 115 ms | 89 ms |
| Slowest setup / post-home recovery | 1,914 / 1,685 ms | 1,359 / 1,364 ms |
| Largest position at first pulse after setup from 100 steps | 12,122 | 6,670 |
| Minimum sustained correction before comparison | 280 ms and 500 steps | 230 ms and 400 steps |
| Base time and cumulative travel limit | 5 s and 25,000 steps | 4 s and 15,000 steps |

The comparison delay exceeds twice the observed five-count lag on each channel. The travel gate corresponds to about 250 / 200 ms at the 2,000-step/s starting minimum. Require at least 16 counts of error in the direction of drive. Once both gates are met, three distinct conversions that fail to gain five counts trigger a stop. A net loss of eight or more counts is reported as wrong-way response. Small corrections, reversals and dispensing disturbances restart the comparison. Holds exclude intentional idle time. Progress alone cannot reset the absolute budgets. Larger starting errors add 3 ms and 20 steps per raw count beyond the measured span, capped at 90,000 steps. Existing independent travel and switch guards remain in force. A waiting consumer has a 20 s backstop, or 500 ms for an unavailable drive or open vent outside intentional holds, homing and reset.

An invalid sample or one older than 20 ms immediately inhibits pressure-driven stepping and dispensing on that channel. Three fresh conversions allow transient recovery. Persistent bad readings latch after 150 ms. Only a fresh, in-range downward step from above 1,725 to at least 1,550 during the first 100 ms of a commanded and asserted vent can exceed the normal slew check. Communication, status bits, rails, upward spikes, overpressure and diagnostic range checks remain active. After vent closure, activation or a target change, require at least two distinct fresh in-band conversions newer than that boundary. A second automatic limit home before recovery is a fault.

**Operator and evidence.** Use the [3B recovery procedure](print_recovery.md#when-a-regulator-stops). The owner authorized ten additional reasons in byte 4 (zero-based) of the existing 31-byte v1 status. The app shows the first observation in the fault message, recovery bar and interrupted array audit. Commands and operator confirmations are unchanged.

| Reason | Controller observation |
| --- | --- |
| 11 / 12 | Invalid conversion or acquisition / stale readings |
| 13 / 14 | Insufficient change / wrong direction |
| 15 / 16 | Time limit / cumulative travel limit |
| 17 / 18 | Vent open when pressure was required / overpressure trip |
| 19 / 20 | Repeated home before readiness / pressure control unavailable |

These reasons require phase 10 (regulation) and port 0 or 1. Earlier reasons 1–10 retain their meaning. An intermediate 3B app rejects unfamiliar reasons and blocks transport. Pair the updated app and firmware. The controller log adds the exact check, source (control or diagnostic), channel (0 print, 1 refuel), age, incoming and previous raw values, rejection code, vent state and milliseconds since its last opening (`UINT32_MAX` if none). Control failures retain the first evidence in RAM until successful recovery or board reset. Save the log for post-reset diagnosis. The staged diagnostic records the pressure failure before teardown. The historical print stop still lacks this evidence.

After separate operator confirmations, check both channels passively before moving. Require three new readings from each within 500 ms before homing, then three more within 500 ms after homing, each channel within 1,550–1,725 and a 12-count spread. These checks use the staging ambient envelope and reject a latched safety fault. A successful ambient check cannot establish response under load. The user must deliberately restart pressure control and printing. The interrupted well still requires review.

**Local replay and bench handoff.** Replayed 1,636 samples from nine successful runs, including all four recorded returns. Applied rates and direction supplied an estimate of travel. All four reached the two-reading threshold without a false stop. Tests also inject invalid, stale, flat, reversed and slow signals, missing STEP progress, late readiness, repeated interruptions and absolute travel exhaustion. In 9, verify loaded and open-air operation, vacuum, pulse spacing, final switch release, both vent transitions and fault recovery. Confirm the new limits on both channels. Revert the complete milestone including its binary to return to 3B.

### 4.5A — Correct stack risks, vacuum validation and regulator synchronization

[LAB-121](https://linear.app/labcraft-workspace/issue/LAB-121/45a-correct-firmware-stack-risks-vacuum-validation-and-regulator) · Requires 4

Use M4 at `9bac7fdb` as the local comparison. Audit tasks, timer callbacks and failure paths in the compiled image. Remove stack exhaustion risks in pressure-trip and deferred gripper reporting. Record build-time flash, RAM and stack estimates with their limitations. Use the same bounded refuel vacuum validation for ordinary commands and diagnostics. Verify exit, failure and cancellation. Review pressure, target and quiet transitions across task priorities. Exercise interrupted operations and concurrent faults offline. Keep protocol and hardware unchanged.

**Local changes.** Pressure trips, gripper timer failures and startup error paths use [bounded messages](../firmware/Core/Inc/FaultLine.h). The printer has a dedicated 1,536-byte static stack. Idle, heartbeat, LED and XYZ homing tasks have more stack space. The Production [resource check](../firmware/scripts/check_firmware_resources.py) follows fixed ARM stack frames, direct calls and known timer callbacks. It compares the listing with the built image and requires the tracked binary to match. Each estimate includes a 208-byte context allowance.

| Production check | Result |
| --- | --- |
| Application flash | 329,640 of 393,216 bytes used, 352 more than M4 |
| Linked RAM including reservations | 101,264 of 131,072 bytes used |
| Modeled stack margin after context save | Positive for all 18 entries. Printer 400 bytes, pressure sensor 288, timer service 296, regulator 816. Startup has the smallest margin at 160 bytes. |
| Developer flash | 1,008 bytes free. Use a focused diagnostic profile for further measurements. |

The stack check cannot cover all indirect calls, variable frames, recursion, library assertion termination or interrupt nesting. Some maximum paths combine mutually exclusive branches. Measure stack and heap under load before accepting the margins. Keep the compiler settings for drivers and timer code unchanged. Only bounded formatting and portable calculations use local size optimization.

**Vacuum.** At −1 psi the expected reading is 764 counts. The normal lower limit of 1,200 would reject it. Only active, uninterrupted refuel vacuum selects the previous fixture floor of 240 counts (−1.6 psi) per conversion. The commanded minimum remains −1 psi. The 7,000 upper limit, 250-count slew limit, status, freshness and overpressure checks remain in effect. The diagnostics share these limits. On pause or exit the next conversion uses the normal range. A fault, clear, shutdown or new session cancels vacuum. Confirm the behavior during real vacuum transitions, including a rapid return to ambient, in 4.5C.

**Interruptions.** Publish target and response changes together. Keep pre-pulse quiet distinct from timed settling. Canceling a quiet interval prevents a later completion from restarting it. Check regulator stop, cancellation and fault state again before arming the timer. Retain the first fault if the other channel fails during recovery. Host tests exercise these decisions and timer wraparound. Verify task interleaving and latency on the fixture. See LAB-121 for the exact build and local test record. To roll back, revert the whole 4.5A commit with its Production image to M4 and rerun the gate.

### 4.5B — Add lightweight diagnostic measurements

[LAB-122](https://linear.app/labcraft-workspace/issue/LAB-122/45b-measure-scheduling-stack-margins-and-communication-in-an-existing) · Requires 4.5A and a separate handoff

Extend an existing diagnostic configuration. Record minimum remaining task stacks and heap, regulator periods, longest critical sections, sensor gaps, command latency, attempted and successful status transmissions, pulse timing and pressure inhibition reasons. Bound collection overhead and check overflow. Avoid per-pulse logging. Compare diagnostic and Production builds. Obtain scope before any wire changes.

**Collection.** The standard Pressure profile (`LC_PRESSURE_QUALIFICATION=1`) accumulates one summary from HELLO acknowledgment handling through orderly shutdown. The other five profiles compile out the probes. The same Pressure profile can observe ordinary application commands as well as the existing diagnostic workloads. No new selector, message, app parser or motion is required.

During an authorized campaign, capture the separate 115,200 baud USART1 controller log through the end of the report. The self-test connection uses USART2. Confirm the debug log is available before relying on a run. After the BYE_DONE send attempt, the orchestrator takes one task snapshot and emits numbered `[Perf]` lines. Export waits for an idle logger and stops on a new HELLO, sustained logger congestion or a one-second export deadline. A reset, lost log, missing end or incomplete shutdown can leave no usable evidence. Preserve any partial output for investigation.

Require a version 1 begin line numbered zero, consecutive line numbers, a matching session ID and generation at the end, and zero flags. Check the reported task count and names against the expected live tasks. Flag bits indicate counter saturation (1), an invalid or ambiguous clock interval (2), an incomplete stack snapshot or exhausted stack (4), an unmatched status attempt (8), or a HELLO that interrupted the previous session (16). Treat an absent measurement or a zero sample count as unobserved.

| Log field | Interpretation |
| --- | --- |
| `memory`, `stack` | Current and minimum ever free FreeRTOS heap in bytes, task snapshot duration in µs and minimum unused stack in 32-bit words since task creation. PRegP and PRegR identify the two regulator tasks. FlashMon is sampled before deletion. Its minimum covers the reported number of retired instances. |
| `loopP/R`, `freshP/R` | Loop entry periods, restarting after activation and home. Gaps between accepted conversions on each port include missed and rejected reads. Sensor focus can intentionally leave the other channel unsampled. |
| `dispatch`, `ackwait` | Complete inbound command frame to queued command dispatch, and acknowledgment creation to dequeue. Queued work can delay dispatch. Neither interval measures the host round trip. |
| `status`, `statusTx`, `statusGap` | Attempts and successful sends per chunk, send duration including mutex wait, and spacing between successful sends outside commanded pauses. A successful controller send does not prove host reception. |
| `pulseP/R`, `phase` | Timing between queued timer starts on the same port and across both ports within a train. A new train resets the timing baseline. A pause within a train can extend the gap. These observations cannot establish physical delivery. |
| `port` | Channel 0 print or 1 refuel. Rejected conversions, queued starts, and denied readiness polls attributed once each to invalid, stale, safety or regulator block, inactive or held, vent, settling, or remaining pressure qualification, in that field order. |
| `critical` | Sample publication, target change, response monitor, quiet entry, recovery publication, valve admission and regulator timer arm. Times cover the selected critical section bodies through the measurement point. |
| `updates` | Cost of updating counters inside the observer lock. Excludes lock entry and exit, call setup, and recording that cost. Compare with Production to assess total impact. |

Timing rows show count and minimum, mean and maximum in microseconds from the existing 1 MHz TIM5. Histogram bins have inclusive upper limits of 1, 5, 10, 20 and 50 ms followed by a final bin above 50 ms. The 1 µs resolution can produce zeros on short paths. The millisecond clock cross-check excludes ambiguous gaps above 4,000 seconds. The task scan suspends scheduling only during the snapshot after shutdown. No measurement drives a fault threshold. Calibration of the timing overhead and confirmation of the debug capture remain open for 4.5C.

**Offline comparison.** M4.5B Production remains 329,640 bytes and matches M4.5A outside its build timestamp. Pressure uses 340,816 bytes of flash and 102,536 bytes of linked RAM including reservations. Relative to the M4.5A Pressure image this adds 6,992 bytes of flash and 1,008 bytes of linked RAM. The two 16-entry internal queues also require 256 extra bytes within the existing RTOS heap for their timestamps. The linked measurement paths used during a workload call only the tick reader and FreeRTOS critical section primitives outside the measurement code. The host replay exercised two simulated hours of 200 Hz sampling. Actual execution overhead, stack and heap headroom still require measurements. See LAB-122 for the verification record. Revert the complete milestone including its binary to return to M4.5A.

### 4.5C — Compare the accumulated changes on the attended TMC2208 fixture

[LAB-123](https://linear.app/labcraft-workspace/issue/LAB-123/45c-qualify-the-accumulated-firmware-on-an-attended-tmc2208-fixture) · Requires 4.5B and separate attended authority

Use the corrected 1B baseline. Before 4.5D, qualify passive communication and memory, open-air timing, app pressure startup and vacuum (4.5C.1), and sustained alternating dispensing (4.5C.2). Record build, fixture, latency, memory, pulse intervals and faults. Restore verified released firmware and SAFE after each campaign. Keep the integrated checks below as mandatory release work in 9. Avoid repeating manual switch exercises.

**Checkpoint on LC-001, 2026-12-19.** Both passive runs passed. On `cd94010a`
the ten open-air pairs completed with 25.118 ms minimum spacing and an
oldest pressure reading of 8 ms at pulse start. Across the entire run both
sensors also showed two gaps over 50 ms each, peaking at 527 ms. The record
cannot locate those gaps relative to trace export.

The Pressure-only comparison on `f94edd53` completed both homes in 1.170 s
and stopped during the refuel readiness wait with zero pulses. It never
reached the changed trace sender. The reason is unresolved. The original
reader saved timing data and discarded separate controller fault lines.
All four sessions restored v1.3.1, passed released SAFE 30/30 and left no
related processes.

**Startup investigation.** Enabling regulation resumes a higher-priority
task. The previous trace enabled both channels before assigning the refuel
target and kept print active at its old target until refuel settled. Cleanup
also allowed 50 ms of active regulation toward the old targets. With a
constant input of 1,644–1,646 counts from the separate passive check, the
5 ms ramp toward the boot reference of 1,638 produces a 6–8 count error
toward home, outside the three-count drive tolerance. This reproduces the
direction decision only. The failed run did not preserve the readings or
switch state at that instant. A controller abort remains possible.

The corrected trace starts refuel at its requested target and leaves print
paused until refuel is ready. It checks the permit between stages and
pauses both channels before restoring their prior settings. The app's
regulation toggle enables each channel independently of pressure commands.
An enabled channel with only its boot reference now monitors the sensor and
waits for its first target without regulating or signaling ready. Explicit
zero, preset targets and deliberate resume retain their normal meaning.
See the [firmware map](../firmware/docs/repo_map.md) for the setup record.

**Local startup checks.** All six profiles passed 575 host tests and the
Windows checks passed 427 tests. Production uses 330,280 bytes of flash
(+640) and 101,264 bytes of linked RAM including reservations. The static
regulator and pressure sensor stack margins after context are unchanged
at 816 and 288 bytes. The orchestrator estimate dropped from 14,072 to
13,752 bytes spare. Confirm real stack usage and loop timing on the bench.
Pressure has 51,080 bytes free. Developer has only 480 bytes free. Keep
the setup failure record in the focused Pressure image.

**Retained fault on the startup image.** Passive session
`43bffa2f-2617-4214-94e5-b141448ea1bf` on `04779dcc` received HELLO_ACK but
could not start candidate SAFE. Before that refusal the debug channel
reported print (0), regulation (10), unexpected limit (9), interrupted
command 1, completed command 0. These are command numbers, not pulse counts.
No powered startup ran. The operator confirmed continuous controller logic
power between sessions. The two Pressure images place the same checked
24-byte fault record at `0x20018b74`. This strongly links the fault to
the previous powered comparison. It cannot identify a physical switch
edge, prove the cause of the input or establish the time of the event.
The v1.3.1 restoration passed 30/30 SAFE, released status and protected
invariance with no related processes. It does not verify regulator recovery.

**Local recovery change.** A retained fault previously refused every
ordinary request, including the identity test required to reach the app.
Production and Pressure now allow one exact, non-actuating identity test
per retained-fault boot. The fault and pause remain. The Developer build
keeps the refusal. No wire format changed. The fixture uses the app's
existing, separately confirmed clear and regulator recovery controls with
no general work, pressure targets or retries. Stop if the retained record
is missing or does not match. A successful home never replays a command.

All six builds passed 578 host tests. Production uses 332,048 bytes of
flash (+1,768), with 61,168 free. Linked RAM remains 101,264 bytes. Static
stack estimates for the orchestrator, regulator and sensor remain 13,752,
816 and 288 bytes spare after context. Pressure has 49,312 bytes free
and retains the same record address. Developer has 464 bytes free. Validate
actual memory and scheduling on hardware. Roll back the recovery change,
tooling and matching Production binary together to `cd2d2fad` and rerun
the firmware gate. That revision will again refuse SAFE on a retained fault.

**Recovery and timing checkpoint on LC-001, 2026-12-19.** On `286aa378`
the retained print limit survived SAFE. The separately confirmed clear
and rehome operations verified both references and ambient readings.
Passive qualification passed. The powered run homed both channels in
407 ms, started refuel before print and completed all 20 timers. The
705.932 ms span was within the five corrected 1B.2B runs. The maximum
sampling gaps were 11.362 ms print and 12 ms refuel. Each channel added
101 intervals during trace export without a rejection. All three sessions
restored v1.3.1 and passed released SAFE 30/30.

The timed qualification for `f43764fc-92d2-4b2e-97b2-4abc54c48271`
failed. The initial SAFE sent two identical HELLOs before START. The
recorder restarted on the second acknowledgment and reported generation
2 with the interruption flag. The powered trace remained intact. The
cause of the delayed acknowledgment is unknown.

**Local recorder change.** Only the standard Pressure build preserves
the recording for consecutive identical collector HELLOs before work
begins, within the original eight-second handshake. Keep normal command
handling and the strict evidence checks. All six profiles built and
passed 580 host tests. The Pressure image grew by 176 bytes to 344,080,
leaving 49,136 bytes free. Production remained 332,048 bytes. To roll
back, restore the integration source and paired binary at `7c8bb902`.

**Recorder checkpoint on LC-001.** On `5db695e5` the six passive and three
powered reports passed with consecutive generations and zero flags. Initial
SAFE sent HELLO once on both runs, leaving retries covered by offline replay.
Both regulators homed. Refuel settled before print. The ten pairs completed
in 601.861 ms from first to last start, with at least 25.252 ms separation.
Sampling gaps peaked at 14.000 ms print and 13.421 ms refuel, including trace
export. Both sessions restored v1.3.1 and passed SAFE 30/30.

#### 4.5C.1 — App startup and one dry vacuum transition

Use the [attended app pressure procedure](pi_development_workflow_plan.md#attended-app-pressure-checks)
on the same recorder bytes. Observe both position estimates at ambient after
enable and the untargeted channel during the first pressure command. Check
independent targets, stop, preset and restart. With a confirmed dry path,
exercise one refuel transition to −1 psi, return to ambient, exit with a
syringe reset and verify normal positive regulation. No dispensing. Check
for unexpected travel, rejects, pressure faults and missing status.

#### 4.5C.2 — One sustained open-air dispense

After review of 4.5C.1, obtain a separate grant for one 200-pair command.
Use the short 2104 pressures, widths and requested rate. Require both app
and controller evidence of progress and completion, 200 starts per channel,
399 alternating intervals of at least 25 ms, intact timing and memory reports
and verified shutdown. Review throughput against the short baseline with the
different duration and status traffic identified. Do not treat a commanded
start as proof of delivered volume or partial command completion.

**4.5C completed on 2026-12-19.** The passive, 2104 and both app sessions passed on
the same recorder binary. Each restored verified v1.3.1 and final SAFE 30/30.
The observed vacuum transition and sustained cadence are recorded below.
Reverting the host cases leaves the short 2104 and the original passive
service available. To roll back the startup fix, return to `6f5554ad` with
its matching Production binary and repeat the local gate.

### 4.5D — Establish the regression criteria for later milestones

[LAB-124](https://linear.app/labcraft-workspace/issue/LAB-124/45d-set-regression-criteria-and-record-the-pre-m5-performance-baseline) · Requires 4.5C

**Decision, 2026-12-19.** Accept the following reference for normal shared-PDN
TMC2208 operation before milestone 5. Use these limits to review changes
offline. They never command a reset, change a timeout or relax a firmware
interlock. The four current runs pass the checks below. The older five
trains establish the short reference. Qualification of the integrated
release remains in section 9.

#### Reference workloads and evidence

Use [LAB-116](https://linear.app/labcraft-workspace/issue/LAB-116) for the
five corrected 2104 trains on `2c0117b0`. [LAB-123](https://linear.app/labcraft-workspace/issue/LAB-123)
identifies the four accepted sessions below. The passive and short runs used
`5db695e5`. The two app trials used `4a5c3c1f`. Both bench commits contain
the same firmware tree and 344,080-byte Pressure image (SHA-256
`e54b60458ae62bbdff3816c35f026f1ac8fb9113b7f25ab9d8e4ae0d87d91de9`).
Production at `0f8d5f86` is the source and build reference. Only Pressure
records these timings. Production runtime cost remains unmeasured.

All dispensing runs used open air, 1.0/0.5 psi print/refuel, 1,300/3,000 µs
and a requested 20 pairs/s. Times between starts are controller measurements.
App stage times include status confirmation. Keep each workload separate.

| Workload | Measured result | Interpretation |
| --- | --- | --- |
| Corrected 1B.2B, five 10-pair trains | 100 completed timers, 95 gaps of 25.113–64.042 ms. First-to-last spans 547.914–705.958 ms, median 619.914 ms. | Use the median for the short comparison. Setup and export are outside these spans. |
| Passive, six summaries | Both channels returned 100 samples in 1 s and 1,000 in 10 s. Maximum gap 12 ms in each check, 19.001 ms including initial SAFE. Four driver transmissions succeeded and unsupported 1049 was refused. | Zero starts. Shared driver writes cannot prove individual motor travel. |
| Short 2104, three summaries | 20 completed timers, 19 gaps of 25.252–63.246 ms, span 601.861 ms. Oldest start sample 8 ms. Each channel added 92 intervals during 918 ms of export. | Inside the corrected range. The diagnostic pauses normal status traffic. Use the app cases for communication under load. |
| App startup, three summaries | 11 stages, 15 accepted commands. Both positions held at 250 before targets. Refuel held there while print rose. Measured 0.998/0.494 psi, then 0.752/0.498 after restart. | Vacuum, ambient and positive recovery took 6.367, 1.722 and 3.581 s. Three readings met the −1 psi tolerance of ±120 counts (±0.137 psi). The minimum was −0.916 psi just after the ambient command. Refuel reached −0.003 at ambient and +0.501 after reset. A steady −1 psi hold remains untested. |
| Sustained app command, three summaries | 200 starts per valve. All 94 count reports reconciled, ending at 200 complete and 0 remaining. 399 intervals of 25.053–65.015 ms, mean 30.852 ms. First to last ≈12.31 s, host confirmation 12.635 s. | About 16.2 pairs/s. 18 gaps exceeded 50 ms. The controller recorded 385/583 pressure-readiness waits and no stale or invalid holds. Wait counts are polls. The command and timer records cannot establish liquid delivery. |

**Deviations reviewed.** The new short train homed in 1,171 ms and settled
in 1,933/1,399 ms, 21/22/40 ms above the respective older maxima. All three
differences are under 3% of those maxima. Starting travel and the corrected
target sequence affect setup. Keep the new values visible for repeat comparison.
The longer train maintained comparable mean spacing during ordinary status
traffic. One trial per app case cannot establish variability or a production
speedup. Keep the earlier same-tick starts, 527 ms sampling gap, retained limit
and interrupted recorder reports as historical failures. Their data do
not contribute to passing reference values.

#### Timing and resource limits

Print/refuel pairs below are maxima in milliseconds during the indicated
workload. The final row includes the surrounding SAFE checks and probes.
The recorder measures dispatch from complete command reception and ACK wait
from creation to dequeue. Host observations use the app's own clock.

| Window | Sensor gaps P/R | Regulator loop P/R | Dispatch / ACK wait | Status send / gap | Received by app |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2104 including export | 14.000 / 13.421 | 5.013 / 5.016 | 1.378 / 9.608 | 13.746 / unobserved | No app |
| Startup | 12.494 / 13.002 | 5.011 / 5.054 | 1.382 / 9.585 | 18.797 / 68.260 | 336 of 336 |
| Sustained | 12.038 / 12.002 | 5.015 / 5.017 | 1.390 / 32.405 | 18.793 / 68.364 | 287 of 287 |
| All 15 summaries | 18.278 / 19.001 | 5.015 / 5.054 | 8.882 / 47.905 | 18.797 / 68.364 | 623 of 623 during app windows |

The largest dispatch and ACK waits occurred during initial SAFE sessions.
In the sustained session the host waited 36.32 ms for HELLO. All ten
queued commands were acknowledged within 5.63 ms of the app's transmit
record. Across both app cases that maximum was 5.705 ms
and the longest observed host status gap was 71.994 ms.
Keep handshake, ordinary commands and queue backlog distinct.

**Memory.** Production uses 332,048/393,216 bytes of flash and
101,264/131,072 bytes of linked RAM including reservations. Pressure has
49,136 bytes of flash free. Developer has only 464 bytes free. Prefer a
focused profile for new measurement work. All 15 snapshots show a 12,648-byte
minimum free RTOS heap. Linked RAM headroom and free RTOS heap are separate.

Minimum unused stack across observed tasks, in 32-bit words. Each percentage
uses that task's own allocation from the [resource check](../firmware/scripts/check_firmware_resources.py).

| Task | Free / allocated | Free |
| --- | ---: | ---: |
| Status, lowest fraction | 213 / 512 | 41.6% |
| Regulator home, print / refuel | 360 / 768 and 346 / 768 | 46.9% / 45.1% |
| Printer | 208 / 384 | 54.2% |
| Motor initialization, fewest words | 143 / 256 | 55.9% |
| Pressure sampling | 147 / 256 | 57.4% |
| Each regulator | 660 / 1,024 | 64.5% |
| Orchestrator | 3,636 / 5,120 | 71.0% |

The Production static check found positive margins for all 18 modeled entries
after the 208-byte context allowance. The smallest was 160 bytes at startup.
Regulator home had 328 bytes per task and the printer had 400 bytes. Static
worst paths and observed free stack answer different questions. XYZ workers
were idle, FlashMon did not run and fault handling was not stressed. Check
indirect calls, dynamic frames, interrupt nesting and any changed error or
timer paths separately before relying on the observed margin.

#### Acceptance and review procedure

**Block acceptance** if any check below fails on these normal workloads.
Stop on a live failure, preserve the first failure and complete the authorized
restoration. Never average away a failure or replay an interrupted command.

- Require the approved fixture and build, passing tests, complete samples,
  consecutive reports and zero recorder flags. Require matching boot and
  session evidence, all acknowledgments and no unexplained reset, fault,
  communication or status loss. Verify orderly shutdown, exact released
  identity, SAFE 30/30, normal access, unchanged protected state and zero
  related processes.
- Stop on unrequested movement, sensor rejection, stale readings, readiness
  timeout, unexpected home, invalid start, overlap, catch-up or lost counts.
  Keep pressure-readiness polling separate from stale or rejected readings.
  Require the existing idle, target, vacuum and stop assertions. During 2104
  require fresh samples at every start (age ≤20 ms), 20 completed timers,
  alternating order and continuing sampling on both channels through export.
- At the stated 20 Hz request, require every adjacent start interval ≥25 ms
  and each same-valve interval ≥50 ms. For the app train require one command,
  monotonic progress, completed plus remaining equal to 200 throughout the
  count reports, 200/0 at retirement, 200 starts per valve, 399 phase gaps,
  199 gaps per valve and host confirmation within 30 s. Aggregate counters
  cannot identify every edge or prove partial execution.
- Require every needed profile to fit, no stack overflow or allocation
  failure, positive modeled margins after context and at least 25% measured
  free stack on **each exercised task**. Compare free words with one quarter
  of allocated words without rounding. A required but unmeasured path needs
  evidence before sign-off. An idle snapshot cannot qualify an active task.

**Hold for review** when a trigger below is met. These are engineering
budgets selected from the observed peaks with room for scheduling variation.
They are screening limits, with too few runs to estimate a failure probability.
They apply to matched runs only. A single excursion prompts investigation
before sign-off. Keep the observed value, disposition and owner decision in
Linear. Do not increase a runtime limit to make a regression pass.

| Check | Review trigger |
| --- | --- |
| Throughput | More than 5% loss in rate against the matching reference below. Also review any adjacent gap over 75 ms or same-valve gap over 110 ms in normal open air. Peaks here were 65.015 and 99.991 ms. |
| Setup | More than 25% longer at comparable starting travel and sequencing. Use 1.171/1.933/1.399 s for short home/print/refuel setup. For the app compare home separately (3.247 s startup, 3.053 s sustained), independent print/refuel targets (2.250/1.732 s), restart (0.987 s), enable with preset targets (1.861 s) and the vacuum stages above. |
| Sensor and control timing | Accepted sample gap over 15 ms in active workloads including export, or over 20 ms in passive and SAFE windows. Loop interval over 6 ms during continuous regulation. These correspond to nominal 10 ms sampling and 5 ms regulation. Separate commanded pauses and compare only observed intervals. |
| Command latency | Dispatch over 2 ms in app work or 12 ms in SAFE/diagnostics. Firmware ACK queue wait over 50 ms in app work or 60 ms in SAFE/diagnostics. Host queued-command acknowledgment over 10 ms, excluding handshakes. |
| Status traffic | Controller send over 25 ms or interval over 85 ms at controller or host during normal app streaming. Compare sent and received totals and check sequence continuity. Exclude intentional suspension in 2104. |
| Resource headroom | Minimum free heap below 12,000 bytes, declining headroom across equivalent repetitions, or reduced static margin on a changed fault path. Recheck linked sizes and stack estimates after each relevant build. |
| Measurement cost | Measured critical-section body over 25 µs, counter update over 5 µs, shutdown stack scan over 5 ms. Observed maxima were 20 µs, 4 µs and 3.784 ms. These measurements exclude some instrumentation overhead. |

For a fixed number of intervals, throughput loss is
`1 − reference duration / candidate duration`. Apply the same formula to
mean interval when the interval count is fixed. Use the original units
and recorded precision.

- For **2104**, use the five-train median of 619,914 µs. Review above
  `619914 / 0.95` µs (about 652.54 ms). Two individual baseline runs
  exceeded this value. Compare a median of matched trains to resolve an
  alert, keeping all valid runs and reporting the spread.
- For **200 pairs**, use the recorder's mean alternating interval of 30,852 µs.
  Review above `30852 / 0.95` µs (first integer mean 32,476 µs). The
  recorder truncates its mean to whole microseconds. Keep app confirmation
  time separate. Never compare a 200-pair command to repeated 10-pair homes.

If a rate alert remains unexplained, compare at least three matched runs per
revision using the same count, profile, pressure, widths, fixture, startup
sequence and status load. Use the original five for the corrected short
reference where comparable. The sustained reference is a single trial, so
collect matched reference repeats if a decision requires them. A confirmed
loss above 5% blocks acceptance until corrected or explicitly accepted by
the owner. This exception concerns performance only. Additional trials
require separate authorization. No automatic reruns.

#### Repeatable subset for later changes

1. **Local first.** Run focused tests for changed paths, including timeout,
   cancellation, adverse ordering and evidence refusal. For firmware or HIL
   changes follow the combined gate below, compare Production and the
   relevant diagnostic builds, review the resource report and verify exact
   artifacts. A new image needs a reviewed qualification pin.
2. **Bench entry.** When the change requires hardware results, use the
   [attended procedure](pi_development_workflow_plan.md#attended-app-pressure-checks)
   with fresh preflight, status, sensor/driver checks and verified passive
   evidence for the exact image. Check the debug adapter. Require a fresh
   grant, shutdown, restoration and final status for each campaign.
3. **Select the affected cases.** Repeat the [short 2104](pi_development_workflow_plan.md#lab-18-attended-open-air-2104)
   and sustained app case for pulse timing, counting or queue changes.
   Repeat startup for homing, target, vacuum or regulator state changes.
   For shared scheduling, pressure sampling, transport or memory changes,
   run all three. Preserve original receipts, app events and debug logs
   externally. Recheck the [timing summaries](../tools/pressure_performance_log.py)
   and [app stages](../tools/qualification/app_pressure_report.py) against
   the recorded build and workload.
4. **Handoff.** Record build IDs, run IDs, settings, repetitions, measurements,
   deviations, restoration and remaining gaps in Linear. Return the affected
   change and paired binary to the last accepted revision if needed. Never
   substitute the Pressure image for Production. Keep loaded heads, arrays,
   automatic returns, interruption recovery and history under traffic in
   section 9. Stop here for owner direction before milestone 5.

### 5 — Preserve partial pulse counts and distinguish cancellation from success

[LAB-107](https://linear.app/labcraft-workspace/issue/LAB-107/5-preserve-partial-pulse-counts-and-distinguish-cancellation-from) · Requires 3B and 4.5D

Build on 1B.2A timer completion and command checks and the 1B.2B timing reference. Follow [Printer.cpp](../firmware/Core/Src/Printer.cpp) through the orchestrator and [well completion](../FreeRTOS-interface/Controller.py). Require a correlated outcome for normal and resumed dispatch before crediting progress or extending lookahead.

Correlate session, command, well, stock and calibration. Distinguish requested pulses, print starts, verified print completions, refuel completions, interrupted phase and termination reason. Design bounded result retention and idempotent receipt. Test missing, duplicate, reordered and incompatible results. Avoid per-pulse serial traffic or flash writes. Measure pulse spacing and resource cost against 1B. An electrical pulse does not prove liquid delivery.

#### Local implementation and limits

With owner approval, the [paired dispense protocol](../firmware/docs/repo_map.md#paired-dispense-result-v1)
uses the regulator session and command number. Both normal execution and
resume require all requested timer completions and a successful outcome.
For example, six print completions and five refuel completions can mean
refuel never started or its sixth start could not be verified. The phase
and separate start counts distinguish those cases. Cancellation after the
final timer still cannot certify a successful command.

Physical Print Array requires a matching dual-port controller and finalized
plan. The app keeps the existing 1,000-pair command limit. Before transmission,
it saves the command identity against the well, stock, head, calibration
and effective volume. It plans one physical well at a time. The controller
repeats one terminal result until it accepts the next command or changes
session. No write to flash or serial transmission occurs per pulse.

The app saves the [result](../FreeRTOS-interface/DispenseResult.py) once,
including an interruption reported after the first fault or Clear Queue
acknowledgment. Only matching success and command counters can trigger
progress. Three terminal reports without a matching result stop normal
dispatch. A malformed result, contradictory counts or failed save also
blocks credit. The [checkpoint](../FreeRTOS-interface/ExecutionResumeStore.py)
reads version 1 and uses version 2 for bound commands. It retains pending
evidence and the most recent completed dispense on that plan revision.
If evidence is lost before a restart, the pending well remains uncertain.
There is no automatic replay or credit for partial results. Preserve the
original files for reconciliation in 6B.

#### Local verification and remaining qualification

- The Debug firmware gate passed 583 host tests. Production uses 329,456
  bytes of flash (2,592 fewer than 4.5D) and 101,320 bytes of linked RAM
  (56 more). All 18 modeled stack margins are positive, including 400 bytes
  for the printer and 680 for status after context. Reusing integer encoders
  for status preserved field layout and resolved a Developer flash overflow.
  Developer has 3,056 bytes free and Pressure has 53,392.
- The Windows regression and workflow runs passed 1,016 distinct tests.
  Injected status frames exercise the physical command queue and saved
  evidence without opening a serial port. The three simulated UI cases
  cover ordinary completion, stop after well and immediate pause followed
  by a safe stop. They use the simulator's existing command path. Capture
  the transient Stop Pending control before the next event turn.
- The 20-byte result adds 22 bytes including its tag and length to each
  status carrying it. The largest payload is 201 of 208 bytes. At 115,200
  baud, 8N1, the largest framed transmission takes a nominal 17.80 ms,
  including 1.91 ms for the result. One Windows checkpoint sample grew
  from 1,102 to 1,391 bytes. Across 50 isolated decode and save operations,
  median time was 1.31 ms and p95 was 1.54 ms. This excludes model guards,
  audit, progress and Pi storage latency.
- Rechecked five 1B.2B traces and one 4.5C trace. Their historical adjacent
  gaps were 25.113–64.042 ms. The shortest same-valve gap was 51.108 ms.
  Separately, synthetic interruption checks covered all 41 boundaries in
  a ten-pair command. Only ten complete pairs could encode success.
- **Hardware acceptance remains open in section 9.** Apply the 4.5D criteria
  to startup, 2104 and sustained dispensing. The existing open-air commands
  use P3 zero. Also run tracked arrays with a matching app to check normal
  and resumed completion, cancellation before and between valve starts,
  timing under status load, runtime stack and well-to-well speed with one
  outstanding well. Require independent attended authority and verified
  restoration. No hardware operation is part of local validation.
- **Rollback** the app, firmware and binary together to `10f5f601` for
  development with untouched older fixtures. Keep version 2 checkpoints
  with a compatible reader. Never strip results or downgrade live files.

### 6A — Recover serial frame alignment and distinguish receive failures

[LAB-108](https://linear.app/labcraft-workspace/issue/LAB-108/6a-recover-serial-frame-alignment-and-distinguish-receive-failures) · Requires 1A

Exercise [SerialReader](../FreeRTOS-interface/Machine_FreeRTOS.py) with alternating status frames, short reads, one missing or extra byte, embedded start markers, invalid lengths, bad checksums and real silence. Preserve frame integrity, generation checks, handler order, callback backlog protection and the 2.5 s timeout. Follow the [MCU liveness contract](mcu_liveness_editor_milestone.md).

Demonstrate bounded return to valid framing after a disruption on an approved parser design. Track raw input, decoder rejection, validated frames, reader scheduling and UI delivery independently. Reproduce both a responsive UI during silence and a stalled UI while traffic continues.

#### Local implementation and qualification boundary

The owner approved the application parser change. The receive path runs
from MCU status, ACK and reset frames through SerialReader, Machine and
Controller to the model and connection-loss UI. The wire format, payload
handlers, retry policy, heartbeat monitoring and 2.5 s timeout are unchanged.

- Keep at most 259 bytes, including the two-byte header and checksum.
  Preserve short reads. Give the earliest plausible frame priority, even
  when a valid-looking packet occurs inside its payload. After a zero length
  or bad checksum advance one byte and search the retained suffix. An
  incomplete candidate can wait for at most its declared size or an empty
  read after 100 ms without input. Preserve the read time of the last byte
  so recovery cannot make older traffic look fresh.
- Stamp every validated frame in a read before delivering the first callback.
  Keep ordinary queue dispatch blocked during decoding and until all handlers
  finish in order. Keep the generation check, failed-handler block and
  stopped-reader block. No input flush, controller reset or command replay
  is part of alignment recovery.
- [Framing tests](../tests/test_serial_reader_failures.py) and
  [reader liveness tests](../tests/test_mcu_reader_liveness.py) exercise
  shifted alternating frames, interruption of every byte position, dense
  noise, reset and fault ordering, busy and idle reads, a blocked Qt thread
  and an unchanged silence cutoff. The previous reader missed all 120
  intact frames with a one-byte prefix and all 119 after loss of the first
  byte. Both sets now recover completely on synthetic input. The original
  customer byte stream was unavailable.
- The local regression and supplemental runs passed 697 distinct cases.
  All 662 synthetic frames were delivered across 21 history workloads.
  The longest worker heartbeat gap was 11.4 ms. A separate UI stall held
  52 callbacks past the silence timeout without losing the link or allowing
  premature dispatch. These are Windows results. The checksum lookup table
  matches the original bitwise calculation and existing wire vectors.
- Use [the receive diagnostics](application.md#mcu-receive-diagnostics) to compare read
  timing, rejected bytes, validated traffic, callback backlog and UI heartbeat.
  Snapshot counters describe the current reader generation. A read delay can
  include OS scheduling. These observations alone cannot identify a reset.
- Section 9 still requires representative Pi traffic, history load, status and
  acknowledgment timing under the 4.5D criteria. Keep corrupt input on fake
  links. Use existing Python and MCU facilities for live checks. There is no
  new firmware test requirement. Revert the 6A application commit as a unit
  for rollback. The M5 binary and experiment data need no change.

### 6B — Reconcile experiment progress after communication loss and reconnect

[LAB-109](https://linear.app/labcraft-workspace/issue/LAB-109/6b-reconcile-experiment-progress-after-communication-loss-and) · Requires 2B, 4, 5, 6A

Distinguish orderly shutdown, link loss, ordinary HELLO, hardware reset after repeated handshake failure and confirmed reboot. A session change alone proves neither reboot nor completed dispensing. Reconcile retained faults, queue boundaries, motion trust and [durable intents](../FreeRTOS-interface/ExecutionResumeStore.py) before allowing work.

Apply a proven result once. For a changed calibration retain the earlier contribution at its recorded volume and calculate the remaining target under the new calibration. Recheck rounding and budgets. Uncertain delivery stays visible across disconnect, restart and reload. Never blindly replay a request.

#### Operator procedure and local verification

1. Keep the original experiment and its checkpoint together. An ordinary
   reconnect starts a session. The app logs a reset request after repeated
   handshake failures separately from the controller's reset report. Debug
   text cannot establish a connection. A new session needs a fresh empty
   queue with reset counters before dispatch. A retained fault still requires
   its existing recovery sequence.
2. Follow the indicated recovery steps, including Clear Queue and regulator
   rehoming where required. Restore motion trust by homing, return the head
   to the rack and wait for an idle machine. In **Experiment Design** select
   the original active experiment. Check the reported well, stock, head,
   separate timer completions and stop reason. A missing receipt, unmatched
   refuel, unverified start, conflicting evidence or ambiguous legacy queue
   keeps printing blocked. Preserve the files for review.
3. **Review interrupted dispense** is available for one matched terminal
   pair boundary. Cancel if liquid delivery is suspect. Acceptance records
   only verified pairs and retains the original receipt. The app checks the
   session, motion trust, files and plate again before writing. It preserves
   an active rack and updates the affected well in place. After restart it
   rebuilds the saved setup through normal activation. The last reviewed
   allocation can complete the experiment. No step sends a print command.
4. Recheck the loaded head and calibration before explicitly starting the
   remaining work. Six of ten paired timer completions leave four at the same
   calibration. At 10 nL each the estimated contribution is 60 nL. For a
   100 nL target, recalibration to 20 nL leaves two pairs. Check the revised
   counts, concentration and volume warnings. The key CSV separates the
   counts for each volume. Counts cannot establish actual liquid transfer.

The [reconciliation code](../FreeRTOS-interface/ExecutionRecovery.py) verifies
the original plan revision and checkpoint. It writes absolute progress before
retiring the intent. If a write stops between files, reinspection can offer the
same decision without duplicating credit. A new HELLO cannot recover a lost
receipt from a prior session. Hard-aborted runs stay immutable.

**Local checks.** All 1,024 distinct Windows cases passed across communication
and control (502), application and execution (458), rollback and persistence
(51) and simulated workflows (13). Tests cover clean and lost links, reset and reconnect,
late acknowledgments, repeated results, interruption during review, changed
files or machine state, repeated recalibration and restart. See LAB-109 for
the revision and evidence. Section 9 retains the attended disconnect, reconnect,
rehome, tracked array and performance checks using the existing production
interface. No new firmware sequence or protocol change is required.

**Rollback.** Revert the application change as a unit before deployment.
Once version 3 data exists, keep the complete experiment and a compatible
reader with `execution_dispense_recovery_v3`. Never strip receipts or restore
older progress over a printed plate.

### 7A — Isolate editable experiment copies from live plate and execution state

[LAB-110](https://linear.app/labcraft-workspace/issue/LAB-110/7a-isolate-editable-experiment-copies-from-live-plate-and-execution) · Requires 2A

Reproduce creating a copy from an aborted experiment, closing the editor without applying, switching experiments and reloading. Isolate draft publication from live wells, calibration references, heads and progress. A fresh copy starts without execution history. Require a matching finalized and loaded plan before printing.

Test failed publication and cancellation. Verify source files remain intact and that no inherited live progress can be saved in a draft or used to bypass execution checkpoints.

**Local findings and implementation.** In a synthetic Qt reproduction an
operator copied a calibrated run aborted after one dispense and closed the
editor without applying. The copy publisher had changed the main window's
experiment paths and cleared its plan while retaining the old well objects.
A subsequent progress save wrote those targets and the recorded count as
legacy progress under the new name. The same path exported targets from an
unprinted plate. This reproduces a mechanism consistent with the reported
files. It cannot establish the operator's exact sequence.

- Creating a copy or choosing a folder now populates a separate editor model.
  The draft owns no runtime wells, heads or live calibration manager. Closing
  after publication keeps a saved draft with empty progress. Canceling before
  publication leaves no new experiment. No source receipts, measured volumes
  or calibrations become new execution evidence.
- Explicit finalization, load and read-only view use the existing projection
  paths after checking queue, gripper and calibration state. Rejection before
  plate replacement preserves the live experiment. A failed rebuild after
  teardown clears the partial plate, separates the still-open draft again
  and requires a reload. A fresh run uses only stocks referenced by wells,
  preventing a zero-volume fill head from invalidating a same-session reload.
- Progress writes check their folder and plan. Print Array requires a matching
  projection before motion. A late completion from a previous plate cannot
  credit a new well with the same stock and location. The existing controller,
  transport and firmware dispense checks still apply. An editable copy is
  never a continuation or an automatic repair for older mixed files.
- Simulations inspect previews separately from live state, wait for pending
  editor work, drive the discard prompt and shut down the owned optimizer
  thread. The capacity scenario generates with enough wells and loses one
  before finalization to exercise the late guard. The Start dialog cases use
  simulated loaded-head status and literal warnings. Older keys naming a
  single-option choice by its group can be previewed when the column and
  units match unambiguously.

**Application path.** The experiment design dialog opens the saved selection
in a separate `ExperimentModel`. On explicit apply, `Controller` checks the
runner and queue. `Model` checks the gripper and calibration manager before
rebuilding the plate on the existing application object. `Controller.print_array`
then checks the loaded plate and plan before the first machine command.
The machine interface, on-disk formats and firmware are unchanged.

**Windows verification.** All 1,122 distinct checks passed with no skips.
The 589 application checks include 19 focused copy and handoff cases. The
476 supporting checks cover analysis, assignment and simulation tooling.
The 57 simulated workflows include aborted and unprinted copies, reload,
legacy read-only inspection, two-stock import, editor rejection and print
preflight. LAB-110 records the local revision and external reports. These
results cover Windows software only. Hardware and combined release
qualification remain separate.

**Rollback.** Revert the M7A commit before deployment. Keep each complete
experiment folder and all recovery records. Never copy progress between
folders or use a fresh draft to finish a partially printed plate.

### 7B — Offer a traceable recovery workflow for interrupted experiments

[LAB-111](https://linear.app/labcraft-workspace/issue/LAB-111/7b-offer-a-traceable-recovery-workflow-for-interrupted-experiments) · Requires 6B, 7A

Offer separate actions for a fresh design and recovery of an interrupted run. Show confirmed, outstanding, uncertain and suspect deliveries. Preserve an aborted original as immutable history. Any supported continuation must link its source revision, calibration boundaries and operator decisions.

Demonstrate fault handling, explicit reconciliation, rejection of mismatched heads or stock, restart during recovery and export. Prevent accidental reprinting of completed wells and explain why unresolved work cannot proceed.

**Operator workflow.** Open the original in Experiment Design and select
**Recovery and History…**. Inspecting or exporting reads the saved plate
without activating it. Active runs use the existing Load Experiment or
Review interrupted dispense controls. Approval retains the source plan ID,
immutable revision, command and head binding, timestamp and accepted count
in the existing checkpoint. Cancel leaves the original evidence untouched.
The operator still has to initiate printing separately. An aborted or
completed original stays read-only. There is no continuation by cloning,
manual count entry or conversion of an old mixed folder.

**Evidence.** The table separates progress on disk, credited pairs, counts
that still require approval and known outstanding work per well and stock.
An unresolved command has no recommended reprint count. A suspect flag
preserves the count and warns the operator. The report includes individual
calibration changes, reasons, partial allocations and historical volume
estimates. The explicit `labcraft.recovery-report.v1` JSON export includes
plan and progress hashes, the original command evidence, accepted decisions
and current head and calibration references. Publication uses a verified
temporary file and an exclusive hard link outside experiment folders.
The report is for inspection only. No execution schema changed.

**Application path and safeguards.** The editor asks `ExperimentModel` to
reinspect the saved bundle and `ExecutionRecovery` to build the report.
`Controller` checks machine readiness and the model checks rack ownership
before and after the existing confirmation. A missing recovery capability,
failed home, uncertain queue, changed connection or mismatched head blocks
approval. When a restart has no live rack for this plan, the saved assignment
is restored during load. Physical identity still requires operator verification.
Normal printing retains the existing preflight and command path through
`Machine_FreeRTOS`, `CMD_DISPENSE` and the paired timer result.

Local failures reproduced and corrected include accepting a changed head
during confirmation, treating an uncertain checkpoint with no commands as
ready, saving an excessive intent before rejecting it and repairing one
completed intent despite an unrelated progress change. Disk repair now
reconstructs the pre-command counts and checks the entire saved fingerprint.
A crash after a partial progress write still requires an explicit decision
and never adds the same pairs twice.

**Windows verification.** All 1,239 distinct selected cases passed with no
failures or skips. The 233 execution and recovery cases include 22 new
M7B checks. Another 940 cover the app, queue, regulator, editor and
persistence paths. The 66 simulation checks include saved experiment
reload, editor safeguards and a simulated print array. After final display
and readiness changes, 284 overlapping cases passed again. LAB-111 records
the exact revision and the archived results. No hardware was used.

**Rollback.** Revert the M7B application commit before deployment. Keep
complete experiment folders, checkpoints, revisions and all evidence intact.
A code rollback does not undo counts that an operator has already accepted.
Defer physical operator validation to milestone 9.

#### HIL-5B follow-up — Conflicting dispense receipts

Reproduced on `fc8c9b5c` with the synthetic array from `1647ddcd`. The first
10-pair success arrived before retirement. Six cancelled pairs for the same
session and sequence stopped dispatch, but after restart a reviewer could
accept 10 and see zero outstanding. The first write had consumed the only
callback that could persist the contradiction.

Keep early success provisional until matching retirement. A contradiction
locks the command before storage, retains both observations on the bound
intent, and excludes credit, repair, discard, approval and further array
dispensing. A complete interrupted conflict write is usable only against
its original checkpoint. A malformed stage blocks recovery. Retain the
entire experiment and require a reader supporting
`execution_dispense_observations_v4` for updates and rollback. Older
single-receipt files cannot establish whether an earlier app saw a conflict.

Local regression covers restart and export, the approval API, both receipt
orders, CLEAR and regulator handling, replayed duplicates, write failures,
and valid partial recovery with and without recalibration. The original
18 HIL-5B tests ran offline with the expected-failure marker removed from
the temporary test copy. No protocol or firmware changes. The production
timing cost of persisting an early observation and its subsequent
confirmation remains for attended qualification.

The 96-well simulation also exposed nine unnecessary full progress builds
during calibration checks. The parity failure reproduced on unchanged M8.
Calibration now compares the live assignments, stock counts and completion
flags directly with the validated checkpoint. Both the normal and stalled
96-well runs passed the original criteria, including 96 cached updates and
zero full rebuilds. This change can be reverted independently of receipt
handling.

Across the local recovery, compatibility, calibration and simulation runs,
1,186 distinct tests passed, including all 18 reference cases. Six optimizer
tests skipped because their external data was unavailable.

### 8 — Separate current and historical fault evidence in support bundles

[LAB-112](https://linear.app/labcraft-workspace/issue/LAB-112/8-separate-current-and-historical-fault-evidence-in-support-bundles) · Requires 1A

Keep current and retained MCU logs separate by connection generation. Timestamp reset reports and distinguish startup history, requested resets, communication loss and confirmed reboot. Include receive counters, UI heartbeat, fault phase, queue and command state, pulse progress, calibration references, software version and verified firmware identity when available.

Reconstruct a prior home failure followed by two connection losses. Prove old evidence cannot masquerade as a new fault. Label gaps and truncation, bound storage, redact sensitive details and ensure capture failure cannot delay containment.

**M8 local implementation complete.** The two earlier communication-loss
snapshots could select the same cached teardown log and reset record. The
host now starts an interval for each serial reader, timestamps log entries
and reports, and captures the current queue, pressure and command state
before teardown. Startup reports, reset requests and retained faults have
their own provenance. Only a rising MCU boot count establishes a later boot
between observations. A reconnect alone gives no such evidence.

The machine and controller hand bounded snapshots and reset history to a
background writer. The existing export actions create a redacted ZIP with
the incident ID, matching reader interval and app session. A missing or
mismatched capture leaves an explicit gap. The export carries the app
version, verified launch identity when available, UI and reader timing,
calibration references and reported valve starts and completions. Missing
receipts remain unknown. See the [support bundle guide](application.md#reading-a-reset-or-connection-loss-bundle)
for interpretation, privacy limits, storage caps and pending writes.

**Windows verification.** All 452 distinct selected cases passed with no
failures or skips. The 226 capture, controller, recovery and UI cases include
10 new incident tests. Another 99 cover serial reception and retries, 124
cover application construction, authorization, interruption and dispense
recovery, and three exercise the simulated disconnect workflow. The startup
report and home failure remained historical through two later losses, each
with its own primary snapshot. Tests also covered stale callbacks, partial
receipts, damaged files, a blocked disk and a full writer queue. LAB-112
records the exact revision and archived reports. Physical comparison with
the candidate remains pending. No printer or firmware changes were needed.

**Rollback.** Revert the M8 application commit before deployment and retain
all existing evidence. The earlier exporter lacks the new attribution and
redaction safeguards. Review older bundles before sharing.

### HIL-6 offline interruption review

The independent review through `codex/python-hil-framework` at `04a8878c`
reproduced 12 application failures on `e9e26778`. The tests used disposable
experiments and simulated ports. The original early 10-then-6 case already
passed. M9 remains open.

| Finding | Local correction | Verification |
| --- | --- | --- |
| B1, B2 | `d5be8d67` keeps a pending observation until retirement and reader delivery. A contradictory receipt disputes the last credited command even when another intent exists. | Both orders, duplicate and older-session controls, restart, create/write/replace failures, exports and valid one-time partial approval. |
| B3, B4 | `99fb0f59` checks direct Resume at the sender. Unconfirmed Clear holds new work through timeout. `2663f9a5` protects buffered results across Clear and rejects an idle count behind accepted work. | Protective Pause, synchronized Resume, callback failure, late ACK, stale status, confirmed retry and reconnect. |
| C1, C4 | `2e13e5f9` creates a first checkpoint while still PREPARED. An ACTIVE plate missing that file stays blocked even if every saved count is zero. An orphan conflict stage protects a draft. | Six interrupted pairs never authorize ten new pairs. First activation, calibration, interrupted lock repair, copies and review remain available with valid evidence. |
| C2, C3 | `2e13e5f9` validates rollback against the predecessor before reusing cached state. The UI rechecks recording identities before using a prior or publishing an index. | Truncated, replaced and missing revisions, clean retry, edits after worker completion, cancellation and unchanged history. |
| B5 | `869a395f` refuses a busy HELLO, cancels the old work on the task and waits for a fresh handshake after settlement. Faults still require operator recovery. | Queued work during pause, a single WAIT, the dequeue gap, delayed ACK, repeated handshakes, failed settlement and retained faults. |
| A1, A2 | `869a395f` resumes the original pressure budget with a new sample boundary. A successful home arms repeat-limit protection. A cancelled home can retry. | Both ports, repeated pauses five active milliseconds short of the deadline, both limit origins, interruption before and during venting, pause after closure and genuine second limits. |

**Evidence.** 783 distinct focused Python tests passed without skips.
All 53 cases across the four independent suites ran with expected failures
unmasked. Nine simulations included normal and stalled 96-well runs.
With 96 recordings and a 3.12 s simulated slow lookup, all 288 serial
frames reached the handler. The largest heartbeat gap in the 96-recording
index rebuild was 10.26 ms on this workstation.

Before changing target sources, the host task harness reproduced 17
failures. The final Debug gate passed 603 tests. It compiled selected
production task sections against deterministic host services, without an
on-device test sequence. Production used 330,352 of 393,216 flash bytes
(+896) and 101,320 of 131,072 linked RAM bytes including reservations.
The embedded build date remained Dec 19 2026 and the time changed from
14:56:42 to 18:25:52. The tracked binary matches the Debug build output.
SHA-256 `bc5b9b2aff13a7f9cabba27c3bfdb93fb844ab7dc0dbc02e4125d89d00816627`.

**Open verification.** Check actual task scheduling, UART retry and ACK
order during busy reconnect, actuator cancellation, valve closure, fresh
pressure recovery, repeated-limit protection, stack and watchdog margins,
and the latency of checkpoint writes and history metadata checks on the Pi.
The earlier peak-gap timing investigation remains independent. No offline
test establishes physical delivery. A storage failure can prevent new
evidence from being written. Hold the plate and preserve the full folder
if a write fails. Do not infer a count or replay a well. Late receipt
comparison is bounded to the pending and last verified dispense in the
current MCU session.

**Rollback.** Revert the local changes in reverse order as needed before
deployment. Revert the firmware commit with its matching binary and host
fixture. Preserve existing checkpoint files and conflict stages. The
previous version can incorrectly approve disputed evidence.

### HIL-6C.1 offline recovery follow-up

M9 recovery and interruption acceptance remains open. On `ff5e059b`,
the five suites copied from HIL `108d0c7c` reproduced all three failures
with expected failures unmasked. Both positive ACK paths reused sequence 1.
After a failed conflict create, explicit review credited six and left four.

**Clear and sequence numbers (`ca87dd39`).** The controller can clear its
model only on status confirmation. The app retains the highest proven
acceptance across queue removal and Clear retries. An accepted or duplicate
ACK counts even if its timer is gone. GAP proves acceptance only through
the command before the requested resend. A send alone is an upper bound.
Before dropping unacknowledged sends, a reader-stamped idle report must
have no outstanding deliveries or partial input. Stale callbacks cannot
settle a replacement command. An expired status wait leaves work blocked
until a confirmed Clear or a fresh synchronized session. Acknowledged 1
requires retirement through 1 and the next command is 2.

**Late disputes (`7032ba41`).** The [checkpoint policy](execution_plan_v1.md)
establishes a hold before a second reader turn can dispute a retired partial.
An interrupted write cannot resurrect approval of six. A clean close of
the observation window can enable explicit review of an undisputed six,
with four remaining only after approval. A crash before closure can leave
a genuine partial unreviewable. This conservatism is deliberate. There is
no migration, new checkpoint format or protocol change. Older single-result
files cannot establish that a dispute never occurred. Preserve the entire
folder and hold the plate after evidence-write failure.

**Ordering bound.** In [Orchestrator.cpp](../firmware/Core/Src/Orchestrator.cpp),
acceptance advances the expected sequence within the session.
`snapshotDispense` can report only the last accepted sequence in that
session. In [Comm.cpp](../firmware/Core/Src/Comm.cpp), one status task
samples receipt and counters together inside each chunk's critical section,
then serializes and transmits that frame synchronously before taking its
next snapshot. ACKs have a separate path. A pre-acceptance snapshot can
therefore arrive after a newer ACK. The
[reader](../FreeRTOS-interface/Machine_FreeRTOS.py) stamps frames in stream
order, and verification waits for all previously stamped callbacks to finish.
With one session, one ordered stream and no replay, an older receipt cannot
overtake the status verifying a later dispense. Dropping a frame cannot
reverse that order.

The [four-well simulation](../tests/test_dispense_receipt_window.py)
deliberately violates that ordering. A dispute about the last verified
dispense quarantines the ten saved pairs. After two or three verified
dispenses, an injected contradiction about the first is outside the
comparison window. It leaves the historical ten credited. The pending
next command still blocks restart and the replay causes no additional send.
A later storage failure also cannot retroactively erase a previously
committed success. The partial hold protects the open interrupted command.
It does not provide a history of every successful dispense.

**Local evidence.** [Clear tests](../tests/test_clear_acceptance.py) and
[interrupted review tests](../tests/test_retired_dispense_review.py) use
mock serial traffic and disposable plates. On `7032ba41`, 607 focused app
tests passed including the receipt window probes. Nine composed simulations
passed, including the 96-well run and injected stall. Only Qt deprecation
warnings appeared. All 68 independent cases passed unmasked, then passed
again after removing the strict markers from a second disposable copy.
The unchanged reliability firmware host suite passed 603 tests with none
ignored. No firmware, build or HIL tool changed, so the target was not
rebuilt. The binary retains the HIL-6 digest above.

**Open checks.** Verify the single ordered stream and callback behavior
under delayed ACKs, Clear, reconnect, cancellation and reader load with
correlated MCU and host records. Confirm the real review boundary, disk
latency and the preceding HIL-6 bench checks. If older replay is observed,
retain a bounded window of verified intents and results covering the
measured overlap, compare exact repeats, and durably quarantine mismatches
before further dispatch. Hold on evidence older than the supported window
until reconciled. Review storage compatibility before widening retention.
Pressure timing instrumentation and independent integration remain separate.

**Rollback.** Revert this review, then the partial hold and Clear commits
in reverse order for offline comparison only. Preserve all checkpoint,
progress and conflict evidence. Earlier code can reuse an acknowledged
sequence or approve an unrecorded dispute.

### 9 — Qualify the combined release on production-equivalent TMC2208 hardware

[LAB-113](https://linear.app/labcraft-workspace/issue/LAB-113/9-qualify-the-combined-release-on-production-equivalent-tmc2208) · Requires 1B, 2C, 4, 5, 6B, 7B, 8

**M9A strategy approved.** See the [qualification plan](m9_qualification_plan.md)
and [filterable case matrix](m9_qualification_matrix.csv). They map the
requirements below to existing evidence, proposed tests, fixtures, limits
and open measurements. Independent HIL-6E verification passed all 75
offline recovery cases on the app from `38d94231`. The HIL task owns
HIL-6E.3. The bench results, final pairing and M9 acceptance remain open.

**M9B.4 review checkpoint.** The [HIL-6F replay](m9b4_review.md) reproduced
18 failures on `dee47a29`. All 160 cases passed locally on `f8f66ddd`.
A truncated dispense field keeps the plate unresolved across reconnect.
Retain the approved verification policy. Keep B08 open and stop before
integration or further M9C work pending independent verification.

**M9B.3 historical checkpoint.** The [offline recovery and operator review](m9b3_review.md)
records the approved hold policy, unusable receipt cases, Qt disconnect
and reconnect, and the limited C03 evidence from HIL-6E.3c. Keep B08 open
for independent verification. Retain the earlier SAFE timing findings,
C04, independent electrical checks, final candidate and M9 acceptance.
Stop here before integration or M9D.

**M9B.2 historical checkpoint.** The [offline follow-up](m9b2_review.md)
keeps a paired interruption on durable hold until the live app verifies
a controller transition. Review the recovery trade-off and three changed
independent test expectations. Credit HIL-6E.3a and the active .3b train
only for their observed scope. Keep the initial SAFE timing flags, C03–C05,
integration and qualification open. No M9D work is authorized by this entry.

**M9B.1 offline checkpoint.** The [review and proposed defaults](m9b_offline_review.md)
record the original five failures and the corrections in `82b07e03`.
All 75 independent recovery cases passed unmasked on that tree. Review the
remaining storage and timing limits before integration. M9C and hardware
acceptance stay open. See the [B14 coordination draft](m9b_hil_handoff.md)
for adapter boundaries, negative tests and the separate HIL-6E.3 timing
review. Independent electrical measurements remain deferred.

Execute the matrix below against the exact candidate. Record the authorized equipment, build identity, fixture, baseline, acceptance limits, trial counts, timing and exceptions. Compare physical observations with committed progress and exported history. Obtain owner disposition for deviations and repeat affected checks after changes.

Include automatic regulator returns during extended dispensing, representative loaded-head arrays, pause, clear, deliberate resume and calibration history lookup under traffic deferred from 4.5C. Require recovery, pulse accounting, communication and timing evidence on the combined release.

Include the deferred print return from 1B.3B and the independent extent paths from 1B.3C. Verify the vent transition and return diagnostics offline before the attended checks. Compare with the original measurements and keep qualification images separate from the release binary.

### 10 — Validate the combined v1.3.5 application and firmware release and rollback

[LAB-114](https://linear.app/labcraft-workspace/issue/LAB-114/10-validate-the-combined-v135-application-and-firmware-release-and) · Requires 9

Follow the [release runbook](release_process.md). Bind application, packaged binary, compatibility requirements and qualification evidence. Validate supported upgrade and failed-update paths, operator guidance, preservation of machine data, interrupted runs and rollback. Run the full application suite, combined firmware gate and required metadata checks. Requalify affected behavior if the candidate changes.

Record readiness and the publication decision separately. Merging, protected pushes, tags and deployment require explicit release authority. Preserve existing release tags.

## Qualification matrix

Use synthetic faults first. Physical runs cover authorized operating conditions. Never induce a jam, leak or damaging travel on a printer. A simulated result and a measured bench result require separate evidence.

| Scenario | Required result | Evidence |
| --- | --- | --- |
| Pressure recovery delays either half of a pair | No catch-up pulses. A start requires fresh pressure and idle timers. A failed or cancelled timer cannot advance the command as successful. | 1B.2A regression and 1B.2B timing measurements |
| Healthy sustained array with repeated automatic homes | Both channels recover within reviewed bounds. No false stall, cumulative drift in recorded counts or unacceptable pulse timing change. | 1B.2B, 1B.3 and 9 attended traces |
| Full print return after a software trigger and each regulator's extent-triggered return | Witness the trigger, pause, vent, reversal, home-switch release, fresh pressure recovery and three resumed pulses for each path. | 9 attended trials covering deferred 1B.3B and 1B.3C |
| Editable copy and untouched reagent calibration | Apply single-stock, two-stock and fill measurements once. Reload the saved records. Reject stale context and preserve the selection on failure. | 2A model and imaging workflow regressions |
| Switch stays asserted or motion never starts | A bounded fault identifies regulator and phase. No false success, advancing lookahead or endless soft stop. | 3A and 3B injected failure, normal bench reversal |
| Fresh but flat, stale, wrong-way or slow pressure | Distinct reason, bounded containment, stable readiness before operator resume. | 4 synthetic traces and representative bench response |
| Stack-intensive errors, vacuum and concurrent control | Fault paths fit their tasks. Normal readings recover after vacuum. Interruptions preserve containment. Establish task margins, timing and throughput before adding more work. | 4.5A offline review, 4.5B measurements, 4.5C trials and 4.5D acceptance |
| Six of ten paired pulses complete, no seventh starts | Persist six once. With the same calibration, offer four only after verified recovery. | 5 and 6B command and reload tests |
| Six print pulses, five refuel pulses | Preserve six electrical completions and mark refuel incomplete. Resolve the interrupted phase before continuing. | 5 timer and cancellation tests |
| Seventh pulse in flight, lost result or uncertain pre-reset state | Show the known prefix and uncertainty. Neither grant full credit nor presume four remain. | 5 and 6B restart and transport fault tests |
| Two-well lookahead across a cancellation | Check the last credited well and both pending intents. Persist only proven counts. | 5 through 7B synthetic plate replay |
| Refilled head, changed calibration or suspect delivery | Record the boundary and warnings. Keep prior estimates and suspect wells visible after reload and export. | 2B, 6B and 7B persistence tests |
| Long history lookup, startup report, reconnect and two link losses | Keep the UI responsive, distinguish raw silence from invalid data and preserve current and historical evidence separately. | 2C, 6A and 8 with representative Pi load in 9 |
| Aborted source and editable draft | Copy and continuation remain distinct. No progress crosses experiment identities. | 7A and 7B simulated workflows plus 9 operator review |
| Upgrade, incompatible pairing or interrupted rollback | Preserve device data and execution history. Refuse incompatible operation and preserve recovery evidence. | 10 isolated update and rollback fixtures |

## Verification and rollback boundaries

- **Windows.** Use isolated temporary data and focused failure-path checks per change. For firmware milestones follow the [firmware instructions](../firmware/AGENTS.md) and run `powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug`. Include the tracked binary rebuilt from the same source and configuration in each firmware milestone commit.
- **Compatibility.** Document the reader and writer behavior for new execution records, including older applications. Block unsafe downgrade or resume. Scope for device protocol, payload, opcode or parser changes must be explicitly granted before implementation. Preserve an uncertain outcome when the peer cannot supply proof.
- **Pi.** Follow the [development workflow](pi_development_workflow_plan.md) and [wrapper instructions](../README.md). Commit and push the exact authorized development revision before Pi sync. Use Status, Sync and Validate, isolated development data and external evidence. Default to no hardware. A SAFE roundtrip requires its own authority. Physical work needs fresh attended approval, preflight and a verified recovery path.
- **Bench recovery.** After development activation or hardware testing, restore the exact released firmware, verify SAFE and final read-only status, and confirm no related processes remain. If restoration fails, preserve evidence, stop and keep both applications closed.
- **Rollback.** Keep changes separable by commit. Revert the affected change on a reviewed branch and revalidate the paired application and firmware. Verify restored data using supported backup and recovery procedures. Never rewrite historical progress to make a prior reader accept it. Preserve the original experiment and check that a failed recovery cannot duplicate work.
