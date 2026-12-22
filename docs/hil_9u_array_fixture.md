# HIL-9U · Four-well water fixture and execution review

**Offline only. Hold powered arrays.** This change adds a Windows model
check and command rehearsal. It provides no printer entry point, Pi
permission, pin or qualification credit. [HIL-9W](hil_9w_array_integration.md)
integrates the two app fixes from the [original handoff](#reliability-handoff).

## Fixture choice

Conary identified two heads. Plan on the **normal head preloaded with
water** and a compatible, initially empty receiving plate. The positional
calibration head has a solid wall at both valves. It can inform a separate
geometry review. It does not represent normal delivery or refill and is
not approved as a printing surrogate. Do not relabel it, run a normal
head dry, fabricate a calibration or bypass an app warning.

This is the loaded-fixture option in the [qualification plan](m9_qualification_plan.md)
and [batching assessment](hil_9s_tracked_resources.md). The [D04 matrix row](m9_qualification_matrix.csv)
describes a dry plate. Record approval for the loaded configuration
and the exact scope before using it for D04. Earlier dry grants, fixture
limits, regulator targets and open-air baselines do not transfer.

| Input | Proposal | Confirm on the actual fixture |
| --- | --- | --- |
| Fluid and head | Water only, in the normal printing head | Head identity, assigned slot, stock, gripper state, adequate water for the whole run, valve paths, containment and permitted loaded handling |
| Print settings | [Water - droplet](../FreeRTOS-interface/Presets/PrintProfiles.json), print 0.6 psi / 1300 µs, refuel 0.3 psi / 3000 µs, requested 20 Hz | Active profile, both targets, regulation and fresh reported settings. Frequency is separate from the preset. Verify the applied imaging record for this head, stock, mode and design volume. Manual refuel review returns `not_required` in droplet mode. |
| Geometry | Four mapped wells in app order, ten pairs each | Plate identity and orientation, applied calibration, unobstructed travel, dock confirmation, origin, approach, every XYZ target and final park. A1–D1 and all numbers in the test model are synthetic. |
| Plan | One fresh disposable experiment per run | Compare plan ID and revision, saved stock, calibration, head, checkpoint, progress and live projection. No previous credits, pending commands or unresolved reviews. Derive the allocation from the actual calibration. The simulated 10 nL is a test input only. |

## Offline rehearsal

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_array_fixture.py','tests/test_hil_four_wells.py')
```

[Preview](../tools/qualification/hil/array_fixture.py) reads a disposable
app projection, settings, configuration bounds and three saved files. It
uses the [same layout checks](../tools/qualification/hil/array_replay.py)
as HIL-9T. It compares requested coordinates with the endpoints the
firmware can represent, using the previous commanded position for each
move. It checks the modeled travel segments for obstacles and rejects
overlapping rounded wells. Preserve the requested Z at each well. A
sloping map must never be flattened to fit the original fixed-height
replay. Review any different route, motion options or variable height
with the actual command observer before running.

The [test](../tests/test_hil_array_fixture.py) enters the real Controller
Print Array path. It compares requested waypoints and queued XY/Z calls
to the preview, supplies synthetic successful results through the saved
command callbacks and checks plan completion after the park callback.
The command numbers are illustrative. The printer, rack, head, bounds,
telemetry, dock confirmation and low-level command results are simulated.
The test uses a generic synthetic stock with the Water preset settings.
Neither it nor the preview can prove what fluid or hardware is installed.
[HIL-9T](hil_9t_four_wells.md) separately exercises reader bursts, command
traffic, Pause and restart. Neither test drives the operator dialog.

## Execution requirements for a future attended run

1. Freeze the verified app revision, actual plate route, configuration,
   head and experiment bindings. Retain the normal Print Array preflight
   including homing and trusted motion, released switches, current idle
   session and command frontier, reader drain, pressure readiness,
   writable progress and required dock check. Verify the pressure limits
   for the loaded setup and how the head, water and deck will be handled
   during shutdown, venting, reset and release recovery. Review the
   complete hardware scope including any pickup, home, profile, gripper
   and cleanup actions. Obtain separate operator authorization with
   attendance and E-stop access through restoration.
2. Record all setup, motion, control and terminal commands with the actual
   app collector. Compare against the reviewed plan and reject additional
   work. From Home or a reviewed rack exit, expect gripper close, safe Z
   if needed, the plate approach at X offset −5000, seated XY, the saved
   `pause` waypoint with Z offset −5000, then the waypoint itself.
   The reference configuration leaves acceleration unchanged and has no
   row overshoot. Enable the print profile with deferred gripper refresh.
   After the first well move expect one 200 ms settle before dispensing.
3. Match all four commands to their own ten-pair receipts and durable
   credits. Use the ordinary operator Pause between wells two and three
   and explicit Resume. Preserve raw burst boundaries and the next
   transmission. Require no new array work during Pause, no duplicate
   prefix and no missed well. Run the 96-record idle and busy history
   lookups, repeat, cancellation and refresh in the same workload. Retain
   callback order, actual overlap, timing and resource evidence.
4. Disable the profile, return to the saved waypoint and park at its
   −5000 Z offset. Verify final motion retirement and reported position,
   successful terminal callback, idle state and the reopened experiment.
   Keep physical park evidence separate from plan completion. Stop on a
   failed motion, missing or conflicting credit, unexpected dispatch or
   other functional fault. Preserve evidence and use the authorized
   recovery path. Never retry an uncertain well automatically.
5. Keep [D04 and D05](hil_9s_tracked_resources.md) together on the
   reviewed Pressure v5 image with entry SAFE, app and closing SAFE on
   one boot plus independent CP2102 capture. Match all four receipts
   before using recorder totals. Carry task coverage and omissions into
   D05. After the staged work and F01/F02, repeat the matched workload
   on exact Production for F03/F04. Use a fresh experiment. No separate
   D05 run is planned. Keep small timing differences in the report.
   Physical timing, volumetric accuracy and the imaging dialog remain
   outside this evidence.

The Pi collector, route-specific wire checks, admission, fixture approval
and physical observations are still outstanding. The earlier regulator
runner cannot start this workload.

## Reliability handoff

The [Pause case](hil_9t_four_wells.md#pause-handoff-for-reliability)
concerns the transport control. The following issue concerns a saved
physical location that happens to be named `pause`.

> Fix Print Array startup in [Controller.print_array](../FreeRTOS-interface/Controller.py).
> It ignores the return values from the two initial `move_to_location`
> calls. Reproduce a missing waypoint, failure of the first approach XY
> and rejection of the final descent. On the current HIL base all three
> report Move Error, then enable the print profile, bind the first
> ten-pair dispense to A1 and call the queue pump. These are simulated
> host actions. Actual motion or wire delivery was not observed.
> Stop the launch at the first refusal. Do not queue the second approach
> after a first failure, enable the profile, dispatch a well, or award
> progress. Account for already accepted motion and the gripper, leave a
> recoverable state and require trusted position before another attempt.
> Exercise the normal path and both short-circuits offline, including a
> partial approach. Leave Pause and receipt protections intact.

At `8411b8be`, three expected failures documented this issue alongside
the HIL-9T Pause reproducer. HIL-9V independently verified both fixes.
HIL-9W converts all four into required regressions.
Revert the HIL-9U commit including its same-build Production artifact to
remove the offline changes. There is no printer-side rollback.
