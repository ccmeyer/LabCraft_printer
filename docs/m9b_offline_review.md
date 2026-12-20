# M9B · Offline qualification checkpoint

For the subsequent durable hold, unmasked results, operator impact and
limited M9C evidence review, see [M9B.2](m9b2_review.md). The earlier
results and storage limitation below describe their respective revisions.

**M9B.1 review checkpoint.** Application commit `82b07e03` corrects all
five original failures offline. The scope is receipt tracking, explicit
review and checkpoint handling. Device protocol, file formats, firmware
and shared HIL code are unchanged. Keep M9C, integration and acceptance
open pending review of the remaining limits.

Read with the [case matrix](m9_qualification_matrix.csv),
[acceptance gates](m9_qualification_plan.md#acceptance-gates-for-the-matrix)
and [B14 handoff](m9b_hil_handoff.md). B01–B13 below describe offline
evidence only. B14 is a proposed contract with negative test requirements.

## M9B.1 verification

The baseline at `7c51c0f7` reproduced five failures and 42 passes with
`--runxfail`. The [reader regressions](../tests/test_recovery_reader_boundaries.py)
now have 70 passing cases with no expected-failure markers. The 12 focused
files passed 316 cases including these 70. The 47-file regression run
passed 1,229 cases with 37 existing Qt deprecation warnings. These local
sets overlap. The independent five-file run passed all 75 cases. All
three runs used `--runxfail` with zero skips. The broad run began with
the final changes present before committing. The focused run used the
commit. The exported application and Core for the independent run came from
Git tree `8a044a860e40d95049a14c726628626160a77e39`, identical to the
tree of `82b07e03`. Tests, tooling and inventory came from `86d7c4c1`
in a disposable directory. No branch merge or device operation was involved.

| Case | New decision and observed controls |
| --- | --- |
| R3 | Keep the last cleared receipt alongside the current and last verified commands for this MCU session. Six then seven or ten faults and saves both observations. Reopening cannot approve either. An identical repeat does not credit the well. The controller refuses approval at the same or an earlier idle sequence. A later verified idle sequence or new session still needs all recovery checks and explicit approval. |
| R4 | Clear retires work separately from receipt delivery. The same reader must finish the observed burst before the live checkpoint owner releases a paired interruption. A matching six permits one explicit decision with four remaining. A conflicting seven stays disputed. A fragment arriving during the checkpoint write also defers release. |
| R5 | Ten followed by six in one burst produces no credit and only the original send. Ten followed by ten credits once and sends the next command once. The same rules cover short reads ending exactly between frames, pending ACK bytes, the periodic queue pump and input arriving during a write. A pending full result stays uncertain until verified completion. |

The app accounts for the decoder, bytes known to remain at the port,
delivery counters and generation. It checks again after persistence and
before tracked transmission. It requires no extra idle interval. A bad
suffix or a drain still unresolved at the 2.5 s limit blocks release.
Failure, closure and reader replacement cannot establish delivery.
The tests exercise reader callbacks and the timer deterministically.
They cannot establish thread scheduling or rule out later arrivals.
The existing per-session MCU ordering assumption applies.

**Storage limit for owner review.** Before release, loss of storage leaves
the earlier durable hold. After Clear releases a clean partial, an exclusive
conflict-stage creation failure now triggers a guarded hold write. The
failure-injection test verifies that reopening remains blocked when that
second path works. If the entire volume becomes unwritable after release,
the live app stops and withdraws review, but an earlier clean file can
still offer review after restart. Preserve the plate, folder and incident
records. Do not credit or repeat the allocation. Keep B08 open for this
combined failure. A guarantee under total loss would require retaining
the durable hold until a proven producer transition or using independent
durable evidence. That stricter policy would change which ordinary
interrupted runs can be recovered after a crash.

**Remaining checks.** On a separately reviewed candidate repeat the
unmasked suites, preserve the 4.5D timing criteria, measure checkpoint
and next-send latency under matched traffic, and check same-session and
reconnect recovery on the intended fixture. The app does not send extra
work to manufacture a later sequence. Keep B14 with the HIL owner.
See [operator recovery](execution_plan_v1.md#resume-checkpoint-schema) for the review rules.

### Local cost and evidence

The unmodified independent `test_checkpoint_work_through_following_dispatch`
ran in four batches, baseline, fix, fix, baseline. Each batch ran both
cases five times on Windows. All 40 observations credited once and made
five resume saves. Medians below are milliseconds with ten samples per
revision and delivery pattern. Callback time includes the simulated
dispatch, file reads and test callbacks. Save time is the median of the
five-write totals.

| Stamped input | Callback before | Callback after | Saves before | Saves after |
| --- | ---: | ---: | ---: | ---: |
| One receipt | 31.30 | 35.93 | 5.91 | 6.26 |
| Buffered duplicate | 33.53 | 35.37 | 6.10 | 6.40 |

The single-frame baseline batch medians themselves ranged from 30.42
to 36.82 ms. Both combined medians rose. These samples cannot isolate
the code cost, measure an actual fragment wait or establish Pi array
throughput. Keep the matched traffic and loaded checks open.

The workstation evidence folder is
`LabCraft-verification/LAB-113-M9B1-82b07e03` under the user's home.
It contains the commands, JUnit, output, raw timings and revision record.
The SHA-256 of `sha256.json` is
`7902fa8841cb341a38eada40af5cb7d0c07d70a2b8125e0b4b1806ea628d18f5`.
The earlier sandbox could not create the hard links used by the export
checks. All final suites used isolated Windows temporary directories with
hard-link support. No firmware build or artifact change was required.
To roll back the local fix, revert the M9B.1 documentation commit and
then `82b07e03`. Preserve all checkpoint, conflict and incident files.
Rollback reintroduces R3–R5 and cannot clear a disputed well.

## Original M9B findings

The following tables, reproduction and resource results describe the
pre-fix baseline. Retain those failures alongside the M9B.1 results.

| Finding | What happened in the mock transport | Recommended priority |
| --- | --- | --- |
| R3 · Conflicting result after confirmed Clear | Six cancelled pairs were eligible for review. A later seven cancelled or ten complete arrived for the same session and sequence. No live conflict was raised. Approval on a fresh model persisted six and another reload showed four remaining. | Block tracked recovery and acceptance. Resolve the durable review boundary first. |
| R4 · Split duplicate or conflict at Clear | When the next status was partially decoded at Clear confirmation, the first six stayed on hold permanently in the trial. A matching six could no longer be reviewed. A conflicting seven was neither recorded as a dispute nor signalled as a fault. | Fix with R3. Ordinary back-to-back duplicate statuses are sufficient to reproduce the loss of review. |
| R5 · Early next-well dispatch | Both statuses were queued on the fake serial port. Ten complete led to one credit and a second outbound DISPENSE before the queued six was decoded. The eventual fault withdrew usable credit on reload. It could not recall the second frame. | Block tracked dispatch qualification. Verify the receive and dispatch boundary with the existing throughput criteria. |

The six-then-seven case leaves all command counters unchanged, isolating
the disagreement in the result itself. Contradictions were injected.
There is no evidence here that the deployed MCU spontaneously changes a
terminal result, that the next command physically ran or that this caused
the customer incident. The failures do not invalidate the service checks.
The HIL owner's independent SAFE timing review and powered hold continue.

### Reproduction and fault location

The [new tests](../tests/test_recovery_reader_boundaries.py) use the
two-well array fixture, real Controller, model, transport, decoder, CRC,
reader snapshots, callbacks and disposable checkpoints. The port, positioning,
head and approval prerequisites are simulated. A real Clear ACK goes through
the ACK parser and pending request. Each status has the corresponding
[controller layout](../firmware/Core/Src/Comm.cpp#L619) with synthetic
telemetry. Callbacks run deterministically in one process. Reopening uses
new model instances and the saved files. The tests do not establish Qt
thread timing or a filesystem power-loss guarantee.

- [Reader batch](../FreeRTOS-interface/Machine_FreeRTOS.py#L4290).
  The bounded read is 259 bytes. Two receipt-bearing status frames are
  191 and 205 bytes. One read decodes the first and retains 68 bytes of
  the second. The remaining 137 bytes are already on the mock port.
  This schedule differs from stamping two complete callbacks together.
- [Clear settlement](../FreeRTOS-interface/Machine_FreeRTOS.py#L7084)
  and [receipt settlement](../FreeRTOS-interface/Machine_FreeRTOS.py#L7434).
  Clear marks the intent cleared while a callback is pending. Once counted
  callbacks finish, settlement drops the pending reference. A cancelled
  partial does not become the last verified success. A later frame therefore
  finds no command to dispute. This happens before any later verified
  dispense. Widening only the history of successes would miss this case.
- [Review release](../FreeRTOS-interface/Machine_FreeRTOS.py#L7386)
  consumes the close function before testing for an empty buffer. A split
  frame can prevent release after the command was already detached. The
  [model's durable hold](../FreeRTOS-interface/Model.py#L15934) correctly
  survives. No live owner remains to release it after a matching duplicate.
- [Dispatch readiness](../FreeRTOS-interface/Machine_FreeRTOS.py#L8928)
  ordinarily checks delivered callbacks and age without requiring the
  decoder to be empty. A valid success can therefore complete the well
  while the next frame is still buffered. R5 also differs from a new
  contradiction arriving after an unrelated, later verified command.

### Original remediation proposal

1. Define the end of an observation separately from queue settlement.
   Keep the interrupted binding and its durable hold through the last
   possible report for that command. Reconcile exact repeats once and
   quarantine conflicting results in either order before allowing review.
   Preserve the storage-failure protections, session identity and one-well
   limit. Never remove a hold just because a timer expires.
2. Distinguish a temporary reader backlog from a terminal failure. Defer
   the decision while the same live reader can finish a fragment. Check
   its generation, frame and processing counters, failures, residual
   bytes and freshness again at release. Bound the wait and retain the
   hold on closure without trustworthy evidence, including expiry or
   loss of the fragment. Ensure recovery runs again when the reader drains.
3. Before credit or another physical TX, reconcile the frames from the
   burst already observed by the reader. Use a bounded receive boundary.
   Waiting indefinitely for a quiet serial port can starve the queue.
   A snapshot of the OS byte count alone cannot prove a final result.
   Test through the normal periodic pump, ACK path and queued callbacks
   as well as the synchronous tests here. Measure added latency.
4. **Decision needed for late evidence.** Once reviewable bytes are on
   disk, observing a later contradiction during total storage failure
   cannot revoke those bytes reliably. Prefer maintaining the hold until
   an independently verified end of the old receipt stream. Assess a
   confirmed session transition with drained delivery and known idle state,
   or a proven change of the producer's frontier through an existing safe
   operation. A Clear ACK or a single idle status alone is insufficient.
   Preserve same-app recovery if a reliable boundary can be shown. If it
   cannot, require a verified reconnect before review and assess the
   operator cost. Do not add a command or change the protocol by default.

Until reviewed, a disputed or unexpectedly held allocation should remain
blocked with the entire folder retained. Never manually change its state
or infer a remainder. No count is an independent measurement of liquid.

## Original verification record

| Gate | Result and scope |
| --- | --- |
| B01 · Baseline | Clean reliability start `2006370b` with application and firmware from `38d94231`. The app tree matches `86d7c4c1` exactly. Versus v1.3.4 (`14ce4a97`), 28 app and 48 Core paths differ. Versus `4e4f428a`, 27 app and 38 Core paths differ. The HIL comparison differs in five Core paths around PressurePeaks, performance, probe and Printer. The temporary bench child was never merged. |
| B02 · Resources and inventory | Required Debug gate passed 603 host tests with 5,686,363 checks and zero ignored. Six profile builds fit. The independent inventory matched 100 descriptors, 61 shared and 39 Developer-only, 91 active manifest IDs, 19 checked and 11 gated SAFE entries. Existing FULL coverage stays in scope. No physical SAFE or FULL was run. |
| B03 · Timing | Raw pre-fix results retain starts 8,280 / 8,283 / 8,283 / 8,328 ms. The old report lacks current timer proof. Five corrected reports revalidated 100 timers and spans of 599,914 / 679,915 / 619,914 / 547,914 / 705,958 µs. Median 619,914 µs. Host clock, pressure admission, wrap, cancellation, start and final timer controls passed. |
| B04 · Motion | Host tests include the asserted input through 16 backoffs, rejected motion, progress, endpoint, switch release, interruption and retry on both ports. Rechecked three archived reduced returns and the staged refuel step return. The staged print stop remains unresolved. No mechanical or electrical inference. |
| B05 · Pressure | Rebuilt the checksum-verified LAB-106 replay harness with the current policy. All 1,636 samples from nine runs replayed, including four recoveries at +1,250, +1,230, +1,690 and +1,370 ms in the replay timebase. Matched the nine source reports to the archived hashes. Estimated travel and known-valid trace samples cannot test sensor rejection. Separate host controls cover rails, stale, flat, wrong-way, slow, vent, return, travel, pause and wrap. |
| B06 · Interruption and resources | Host controls exercised quiet windows, cancellation, interrupted homing, first-fault retention, vacuum and holds. All 15 archived M4.5D summaries revalidated. The two HIL app replays passed. Independent task probes passed. Actual scheduling and error-path margin remain unmeasured. |
| B07 · ACK, Clear and HELLO | Existing Clear, gap, duplicate ACK, timeout, fresh generation, stale callback and resume controls passed. Three failed settlements followed by a new handshake passed in the external task suite. R3 and R4 concern receipt handling across Clear. A correct sequence frontier alone cannot qualify it. |
| B08 · Conflicts | Original 10→6 and late 6→10, storage and previous held-checkpoint controls passed, including the independent 75. New post-Clear and fragment cases expose R3–R5. Keep this gate failed. |
| B09 · Interrupted counts | All 41 cancellation positions from zero starts through the final completion passed separately. At 11 paired boundaries decline preserved bytes and explicit approval persisted the exact prefix once. The other 30 phases remained uncertain and unreviewable. Combined ordering and next-well acceptance remain blocked by B08. |
| B10 · Plate and calibration | PREPARED versus ACTIVE, missing first checkpoint after six, damaged predecessor, orphan conflict, editable-copy isolation, calibration identity, shared and fill allocations, recalibration and suspect-well controls passed. Operator and loaded verification remain open. |
| B11 · Reader and history | Existing worker, stale delivery, stream corruption, heartbeat and 2.5 s timeout controls passed. A healthy frame counter alone missed the fragment in R4/R5. Keep combined reader and array acceptance open. Windows response times cannot establish Pi performance. |
| B12 · Incidents | Existing incident, bundle and black-box tests passed, including two distinct losses, stale and truncated history, unavailable storage, boot provenance and export failure. No claim about a physical reset. |
| B13 · Data compatibility | 35 local rollback and compatibility tests passed using isolated fixtures. Covered plan boundaries, reviewed v3 partial, v4 conflicting observations, compatible reopen and incompatible refusal. This does not cover a future new review boundary or an actual installed upgrade. |
| B14 · Specification | [Action boundaries, evidence contract and 12 groups of negative tests](m9b_hil_handoff.md) prepared for HIL coordination. Implementation, admission and live trials remain open. |

### Staged diagnostic gap

The archived LAB-119 print report `423452a6` recorded 451 starts and
completions, software origin, stop at 100,000, pause, vent, 40 reverse
steps, endpoint 99,960, zero release and no continuation. Fault 6,
phase 5 cannot identify the offending port or reading. The earlier setup
and pulse-budget failures also remained failed. The existing
[failed-home reader](../tools/pressure_cadence_report.py#L434) requires
the reduced-home markers. Its identity refusal is correct. The proposed
E03 route needs **separate staged failure analysis**. Capture the existing
[diagnostic log](../firmware/Core/Inc/PressureLimitDiagnostic.h#L169)
before asking for more firmware. Keep the original setup, pulse and travel
limits. No evidence here establishes a vent slew as the root cause.

## Static resources

Builds used Debug in this worktree, the pinned CppUTest `79c066ef` and
CubeIDE 1.18.1. The table uses **bytes**. Stack margins are fixed-frame
path estimates after the 208-byte context allowance. The chip budgets
are 393,216 application flash and 131,072 RAM including reservations.

| Profile | Flash | Flash free | Linked RAM | PRNT margin | Regulator margin | Home per regulator | Orchestrator margin |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | 330,352 | 62,864 | 101,320 | 400 | 808 | 320 | 13,744 |
| Pressure v1 | 340,704 | 52,512 | 102,856 | 384 | 776 | 296 | 13,704 |
| PressureLimitRefuel | 340,664 | 52,552 | 101,768 | 328 | 752 | 272 | 13,712 |
| PressureLimitPrint | 340,648 | 52,568 | 101,768 | 328 | 752 | 272 | 13,712 |
| PressureHome | 338,928 | 54,288 | 101,648 | 392 | 752 | 288 | 13,712 |
| Developer | 391,056 | 2,160 | 101,328 | 400 | 808 | 320 | 8,208 |

- Verified instruction bytes against each matching listing and all 18
  task roots using the [resource checker](../firmware/scripts/check_firmware_resources.py).
  MotorInit has the smallest modeled remainder at 160 bytes in every
  build. Production timers have 296 bytes. Relative to the original 4.5D
  comparison, regulator home has 8 fewer modeled bytes and PRNT is
  unchanged. Retain the reduced fault-path margin for review. Keep the
  25% measured free-stack rule for each exercised task and 12,000-byte
  heap review threshold separate from these estimates.
- The Production compiler reports 1,788 Core stack entries. None are
  marked dynamic. 36 ignore inline assembly. Of 46 register-indirect
  branch sites in the listing, the timer paths model the five callbacks
  and deferred event bits. Watchdog wait reads two fixed registers.
  Review newlib formatting and cleanup, HAL callbacks, interrupt entry
  and nesting independently. The linker reserves 1,024 bytes for the
  main stack. A reservation does not measure its peak. The Debug build
  retains two C++17 extension warnings and one unused watchdog helper.
- The original Production digest is
  `bc5b9b2aff13a7f9cabba27c3bfdb93fb844ab7dc0dbc02e4125d89d00816627`.
  The gate rebuild was
  `c32a6d71d2ac38e257d785607e7f9d0ec31b657462926c514c9b00fbdcf54ee4`.
  Only six digits changed at zero-based offsets 325816–17, 325819–20
  and 325822–23, from 18:25:52 to 23:04:43 on Dec 19 2026.
  Verified and retained the original tracked bytes. The ignored Debug
  directory contains the newer compilation. Rebuild before comparing
  that directory to a future candidate. No image was selected for use.
- The historical Pressure image used for M4.5D, the local Pressure v1
  rebuild and HIL's Pressure v2 are distinct. In the original archives
  the minimum free heap was 12,648 bytes. The sustained replay showed
  200 starts per valve, 399 gaps with a mean of 30,852 µs and longest
  adjacent gap of 65,015 µs. Keep the three later peak alerts and the
  initial HIL-6E.3 SAFE review separate. Electrical measurements are deferred.

## Original reproduction and evidence

The [Windows setup](windows_worktrees.md) and the [firmware instructions](../firmware/AGENTS.md)
apply. With the independent environment verified, run the focused
reproduction below. The first command intentionally exposes the five
failures on `bf0a1e56`. The second is the standard firmware gate and
refreshes the local build timestamp.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--tb=short','--show-capture=no','--runxfail','tests/test_recovery_reader_boundaries.py')
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
```

| Isolated run | Observed result |
| --- | --- |
| Reliability application and tooling, 46 focused files, expected failures disabled | 1,159 passed. 37 Qt deprecation warnings. |
| Independent five recovery files from `86d7c4c1` | 75 passed unmasked. |
| Independent assessment, comparison, offline and peak-log files | 144 passed unmasked. |
| Host gate with two independent test files substituted only in a temporary export | 609 passed, 5,687,333 checks, zero ignored. Includes the 603 plus six additional probes. |
| New receipt file with expected failures disabled | **42 passed, 5 failed.** |
| New receipt file plus prior Clear, receipt and transport regressions under ordinary discovery | 121 passed and 5 strict expected failures. Only the named defect exceptions are expected. |

The counts overlap. For the independent Python runs, export the reliability
app, Core and pytest configuration from `2006370b` and the tests, tools
and inventory CSV from `86d7c4c1` into a disposable tree. Use the verified
interpreter, isolated test environment, offscreen Qt and the retained
command lists. For the additional C++ run, use the unchanged reliability
Core, CMake, host runner and pinned CppUTest with the HIL copies of
`test_task_transitions.cpp.in` and `test_pressure_pulse_freshness.cpp`.
These probes do not include the four v2 peak tests that require HIL Core.

Local evidence is in `LabCraft-verification/LAB-113-M9B-bf0a1e56` under
the workstation user's home. Keep the per-run JUnit files, original
commands, build logs, comparison hashes, resources, archive index and
manifest. The SHA-256 of `sha256.json` covering 33 evidence files is
`855503587aac22834bc88e80e3d054d751ebd1157b82928ae33c7bac7518ab44`.
Preserve failed runs. The source reports remain in their
original LAB folders. The original M9B review changed only tests and documents.
For rollback of that baseline revert its documentation and test commits together.
Removing tests cannot make an affected candidate acceptable.

## Recommended defaults for owner review

| Decision | Proposed default |
| --- | --- |
| Candidate and coverage | Keep `38d94231` as the reproducible software reference. Defer selection until the reliability fixes, HIL startup change and joint review. Recheck the exact combined diff, all three timing workloads where shared code changes, and affected operator cases. |
| Samples and stops | Start with the [matrix minima](m9_qualification_matrix.csv), one bounded attempt per authorized cut and no automatic repeat. Keep 4.5D review triggers. Resolve unexplained rate alerts with at least three matched trials per revision. No adverse physical fault injection. |
| Loaded workload | Propose 96 wells at ten pairs where a valid plan permits, plus at least two natural returns per port. If the plate cannot reach both within approved limits, leave returns open for a separate bounded endurance run. Begin with the reference 1.0/0.5 psi, 1,300/3,000 µs and requested 20 Hz only where appropriate to the approved fixture. Qualify additional low and high settings from the intended use envelope separately. |
| Throughput and UI | Compare equal arrays under equal traffic. Use >5% rate loss as a proposed array review trigger. Without a matched reference, publish a baseline only. Propose review at >100 ms Qt heartbeat gaps during normal lookup and at >25% regression in matched lookup or checkpoint latency. Preserve the 2.5 s timeout and all existing fault and status criteria. Establish representative baseline distributions before using new limits. |
| Physical measurements | Keep independent electrical capture deferred. Use a calibrated, per-well reference with estimated uncertainty and the owner's existing delivery tolerance. If none is agreed, report measured values and leave liquid acceptance open. No inferred delivery from timer counts. |
| Fixtures and faults | Separate, independently reviewed early switch fixtures per port with measured clearance. No manual switch exercise, raised threshold or forced obstruction. Prefer synthetic faults and a benign approved witness. Require separate review for a precise fault trigger or new MCU evidence. No added vacuum dwell unless intended use requires it. |
| Recovery policy | Preserve explicit paired partial review only at a trustworthy boundary. Keep uncertain allocations and every dispute blocked. Verify the new boundary across restart, failed persistence, normal duplicates and a changed calibration before reconsidering M9C. |

**Next checkpoint.** Review M9B.1 and the HIL handoff. Leave the final
pairing, remaining hardware results and acceptance decision open.
