# Pickup and return after an interruption

**If the head or clearance is unverified, stop and follow the operator
procedure below.** The controller can report completion of a gripper
command without detecting whether a head is present.

## Reading the rack display

- An empty gripper or a loaded stock describes the app's inventory. The
  slot number identifies the original slot. A displayed volume is the
  recorded value. None of these readings confirms physical clearance.
- During pickup or return, wait for the transfer to finish. The slot can
  change before the gripper has withdrawn. A transfer in progress can
  still be paused or interrupted.
- If inspection is required, use **Review Rack** as described below.
  **Home required** means the inspection was accepted and a deliberate
  Home is still needed. **Contents unverified** requires a separate
  **Return to original slot** after Home. Check any other slots listed
  with the same head ID.

## When Load or Unload is refused before motion

**Head Transfer Blocked** reports the first failed check. For a manual
request refused before the route enters the queue, the operator session's
`app.log` records the action, slot and reason. A partial update can occur
between two reads of a valid printer message even when the last report
showed idle. The app discards that request. After a fresh complete update,
check the rack and clearance again before deliberately selecting **Load**
or **Unload**. If updates stay stale or the printer stays busy, investigate
the connection or active work. If movement began or **Review Rack** is
visible, follow the interruption procedure below.

## Operator procedure

1. Stop and keep clear of the machine. Follow the existing machine fault and
   emergency procedures. Resolve communication and Clear Queue as appropriate.
   Wait for a confirmed stop. Never use Resume to retry a failed transfer.
2. Check the head and the whole gripper against the rack. If either remains
   engaged or the location is uncertain, cancel and use the approved physical
   recovery procedure or contact support. Do not Home. The proposed +X
   disengagement requires separate approval and physical validation. This
   document does not authorize reaching inside or manual extraction.
3. Once physically clear, complete any required Clear or regulator recovery.
   If gantry recovery asks for Home, inspect the rack first. When safe,
   enable motors, wait for the idle connection and choose **Review Rack**.
   Verify the displayed head, original slot and clearance for the full Home
   path. Choose **In slot** for an empty gripper with the head back in its
   slot, or **Securely held** for the identified head in the gripper with
   the original slot empty. Cancel if unsure. Review requests no motion.
4. With everyone clear, deliberately select **Home**. Wait for verified
   completion. A changed connection, another command, interruption or failed
   Home may require another inspection. Do not repeat an uncertain transfer.
5. If the gripper is empty, check the rack before reconfirming slots. If
   the original load is still known in this session, the head may stay in
   the gripper with its existing assignment and volume. Check both before
   use. Normal Unload remains available.
6. **Contents unverified** means the physical inspection allowed Home but
   the app cannot establish what liquid remains. This always applies to a
   loaded recovery after an app restart, even with the same saved plan and
   head ID. Recheck the head, clear route and empty original slot. Choose
   **Return to original slot** and confirm the separate move only if sure.
   Cancel if unsure. Wait for withdrawal. A second interruption requires
   another inspection and Home. No return starts automatically.
7. After this return, all slots need confirmation again. Check the actual
   locations against the original experiment and correct conflicting
   assignments, including other slots listed for the same ID. Verify the
   stock and remaining volume before use. A saved droplet size cannot tell
   you how much is left. No recovery action credits a well or resumes printing.

**Motor controls.** During a rack hold, disabling motors requests only motor
disable. It does not send the usual additional gripper-off command. Neither
the button state nor a completed gripper pulse proves grip retention, drive
isolation or physical clearance. Normal disconnect requests controller
shutdown, which can turn the gripper off. Account for a held head before
routine disconnect, reset or power changes. Never delay an emergency stop.
Verify physical conditions again after an interruption.

A normal Pause on an admitted route can still be resumed deliberately. A new
Load or Unload never requests Resume. Cancelling or interrupting the idle
gripper confirmation during a transfer blocks continuation. The first
gripper action may already have been sent when that dialog appears.

## Software contract

`Controller.get_rack_status()` reports the current transfer, review step
or inventory for the rack display. Read it again after a state change.
It grants no permission to act. The controller still checks the machine
and the review before and after return confirmation.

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
session. It survives interruption. An inspection is single-use and never
restored from storage. The record remains until an ordinary verified
transfer or the reviewed Home completes, including the separate verified
return if a held head's contents are unverified. Only the original live
transfer can preserve a loaded assignment. The app checks the transfer
record, machine connection, rack, slot, head, experiment, plan, stock and
unchanged volume, and checks for another slot with that ID. Reloading a
plan cannot recreate that evidence. The return does not assign stock or
estimate volume. Missing storage prevents starting a transfer. Preserve
the record and machine folder for support if the record cannot be read, written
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
check should verify grip retention and clearance through loaded Home,
correct seating, pickup, park and return to the same slot. Software tests
do not authorize inducing a jam or manual movement.

For rollback, stop use and resolve outstanding rack uncertainty under the
review procedure before reverting the application commit. Earlier builds
may trust a reloaded ID or ignore the record. Preserve the evidence and keep the machine out of
service if review cannot be completed. No firmware rollback is involved.
