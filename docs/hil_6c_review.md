# HIL-6C experiment management and recovery

> **Historical record.** The eleven original findings now pass their offline
> checks. See [HIL-6C.1](hil_6c1_verification.md) for current results and the
> [updated reliability handoff](hil_6c1_verification.md#reliability-handoff).

**Keep M9 recovery acceptance on hold.** The [original HIL-5B case](hil_5_recovery.md)
passed on the integrated application. Four new cases reproduced offline.
C1 can authorize a repeat allocation. C2 can persist a revision that cannot
be reopened. C3 can reuse a stale measurement. C4 can finalize a mixed
folder. The [HIL-6A and HIL-6B issues](hil_6_review.md) are separate.

## Scope and evidence

HIL merge `3ecda419` integrates `8f91307c` and `e9e26778` on top of
`cf399a80`. The application tree matches `e9e26778`. Review covered the
M2 calibration context, measurement history, stopped-pass changes and
rollback, plus M7 editable copies, plate identity, recovery and export.

The [new tests](../tests/test_hil_experiment_recovery.py) use temporary
experiments, fresh app models, Qt and simulated inputs. The editor calls
the controller for handoff and review. The model validates the saved plan,
rack and checkpoint before preparing a pass. C1 stops at the durable intent,
before the machine queue and firmware handler. The history test intercepts
process start before acquisition. No physical behavior was measured.

### C1 · High · An incomplete backup can repeat the first allocation

1. Begin an ACTIVE plan. Save six completed pairs for the first ten-pair
   command before review. Its progress file still says zero added.
2. Open a copy lacking only `execution_resume.json`. The original stays
   blocked. The copy reports `ready_to_start` and ten outstanding.
3. Explicit activation creates a new checkpoint and session. With the saved
   head, the plate projection and print preflight pass. The model saves a new
   ten-pair intent for that well. No command was sent.

[Loader lines 142–153](../FreeRTOS-interface/AuthoritativeExecutionLoad.py#L142)
treat zero added as sufficient evidence of a fresh start.
[Checkpoint creation](../FreeRTOS-interface/Model.py#L15837) then replaces
the lost history with a new session. The test simulates an incomplete
restore. It does not establish that an ordinary crash deletes this file.

**Acceptance.** When prior dispatch cannot be excluded, prohibit activation,
new checkpoint creation and suggested reprint counts. Distinguish a proven
fresh start from an active run with missing evidence. Keep untouched PREPARED
plans startable and test legitimate activation after calibration. Preserve
the incomplete folder for investigation. Do not infer how much was delivered.

### C2 · High · Failed calibration can hide damage to a prior revision

Start with a completed well, review a 10 to 20 nL change and interrupt export.
In the same window truncate an older immutable revision in the disposable
fixture. [Rollback](../FreeRTOS-interface/Model.py#L18226) restores the
old cached bundle but adopts fresh file identities without verifying that
the historical files still match it. Retrying the same review creates a
boundary and changes the saved plan. A fresh model rejects the resulting
history. An export error alone rolls back cleanly and retry succeeds once.

**Acceptance.** Validate the restored files against the saved predecessor,
including historical revisions and files outside the rollback set. On
mismatch invalidate the cache and block retry and printing until resolved.
Do not rewrite old history. Exercise damage, missing and replaced revisions,
failed restoration and ordinary retry. Keep full validation off the normal
successful calibration path where possible.

### C3 · Medium · History can change after the worker checks it

Build a prior from two valid runs. Delay the second Qt poll until the
background recheck finishes, then corrupt one source `result.json`.
A fresh scan rejects the old recommendation. Deliver the pending callback.
The simulated start still receives both original run IDs.
[HistoryJob](../FreeRTOS-interface/CalibrationHistoryLookup.py#L181)
checks store state and configuration at delivery. The observed recordings
were last checked on the worker. The [stream callback](../FreeRTOS-interface/CalibrationClasses/Model.py#L12603)
can therefore accept a result during this interval.

**Acceptance.** Invalidate the pending recommendation if a contributing
recording changes before consumption. Cover damage, repair, switching
experiments and cancellation. Reject stale derived publication as well.
Preserve Qt responsiveness and the current serial silence threshold. Test
an unchanged history as a positive control.

### C4 · Medium · Orphan conflict files escape draft protection

Place an incomplete `execution_resume.conflict.json` beside a saved draft
without a main checkpoint or plan. [Artifact classification](../FreeRTOS-interface/ExecutionArtifactPolicy.py#L35)
omits this file. [The unrun-design guard](../FreeRTOS-interface/Model.py#L14335)
uses the same list. The draft is eligible for progress reset and finalization
publishes a plan beside the orphan. Reopening then fails validation.
The same partial bytes under `execution_resume.json` block publication.

**Acceptance.** Treat an orphan stage as execution evidence at every
classification, edit, reset and finalization entry point. Reject before
mutating the folder or replacing a live plate. Preserve the file. Keep
ordinary fresh drafts and legitimate editable copies independent.

## Restart and isolation checks

- The integrated 10-then-6 pre-retirement conflict persists both observations,
  refuses approval and saves no credit. Its strict marker was retired.
- Six file snapshots simulate stopping immediately after each calibration
  write. After calibration records, immutable revision, current plan or
  progress, an incomplete combination blocks activation. After checkpoint
  or export, activation preserves the completed well and its 10 nL estimate,
  retains the suspect flag and regenerates matching CSV exports.
- A crash between review writes, explicit reapproval, a replacement head
  and a 20 nL calibration preserve six original 10 nL pairs and leave two
  new pairs. Closing a fresh editable copy retains no progress, history
  or calibration references. The source is byte-for-byte unchanged.
- The earlier deadline, conflicting receipt and reconnect findings remain
  in [the separate review](hil_6_review.md). This stage does not establish
  hardware timing, pressure readiness or physical liquid volume.

## Verification on the integrated application

The 18 focused Python suites produced 343 passes and 12 strict expected
failures, four here and eight in HIL-6B. The original HIL-5B case passed.
There were 34 Qt deprecation warnings for `invalidateFilter`.

In one Windows profile of 96 recordings, the worker lookup took 100 ms
with a maximum 6.3 ms Qt heartbeat gap. During a deliberately delayed
3.11 s worker lookup the largest gap was 7.1 ms and all 286 synthetic
frames reached the handler. These measurements describe a local run.
Pi timing and C3's stale result window still need separate verification.

The firmware gate passed 586 host tests. The image used 329,456 bytes
with 63,760 flash bytes free. Only five embedded timestamp bytes changed.
Two C++17 extension warnings and one unused crash-test function remain.

## Reproduce and hand off

Run from the HIL worktree. The first command should expose four failures
and eleven passing cases on the reviewed application. The expected failures
are strict and limited to the specific evidence of each defect.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--tb=short','--show-capture=no','--runxfail','tests/test_hil_experiment_recovery.py')
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_experiment_recovery.py','tests/test_hil_tracked_array.py','tests/test_hil_reliability.py','tests/test_hil_integration.py','tests/test_dispense_receipt_conflict.py')
```

The reliability task owns production corrections. Use the [handoff prompt](hil_6_handoff.md).
Reproduce each case on the target app, then run the unmasked checks on
the integrated correction before retiring its marker. Keep the pressure
timing investigation separate.

Revert the HIL-6C review commit with its matching binary for local rollback.
The integration merge is independent. No printer restoration is required.
