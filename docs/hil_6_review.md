# HIL-6A and HIL-6B independent review

> **Historical record.** The eleven original findings now pass their offline
> checks. See [HIL-6C.1](hil_6c1_verification.md) for current results and the
> [updated reliability handoff](hil_6c1_verification.md#reliability-handoff).

**Hold M9 recovery and interruption acceptance.** The original recovery fix
passes its reproducer. Two other ways of crediting contradictory dispense
evidence remain. Give B1 and B2 to the recovery owner first, then B3–B5 to
the transport owners and A1–A2 to the regulator owner. The pressure timing
question remains open independently.

This offline review follows the M1–4.5 pressure and M5–6 command paths from
`4e4f428a` through M8 `fc8c9b5c`. HIL base `82c4fa75` has identical
`firmware/Core` and `FreeRTOS-interface` trees to M8. Line numbers below
refer to that base unless marked. The direct Resume, Clear timeout fallback
and HELLO counter reset already existed before these milestones. The findings
describe behavior in the combined system irrespective of when it originated.

No changes to deployed hardware, protocols, production sources or the other
worktree. This review used no live MCU. It cannot establish physical movement,
delivered volume, stack margins under load or the frequency of these faults.

**HIL-6C update.** The [integrated review](hil_6c_review.md) confirms the
original HIL-5B fix and retires its strict marker. See the [reliability
handoff](hil_6_handoff.md) for the remaining work.

## HIL-6B · Recovery handoff

The [new regressions](../tests/test_hil_reliability.py) exercise application
code with a mock port, injected status callbacks and disposable experiments.
B1–B4 reproduced on M8 and on separate app snapshots `8f91307c` and `e9e26778`.
B5 is a firmware source trace.

### B1 · High · Host sends the next dispense despite a buffered contradiction

Queue two reader callbacks for the same session and sequence before processing
either. The first reports all 10 pairs complete with matching retirement and
all four counters at the command. The second reports six pairs cancelled.
The first saves 10 and releases the pending receipt. The backlog delays
transmission, but the second callback has no pending command to compare.
After both callbacks the mock port receives the next well's `DISPENSE`.
Identical duplicates and an old-session result correctly leave one credit.

See [Machine_FreeRTOS.py](../FreeRTOS-interface/Machine_FreeRTOS.py#L7310)
at 7310–7401, 4796–4809 and 8672–8685. On `8f91307c` the pending reference
is released at 7417. The [original case](hil_5_recovery.md) reports the
first completion **before** retirement.

**Acceptance.** Retain the binding and receipt through the reader backlog.
Compare by session and sequence even across retirement. Quarantine conflicts
before dispatch or treating credit as settled. Verify restart and exports
retain the dispute. Define how later contradictions are handled after dispatch.
Do not guess delivered volume or automatically repeat a dispense.

### B2 · High · A failed first write leaves six pairs reviewable

Report six cancelled pairs before retirement, then ten complete. Inject
`ENOSPC` solely at `os.open(O_CREAT)` for `execution_resume.conflict.json`.
On `8f91307c` the write is attempted once and fails before the file exists.
The live host stops. Reopen the unchanged checkpoint in a fresh model and
approve review. A second reload shows six credited, four remaining and one
review. The independent replay rejects the two receipts. On M8 there is no
stage attempt and the same credit is possible.

Trace on `8f91307c` through `Machine_FreeRTOS.py` around 7342,
`Model.py:15919` and `ExecutionResumeStore.py:732–773`. A restart cannot
distinguish a failed create from no attempted write using the missing file.

**Acceptance.** Keep partial results durably unresolved until independently
confirmed, or provide equivalent durable evidence before allowing review.
Test both receipt orders with a successful write, failure before creation,
short write, failed replace and restart at each boundary. Block conflicting
review, credit and further dispatch. Preserve valid one-time partial review.

### B3 · High · Direct Resume bypasses synchronization

[Controller.resume_commands](../FreeRTOS-interface/Controller.py#L4432)
calls [Machine.resume_commands](../FreeRTOS-interface/Machine_FreeRTOS.py#L8766).
Sequence zero goes directly to the sender at 8014 and bypasses
the queue checks at 8687. Each of five cases emitted a `RESUME` frame and
updated the model. They cover HELLO_ACK before idle status, a reader backlog,
failed reader delivery, a transport fault requiring disconnect and pending
CLEAR. Firmware also checks Resume. The observed result is a host write.

**Acceptance.** Check synchronization, fault and clear state on the direct
path, preserve protective pause and stop, and update the model only after
an accepted request. Retain deliberate resume and pause-watermark behavior.

### B4 · High · Lost Clear releases work while the controller says uncertain

Accept WAIT 1 and 2. Lose CLEAR and expire both deadlines while status still
shows current 1, accepted 2, retired and completed 0, depth 1. With no separate
XY or regulator fault, the [timeout fallback](../FreeRTOS-interface/Machine_FreeRTOS.py#L7859)
restarts dispatch. The [controller](../FreeRTOS-interface/Controller.py#L4865)
keeps the clear uncertain and preserves its model, yet the machine sends WAIT
3. This exercises the machine API without depending on a particular UI action.

**Acceptance.** Keep ordinary work blocked until a confirmed settled state
or verified recovery. Test late ACK, stale status, retry and reconnect.
Preserve the stronger home and fault requirements after a regulator or XY fault.

### B5 · High priority to verify · HELLO can discard pause with old work pending

[HELLO](../firmware/Core/Src/Orchestrator.cpp#L311) resets command counters,
replaces the in-flight record and rebuilds pause from fault latches. It does
not drain the normal queue. The task's session reset at 1609–1615 handles
vacuum and gripper refresh. The loop at 1854–1893 can then dequeue ordinary
work without a deliberate resume. Separately, [depth](../firmware/Core/Inc/Orchestrator.h#L257)
counts waiting messages only. With one old command executing, check whether
[status](../firmware/Core/Src/Comm.cpp#L612) can advertise the zero frontier
that [releases host dispatch](../FreeRTOS-interface/Machine_FreeRTOS.py#L7838).

**Acceptance.** Exercise HELLO while paused with a queued ordinary command,
during a single active WAIT, on repeated handshakes and with a latched fault.
Prove the old session is settled or isolated before advertising idle or
executing anything under the new session. Include scheduler and ACK ordering.
Tracked dispenses have additional session checks. This trace does not establish
that an old tracked pulse fires.

## HIL-6A · Pressure handoff

Reviewed sensor validity, vent boundaries, startup, return and vacuum,
stepper and home cancellation, regulator pause, pulse readiness and spacing,
timer completion, tracked outcomes and qualification counters. The portable
checks below exercise policy code. Task ordering is inferred from source.

### A1 · High · Resume erases an unfinished pressure return

After a successful automatic home but before fresh pressure readiness,
[pause](../firmware/Core/Src/Orchestrator.cpp#L1150) captures active ports.
[The regulator](../firmware/Core/Src/PressureRegulator.cpp#L567) holds its
monitor. Resume calls `start()`, which calls `_response.begin` at 554 and
resets the [monitor](../firmware/Core/Inc/PressureResponsePolicy.h#L175).
This also clears the repeat-home guard used at 887.

To replay, begin a return, take valid samples 100 raw counts from target,
accumulate 1,000 steps and stop 5 ms short of each limit. Hold, then compare
continued observation with a new `begin`. On both ports the held monitor
kept `awaitingReturn`, travel and 4,995 ms print or 3,995 ms refuel. After
5 more active ms it timed out. The restarted monitor lost all three and
did not time out. The [host test](../firmware/tests_host/tests/test_pressure_pulse_freshness.cpp#L300)
pins the held behavior. The production task call chain needs its own test.

**Acceptance.** Separate cold start from transport resume. Requalify fresh
samples, exclude paused time and preserve outstanding active time, travel and
repeat-home protection. Test both ports, repeated pauses and a real second
limit before readiness in simulation.

### A2 · Medium priority to verify · Cancelling mid-home may look like a second limit

With an active automatic step-limit or inner-limit home and an open vent,
[cancellation](../firmware/Core/Src/PressureRegulator.cpp#L1078) saves the
origin and closes the valve. At 853–864, active and homing still set
`awaitingReturn`. The [restart](../firmware/Core/Src/Orchestrator.cpp#L1671)
runs before normal regulator start. The same origin at 1101–1119 meets the
`RepeatedHome` check at 887–896. Policy replay confirms the flag, while the
full cancellation interleaving and fault outcome need a task-level test.

**Acceptance.** Distinguish an interrupted retry from a second independent
limit. Exercise pause before venting, during venting and after closure on
both ports. Keep the valve closed during pause, inhibit pulses until fresh
readiness and retain the fault on a genuine repeated limit.

### Peak timing and resource limits

The [portable tests](../firmware/tests_host/tests/test_pressure_pulse_freshness.cpp#L300)
also reject a failed reading at vent closure across tick wrap and require
three good conversions to unblock the return. A synthetic 400-start run
at 20 Hz crosses timer wrap. Three consecutive gaps of 26.019, 94.981 and
30.019 ms among otherwise 25 ms gaps reproduce the three HIL-4 peaks.
Only one adjacent gap exceeds 50 ms. Its two neighboring sums give 121 ms
print and 125 ms refuel. The peaks can share a cause. This reconstruction
does not locate the delay or reproduce the full measured distribution.

Keep the [peak attribution experiment](hil_5_diagnostics.md#smallest-useful-instrumentation-experiment)
open. Compare a bounded record around the worst gap with an independent
trace under representative traffic. Recheck actual task stack margins,
watchdog behavior and flash headroom on the combined candidate. Preserve
all existing tests and the [M9 qualification requirements](hil_5d_qualification.md).

## Reproduction and disposition

Run in the HIL worktree with the application revision under review.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--tb=short','--runxfail','--show-capture=no','tests/test_hil_reliability.py','tests/test_hil_tracked_array.py','tests/test_hil_integration.py')
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
```

- The 19 focused Python suites on the HIL base yielded 648 passes and nine
  strict expected failures. Eight are B1–B4 and one is the original HIL-5B case.
- For each newer app revision, separate committed app snapshots were checked
  with the same HIL fixtures and expected-failure handling disabled. All 27
  existing tracked-array and export cases passed, including the original
  conflict. The new suite had three passing controls and eight failures.
  The extra import-path check is excluded from these counts.
- The firmware gate passed 586 tests. The Production image used 329,456 of
  393,216 flash bytes and 101,320 of 131,072 linked RAM bytes including
  reservations. Only four build timestamp bytes changed. Existing warnings
  concern two C++17 extensions and one unused crash-test function.

After the owners' fixes, repeat the unmasked tests, remove each strict marker
when its case passes on the integrated branch and rerun the focused suites.
For local rollback revert this review commit including its tracked binary.
No device action is required.
