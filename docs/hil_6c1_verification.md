# HIL-6C.1 independent verification

> Historical findings. [HIL-6E](hil_6e_verification.md) verified both corrections
> offline and documents the remaining hardware checks.

**Keep M9 recovery and interruption acceptance open.** The eleven HIL-6 findings
pass their original offline checks. Two additional cases remain reproducible.
[Send the follow-up to the reliability task](#reliability-handoff) before
accepting a candidate. The [pressure timing investigation](hil_5_diagnostics.md#smallest-useful-instrumentation-experiment)
remains separate.

Local merge `8fa0607b` brought reliability `ff5e059b` into HIL `04a8878c`.
The application and firmware Core trees match the reliability commit.
The only conflict was the tracked binary. The incoming artifact was checked
against the [owner's digest](tmc2208_production_reliability_plan.md#hil-6-offline-interruption-review)
and rebuilt locally. No Pi access, device operation, deployment or protocol change.

## Eleven original findings

| Finding | Integrated correction | Independent result |
| --- | --- | --- |
| A1 | `869a395f` | Both ports retain outstanding response limits across pause. Three pauses across tick wrap preserve remaining travel, reject old samples and trip at the last step. |
| A2 | `869a395f` | An interrupted home can retry. A second interruption during retry still allows recovery. A genuine second limit after successful homing faults on each port. |
| B1 | `d5be8d67`, `2663f9a5` | Buffered contradictions block the next well and remain disputed on disk. Identical and other-session controls credit once. |
| B2 | `d5be8d67` | With a partial before retirement, failed conflict creation leaves review blocked on restart. See R2 for a different order. |
| B3 | `99fb0f59` | Direct Resume cannot bypass synchronization, reader backlog, failed delivery, a fault or Clear. Ordinary pause and confirmed resume pass. |
| B4 | `99fb0f59`, `2663f9a5` | A busy status and an idle status behind a previously reported acceptance keep Clear blocked. See R1 for ACK-only evidence. |
| B5 | `869a395f` | Repeated HELLO during three failed attempts to settle old work releases no command or ACK. A new HELLO is required after successful settlement. |
| C1 | `2e13e5f9` | An ACTIVE plate with a missing first checkpoint stays blocked. A fresh PREPARED plate can start. |
| C2 | `2e13e5f9` | A damaged predecessor invalidates cached execution after a failed calibration change. |
| C3 | `2e13e5f9` | An edit between worker validation and Qt delivery invalidates the history result. |
| C4 | `2e13e5f9` | An orphan conflict stage prevents draft finalization. |

See the [interruption tests](../tests/test_hil_reliability.py),
[experiment tests](../tests/test_hil_experiment_recovery.py) and
[task harness](../firmware/tests_host/tests/test_task_transitions.cpp.in).
The harness exercises selected production task code with deterministic services
in place of the RTOS and peripherals. No on-device sequence was added.

## R1. Clear can reuse an acknowledged sequence

**High priority.** The [mock serial test](../tests/test_hil_recovery_boundaries.py#L36)
uses reader timestamps, queue ACK routing and the pending Clear timeout handler.

1. Start synchronized at zero. Send a 5,000 ms WAIT as sequence 1. Receive
   an accepted or duplicate ACK. No status has yet reported acceptance of 1.
2. Request Clear, expire its ACK timer, then deliver a zero-depth idle
   report showing all four counters at zero. Stamp it on arrival after Clear.
3. A different 10 ms WAIT leaves the mock port as sequence **1** again.
   With a prior status showing acceptance of 1, the same idle report is
   rejected. Retirement through 1 then allows sequence 2.

[Queue ACK handling](../FreeRTOS-interface/Machine_FreeRTOS.py#L8494) marks
the command accepted. Only [status](../FreeRTOS-interface/Machine_FreeRTOS.py#L7920)
raises the session's accepted count. The [Clear check](../FreeRTOS-interface/Machine_FreeRTOS.py#L7947)
can therefore [reset the counter](../FreeRTOS-interface/Machine_FreeRTOS.py#L7059)
below an acknowledged sequence. This proves host behavior for the supplied
ordering. The test does not establish whether the MCU can emit that order
or how it would handle the second frame.

## R2. A later dispute can be lost across restart

**High priority.** The [restart test](../tests/test_hil_recovery_boundaries.py#L145)
delivers a retired, cancelled six of ten in a complete reader turn. A later
turn reports ten complete for the same session and sequence. Inject `ENOSPC`
only on exclusive creation of the [conflict file](../FreeRTOS-interface/ExecutionResumeStore.py#L766),
before any bytes of the dispute can be written.

The [live app](../FreeRTOS-interface/Machine_FreeRTOS.py#L7328) pauses, withdraws
review and issues no further dispense or credit. The earlier checkpoint is
unchanged. A fresh model [offers review](../FreeRTOS-interface/ExecutionRecovery.py#L58).
Explicit simulated approval and a second reload show **six credited and four
remaining**. Credit requires approval. With a successful write the conflict
survives restart and review stays blocked.

The same saved files can now represent a lone valid partial or an unwritten
dispute. A loader cannot distinguish them from those bytes. A guarantee across
restart needs evidence established earlier, independent corroboration or a
more conservative review policy. Hold the plate and preserve the entire folder
after evidence-write failure. Never infer a count or replay the allocation.

## Receipt history and simulation limits

The [four-well test](../tests/test_hil_recovery_boundaries.py#L91) contradicts
the first ten with a report of six while another intent is pending.

| Verified dispenses including the first | Saved for first | Credited after reopen | Transport fault |
| ---: | ---: | ---: | --- |
| 1 | 10 | 0, disputed | Yes |
| 2 | 10 | 10 | No |
| 3 | 10 | 10 | No |

This matches the documented comparison of the pending and last verified
dispense in the current session. No late callback caused another credit or
send. The pending intent blocked restart. Verify the actual ordering bound
before relying on this window.

A direct status call without reader bookkeeping allowed later review in a
counter-mismatch simulation. With [reader-stamped frames](../tests/test_hil_recovery_boundaries.py#L74),
each one-counter mismatch faulted, prevented credit and blocked review after
restart. Preserve reader delivery tracking when testing these callbacks.

## Local cost and evidence

In one Windows run, [checkpoint timing](../tests/test_hil_recovery_boundaries.py#L195)
from the first status through the following mock dispatch included five
resume saves in each case. One receipt took 30.14 ms overall and 5.54 ms in
saves. A buffered duplicate took 32.52 ms overall and 5.17 ms in saves.
Overall time includes test callbacks and file reads. These individual
samples cannot establish throughput or Pi latency.

The [96-recording history profile](../tests/test_stream_history_responsiveness.py)
delivered 16/16 synthetic frames during a 156 ms dirty lookup and 288/288
during a deliberately slowed 3.13 s lookup. Peak Qt heartbeat gaps were
6.51 and 7.14 ms. Measure checkpoint writes and [identity checks](../FreeRTOS-interface/CalibrationHistoryLookup.py#L186)
on the Pi before making timing claims.

- All 53 original HIL cases passed unmasked on the merged source before
  editing regressions. Twelve prior strict markers were retired.
- The 24 focused suites yielded 607 passes, three strict expected failures
  and nine Qt deprecation warnings. Only the two demonstrated R1 outcomes
  and the demonstrated R2 outcome have strict markers with named exceptions.
- A separate run of the HIL tooling and pressure suites passed all 175 tests.
- The Debug gate passed 609 host tests, zero ignored. The Production build
  uses 330,352 of 393,216 flash bytes, leaving 62,864 free. The reliability
  changes add 896 bytes over the prior HIL build. These host probes add zero.
  Linked RAM with reservations is 101,320 of 131,072 bytes. Existing warnings
  cover two C++17 extensions and one unused crash-test function.
- The tracked binary matches the final Debug output. Relative to `ff5e059b`
  only offsets 325817, 325820 and 325823 changed in the embedded time
  (`18:25:52` to `19:20:57` on Dec 19 2026). Final SHA-256
  `ee1af1d050d4d14a7bd71c694e288e3114628fc242ca119023ea6f14c6ee962d`.
- Actual scheduling, ACK ordering, actuator cancellation, valve closure,
  pressure response, stack and watchdog margins, physical delivery and the
  three recorded timing peaks remain outside this offline verification.

## Reproduction

Run from the HIL worktree. The first command exposes all three failures
on the integrated revision. After correction require all 68 cases to pass
unmasked, then retire the corresponding strict markers and rerun normally.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--tb=short','--show-capture=no','--runxfail','tests/test_hil_recovery_boundaries.py','tests/test_hil_reliability.py','tests/test_hil_experiment_recovery.py','tests/test_hil_tracked_array.py','tests/test_hil_integration.py')
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
```

For local rollback revert the verification commit with its matching binary.
Only to isolate the earlier integration, revert merge `8fa0607b` separately
with mainline parent 1. Preserve checkpoint and conflict evidence. No device
restoration is needed for these local checks.

## Reliability handoff

Continue on `codex/tmc2208-production-reliability` from `ff5e059b`. Keep M9
acceptance open. Use `codex/python-hil-framework` as a read-only reference.
Port the [new cases](../tests/test_hil_recovery_boundaries.py) to your checkout
and reproduce R1 and R2 without expected-failure masking. Keep the eleven
prior corrections. Work offline with disposable data in separate commits.

1. For R1, preserve known acceptance across Clear including accepted and
   duplicate ACKs and gap repair. Distinguish an unacknowledged send.
   Verify the controller, stale and late callbacks, timeout, genuine new
   sessions and normal recovery. Prevent sequence reuse.
2. For R2, determine what evidence or policy can safely gate review after
   total failure to record a late contradiction. Include the healthy storage
   control, a valid lone partial, both result orders, restart and explicit
   review. Explain compatibility and rollback before changing durable formats.
   If a policy decision is needed, report the trade-off explicitly.
3. Establish whether an older contradiction can arrive after another verified
   dispense. Document the ordering guarantee or propose a bounded correction.
   Report tests, commit IDs and remaining bench work. Leave HIL integration
   and timing instrumentation to the HIL task. No Pi, hardware, push, release
   or protocol change.
