# HIL-10F development-store and worker rehearsal

D04 now runs the Water route against a disposable development machine
through the application bootstrap. All runs here were offline on Windows.
The real Pi checkout, development data and printer were untouched. The
D04 launcher stays closed. The simulated answers below grant no authority.

## What the application does

1. [Bootstrap](../tools/qualification/hil/d04_development.py) checks the
   selected development checkout and machine, opens an existing ready
   store and holds its configuration lease. The controller uses the app's
   saved-target authorizer, configuration guard, model and serial reader.
   Hardware and updater access stay disabled. Tests inject a simulated
   serial peer and keep experiments outside the checkout.
2. Check Home, Pause, the primary rack and the calibrated shallow 384-well
   plate against the verified configuration. Project the pickup, wells and
   return before connecting. Check the route again after simulated Home.
   A preset-only control with inconsistent pickup and return coordinates
   stopped before connection. A separate store populated with archived
   LC-001 geometry completed the route. Neither establishes physical clearance.
3. Start with an empty gripper and the assigned Water head in slot 1.
   The test supplies a known 20 µL load and a synthetic 10 nL calibration
   for the Water droplet profile. A saved plan alone cannot establish
   volume. These values describe the test fixture only.
4. Pick up the head, approach the plate, print ten pairs at each of A1,
   B1, C1 and D1 with Pause and Resume at B1, park and return to slot 1.
   Reopen progress and check four separate credits of ten. The five D05
   lookups exercise seeded history in isolation. Liquid delivery and the
   actual history on LC-001 remain unverified.

## One session with four observations

The [checkpoints](../tools/qualification/hil/d04_confirmations.py) are
scripted answers by the simulated operator in one session. Each challenge
binds the operator, session, machine, plan, head, calibration and route.
The worker records it before waiting, releases the database lock while
waiting and rechecks contact, time and the application binding on return.

| Point | Required observation in the rehearsal |
| --- | --- |
| Fixture | Water loaded in slot 1, volume checked, empty gripper, A1 orientation and clear travel |
| First Open | Gripper opening observed |
| Loaded | Head held clear of the rack and plate dock confirmed |
| Withdrawn | Head back in slot 1, gripper empty and clear, safe to vent |

Missing or stale answers, a changed operator, lost contact or a replaced
authorizer stop the route. The checks are separate from any future
operator grant. A real operator interface and live status handling remain
to be tested.

## Worker and recovery

The [supervisor](../tools/qualification/hil/d04_channel.py) uses a
separate Qt process, a bounded pipe and the session owner's SQLite
journal. Both processes verify the claim. The owner checks the prompts,
worker identity, recording digest and successful exit, then replays the
recording before closing normally. The boot identity, contact, device
responses, pressure data, flash and restoration are simulated.

Exiting the worker during the first Open left the durable rack marker and
session hold in place. No success receipt, automatic reset, restoration
or restart followed. Stop for Conary if clearance is uncertain. Preserve
the journal and rack evidence. The [earlier inspection exercise](hil_10e_water_application.md)
requires the original worker and cannot clear a lost worker.

## Verification and next step

From the HIL worktree run the two local test modules with the isolated
test wrapper.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_d04_development.py','tests/test_hil_d04_process.py')
```

The local tests and separate archived-coordinate controls produced three
complete recordings, six refused journeys and two worker losses. An
independent readback checked 12 unique decisions, all 11 journals and
the reopened credits. The firmware gate passed 713 tests. The Production
image matched the ELF and differed from the previous build in four
timestamp bytes. Three compiler warnings remain.

Next, rehearse the process boundary and application checks on the Pi
without hardware, using an isolated copy and separately approved access.
Before powered use, verify the actual head, volume, calibration, plate
orientation, grip, dock, travel and loaded stop and venting procedure.
Retain the −2/+5 psi limits. This rehearsal provides no physical stop,
pressure, delivery or recovery measurements.

To roll back, preserve evidence and revert the HIL-10F commit with its
matching Production artifact to return to `9ca2be31`. Nothing was deployed.
