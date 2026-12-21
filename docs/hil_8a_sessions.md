# HIL-8A | One attended session for several pressure tests

**Follow-up.** [HIL-8E.1](hil_8e1_powered_session.md) records the inhibited
demonstration, the proposed qualification image and the conditions for a
powered handoff. Use its revised timing analysis for the app pair.

**Recommendation.** Approve a short list of tests once, install one verified
image, run each test with its own evidence and restore the release once.
For independent app tests, restart the board between tests without writing
flash. For a test of continuous operation, keep the board running and
measure progress from a verified starting state.

**Design only.** No new authority, launcher, reset path or permission is
active. This review uses `codex/python-hil-framework` at `93925950` and
the reliability proposal at `0bd8e7be`. The [current procedure](pi_development_workflow_plan.md)
still requires separate campaigns and restoration. Keep the current
one-test path available throughout the change.

## What the operator would see

Before the session, preview the actual test list, image, fixture, total
work, time limit, planned resets, stop conditions and automatic restoration.
Resolve machine and software details automatically. Ask once for a fresh
operator name and explicit approval of that whole plan after preflight.
Never turn this example, a saved profile or a prior reply into a grant.

| Example for a future powered session | Scope shown to the operator |
| --- | --- |
| Equipment | LC-001, sole wired Octopus on USB 3-1, both sensors, read-only CP2102, exact integrated app and reviewed Pressure v3 image |
| Setup | Empty gripper, no heads or reagent, ambient, switches released, clear syringe travel, both outlets open to air, dry refuel path suitable for −1 psi. Venting and reset must be safe with the drives powered. |
| First test | C03. Home both, check independent positive targets, stop and restart, one dry vacuum transition, return to ambient and +0.5 psi, stop. No dispensing. |
| Between | Confirm shutdown, safe physical state and complete evidence. One explicitly covered board reset, no download. Verify the new boot. |
| Second test | C04. Home both, 1.0/0.5 psi, 1,300/3,000 µs, one open-air 200-pair command at requested 20 Hz, stop. Retain the 30 s host timeout. |
| Total | Two fixed recipes in order, 11 + 6 stages, 15 + 10 application commands, 200 pairs. One candidate installation and one release restoration. No changes or retries. Include internal homing, vacuum travel and cleanup in the review. |
| Operator | Enable drives only after preflight and clearance. Remain present through restoration with E-stop available. A lost link can leave the current command running. Record observations per test in one closing report. A stop request cannot replace the physical E-stop. |

If the same physical setup cannot satisfy **both** fixture requirements
throughout, split the runs. No implicit permission to cap, reconnect or
change an outlet. No gantry, gripper, loaded dispensing or fault injection.
The session view should show the active test, time and work left, latest
result and a persistent stop control. No routine prompt between compatible
tests. Changes requiring hands-on work or a wider scope end this pilot.

An attended grant covers the named printer operations. Publishing code,
platform execution approvals and release decisions stay separate.

## Why it costs time

Across the [seven archived sessions](hil_6g_qualification.md), the wrappers
recorded **1,179.678 seconds** of automated time. The two firmware-transfer
phases per session took **843.180 seconds**, or **71.5%**. The last 200-pair
run took 172.974 seconds, including 58.740 seconds to transfer the candidate,
61.850 to transfer the release and 12.829 for the dispense stage. Human
response and editing time are outside these clocks.

| Independent tests sharing one approved image | Current transfers | Proposed transfers | Gross transfer time avoided at the historical mean |
| --- | ---: | ---: | ---: |
| Two | 4 | 2 | About 120 s |
| Four, if a future profile fits | 8 | 2 | About 361 s |

The estimate removes one installation and one restoration per eliminated
roundtrip. Subtract actual reset, verification and handoff costs before
claiming a saving. The seven runs used different builds and fixtures.
They are a timing baseline, never a proposal to combine those seven.

## Two kinds of test boundary

### Default for independent tests — restart the same image

A fresh app process alone leaves the controller running.
[Printer](../firmware/Core/Src/Printer.cpp) increments a cumulative
counter reported by [Comm](../firmware/Core/Src/Comm.cpp). The current
[app check](../tools/qualification/app_pressure_report.py) expects zero
completed and remaining pairs at entry, inactive regulators, empty queue,
ambient targets of 1,638 counts and pressure within tolerance. The
[client](../tools/qualification/app_pressure.py) checks that before home.

