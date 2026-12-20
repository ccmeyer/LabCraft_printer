# HIL-5B recovery handoff

## Open release blocker for the reliability task

**Contradictory results can leave the first count eligible for credit after restart.**
Please preserve the conflict through recovery and block review, automatic credit
and further dispensing against that unresolved intent. Keep the original
observations for investigation. Do not infer which count is correct.

Originally reproduced offline on `codex/python-hil-framework` after HIL-5A (`891f436f`,
application through M7A `d54e72e0`). Verify on the current reliability branch
before changing it. The HIL worktree contains the regression and no application
fix. This is a synthetic fault. It does not show that this sequence has ever
occurred on hardware.

**Confirmed through M8.** The same reproducer failed on HIL merge
`5d7a85f0` with M7B `08801379` and M8 `fc8c9b5c`. Before approval the
export says `blocked_ambiguous_intent`, yet sets `review_intent` and shows
`state=review`, `credited=0` and `after_review=0` for A1. Explicit approval
then saves ten. Include the exported JSON in the fix verification. For a
conflict require no review offer and no suggested remaining count. The
[HIL-5D check](../tests/test_hil_integration.py) compares both raw results
and rejects this evidence even when the app only retained the first result.

**HIL-6B follow-up.** The original case passed on separate app snapshots
`8f91307c` and `e9e26778`. [Two related cases](hil_6_review.md#hil-6b--recovery-handoff)
still fail. Keep the original strict marker until the fix is integrated.

### Reproduce

Run in the HIL worktree with its own environment. No Pi or printer is involved.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', '--tb=short', '--runxfail', 'tests/test_hil_tracked_array.py::test_conflicting_results_block_recovery')
```

The [array fixture](../tests/test_hil_tracked_array.py) uses the actual
controller, tracked queue, result decoder, experiment storage and restart
loader. Positioning, transport, machine readiness and operator decisions
are simulated. All experiment files are disposable.

1. Queue ten pairs for A1. The synthetic MCU session is 123. The fixture
   observes a WAIT at sequence 41 followed by a tracked DISPENSE at 42.
2. Report a complete boundary with ten starts and ten completions on each
   valve, before retirement. The app saves the receipt and withholds credit.
3. Report a cancelled boundary with six starts and six completions on each
   valve for the same command and session. The app reports a transport fault.
   It credits nothing and sends no second dispense. Independent replay
   rejects the two different receipts.
4. Disconnect and reload the experiment into a fresh model. The first result
   survives in the checkpoint. Review is offered. With a simulated recovered
   machine and explicit confirmation, the app saves **10 added and 0 remaining**.
   Both numbers are unproven. No automatic credit occurred at the fault.

In the normal test run, a strict expected failure is limited to the specific
`ConflictingCredit` exception for this outcome. Other failures still fail the
suite. The command above exposes the failure directly. After a correction,
run it on the integrated code, remove the marker and require a normal pass.
A passing queue check alone cannot close this issue.

### Where to look

- [Machine._observe_dispense_result](../FreeRTOS-interface/Machine_FreeRTOS.py)
  saves the first matching receipt via the command writer. A later mismatch
  raises a live fault. Check the clearing and regulator fault branches too.
- [Controller._queue_next_array_well and handle_transport_fault](../FreeRTOS-interface/Controller.py)
  attach the writer, record the outcome and interrupt the active array.
- [record_dispense_result](../FreeRTOS-interface/ExecutionResumeStore.py)
  preserves the first result and rejects contradictory replacement.
  [review_candidate and reconcile_review](../FreeRTOS-interface/ExecutionRecovery.py)
  evaluate the persisted paired boundary. On the tested revision they lack
  durable evidence of the conflict.
- Check the current recovery dialog, restart loader and export in M7B.
  Keep any durable format change compatible with the project's rollback rules.

### Acceptance checks

- Preserve both observations or an explicit durable conflict associated with
  the original experiment, intent, device session and command. Show the
  uncertainty after disconnect, restart, reload and export. Never resolve
  a conflict by choosing the first, last, larger or smaller count.
- Refuse both the operator review offer and the underlying approval call.
  Prove zero additional credit and no following well dispatch. Exercise
  interruption while recording the conflict and a failed persistence attempt.
- Retain the positive controls. Identical duplicates credit once. A single
  verified 6/10 boundary can be reviewed once after recovery. With the same
  calibration four remain. With a 100 nL target and a change from 10 to
  20 nL per pair, the original six keep their 60 nL estimate and two remain.
  An unmatched valve or an unknown result stays unresolved.

## Integration scope

The [HIL checks](../tools/qualification/hil/tracked.py) compare saved snapshots
for one tracked command under one plan revision. They check the wire results,
stock, well, head, calibration, dispatch identity, observed credit callbacks,
next dispense and saved progress. A separate containment check handles a lost
receipt. Only the application can perform recovery. The replay code has no
command or file-writing path.

The two earlier pressure captures replayed with the original startup pass and
the same three sustained timing flags. Those runs used the historical bench
application. M9 still needs qualification on the exact integrated candidate.
Neither a simulated result nor electrical pulse counts establish liquid delivery.
