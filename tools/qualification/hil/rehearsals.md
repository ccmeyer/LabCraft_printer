# Python HIL rehearsals

Start with the [local case guide](README.md). These profiles model specific workloads and their evidence.
Simulated grants and receipts never authorize a bench action.

## Two-head exchange

Run the [two-head tests](../../../tests/test_two_head_rack.py) with a
disposable experiment and the memory-only serial peer.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', 'tests/test_two_head_rack.py')
```

Water and Dye have separate heads in slots 1 and 2. Both are calibrated
before this rehearsal. Check the captured commands, receipts and saved
credits for A1 and B1. Repeated reports must give each stock one credit per
well. A missing receipt on the first Dye dispense must block restart and
preserve the Water credits. An interrupted second pickup or return must keep
the slot 2 hold even after a queue clear. A completed plan alone cannot
prove physical return. The attended Water96 actions still allow only slot 1.

For 24 wells, run the [two-pass capture tests](../../../tests/test_two_pass_capture.py)
with the same memory-only peer.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', 'tests/test_two_pass_capture.py')
```

The test attaches `attach_capture(controller, path, version=2)` before the
first array and calls `capture.pass_boundary()` after it settles, before
changing heads or applying the second calibration. After close,
`replay_two_pass(path, directory)` compares the trace with the saved experiment,
including plan revisions, both calibrations and the receipt for each credit.
Expect 24 credits per head and 72 droplets in total. The missing-receipt
case must leave all first-stock credits intact and block restart.

This trace covers two continuous passes. Use the separate
[Qt matrix case](../../../docs/sil_virtual_workflow_operator_runbook.md)
for Stop After Well and Resume. The single-pass Water96 format remains the
default.

## Four-well rehearsal