The C03 last stop status reported targets 2,293/2,075. C04 v3 reported
2,512/2,075 and 200 completed. Those are pre-disconnect observations.
They do not prove the next boot or reconnection state. In copies of the
C04 initial frames, substituting the C03 targets, a cumulative total of
10 or 200, or a nonzero remainder independently failed the existing
entry check. Preserve that check.

The Pi has a [reset-only function](../FreeRTOS-interface/dfu_update.py)
that selects application boot and pulses reset without downloading an
image. [Current access control](../tools/pi_hil_session.py) excludes
standalone reset during a lease and explicitly rejects a download permit
for it. Do not call that helper around the owner or relax its guard.
A separate supervised reset capability needs review and tests.

1. **Finish the previous item.** Require accepted commands, retirement,
   both status streams, shutdown including BYE_ACK and BYE_DONE, recorder
   drain, same-boot SAFE witness and a sealed, independently checked result.
   Require no outstanding work, unverified child or fault. Prove pressure,
   drive, valve, motion, clearance and reset conditions using reviewed
   evidence and fixture requirements. An elapsed delay or successful
   SAFE inventory alone cannot prove these. Missing proof stops the batch.
2. **Authorize one transition.** Under the exclusive owner, bind a
   single-use reset permit to the session, ordered boundary, current and
   next item, Pi boot, controller, verified firmware state, last MCU boot,
   worker identity, exact approved reset configuration and expiry. Journal
   the claim before touching hardware. Exclude DFU, other pins, parameters
   supplied at runtime and retries. An uncertain reset stays uncertain.
3. **Verify the restart.** Hold custody continuously. Require unchanged
   Pi boot, target and installation evidence, no new download, the expected
   single increment in the [retained boot count](../firmware/Core/Src/CrashLog.c)
   from result 1041, reviewed reset provenance, unchanged live 1006 stamp
   and profile, full SAFE 30/30, fresh synchronized idle and no unexplained
   crash, watchdog or reset evidence. Reject missing, skipped or wrapped
   boot counts. Verify the actual reset signature in an inhibited pilot.
   The archived C03 and C04 v3 reports show `soft` after flashing. They cannot establish the signature of a reset-only transition.
4. **Re-establish entry.** Start the new observer before reset. Bind the
   new boot's initial SAFE and idle wait independently of the first
   installation. Keep the first boot's timing. Keep both SAFE receipts,
   the reset record and original installation identity linked. A restart
   confers no fresh flash proof. An MCU reset cannot reposition a syringe,
   release a blocked switch or erase a physical fault. Require fresh
   app status and the full recipe including home before any dispense.

### Optional for continuity tests — use an observed starting state

Use this only for a future reviewed case designed for the same boot.
Examples include repeated dispensing or deliberate reconnection. A
recovery test may specifically need to retain state that a reset would
destroy. Never silently switch to this mode after a failed fresh start.

For example, the prior verified run finished at 200 pairs. Confirm the
same stable total before the next TX, with no outstanding work. A new
200-pair command should finish at 400. Keep both raw totals. Calculate
`completed_this_command = observed_total - confirmed_start`. Check exact
command identity, order, intermediate progress, monotonicity, remaining
count and terminal confirmations. Refuse counter wrap or discontinuity,
boot change, missing predecessor, unexpected activity or stale status.
Never subtract away pressure, position, calibration, errors or safety
limits. A tracked plate needs its own intent and receipt verification.

An offline arithmetic exercise added 200 to the 96 archived C04 v3
dispense counts. The differences recovered all original values, from
1 completed and 199 remaining to 200 and 0. Eight adverse examples were
rejected. This validates the arithmetic only. Warm runs need separately
versioned expectations, task inventories and proof of entry conditions.

## Implementation boundaries for HIL-8B

The [original session proposal](hil_development_cycle_audit.md) anticipated
one human decision and repeated checked operations. The first change
should be a fixed, offline two-item plan. Reuse the existing Windows
supervisor, Pi owner, recipes and firmware. Avoid a second launcher.

