# Pickup and return after an interruption

**If Review Rack is visible, do not Home or try the transfer again.**
The application has lost confirmation of head location, safe withdrawal or
both. The displayed slot assignment is the last inventory information.
The controller can report completion of a gripper command without detecting
whether a head is present.

## Operator procedure

1. Stop and keep clear of the machine. Follow the existing machine fault and
   emergency procedures. Resolve communication and Clear Queue as appropriate.
   Wait for a confirmed stop and an idle queue. Do not use Resume to retry a
   failed transfer. If machine recovery asks for Home, resolve the rack first.
2. Have the head, gripper and clearance checked under the approved physical
   recovery procedure. Use **Review Rack** in the rack panel to identify the
   original slot and head. **Cancel** leaves the block in place. If the head
   may still be engaged, the assignment is uncertain, or an approved procedure
   is unavailable, stop and contact support. This document does not authorize
   manual extraction or machine movement.
3. Only confirm **Yes** after verifying the correct head is back in its
   original slot, the gripper is empty and clear, and the path for Home is
   clear. Review rechecks the same idle connection and outstanding record.
   It requests no motion. Check the assignments again, especially if the app
   was restarted. Review does not invent a missing head or reassign stock.
4. Complete any required machine recovery, perform a fresh Home and reconfirm
   the slots. Deliberately request any new transfer. Plate recovery and
   interrupted dispense review remain separate. This procedure cannot award
   well credit or resume a print.

A normal Pause on an admitted route can still be resumed deliberately. A new
Load or Unload never requests Resume. Cancelling or interrupting the idle
gripper confirmation during a transfer blocks continuation. The first
gripper action may already have been sent when that dialog appears.

## Software contract

Load, Unload, calibration chip dropoff and the pickup/imager/return sequence
share the same checks. The app verifies the slot, head, motion reference,
idle transport and queue, then stages all dependent commands. The normal
pickup approach, seat and withdrawal use X offsets +9000, 0 and +3000.
Return uses +3000, 0 and +9000, followed by Close. A refused step prevents
publication of the entire staged route. Fix the reported problem before
making a new request.

The controller methods return a boolean indicating admission. Completion
requires the same session, head, slot, ordered command callbacks and, on
the production transport, fresh idle and post-drain position confirmation.
The Close or Open callback transfers inventory only once. It does not finish
the withdrawal. A potentially transmitted failure fences the remainder
and requests a guarded stop and Clear when the existing recovery state
allows. Clear, faults and disconnect retain their own recovery paths.
No automatic withdrawal, gripper compensation, Home, park or retry is added.

A physical application creates `rack-transfer.pending` exclusively under
the authorized machine's external `metadata_root` before releasing commands.
The record contains a transfer ID, original slot, head identity and transport
session. It survives interruption and is removed on verified completion or
explicit review. Missing storage prevents starting a transfer. Preserve the
record and machine folder for support if the record cannot be read, written
or matched. Never edit or delete it to unlock the app. The no-hardware
simulator uses an in-memory hold. Offline fake serial tests supply a
disposable, absolute metadata directory.

## Verification and rollback

Run the focused Windows checks from the independent worktree environment.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_rack_transfers.py','tests/test_controller_print_guards.py','tests/test_array_pause_dispatch.py','tests/test_array_positioning.py','tests/test_rack_calibration_ui_workflow.py')
```

The automated checks exercise the host with simulated positions and fake
serial responses. They do not verify seating, mechanical capture, clearance,
liquid delivery or the timing of a physical stop. Before powered use, the
owner must review the physical recovery procedure and the HIL team must
independently verify the host behavior. A subsequent authorized attended
check should verify correct seating, pickup, park and return to the same slot.

For rollback, stop use and resolve outstanding rack uncertainty under the
review procedure before reverting the application commit. Older builds do
not enforce this record. Preserve the evidence and keep the machine out of
service if review cannot be completed. No firmware rollback is involved.
