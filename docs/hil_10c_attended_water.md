# HIL-10C · D04 in the attended workflow

> Historical baseline. [HIL-10D.2](hil_10d2_rack_integration.md) supersedes
> the application source and empty-only Review Rack rule below. For the
> current procedure see [rack recovery](rack_transfer_recovery.md).

**Local preview and simulated execution only.** The goal is one attended
Water session with the D05 observations collected during the same run.
The timed pilot refuses D04 execution. The shared Pi checkout, installed
helper, firmware eligibility and physical fixture are unchanged.

## Preview from the clean Windows HIL worktree

```powershell
.\env\Scripts\python.exe -B tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --d04-candidate (git rev-parse HEAD) --dry-run
```

This reads local Git objects. Expect `profile="d04"`, `parent=null` and
`admitted=false`. On a normal Production checkout `reviewed_image` is
also false. The [plan](../tools/qualification/hil/d04_qualification.py)
uses the existing single-install watchdog, SAFE, release and time budget.
It proposes a 900-second work slot within the 45-minute session, retaining
ten minutes for recovery. The two downloads in the plan are the proposed
candidate and the released image. There is no reset between wells.

The fixed recipe starts with an empty gripper and a calibrated Water head
in slot 1. It covers Home, regulation at 0.6/0.3 psi, first Open confirmation,
pickup, A1 through D1 of the shallow 384-well plate at requested 20 Hz,
ordinary Pause and Resume during B1, park, return, clearance and shutdown.
Each well receives ten requested pairs. See the [sequence and replay
checks](hil_10b_water_session.md) and [D05 scope](hil_9s_tracked_resources.md).
Stack observations remain provisional until the matched Production comparison.

## Evidence boundaries

- The dry tests retain their original source requirement. A D04 preview
  with the exact Pressure v5 digest and build stamp checks the application
  against `67896318` including the Pause, positioning and rack changes.
  It checks the firmware sources against `3b7358cb`. A reviewed stage
  must be an untagged, one-parent change to the binary alone.
- The owner accepted D03 functional evidence with the arrival gaps
  deferred. The read-only predecessor check expects that specific failed
  report and its service, receipt, option, released state and restoration
  evidence as the last session on the same boot. The archived D03 copy
  and replay were verified offline. A current Pi check is still required.
  The synthetic worker cannot establish that prerequisite.
- No D04 parent pin, operator grant, Pi request type, device factory or
  powered app registry entry exists. Passing a D04 field or action into
  the monitored request selector fails. The CLI and direct execution
  both reject a request to run D04.

## Simulated owner and worker

[The rehearsal](../tools/qualification/hil/d04_attended.py) uses the
temporary owner from HIL-10B. It connects the same
[attended work table and permission](../tools/qualification/hil/inhibited.py)
to one simulated worker using a second SQLite connection. The tests
supply the device, synthetic operator, clock, process identities and
contact updates. Both endpoints run in one Windows process.

1. Check the simulated installation receipt, entry SAFE, boot, grant,
   fixed plan, observer identity and remaining time. Reserve one item
   with a single-use token bound to the journal path. The journal stores
   the token digest only.
2. Match the claimed work to the session, geometry and store. Check the
   command against the Water route. Recheck the permission under the
   attended write lock immediately before sending each frame, including
   controls. A short write stops the collector.
3. Require confirmed return, clear withdrawal, application shutdown,
   closing SAFE and independent replay. Bind the raw recording and
   closing witness to the completed work receipt. Quiesce the worker and
   reread the receipt before allowing simulated restoration.
4. Once work is issued, an incomplete or changed receipt holds the
   session for inspection, even if the fixture subsequently reports
   clearance. No blind retry, automatic motion or reset follows.
   This conservative simulated hold also covers lost evidence after a
   return. The deployed dry recovery path has no loaded-head decision.

## Verification

All 820 focused Windows cases passed with zero skips. The journal audit
found that one negative test deliberately left a completed work row in
the claimed state. Fault injection now uses an in-memory copy. All 32
affected cases passed again. The two fresh recordings replayed exactly,
one using synthetic targets and one using the saved HIL-10A geometry.
Each had 54 commands, Pause and Resume, four durable ten-pair credits and
a completed return. The status counts were 106 and 105 of each type,
respectively.

The separate audit covered 45 temporary journals. Two attended simulations
restored successfully. All 14 interrupted or invalid services withheld
restoration. The other journals covered seven permission fixtures and
22 earlier lifecycle checks. No DFU permits were issued.

A separate Windows process probe used a pipe instead of a printer.
The virtual environment launcher introduced an intermediate parent and
the worker refused the permission. With a direct multiprocessing child,
the child exited inside the write after emitting a marker. The claimed
work remained incomplete, a second child could not reuse the token and
the session required recovery. This checks process identity and journal
behavior on Windows. Pi transport and installed recovery remain open.

All 713 firmware tests passed. The Production artifact matched the ELF
and differed from the prior binary in two timestamp bytes only. The
ten existing Qt chart deprecations and three compiler warnings remain.

## Remaining physical gate

Keep D04 closed until the owner can reconcile an interrupted worker and
an engaged head without forcing a reset. Stop for Conary if clearance is
uncertain. Follow the agreed trained inspection procedure. Review Rack
requires the original head in slot 1, an empty gripper clear of the rack
and safe Home. Verify the actual app's machine data, slot assignment,
water volume, calibration, dock, A1 orientation, travel, loaded reset and
venting limits and the response to first Open. Retain the −2/+5 psi
sensor limits. No test here establishes physical capture, delivery,
pressure accuracy, safe stop timing or live interprocess behavior.

Revert the milestone commit together with its matching Production
artifact to return to `67896318`. There is no Pi rollback.