| Existing boundary | Smallest proposed extension |
| --- | --- |
| [Timed runner](../tools/run_timed_safe_pilot.py) → [PowerShell wrapper](../tools/run_pi_development_firmware.ps1) → [firmware supervisor](../tools/pi_development_firmware.py) | Add one versioned, opt-in batch profile. Keep legacy argument combinations exclusive. Bind the canonical preview to one exact published checkout, image, store, operator, fixture, expiry and release. Recompute independently on the Pi and before each child launch. |
| [Contract](../tools/hil_pilot_contract.py) and [trial catalog](../tools/qualification/hil/attended.py) | Keep `fixture_grant` strict for single actions. Resolve each batch item from a closed catalog, retaining case, recipe, check and analyzer revisions, digest, time, targets, travel, pair and reset caps. Preserve the independently authored command list and byte guard. Never accept a Python function or arbitrary TX from a client. |
| [Pi owner](../tools/pi_hil_session.py) | Retain lock, journal, close signal, boot clock, one candidate request and pinned release. `execute` handles candidate and restore. Its attempt count is a flash bound. Issue ordered work and reset claims separately inside the owner's lifetime. Preserve one-use DFU permits and the unique close request. |
| [App permit](../tools/qualification/app_mcu_session.py) | The existing table uses `session` as its primary key. A second call to `issue` failed that constraint in a temporary SQLite database. Add separate versioned item and claim records. Keep old grants and rows immutable. Only the current child may write under a live permit. |
| [Recorder](../tools/pressure_performance_log.py) and [archive reader](../tools/qualification/hil/evidence.py) | Today the Windows reader closes and the full pressure check runs after restoration. Introduce a bounded read-only capture per boot and an intermediate check under Pi custody. Retain independent Windows replay and final restoration checks. Keep legacy replay strict. |

### Owner and evidence flow

1. Run Status, Sync, Validate, inventory and lock trial for the reviewed
   revision. After approval recheck under lock, pin the release, enforce
   LC-001 identity, exclusive access, development store and protected
   state. Install and verify the candidate once. Do not sync or edit the
   checkout during a session.
2. For each slot use `(session UUID, ordinal, request ID)` and the
   immutable plan digest. In a serialized transaction verify the next
   ordinal, predecessor, remaining time, budgets, live owner and close
   state. Reject duplicate ordinals even under a new request ID. Reserve
   the entire allowed action before issuing a one-use child permit. Check
   the live claim at each write. Invalidate it on exit, stop or expiry.
   No refund for ambiguous or partial work. If completion is unknown,
   prohibit all later items. A duplicate reads status or its original
   receipt only. A new client cannot adopt the lease.
3. Use an isolated app child, fresh reader, app session identity and evidence
   directory per item. Keep one USART2 writer and one CP2102 reader. For
   the batch, move the existing bounded read-only capture under the Pi
   owner, with no competing Windows reader. Verify its readiness, lifetime,
   byte cap, shutdown and cost. Preserve the 1.1 s drain after BYE_DONE,
   diagnostics and raw output even when collection fails. No per-pulse
   Python work on the controller path.
4. At each boundary close the observer cleanly and verify the real
   READY-to-CLOSED file before any further action. For two independently
   booted app tests, expect two files of three generations each. Each has
   initial SAFE, the app and a same-boot SAFE witness. Confirm correct
   task inventory, IDs, totals, limits, rejection records, gaps, timing,
   digests and status continuity. Do not split a log by fabricating
   headers or renumbering rows. The three archived app runs all began
   with HELLO sequence `2147483648`. Identify records by session, slot,
   boot, recorder generation, run ID and reader identity together.
5. Store a versioned parent receipt linking the approval digest, machine,
   immutable build identities, preflight, activation, ordered child hashes,
   transition evidence, stop reason and final cleanup. Each child keeps
   its own raw RX/TX, status, report, plan, clocks, observations, evidence
   gaps and verdict. Preserve failed attempts. Use an explicit skipped
   result for every unstarted member. Keep credentials and confirmation
   text out of reusable artifacts. Do not manufacture a release receipt
   for each child. Replay from the parent and verify every link.
6. Close on completion, explicit stop, first unresolved review or failure.
   Verify owned groups stopped, target custody and clearance before the
   one authorized restoration. Require exact v1.3.1 readback, release SAFE
   30/30, independent final status, protected-state equality, normal
   access and zero owned processes. Preserve workload, evidence and
   recovery outcomes separately. No pass before independent replay and
   closure. Keep unverified recovery blocked for attended reconciliation.

