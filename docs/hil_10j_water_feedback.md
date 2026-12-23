# HIL-10J | Water from controller feedback

**Offline only. Physical D04 and D05 remain blocked.** At HIL-10J the
application could move to the next well after Resume and then refuse the
dispense, depending on which status arrived first. [HIL-10K](hil_10k_water_resume.md)
records the correction and independent retest. The original observations
below describe the earlier application.

## What the rehearsal covers

The [run sheet](hil_10h_water_run_sheet.md) defines the Water assignment,
operator-reported 200 µL load, nominal 10 nL drop, shallow 384-well plate, recipe and
four operator observations. The [sequence](../tools/qualification/hil/d04_feedback.py)
uses the existing worker, Qt application, controller, reader, status checks,
write permissions and experiment store. It accepts an injected connection.
It has no default port, Pi command or admission path. The existing Pi screen
rehearsal still uses the scripted peer.

1. Wait for both status halves at each startup step. Check homing, targets,
   actual pressure, regulation, widths and frequency before pickup. Wait for
   six samples of each half on regulator enable and three at the other steps.
2. Pick up from slot 1. Continue processing reader events while waiting for
   the operator. Require fresh idle depth and position after each connected
   confirmation. The first Open must still belong to that transfer.
3. Run Print Array for A1, B1, C1 and D1 at ten pairs per well and a requested
   20 Hz. Pause once during B1. Resume once under the rules below.
4. Verify four distinct saved credits, completed plan at park, return to
   the original slot and confirmed withdrawal. Only then run normal shutdown,
   wait for the matching BYE_DONE and reader exit, and compare the reopened
   experiment with the parked checkpoint.

D05 shares this run. The history worker performs idle, busy, repeat, cancel
and refresh work against 96 generated entries. Require reader delivery during
the busy lookup. If the lookup finishes before the dispense retires, the
recording must show the same dispense in progress during the lookup. Verify
the worker results and record responsiveness separately from the print.

## Why Pause needs two paths

[Comm.cpp](../firmware/Core/Src/Comm.cpp) alternates queue and pressure
with position and regulator activity. Both carry the pause state.
[Orchestrator.cpp](../firmware/Core/Src/Orchestrator.cpp) can suspend an
unfinished dispense. [PressureRegulator.cpp](../firmware/Core/Src/PressureRegulator.cpp)
can mark regulation inactive during Pause. Waiting for a saved B1 in every
case could leave the application waiting for a dispense that needs Resume.

| Observed B1 state | Required evidence before the single Resume |
| --- | --- |
| Suspended | The original B1 intent on disk, only A1 credited, two fresh paused status halves at B1, both regulators inactive, empty queue, B1 accepted and current, preceding command retired, no B1 receipt. |
| Completed during Pause | Confirmed Pause, B1 credited exactly once, unchanged saved checkpoint and matching terminal position. |

A terminal receipt can arrive on the depth half before the position half.
[Capture](../tools/qualification/hil/d04_capture.py) and
[replay](../tools/qualification/hil/d04_replay.py) check the route and
progress separately. Require the correct endpoint before continuing. If
the regulators reported a pause, require fresh unpaused B1 position and
both regulators active before the next move. C1 also requires saved B1.
Repeated receipts must agree and never create another credit.

The HIL machine defers normal queued sends while an acknowledgment or
endpoint is pending and uses the first 20 ms after a status for dispatch.
This is conservative host pacing for the guarded session. It does not
establish normal application throughput or guarantee a write deadline.
Refusal closes the host path and preserves the recovery hold. It never
initiates a compensating move, release, shutdown or reset. A closed link
cannot stop a command already sent. Keep the
[loaded stop procedure](hil_10d1_loaded_stop.md) in force.

## Application finding and retest

A separate two-well probe used the existing application Pause fixture and
reader with the regulation status update connected, without the HIL guard.
A1 completed during Pause. Both regulators reported inactive.

| First unpaused status after Resume | Application observation |
| --- | --- |
| Queue depth | Sent XY 43, refused B1 because regulation was still reported off and left an intent with no command sequence. Later active feedback did not queue B1. |
| Position and active regulators | Sent XY 43 followed by DISPENSE 44. A1 retained one credit. |

The full Water case reproduces this at B1 → C1. The guard blocks that move
and keeps the failed session on hold. This demonstrates a functional
application issue under simulated feedback. Actual machine occurrence,
motion and liquid delivery remain unverified.

After correction, require both orders to wait for fresh regulator evidence,
then continue exactly once. Retest the pending and completed paths and the
same split and burst deliveries. Keep the independent guard refusal test.
Update the full race case to expect successful continuation only after the
application has been independently verified.

## Reproduction and limits

Run these suites with the isolated worktree wrapper.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q','--runxfail','tests/test_hil_d04_feedback.py','tests/test_hil_d04_process.py',
    'tests/test_hil_d04.py','tests/test_hil_d04_session.py','tests/test_hil_d04_application.py',
    'tests/test_hil_d04_geometry.py','tests/test_hil_d04_qualification.py',
    'tests/test_hil_d04_operator.py','tests/test_hil_d04_development.py',
    'tests/test_hil_four_wells.py','tests/test_hil_rack_array.py','tests/test_pi_water.py',
    'tests/test_array_pause_dispatch.py','tests/test_pi_hil_session.py'
)
```

The [byte peer](../tests/hil_water_port.py) runs on the reader thread,
derives replies from actual writes and alternates synthetic status at
nominal 50 ms intervals. The tests include short writes, pressure and
position faults, wrong session, rejected reviews, lost operator contact,
worker death and mismatched goodbye. The archived geometry control uses
the earlier LC-001 observations offline. Replaying the saved Pi panel and
four new recordings checks route equivalence and all twenty credits.

Operator answers, motion, pressure, debug and recovery in the new tests
are simulated. Live serial binding, the actual fixture and recovery review,
recorder coverage and separate hardware admission remain outstanding.
No application, protocol, firmware source or installed software changed.
For local rollback, preserve evidence and revert HIL-10J with its matching
Production binary to return to `bf11e126`.
