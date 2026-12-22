# HIL-10A · D04 with the saved LC-001 geometry

**The application completed the simulated Water round trip using the
saved rack and plate geometry. Physical qualification remains open.**
The Pi supplied read-only configuration and Status reports. Windows
ran the app callbacks and reader with a fake serial peer. No installed
software, machine settings or firmware changed.

## What the saved data establishes

The local HIL branch has no upstream. Status from the matching published
D03 bench revision `bb7f59ed` confirmed its clean detached development
checkout and configured LC-001 development store. Both outer Status
reports had identical Pi sections, including the released firmware
record at revision 792 and the existing retained-worktree warning.
There was no sync, application launch, device lock or serial access.

Two reads agreed on file hashes and identity. The published machine-data
validators checked the configuration history at sequence 19 with pending
changes disallowed. No rack transfer marker was present. The primary rack
and default 16 × 24 `shallow-384_well_plate` had controlled calibrations.
The pause location was operator verified and Home came from a trusted
existing calibration. There were no configured obstacles. Physical
clearance, A1 orientation and head identity still require inspection.

[Geometry review](../tools/qualification/hil/d04_geometry.py) checks
these inputs against the selected store, per-target history and model.
It derives slot 1 and the four wells through the application models.
The checks include corner axis order, travel bounds and the approach.
Use a fresh live binding and normal application authorization for every
saved-target action. The snapshots confer no permission to move.

## Why the route differs from the flat rehearsal

Keep the saved rack position for the app's permission check. Motion
uses two logical units per step, so the commanded endpoint depends on
the starting position and direction. Here both pickup Close and return
Open reached the same modeled seat, one unit above the saved X and one
unit below the saved Z. Approaching the intermediate withdrawal point
from opposite directions produced two different X endpoints. The plate
slope also required Z moves before C1 and during park.

[Projection](../tools/qualification/hil/d04.py) computes each leg from
the previous reachable position. It requires identical modeled seats for
pickup and return and compares exact frames and endpoints. There is no
new spatial tolerance, calibration edit or motion change.

[Collection hooks](../tools/qualification/hil/d04_capture.py) check the
session, outgoing bytes, accepted queue sequences, pressure reports and
saved dispense intent. Ready, loaded, parked and returned each require
fresh idle depth and XYZ from a drained reader. B1 must be saved before
Resume. Park requires four saved wells and a completed checkpoint before
unloading. Return must preserve that progress. The first failure blocks
further writes through this collector. It cannot stop an actuator or
withdraw work already sent. The hooks currently run only in simulation.

## Single attended session to prepare

1. Refresh the binding, snapshot and normal app checks for a reviewed
   bench revision. Confirm the real Water head, stock, calibration,
   volume and slot assignment, empty gripper, shallow plate orientation,
   clear travel and loaded recovery conditions. Use the
   [fixture and interruption rules](hil_9z_water_round_trip.md).
   Conary retained the −2 and +5 psi limits on both sensors and the
   dry fixture restrictions on venting, shutdown and reset. Host
   samples cannot enforce physical limits.
2. Use the existing lock, fresh operator grant, recovery reserve,
   two read-only watchdog samples and conditional flash of the reviewed
   Pressure v5 image. Capture independent debug output, entry SAFE and
   one application session on the same boot. Include guarded Home and
   pressure startup. This rehearsal starts at idle Home with regulation
   already active.
3. Load slot 1 through the app. Keep the normal dock confirmation.
   Use Water – droplet at 0.6/0.3 psi, 1300/3000 µs and requested 20 Hz.
   Print ten pairs each at A1, B1, C1 and D1. Request ordinary Pause
   after B1 acceptance, verify completion while paused and explicitly
   Resume. Include isolated idle and busy history lookups. Park,
   return the head to slot 1 and reopen the saved experiment.
4. On normal completion, capture shutdown, closing SAFE, recorder and
   application evidence. Restore the released image and verify SAFE
   before releasing the lock. Use this session for the
   [D05 resource review](hil_9s_tracked_resources.md). Keep unobserved
   paths open and the eventual Production comparison separate.

**If possession or clearance is uncertain, stop for Conary.** Keep
motion blocked and preserve pending work and evidence. Follow trained
stop and inspection procedures. No automatic retry, gripper operation,
park, return or Home. Resolve a potentially engaged head before any
reset or restoration that could disturb it. Keep the session blocked
until safe recovery and release verification. Use
[Review Rack](rack_transfer_recovery.md) only after confirmed idle,
the correct head back in slot 1, an empty clear gripper and safe Home
travel. Require fresh Home, slot confirmation and deliberate restart.

## Reproduction and limits

Use the [isolated Windows worktree](windows_worktrees.md).

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--tb=short', '--runxfail',
    'tests/test_hil_d04_geometry.py', 'tests/test_hil_d04.py',
    'tests/test_hil_rack_array.py', 'tests/test_hil_rack_interruptions.py'
)
```

Tracked tests use invented coordinates. The private Windows evidence
directory `LabCraft-verification/HIL-10A-3afdf250` retains inventory,
verification scripts, test logs and the exact copied-geometry trace.
From the tested checkout, run its `verify.py` with the worktree
interpreter to recheck Status, inventory and replay without Pi access.
The Water head, stock, imaging calibration, confirmations, history load,
device behavior and recorder in this trace were simulated.

The broader run passed all 420 tests with zero skips, including 32 new
checks and the separate saved-geometry case. Replay reproduced the
report exactly with 35 acknowledged commands, Pause and Resume, 41
messages of each status type, 11 writes during split position reports
and four durable credits. The 713 firmware tests passed. The rebuilt
Production artifact matched the ELF and differed from the previous
artifact only in four timestamp bytes. Ten existing Qt deprecation
warnings and three compiler warnings remain.

**Next step — HIL-10B.** Rehearse the full lifecycle offline, including
failure during pickup, pressure startup, shutdown and interrupted
restoration. Connect the collection hooks to a simulated session
adapter and test the stop and operator handoff before any hardware
admission. No Pi action, bench pin or grant was added here.

To roll back, revert this milestone with its matching Production
artifact to return to `3afdf250`. There is no Pi rollback.