**Failure behavior.** Before activation, denial causes no hardware work.
The Windows heartbeat remains live through the operation. It measures
connection liveness only. Keep the Pi's three-second absolute deadline
and existing close signal. Cancellation, owner death, observer loss, disk
failure, ambiguity or expiry bar new work. Reconnection can retrieve
status, never resume. A current command may outlast a host timeout. Allow
only approved containment and verified recovery. Never use the between-test
reset to clear a failure. If the controller identity, safe standstill or
cleanup cannot be confirmed, keep custody and block both apps.
No blind restoration or automatic retry.

### What fits

Keep the existing 2,700 s **maximum** including the 600 s recovery reserve.
The earlier two-hour illustration is outside the implemented limit.
Use the Pi boot clock and actual time remaining. Check before activation,
reset and each item, including all waits, evidence, child shutdown and
review. Close early if the next bounded operation cannot fit.

The supervisor budgets 340 s for installation and checks for at least
490 s before service, 335 s before ordinary 2104 or 680 s before each
app case. These are local admission checks, not measured worst-case
durations. As a conservative planning exercise, add them against the
maximum 2,100 s work window.

| Proposed group | Seconds before new transitions | Room left before transitions and extra overhead |
| --- | ---: | ---: |
| Two passive service exercises, for simulation or an inhibited pilot | 1,320 | 780 |
| C03 then C04, or two fixed C04 development trials | 1,700 | 400 |
| C02 through C04 | 2,035 | 65 |
| C01 through C04 | 2,525 | Exceeds by 425 |

A **hypothetical** 340 s reset plus SAFE allowance leaves just 60 s of
the app pair's margin. Derive the actual transition and cleanup bounds
from the reviewed implementation before admission. No timing assumption
here grants work. If the complete fixed plan cannot fit, use separate
sessions. Do not reduce the reserve or increase timeouts to make it fit.

### Scope and rollout

- **HIL-8B** Implement the fixed two-item path offline with a fake owner,
  fresh-boot receipts, explicit one-use reset authorization and refusal
  by default. Start with the app recipes. Exercise the same boundary
  with passive service fixtures. No generic remote execution, firmware
  change or additional MCU protocol is needed for the proposal. Review
  the new reset capability separately before connecting it to hardware.
- **HIL-8C** Run the [20 checks](hil_8a_session_checks.csv) with
  simulated interruptions, independently recheck evidence and retain
  all current one-action tests. Update the operating procedure, applicable
  agent instructions and HIL documentation together before enabling any
  new lane. Run the required local firmware gate for tooling changes.
- **HIL-8D** With separate fresh authority, demonstrate the boundary
  inhibited first. Confirm reset identity, boot progression, pressure,
  guard state, time and recorder behavior before proposing powered use.
  Keep C01 passive qualification and verified restoration as a prerequisite.
  Keep C02 diagnostic separate. Preserve the M9C.1 order. For C03 and C04
  require joint approval of the revised campaign and identical fixture.
  Leave M9D qualification on hold pending that review. A development
  demonstration earns no automatic qualification credit.
- **Later development iteration** A profile may preapprove a finite list
  of alternative sequences or repeats under cumulative limits. Only a
  fresh verified slot may run. New offline assertions can replay at any
  time. Executable edits, arbitrary sequences, wider scope or changed
  images cannot enter this fixed session. Keep staged and reduced-home
  trials, loaded experiments and recovery work on their existing paths.

Compare one approved pair with two standalone trials on the same integrated
build and fixture. Record time from first status to final status, operator
prompts and waiting separately, transfers, resets, per-item elapsed times,
observer cost, failed cases and recovery. Success requires one approval,
one installation, both expected results with intact evidence, one verified
restoration and a measured net saving. If batching delays an urgent fix,
use the existing qualified route. Roll back by disabling batch admission,
closing or reconciling every active session and retaining receipts.
Reverting this design alone changes no runtime behavior.

## Evidence

Reviewed 140 indexed inputs before and after the archive probes. The
original three passes, three reviews and one failure stand. All 220
existing focused tests passed on a disposable export with offscreen Qt
and `--runxfail`. Fourteen refusal probes exercised existing boundaries,
including the one-app key, recorder assumptions, competing ownership,
changed duplicates, expiry and carryover. The proposed multi-item workflow
has not run. Local scripts, measurements, tests and hashes are in
`C:\Users\conar\LabCraft-verification\HIL-8A-93925950` outside Git.
