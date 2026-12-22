# HIL-9T · Four-well offline rehearsal

**Status.** Windows simulation only. No Pi action, instrumented image
change, new operator permission, parent pin or physical qualification.
The [batching assessment](hil_9s_tracked_resources.md) still applies.
The app can transmit the next well while paused. Resolve this before a
powered tracked array.

## Run the rehearsal

From the isolated Windows worktree use the normal test wrapper.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_four_wells.py')
```

The [sequence](../tools/qualification/hil/array_observer.py) has no serial
opener. The [Windows peer](../tests/test_hil_four_wells.py) runs a disposable
four-well projection through the real Controller, Machine command queue,
SerialReader, Qt callbacks, intent writer and progress store. Coordinates,
rack and head inputs, device identity, motion, status and pressure bytes
are synthetic. It enters at the Controller's array context after checking
the saved projection and print pass. It does not drive the Print Array
dialog, negotiate a real connection, validate a real deck or complete
physical parking. A completed experiment is reopened for inspection
without trying to start an empty pass.

The worker uses an isolated copy of 96 generated calibration records.
It looks up prior data at idle and during the first well, repeats, cancels
a lookup and refreshes the isolated index. A Qt timer observes callback
latency. Worker completion is timed separately so an already finished
lookup waiting for a UI callback cannot alone establish busy overlap.
The tests exercise stale owner rejection. No settings or acquisition are
applied. Real imaging remains G07.

## Evidence checks

- [Array replay](../tools/qualification/hil/array_replay.py) reconstructs
  the original bounded reads and matches generation, frame order, backlog
  and delivery clocks. It checks the 2.5 s silence threshold, alternating
  status, real XY command bytes and reported XYZ, the initial 200 ms WAIT,
  ordered queue ACKs, one tracked ten-pair command per well at requested
  20 Hz and one explicit Pause/Resume. The fixture uses a fixed height.
  Other routes need a reviewed expected motion list.
- Every dispense requires an independent pre-TX checkpoint, correct session
  and sequence, the matching plan, well, stock, head and calibration,
  all four retirement counters and consistent raw 0x59 receipts. Reuse
  [Dispatch](../tools/qualification/hil/tracked.py) to compare one credit
  against a successful save. Reject any further work before save, unread
  contradictions, duplicate credits or a differing reopened checkpoint.
  Keep per-well timestamps, save duration and next dispense delay.
- The same observations run through the common app checks with or without
  [resource replay](../tools/qualification/hil/array_resources.py).
  Only the additional offline Pressure v5 path expects three recorder
  generations and four trains in generation two. Require a matching boot
  and run IDs, matching status totals, 40 starts per valve, 76 adjacent
  and 36 same-valve intervals per valve, 25/50 ms minima and zero peak
  windows. Check sample, shutdown, arm, update and log integrity. Apply
  the quarter-free stack requirement and keep heap and timing reviews
  separate. Preserve all earlier public reader and campaign rules.
- Synthetic times are useful for order and failure tests. Neither the
  print speed nor the simulated task margins qualify a device. A task in
  a scan may have been idle. Ended tasks, active paths, physical STEP and
  valve timing, physical position and liquid delivery remain unverified.

## Pause handoff for reliability

Reproduce `test_completion_arrives_during_pause` with the command above.
The expected failure is reached only after the simulator has observed
both early writes and the independent checker has refused them. The
in-flight case, where Resume precedes completion, passes but leaves the
between-well check open.

| Step | Observed on the fake serial port |
| --- | --- |
| A1 | XY 41, WAIT 42, DISPENSE 43, both status chunks, one durable credit |
| B1 | XY 44, DISPENSE 45 and accepted ACKs |
| Pause | Normal Controller Pause sent. The model reports paused. |
| B1 completion | Two matching ten-pair results arrive with transport paused and current, accepted, completed and retired all 45. The 191 and 205 byte frames arrive as one burst. The first read leaves 68 bytes buffered and 137 still in the port. |
| Before any Resume | The app credits B1 and sends **XY 46 and DISPENSE 47 for C1**. Replay raises `PauseViolation`. |

This order represents the previous command retiring before the app learns
of its completion. It establishes host transmission. Whether an MCU would
execute those queued commands during Pause is a separate question.

**Requested reliability work.** Investigate the completion to lookahead
path in [Controller](../FreeRTOS-interface/Controller.py)
(`pause_commands`, `_handle_array_well_complete`, `_fill_array_lookahead`)
and the [Machine](../FreeRTOS-interface/Machine_FreeRTOS.py) send queue.
Preserve retirement and exactly one durable credit for already completed
work. Keep the next move and dispense off the wire until deliberate Resume
and verified release. Cover Pause before and after the final receipt,
split reads, repeated status, failed Pause or Resume, Stop After Well,
Clear, disconnect and faults. Verify no duplicate prefix and no stranded
lookahead after a valid Resume. Keep the fix focused and offline. Hand it
back for independent HIL verification. Do not change the HIL expectation.

## Next boundary

Verify the fix against this trace, then review the real fixture, route,
status traffic and safe command inventory before proposing D04. Use an
approved surrogate only if it passes normal preflight. Leave acceptance
of D05 paths, F03/F04 and any physical operation separate. To roll back
the offline change revert the HIL-9T commit including its same-build
Production binary. No printer-side rollback is needed.
