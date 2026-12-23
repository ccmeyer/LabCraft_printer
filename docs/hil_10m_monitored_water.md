# HIL-10M · One monitored Water session

The [Water adapter](../tools/qualification/hil/d04_monitored.py) joins the
[connection and stop protocol](hil_10l_water_connection.md) to the Pi session
journal, candidate evidence, recorder and release verifier. The
[proposed run sheet](hil_10h_water_run_sheet.md) is unchanged. D04 and D05
are still closed. There is no new Pi action, live device factory, grant,
parent pin or permission to load a head.

## What runs together

The proposed D04 print uses the normal Water head in slot 1 with 200 µL
and a nominal 10 nL calibration. Four operator responses cover the fixture,
first opening, loaded head and withdrawal after return. The application
homes, regulates, picks up the head and prints ten pairs at each of
A1, B1, C1 and D1 on the shallow 384 plate. It pauses and resumes during
B1, parks, returns the head and shuts down. D05 observes history lookup,
application responsiveness and recorder resources during this same route.
It gets no second connection, print, reset or download. Calibration accuracy,
liquid delivery, grip and clearance still require real evidence.

## Ownership and evidence

1. The outer pilot retains the machine lock, independent attendance contact,
   checkout and firmware custody. Its existing `serve` loop owns the final
   close. Pass trusted launcher dependencies in `PilotBench`. Never accept a
   callback, worker entry point or arbitrary transport from the request.
2. `exercise` requires the exact owner, reviewed D03 predecessor, release
   state and v5 image. Start the exclusive CP2102 observer before installation.
   Verify the candidate against the journal saved before the pilot appends
   its source commit. Verify that annotation separately. Check both watchdog
   samples, the consumed download permission, release readback, physical
   device identity, current firmware transaction and entry SAFE.
3. The spawned worker uses the development application with updates disabled.
   The controller stays bound to the selected store and configuration, with
   a disposable experiment and an isolated D05 history directory. The worker
   can open the UART only after the owner reserves the rack and a single
   claim together and the operator confirms the fixture. The application
   checks the firmware state and original lease on each write. Only the
   external monitor can renew contact. The parent owns the screen.
4. Require verified return, operator decisions, application replay, exit
   of that worker and an independent idle UART check before clearing the
   rack hold. Save the trace once as `recording.json` and read it back.
   Match entry SAFE, application HELLO and closing SAFE as three distinct
   runs on the same boot. Check the observer drain, packet counts, all
   five home diagnostics and matching regulator starts after Resume.
   The observer ceiling is 1,660 seconds. The item has 900 seconds.
   The original attendance deadline and recovery reserve still apply.
5. The pilot closes once with the pinned release if a candidate was requested
   and the hold permits it. `verify_restoration` cross-checks the original
   candidate, any completed service receipt, close record, released firmware
   state and v1.3.1 SAFE evidence. The outer pilot still owes its full
   postflight before reporting verified recovery. A refusal before a valid
   entry SAFE follows the pilot's existing failed-installation recovery path.

| Condition | Expected result |
| --- | --- |
| Wrong D03 history | No installation |
| Wrong source, changed receipt, bad watchdog samples, different USB device or busy UART | No application commands |
| Operator stops after pickup and all seven inspection checks succeed | Release recovery only, print failed |
| Uncertain clearance, lost owner or unverified worker | Keep the rack hold and stop for Conary |
| Complete return followed by invalid recorder data | No print credit, release recovery remains possible |

Follow the [rack recovery rules](rack_transfer_recovery.md). A process
exit, elapsed timeout or successful release cannot establish where the
head is. Never infer permission for a compensating move or a retry.

## Offline verification

Run from the prepared Windows worktree with its existing environment.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q','--runxfail','tests/test_hil_d04_monitored.py',
    'tests/test_hil_d04_connection.py','tests/test_hil_d04_feedback.py',
    'tests/test_hil_d04_process.py','tests/test_hil_d04_operator.py')
```

The [owner tests](../tests/test_hil_d04_monitored.py) use temporary SQLite
journals, the actual Qt application and a spawned worker. They replace the
closed admission and prior-session checks locally and inject synthetic
hardware, recorder data, firmware files, operator responses and contact.
The public request is tested separately for refusal. The two paused
depth-first controls now finish each fake burst with XYZ so a slow save
cannot change the intended first report after Resume. The ordering
assertions are unchanged.

A status can arrive during the final configuration and permission check.
At an idle boundary the feedback worker can process pending reader events
for up to 2.5 seconds without issuing or retrying the step. It still
requires an empty queue, the same healthy reader and a fully delivered
stream. Recheck the withdrawn position and fresh idle evidence before
continuing to the clearance question.

Five saved synthetic journals were checked independently. The clean run
had 55 writes, 40 pairs, one receipt per well and four D05 lookup phases.
A fresh replay of its 1,973 events matched the service evidence. Corrupt
debug output withheld credit despite a complete return. A verified stop
at pickup allowed release recovery only. Uncertain clearance and an
installation change during connection both retained the hold. An
installation change during open produced zero writes.

Before any physical use, review and bind the Pi launcher, independent UART
holder probe, real operator screen, isolated history source, postflight and
recovery for a lost owner. Rehearse the launcher without device access.
Keep the physical admission closed pending that review and the separate
fixture and operator approvals. The local Production build is distinct
from the reviewed v5 recorder image.

To roll back, retain the external evidence and revert the HIL-10M commit
including its paired Production artifact to return to `4b04993e`.
No installed helper, firmware source, Pi checkout or machine data changed.
