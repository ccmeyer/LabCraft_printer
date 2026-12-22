# HIL-10E · Water application and interrupted restoration

**Windows rehearsal only.** The proposed D04 test starts with an empty
gripper, a Water head in slot 1 and a calibrated shallow 384 plate. D05
shares this connection. The release, Water settings, D03 prerequisite,
reviewed application and Pressure v5 image are unchanged. No D04 stage,
pin, grant, SSH request or Pi launcher is enabled.

## From the app to the recorded result

1. The [owner](../tools/qualification/hil/d04_attended.py) starts a
   disposable journal, checks the simulated installation and reserves
   the rack hold and single work permission together. A second database
   connection claims the work. The main rehearsal models the worker
   in the owner process.
2. [ApplicationMachine and ApplicationLink](../tools/qualification/hil/d04_link.py)
   use the [application](../FreeRTOS-interface/Machine_FreeRTOS.py) to
   open the injected test port, exchange HELLO, read on a Qt thread and
   dispatch replies to the controller. The port has no default factory.
   Before opening, check the model's machine UUID, Water assignment,
   empty gripper, rack calibration, plate, wells and travel against
   the [reviewed geometry](../tools/qualification/hil/d04_geometry.py).
   The worker rechecks its permission and hold under the write lock.
3. [Startup](../tools/qualification/hil/d04_session.py) checks Home,
   regulation and the Water settings. The [route](../tools/qualification/hil/d04.py)
   checks the first Open confirmation, pickup, ten pairs in each of
   A1–D1, Pause during B1, Resume, park and return. A successful return
   includes withdrawal and a separate clearance decision before shutdown.
   All physical responses and operator actions here are test inputs.
4. The shared observer records raw byte boundaries, delivery order, writes,
   credits and saved checkpoints. D05 measures the history jobs alongside
   the array, including the lookup started by the first dispense write.
   [Replay](../tools/qualification/hil/d04_replay.py) checks the wire
   evidence and reopened experiment. A complete service also requires
   shutdown, BYE_DONE, closing SAFE and matched recorder evidence.

The manually fed tests still exercise exact burst boundaries. The threaded
test supplies bytes to an in-memory serial stream and waits for the app
to process each simulated response. It exercises asynchronous delivery,
but cannot predict the Pi's scheduling or actual UART timing.

## Interrupted session

**Stop for Conary whenever clearance is uncertain.** A stopped reader
cannot tell whether already transmitted commands will execute. A loaded
Home decision in [Review Rack](rack_transfer_recovery.md) cannot establish
that firmware restoration is safe.

The normal disconnect path can send gripper-off. On interruption the
adapter blocks further writes, cancels pending host work, stops its timers
and reader, and closes the host port. It sends no cleanup sequence.
Existing well progress and any rack marker stay intact.

The optional [inspection](../tools/qualification/hil/d04_inspection.py)
applies only to a stopped, claimed worker in the original rehearsal.
There is no default answer. The owner marks the work interrupted and
stores a fresh challenge before waiting. It retains the machine lock
and releases the database transaction so another connection can still
request closure. The challenge identifies the failed result, session,
machine, store, operator, boot, expiry and exact release.

Only after trained inspection could the operator confirm all seven
conditions. The printer is stopped, drives are inhibited, the original
head is back in slot 1, the gripper is empty, the assembly is clear of
the rack, pressure is ambient, and reset and venting are safe. This
rehearsal provides no procedure for disengaging a head.

The owner checks the answer, quiescence, journal, contact, unchanged
grant and remaining restoration time again. On acceptance it records
the decision with the rack hold and closes admission in one transaction.
The sole remaining action is simulated v1.3.1 restoration followed by
verification of SAFE and protected state.

| Event | HIL outcome |
| --- | --- |
| Normal completion and verified restoration | Closed with original pass receipt |
| Interrupted work, confirmed inspection and verified restoration | Closed with the original failure and no pass receipt |
| Absent or stale confirmation, changed evidence or active worker | Recovery required, restoration withheld |
| Interrupted restoration, invalid SAFE or failed postflight | Recovery required, inspection cannot be reused |

Loss of the owner leaves the hold or unfinished inspection in the
[session journal](../tools/pi_hil_session.py). A new recovery-only
session cannot inherit that decision. Preserve the journal. A separate
review would be needed for orphaned sessions and any physical recovery.

## Validation

Use the isolated Windows wrapper in the HIL worktree.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_d04_application.py','tests/test_hil_d04_qualification.py','tests/test_hil_d04_session.py','tests/test_hil_d04.py','tests/test_hil_d04_geometry.py','tests/test_pi_hil_session.py')
```

The [threaded tests](../tests/test_hil_d04_application.py) include
a successful round trip and an interruption during pickup. The manual
tests stop after pickup and between release and withdrawal. Both paths
require the reader to exit and preserve every recorded credit. Additional
checks change the operator, challenge, contact, clock, identity, journal,
clearance and release verification.

A separate Windows child exited inside a simulated write. Its claim
remained spent. The second child and a recovery-only owner were both
refused. This separate process case deliberately has no route to the
in-process inspection.

All 37 application and inspection journals were checked independently.
One completed the full cycle. Three closed with failed work and verified
restoration. Thirty withheld restoration. Three retained the recovery
hold after a restoration, SAFE or postflight failure.

All four complete simulations replayed independently. Both the manually
fed and threaded readers ran with synthetic coordinates and an archived
LC-001 calibration. The threaded fixture also preserved the rack marker
during interrupted pickup with both sets of coordinates. The existing
54-journal audit still found two verified completions and 23 interrupted
or invalid services held without restoration. The rest were permission
and lifecycle fixtures.

The 713 firmware tests passed. The Production image matched the ELF
and changed in five timestamp bytes compared with the previous build.
The three compiler warnings remain.

## Remaining work

Before considering admission, exercise the real development store and
saved-target authorization in an isolated application bootstrap, replace
scripted peer decisions with monitored operator and status events, and
verify the Pi parent and child boundary, contact, interruption and
postflight. A separate fixture review still needs to establish the
actual slot assignment, volume, calibration, A1 orientation, dock and
travel, first Open response and loaded reset and venting restrictions.
Keep the −2/+5 psi sensor limits. This milestone establishes no physical
grip, safe disengagement, stop timing, drop delivery or pressure accuracy.

For rollback preserve any outstanding journal and rack evidence. Revert
this milestone with its matching Production artifact to `5e05d17d`.
There is no deployment to roll back.
