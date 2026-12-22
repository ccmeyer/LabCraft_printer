# HIL-9X · Slot 1 pickup, four tracked wells and return

**Windows simulation only. Hold powered rack work.** The application at
`461ecf24` can send a gripper command away from the slot and later issue
four tracked dispenses after a failed pickup. A receipt confirms what the
controller reported about a dispense. It cannot identify the head.

## Rehearsal

The disposable [fixture](../tests/hil_rack.py) starts at modeled Home
with an empty gripper and one confirmed normal Water head in position 1
(index 0). The plate, stock binding, calibration, coordinates, pressure
state, head and volumes are synthetic. The [test](../tests/test_hil_rack_array.py)
issues three separate requests in one session.

1. **Load.** Invoke the slot button. Check Open, approach, seating,
   Close at the slot and withdrawal. Require one inventory change on
   completion of Close, the original slot locked and the matching head
   in the gripper. The experiment must remain unchanged.
2. **Print Array.** Reuse the [Water preset and route preview](hil_9u_array_fixture.md)
   at the actual modeled withdrawal point. Supply the dock decision to
   the controller. Check the plate approach, profile, A1 through D1 at
   ten pairs each and requested 20 Hz, profile disable and park. Repeat
   with Pause at B1. The next well must wait for Resume and fresh status.
   Check each on-disk intent at transmission against the head, well and
   command, then [replay](../tools/qualification/hil/tracked.py) the
   receipt and saved credit. Repeated status must not duplicate credit.
3. **Unload.** Only after park and idle, invoke the same slot button.
   Check plate departure, seating, Open at the slot, withdrawal and
   final Close away from the slot. Require the same head back in slot 1,
   an empty gripper and matching displayed and expected inventory.
   Reopen the saved experiment and compare all four allocations.

The two volume modes exercise separate app behavior. With only applied
imaging calibration, the head estimate stays at its synthetic 20 µL.
With a synthetic predictive calibration the estimate falls to 19.6 µL
(40 × 10 nL). Both save the same four credits. Neither measures delivery.
A separate queued pickup, imager visit and return checks the 14 commands
and completion signal without acquiring an image or printing.

The rack button calls the [controller](../FreeRTOS-interface/Controller.py)
through the [view](../FreeRTOS-interface/View.py). The test uses the
[rack and machine models](../FreeRTOS-interface/Model.py) and the
[application queue](../FreeRTOS-interface/Machine_FreeRTOS.py) with a
fake serial port. It compares whole outgoing frames against an independent
command list. The fixture injects acknowledgments, positions, status and
results in queue order. The reported position at a modeled gripper
completion can differ from the position when its frame left the host.
Saved-target policy decisions are simulated. No firmware handler, real
dialog, physical sensor or actual gripper is exercised. Reader burst and
history checks remain in [HIL-9T](hil_9t_four_wells.md).

## Baseline and acceptance

Run in the [isolated Windows environment](windows_worktrees.md).
The strict run is intended to fail on the uncorrected app.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--runxfail', '--tb=short',
    'tests/test_hil_rack_array.py', 'tests/test_hil_rack_interruptions.py'
)
```

Eleven cases passed on the baseline, including the five normal workflows,
manual readiness checks, prompt disconnect and overlapping requests.
The [interruption tests](../tests/test_hil_rack_interruptions.py)
also reproduced 28 failures across these groups.

| Cases | Required behavior |
| ---: | --- |
| 10 | Stop on a refused entry, seat, gripper request or withdrawal in either direction. No dependent commands may leak from the queue. |
| 4 | Block a separate print after denied rack authorization, an out-of-bounds approach, refused seating or failed withdrawal. All four cases transmitted four dispenses on the baseline. |
| 6 | Hold further work at the seat after Clear during pickup or return. Cover gripper completion before Clear, first seen after its acknowledgment and cancellation. Queue idle alone cannot establish clearance. |
| 1 | A delayed Close must never assign a replacement head. |
| 5 | Refuse an empty slot, missing Home, pending Clear, failed sequence construction or refused camera move without false success or later transmission. |
| 2 | Interrupting gripper confirmation with Clear or refusing Resume must leave no work for a later pump or Resume. |

The default suite marks only the reproduced `TransferViolation` exceptions
as strict expected failures. An unexpected pass or a different exception
fails that suite. Review the reliability correction independently against
the same inputs with `--runxfail`. Require all 39 cases to pass and remove
the marks on integration. Review any changed fixture setup or route
against the actual app. Keep the recovery and restart tests for the
corrected application separate. Agree on operator reconciliation of
uncertain possession and clearance before considering physical use.

This adds no Pi entry point, hardware approval or [D04/D05](hil_9s_tracked_resources.md)
credit. The future loaded fixture, handling, travel, recorder and resource
checks still need review. Revert the HIL-9X commit with its matching
Production build to undo the offline changes. No printer rollback is needed.
