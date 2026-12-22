# HIL-9S · Share the four-well print across D04, D05, F03 and F04

**Recommendation.** Prepare one Python sequence and run it twice, once per
firmware image. Collect history traffic and resource evidence during the
same work. D05 is a coverage review across the campaign. Schedule no
standalone D05 stress test by default.

This is an offline assessment at `09d32226`. It changes no admission,
firmware, qualification row or prior outcome. See the
[qualification matrix](m9_qualification_matrix.csv), the
[qualification plan](m9_qualification_plan.md) and the
[framework review](hil_7a_framework_review.md). The proposed four ten-pair
allocations follow the reliability worktree's M9D.1 scope at `2cc29bbc`.

## What to combine

| When | Work shared | Credit and limits |
| --- | --- | --- |
| D2 on frozen Pressure v5 | D04 runs the real app through a short tracked array, motion, one ordinary Pause/Resume and the history workload below. Capture entry SAFE, app, closing SAFE and the independent recorder on the same boot. | Measure resources and latency under load. Establish D05 coverage for the paths actually exercised. Rehearse F03/F04. |
| Production F3 after the staged work and F01/F02 | Use the same mapped geometry, settings, workload and observer with a fresh experiment and bindings. Run F03 with F04 idle and busy history in the same session. | Verify actual Production dispatch, motion, persistence and responsiveness. The [recorder](../firmware/Core/Src/PressureProbe.cpp) is compiled only for the Pressure profile. There is no Production stack log to substitute for D04. |
| D05 throughout C–G | Update the task and path inventory after each compatible run. Record the image and evidence source separately for every row. | Production observations establish behavior. Require measured margins on a corresponding instrumented path. Target only residual gaps or record them as open. |

This estimate covers only the two healthy array executions. Keep the existing E port tests and Production inhibited
service and transport checks in order. A common Production installation
for F01–F04 is worth pursuing if the supervisor can preserve each check,
clean entry, explicit power transition and recovery reserve. The bounded
WAIT/Pause/Clear case stays separate. Keep the F05/F06 interruption cuts,
F07–F09 fault and recovery work, uninterrupted loaded baseline and G07
real imaging distinct. Do not inject faults into the healthy array.

## Reusable workload

1. Freeze a finalized four-well plan with one stock, ten pairs per well at
   requested 20 Hz, and the same approved head or surrogate, calibration, settings and route for
   both images. Confirm the normal [Controller](../FreeRTOS-interface/Controller.py)
   preflights, including actual homing, projection, rack, travel and head
   checks. Use an approved dry surrogate only if it genuinely passes. Never
   run a real head dry or override a failed preflight. If needed, move the
   matched arrays to a separately approved loaded fixture. Keep the dry
   transport results and preserve an uninterrupted loaded baseline.
2. With ordinary status flowing, time a completed lookup on a fixed,
   representative copy of 96 **history records**. Repeat under actual array
   traffic. Include repeat, cancellation of a lookup and refresh. Use the
   [history worker](../FreeRTOS-interface/CalibrationHistoryLookup.py)
   and its normal owner-thread completion checks. Keep the test history
   isolated from live calibration. Record worker start, validation, index
   reads, completion, cancellation, stale-result rejection and publication.
   Confirm no seed, settings or acquisition leak from cancelled or stale work.
   Do not start an imaging calibration during the print. Worker-only evidence
   does not close the imaging dialog case.
3. Use the normal UI and command queue. Aim for a regular Pause between
   wells two and three. Observe actual pause acknowledgement, last, current
   and next well, no further dispatch while paused and explicit Resume
   without repeating a credited well. Avoid a forced delay or a new
   observer command. Check real overlap of the busy lookup with motion or
   printing, incoming status and callbacks. A lookup entirely during Pause
   or after completion misses the busy case. If overlap is missing, retain
   valid print results and target only missing history work in an approved
   equivalent traffic window. Do not lengthen or rerun the array by default.
4. Time the reader, queued Qt delivery, heartbeat, backlog, command ACK,
   retirement, checkpoint and next transmission together. Preserve raw
   serial burst boundaries, generations, both status chunks, valid frame
   ages and normal 2.5 s silence detection. Block the next dispense on
   pending contradictory evidence. Measure well gaps, motion, active and
   total duration separately. Use matched Pi data for comparison. Without
   an approved control and budget, report an initial baseline.

## What must be proved per well

Extend the [observer pattern](../tools/qualification/app_mcu_suite.py)
with a separately reviewed plan-specific command allowlist. The current
transport observer only admits a small set of commands. Reuse the
[snapshot and dispatch checks](../tools/qualification/hil/tracked.py)
and add cross-well continuity.

- Bind one durable intent **before TX** to the actual plan and revision,
  well, stock, head, calibration, effective volume, outstanding count,
  negotiated nonzero session and unique sequence. Confirm each XY endpoint
  and the actual Z moves. Only one physical well may be outstanding.
- Join every raw [0x59 result](../FreeRTOS-interface/DispenseResult.py)
  to that command. Require successful completion at a verified boundary,
  ten starts and ten completions on **each** valve, retirement in all four
  controller counters, exactly one credit and durable progress before the
  next well. Preserve duplicates and fail on conflict, loss, stale identity,
  premature send, wrong well or failed save. Verify the final files on
  reopen. ACK alone cannot establish credit.
- Preserve flags, shutdown integrity, accepted pressure samples and serial
  continuity. Record small timing excursions separately from functional
  failure. Physical STEP/direction, valve widths and spacing across command
  boundaries need independent observations where required. Leave those
  claims open without a capture. These logs cannot establish liquid volume.

