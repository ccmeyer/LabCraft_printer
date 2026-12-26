# M9A · Qualifying the combined TMC2208 app and firmware

**Qualification is open.** Start with the [changed behaviors and failure
risks](#coverage-of-the-parent-matrix). Use the original
[49-case matrix](m9_qualification_matrix.csv) to locate evidence and
candidate measurements. Its campaign order and sample proposals are
historical. Select new trials for gaps in coverage of the actual changes.

## Choosing the next check

Join the [evidence review](m9_qualification_evidence.csv) to the original
matrix by ID. It preserves the [reviewed priorities](application_restructuring.md#water96-evidence-m41)
from `9934e9d9`, including provisional D03, and identifies the **next
action** for each case. Preserve original verdicts. M54 retires the
separate D04 run and carries its observations into F03–F04 and D05.
Use **Offline checks** to find existing tests. Paths separated
by ` | ` identify files to inspect for the relevant behavior. A path carries
no pass credit. C05 needs a separate measurement decision and H02 needs
owner disposition, so neither lists an executable check.

| Next action | Cases | Decision |
| --- | ---: | --- |
| Offline | 15 | Check the selected revision with host, simulated, saved-data or fake-link tests first. |
| Review | 12 | Compare the scope and original verdict of each record. Some reviews depend on future recordings. Collect only missing evidence. |
| Retired | 1 | D04 remains available for replay and refusal tests. |
| Bench | 19 | A physical observation is still needed. One compatible session can cover several cases. |
| Conditional | 1 | E05 depends on the observed origin and any change to the reduced path. |
| Deferred | 1 | C05 remains outside the approved measurement scope. |

The pre-recorder baseline for this review is `b721ba15`. Its Production
image (`ca226aaf`) matches the attended `10bdb59d` trial byte for byte.
The app and host tools have changed since then. Session
`c16de2c1-c9e9-4729-a241-40fc65e039bc` recorded 96 distinct wells,
960 credited drops and one Pause and Resume after 48 credits. Both SAFE
reports passed 30/30. The first paused status showed XY after H1. This
supports the tested workflow but leaves mid-dispense timing, uninterrupted
G01 and independent liquid measurements open. The [B08 verification](hil_6f2_integration.md)
resolved the historical M9B.4 verification hold on its tested revision.

### Before allocating bench time

The **19 Bench cases** identify potential physical observations. Before
admission, select the minimum campaign after checking which cases still apply.
Group compatible observations only within an admitted workload. Preserve
independent evidence, recovery boundaries and validated
[acceptance limits](#acceptance-gates-for-the-matrix).

**Do now, offline.** Bind B01–B14 to the selected pair and rehearse each
new or changed action through refusal and recovery before admission (B14).
Use [Water96 controls](application_restructuring.md#offline-water96-scenarios),
[interruption and restart](application_restructuring.md#offline-water96-interruption-and-restart)
and [tracked serial cases](../tools/qualification/hil/coverage.md#tracked-dispense-and-restart-tests)
to distinguish a pending command, a saved credit and an unresolved delivery.
Match [C01–C04 and D01–D03](hil_9s_tracked_resources.md#preceding-dry-evidence)
by image, fixture and workload. Retain the failed reports, timing exceptions
and limited functional decisions. Leave C05 deferred.

**M54 decision.** The Production [session recorder](firmware_checks.md#session-recorder)
adds no wire fields or command permissions. M55 adds [offline Water96
replay](pi_development_workflow_plan.md#water96-performance-observations)
for that recorder. Synthetic tests cover calibration and a full array,
incomplete shutdown, missing samples and mismatched evidence. Physical
timing and logger delivery remain unverified. M56 adds [connected snapshots](firmware_checks.md#connected-snapshots).
Reconcile candidate, workload, evidence and admission before any attended work. None of
these plans grants machine access. The [old pilot](hil_10p_water_pilot.md)
requires app `4853f71f`, firmware `3b7358cb` and a same-boot D03 history
interrupted by later sessions. Preserve its refusals, recovery and
[closed preview](hil_10o_water_stage.md). Those pins cannot admit M54.

**M56 offline evidence.** The local Production Debug build at `20d88956`
is stamped `Dec 25 2026 23:44:57` with SHA-256
`4a43a6b3e47b273169e29d291458c58e5f1da3cc1a95b0151ffa72a036a309b3`.
It uses 356,192 bytes of flash with 37,024 left and 105,120 bytes of
linked RAM including reservations. The integrated Debug checks passed
724 host tests and the target resource checks. The separate Pressure build
passed. M57 preserves these exact firmware bytes. The [checkpoint procedure](pi_development_workflow_plan.md#water96-performance-observations)
describes how to review partial snapshots and the final session separately.

**M57 Production campaign.** The launcher admits that image for the
four existing Water96 scopes and separate inhibited service and app–MCU
sessions. Keep `v1.3.1` (`7349a549`, `ff40b46f`) as the recovery release.
The historical `ca226aaf` image is ineligible for new Water96 sessions.
Keep the old controller and artifacts with their existing receipts for
recovery. No publication, deployment, flash or physical result follows
from a successful preview.

For the next attended block start with F01, then F02. Preview both
inhibited operations through the timed runner using the intended clean
Windows revision, a new UUID per preview and an absolute external
`$evidence` path. Check that each preview selects the matching suite,
the pinned image, the same-image SAFE witness and release SAFE.

```powershell
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe -B tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --production-service-candidate $candidate --output-root $evidence --dry-run
.\env\Scripts\python.exe -B tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --app-mcu-candidate $candidate --output-root $evidence --dry-run
```

Before each physical run verify the selected revision and fixture, obtain
the corresponding attended grant and retain the complete evidence.
Finish restoration, SAFE, bench exit and Status before another grant.
Any unresolved position, load or clearance stops dependent actions.
Preserve the hold and use [rack recovery](rack_transfer_recovery.md).
After the inhibited checks, use a [matched Water96 pair](pi_development_workflow_plan.md#water96-performance-observations)
for the healthy portions of F03–F04. Use the same app and firmware throughout.
Record partial measurements as gaps. These four sessions cannot establish
independent valve edges, all startup or watchdog causes, busy Clear,
history lookup load, response during a stop or loss of the debug reader.
Keep those open for their respective checks below.

**M54 offline evidence.** The Debug Production artifact at `60700d45` stamped
`Dec 25 2026 22:28:34` has SHA-256
`a41e6a4e9876063b85e4b3d757b1f346ea32b3a40b8024f18fae604965cfb62d`.
The M53 image matches the [earlier Production build](hil_9e_exit_evidence.md)
apart from its stamp. The combined gate measured the following sizes.

| Debug Production | Flash used (bytes) | Flash left (bytes) | Linked RAM including reservations (bytes) |
| --- | ---: | ---: | ---: |
| M53 | 337,968 | 55,248 | 102,392 |
| M54 | 352,216 | 41,000 | 104,256 |

The 16 command and 16 ACK slots each gained an eight-byte timestamp,
using 256 bytes more of the existing FreeRTOS heap. All 18 modeled task
stacks have positive margin after context, with 160 bytes left on MotorInit,
264 on Pressure and 384 on PRNT. Actual minima, interrupt latency, recorder
cost and logger delivery still need a measured run. The `updates` summary
times counter updates only. Check critical-section and end-to-end timing
separately. If the candidate fails verification, keep it out of deployment
and use the matched M53 source and artifact at `27676ada` for comparison.
Installed release restoration remains a separate guarded procedure.

The linked ELF, Debug binary and tracked image matched byte for byte.
The Pressure build also passed in isolation. The final host suite passed
719 tests, including repeated trains and reconnect, CLEAR and GOODBYE
during export. The 216 focused Python checks covered build profiles,
resource estimates, service and homing contracts, registry inventory and
historical report handling. The legacy trial guard refused the new image.

For example, check F03 offline from the Windows worktree.

```powershell
$case = Import-Csv docs/m9_qualification_evidence.csv | Where-Object ID -eq 'F03'
$files = $case.'Offline checks' -split ' \| '
.\tools\run_worktree_tests.ps1 -PytestArgs (@('-q') + $files)
```

1. **D05 · Identify missing measurements.** Map required tasks, transient
   workers and fault paths to the Production sessions below. Require one
   measured exercise per uncovered path where safe. Idle samples and
   ordinary Status cannot establish active stack margins.
2. **E01–E04 · Dry staged returns.** Recheck B04–B06, D01 and the
   staged failure decoder, including the earlier print stop at 451 starts.
   Bind each staged build and fixture. Establish independent switch,
   direction, step, travel and vent observations first. Use PressureLimitRefuel
   for original geometry then reviewed PG14 extent, PressureLimitPrint for
   original geometry then PG13. Each needs its own successful passive
   predecessor immediately before one powered train on the same boot,
   machine, revision and image. Verify actual origin, reversal, release,
   recovery and three resumed pulses. Require each extent before the
   software threshold with the peer quiet. These four passive and powered
   pairs require eight separately restored sessions under the existing rules.
   Review E05 for a missing origin
   or changed reduced path. Restore original geometry before Production.
3. **F01–F02 · Inhibited Production.** Exercise the existing service suite
   on the frozen image before powered Production work. Verify SAFE selectors
   1054, 2210 and 2090, rejection of 1049 and the same-image SAFE witness.
   Retain separate [startup and watchdog evidence](m9c6_watchdog_startup.md)
   for post-DFU, pin, cold power, software start and inhibited watchdog expiry.
   Under a separate grant exercise one normal
   [reconnect and Clear](../tools/qualification/app_mcu_suite.py), checking
   fresh session, lost motion trust and synchronized idle counters. These
   two suites retain their own command sets without connected snapshots. The busy
   bounded WAIT → Pause → Clear needs its own guarded action and admission.
4. **F03–F04 · Healthy Production run.** Rehearse a fresh Water96 plan
   with normal preflight, CP2102 capture, 200 µL in slot 1 and calibrated
   shallow 384-well geometry. Use ten pairs per well at requested 20 Hz.
   Observe Pause, regulator activity, Resume, return and park. Record
   actual phase, independent edges, saved credits, timing and task minima.
   For 96 complete ten-pair commands, expect 960 starts per valve,
   1,824 adjacent intervals and 864 intervals per valve within commands.
   Reconcile actual command boundaries, including any calibration activity,
   before comparing totals. Keep the [four-well example](hil_9s_tracked_resources.md)
   for replay. Verify busy overlap without adding status traffic.
   Time one idle and one busy lookup on 96 history records, plus repeat,
   cancel and refresh. Keep the 2.5 s silence rule. For **G07** reuse the
   load and timing method in a distinct camera exercise with one fresh and
   one invalidated lookup under the same app load.
5. **F05–F06 · Controlled interruption.** Require reviewed bounded actions,
   independent edge capture and B07–B12 recovery checks. Budget separate
   expendable attempts before first start and between valves, then two
   independent 10-pair interruptions, one same-app and one fresh-app.
   Seek six complete pairs with no seventh. Check hold, cancel, explicit
   credit once and four remaining at unchanged calibration. A missed cut
   ends that attempt. Keep uncertain wells blocked. Reserve the second
   partial for G06 only if its loaded fixture and scope were agreed up front.
6. **F07–F08 · Fault and recovery.** Leave open without a reviewed benign
   trigger, observable stop and separate restart scope. On a dry sacrificial
   fixture witness one affected trial per channel, one bounded stop and
   explicit recovery per fault. Verify one retained warm reset and reconnect,
   first-fault attribution, both regulator homes and no automatic restart.
   Full-machine Home remains required before motion. Review each interruption
   against its independent timeline and reopened incident exports (F09).
7. **G01–G03 · Loaded Production.** Agree head, inert fluid, limits,
   per-well reference and uncertainty before printing. The existing paused
   launcher needs a separately admitted continuous path. Use one uninterrupted
   representative plate (proposed 96 wells × 10 pairs). Compare deposition
   independently of credits. Seek at least two natural automatic homes per
   port within the approved cap, comparing adjacent wells. Leave missing
   events open. Separately match low, working and high pressure segments
   on each port against D02 where comparable. Retain drift and recovery.
8. **G04–G06 · Calibration and continuation.** Extend the existing Qt
   workflow with revision and export checks. Reconcile one physical selection
   each for single, two-stock and fill designs, preserving untouched later
   stock and checking an editable copy. Use a separate clean Stop After Well,
   confirmed Clear, head exchange, review, cancellation then confirmation
   and deliberate continuation. For G06, first verify the F06 remainder
   at the original calibration. Apply one new measurement before continuing
   that approved partial, or collect a separate verified partial if the
   fixtures differ. Reopen and reconcile both volume segments and
   remaining budget. Use G08 for isolated copy checks. Apply G09 history
   and export review across all G plates and F interruptions.

**At each boundary** the agent prepares the exact preview, checks the
candidate, limits and custody, drives the admitted controls and records
results and restoration (H01). For F03 retain the Water96 launcher's live
fixture, gripper readiness, secure pickup and physical return checks.
Ask the operator once per permitted scope for attendance, fixture, clearance
and authority. Obtain fresh physical observations, decisions and any
separately required grants when due. Preserve holds and original verdicts.
Verify released image, SAFE, final Status and returned access after each
session. Keep [owner disposition](#evidence-and-handoff) in H02 separate
from [release qualification](release_process.md#release-test-coverage).

## Scope and evidence credit

- [LAB-113](https://linear.app/labcraft-workspace/issue/LAB-113), including
  the 4.5C comment and baseline, M5, M6A and M6B handoffs, and the
  [reliability plan](tmc2208_production_reliability_plan.md#qualification-matrix)
  control scope. The earlier milestones are closed as engineering work.
  [LAB-120](https://linear.app/labcraft-workspace/issue/LAB-120) still
  requires independent physical extent returns on both regulators.
  [LAB-119](https://linear.app/labcraft-workspace/issue/LAB-119) still
  needs a complete print software return. Closing a baseline issue does
  not transfer hardware acceptance to this candidate.
- Reliability `38d94231` has Production SHA-256
  `bc5b9b2aff13a7f9cabba27c3bfdb93fb844ab7dc0dbc02e4125d89d00816627`.
  HIL `86d7c4c1fe99b06a265f39e81ac3c72971c304ec` includes that commit.
  Its app tree matches. Its Core diff adds pressure observations in
  PressurePeaks, PressurePerformance, PressureProbe and Printer. Its
  Production SHA-256 is
  `58d7509910136aa9020c9a3379b85061eaf868fc4cae4ca01d56ea2d9234af41`.
  The separate `codex/hil-6e-pressure-bench` Pressure v2 image is identified by
  `147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79`
  and stamp Dec 19 2026 20:17:16. Both .3a and .3b reference bench
  `f2e06f8d`. Startup .3c used the same Pressure image on `20cd872e`
  with shared SAFE synchronization. No release pairing is selected.
- HIL-6E reports 75 independent recovery passes, including the original
  10-then-6 dispute, late 6-then-10 storage failure and seven new boundary
  cases. Its 663-test reliability run and other suites overlap. Older HIL-5D
  and 6C.1 descriptions of those defects are historical. These counts
  predate the M9B.2 transition requirement. No physical delivery or timing
  disposition follows from the offline passes.
- Accept an external result for its measured scope only after matching
  source and build options, exact image and live stamp, application and
  adapter revisions, frozen recipe and check, setup, traffic, workload,
  repetitions and complete restoration. Reanalyze original bytes using a
  versioned check. Keep the initial verdict. Missing channels leave that
  claim open. A different build can inform a comparison only. Record each
  accepted diagnostic-to-Production inference and its limitations. Recheck
  control, storage, throughput and operator outcomes on Production itself.

## Coverage of the parent matrix

Choose the changed behavior in the [reliability plan](tmc2208_production_reliability_plan.md#qualification-matrix).
Look up the named cases in the [test list](m9_qualification_evidence.csv)
for exact files and saved observations. Apply B01, B02, B14 and H01–H02
throughout. Require F01 before powered Production work.

| Change and failure risk | Existing tests by case | Remaining evidence on the candidate |
| --- | --- | --- |
| 1A–1B · Pair spacing or timer completion slips under load | B03 timer and cancellation, B05 freshness, C02/C04 replay | F03 independent edges, G01 uninterrupted delivery and G02 repeated automatic returns. C05 deferred. |
| 2A–2C · Wrong calibration, stale lookup or blocked Qt | G04–G07 calibration, revision and history tests, B10–B11 | F04 busy history, G04–G07 real imaging, head exchange, untouched stock and split volumes |
| 3A–3B · Reversal fails, switch stays active or home trust survives interruption | B04 limit and interruption, D01 dry comparison | E01–E04 independent travel, origin, release and resumed pulses per port. F07–F08 recovery without forcing an obstruction. |
| 4 · Ineffective or stale pressure, missed bounded stop | B05 target, freshness and watchdog, B06 shutdown, C01–C04 and D02 dry comparisons | G03 loaded range and drift, F07–F08 benign fault per port and explicit recovery |
| 4.5A–D and M54 · Vacuum exit races, stack exhaustion or recorder overhead | B02 static checks, B06 exit ordering, D03 dwell, D05 peaks | F03–F04 timing and task lifetimes, D05 remaining loaded and fault paths. Compare only matched workloads. |
| 5 · Cancellation loses partial counts or credits an uncertain pair | B07–B09 receipt ordering, cuts and restart | F05 before start and between valves, F06 six of ten with same and reopened app. Leave missed cuts open. |
| 6A–6B · Framing loss, stale session or duplicate dispatch | B07–B09 fake links and checkpoints, B11 reader failures | F01–F04 startup, reconnect, Clear and latency, F05–F08 hold through interruption and reset |
| 7A–7B · Copy inherits progress or recovery changes earlier credits | B08–B10 conflict and isolation, G08 copy tests | F06 and G04–G06 deliberate continuation, G08–G09 reopen originals, copies and history |
| 8 · Historical fault hides current failure | B12 two losses and incomplete capture | F08 retained fault, F09 and G09 reconcile exports against independent timelines |
| 10 · Incompatible upgrade or rollback | B13 file compatibility | Package and rollback qualification belongs to M10. |

### Firmware workloads to retain

Use the [build profiles](../firmware/scripts/build_firmware_headless.ps1)
and [request checks](../firmware/Core/Inc/DiagnosticProfile.h) for current
behavior. The [selector inventory](../firmware/docs/audit/production_diagnostic_inventory.md#selectors-generated-results-and-host-dependencies)
explains the engineering workloads.

| Profile | Decision |
| --- | --- |
| Production | Use for ordinary service, app calibration and tracked F/G work including passive measurements. No new 2149 access. |
| Pressure | Keep the 2149 probe and attended 2104 workload for engineering comparisons. Preserve historical v5 replay. Dry startup, sustained and vacuum records remain workload-specific comparisons. |
| PressureHome | Keep reduced-threshold 2149 only for conditional E05. It cannot prove full travel or physical extent. |
| PressureLimitRefuel and PressureLimitPrint | Keep port-specific 2149 trials for E01–E04. Each geometry needs its own passive predecessor and powered session. |
| Developer | Retain injection, scheduling, motion and camera benchmarks, cadence, valve gap, gripper stress and gain sweeps as engineering references. The full image [exceeded the flash budget](hil_9d_vacuum_exit.md). Select individual checks only where ordinary commands and host tests leave a gap. |

## Proposed stages and campaign order

The original strategy below is historical, including D2 and its flash budget. For later
revisions and carry-forward decisions, use the [evidence review](#choosing-the-next-check).

| Stage | Work and exit decision |
| --- | --- |
| M9A | Review this proposal. No admission, instrumentation, machine access or sign-off. |
| M9B | Freeze the scope and candidate comparison. Reproduce B01–B14 locally. Specify and test narrowly scoped Python adapters, guards, replay and fixtures before scheduling them. Hand off any missing diagnostics for review. |
| M9C | Receive HIL-6E.3 evidence. Review timing, throughput, resources and the three historical alerts. Decide whether a matched repeat or a measurement change is justified. Stop here for unresolved baseline failures. |
| M9D | Establish dry manual/commanded motion comparisons and observed task margins under load. Confirm the operating envelope and feasibility of instrumented tracked work. |
| M9E | Complete staged software and extent returns per port. Resolve the print stop and both LAB-120 paths independently. Return to original geometry. |
| M9F | Verify Production communication, real tracked commands, interruption, fault retention and operator recovery. Keep unresolved physical cut points open. |
| M9G | Verify loaded performance, head change, calibration history and plate recovery. Have the operator review the source, copy, reports and remaining work. |
| M9H | Reconcile the exact pair, deviations, repeats, restoration and open risks in LAB-113. Request owner disposition. Stop before M10. |

**Batch by fixture and image, with a separate recovery boundary per grant.**
The proposed samples below are engineering coverage targets for review.
Existing deadlines, switch guards and profile limits take precedence.
A numbered campaign may require several grants. Do not combine actions
under an existing permit. Every new action needs a reviewed maximum command
list, time, starts, travel, stop conditions and recovery reserve before use.

| Order and matrix rows | Campaign design | What can be shared |
| --- | --- | --- |
| C1–C4 · C01–C05 | HIL owner runs passive, short 2104, app startup and one sustained command separately on Pressure v2. | Four existing campaigns. Review archived evidence first. C05 deferred. Preserve C04 independently. No parallel bench use. |
| D1 · D01–D03 | Dry head-free rig. Compare commanded homes, repeated homes and manual reset per channel, then declared positive targets. A steady vacuum dwell is conditional on intended scope and a separately bounded recipe. | Reuse the dry vacuum setup and reference sensors. Keep the manual comparison under separate attended authority. Never alter C3. |
| D2 · D04–D05 | Measure task margins under a matched short tracked array and representative traffic. Use the approved safe motion fixture. | One instrumented configuration if supported. Collect pressure, direction, queue, storage and UI observations together. If loaded or fault paths remain unmeasured, reserve a matched observer run before Production acceptance. |
| E1, E2, E3, E4 · E01–E04 | Refuel natural step, refuel early extent, print natural step, print early extent. One port at a time. Install or remove a reviewed fixture only while isolated and inhibited. | Two channel-specific builds. **Four passive → powered pairs**, eight separately restored sessions at current admission rules. Keep the passive predecessor immediately before its powered grant on the same Pi boot, machine, commit and image. Review each result before the next. |
| E05 if needed | Credit only the origin actually observed. If the original geometry produces a verified switch return, review whether that covers E02 or E04 before fitting an early actuator. Review a lower diagnostic step threshold separately if needed. | Earlier reduced-home evidence cannot replace a real switch or the full print return. No default third staged build. An unreachable full return remains open. |
| F1–F3 · F01–F04 | Return to the original fixture. Production passive first, then the inhibited transport suite, then healthy active motion, pause/resume and live app traffic. | Use the same edge acquisition setup as D. A real array needs verified geometry, rack, head and plan. If an unloaded surrogate cannot satisfy normal preflight, move the physical array to the approved loaded fixture and retain dry transport results separately. |
| F4 · F05–F06 | Use distinct expendable allocations for cancellation before start, between valves and paired interruptions. Test same-process review and actual application restart separately. | Capture release, callback, incident and file evidence in the same trial. An expected interruption ends that attempt. A fresh session can reopen the original isolated store after restoration. Never reuse an uncertain well to get the desired cut. |
| F5 · F07–F09 | Separate, approval-dependent fault and warm-reset campaign. Verify real retained state, reconnect, explicit recovery and shutdown. | Reuse an observed event only with intact pre-fault data and recovery authority. If safe fault creation is unavailable, leave this gate open. Do not create a mechanical failure. |
| G1–G3 · G01–G09 | On Production, healthy loaded plate first. Then a separate stopped pass with real imaging and head exchange. Complete recovery decisions, copies and report comparisons using preserved files. | Collect normal timing and repeated returns in G1. Combine the changed-calibration F06 case with G2 if the reviewed fixture and grants cover it. Keep G3 inspection offline where possible. |
| H01–H02 | Close every campaign independently and review the complete run table. | Reuse raw evidence for multiple assertions only with the same binding. Do not flash again merely to change an analyzer. |

**Flash budget.** Plan around four firmware roles at most for the ordinary
path, Pressure v2, PressureLimitRefuel, PressureLimitPrint and Production.
A changed diagnostic requires a new identity. C is already scheduled by
another task. E accounts for eight candidate activations under present rules.
A single passive pass cannot cover two staged activations. Count one
candidate activation and one released restoration per normal timed roundtrip.
Do not promise a total for D, F or G until the new actions and restart
boundaries are admitted. Sharing one flash within a bounded new case is
worth considering for healthy repetitions only. Separate UI confirmation,
fault, restart and cleanup boundaries take priority.

## Python implementation map

Paths below refer to **local Git objects at `86d7c4c1`**, including
`docs/hil_2_architecture.md`, `docs/hil_5d_qualification.md`,
`docs/hil_6d_timing.md`, `docs/hil_6e_verification.md` and
`tools/qualification/hil/README.md`. For example, inspect
`git show 86d7c4c1:tools/qualification/hil/attended.py` without switching
worktrees. The named modules in the matrix are under
`tools/qualification/hil/` unless otherwise identified.

| Route | Reuse | Gap for the HIL task |
| --- | --- | --- |
| Pressure references | `cases.py`, `plans.Builder`, `simulation.simulate`, `replay.assess` and `evidence.replay`. Only startup and sustained are admitted by `attended.select`. `cycle` is simulation-only. | Keep both frozen sequences and checks. The offline CLI has no hardware mode. A new action requires separate admission and a matching independent command list, never a free-form Python callback on the port. |
| Timing comparisons | Use `peaks.screen_campaign` with the full MCU rows for C2. Use `assessment.compare_trains` only for distinct archived C4 runs with the same image and plan. | For cross-revision review, compare each validated measurement to the frozen 4.5D reference. For C05, add a separate edge reader. `peaks.compare_trace` needs exact MCU times, wait masks, age and readiness. External edges cannot supply those fields. The sustained `pulses.json` replay is synthetic only. |
| Admission and recovery | `Trial.identity` binds case, revision, check revision and plan digest. Keep independent `app_pressure_report.steps`, guarded writes, app collector, Pi owner and timed postflight. | Add narrowly named actions and negative tests for wrong image, setting, stage, stale owner, revocation, missing evidence and cleanup. Existing service, staged, operator-print and retained-fault pins cannot be assumed valid on new bytes. |
| Diagnostic routes | Existing service, 2149/2104 and staged paths in `tools/hil_pilot_contract.py`, `tools/run_timed_safe_pilot.py`, `tools/attended_pressure.py` and `tools/pressure_cadence_report.py`. Keep both success and failure decode. | Rebind reviewed builds and fixtures. Check first-failure export before E. The current operator-print workflow pins an earlier image and one completed run. It cannot admit interrupted arrays or multiple app launches as written. |
| Transport and arrays | Use `tools/qualification/app_mcu_suite.py` for the real Qt reader, guarded WAIT/Clear and reconnect. Use `tests/test_hil_tracked_array.py` for independent command/file expectations. | Build a distinct array observer around normal UI → Controller → experiment model → machine queue → MCU → reader → durable progress. Current idle and pressure collectors cannot issue arbitrary experiment actions. Capture true command bytes and operator actions without taking over the UART. |
| Recovery and incidents | `tracked.Snapshot` and `Dispatch` check one intent before and after handling. `integration.check_recovery` covers the original revision. `check_incident` checks a primary incident before approval. | Add an offline ledger across commands, revisions, copied folders, reviews and restarts. Use a separate held/disputed check for v4. Preserve original raw results including duplicates. Comparing two exports alone can miss the same error in both. |
| Existing platform coverage | `assessment.inventory`, `factory.inspect_full`, `factory.check_motion`, `factory.check_cycle` and `comparisons` preserve the registry, SAFE, 2002, 2214/2215 and valve 2473–2475 checks. | Reconcile [LAB-33](https://linear.app/labcraft-workspace/issue/LAB-33) and [LAB-74](https://linear.app/labcraft-workspace/issue/LAB-74) against the exact diff, including logger ownership, deferred events, ACK accounting, driver configuration and timer range. Review original FULL failures. No generic FULL run is implied. A 4,000 Hz endpoint check cannot establish parity with the 30,000 Hz app motion path. |

## Acceptance gates for the matrix

These gates apply together with the row-specific checks. Preserve the full
[4.5D criteria](tmc2208_production_reliability_plan.md#acceptance-and-review-procedure)
and case-specific validators. Hard failures stop the run. A review trigger
holds acceptance pending disposition. An unobserved requirement stays open
even if the test program exits successfully.

### S · Identity, service and custody

Follow the [development procedure](pi_development_workflow_plan.md) and
[wrapper rules](../README.md). For future approved campaigns, record exact
published revision, immutable input hashes, external development data
binding, unchanged protected state, restored shared-PDN TMC2208 wiring,
equipment and fixture IDs, boot, operator, expiry, E-stop, approved actions,
preflight, Status → Sync → Validate and exclusive lock. No competing HIL
owner, serial viewer or app. Use the sole witnessed Octopus on USB 3-1
with fixed BOOT/RESET and UART. Check the read-only CP2102 on USART1 at
115200 8N1 where needed. Preserve USART2 ownership. Keep heads off, vents
safe, gripper empty and motor power inhibited for passive work. No manual
switch presses. Follow each action's specific power and fixture prompts.

Fresh attended authority is required for **each** campaign, including
temporary activation, recovery and any separate powered action. Keep the
timed pilot within 45 minutes including its 600 s recovery reserve. Decline
any action that cannot fit. Validate readback, result 1006, build
stamp, candidate SAFE 30/30 and the following inhibited checks on the
matching image where applicable.

| Selector | Required result |
| --- | --- |
| 1054 / 2210 | At least 49 samples in 1 s and 490 in 10 s **per port**. Fresh final sample and maximum gap ≤20 ms, zero rejects or faults. Save raw ambient and span. |
| 2090 | Expected initialization values, four shared writes, no failures. Individual driver behavior remains unproven. |
| 1049 | Exact unsupported diagnostic rejection, correct totals and clean shutdown. No other failure qualifies. |

Stop on lost authority, communication, unexpected activity, unsafe pressure,
bad sensors, failed progress, missing evidence or a breached limit. Use
the existing controlled stop and release recovery. Keep an operator present
through safe park, unload, vent, Z support and power inhibition as applicable.
Preserve first failure and all partial data. Require exact released firmware
and readback, SAFE 30/30, independent final read-only status, normal access,
unchanged protected state and zero owned processes even after a stop.
If recovery is blocked, retain custody and evidence and keep both apps closed.
No retries, added work or automatic reset loop.

### T · Timing, communication and resources

Use the [recorded workload references](tmc2208_production_reliability_plan.md#reference-workloads-and-evidence).
C2 and C4 use print/refuel 1.0/0.5 psi, 1,300/3,000 µs, requested 20 pairs/s.
Both are untracked. No pressure admission with stale readings. Require
alternating order, idle timers, fresh samples at starts ≤20 ms, adjacent
starts ≥25 ms, same-valve starts ≥50 ms and verified timer completion.
Include paused intervals in the event record. Separate commanded pauses and
homes from ordinary throughput comparisons. No overlap, compression or
false success on resume. Preserve the reference frequency for matched runs.

C3 and C4 require both status chunks independently after retirement, three
matching frames of each kind, six on initial enable. Retain exact position,
enabled, empty queue and target checks, ±44 counts for ordinary observed
settling and ±120 at −1 psi. These are app observation tolerances. C3 enters
vacuum via the existing vented position 20,000, holds print at 0.75 psi
and returns refuel to ambient then +0.5. Use original stage deadlines
(12 s default, 36 s home/restore, 45 s vacuum, 30 s sustained dispense).
C4 requires intermediate progress and complete counts. C2 suspends regular
status and cannot qualify normal communication under load.

**Block** missing or mismatched samples, sessions, shutdown, unexpected
reset, status loss, missed ACK, unexplained fault or count discrepancy.
For v2 require the exact digest and stamp, consecutive numbered summaries,
correct generation and run, matching end and zero flags. Preserve the
post-shutdown logger drain. Match both sent chunk totals to host delivery
and inspect continuity and callback completion. Require builds to fit,
no overflow or allocation failure, positive modeled margin after 208 bytes
of context and `4 × free words ≥ allocated words` on **each exercised
task**. Promote a below-quarter analyzer warning to a blocking result.
Idle samples cannot qualify active paths. Compare linked RAM, free heap
and individual stacks separately.

| Review on a matched workload | Threshold |
| --- | --- |
| Rate and tails | Loss >5% using 1 − reference duration / candidate duration for equal interval counts. C2 compares the five-train median 619,914 µs divided by 0.95. C4 compares mean adjacent 30,852 µs divided by 0.95, first integer alert 32,476 µs. Any normal open-air gap >75 ms adjacent or >110 ms per valve triggers review. |
| Setup | >25% above comparable starting travel and sequence. Short home/print/refuel 1.171/1.933/1.399 s. Startup/sustained home 3.247/3.053 s. Independent targets 2.250/1.732 s, restart 0.987 s, preset enable 1.861 s. Vacuum/ambient/positive recovery 6.367/1.722/3.581 s. |
| Sensor and regulation | Maximum accepted sample gap >15 ms active including export or >20 ms passive/SAFE. Continuous regulator period >6 ms. Preserve tighter hard checks. |
| Transport | Dispatch >2 ms app or >12 ms SAFE/diagnostic. MCU ACK wait >50/60 ms respectively. Host queued ACK >10 ms, excluding handshake. Status send >25 ms or interval >85 ms at controller or host in ordinary app streaming. |
| Resources and observer cost | Free heap <12,000 bytes, declining equivalent headroom, reduced static margin on changed fault paths, critical body >25 µs, counter update >5 µs or shutdown scan >5 ms. |

Retain all valid runs, maxima, median and spread. An unexplained rate alert
requires at least three matched trials per revision, under separate grants.
Reuse the original five short runs if comparable. The sustained reference
has one trial. Confirmed >5% loss blocks acceptance until corrected or
explicit owner acceptance of that performance exception only. No safety
waiver. Treat the HIL-4 **94.981 ms adjacent, 121 ms print and 125 ms
refuel** peaks as open questions. They may overlap. Reconstruct v2 windows,
age, preceding readiness, freshness and other waits before attribution.
A clean repeat cannot identify the old cause.

For arrays, report first-to-last pulses, dispatch-to-retirement, time to
durable credit, next-well delay, motion and recovery separately. Report
wells/min and pairs/s excluding setup and also end-to-end plate duration.
Compare identical paths, loads, calibration, geometry and host traffic.
Use the 200-pair reference only for continuous dispensing. Freeze a comparable
pre-M5 archive or an owner-approved control and array budget before G1.
If none exists, publish an initial baseline and leave comparative speed
undecided. Do the same for Pi lookup, checkpoint and UI latency. Record
count, median, maximum and raw distribution. Use p95 only with sufficient
samples. Never infer Pi deadlines from individual Windows timings.

### M and L · Regulator motion and staged limits

**M.** Apply the [home investigation](tmc2208_home_release_investigation.md)
and current 3B checks. Log commanded target, acceptance, STEP progression,
timer/interrupt activity, terminal reason, valve drive, position, raw and
confirmed switch inputs, stop, DIR transition, first reverse edge, observed
plunger travel, fine hit and stable final release. Capture PG11/PG12 home
separately from PG13/PG14 extent. Measure both STEP transitions in the
configured double-edge mode. Synchronize an isolated logic capture and an
independent travel observation. Sound, GPIO commands and software steps
cannot establish motion. A vent command alone cannot prove venting.

Compare manual 500-step **absolute endpoint**, app home and automatic home
separately. Check motor progress within the greater of 100 ms or four
rounded-up step periods when movement is required. Exclude commanded holds,
quiet and reversals as specified by the policy. Retain debounce and the
automatic release guard of 16 × 400 steps. Earlier complete homes released
at 400 or 800. Neither is a new cutoff. The customer failure at 6,400
requires synthetic coverage even if no physical recurrence is observed.

**L.** Keep the [existing staged limits](pi_development_workflow_plan.md#staged-automatic-home).
Both extent inputs start released. Use the selected outlet only. Verify
both homes, vent ≥250 ms at ambient 1,550–1,725 counts, move from 100 to
absolute 70,000 at requested 5,000 steps/s within 25 s, stationary low STEP,
no early contact. Require 100 ms stable within 15 s and first start below
95,000. Preserve live safety, progress and trace capacity checks.

| Port | Staged setup only | Pulse and return readiness | Limit including continuation |
| --- | --- | --- | --- |
| Refuel | 0.5 psi, 2,075 ±8 | ±8 counts, 3,000 µs | 1,000 starts in 80 s |
| Print | 1.0 psi, 2,512 ±44 | ±4 counts, 2,500 µs | 1,300 starts in 80 s |

At requested 20 Hz require ≥50 ms single-valve spacing. Check origin 1 at
100,000 with no earlier switch evidence, or origin 2 with raw and confirmed
contact below 100,000 and no software trip. Require matching stop, trigger
timing within the existing 150 ms check, pause, vent, reversal, release,
fine seek, closure and position 100 within 12 s. Require fresh recovery
within 10 s of closure, the next start less than 10 s after readiness
and three subsequent verified starts and completions within the same caps.
For all three, require position strictly between 0 and 20,000 and age
≤20 ms. For the two continuation gaps require ≤15 s and agreement of
the tick and microsecond clocks within 2 ms. Retain 2150–2152, the trace,
first failed check, residual gaps and idle teardown. Ambiguous origin earns
no credit. Do not count a switch event as a software return or vice versa.
Before approving the early actuator fixture, independently bound setup
travel, switch position, repeatability, stopping clearance and return path
per regulator. No hand actuation, raised limit, bypass or forced overtravel.

### P and K · Pressure and fault recovery

**P.** Keep the [M4 limits](tmc2208_production_reliability_plan.md#4--detect-ineffective-pressure-control-and-bound-regulator-recovery)
provisional pending observed margins. Separate closed-valve work from
intentional venting, settling, reversals, dispensing and small corrections.
Use fresh error ≥16 counts in the drive direction. Compare after both
280 ms/500 steps print or 230 ms/400 steps refuel. Three distinct failed
five-count gains indicate ineffective response. Net loss ≥8 is wrong-way.
Preserve time/travel limits of 5 s/25,000 and 4 s/15,000 plus 3 ms and
20 steps per extra raw count beyond spans 874/437, travel capped at 90,000.
Retain the 20 s consumer and 500 ms unavailable-drive/open-vent backstops
outside intended holds. Pause cannot restore spent travel or admit old samples.

Invalid or >20 ms samples inhibit immediately. Require three fresh conversions
for transient recovery, latch at 150 ms persistence, and require two distinct
new in-band conversions after closure, activation or target change. A second
automatic return before readiness must latch a fault. Exercise
the narrow vent slew exception offline first. Only a fresh in-range fall
from above 1,725 to ≥1,550 during the first 100 ms of a commanded, asserted
vent qualifies. Preserve communication, status, rails and safety checks.
The refuel vacuum floor of 240 applies only during active uninterrupted
vacuum. Keep −1 psi command minimum, ordinary floor 1,200, upper 7,000 and
250-count slew rules. Capture first failure before teardown. Record the
sampling hiatus during blocking home, never interpolate it into fresh proof.

**K.** Require the first fault to survive containment. Show the actual
channel when known, phase, reason and command. Verify inhibited pulses,
bounded stop and no lookahead, including a pending soft stop. Match a
fresh negotiated session and fault identity. Cleared state 2 requires
the matching Clear receipt, paused transport, depth zero, no watermark and
equal accepted/current/retired in one report. Require separate human Clear
and Rehome confirmations. Require three new ambient samples on **each**
channel within 500 ms both before and after recovery, 1,550–1,725 with
spread ≤12. Preserve 30 s controller and 35 s app limits, both verified
homes, closed valves, idle timers, released switches, matching success,
unchanged retired/completed counts and unpaused empty queue. Disconnection
invalidates permission. No automatic resume. Require full motion home and
deliberate pressure and print restart. A fresh HELLO or an app-remembered
fault cannot prove MCU reset retention. Observe retained state independently
and use a boot-count increase to establish an intervening boot.

### R · What counts as a recovered dispense

Physical arrays require the matching dual-port controller, loaded finalized
plan, negotiated result, unique session and sequence, and a durable well,
stock, head, calibration and effective volume binding **before** transmission.
Keep the 1,000-pair command cap and one outstanding physical well. Preserve
the last credited well and **both** pending intents in the legacy replay.
Join the actual result to the four command counters, separate STEP/valve
observations, file changes, approval and next TX. An ACK is not a completion.
Use the [checkpoint policy](execution_plan_v1.md) and retain each raw receipt.

| Print starts / ends, refuel starts / ends | Required disposition for ten requested |
| --- | --- |
| 10/10, 10/10 | Only matching success with all four retirement counters at the command can credit once. Cancellation after the last timer still requires reconciliation. |
| 6/6, 6/6 at cancelled boundary | No seventh start. Hold until the live app verifies the [controller transition](m9b2_review.md#release-conditions). An earlier restart must remain blocked. On trusted idle, machine homed and head returned to the verified rack, decline preserves bytes. One explicit approval saves six. Reopen again to verify four outstanding at unchanged calibration. |
| 6/6, 5/5 | Between valves. Keep six electrical print completions and five refuel completions. No suggested remainder. |
| 7/6, 6/6 or 6/6, 6/5 | Print or refuel start unverified. Preserve the known prefix. No review, credit or new dispatch. |
| Missing, conflicting, malformed, stale session, lost pre-reset result, missing ACTIVE checkpoint or failed evidence write | Block the affected allocation. An old session cannot verify current work. A repeat of either disputed result cannot settle it. A previously unwritten dispute cannot be reconstructed. Preserve the original folder. |

Check **Stop After Well** separately from immediate cancellation. Check the
last credited, interrupted and next planned well at every interruption.
Capture positions and phase from independent evidence. A host timer cannot
guarantee a cut after pair six or before the opposite valve. If a different
phase occurs, retain that result and leave the requested phase unqualified.
Run corruption, silence, contradictory frames, hostile ordering, synthetic
disk failures and power-loss ambiguity on fake links and disposable files
only. Do not force a jam, leak, overpressure or power loss.

For loaded tests keep three distinct quantities in the report, electrical
pairs, credited volume estimate and independently observed liquid. Specify
an approved inert test fluid, traceable reference measurement, expected
well pattern, instrument resolution, uncertainty and allowable discrepancy
before G1. Use independent imaging or collection/mass by the approved
method. A pooled measurement cannot resolve per-well delivery. A suspected
dry head is a flag, never a reason to automatically reprint. Do not run
a head dry deliberately. Keep uncertainty visible in the original run.

## Coordination and instrumentation decisions

| Need | Smallest useful change to review | When MCU work would be justified |
| --- | --- | --- |
| Peak timing | HIL owner supplies C1–C4 raw records, analyzer revision, flags, clock correlation, setup, all waits and restoration. Retain five v2 slots and three threshold counts. Verify all 20 MCU pulse rows in C2 and independently observe C4 edges where authorized. | None for the two matching trains. HIL-6D classifies time by the preceding observation. Wait totals may overlap spacing. No detailed 400-start trace comes from five slots. |
| Task margins under real load | Determine if existing per-session task, heap and timing summaries are valid for F03–F04 and D05. Extend **Python** validation for explicit workload and task inventories. The historical v2 analyzer expects 0 or 200 app pairs. Its targeted 10-pair diagnostic or 200-pair train cannot stand in for repeated arrays. Flag 32 invalidates inconsistent peak evidence. | Only if required task, transient worker, fault or multi-command observations cannot be recovered. Consider a bounded per-task minimum or per-command summary in a focused profile. Never ignore a flag, add per-pulse UART traffic or infer Production runtime from static sizes. |
| Reversal and home timeline | Combine current counters, controller pressure trace, failure log, separate switch/STEP/DIR/vent capture and mechanical witness on a common timebase. The existing stage captures one event. Check repeated loaded event visibility. | If accepted sample age, confirmed switch, origin or first failure cannot be associated with each return, review a bounded event buffer containing channel, time, sequence, phase, position, readiness and overflow. No new motion recipe. |
| Exact cancellation and retained fault | Start with existing guarded Clear, application actions and independent capture. Keep deterministic cut points and bad sensors in host tests. Confirm a benign fault fixture or independently admissible retained state before F5. The existing recovery grant is specific to one old print fault. | **Owner review before any implementation** if exact boundary triggering, safe regulator interruption, or separation of retained state from HELLO reassertion cannot otherwise be demonstrated. Prefer a one-shot diagnostic inhibit at an existing checked boundary in an isolated profile. Require evidence of no extra pulse and separate review of transferability to Production. |
| Actual app and storage behavior | Record reader generation and receive sequence, raw frame times, queued ACK, callback completion, Qt heartbeat, writer begin/end, file identity, credit and next TX on one monotonic timeline. Time the worker and metadata checks. Bound the observer and measure overhead. | Host work only. If data is unavailable without app changes, propose an opt-in observer separately. Do not change the wire protocol. |
| Receipt ordering | Correlate all sent, received and delivered statuses by generation and ordered stream on F2–F5. ACK may overtake a snapshot. The producer emits only the last accepted receipt. An old status cannot overtake a later verified status under the single ordered, non-replaying stream assumption. | If violated, halt acceptance. A synthetic contradiction after a later verified dispense leaves older credit visible. Consider bounded retention sized to observed overlap and hold older unexplained evidence. Review persistence and compatibility before changes. |

Keep the [existing firmware checks](../firmware/AGENTS.md), 100-entry
inventory and SAFE membership. Review the failure model, build identity,
memory cost, timing, overflow behavior, tests and rollback for changes to
the recorder. Use the same Production bytes for ordinary qualification and
the release candidate. Keep specialized bench images outside releases.
Run the combined Debug gate for firmware changes and compare affected
profiles. Retain exact same-build artifacts.

## Evidence and handoff

Use an external folder per campaign. Capture immutable raw inputs and
digests before replay. Retain `timing.json`, `pressure-performance.log`,
original `roundtrip.json`, admission/teardown receipts, unmodified serial
and external traces where authorized, operator observations, redacted
incident ZIP and recovery JSON, plan revisions, calibration records,
checkpoint, progress and regenerated keys as applicable. Distinguish UTC,
host monotonic, MCU ticks and instrument clock. Fit a clock mapping with
common edges, counter wrap and uncertainty. Never subtract unsynchronized
clocks. Separate wire, app, instrument, simulation and inferred evidence.

Create one result record per case and trial, including failed and missed
attempts. Keep the case ID, candidate and fixture identity, run and session,
scope, expected result, actual value with units and sample count, checks,
first failure, restoration proof, evidence URI and digest, verdict, risk,
owner and date. Use **pass**, **fail**, **review** or **unobserved**.
No silent exclusion of outliers. Publish only redacted summaries and
references in [LAB-113](https://linear.app/labcraft-workspace/issue/LAB-113)
during later authorized work. A review must state the original threshold,
observed deviation and disposition.

**Requalification.** Change a check only and replay intact data with both
verdicts. Change the app, firmware, admission, instrumentation or fixture
and list affected rows before carrying any credit forward. Repeat short
and sustained for dispensing/count/queue changes, startup for regulator
changes, all three for shared scheduling, pressure sampling, communication
or memory changes. Repeat impacted homes, tracked and operator flows,
and matching passive/restore checks. Preserve failed runs and prior files.
For rollback, return to the last approved pair and validate it independently.
Do not overwrite a plate with old progress or strip newer schema evidence.

**Owner decisions before bench use.** Select the Production pairing and envelopes,
approve the proposed sample counts and stop budgets, identify the early
extent fixtures and independent measurement equipment, and decide how to
obtain the F5 fault witness. Agree the array throughput, UI and liquid
acceptance limits before looking at candidate outcomes. If a representative
plate cannot exercise repeated homes within its declared caps, schedule a
separate bounded loaded endurance case. Keep the missing evidence open.

The upgrade, incompatible pairing and interrupted package rollback row of
the parent matrix stays with M10. B13 covers recovery-data compatibility
only. This proposal starts no release work.
