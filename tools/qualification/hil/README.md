# Python HIL pressure cases

Start in [cases.py](cases.py). Each case pairs a sequence with an independent check.
`sustained(p)` builds a six-stage plan that includes one command for 200 pairs.
`test_sustained(run)` checks saved progress and timing. Neither function has a port
or an operator permit. The [design](../../../docs/hil_2_architecture.md) explains
which measurements come from the controller and which come from the app.

## Try it locally

Use the [Windows worktree environment](../../../docs/windows_worktrees.md) from
the checkout root. These commands run locally. They need no Pi, firmware build,
flash, device path or connected printer.

```powershell
.\env\Scripts\python.exe -m tools.qualification.hil preview sustained
$trial = .\env\Scripts\python.exe -m tools.qualification.hil simulate sustained | ConvertFrom-Json
$trial.observed.windows | Format-Table ordinal,name,command_sequences,elapsed_ms
$trial.observed.perf
.\env\Scripts\python.exe -m tools.qualification.hil replay sustained $trial.folder
```

| Case | Stages | Commands | Coverage |
| --- | ---: | ---: | --- |
| `startup` | 11 | 15 | Home, enable, individual targets, pause, preset, restart, dry vacuum and stop |
| `sustained` | 6 | 10 | Home, preset, enable, widths, 200 pairs and stop |
| `cycle` | 9 | 11 | Three print pressure cycles with the refuel position held at 250 steps. Simulation only. |

- **Preview** expands the entire recipe, including parameters, fixture and stage deadlines. The displayed time budget sums those deadlines and excludes connection and shutdown. The two reference plans must match the existing [attended command lists](../app_pressure_report.py) exactly.
- **Simulate** uses the real application controller, model, frame builder and Qt reader with an in-memory serial peer. The source checkout provides [the board](../../../tests/fakes/pressure_board.py) and [generated recorder data](../../../tests/fakes/pressure_log.py). A new OS temporary folder holds the app log, raw synthetic inputs and report. A failed collection can leave an incomplete trace. Simulation measures neither physical pressure nor valve timing.
- **Replay** reads a saved simulation folder or the root of one completed attended pressure campaign. The latter must contain `timing.json`, `pressure-performance.log` and exactly one `attended-<case>/*/roundtrip.json`. Replay checks the original transaction, suite, image, host checks, SAFE witnesses, restoration records and all three recorder sessions. It never opens serial or changes the inputs. Save stdout to a new external file to retain another analysis. A replay cannot establish the current state of a printer.

Reports identify source, case and check revisions, plan digest, analyzer version,
input digests, original outcome when available, independent app replay and new
findings. Stage event indices are zero-based and inclusive. Elapsed milliseconds
are from first command to last event in the stage. Recorder gaps are in
microseconds. Empty intervals have a count of zero and null statistics.

| Exit | Outcome |
| --- | --- |
| 0 | The offline checks passed. |
| 1 | Collection, evidence validation or a check failed. |
| 2 | Review a screening threshold. Invalid CLI arguments also use 2. |