## Why Python first

[Printer](../firmware/Core/Src/Printer.cpp) requests a peak window for an
ordinary 200-pair command or a ten-pair cadence diagnostic. An ordinary
tracked ten-pair command requests zero. The [peak recorder](../firmware/Core/Inc/PressurePeaks.h)
accepts repeated zero requests. [Measurements](../firmware/Core/Inc/PressurePerformance.h)
retains totals and resets gap history at every command. For four trains
of ten, require 40 starts per valve, 4 × 19 = 76 adjacent intervals and
4 × 9 = 36 same-valve intervals per valve, with zero peak windows. Check
the 25/50 ms minima within trains. The recorder excludes the three inter-well gaps.

An offline C++ check against the unchanged v5 headers produced identical
totals for 10/10/10/10 and 10/9/11/10. The zero-window recorder also
ignored a simulated missing timer completion. This tests the counters
alone. The tracked controller has separate completion checks. Match
all four receipts before accepting aggregate evidence.

The [v5 reader](../tools/qualification/hil/exit_evidence.py) has no D04
case. The [app decoder](../tools/pressure_performance_log.py) rejects
40 pairs, and [read_windows](../tools/qualification/hil/peaks.py)
rejects zero windows with nonzero starts. Treating this as one 40-pair
command would also expect the wrong 79/39/39 counts. Add a separate
bounded four-command validation path. Keep the existing six cases,
zero flags, numbering, identities, boot, exit, drain and restoration
checks intact. Do not ignore flag 32 or fabricate per-pulse timing.
Consider firmware changes only if essential observations remain missing.

## D05 starting inventory

Replayed the sealed C01–C04, D01+D02 and D03 recorder logs with independent
SAFE and client identifiers and the frozen v5 image
`fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a`.
These six boots yielded 21 shutdown scans. The 13 base task names appear
in all 21. Five home worker names appear in nine scans. All observed
high-water marks meet the quarter-free rule. Free and minimum-ever heap
were both 12,656 bytes throughout the scans. The longest scan took
3.766 ms. These are observations at shutdown, with historical minima
over task lifetimes. They do not measure instantaneous use per well.

| Task or group | Least free / allocated words | Interpretation |
| --- | --- | --- |
| Status | 197 / 512 (38.5%) | Smallest observed percentage. Recheck under array and history load. |
| PRNT, Pressure | 207 / 384, 130 / 256 | Earlier dry commands. Tracked multi-well load remains open. |
| PRegP and PRegR | 660 / 1,024 each | Compare with active motion and later recovery. |
| HomePR_P and HomePR_R | 356 / 768 each | Associate with actual regulator homes. |
| HomeX, HomeY, HomeZ | 726 / 768 each | Workers are created together. The names alone establish no XYZ homing. |
| Tmr Svc, Orch | 192 / 256, 3,667 / 5,120 | Identify the timer, gripper and recovery paths actually exercised. |
| FlashMon | No retirement observed | Applies to flash imaging sessions. Identify creation and pre-delete evidence when used. |

Maintain one row per image, task lifetime and exercised path. Record
active, present but unexercised, retired with evidence, or unseen. Tie
startup, home, printing, timer, gripper, recovery and shutdown to actual
events. The shutdown scan skips deleted tasks. The
[pre-delete hook](../firmware/Core/Src/PressureProbe.cpp) aggregates
FlashMon count and minimum spare words, so it cannot identify individual
lifetimes by itself. Avoid double-counting scans of a surviving task.
Keep unsafe startup failure injection offline and reuse approved recovery
work when observable. Document any remaining gaps.

Check each exercised stack against the matching build. Require positive
modeled margin after 208 bytes of context and at least 25% free words
at runtime. Enforce the latter as a blocker even though the generic
screen reports a review. Missing required evidence, overflow or allocation
failure blocks that claim. Review heap below 12,000 bytes and declining
matched headroom separately. Neither a static model nor an idle scan
closes an active path.

## Handoff

**Proposed HIL-9T offline work.** Test the Python reader and four-well
observer on a simulated link with real controller and file paths. Include
wrong counts with correct totals, wrong endpoint, queued contradictions,
missing completion, slow or failed save, Pause races and stale lookups.
Check fixture compatibility with ordinary app preflight before
scheduling a powered run. Keep physical admission closed.

Local evidence under `LabCraft-verification/HIL-9S-09d32226` includes
`inventory.py`, `inventory.json`, `counts.cpp`, `counts.log`, `boundaries.py`,
`boundaries.log` and `offline-junit.xml`. The inventory names each source
archive and checked input. The counter experiment is synthetic.
The focused Windows run passed 103 tests covering tracked arrays, history,
pressure decoding and peaks.

## Preceding dry evidence

The independent reliability review reproduced both review receipts and
verified the 16 archived Pi files and release restorations. It recommends
closing D01–D03 for this image and the agreed dry functions. D01 showed
both homes at 250 and individual resets to 500 with the peer stationary.
D02 covered regulation through 4.5 psi and Pause/Resume of the original
command. The [D01/D02 preparation](hil_9o_d12.md) and owner decision
remain bounded to that range. Both automated failures remain recorded.

Conary accepted the preceding [D03](hil_9q_d03.md) dry functional evidence
and observed normal operation without intervention. The 60.044 s hold and
direct return completed. All 1,151 status messages arrived. The two Pi
arrival gaps of 88.288 and 124.590 ms remain deferred under the existing
85 ms threshold. The original failed journal and review receipt stand.
Release v1.3.1 was restored at revision 792 with SAFE 30/30.