To vary an operator action, start in [test_hil_rack_array.py](../../../tests/test_hil_rack_array.py).
The real slot callback and Print Array controller use a memory-only serial
port and disposable progress files. For an interrupted Load and the Review
Rack dialog use the [Qt recovery test](../../../docs/application_restructuring.md#rack-recovery).
For disconnect during a dispense, [compare simulator cancellation with
partial or conflicting receipts](../../../docs/application_restructuring.md#interrupted-dispense-recovery).
For other app controls see the
[Qt workflows](../../../docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane).
For connection, recorder or restoration failures use the
[Water session](../../../docs/hil_10b_water_session.md#add-or-run-one-interruption).

For **Keep Paused** and **Resume Entire Array**, use the
[Qt test](../../../docs/application_restructuring.md#pause-and-the-next-dispense).
To compare it with the memory-only serial port, run both versions of the
same pause in one invocation. Both check saved credit during the hold,
completion and reload after Unload.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_rack_array.py','-k','pause_twice')
```

For frame order and feedback, use `test_water_round_trip`. Specify the well
to pause during and which report arrives first after Resume. One row
exercises both volume modes.

```python
pytest.param({"A1": "regulators", "C1": "queue"}, id="pause_twice"),
```

The next well waits for fresh queue depth and regulator activity from
the same completed dispense. After D1 a fresh unpaused report can release
parking. The test checks the actual frames, saved credits and reloaded
experiment. These choices apply only to this offline rehearsal.

For a different sequence, see `test_retry_after_missing_dock_confirmation`.
It calls `load_water`, requests a print without dock confirmation and checks
the refusal, unchanged commands and saved work. Then `print_water` confirms
the dock and prints, and `return_water` verifies the return. Keep the
outcome specific to the new action in the test.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', 'tests/test_hil_rack_array.py', '-k', 'missing_dock_confirmation'
)
```

[HIL-9W](../../../docs/hil_9w_array_integration.md) integrates the
[Pause](../../../docs/hil_9t_four_wells.md) and
[positioning](../../../docs/hil_9u_array_fixture.md) corrections. The
Windows rehearsal uses mock transport and disposable experiments. It
covers the loaded-head approach, four tracked wells, history traffic,
Pause at completion and final parking. A separate simulated refusal
checks each approach move. The resource reader is offline only.

[HIL-9X](../../../docs/hil_9x_rack_array.md) adds simulated slot 1 pickup
and return around the four wells. [HIL-9Y](../../../docs/hil_9y_rack_integration.md)
makes all 39 cases mandatory and checks that recovery preserves the
saved wells. [HIL-9Z](../../../docs/hil_9z_water_round_trip.md) joins
the mock rack transactions, reader, four wells, history and D05 inventory.
The offline projection and replay add no Pi action. Stop for Conary if
head possession or clearance is uncertain.

[HIL-10A](../../../docs/hil_10a_water_geometry.md) checks read-only
development snapshots with [d04_geometry](d04_geometry.py). The simulated
peer uses [d04_capture](d04_capture.py) before writes, at delivery and at
each handoff. A failed collection stays closed. It cannot stop a machine.
Run the synthetic tests without a Pi or machine-data directory.

[HIL-10B](../../../docs/hil_10b_water_session.md) wraps that route
in [startup and shutdown checks](d04_session.py) with a temporary
[session journal](d04_simulation.py). Include all status chunks when
checking the recorder. Stop for inspection if the head could be engaged.
The Windows fixture issues no live permissions.

[HIL-10C](../../../docs/hil_10c_attended_water.md) adds the
[Water preview](d04_qualification.py) and a [simulated worker](d04_attended.py)
that uses the attended journal, contact checks, write lock and service receipt.
Run `tests/test_hil_d04_qualification.py` in the isolated Windows test wrapper.
Keep D04 outside the live app registry. A failed or missing worker receipt
leaves the simulated session blocked for inspection.

[HIL-10D.1](../../../docs/hil_10d1_loaded_stop.md) reserves the rack hold
with the work permission. The worker checks the hold inside the write lock.
Automatic clearance requires the verified normal path. The same release image,
a fresh connection or a successful application Home cannot clear a failed
HIL session. Run the D04 qualification, rack interruption and Pi session
tests together when changing this boundary.

[HIL-10D.2](../../../docs/hil_10d2_rack_integration.md) requires
both empty and held recovery cases. The four-well controls distinguish
a known low volume, a known sufficient volume and contents lost on
reload. The D04 source check uses the combined HIL application tree.
It grants no hardware access.

[HIL-10E](../../../docs/hil_10e_water_application.md) shares
[application I/O](d04_link.py) across the manual and threaded fake
transports. [Inspection](d04_inspection.py) is an opt-in offline
interruption path for the original simulated owner. Verify both the
preserved failure and restoration, and run
`tests/test_hil_d04_application.py` with the other Water suites.
There is no default transport, affirmative response or Pi dispatch.

[HIL-10F](../../../docs/hil_10f_development_water.md) combines
[development bootstrap](d04_development.py), [scripted observations](d04_confirmations.py)
and a [separate worker](d04_channel.py). Run the development and process
tests with disposable stores only. A lost worker must leave the session
blocked, with no successful receipt or automatic restoration.

[HIL-10G](../../../docs/hil_10g_pi_water.md) reuses this rehearsal
inside the no-hardware Pi development wrapper. Only the fixed Water
mode can set up its disposable store. Live D04 remains disabled.

[HIL-10H](../../../docs/hil_10h_water_run_sheet.md) prepares the
[operator-reported calibration](d04_fixture.py) and [Pi observation
panel](d04_operator.py). Run `tests/test_hil_d04_operator.py` and
`tests/test_pi_water.py` with the isolated wrapper. The panel only
supports rehearsal. A name never substitutes for a hardware grant.

[HIL-10J](../../../docs/hil_10j_water_feedback.md) drives the
[Water sequence](d04_feedback.py) from reader feedback. Run
`tests/test_hil_d04_feedback.py` and `tests/test_hil_d04_process.py`
with the other offline Water suites.

[HIL-10K](../../../docs/hil_10k_water_resume.md) verifies the corrected
application with both status orders. Check for fresh unpaused depth and
regulator activity at the retired B1 command before the first C1 move.
Keep the independent guard enabled. Physical D04 stays closed.

[HIL-10L](../../../docs/hil_10l_water_connection.md) checks the injected
UART and the original fixture before HELLO. The [connection tests](../../../tests/test_hil_d04_connection.py)
exercise the separate worker, private stop receipt and one-use inspection.
A crash or unverified port keeps the rack hold.

[HIL-10M](../../../docs/hil_10m_monitored_water.md) connects one Water
worker to the monitored owner. The [offline suite](../../../tests/test_hil_d04_monitored.py)
tests the automatic close path and retained holds with a fake UART and
synthetic firmware and recorder evidence. The pilot still refuses D04.

[HIL-10N](../../../docs/hil_10n_water_launcher.md) binds the pilot to Status,
the operator panel, the locked UART and postflight. The separately runnable
Pi rehearsal uses simulated feedback and a private D05 history store.
Physical D04 stays closed.

[HIL-10O](../../../docs/hil_10o_water_stage.md) shares the unpinned
Water stage checks across both hosts. Review the image, application,
helper and last D03 evidence together. Execution stays closed.

[HIL-10P](../../../docs/hil_10p_water_pilot.md) binds the timed request to
the reviewed stage, original D03 restoration, machine and operator. The
[Windows verifier](d04_evidence.py) replays the sealed stream and operator
decisions. A review remains non-passing. Use the
[offline supervisor tests](../../../tests/test_hil_d04_pilot.py) and
[launcher tests](../../../tests/test_hil_d04_launcher.py) for development.
The integration and unpinned stage both refuse physical operation.

## Dry regulator rehearsals

HIL-9A tests the application with a simulated serial peer on Windows.
Each profile uses one connection, an isolated model, guarded command frames,
one terminal GOODBYE and a fresh external temporary folder. Preview and
replay work without Qt. No profile can request a grant, touch the Pi, load
an image or qualify hardware.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil preview-dry D01+D02
$run = .\env\Scripts\python.exe -B -m tools.qualification.hil simulate-dry D01+D02 | ConvertFrom-Json
$run.stages | Format-Table stage,retired,end_steps,hold_ms
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-dry D01+D02 $run.folder
```

| Profile | Simulated sequence | What replay checks |
| --- | --- | --- |
| D01 | Home both, reset print, reset refuel, home both again. | Home ends at 250 per axis. Each individual reset ends at 500 with the peer stationary. |
| D02 | Hold 1.0/0.5 psi for 15 virtual seconds. Exercise each port at 0.30 psi, a +0.01 working correction and 4.5 psi via 2 psi in both directions, then return to ambient. | Exact targets, direction, peer stability, and Pause then Resume while refuel is still approaching 2 psi. A small correction within tolerance need not move the motor. |
| D01+D02 | Share D01's verified second home as D02's starting point. | One app connection and 28 queued commands. Pause and Resume consume no queue numbers. The target stays pending with both regulators paused and retires after Resume. A failed D01 blocks enable. |
| D03 | Use the real offscreen Printer Head Recovery dialog. Hold −1 psi with print at 0.75 psi, then Restore/Close and disable. | Confirm at least 60 virtual seconds after settling. Restore the saved 3,000 µs width before direct exit to the saved +0.5 psi target. C03's separate ambient command would fail here. |

See [D03 vacuum recovery replay](#d03-vacuum-recovery-replay) for the
additional observations and expected review status.

The [recipes](dry.py) specify expected command bytes and deadlines. The
[peer](../../../tests/fakes/dry_regulators.py) calls the application in psi
and checks its emitted frames. [Replay](dry_checks.py) checks the original
`dry.json` against the current plan and both status chunks. It ignores prior
verdicts in `report.json`. A failed collection may leave only
`incomplete.json` and the application log. Run
[the focused tests](../../../tests/test_hil_dry_regulators.py) for injected
failures and confirmation that subsequent work stops.

All pressures, positions and elapsed sample times are synthetic. The peer
alternates status chunks at 20 virtual ms intervals. The hold starts after
both chunks confirm retirement and stability. A missing interval, bad sample
or interruption fails the hold. Fixed positions during a synthetic hold
are a property of this fake. Physical regulation can require corrections.
These examples establish no supported pressure range or hold duration.

### D03 vacuum recovery replay

[HIL-9D](../../../docs/hil_9d_vacuum_exit.md) exercises the real offscreen dialog with a [synthetic EXIT response](../../../tests/fakes/dry_exit.py).
It keeps the original six stages, eleven queued commands and 60-second
settled vacuum hold. Restore/Close waits for the saved width to complete
before requesting the saved pressure. The peer models a closed-vent
return to ambient **inside** that final EXIT. There is no additional
application command. The first ordinary conversion must pass **before**
the vent opens. A rejected conversion blocks the reset even if later
readings recover.

```powershell
$d03 = .\env\Scripts\python.exe -B -m tools.qualification.hil simulate-dry D03 | ConvertFrom-Json
$d03.stages[4].exit
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-dry D03 $d03.folder
```

A successful rehearsal has `command_replay` and `simulated_exit` both
`passed`. Its overall status stays **review** (exit 2). A failed or
incomplete replay exits 1. D03 plan revision 3 and check revision 4
require the v2 synthetic `exit` record in `dry.json`. Use the original
code for older archives. Revision 2 opened the simulated vent before
the first ordinary conversion finished. Preserve its original result.

[Replay](dry_exit.py) binds one synthetic record to the app session,
reader generation, EXIT sequence, saved target and ACK on a shared
virtual clock. It checks the following observations against both status
streams. Offsets are milliseconds after that ACK.

| Observation | Required checks |
| --- | --- |
| Approach | Width 3,000 µs and print target 2,293 remain intact. Current and accepted identify EXIT while completed and retired stay at the width command. Refuel targets 1,638 with regulation active. |
| Mode switch | Two adjacent, fresh and valid raw readings within 1,638 ±8 after the request. Require completed ramp, closed vent, latest ID, no pending read and permission before the 12 s limit. The very next acquisition uses ordinary rails and the 250-count step limit. A reported five-reading average may still include vacuum history. |
| Vented reset | Confirm vent and motor admission, observed travel, successful monitored completion, matching nonzero edge counts for the requested distance, endpoint and live position 500, idle motor and closure. For this simulated 19,500-unit displacement at a requested 40,000 units/s, require observation of completion before 4,488 ms. |
| Restore | Require all 50 completed waits and ≥1,000 ticks, a fresh ordinary acquisition started after closure, intact continuity, zero rejections and no stop or fault. Only then publish 2,075 and retire once. Verify settled feedback on both ports. The regulated syringe may move away from 500. |

The four stored R acquisitions are the qualifying pair, first ordinary
attempt and latest post-closure reading. IDs wrap at 32 bits. An injected
stop withholds publication and the remaining commands. Only Pause during
already armed vented travel may finish the move and close. The simulator
saves partial evidence in `incomplete.json` and disconnects.

This is a test fixture for the proposed observations. It cannot verify
the sensor producer, actual interrupt timing, a lost link, motor travel,
pressure or vent flow. A real capture would also need an unambiguous boot,
recorder generation, image and time mapping. Pressure v4 has no such
terminal record. [Pressure v5](recordings.md#offline-pressure-v5) adds the MCU evidence.
The synthetic record cannot authorize or qualify a physical run.

## Monitored D01 and D02

The [D12 procedure](../../../docs/pi_development_workflow_plan.md#combined-d01-and-d02-on-lc-001)
uses the fixed D01+D02 recipe and controller calls above. It has its own
single-use permit and [Pressure v5 evidence](../../../docs/hil_9o_d12.md). The simulation CLI cannot issue
the permit. [HIL-9P](../../../docs/hil_9o_d12.md#hil-9p-setpoints) uses recipe
revision 3 with a high target of 5,570 counts per port. Replay rejects the
earlier 5 psi run. The shared digest includes stage order, deadlines, exact UART
commands, hold length and placement of both immediate controls. The actual
application session and its fresh evidence must match the approved grant.

[The stage monitor](dry_session.py) checks incoming observations before
advancing. It verifies both status chunks and checks the correction again
inside the write lock. The newest pressure and position reports must each
be at most 85 ms old before Pause or Resume. A missed window ends the
attempt. During the working hold, [the shared check](dry_cadence.py)
requires strictly alternating, increasing timestamps. Each stream gets
two 85 ms slots. A missing half, same-stream gap over 170 ms, interrupted
regulation or drift outside the 44-count band fails the hold. Gaps above
85 ms between successive messages still trigger review.
The host clock starts the hold after three settled pairs following retirement.
These are host observations. The firmware's own freshness limits still apply.

Replay checks all 28 queued frames and both sequence-zero controls against
the full event history. It requires two dual-home diagnostic groups,
matching regulator handles on enable and resume, zero dispense starts and
the three recorder generations for entry SAFE, application and closing
SAFE. The original timing screens and rejection checks still apply.

Stage details include reported endpoints and sampled travel. Per target,
read initial and final pressure error, overshoot, time to the first five
counts in the commanded direction and time to the first confirmed settled
plateau. Times run from host TX and include any pause. A missing five-count
change is recorded as null. The trim need not cause motion. Hold span is
peak-to-peak in reported counts. Active feedback may move the steady peer
while keeping its target and measured pressure in band.

These reports alone cannot verify physical travel, direction or switch
and vent edges, unobserved motion between samples, sensor conversion
identity, the firmware's remaining response budget or stack margins.
Record independent evidence or leave those requirements open.

## Monitored D03

[HIL-9Q](../../../docs/hil_9q_d03.md) uses the same dialog and dry recipe
as simulation. Only the monitored worker may issue the 11 commands.
Both pressure and position must cover a continuous 60 s after settlement.
[VacuumHold](dry_checks.py) and [the trial](dry_session.py) verify the
recorded UART data independently of the dialog. Require sequence 8 width
completion before direct EXIT 9. The separate v5 recorder binds the
raw handoff, monitored reset and return to the same boot and session.
See [the procedure](../../../docs/pi_development_workflow_plan.md#d03-dry-vacuum-hold-on-lc-001)
for the reviewed predecessor, fixture checks, permission and recovery.

## Rehearse C01 and C02

[HIL-8E.3a](../../../docs/hil_8e3a_qualification.md) models two independently
restored campaigns. C01 exercises passive service checks. C02 exercises
one open-air train. Run from the source checkout with its test environment.

```powershell
.\env\Scripts\python.exe -m tools.qualification.hil preview-qualification
$trial = .\env\Scripts\python.exe -m tools.qualification.hil simulate-qualification | ConvertFrom-Json
$trial.stages | Format-Table stage,status,restoration,generations,starts
.\env\Scripts\python.exe -m tools.qualification.hil replay-qualification $trial.folder
```

Replay needs only the generated folder's `qualification.json`. It checks the
raw simulated inputs again and ignores any prior verdict. Exit 2 requires
review and blocks the next campaign. Exit 1 includes unverified recovery.
The simulation has no device access, candidate or live grant.

C02 now includes the [recorded startup messages](../../../docs/hil_8e7a_diagnostics.md)
in the simulated reader evidence. Replay checks their contents and the
digest of the exact bytes. Older offline rehearsals with an empty stream
and the original log-only digest retain their previous results. Every
attended C02 requires the four messages. Passive readers must be silent.

For the separate hardware workflow see the
[C02 procedure](../../../docs/pi_development_workflow_plan.md#c02-on-lc-001).
The [powered worker](c02.py) uses the existing 2149 collector under the
monitored owner. It shares the pressure and recorder checks in
[qualification.py](qualification.py) with the simulated rehearsal.
A simulated result can never supply the C01 predecessor. The original
synthetic rehearsal retains its v3 format. For the v4 supervisor path,
run `tests/test_c02_qualification.py` and `tests/test_pressure_shutdown_log.py`
using the worktree test runner.

## Inhibited pair integration

[HIL-8D.2](../../../docs/hil_8d1_inhibited_pair.md#hil-8d2-bench-review)
binds the timed runner and Pi owner to one reviewed Pressure v3 image.
Use the [local preview](../../../docs/pi_profiles.md#multi-candidate-safe-pilot)
and run `tests/test_hil_debug_adapter.py` and `tests/test_inhibited_pair.py`.
The [observer preflight](../../../docs/hil_8d1_inhibited_pair.md#hil-8d2a-observer-preflight)
checks the device under bench custody without opening it. Each capture
must also identify its reader as the sole holder at readiness. The
integration branch stays closed.
The [pair procedure](../../../docs/pi_development_workflow_plan.md#inhibited-pair-on-lc-001)
requires separate bench approval, preflight and fresh attendance. Its
permit cannot run a powered case or redeem a simulation claim.

## Two-test sessions in simulation

HIL-8B uses the [HIL-8A design](../../../docs/hil_8a_sessions.md) to exercise
a single synthetic approval, an installation, two independent tests, one
reset between them and one release restoration. Every operation is local.
The real printer still requires the existing attended workflow.

```powershell
.\env\Scripts\python.exe -m tools.qualification.hil preview-session pressure-v1
$run = .\env\Scripts\python.exe -m tools.qualification.hil simulate-session pressure-v1 | ConvertFrom-Json
$run | Select-Object status,items,downloads,resets,recovery,folder
.\env\Scripts\python.exe -m tools.qualification.hil replay-session $run.folder
```

The other profiles are `passive-v1`, `powered-v1` and `powered-v2`. Both commands that accept a profile
require its explicit name. There is no arbitrary sequence, repeat count,
extra action or hardware switch. Exit 0 means a successful preview or a
fully verified simulation. A skipped item, review, failure or unverified
recovery prevents session success. Each simulation creates a fresh temporary
directory. Preserve the whole directory to replay the result.

| Profile | First item | Second item | Evidence per boot |
| --- | --- | --- | --- |
| `pressure-v1` | Startup and dry vacuum | 200 pairs at requested 20 Hz | Initial SAFE, Qt app with in-memory board, final SAFE |
| `powered-v1` | C03 startup and dry vacuum | C04 open-air 200 pairs | In-memory SAFE collector, Qt app, post-vent status, closing SAFE and synthetic independent observations |
| `powered-v2` | C03 startup and dry vacuum | C04 open-air 200 pairs | Same checks with the reviewed v4 identity, shutdown visits and recorder costs |
| `passive-v1` | Four inhibited service cases | Same four cases on a fresh boot | Initial SAFE, four synthetic collector reports, final SAFE |

For [HIL-8E.2](../../../docs/hil_8e2_simulation.md) substitute `powered-v1`
in both preview and simulation. Keep the five SAFE JSON files, both item
directories, parent report and SQLite journal together. The [checks](powered.py)
require separate simulated sensor and mechanical evidence. The plain UART
stream alone cannot supply it. Run `tests/test_hil_powered_pair.py` alongside
the existing batch and interruption suites.

### C03 and C04 with Pressure v4

The HIL-8F rehearsal runs both Python recipes under one simulated
owner. Use the following commands in the Windows worktree. All printer
interfaces are simulated. Keep the session directory for independent replay.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil preview-session powered-v2
$run = .\env\Scripts\python.exe -B -m tools.qualification.hil simulate-session powered-v2 | ConvertFrom-Json
$run | Select-Object status,items,stop,downloads,resets,recovery,folder
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-session $run.folder
```

| Step | Expected behavior |
| --- | --- |
| Install | Check the [reviewed v4 build](../../../docs/hil_8e7g_c02.md#reviewed-c01), two watchdog samples, exclusive reader, idle startup and 30 SAFE results. |
| C03 | Home both regulators, check independent targets, stop and restart, enter dry −1 psi refuel once, return to ambient and +0.5 psi, then stop. Eleven stages, 15 commands and zero dispense starts. |
| Handoff | Verify shutdown, post-vent status, same-boot SAFE, recorder drain and independent fixture evidence. Recheck the sealed result and second reader before a single reset. Require one boot increment and a fresh idle SAFE. |
| C04 | From a new app session, home, preset 1.0/0.5 psi, enable and set 1,300/3,000 µs widths. Request 200 pairs at 20 Hz once, then stop. Six stages and ten commands. Preserve the 30 s host deadline. |
| Close | Check 400 timer completions, 399 adjacent intervals, 199 per valve and five peak records. Require a second shutdown witness, one release restoration, release SAFE and independent final status. |

Each of the two logs has entry SAFE, app and closing SAFE generations,
with 12 shutdown visits each. The profile binds the image and stamp to
the plan. It checks the retained C04 pulses and minimum time for the
other starts against vent opening on the same MCU clock. It retains the
[app timing and resource limits](../../../docs/hil_8e1_powered_session.md#hil-8e2-exit-criteria).
An unresolved C03 review, a failed handoff or an uncertain reset prevents
C04. The C02 venting exception requires its ten-pair trace and export
snapshots. It cannot waive a rejected app sample.

The [C02 owner review](../../../docs/hil_8e7g_c02.md#c02-qualification-decision)
satisfies the C02 prerequisite on this exact build. The joint review
recommends separate restorations. The UART lacks conversion IDs and
cannot establish the independent standstill, switch and valve observations
used in simulation. The 60-second handoff allowance does not replace the
[simulator’s 20 ms freshness check](../../../docs/hil_8e2_simulation.md#when-the-second-test-must-stop).
There is no live powered reset. Use `powered-v1` for the previous v3 rehearsal.

### Standalone Pressure v4 simulation

Use HIL-8G to exercise one app at a time, without a Pi, serial port or
installation. Each command creates a fresh directory. The last command
rechecks a saved run without launching Qt.

```powershell
$c03 = .\env\Scripts\python.exe -B -m tools.qualification.hil simulate startup --pressure-v4 | ConvertFrom-Json
$c04 = .\env\Scripts\python.exe -B -m tools.qualification.hil simulate sustained --pressure-v4 | ConvertFrom-Json
.\env\Scripts\python.exe -B -m tools.qualification.hil replay sustained $c04.folder
```

The app talks to an in-memory board. The recorder data are synthetic.
Both layouts use the same workload, two status counts, timing screens,
shutdown checks and Python assertions. Each app checks three generations
and 36 visits. C03 forbids dispensing. C04 compares all 400 synthetic
starts with the peak records and interval statistics and checks that
the last start precedes venting. A physical app log has only five peak
records. Replay never reconstructs the missing per-pulse trace.

`--pressure-v4` accepts only these two recipes and excludes `--peaks`.
The standalone fixture supplies no physical drain measurement or release
evidence. The Windows postflight tests use a simulated wrapper to check
the first SAFE, live build stamp, final witness and verified restoration.
A failed restoration or a rejected sample still fails the run.

For hardware, follow the [HIL-8H standalone procedure](../../../docs/pi_development_workflow_plan.md#standalone-pressure-v4-apps-on-lc-001).
The [app verifier](app_qualification.py) uses the same Python recipes and
timing checks under the monitored owner. The Pi admits one child, binds
the app to the selected development store and checks the closing SAFE on
the same boot. Windows repeats the assessment from the returned bytes.
The two home messages can arrive in either order. App starts are print
then refuel. C03 also requires the restart, refuel home and vacuum
messages. A missing or extra line fails. Test both cases without a
printer using `tests/test_app_qualification.py`.

The integration pins stay empty. Legacy startup and sustained grants
still refuse v4. Withhold the bench pin to withdraw a stage. Revert the
HIL-8H change and matching Production rebuild together to withdraw the
workflow, preserving original evidence.

### What a pass covers

- [Plan and claims](batch.py) reuse the existing pressure recipes and independent
  command list. One simulation plan binds both items, the image reference,
  fixture, store, limits and recovery. The existing Pi owner runs against a
  temporary SQLite database. Only installation and restoration consume
  transfer requests. The separate `simulated_work_v1` journal reserves each
  next operation and commits reset consumption before changing the fake boot.
- [Owner](batch_simulation.py) starts a fresh child for each test. It sends
  the one-use token through a pipe and checks the clock, parent, child, claim
  and close signal at writes. The owner renews the worker heartbeat while
  supervising the process. A three-second lapse ends that claim. The test
  parent rechecks the first result after the second observer is ready.
  Loss of evidence stops progress. An uncertain reset cannot be repeated.
- [Replay](batch_evidence.py) checks `session.json` against `sessions.sqlite`
  and the two `item-N` directories. Each has an `events.jsonl` claim header
  followed by observations and a separate `pressure-performance.log`.
  The initial idle wait, SAFE inventory, boot count, stamp, recorder,
  application or service checks and final standstill must agree. Repeated
  application HELLO numbers are allowed across boots. A new flash receipt
  cannot substitute for the reset. The observer uses a 1 MiB cap and a
  1.1 second drain. The two items keep independent outcomes even if recovery
  fails. Read `stop` and `recovery` in the parent for failure details.

### What remains simulated

The [bench fixture](../../../tests/fakes/hil_batch.py) supplies machine
identity, protected state, transfer and reset evidence, physical conditions,
SAFE reports, service observations and Pressure v3 or v4 recorder data. The
app path uses real controller methods and a simulated serial peer.
The fixture derives status totals from the simulated stream. Independent
instrument coverage, cable behavior, real heartbeat transport, fixture safety,
physical reset provenance and measured savings still need separate proof.

The 2,700 s ceiling includes 600 s reserved for recovery. The original
`pressure-v1` simulation uses a provisional 340 s transition including SAFE.
Together with installation and both app budgets that leaves 60 s of slack.
Both powered profiles use 390 s for each setup, 600 s per app including
its closing checks and 60 s for handoff. Keep the existing one-action
powered workflow. No simulation supplies measured Pi timing or authority.

Run `.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_batch.py')`
for the original offline session tests. Include
`tests/test_hil_batch_safeguards.py` for the [HIL-8C interruption checks](../../../docs/hil_8c_session_review.md).
A completed session can be copied and replayed. A copied journal cannot
redeem an outstanding permission. An uncertain installation or restoration
keeps the simulated owner in recovery. Inspect its original receipt without
restarting the same session. To remove the simulator revert HIL-8C and
then HIL-8B with their associated build artifacts. Existing machine data,
Pi permissions and live receipt formats are unchanged.