## Four-well rehearsal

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
terminal record. [Pressure v5](#offline-pressure-v5) adds the MCU evidence.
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
Use the [local preview](../../../README.md#multi-candidate-safe-pilot)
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

## Change a test

To repeat the simulated cycle, change the loop in `cycle_print_pressure`, the
expected number of changes in its check, the case revision and the plan test.
The [builder](plans.py) accepts a bounded subset of application operations.
Changing either reference plan breaks its comparison with the existing command
list. Keep new experiments separate from the approved workloads.

For a new analysis of the same data, change just the check and increment
`check_revision`. Replay the old folder. The check receives frozen observations
and should use assertions and return nothing. Optimized Python is rejected.
Missing or inconsistent evidence prevents a pass even if the case check would
accept it. For example, a report of 75 completed and 0 remaining during a
200-pair command passes the old monotonicity check and fails the new sum check.
The positive fixture reports 75 and 125.

The recorder verifier enforces counts and minimum gaps. The separate
[review thresholds](../../../docs/tmc2208_production_reliability_plan.md#L558)
screen peak gaps, rate and selected latency measurements. Host ACK and status
peaks appear in both modes. Only archived bench runs use Pi host timing thresholds.
Stalls and stage deadlines apply in both modes.

## Replay a delayed pulse

Use the version 2 [HIL-6D experiment](../../../docs/hil_6d_timing.md) to see
how one delayed start can affect both same-valve intervals. The synthetic
workload deliberately returns exit code 2 for review. Both commands run offline.

```powershell
$trial = .\env\Scripts\python.exe -m tools.qualification.hil simulate sustained --peaks | ConvertFrom-Json
$trial.peak_windows.print.ending_pulses | Format-Table ordinal,gap_us,reg_ms,stale_ms,mixed_ms,other_ms,start_age
.\env\Scripts\python.exe -m tools.qualification.hil replay sustained $trial.folder
```

The example checks the numbered log against all 400 starts in `pulses.json`.
Its per-pulse waits are invented. Earlier captures retain their original
aggregate checks. The [HIL-6E bench child](../../../docs/hil_6e_verification.md)
selects version 2 by its exact image digest. There is no live `--peaks` option.
For archived v2 through v4 app runs, replay reads the recorder rows, checks the
two status counts and re-evaluates resource headroom across all three
sessions. Only a synthetic replay uses `pulses.json`. The train comparison
reports the measured number of adjacent gaps over 75 ms for v2. A v1
comparison leaves that count unknown. Neither establishes a cause.

## Investigate rejected readings

Use `python -m tools.qualification.hil replay sustained <archive>` in the
worktree environment. A failed run stays failed. Compare `original` (the
application), `original_assessment` (the timed campaign) and `status`
(the current replay). A verified rejection returns exit code 1. Examine
`pressure_rejection.sessions` for the print and refuel counters and the
maximum time between accepted readings. A null `first_rejection` means
the old recorder cannot identify the cause. A false `recorder_digest_bound`
means the old timed report had no saved digest to check against the log.

The [v3 recorder](../../../docs/hil_6e3d1_rejections.md) requires the
[reviewed bench image](../../../docs/pi_development_workflow_plan.md#pressure-performance-capture).
A failed v3 rejection replay also requires the original rejection record.
Run `python -m pytest -q tests/test_pressure_rejection_log.py` to check
its fault examples. The existing v2 bench pin and thresholds still apply.

## Pressure v5 qualification replay

Use the [HIL-9F batch](../../../docs/hil_9f_candidate.md) from a source
checkout with the archived HIL-9E Pressure binary at
`firmware/artifacts/pressure/LabCraft_firmware_pressure.bin`. A new build
has a different stamp and cannot replace it. The preview verifies the
source and bytes and lists all six workloads with admission closed.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil preview-v5
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-v5 C03 $folder
```

The second command takes one saved offline case. The folder contains
`observations.json` with exactly four fields. Use
[the example generator](../../../tests/fakes/pressure_candidate.py)
and [reader tests](../../../tests/test_pressure_candidate.py) for the
complete input shapes. Preserve raw observations and independent IDs.

* `case` matches the selected C01, C02, C03, C04, D01+D02 or D03.
* `baseline` holds the release state SHA-256 and the original sealed
  state and SAFE evidence, as in the inhibited workflow.
* `item` contains the sealed entry SAFE, observer with raw CP2102 bytes
  and diagnostics, start and drain times, and the closing SAFE witness.
  C02 uses its FULL boot and build witnesses instead of a closing SAFE.
* `work` holds the four service cases for C01, the probe, train,
  confirmation and trace digest for C02, or the app event stream.
  Supply no verdict, grant, synthetic EXIT or assumed clock offset.

The preview returns 0. Replay returns 2 on review and 1 on invalid
evidence. Review leaves custody, restoration, hardware observations and
sign-off open. These inputs cannot serve as an attended-session journal.
The CLI has no transport, firmware installation or live approval mode.

[HIL-9G](../../../docs/hil_9g_c01.md) uses the same decoder in the
separate [C01 bench workflow](../../../docs/pi_development_workflow_plan.md#c01-on-lc-001).
[HIL-9I](../../../docs/hil_9i_c02.md) uses it for a separately authorized
[C02](../../../docs/pi_development_workflow_plan.md#c02-on-lc-001) on the same image.
C01 checks six empty EXIT summaries and C02 checks three. Neither
exercises a vacuum exit. [HIL-9K](../../../docs/hil_9k_c03.md) requires
an empty summary in each C03 SAFE and a complete EXIT in the app generation.
[HIL-9M](../../../docs/hil_9m_c04.md) requires three empty EXIT summaries,
200 starts per port and 400 timer completions for C04. D12 requires
three empty EXIT summaries, zero pulse starts and regulator arm attempts
only in the application generation. C03, C04, D12 and D03 use
[one clock comparison](../../../docs/hil_9m_c04.md#comparing-the-two-clocks)
for shutdown and any EXIT. The host gap and pulse limits stay unchanged.
The supervised check and offline replay share the same pressure, shutdown
and EXIT assessment. Only the bench workflow verifies the operator grant,
predecessor, session ownership and release.

## Offline Pressure v5

[HIL-9E](../../../docs/hil_9e_exit_evidence.md) adds four raw refuel
conversions and the EXIT outcome to the standard Pressure debug log.
The [reader](exit_evidence.py) validates the complete CP2102 stream
against one local image. It keeps the v4 shutdown and peak checks.
It cannot start a session, extend a permit or qualify the printer.

Use the saved bytes and independently established identities. Supply
the HELLO sequence numbers in order, the boot count and, for C03 or
D03, the app HELLO P2 motion session. For example, given those inputs
for D03, the following extracts the terminal readings.

```python
from tools.qualification.hil.exit_evidence import review

result = review(observer_bytes, image=pressure_image_bytes, case="D03",
                boot=boot_count, runs=hello_sequences, regulator_session=hello_p2)
exit_record = result["sessions"][1]["vacuum_exit"]
print(exit_record["sample_ids"], exit_record["raw"], exit_record["published_ms"])
```

Missing evidence raises an error. A clean decode returns `review` and
`physical_qualification=False`. C03 requires the pre-staged ambient
target. D03 requires direct Restore/Close. No synthetic record or
host ACK time substitutes for a board observation. The reader cannot
validate the actual app sequence, dwell or physical response on its
own. Use the [offline regression tests](../../../tests/test_pressure_exit_log.py)
for example inputs and refusal cases.

## Offline Pressure v4

[HIL-8E.7e](../../../docs/hil_8e7e_recorder.md) records a short window on
each side of the shutdown vent commands. The preview remains offline.
[HIL-8E.7f](../../../docs/hil_8e7f_c01.md) and
[HIL-8E.7g](../../../docs/hil_8e7g_c02.md) use separate C01 and C02
grants for the final image. The owner and independent replay use
the same decoder. Only the C02 verifier with a matched trace can record
a [shutdown venting note](../../../docs/hil_8e7g_c02.md#c02-shutdown-venting-note)
in `details.vent_spike`. The receipt includes the rejected reading and
actual gap. Any other rejection in a complete matched capture leaves
`rejected_samples` on the failed item without a successful receipt.
Exercise the synthetic examples from the worktree root.

```powershell
.\env\Scripts\python.exe -B -m pytest -q tests/test_pressure_shutdown_log.py tests/test_pressure_rejection_log.py tests/test_c02_qualification.py
```

For local analysis, pass the ordered IDs from the session and the build
identity derived independently from the reviewed image. The following
function reads an open-air recording. It never opens a serial port.

```python
from hashlib import sha256
from tools import hil_pilot_contract as contract, pressure_performance_log as perf


def review_shutdown(log_path, image_path, run_ids):
    image = image_path.read_bytes()
    build = (sha256(image).hexdigest(), contract.pilot_build_stamp(image))
    return perf.verify(log_path, run_ids, open_air=True, export_points=True,
                       recorder_version=4, recorder_build=build)
```

A complete rejected capture raises `perf.RejectedSamples`. Inspect
`exc.evidence["sessions"]` for the affected generations while preserving
the failure. Each `shutdown` record includes raw TIM5 endpoints and
chronological visits. Pin values are true, false or unknown. A decoder
result alone cannot establish which firmware was installed or qualify
a session. Never derive the expected IDs or build from the log itself.

## Attended pressure cases

Only `startup` and `sustained` are connected to the existing
[attended pressure workflow](../../../docs/pi_development_workflow_plan.md#attended-app-pressure-checks).
Use its timed wrapper and exact recorder bench revision for dry runs and
authorized collection. The offline CLI has no hardware switch.

The first candidate SAFE uses the [shared Pressure v2 and v3 startup](../../../docs/pi_development_workflow_plan.md#shared-pressure-v2-startup)
on the reviewed image. Recipes own only the workload and its assertions.
Do not add a HELLO, startup delay, permit handling or recovery command to a
case. App connection and regulator startup still exercise the real controller.
See the [framework audit](../../../docs/hil_6e3b1_audit.md) before adding a
new adapter.

1. Windows expands the recipe. [Admission](attended.py) checks it against the
   independently maintained command list. The Pi checks the plan identity
   from its own checkout before flashing. The single-use permit binds it to
   the existing action, image, machine and SAFE run.
2. The collector checks the binding before opening the UART. The app executes
   the frozen stages through its existing frame guard and shutdown path.
   A contradictory count such as 75/0 stops the workload immediately.
3. After close, the collector and Pi owner check the app events. The timed
   wrapper verifies the witness, released restoration, final status and
   recorder capture before calling the same check used for offline replay.
   A passing app report alone cannot pass the campaign.
4. Inspect `timing.json` and its `hil` assessment. Exit 2 can indicate review
   or failure. A review blocks sign-off. No automatic retry or second case
   follows. Replay the original folder with the offline command above.

To roll back the integration, revert the HIL-4 change on the development
branch and retire its bench candidate. Any interrupted hardware session must
complete the documented released recovery independently of source changes.

## Diagnostic coverage

[HIL-5C](../../../docs/hil_5_diagnostics.md) checks the 100-entry registry,
SAFE membership, build guards and active manifest consumers. It can also
compare two archived 200-pair runs or screen ordinary historical FULL summaries.
All commands read local files only. Supply the original external evidence paths.

```powershell
.\env\Scripts\python.exe -m tools.qualification.hil.assessment
.\env\Scripts\python.exe -m tools.qualification.hil.assessment --trains $referenceFolder $candidateFolder
.\env\Scripts\python.exe -m tools.qualification.hil.assessment --full $motionJson --full $pressureJson
```

Exit 0 reports a completed comparison, 1 indicates invalid evidence or a
failed source result, and 2 retains review flags. Inspect the JSON for the
original verdicts, input digests and missing observations. The inventory
alone makes no hardware claim. The FULL reader expects the 28-row ordinary
factory inventory or the 10-row pressure regulator suite. A single summary
cannot prove endpoint or transition parity.

[Factory checks](factory.py) compare independent observations against
the 2002 and 2214/2215 summaries. The [pulse analysis](peaks.py) accepts
verified short-run observations, synthetic time series and version 2 peak records.
See [the examples and failure cases](../../../tests/test_hil_assessment.py).
No additional live cases or permissions are introduced.

## Other comparisons

[Replay-only helpers](comparisons.py) have [synthetic examples](../../../tests/test_hil_comparisons.py).
They are outside the pressure CLI.

- **Valve 2475** checks one matched set of 2473, 2474 and 2475 from a FULL 2499 report. The caller supplies the campaign's build, selector and run binding. A matching failed aggregate stays failed. Failed home and missing prerequisites are ineligible for the ordinary calculation.
- **Motion 2002** checks both retired XY endpoints against the recorded reference, 0–450 bounds and four-step maximum error. The 4,000 Hz comparison excludes the 30,000 Hz app path. SAFE and Developer rejection coverage stay in place.
- **Tracked arrays** use the real M6B schema 3 reader. [Dispatch replay](tracked.py)
  checks immutable copies of the plan, checkpoint and progress before and
  after one command against raw result bytes, well credits and subsequent sends.
  Missing receipts allow only a check that progress stayed blocked.

### Tracked dispense and restart tests

Run the [offline array suite](../../../tests/test_hil_tracked_array.py) with
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_tracked_array.py')`.
The fixture starts a two-well array with a tracked ten-pair request for A1.
It supplies synthetic status through the application's queue and writes only
temporary experiments. A fresh model reopens those files for recovery tests.
Neither the pressure CLI nor the attended catalog exposes this fixture.

For example, a test can supply a cancelled dispense between valves, then
check the recorded evidence independently.

```python
def test_between_valves(trial):
    trial.status(_outcome(seq=trial.seq, counts=(6, 6, 5, 5), phase=18, reason=2))
    cases.test_interrupted_well(trial.capture().replay())
```

Counts are print starts, print completions, refuel starts and refuel completions.
Changing the third count to six requires the unverified refuel phase. A lost
receipt is different from either case. Use `capture.check_unresolved()`
to verify containment without making any delivery claim.

The [original HIL-5B conflict](../../../docs/hil_5_recovery.md) is covered
by a passing regression. A later contradiction can still be lost if storage
fails after a partial was retired. See [the restart case](../../../docs/hil_6c1_verification.md#r2-a-later-dispute-can-be-lost-across-restart).

### Checking M7B and M8 together

The [offline export tests](../../../tests/test_hil_integration.py) use a
real recovery JSON file and a redacted connection-loss ZIP from the same
simulated command. Run them alongside the tracked array suite.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_integration.py','tests/test_hil_tracked_array.py')
```

For the first interrupted allocation, compare each export separately with
the original dispatch and saved evidence. Supply the recorder session,
reader generation and snapshot ID observed at the loss.

```python
dispatch = trial.capture(reopened_experiment)
check_recovery(dispatch, report)
check_incident(dispatch, manifest, bodies,
               session=session, generation=generation, snapshot_id=snapshot_id)
```

[Both checks](integration.py) reject conflicting wire results. The incident
check covers the pending command before review. The recovery check uses the
original plan revision. A separate test verifies the later head change and
preserved volume estimate. See the [M9 matrix](../../../docs/hil_5d_qualification.md)
for outstanding hardware measurements and the recovery blocker.

### Checking interruption and recovery faults

[HIL-6E independent verification](../../../docs/hil_6e_verification.md)
covers the original eleven findings and the [HIL-6C.1 follow-up](../../../docs/hil_6c1_verification.md).
The [boundary tests](../../../tests/test_hil_recovery_boundaries.py) exercise
acknowledged sequence reuse, buffered receipts, failed checkpoint replacements
and restart in disposable experiments. All three old expected failures are
now required passes. The result assumes one ordered status stream per session.

For focused checks run
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_peak_log.py','tests/test_hil_recovery_boundaries.py','tests/test_hil_experiment_recovery.py','tests/test_hil_reliability.py','tests/test_hil_offline.py','tests/test_hil_assessment.py','tests/test_hil_comparisons.py','tests/test_hil_tracked_array.py','tests/test_hil_integration.py','tests/test_app_pressure.py','tests/test_pressure_performance_log.py')`.
The [combined firmware gate](../../../firmware/AGENTS.md) still applies to HIL tooling changes.
The existing attended wrapper remains the only supported live pressure entrypoint.
No firmware test has been removed. Rollback consists of reverting this isolated tooling
change with its same-build artifact. No printer-side rollback is needed for offline use.
