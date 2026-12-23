# HIL-10H Water run sheet for LC-001

**Preparation only. Live D04 is closed.** The Water workflow uses a
simulated printer. Do not load, move or power equipment to rehearse the
screen. A screen review cannot grant permission to run a physical test.

## One proposed D04 session with D05 observations

| Item | Agreed setup |
| --- | --- |
| Head | Normal Water printing head in slot 1 with 200 µL reported by the owner. Start with an empty gripper. Exclude the solid calibration head. |
| Calibration | Owner-reported nominal 10 nL per drop, scoped to the D04 experiment. No imaging measurement or delivery accuracy claim. |
| Plate | Empty shallow 384-well plate in its saved LC-001 orientation. Check the physical A1 corner against the calibrated dock. |
| Recipe | Water – droplet. Print at 0.6 psi and 1300 µs, refuel at 0.3 psi and 3000 µs, requested 20 Hz. |
| Array | Ten pairs at each of A1, B1, C1 and D1. Pause during B1, verify its [pending or completed state](hil_10j_water_feedback.md), resume once and verify B1 credit and regulator activity before continuing to C1 and D1. Park and return to slot 1. |
| Expected allocation | 100 nL nominal per well, 400 nL (0.4 µL) total. The calculation excludes handling losses. Verify the actual load again for any future run. |
| D05 | Record five history lookups alongside the array. Review pressure recorder evidence and task coverage separately. Simulated traffic and stack data have no hardware credit. |

### What to confirm at the Pi

For the [attended D04 pilot](hil_10p_water_pilot.md#attended-procedure),
confirm item 1 with the grant in chat, then watch the Pi immediately for
items 2–4. The simulation still practices all four items on screen.

Use one session. Each observation applies to the current step only. All
boxes start unchecked. Closing the dialog, Stop review, lost contact or
timeout prevents continuation. Stop review stops the test workflow. It
cannot stop work already transmitted to a physical machine.

1. **Before connection** check the normal Water head, slot 1 assignment,
   water load, empty gripper, A1 orientation and free travel. A matching
   experiment ID cannot establish what is physically in a head.
2. **First Open** verify the gripper opened fully before pickup advances.
3. **After pickup** confirm a secure hold clear of the rack and a clear
   plate approach. Keep the normal application dock and print checks.
4. **After return** check the original head is seated, the gripper
   is empty and withdrawn and shutdown, venting and reset are safe.

**If engagement, possession or clearance is uncertain, stop for Conary.**
Keep the hold and evidence. Do not command another pickup, release,
withdrawal, park, Home, reset or flash. A process exit, successful Clear,
empty queue or saved progress cannot prove clearance. Follow the
[trained rack procedure](rack_transfer_recovery.md) and the
[session hold rules](hil_10d1_loaded_stop.md). Application Review Rack
does not unlock a HIL session. A physical stop requires the applicable
operator procedure and inspection before recovery.

## Rehearse the screen without hardware

After separate publication approval, use the exact published revision
and run Status, Sync and Validate per [HIL-10G](hil_10g_pi_water.md).
Use a local Wayland desktop under the Pi development account. Specify
the person reviewing the simulation at the printer. The panel is labeled
**Simulation only**. Treat all four observations as practice.

```powershell
.\tools\run_pi_development.ps1 -Action Launch -LaunchMode Water `
    -WaterReviewer $Reviewer -Operator $Reviewer -PiHost $PiHost `
    -SshIdentityFile $Key -LaunchTimeoutSeconds 360 -OutputRoot $LaunchEvidence
```

Follow with Status even after failure. Omitting `-WaterReviewer` selects
the original scripted offscreen control. A named review never falls back
to automatic approval. The separate worker-loss control after a successful
review is always scripted and always runs against the private copy.
The desktop option requires a local Wayland socket. The supervisor keeps
the original private devices, read-only host and isolated network.
The reviewer sees a countdown of up to 29 seconds per prompt within the
existing 30-second worker response limit. The parent continues checking
contact while the worker processes simulated status. A stalled parent
cannot renew expired contact.

## How the record is prepared

[Fixture preparation](../tools/qualification/hil/d04_fixture.py) creates
a fresh disposable experiment. The ordinary application calibration API
saves an effective 10 nL with phase `D04 operator-reported nominal volume`.
Measured volume, measurement ID and imaging run ID stay empty. The head
label `D04-Water-slot-1` identifies the experiment assignment only. No
physical serial number was supplied. The load is a separate observation.
The model starts with unknown volume on reopen. No stored record can
confirm physical contents or restore the 200 µL initial load.

The [panel](../tools/qualification/hil/d04_operator.py) binds each response
to the session, reviewer, step, fixture and challenge. A changed head,
volume, target, position or saved plan stops advancement. The normal
loaded preflights and return check still apply. The no-hardware runner
sets the rehearsal volume in its disposable model only. Keep unprinted
reference files separate from completed runs. Never copy their IDs,
receipts or simulated progress into an active machine store.

## Physical gate still open

Before admission, bind the fresh physical fixture and real status-driven
serial session, validate loss of the worker with the existing locked
recovery procedure, and review actual clearance, loaded shutdown and
interlock behavior. Require both sensors, CP2102, verified wiring,
unobstructed travel, safe containment and immediate access to the E-stop.
Retain the owner-specified −2/+5 psi sensor limits. The host cannot
guarantee the physical limits. No deliberate interruption belongs in
the loaded run. The proposed one-session sequence still needs the
[reviewed image, fresh operator grant and release recovery](hil_10c_attended_water.md).
Do not count D04, D05 or the later Production comparison as passed here.

To roll back the local change, keep evidence and revert HIL-10H with
its matching Production artifact to return to `e1be90a5`. No machine
data, firmware source or installed software change is needed.
