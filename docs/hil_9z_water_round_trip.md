# HIL-9Z · D04 Water round trip and D05 observations

**Windows rehearsal only. Physical qualification is open.** The Python
test exercises the application from simulated Home with regulators already
running through a verified return to rack position 1. It uses temporary
files, a mock serial peer and a synthetic recorder. It has no Pi action,
firmware admission, physical recovery callback or release authority.

## LC-001 fixture and interruption rule

Conary selected the shallow 384-well plate, expected to be saved on LC-001.
The proposed loaded fixture uses the normal head preloaded with water in
**slot 1**, the gripper empty, and an initially dry receiving plate. The
solid calibration head is excluded. See the [fixture review](hil_9u_array_fixture.md)
and [D04/D05 scope](hil_9s_tracked_resources.md). Record the water-loaded
setup alongside the dry-plate wording in the [matrix](m9_qualification_matrix.csv).

- Verify the active development binding, saved `shallow-384_well_plate`
  calibration, physical A1 orientation, slot, head, stock, imaging
  calibration, pressure readiness, volume and unobstructed travel before
  considering motion. Preserve the app's normal preflights and dock check.
  No simulated endpoint, synthetic stock ID or test approval may be copied
  into machine settings.
- Conary applied the dry fixture restrictions to the loaded head, including
  reset, shutdown, venting, and the −2 and +5 psi sensor stop limits on
  both channels. This workload requests positive pressure only. It rejects
  observed counts outside 1200 through 6006 on either channel during
  regulation. Host samples cannot guarantee the physical pressure limits.
- **If possession or clearance is uncertain, stop and wait for Conary.**
  Keep motion blocked. Follow the existing machine stop and trained
  inspection procedures. Do not command a retry, compensating gripper
  operation, park, return or Home. Confirm [Review Rack](rack_transfer_recovery.md)
  only after a confirmed stop and idle queue, the correct head back in slot 1,
  an empty and clear gripper and safe Home travel. The review sends no
  motion. Require fresh Home, slot confirmation and a deliberate new request.
  Preserve the pending record and saved well progress across restart.
  A loaded-run recovery plan must also address safe release restoration
  if the head is still engaged.

## Sequence and checks

| Step | Evidence required |
| --- | --- |
| Prepare | Bind an idle MCU session and queue frontier, current Home, confirmed head, fresh four-well plan, pressure settings, rack seat, plate, approach and return. Check travel, rounding and obstacles before requesting Load. |
| Load | Open, approach, seat, close, withdraw. Check the reported endpoint, idle queue, cleared transfer record and matching inventory. Recompute the loaded plate route and compare it with the frozen projection. |
| Print Array | Use Water – droplet, 0.6/0.3 psi, 1300/3000 µs and requested 20 Hz. Check exact target counts 2162/1900, both regulators active, the plate approach, profile and one 200 ms settle. Request ten tracked pairs at each of A1, B1, C1 and D1. |
| Pause | Request ordinary Pause after B1 acceptance. Observe its completion and durable credit while paused. Require explicit Resume and an unpaused status before C1. A repeated B1 receipt must be identical. |
| Park | Disable the profile, check final park, four independent identities and credits, clean checkpoint and the single terminal revision. |
| Unload | Return to slot 1, release at the seat, withdraw, close and check inventory and idle position again. Reopen the experiment and compare with the completed state at park. |

The [workload and command checks](../tools/qualification/hil/d04.py)
are separate from the [replay](../tools/qualification/hil/d04_replay.py).
The [test peer](../tests/test_hil_d04.py) uses the application Load and
Unload callbacks, Print Array, real reader and queue with modeled statuses.
It substitutes dock confirmation, location authorization, calibrated geometry
and telemetry. The head has no physical possession sensor.

The example has 33 queued commands plus Pause and Resume. This count
describes the temporary geometry. Predict the actual movements from the
saved endpoints, including any height changes. No extra commands are
permitted. Each receipt is checked against its own saved intent, reported
position, counters and one durable credit before advancing. A total of
40 pairs alone is insufficient.

The bounded reader may refill an existing motion, grip, profile or wait
queue after the depth message while an XYZ message is partly buffered.
Only D04 replay handles this case. It requires the complete matching
position suffix with the same counters, valid framing, active regulators
and no intervening command, receipt, pause or fault. Dispenses, controls,
credits and handoffs still require drained input. Raw read sizes, receive
and delivery order, outbound bytes and saved file snapshots are retained.

## Combining D04 and D05

Run a 96-record isolated history lookup at idle, a second during printing,
then repeat, cancel and refresh. Check actual worker overlap, Qt heartbeats
and publication separately from print progress. No imaging or live
calibration changes occur. Record ACK and status gaps, save times, next
well timing and phase durations. Windows timings are diagnostic.

The same replay can include [Pressure v5 observations](../tools/qualification/hil/array_resources.py).
Match entry SAFE, application and closing SAFE identities, sent status
counts, 40 starts per channel, 76 adjacent and 36 same-channel intervals
per channel. A synthetic fixture exercises the decoder. No physical
timing, delivery accuracy or memory margin follows from those numbers.

D05 uses one row per task name per image and boot with free words by scan,
peak observed use, minimum free percentage, heap and scan cost. A stack
below 25% free blocks that evidence. Names cannot prove activity, separate
task lifetimes or stress coverage. Keep actual homes, gripper and timer
activity, imaging (FlashMon), startup faults and concurrent recovery open
until supported. Reuse approved observations. Keep harmful fault injection
offline. No separate D05 machine session is scheduled.

## Reproduce and hand off

Use the [isolated worktree](windows_worktrees.md).

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--tb=short', '--runxfail',
    'tests/test_hil_d04.py', 'tests/test_hil_four_wells.py',
    'tests/test_hil_rack_array.py', 'tests/test_hil_rack_interruptions.py',
    'tests/test_hil_array_fixture.py'
)
```

The isolated pytest directory for `test_journey` contains
`synthetic-d04.json` with the projection, raw events, simulated recorder,
reopened experiment and results. It is ineligible for bench evidence.
The saved Windows review is under `LabCraft-verification/HIL-9Z-74bdeaa4`.

All 782 tests in the 22-file Windows regression run passed with no skips,
including 19 D04 tests. Replaying the saved synthetic trace separately
reproduced the complete report. It contained 33 acknowledged commands,
Pause and Resume, 39 messages of each status type, 11 writes during split
position reports and four durable credits. The 713 firmware host tests
passed. The rebuilt Production binary matched the ELF and differed from
the previous artifact only in four build timestamp bytes. Ten existing
Qt deprecations and three existing compiler warnings remain.

Next, verify the actual LC-001 development geometry read-only under
separate authorization. Compare the proposed physical route and review
the loaded recovery procedure. A future collector must cover startup,
Home, regulation, normal app decisions, pauses, real serial and CP2102
capture, shutdown, lock, watchdog check, automatic release restoration
and SAFE verification. The existing dry runner cannot admit this job.
Use one attended session when ready. Keep a later matched Production
comparison separate.

Revert this milestone together with its matching Production artifact to
return to `74bdeaa4`. No installed application, machine data or firmware
was changed by the rehearsal.
