# HIL-1 | Which printer tests can move to Python?

**Decision for review.** Build the next test runner around the existing Python application session and replay tools. Start by replaying the two working app pressure cases. Then cover a tracked array through the real controller. This gives M9 a test of the M5 completion contract before any new diagnostic is added to the MCU. Retain the firmware tests as references until their individual replacements prove equivalent.

**Scope.** Offline audit of the dual-port F446 at `4da2069c` (M6A), one commit after `55d94673` (M5). The firmware tree is identical at these revisions. The audit excludes M6B work in progress. It does not establish the image installed on any machine or authorize a hardware run.

## Inventory

[Download the row-by-row inventory](hil_1_inventory.csv). It covers all 100 entries in the [firmware registry](../firmware/Core/Src/Diagnostics.cpp#L115). A row can be a result, a configuration, or a suite. The unit of migration is an operation and its required evidence. Several rows may come from a single operation.

| Recommendation | Shared descriptors | Developer only | Total | What would change |
| --- | ---: | ---: | ---: | --- |
| Python | 2 | 0 | 2 | Test the ordinary 2002 position check and the 2475 aggregate using existing observations. Both need comparison with original results. |
| Split | 29 | 27 | 56 | Move case selection, repetitions or judgments to Python. Preserve local measurements, protection and any tightly timed sequence. Some observations still need an export path. |
| Reuse | 5 | 0 | 5 | Keep the existing calibration trace API. Use it from Python where it already fits. |
| Keep | 25 | 12 | 37 | Leave local checks, fault injection, timing probes, service observations and recovery contracts in place. |
| **Total** | **61** | **39** | **100** | **No firmware deletion is proposed in HIL-1.** |

These are recommendations for each descriptor. Several share code. For example, 2002 is a Python candidate only for the ordinary FULL position test. Its plain SAFE gate and Developer fault-injection variant must survive. Python can initially check a firmware result independently without replacing that result on the wire.

### Reading the inventory

- `registry_line` and `evidence_line` refer to [Diagnostics.cpp](../firmware/Core/Src/Diagnostics.cpp) at the audited revision. The second points to a representative execution, loop or result site. `registry_mode` is the literal descriptor, while `plain_safe` comes from the [recovery validator](../tools/firmware_safe_hil.py#L20).
- `build` describes registry compilation. Shared means present under the Production and Developer registry conditions. The [selector policy](../firmware/Core/Inc/DiagnosticProfile.h) further restricts individual builds. A descriptor name in an image does not prove that a particular request is accepted.
- `primary_selector` describes the main request context. Keep the build, profile, pressure flag, selector, run, row name and result ID together. `active_expected_ids_in` is the exact list of active [manifest](../tools/qualification/manifests) inventories containing that number, separated by vertical bars. It does not imply every listed manifest runs that test body. For example, the app transport manifest expects a SAFE witness.
- Of 54 manifests, 25 are active under the [loader default](../tools/qualification/manifest.py#L123) and 29 are archived. Active expected IDs cover 91 distinct descriptors. The other nine are the five [app calibration selections](../FreeRTOS-interface/RegulatorCalibrationRunner.py#L63) and four [CLI sweeps](../tools/run_selftest.py#L2297). Archived manifests remain useful for replay. Removing Python files or JSON saves zero MCU flash.

## What a generic runner could miss

The Pi [forms a request](../tools/run_selftest.py#L1457) and the MCU [decodes it](../firmware/Core/Src/Orchestrator.cpp#L2653) into a [specific execution path](../firmware/Core/Src/Diagnostics.cpp#L296). Preserve the following distinctions when comparing results.

| Request or result | Required interpretation |
| --- | --- |
| Selector 0 | Plain SAFE has 19 checked results and 11 non-actuation gates. Exactly 30 are required for recovery. Ordinary factory FULL v3 [expects 28](../tools/qualification/manifests/factory_acceptance_v3.json). The two terminal SAFE checks are 1043 and 1044. Developer 1038 and 1039 vary scheduling over SAFE. |
| 1054, 2090, 2210 | [Standalone service checks](../firmware/Core/Src/Diagnostics.cpp#L515) are passive. 2090 and 2210 also appear as FULL descriptors. The service wrapper additionally checks refusal of Developer 1049. In Developer, 1049 runs sensor injection cases and can stop before 1054. |
| 2002, 2019 | Explicit Developer 2002 includes controlled completion rejection. A normal move cannot reproduce it. Service 2019 has a passive probe and requires build and boot evidence, four motion results and clearance for Z. Developer 2019 includes the 2014 plate raster. Compare [service](../tools/qualification/manifests/motion_envelope_service_v1.json) and [Developer](../tools/qualification/manifests/motion_envelope_v1.json) inventories separately. |
| 2097, 2109 | Integrated 2097 shares the XY and Z pause/resume checks with 2109. The shared helper and limit protection remain necessary if one entry point moves. A switch already asserted during home (2016) differs from an actual limit crossing (2105). |
| 2104, 2110 | 2104 is a paired calibration preset. The custom 2110 path [validates one selected channel](../firmware/Core/Src/Diagnostics.cpp#L11897). Substituting 2110 for every paired workload would lose coverage. |
| 2149 | A [separate attended path](../firmware/Core/Src/Diagnostics.cpp#L9792) uses a passive session probe, then on a successful powered run build and boot, 2148 homing, a 2104 summary and queued pulse witnesses. The [reader](../tools/pressure_cadence_report.py#L72) expects 2150–2169 normally or 2150–2152 for the staged post-home observations. Reduced-home builds attach more fields to existing rows. Staged builds restrict the admitted FULL operations. Keep firmware-enforced expiry, pressure, travel, teardown and idle-before-export checks. |
| 2301–2304 | The [sweep generator](../firmware/Core/Src/Diagnostics.cpp#L11494) can produce combinations 2310–2311, 2410–2457, 2510–2521 and 2610–2627 respectively, with summaries 2391, 2491, 2591 and 2691. Aborts and budgets can shorten the series. IDs 2510–2513 also belong to gripper stress under 2599. Never join on ID alone. |
| Progress and traces | ID 0 progress, repeated trace chunks, terminal counts, gate failures and unsupported-selector replies are evidence about a run. They do not add registry entries. Failures and missing evidence must remain distinct from a successful empty result. |

The [earlier production inventory](../firmware/docs/audit/production_diagnostic_inventory.md) explains the historical test purposes. Its proposed profile split predates the current service selectors and Pressure variants. Use the current gates and the [six build configurations](../firmware/scripts/build_firmware_headless.ps1#L6) for availability.

## Where to start in Python

| Use case | Reuse | Gap to close before claiming the same coverage |
| --- | --- | --- |
| Run an existing test | [Manifest runner](../tools/qualification/runner.py#L389), [campaigns](../tools/qualification/campaign.py), [analysis](../tools/qualification/analyzers.py) and [reporting](../tools/qualification/report.py) | Retain the difference between candidate warnings and blocking checks. Archived records are for replay. The generic runner refuses live app transport, Production service and service motion launches outside their attended wrapper. |
| Exercise app commands | [Session and permit](../tools/qualification/app_mcu_session.py#L53), [observed machine](../tools/qualification/app_mcu_suite.py#L38), [pressure steps](../tools/qualification/app_pressure_report.py) and [controller calls](../tools/qualification/app_pressure.py#L82) | The current session admits specific suites, images and actions. Keep the single UART owner, exact write checks, fixture, identity, shutdown and restoration requirements. An editable scenario does not grant permission to send arbitrary commands. |
| Compare transport and recovery | [M6A reader](../FreeRTOS-interface/Machine_FreeRTOS.py#L4035), [app transport checks](../tools/qualification/app_mcu_report.py), [regulator recovery](../tools/qualification/regulator_recovery.py) | Capture reader generation, receive sequence, validated frames, rejects, callback backlog and UI delivery separately. A new connection alone proves neither a reboot nor execution progress. Keep future M6B reconciliation in the app. |
| Check pressure and motion | [Pressure recorder](../firmware/Core/Inc/PressureTraceRecorder.h), [motion qualification](../firmware/Core/Src/Diagnostics.cpp#L6005), [cadence checks](../tools/pressure_cadence_report.py) | Ask for reusable snapshots only when required. Motion needs switch position, homing outcome and actual timing. Pressure needs accepted samples, age, position and event boundaries. Preserve the 5 s legacy hold and 15 s fresh-home hold as distinct protocols. |
| Check valve or gripper behavior | [Valve analysis](../tools/qualification/valve_trace_artifacts.py), [gripper analysis](../tools/qualification/gripper_trace_artifacts.py), [production refresh check](../tools/qualification/gripper_refresh_production.py#L443) | Preserve fixture and synchronized event windows, actual counts, refresh state and channel attribution. The production refresh check already uses the command interface but builds its own frames. Use the app path for claims about the controller and UI. |
| Compare workload cost | [Pressure probe](../firmware/Core/Src/PressureProbe.cpp), [log verifier](../tools/pressure_performance_log.py#L152) and [M4.5D baseline](tmc2208_production_reliability_plan.md#L440) | Only the standard Pressure image includes these performance probes. The verifier explicitly recognizes the two app workloads. Reuse its integrity checks and define a separate expected inventory for new workloads. |

### First coverage gap for M9

The [existing sustained case](../tools/qualification/app_pressure_report.py#L49) sends a normal 200-pair dispense with P3 zero. It verifies progress under ordinary status traffic. It cannot certify [tracked array completion](../firmware/docs/repo_map.md#L534). The [M5 path](../FreeRTOS-interface/Controller.py#L11594) binds the command to a saved intent, uses the negotiated session in P3, then [observes the result](../FreeRTOS-interface/Machine_FreeRTOS.py#L7188) before crediting the well. The existing pressure observer does not collect that receipt.

Preserve three separate comparisons for M9.

1. Keep the short attended 2149 run with the 2104 result as a reference for individual starts, completion, freshness and spacing. Its normal status traffic is paused.
2. Keep startup and the sustained app command for status and throughput under load. A host deadline cannot enforce local cancellation after loss of communication. Preserve the distinction from the [attended firmware lease](pi_development_workflow_plan.md#attended-app-pressure-checks).
3. Exercise the real tracked array and resume paths with synthetic records first. Correlate run, reader generation, MCU session, command, well, stock and calibration. Compare requested count, starts and verified completions per valve, phase, terminal reason and the saved checkpoint. Reject missing, delayed, contradictory, duplicate-credit and wrong-session outcomes. Preserve uncertainty across reconnects. Use the [M5 verification boundary](tmc2208_production_reliability_plan.md#L673) for attended follow-up. Electrical completion alone cannot establish delivered volume.

### Diagnostic transport

Use command status for authoritative outcomes. The M5 maximum payload is already [201 of 208 bytes](tmc2208_production_reliability_plan.md#L665). The Pressure build's separate numbered log is useful for summary statistics after shutdown. Reject incomplete sessions, unexpected generations, missing sequence numbers and invalid flags. Keep unobserved values distinct from measured zeros. The [logger](../firmware/Core/Src/Logger.cpp#L43) writes into a [512-byte ring](../firmware/Core/Inc/Logger.h) without checking unread capacity on each enqueue. A burst could overwrite evidence.

Keep precise timestamps at the MCU. The current pressure trace holds up to 512 samples and 192 events for one selected channel. A 200-pair command has 400 starts across two channels. Aggregate counters cannot reconstruct each event, and this buffer cannot hold a start record for every pulse of that paired train. Preserve explicit truncation or missing-data outcomes. Avoid per-pulse text logging. No protocol change is needed to begin offline replay.

## Flash estimate

The [M5 build record](tmc2208_production_reliability_plan.md#L650) gives these sizes for the 393,216-byte application partition. The last two used sizes are derived from the reported free space.

| Image | Used bytes | Free bytes |
| --- | ---: | ---: |
| Production | 329,456 | 63,760 |
| Pressure | 339,824 | 53,392 |
| Developer | 390,160 | 3,056 |

**Immediate saving from Python orchestration alone is zero bytes.** The first measurable target is a few KiB of recipe code. Four separately linked pressure helpers for [hold](../firmware/Core/Src/Diagnostics.cpp#L8289), [cycle](../firmware/Core/Src/Diagnostics.cpp#L8370), [hysteresis](../firmware/Core/Src/Diagnostics.cpp#L8488) and [ladder](../firmware/Core/Src/Diagnostics.cpp#L8600) occupy 520, 858, 760 and 488 bytes of Production function bodies, or **2,626 bytes** together. This is the scale of that candidate group before retaining acquisition and guard logic. Net savings could be smaller or even negative if new telemetry outweighs deleted code. Other code and constants may disappear only when the last caller goes away.

The Production map attributes 37,374 bytes across 174 non-overlapping flash `.text.*` input sections to `Diagnostics.o`. This includes shared code. The main `DiagnosticsRunner::runSelfTest` symbol alone is 19,280 bytes and contains inlined logic spanning many tests. The helper sizes above are part of the mapped total. Neither the symbol nor the object can be counted as recoverable space. Merged strings and alignment also make summing individual source rows unreliable.

For comparison, the [older controlled builds](../firmware/docs/audit/production_diagnostic_inventory.md#L197) saved 16,008 bytes by removing three coordinated-motion selectors, or 93,696 bytes by reducing the entire old catalog to SAFE and calibration. Both discarded coverage. Those figures describe different code and selection policies. In particular the Developer-only coordinated tests already contribute no such saving to current Production.

**How to measure a migration.** After equivalent evidence is demonstrated, compare the same revision, compiler, optimization, board and profile with and without one migrated recipe family. Include replacement telemetry. Compare the full linked image, RAM, stack margin, logger loss and timing against M4.5D. Keep both runs and the legacy route until the new one passes. Do this independently for Production, Pressure and Developer. The 60,704-byte Developer versus Production difference is not a migration estimate.

### Evidence and repeatability

- The tracked Production image SHA-256 is `458a4b8fdee7ef16a4553a6ca963ba878ea125487142c05f098edc7a1500739a`. Its 61 matching registry names correspond exactly to the shared set. All 39 Developer-only names were absent. This is a binary inventory check only.
- The existing M5 ELF's two flash load segments reproduced all 329,456 bytes, including initialized data. The sibling map SHA-256 is `0c5eb2291fe9cca6c67c259a39dbf3fb17c7939500edf7ab1174f043dcd23c11`. Sum the linked `.text.*` inputs at flash addresses for `./Core/Src/Diagnostics.o`, excluding discarded sections, debug data, RAM, strings and linker fill. Use `arm-none-eabi-nm -S --size-sort -l -C` for function sizes and source lines. Section sizes may include alignment. The cycle helper occupies 860 section bytes for 858 symbol bytes.
- Cross-check the CSV against `kDiagnosticTests`, resolve `kPressureTraceCustomTestId` as 2110, apply the Developer guards, and compare each ID with the active manifests' expected IDs and the strict SAFE sets. The offline baseline passed **321 tests** across the app transport and pressure suites, SAFE, pressure cadence and performance, service, qualification analyzers, manifests, runner, suites and both M6A reader modules. No new image was built or flashed.

## Handoff to HIL-2

1. Define a replayable case around the existing app events and independent analysis. Begin with startup and sustained dispensing. Require identical stage ordering, outcomes and failures on the same inputs. Include missing status, stale generations, reordered ACKs, truncated logs, timeout and revoked permit.
2. Replay the 2475 aggregate from one complete pair of channel results. Test ordinary 2002 endpoint checks using synthetic status after retirement, preserving the original bounds, matched motion path and reference. Neither comparison authorizes removal of a SAFE gate.
3. Add the separate tracked array evidence case when the M6B interface is available. Review gaps with M7 recovery and M8 support reporting. Limit the HIL branch to qualification code, tests and documentation until shared changes are coordinated.
4. Before M9, integrate reviewed reliability commits and compare the combined candidate with the original independent evidence. Keep exact firmware identity, fixed SAFE recovery, attended authorization and verified restoration under the existing supervisor. If parity fails, continue using the original test and record the gap.

HIL-1 adds documentation only. Reverting the audit leaves both execution paths and all hardware policies intact.
