# Application restructuring

Use the [code map](repo_map.md) to trace an action before splitting a shared
file. Start independent changes from the same reviewed commit in separate
[Windows worktrees](windows_worktrees.md). Give each source file and its
focused tests one owner. Keep the before and after checks comparable.

## Provisional roadmap

Keep one owner for each behavior. Reassess a boundary when the next change
would require editing more than one owner. Use the [inventory](#remaining-responsibilities)
to locate the code and [select checks by behavior](#selecting-checks-after-extraction).

### Development baseline and reliability handoff (M40)

Continue this work from `codex/printer-development`. Its starting point
`9767460c` includes `codex/python-hil-framework` (`2e30cb53`) plus 153 commits.
Branch independent changes from the same reviewed revision. Use one operator
example, check the changed behavior, then review the combined result.
[Select checks by behavior](repo_map.md#choose-an-existing-test). Reserve the
[release inventory](release_process.md#release-test-coverage) for the actual
candidate.

Keep `codex/reliability-release-validation` (`9934e9d9`) as an unqualified
reference. Its four changes beyond `codex/tmc2208-production-reliability`
(`8f6cbb8c`) are represented in development. GPIO cleanup, the 2 KiB stack
reservation and its resource checks match. Home and Guided Optics have the
new guards. Reconcile any later release edits before selecting the candidate.

#### Water96 evidence (M41)

**Use one attended LC-001 trial on the selected Production candidate.**
The M43 attempt at `30442ce9` completed candidate SAFE and restored release
SAFE (30/30 each). The operator reported a successful Home and a refused
pickup before motion. No calibrated print completed. The old warning hid
the specific reason. A partial status frame reproduces that warning offline,
but the original cause remains unknown. For M44, [Load Water96](../tools/qualification/hil/water96_design.py)
prepares the design in the admitted app. Use the read-only status lookup
in the attended procedure for diagnostics.
Defer a separate run of the older app. Reuse the [CSV](../tools/qualification/Water96.csv)
and operator checks from `codex/water96-operator-qualification` (`f74ec3b8`).
M42 aligns the [launcher](../tools/hil_pilot_contract.py) and Pi checks on
the Production image (`ca226aaf`) and v1.3.1 restoration (`ff40b46f`).
The original trial (`1746e957`) and earlier launcher (`d39162bb`) used
different images. Keep grants and results with their original revisions.
The [attended procedure](pi_development_workflow_plan.md#attended-production-operator-print)
still needs the exact pushed app, verified Pi state and a fresh session.

| Step | Offline evidence | Attended check still open |
| --- | --- | --- |
| Setup and Home | [Home tests](../tests/test_machine_homing_lifecycle.py) cover refusal and cancellation. [Guided Optics](../tests/test_guided_optics_wizard.py) waits for Home to complete. | Verify the [Pi preflight](pi_development.md), attended grant, app, image readback, SAFE, isolated store and released geometry. Home with the gripper empty. Observe Y travel, switch response and backoff. Stop before pickup on an anomaly. The original procedure excluded a Home retry. |
| Import and calibrate | [Qt import](../tests/test_import_apply_transaction.py) finalized one 1 x Water stock in droplet mode, one replicate, rows A–P in columns 1–6 of `shallow-384_well_plate`. Printed and final volumes were 90 nL, tolerance 0 nL. | Check the same layout and sole active stock. Verify grip after slot 1 pickup. Use **Calibrate Printer Head** with the imager. Apply the measurement to this head and experiment. Check recalculated counts and available fluid. |
| Print and pause | [Qt](../tests/test_import_apply_transaction.py) picks up slot 1, applies a simulated measurement, pauses during dispense 48, checks the hold and 48 saved credits, then resumes, parks, unloads and reopens. [Mock serial](../tests/test_array_pause_dispatch.py) covers late receipts. | Pause once during the print. Observe the hold, deliberately Resume and check that no credited well repeats. Verify completion, park, deposition and return to slot 1. |
| Reconcile | A [separate memory-only run](../tests/test_hil_rack_array.py) matches 96 encoded commands and simulated receipts to pending wells, credits and reopened files. [Changed evidence](../tests/test_hil_tracked_array.py) exercises refusals. | Reopen the one new completed experiment. Match head, stock and calibration to the plan, all 96 saved counts to their targets and the clean checkpoint to that revision. Compare the receipt trace and app log. Keep faults, uncertain deposition and missing, conflicting or truncated evidence open for review. |
| Close | [Rack tests](../tests/test_rack_transfers.py) cover interrupted handoffs. | After app exit, confirm the head is unloaded, motion has stopped, the machine is vented, Z is safe, motor power is inhibited and reset is safe. [Preserve the hold](rack_transfer_recovery.md) if uncertain. Verify restored release bytes, SAFE 30/30, bench exit and final Status with no related processes. |

After app exit the [session owner](../tools/operator_print.py) checks
`water96.jsonl` against the one new completed experiment. Use the same
[offline replay](execution_plan_v1.md#checking-a-complete-pass-offline)
to revisit individual wells. The older `water-events.json` lacks the saved
intents needed for this check. Record observed liquid separately.

**Repeat offline.** The initial 9 nL design gives ten drops per well.
The import check supplies 10 nL directly and reads back nine (864 total).
The two full rehearsals use the simulator’s 18 nL response at 1,800 µs and
expect five per well (480 total). Only the Qt run uses the calibration
dialog. Keep the default Water fill label to exercise stock identity. The
UI may list a zero-drop fill row. On the printer use the measured result
and its saved plan, never these simulated settings or counts.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_import_apply_transaction.py',
    'tests/test_hil_rack_array.py', '-k', 'water96'
)
```

#### Offline Water96 scenarios

Use the [simulated window test](../tests/test_water96_array.py) to exercise
the existing setup, pickup, imager, Start, return, Home Position and
Disconnect controls. Run from a Windows worktree with its own environment.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_water96_array.py',
    'tests/test_water96_scenario.py', 'tests/test_water96_array_evidence.py'
)
```

For a shorter run, keep only the first test file and add
`'-k', 'uninterrupted or selected or multiple or stop'` to the argument
array. The stop selection also exercises a changed checkpoint.

| Simulation | Argument to `install_pickup` with calibration and printing enabled |
| --- | --- |
| Continuous | `scenario=Water96Scenario()` |
| Pause after B3 is credited | `scenario=Water96Scenario(pauses=(well_threshold("B3"),))` |
| Pause and resume three times | `scenario=Water96Scenario(pauses=(16, 52, 80))` |
| Stop After Well and deliberately Resume Print | `scenario=Water96Scenario(stop_after=24)` |

Import both helpers from [water96_scenario](../tools/qualification/hil/water96_scenario.py).
The trigger is a **minimum completed count** in alternating row order.
B3 is the tenth well. A dispense in progress can settle before the hold.
Read both `requested` and `actual` in the test's `water96-scenario.json`
under the runner's temporary pytest directory. An actual count of 11 for
a request at 10 records a later hold. It cannot prove a pause inside B3.
Thresholds run from 1 through 95. Pauses must increase and a stop uses a
separate run. If one pause already reached the next threshold, the driver
refuses to report two distinct pauses there.

The driver checks the saved boundary before continuing. Stop After Well
must reach Resume Print with no pending dispense. A changed checkpoint
blocks continuation. The tests compare actual button presses, executed
wells, completion, return and reopened progress. The summary alone cannot
prove the command sequence, valve timing or delivery.

Supplying a scenario requires the app simulator. Omitting it retains the
original one-Pause workflow after at least 48 credits, including its
separate attended receipt checks. No simulator schedule grants access to
the printer. See [which qualification checks remain](m9_qualification_plan.md#choosing-the-next-check).

For a pause **during** dispensing or a head change at a settled stop, run
these focused offline cases.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_water96_active_pause.py',
    'tests/test_water96_recalibration.py', 'tests/test_water96_recalibration_evidence.py'
)
```

* [Pause during B6](../tests/test_water96_active_pause.py) uses the Qt
  Pause dialog with an in-memory serial peer. The peer reports two of
  five drops and holds that total across two paused updates. No credit
  is due until the terminal receipt. Resume Entire Array finishes all
  96 wells even with a duplicate receipt. Finish Current Well and Stop
  ends at seven credits after the queue clear. Read `active-pause.json`
  in each test directory. These injected statuses cannot establish MCU
  timing or physical ejection.
* [Recalibrate before Resume Print](../tests/test_water96_recalibration.py)
  requests Stop After Well at 24 credits and verifies the actual settled
  count. The window returns and reloads the head or selects a same-stock
  spare through Swap. The fixture supplies the spare. Cancel must preserve
  the checkpoint. Applying a changed measurement requires a reason and
  confirmation. Completed wells retain five 18 nL drops and remaining wells
  receive ten 9 nL drops after deliberate Resume. The
  [evidence check](../tools/qualification/hil/water96_recalibration.py)
  compares the checkpoint with saved revisions, progress, both keys and
  calibration history after return, park, disconnect and reopen. Read
  `water96-reload.json` and `water96-replacement.json` for the actual split.

#### Offline Water96 interruption and restart

These cases start with six credited wells and a tracked five-pair request
for B6. Use the memory-only serial peer and temporary experiments.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_water96_reset_hold.py',
    'tests/test_water96_review_resume.py', 'tests/test_water96_completion_restart.py'
)
```

| Interruption | Expected result after opening the saved experiment |
| --- | --- |
| [Reset while dispensing](../tests/test_water96_reset_hold.py) | Without a terminal result, or with an incomplete valve pair, B6 remains on hold. The six earlier credits survive. Late success from the previous session cannot authorize review or Start. |
| [Two completed pairs](../tests/test_water96_review_resume.py) | A restart before verification keeps the hold. After verification the Qt review offers two pairs. Cancel preserves the files. Approval credits them once without printing. A separate Resume Print sends three pairs to B6 and five to each of the other 89 wells. |
| [Interrupted completion write](../tests/test_water96_completion_restart.py) | The app requests a queue clear and sends no further dispense. The test disconnects before the clear acknowledgement. Without a committed checkpoint, even five saved drops cannot authorize a retry. After it commits, B6 is complete and B5 still needs five drops. |

The runner writes `water96-hold-*.json`, `water96-reviewed.json` and
`water96-completion-*.json` in the corresponding temporary test directories.
The tests inject reset reports and host write errors, reopen the files in
fresh models and use simulated machine readiness. The reviewed case checks
each resumed frame against the outstanding count and replays its receipt.
These tests cannot establish physical reset behavior or liquid delivery.
For an actual interruption follow [print recovery](print_recovery.md#review-an-interrupted-plate).

**Wider release scope.** Reuse matched results across the [reliability
matrix](tmc2208_production_reliability_plan.md#qualification-matrix).
The review at `9934e9d9` (`docs/m9c2_release_scope.csv`) classified 47 of
the [49 cases](m9_qualification_matrix.csv) as essential (including provisional
D03), E05 as conditional and C05 as deferred. One run can support several claims. Keep the
[Pressure diagnostics](hil_9s_tracked_resources.md) and Production results
separate. Retain the [B08 offline verification](hil_6f2_integration.md).

The paused trial leaves G01's **uninterrupted** loaded baseline open,
including [independent per-well measurements](m9_qualification_plan.md#acceptance-gates-for-the-matrix)
with known uncertainty.
Reconcile the [remaining cases](m9_qualification_plan.md#coverage-of-the-parent-matrix),
including both regulators' software and extent returns, loaded pressure
and timing, history under traffic, interrupted delivery, fault recovery,
recalibration and exports. Record the owner decision at H02. Use the
[release inventory](release_process.md#release-test-coverage) for the
matched app and firmware, including upgrade, failed update, data preservation
and rollback.

#### Offline results and limits

The default suite at `9767460c` took 75 min 37 s on Windows. It recorded
10,439 passes, 89 failures and 211 skips. After fixes and restoration of
[historical Git inputs](windows_worktrees.md), 85 of those exact cases passed
in focused reruns. The full suite was not repeated on the integrated revision.
The three [shell timing cases](../tests/test_hil_crash_retest.py) still need
working Git Bash. The [wrapper argument test](../tests/test_timed_safe_pilot.py)
still needs Windows PowerShell with registry access. The equivalent PowerShell
7 dry run passed. Keep all four open for candidate validation.

The 289 D04 tests took about 17 minutes. Seven selected Qt workflows took
about 64 seconds combined. Use these observations to select local checks.
They do not set acceptance limits.

Three Water failures reported a status queued at the end of a save. A fresh
simulation reproduced a matching terminal report arriving during persistence.
Replay at `a4508885` still requires a drained reader at credit and validates
the queued report before dispatch. The original queued bytes were unavailable.
Two other cases, launch postflight and bad debug, passed on rerun without a
confirmed cause for the earlier clearance failures. Preserve the original
results. If either recurs, retain the worker error and serial trace.

### Integration rehearsal (M31 and M40)

With both local histories available, `git merge-tree --write-tree --name-only 9767460c 9934e9d9`
reproduced M31's 22 conflicts. Of 82 release paths changed since `4ba2d0f8`,
34 already match, five resolve to development unchanged and 21 merge cleanly
with documentation changes. Review the remaining 22 by behavior.

| Conflicts | Resolution |
| --- | --- |
| Six app files and six tests | Preserve positioning refusal, [Pause](#pause-and-the-next-dispense), [rack recovery](#rack-recovery) and full Home admission. Guided Optics waits for completion before opening the gripper. Regulator Home alone cannot establish simulated XYZ. |
| Three firmware sources, one host test and the binary | Preserve Pressure v5 diagnostics, watchdog and vacuum exit guards. The 337,968-byte images differ only in five timestamp characters. Verify Production and Pressure builds separately. |
| Five documents | Reconcile the README, firmware map, qualification matrix, watchdog notes and recovery audit with the 21 clean edits. Keep evidence tied to the original app, image and fixture. |

**Avoid automatic conflict preferences.** In the rehearsal, `-Xours`
reintroduced a local `_OperatorPause` that shadowed the imported
[OperatorPause](../FreeRTOS-interface/OperatorPause.py). The [Resume test](../tests/test_array_pause_dispatch.py)
`test_resume_waits_for_matching_active_well_feedback[retired-separate-depth]`
failed because the Qt callback called a missing `observe` method. The same
case passed on M30. Check clean hunks inside conflicted files.

Water96 has the same app tree as `9934e9d9`. Merging it would also change
Pi session handling and replace the firmware image without a conflict.
Review operator Home, import and [app pins](../tools/hil_pilot_contract.py)
individually. The saved Home waypoint at 500 differs from the final Home
backoff at 250.

If release ancestry needs to be joined, rehearse on a disposable branch
before qualification. Review new release changes first. Resolve by owner
and compare the whole tree against development.

- Repeat the affected checks. On M30, 414 offline cases passed. The
  [Water rehearsal](../tests/test_hil_d04_session.py) saved A1 through D1
  across Pause and Resume. Reporting the 500-unit waypoint in place of the
  250-unit Home backoff stopped a separate run before pickup. For a new
  interruption, follow the [Water pilot](hil_10b_water_session.md#add-or-run-one-interruption)
  and select the affected stage.
- For firmware changes, include affected host and build checks. If a path
  regresses, discard the trial and isolate the fix. Qualify the actual
  integrated revision before promotion.

### Calibration selection and plate assignment

M27 removed 18 earlier definitions of 15 methods in three classes. None
was read during class construction. The surviving definitions match the
ones Python used before the cleanup. Follow these paths for the next edit.

- **Calibration results.** In [DropletImagingDialog](../FreeRTOS-interface/CalibrationClasses/View.py),
  `populate_summary_table` refreshes the model and restores the selected
  result through the sorted, filtered proxy. Check [identity and fallback](#calibration-results)
  when measurements match, Load without Apply and a failed save followed by retry.
- **Plate assignment.** In [Model.py](../FreeRTOS-interface/Model.py),
  `Model.load_experiment_from_model` uses the stored seed for automatic
  placement. The [editor](../FreeRTOS-interface/View.py) normally clears the
  seed when randomization is off. `ExperimentModel.get_random_seed` returns
  a stored seed even when the flag is false. Explicit well IDs bypass shuffling.
  For changes to `_has_runtime_assignments`, include the
  [rebind and reload cases](#m26-baseline) since the focused refresh tests
  substitute parts of that path.

### What to consider next

1. If another result selection change requires editing dialog and table code,
   try putting the visible-row lookup on the existing [summary proxy](../FreeRTOS-interface/CalibrationClasses/CharacterizationResults.py).
   Keep the dialog in charge of signals, Load, Apply and retry. Keep the
   lookup local if the move still needs the dialog or just forwards calls.
2. For a recovery change, follow one operator action through [pause](#pause-and-the-next-dispense),
   [reload](#interrupted-dispense-recovery), [rack review](#rack-recovery)
   or [gantry and regulator recovery](#gantry-and-regulator-recovery).
   Keep dispatch, saved credits and command retirement with their current
   owners. Extend the closest check below for a missing observation.
3. Defer broader splits until an edit needs the boundary. For camera or
   motion ownership check [launch refusal](../tests/test_plate_calibration_launch_safety.py)
   and [cleanup](../tests/test_droplet_camera_trigger_cleanup.py). For transport,
   check [reader failure](../tests/test_serial_reader_failures.py), stale and
   duplicate replies and [recovery](../tests/test_transport_recovery_interlocks.py).
   For window or update workers check [signal lifetime](../tests/test_controller_signal_scoping.py),
   [requests](../tests/test_app_update_request.py), teardown and rollback.

At review, record elapsed time, regressions found and which files, fixtures
and tests a second change would need. Check callers before removing compatibility
names. Use the [full release checks](release_process.md#release-test-coverage)
before releasing to users.

### M26 baseline

Offline checks at `de1cfd63`. Times are individual pytest runs, excluding
wrapper startup. Use the [worktree runner](windows_worktrees.md). Choose the row
for the change. The recovery checks are examples for work on that path.

| Behavior | Targets | Observed |
| --- | --- | --- |
| A. Selection, Load and Apply | [Summary table tests](../tests/test_droplet_imaging_summary_table.py) | 52 passed in 8.65 s |
| B. Placement, refresh and reload | [Automatic](../tests/test_experiment_assignment_auto.py), [manual](../tests/test_experiment_assignment_manual.py), [plate signals](../tests/test_plate_format_change_signal_once.py) and five [runtime cases](../tests/test_experiment_model_runtime_refresh.py) | 24 passed in 5.28 s |
| Recovery reference | [Rack](../tests/test_rack_transfers.py) `test_no_hardware_application_roundtrip` and [regulator](../tests/test_regulator_recovery_workflow.py) | 5 passed in 7.81 s |

For M27 each owner ran the corresponding group before and after cleanup.
Both groups passed. At `abb8654e` all 76 cases passed together in 11.99 s
with the same 62 Qt deprecation warnings. Recovery was unchanged and those
five examples were omitted.

Run B from the repository root. Name the five individual cases so a global
filter cannot drop the other three modules.

```powershell
$refresh = 'tests/test_experiment_model_runtime_refresh.py'
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q',
    'tests/test_experiment_assignment_auto.py',
    'tests/test_experiment_assignment_manual.py',
    'tests/test_plate_format_change_signal_once.py',
    "${refresh}::test_refresh_runtime_after_plan_change_rebinds_keys_and_emits_well_refresh",
    "${refresh}::test_apply_droplet_volume_for_option_without_assignments_skips_runtime_rebind",
    "${refresh}::test_apply_fill_droplet_volume_without_assignments_skips_runtime_rebind",
    "${refresh}::test_mutable_calibration_without_key_write_still_rebinds_runtime",
    "${refresh}::test_reloading_after_calibrated_volume_apply_uses_saved_effective_counts"
)
```

For current recovery checks, see [rack review](#rack-recovery) and
[gantry and regulator recovery](#gantry-and-regulator-recovery).

### Selecting checks after extraction

From `e2375e9d` to `de1cfd63` the [six large files](#remaining-responsibilities)
shrank from 133,730 to 121,924 lines. Across all tracked Python under
`FreeRTOS-interface`, the file count rose from 97 to 136 and the net change
was +697 lines. These counts cannot tell us how fast an agent can make a
correct edit.

M18 compared single-file recommendations at `86e55f9d` for the 37 Python
modules added under `FreeRTOS-interface` since `e2375e9d`. For each mapped
module, compare its path and its original owner separately with the
[same selector](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane).

| Result | Interpretation |
| --- | --- |
| 19 modules had registered workflows | Median suggestions fell from 11 to 2. Seventeen lists shrank and two stayed at one. |
| 13 mapped modules added a relevant scenario | Searching only by the original owner would miss that coverage. |
| 18 modules had no registered workflow | Use the [direct checks](repo_map.md) or an appropriate separate simulation. |

The 19 comparisons produced 207 suggestions for original owners and 31 for
extracted modules, counting repeats across edits. These are suggestions.
Actual time depends on the cases selected, setup and test duration. A shared
file edited alongside a focused module can bring the broad list back.
Inspect what changed in the shared code before expanding scope.

At `de1cfd63`, the same single-path check found 20 of 39 added modules
with a registered scenario. `View.py` suggested 15 and `Model.py` 11.
`RackTransfer.py` suggested only the two-stock run and
`regulator_recovery_bar.py` suggested none. Neither result points to the
[direct recovery checks](#m26-baseline). Register a workflow only for
behavior it exercises.

### Earlier integration evidence

M19 covered [editor reload](sil_virtual_workflow_operator_runbook.md#randomized-calibrationreload-lifecycle),
[calibration](../tests/system/test_virtual_workflow_matrix_execution.py)
and [progress locks](../tests/system/test_virtual_workflow_m13_exploration_execution.py).
Compare designs with saved inputs and exported concentrations with planned
volumes. A calibrated active plate needs the original
[checkpoint](../tests/test_saved_plate_recovery_integrity.py) even at zero progress.
For calibration settings, try the small [pass specification](../tests/system/test_virtual_print_array_384x10_composed.py)
before scheduling a [384 × 10 run](sil_virtual_workflow_operator_runbook.md#384-by-10-stress-recipe).

M20 and M21 traced [pause](#pause-and-the-next-dispense) and
[interrupted dispense recovery](#interrupted-dispense-recovery).
M22–M25 separated [UI delays](sil_virtual_workflow_operator_runbook.md#locating-ui-delays-during-a-print-pass),
[guide reads](sil_virtual_workflow_operator_runbook.md#calibration-reads-and-rollback-during-apply),
[Apply previews](sil_virtual_workflow_operator_runbook.md#calibration-preview-and-progress-checks)
and [rollback](sil_virtual_workflow_operator_runbook.md#calibration-rollback-snapshot).
The rollback snapshot reuses immutable plan revisions.
Keep restored progress, calibration records and session state isolated from
stale references. The final simulated run met all 16 required checks. Retain
timing and memory warnings with the run. Revisit them for operator impact or
a repeatable regression.

## Extracted components

### Rack recovery

Start with [the Qt test](../tests/test_rack_transfers.py) for a change to
Review Rack. Run both choices for each starting state from the repository root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_rack_transfers.py::test_no_hardware_application_roundtrip')
```

The four cases use the [Qt simulator](../tools/sil/session.py) and an isolated
experiment with one credited well. To exercise only the interrupted Load cases,
add `'-k','interrupted'` to the argument list.

- **Interrupted Load** uses [RackDriver.request_load](../tools/virtual_workflows/page_drivers.py)
  to click Confirm if needed and then Load. The simulator fails Close Gripper
  at the slot. Check that the queued withdrawal never starts and that the
  controller requests inspection. Use `confirm_and_load` for successful loads.
- **Unknown contents** completes Load and Unload, then seeds a recovery record
  without a verified assignment. This isolates the review decision from restart
  and storage handling.

Use [drive_modal](../tests/fakes/fake_qt.py) for Review Rack. Cancel and inspection
must leave the command queue unchanged. Only an explicit Home should send the
three homing commands.

- **In slot** ends recovery after Home. The slot needs confirmation.
- **Securely held** preserves a verified live assignment for ordinary Unload.
  Unknown contents require a separate return confirmation. Cancel must
  preserve that hold.

All four cases check that the original head ends up in the right slot, no
dispense command is sent and the live well credit, saved plan, checkpoint
and progress are preserved.

Share the [pickup order](../tests/rack_transfer_helpers.py) with the serial
rehearsal. Inspect queued, executing, completed and canceled operations in the
simulator. For a failing run, look for `simulator_command_lifecycle` in the
case's `rack-recovery/artifacts/state/<session>/events.jsonl`. Use the serial
checks below for encoded parameters and bytes.

Add a check only for evidence the Qt test cannot provide.

| Question | Existing check |
| --- | --- |
| Did a deliberate Home send the right frames and preserve saved work? | [test_clear_cannot_prove_withdrawal](../tests/test_hil_rack_interruptions.py) interrupts pickup or return. It checks writes to a memory-only serial port and zero or four credits after reload. A verified live load can keep its assignment. |
| What if the same head ID is reloaded with unknown contents? | [test_real_saved_plan_reloaded_head_is_return_only](../tests/test_rack_transfers.py) checks that Print stays blocked, Cancel writes nothing and a separate return preserves the checkpoint. |
| Are all commands and saved wells correct through a complete pass? | [test_water_round_trip](../tests/test_hil_rack_array.py) compares frames and replays the four saved credits. [Vary the pause and feedback order or retry a refused print](../tools/qualification/hil/rehearsals.md#four-well-rehearsal). |

For a single transfer with a fake serial port use [`rig`](../tests/test_rack_transfers.py).
Use `rack_run` from [hil_rack.py](../tests/hil_rack.py) for a four-well pass,
custom geometry or duplicate reports. Both use [the same rack setup](../tests/rack_transfer_helpers.py).
Connect Home completion once. `Trial` does it at startup and the interruption
test does it when preparing the inspected Home. The Qt application already
connects its own signals. See the [operator procedure](rack_transfer_recovery.md)
for the physical inspection these tests assume.

**M28 pilot.** Keep the choice and its specific outcome in the test.
Adding **In slot** used one more parameter value and limited the return
steps to **Securely held**. No new fixture was needed. The stronger Qt
test, including the saved well check, grew by 30 lines. Consolidating the
two serial setups removed 15 lines overall and gave their seven common
signal connections one owner.

On the same worktree the original one-case command took 10.68 s at
`f9043920`. Both cases together took 11.33 s at `ecc3ee6a`, including
wrapper startup. The test calls took 1.00 s for **In slot** and 0.77 s
for **Securely held**. These are single runs. Reuse one test invocation
for related variants when iterating.

### Gantry and regulator recovery

Run all three gantry cases from the repository root to check the dialog,
command bytes and position feedback.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', 'tests/test_gantry_recovery_workflow.py')
```

The [gantry test](../tests/test_gantry_recovery_workflow.py) and
[regulator test](../tests/test_regulator_recovery_workflow.py) share
[one Qt setup](../tests/recovery_helpers.py). It starts after HELLO with
the current printer profile, a memory-only port and the production serial
reader. Feed an idle status before requesting an ordinary command. Keep
the operator choices and expected bytes in the test. Use
[reader tests](../tests/test_recovery_reader_boundaries.py) for frame variants.
The replies are synthetic. Use [hardware evidence](../tools/qualification/hil/README.md)
for physical motion or MCU execution.

Queue an XY move followed by a Wait. Report both retired and neither
completed. The dialog must identify the move. Click **Clear Queue**.
An acknowledgment alone cannot enable Home.

- **Confirmed.** A fresh unpaused status with an empty queue and aligned
  counters enables **Home Machine**. Clicking it sends `HOME_Z`, `HOME_XY`
  and `HOME_PR_BOTH`. Ordinary commands stay blocked through the first two
  completions. After the third, check that nothing replays and a new Wait works.
- **Unconfirmed.** Withhold confirmation and expire the deadline. The next
  paused status triggers the timeout check. Even after a late idle update,
  the app must offer Clear again and keep Home blocked.

**After Home.** The app must accept all three Home commands before sending any of them.
Homing only the regulators cannot establish an XYZ reference. For the
standard 1000-unit backoff, the [firmware](../firmware/Core/Inc/StepperLimitPolicy.h)
backs away a final 250 logical units on each axis. The saved `home` waypoint
is a separate move. The [Water rehearsal](hil_10b_water_session.md)
starts pickup from (250, 250, 250) and still verifies the saved waypoint
at (500, 500, 500).

Use the gantry test with the configuration guard to check whether the app
can capture a calibration point. The simulator combines queue and position
updates. On the wire they arrive separately. An empty queue, the homed
indicator or XYZ received before the last Home completion cannot verify
the final position. Fresh XY alone leaves capture pending. Fresh XYZ at
the waypoint fails the position check. Matching XYZ allows capture.
For a held rack, also check that [reviewed Home](../tests/test_rack_transfers.py)
preserves the hold on a mismatch.

**Reading the evidence.** The runner prints the directory containing
`run.json`, `pytest.log` and `pytest/`. For the offline case look under
`pytest/test_operator_gantry_recovery_*/logs/` for `*_gantry_motion_failure.json`.
For a live incident use the local path shown in the dialog. Check the
snapshot ID, session, reader generation and [recording gaps](application.md#mcu-receive-diagnostics).

- **At failure** compare `trigger.frontiers` and `commands.queued`. With
  transport paused, no pause watermark and zero depth, current, accepted and
  retired agree and exceed completed. The host infers the failed move
  from the first unfinished command. Here sequence 1 failed and 2 retired.
  Look for a matched `ack` in `black_box_events` to verify a reply.
- **After failure** check later events. The fault snapshot freezes before
  cancellation. Inspect `black_box_recorder.recent_events()` while the events
  are still in memory or use a later snapshot from the same session.
  Check `clear_status_confirmed` or `clear_status_timeout`
  against the CLEAR control sequence. Match Home commands by type and
  sequence, check completion and look for `xy_motion_recovery_completed`
  tied to the failed move. An empty queue alone can also mean cancellation.
- **Physical cause** needs separate evidence. A fresh `[Gantry]` message
  in `mcu_log_history` may give a reason without a sequence. Check its timing.
  [Retained motion context](../firmware/docs/repo_map.md#retained-gantry-motion-context)
  in a reset report can be absent or older than the incident.

**M29 pilot.** One run at `ae270bc1` took 10.32 s overall. Pytest accounted
for 5.71 s, including 0.78 s for the two gantry cases with setup and teardown.
Run both files in one invocation when changing the shared fixture.

### Interrupted dispense recovery

[AuthoritativeExecutionLoad.py](../FreeRTOS-interface/AuthoritativeExecutionLoad.py)
validates the files and classifies the checkpoint. [ExecutionRecovery.py](../FreeRTOS-interface/ExecutionRecovery.py)
uses that decision to explain a hold, check an approval against live counts
and limit the next request to verified outstanding work. The model rechecks
file identities and persists progress and the checkpoint. Approval alone
cannot start printing. Preserve the [operator procedure](print_recovery.md#review-an-interrupted-plate).

For a disconnect after one or more completed wells, run the two Qt simulator
cases and the two serial review cases together. The evidence for the
interrupted well determines what the operator can do next.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', 'tests/test_hil_rack_array.py', 'tests/test_dispense_operator_workflow.py',
    '-k', 'water_disconnect_in_application or second_well_after_reconnect'
)
```

| Evidence | What the test should prove |
| --- | --- |
| [Qt simulator confirms cancellation](../tests/test_hil_rack_array.py) | Reconnect, enable, home and restore settings. Declining the dock check leaves the queue and saved work unchanged. After confirmed Resume Print, a B1 interruption leaves B1 through D1 to run. A D1 interruption leaves only D1. |
| [Six completed pairs verified after reconnect](../tests/test_dispense_operator_workflow.py) | Cancel leaves the files untouched. Approval records six and starts no work. After reload, explicitly starting a pass sends four pairs for B1 in the new session. |
| [Six pairs followed by seven for the same command](../tests/test_dispense_operator_workflow.py) | Preserve both observations and A1's credit. Block review, automatic replay and further dispensing even after reconnect and reload. |

To try another well, add it to `disconnect_at` in
`test_water_disconnect_in_application`. For example, adding `"C1"` checks
that A1 and B1 remain credited and only C1 and D1 run after Resume.
This case needs a prior credit for **Resume Print**. Disconnect resets the
simulated queue, so check completed commands separately on each connection.
Pause and disconnect share `loaded_water` for setup and `finish_water_in_app`
for park position, Unload, saved credits and reload.

A simulated cancellation cannot establish what the printer delivered after
a lost connection. Use the full app to exercise the buttons and the
[memory-only serial tests](../tests/test_hil_tracked_array.py) for a missing
receipt or an incomplete pair. The serial review cases drive the Qt dialog,
model machine readiness and check the controller's next request on the wire.

- For a clean stop, the [two-session Qt scenario](../tests/system/test_virtual_workflow_authoritative_reload_composed.py)
  with `--run-sil-lifecycle` checks saved progress on reload and completion
  without replay. Both sessions share one process.
- For interrupted storage, the [restart tests](../tests/test_execution_dispense_recovery.py)
  interrupt a write between progress and checkpoint replacement.
- For the next command, [the dispatch test](../tests/test_dispense_receipt_conflict.py)
  checks the saved intent and outgoing frame after an explicit restart. Six of
  ten pairs credited at A1 leaves four. Ten credited advances to B1. Reuse the
  [tracked array setup](../tests/tracked_array_helpers.py) for both application
  and offline HIL tests.

### Pause and the next dispense

For **Keep Paused → Resume Entire Array**, start with the
[four-well Qt test](../tests/test_hil_rack_array.py). It opens a prepared
experiment in the app simulator and uses the real Load, Start Array, Pause
and Unload controls. Run one case from the repository root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', 'tests/test_hil_rack_array.py::test_water_pause_in_application', '-k', 'pause_at_B1'
)
```

To vary the wells, change the `pauses` tuple. Use
[ArrayDriver.choose_pause_action](../tools/virtual_workflows/page_drivers.py)
to choose a different action. Wait for the named dispense to start. While
paused it can finish, but the next movement must wait for Resume. A Pause
at D1 holds parking even when all four wells have credit.

The [serial rehearsal](../tools/qualification/hil/rehearsals.md#four-well-rehearsal)
uses the same experiment, well order, saved progress and reload checks.
Qt can already have later wells in its queue. Check what actually executed.
The tracked serial path also verifies the Pause and Resume frames and
the feedback needed before sending the next well.

For **Stop After Well** or **Finish Current Well and Stop**, use the
[two Qt stop paths](../tests/system/test_virtual_workflow_soft_stop_composed.py)
with `--run-sil-lifecycle`. These clear queued work after the selected well
and park. The operator then chooses **Resume Print** if work remains.
Check the credits at the selected boundary and after completing all 24 wells.
For the [serial stop cases](../tests/test_array_pause_dispatch.py), let the
reader finish processing the same report that can carry both the completed
dispense and the stop signal. Check one saved credit before Clear. At the
final well check one park and completion. Incomplete evidence must stay held.

- [ArrayStop.py](../FreeRTOS-interface/ArrayStop.py) selects eligible dispense
  sequences, pause actions and which later intents a confirmed clear cancels.
  An ordinary stop can skip a retired or rejected sequence. Retrying a stop
  from Pause keeps the same boundary. The controller orders commands, updates
  run state and records credits. The machine writes to the transport.
  Use the [print guards](../tests/test_controller_print_guards.py)
  for failures, including an unconfirmed clear.
- On the tracked serial path, Pause can still settle a receipt. The
  controller saves the credit and defers planning the next well or park.
  [OperatorPause.py](../FreeRTOS-interface/OperatorPause.py) checks feedback
  freshness. For a tracked successor, depth and active
  regulation reports must agree on the retired dispense. The machine checks
  the reader, session and receipt before releasing the hold. The controller
  rechecks array identity, plate generation, well and run state before planning.
- The Qt simulator uses its own transport. Run [mock serial pause tests](../tests/test_array_pause_dispatch.py)
  for partial, stale or conflicting feedback and the actual outgoing commands.
  For a saved restart, use the [recovery workflow](../tests/test_execution_recovery_workflow.py)
  to check that reload skips credited wells.

### Configuration review

[configuration_review_dialogs.py](../FreeRTOS-interface/configuration_review_dialogs.py)
displays change previews, calibration promotion and location verification.
`View` retains the constructors, history and restore flow. Check [accept,
cancel and rejection](../tests/test_configuration_change_preview.py) in Qt.
Only acceptance forwards the reviewed proposal and confirmation. For changes
to saving or restoring, also check [guarded writes](../tests/test_configuration_guarded_workflows.py)
and the [writer inventory](../tests/test_configuration_writer_inventory.py).

### Additional conditions

[AdditionalConditions.py](../FreeRTOS-interface/AdditionalConditions.py)
owns normalization, independent copies and the saved representation.
`ExperimentModel` updates the design, clears derived results and expands
replicates. Check [legacy inputs and round trips](../tests/test_experiment_additional_conditions.py).
For the editor and optimizer together, run
`test_real_editor_publishes_additional_condition_replicates` in
[test_optimization_jobs.py](../tests/test_optimization_jobs.py). It clicks
Additional Conditions and Recalculate Stocks, then compares generated rows
with their preview targets.

### Nozzle position checklist

[NozzlePositionChecklist.py](../FreeRTOS-interface/CalibrationClasses/NozzlePositionChecklist.py)
owns the manifest, images and capture log. It shares
[JsonEncoding.py](../FreeRTOS-interface/CalibrationClasses/JsonEncoding.py)
with calibration recording. Check [session isolation and write failures](../tests/test_nozzle_position_checklist_store.py)
and [manifest validity](../tests/test_nozzle_position_checklist_manifest.py)
using temporary capture data. Each session starts with fresh counts.
Append the rejection before updating the count so an error before writing
leaves the image eligible for retry.

### Calibration prompts

[CalibrationVerdict.py](../FreeRTOS-interface/CalibrationClasses/CalibrationVerdict.py)
collects the operator's verdict. Check [Save, Skip and stale results](../tests/test_calibration_verdict_dialog.py).
[PrinterHeadCleaning.py](../FreeRTOS-interface/CalibrationClasses/PrinterHeadCleaning.py)
invalidates pending move callbacks when closing, before releasing the checkpoint.
The imaging dialog still owns the session. A late callback must leave a closed
dialog alone, including one already queued for Qt delivery.

Run the `head_cleaning` cases in [dialog tests](../tests/test_droplet_imaging_refuel_panel.py)
for cancellation and late callbacks. The same filter in [app simulation](../tests/test_sil_normal_ui_convergence.py)
exercises return, exit and interrupted movement with the simulated machine.
Use [checkpoint tests](../tests/test_controller_saved_target_authorization.py)
for controller authorization.

### Two-stock calibration

Use the [independent count check](../tests/test_virtual_workflow_resolution_stock_cases.py)
for changes to the [paired fixture](../tools/virtual_workflows/fixtures/same_reagent_two_stock_calibration_terminal_v1.json).
It enumerates feasible integer pairs for the four wells. Uncalibrated fill
fits the remaining budget. Measured fill rounds to the nearest drop.

The [Qt workflows](../tests/system/test_virtual_workflow_resolution_stock_lifecycle.py)
reuse the same controls and measurements. The full run checks preview and
saved counts at each stage, warning records at revisions 4 and 5, and 10
commands totaling 90 drops through reload. The progress case prints the
concentrated stock before applying the dilute calibration. The original
two commands and five credited drops must remain unchanged. For a partial
pass use [direct execution tests](../tests/test_execution_two_stock_workflow.py).

### Print head preflight

[PrintHeadPreflight.py](../FreeRTOS-interface/PrintHeadPreflight.py) checks
the loaded head and defines which failures allow an operator choice.
[Qt controls](../tests/test_view_array_controls.py) offer the matching prompt.
The controller rechecks current conditions before dispatch. A calibration
override cannot authorize a settings mismatch. Verify [refusal before
motion and dispatch](../tests/test_controller_print_guards.py) directly.
The [mixed print](../tests/system/test_virtual_workflow_mixed_mode_composed.py)
exercises imaging and manual refuel readiness through the app.

### Workflow guide and interventions

[experiment_task_list.py](../FreeRTOS-interface/experiment_task_list.py)
displays the next action and progress per stock. `MainWindow` wires it to
the app. Check [Qt signal updates](../tests/test_experiment_task_list_widget.py)
directly. The [mixed run](../tests/system/test_virtual_workflow_mixed_mode_composed.py)
checks the droplet head drop-off prompt, [manual refuel](../FreeRTOS-interface/CalibrationClasses/ManualRefuelCheck.py),
the stream head's own well count and the final completion prompt. Allow Qt
to refresh after the head returns. An earlier stock can have the same count.

Use [manual refuel tests](../tests/test_manual_refuel_check_dialog.py) for
trial refusal and operator outcomes. [PrinterHeadRecovery.py](../FreeRTOS-interface/CalibrationClasses/PrinterHeadRecovery.py)
has separate [queue and dialog tests](../tests/test_printer_head_recovery.py)
for interrupted restoration and stale callbacks. The mixed run does not open
the recovery dialog.

### Experiment import

[ExperimentImport.py](../FreeRTOS-interface/ExperimentImport.py) parses design
and stock tables using pandas. [PrintingModes.py](../FreeRTOS-interface/PrintingModes.py)
provides mode defaults, normalization and volume rules. Neither needs Qt.
`ExperimentModel` keeps the existing entry points, feasibility checks,
optimization, cancellation and applying the design.

Start with [table inputs and errors](../tests/test_experiment_import.py).
Check [transaction outcomes](../tests/test_import_apply_transaction.py) for
changes to application state. The [two-stock CSV scenario](../tests/system/test_virtual_workflow_resolution_stock_lifecycle.py)
checks both preview labels and reuse of the validated plan.

### Import wizard and shared jobs

[experiment_import_wizard.py](../FreeRTOS-interface/experiment_import_wizard.py)
previews uploaded tables. [experiment_design_inputs.py](../FreeRTOS-interface/experiment_design_inputs.py)
shares volume and read-only checks with the editor. [optimization_ui.py](../FreeRTOS-interface/optimization_ui.py)
handles progress, cancellation and delivery of background results. The editor
applies the import.

Use [job tests](../tests/test_optimization_jobs.py) for interruptions during
a preview. If inputs change, the design locks or a head loads, keep the
previous report and disable Apply. Cancellation should close the wizard
without publishing the result. For shared job changes, check
[manual creation](../tests/system/test_virtual_workflow_editor_composed.py)
as well as [CSV import](#experiment-import).

### Stock planning inputs

[StockPlanningInputs.py](../FreeRTOS-interface/StockPlanningInputs.py)
normalizes targets and builds the versioned document for plan reuse.
Keep mutable factor and option types in `Model`. Their module names affect
the separate check for stale background results. `ExperimentModel` owns
policy, cancellation, search and installation.

Check [fingerprints](../tests/test_experiment_forced_stock_preview.py) and
[an edited design](../tests/system/test_virtual_workflow_editor_refinalize_composed.py).
When [applying an import](../tests/test_import_apply_transaction.py), reuse
the approved plan if its inputs match. Changing the volume tolerance after
preview should trigger recalculation.

### Stock scoring and editor feedback

[StockPlanScoring.py](../FreeRTOS-interface/StockPlanScoring.py) ranks
evaluated candidates. Accuracy refinement uses a tolerance. Resolution
ranking compares ordered criteria and uses the plan signature to break
ties. `ExperimentModel` owns feasibility, search order, cancellation and
work limits. Check [selection and ties](../tests/test_experiment_forced_stock_preview.py)
and [bounded search](../tests/test_stock_optimizer_performance.py). The
[single-stock lifecycle and two-stock import](../tests/system/test_virtual_workflow_resolution_stock_lifecycle.py)
exercise accuracy comparisons and paired candidate ranking respectively.

[experiment_optimization_results.py](../FreeRTOS-interface/experiment_optimization_results.py)
formats feedback, stock rows and [target tooltips](../tests/test_experiment_design_target_preview_tooltip.py).
The editor owns Qt updates, edit locks and [job completion](../tests/test_optimization_jobs.py).
Check [warnings and stock display](../tests/test_experiment_design_reagent_headtype_integration.py)
directly. For workflow changes use [design revision](../tests/system/test_virtual_workflow_editor_refinalize_composed.py)
or [CSV import](#experiment-import).

### Experiment dialogs

[experiment_design_dialogs.py](../FreeRTOS-interface/experiment_design_dialogs.py)
owns additional conditions and reaction preview. The editor applies accepted
conditions and decides whether a design can be reused. [stock_prep_dialog.py](../FreeRTOS-interface/stock_prep_dialog.py)
owns the stock calculator and its save prompts. `View` still constructs all
three dialogs. Use the Qt tests for [accept and cancel](../tests/test_experiment_design_additional_conditions_ui.py),
[current and stale previews](../tests/test_experiment_reaction_preview_export.py)
and [save failure choices](../tests/test_stock_prep_dialog.py). The standard
editor creation workflow does not open these dialogs.

### Stocks and reactions

[StockSolutions.py](../FreeRTOS-interface/StockSolutions.py) owns stock
lookup and display formatting. [Reactions.py](../FreeRTOS-interface/Reactions.py)
owns assignments and per-stock droplet progress. `Model` still exports
the original names. Check [stock identity](../tests/test_stock_solutions.py)
and [progress preservation](../tests/test_reaction_collection.py) directly.
Both modules participate in [stock exchange](../tests/system/test_virtual_workflow_multi_stock_composed.py).
Use [stop and resume](../tests/system/test_virtual_workflow_soft_stop_composed.py)
for progress and [mixed mode](../tests/system/test_virtual_workflow_mixed_mode_composed.py)
for droplet and stream settings. The mixed preview has one row per well in
execution plan order, sorted by well ID.

**Known edge case.** Adding a duplicate reaction ID preserves the original
entry. `ReactionCollection.add_reaction` references a missing `reaction.name`
while formatting the error and raises `AttributeError` instead of `ValueError`.

### Stream weighing

[StreamWeighing.py](../FreeRTOS-interface/CalibrationClasses/StreamWeighing.py)
owns the optional balance controls and mass entry dialog. The imaging dialog
owns their lifetime and the controller handles the device. Check [opt-in,
cancel and manual fallback](../tests/test_stream_gravimetric_balance_integration.py)
and [capture and reopening](../tests/test_stream_gravimetric_capture.py) in
Qt. The mixed print workflow does not exercise the balance controls.

### Reaction well selection

[well_selection.py](../FreeRTOS-interface/well_selection.py) owns the grid,
drag preview and selection dialog. `ExperimentDesignDialog._on_choose_printable_wells`
passes the exclusions and saves the result only on acceptance. Keep imports
through `View` working for the existing editor drivers. Start with the
[picker tests](../tests/test_experiment_design_well_selection_ui.py).
For changes to editor behavior, check [creation](../tests/system/test_virtual_workflow_editor_composed.py)
and [revising a prepared design](../tests/system/test_virtual_workflow_editor_refinalize_composed.py).

### Capture diagnostics

[CaptureDiagnostics.py](../FreeRTOS-interface/CaptureDiagnostics.py) owns
the bounded event buffer and snapshot calculations. `Controller` connects
signals, records events and writes exports. Check [snapshot behavior](../tests/test_droplet_capture_performance_diagnostics.py)
and [signal connections](../tests/test_controller_signal_scoping.py) separately.
The [1,000-trace simulation](../tests/system/test_calibration_capture_diagnostics_nonintrusive.py)
checks summaries and trace cleanup. Its callback, storage, image and hardware
counts are fixture values. Measuring those effects requires observing the
actual callbacks and devices.

### Calibration settings check

[CalibrationModePreflight.py](../FreeRTOS-interface/CalibrationClasses/CalibrationModePreflight.py)
shows the available actions and returns the selected profile. The imaging
dialog owns settings changes, confirmation and startup. Use the
[Qt tests](../tests/test_online_stream_ui_integration.py) to check those outcomes.
For cancellation without dispatch, select `calibration_head_mode_cancelled`
and `calibration_pulse_profile_cancelled` from the
[execution preflight cases](../tests/system/test_virtual_workflow_execution_preflight_safeguards.py)
with `--run-sil-lifecycle`.

### Audit timeline

[View.py](../FreeRTOS-interface/View.py) still exposes both timeline classes
and `AUDIT_TIMELINE_ROW_ROLE`. Keep shortcut registration, window creation
and reuse in `MainWindow`. Patch the constructor where the window is created.
[audit_timeline.py](../FreeRTOS-interface/audit_timeline.py) owns the table
model and window. It uses [ExperimentAuditReader.py](../FreeRTOS-interface/ExperimentAuditReader.py)
for reading and Markdown. The model owns the append-only note operation.

Run [the window tests](../tests/test_experiment_audit_window.py) and
[note tests](../tests/test_experiment_audit_notes.py) for this path.
`test_simulated_main_window_audit_workflow` drives the real Qt controls
with a simulated machine and Qt file dialogs. It checks a single appended
note, refresh, Markdown content, cancelled and failed writes, and window
reuse. Select it directly. No registered lifecycle scenario opens the timeline.

### Design size and limits

[DesignSize.py](../FreeRTOS-interface/DesignSize.py) counts runs and
validates estimates using explicit limits and the Python standard library.
[Model.py](../FreeRTOS-interface/Model.py) still exports `DesignSizeEstimate`
and `DesignSizeLimitError`. Call `ExperimentModel.estimate_design_size` and
`validate_design_size` for a live design. The model reads factor choices,
legacy replicate metadata, uploads and additional conditions. It checks
actual rows during generation. An empty upload and an absent upload differ.

- [Size guards](../tests/test_experiment_design_size_guard.py) cover standalone
  import, estimates versus generated rows, and refusal reasons before or
  during generation. Check [plate capacity](../tests/test_experiment_design_capacity_guard.py)
  and [additional conditions](../tests/test_experiment_additional_conditions.py)
  when those inputs or outcomes change.
- For user-facing changes, `experiment_editor_create_finalize_v1` exercises
  [manual creation](../tests/system/test_virtual_workflow_editor_composed.py).
  `two_stock_csv_import_prepare_reload_v1` exercises
  [uploaded rows](../tests/system/test_virtual_workflow_resolution_stock_lifecycle.py).
  Both call the sizing rules. Use direct tests for limit errors.

**Known edge case.** Both the M8 and M9 implementations can raise
`OverflowError` while estimating a rejection message for an extreme subset
such as 155 factors of 100 levels at reduction 2. This happens before
generation. If such inputs become relevant, check for a structured
`subset_source_too_large` refusal and use integer ceiling division.

### Calibration results

[CharacterizationResults.py](../FreeRTOS-interface/CalibrationClasses/CharacterizationResults.py)
owns the summary table model, sorting and filtering proxy, shared presentation
helpers and browse-only history dialog. [CalibrationClasses/View.py](../FreeRTOS-interface/CalibrationClasses/View.py)
still exposes the original names. `DropletImagingDialog` connects updates,
opens history, loads the selection and applies results.

Start with the [table tests](../tests/test_droplet_imaging_summary_table.py).
Track a result by identity as sorting and filtering change its visible row.
Use the [recheck test](../tests/system/test_calibration_result_set_rechecks.py)
with `--run-sil-lifecycle` for result sets and source relationships. Check
[selection after a failed save](../tests/test_calibration_application_recovery.py)
when application or retry behavior changes. The
[24-well smoke test](../tests/system/test_virtual_workflow_smoke.py) exercises
the live table during simulated post-completion diagnostics. The history
dialog has its own Qt coverage in the table tests.

On refresh, `populate_summary_table` restores the exact visible
`row_identity_key`. Two updates can have identical measurement values and
different identities. Only when no exact match remains visible does the
first visible match by measurement fingerprint win.

During a calibration save, the selected row can change from a temporary
result to a history entry. Refresh the table as notifications arrive.
Calculate the preview from the final selection after synchronizing the head
mode. On failure, refresh any pending selection before offering a retry.
Keep the original save error for the retry decision. Test the
[mode switch and retry](../tests/test_droplet_imaging_summary_table.py)
alongside [stale progress](../tests/test_execution_two_stock_workflow.py).

### Calibration candidates

[CalibrationCandidate.py](../FreeRTOS-interface/CalibrationCandidate.py) owns
`TransientCharacterizationCandidate`, immutable summary data, identity
normalization and registration checks. It uses only the standard library.
The package and [calibration model](../FreeRTOS-interface/CalibrationClasses/Model.py)
still expose the same class. `CalibrationManager` owns current head and
stock context, pending and historical entries, and validation before Apply.

Use [candidate checks](../tests/test_sil_calibration_ui.py) for invalid
fingerprints, mode limits and independent copies. Check [the adapter](../tests/test_sil_calibration_application.py)
for saved simulation artifacts. For changes spanning generation, Apply and
reload, run the [droplet workflow](../tests/system/test_sil_synthetic_calibration_lifecycle.py)
or the [stream workflow](../tests/system/test_sil_stream_calibration_lifecycle.py).

### USB port classification

[PortClassification.py](../FreeRTOS-interface/PortClassification.py) uses
normalized USB IDs and descriptive metadata to suggest MCU, balance or
unknown. MCU indicators take precedence on a conflict. Classification alone
cannot establish the identity of a connected device.
[Controller.py](../FreeRTOS-interface/Controller.py) owns discovery, cache
lookup, normalization, connection guards and dispatch. Keep exact device
identity checks in [serial_ports.py](../FreeRTOS-interface/hardware/serial_ports.py).

Start with [port classification](../tests/test_controller_port_classification.py).
An unknown port is still eligible for explicit legacy selection. Experimental
balance connections require a fresh listing that excludes printer ports.
The simulated printer bypasses USB classification. Check
[simulation isolation](../tests/test_safe_application_construction.py) when
changing the connection path and [log port selection](../tests/test_mcu_log_port_selection.py)
when changing validated identities.

## Integration and review

The coordinator owns the shared [workflow source map](../tools/virtual_workflows/manifests/capability_coverage_v1.json),
its selection and manifest tests, shared drivers and documentation. Workers
report any missing reusable action with the failing example. Update a path
only if that workflow exercises the changed behavior. An empty scenario
recommendation can still require direct tests.

One independent review per batch checks the diff, dependency direction,
test changes and evidence. Return a reproducible regression or an untested
consequential path to its owner. Record unrelated cleanup for later.
Each handoff includes the base and final commits, tests and outcomes,
elapsed time, changed expectations and unresolved risks. The coordinator
integrates one reviewed commit group at a time and reruns the affected
checks together. Preserve independent reverts. Keep this work isolated from
the reliability release, firmware, shared printers and live data.

## Remaining responsibilities

The inventory counts source lines and top-level Python class declarations
in the six large application modules. Each class appears once below. Use
these counts to locate responsibilities. Estimate effort from dependencies
and the checks needed to verify behavior.

| Module | Lines | Classes | Next decision |
| --- | ---: | ---: | --- |
| [View.py](../FreeRTOS-interface/View.py) | 14,608 | 23 | Keep window lifecycle and application wiring here. |
| [Controller.py](../FreeRTOS-interface/Controller.py) | 15,295 | 4 | Extract independent rules. Keep command and state transitions together. |
| [Model.py](../FreeRTOS-interface/Model.py) | 25,371 | 22 | Keep enumeration and deadlines together until search termination is covered. |
| [Machine_FreeRTOS.py](../FreeRTOS-interface/Machine_FreeRTOS.py) | 10,407 | 12 | Characterize transport and camera lifetimes before splitting them. |
| [CalibrationClasses/View.py](../FreeRTOS-interface/CalibrationClasses/View.py) | 14,898 | 5 | Keep selection and application wiring together. Check [refresh behavior](#calibration-results). |
| [CalibrationClasses/Model.py](../FreeRTOS-interface/CalibrationClasses/Model.py) | 40,954 | 21 | Keep process orchestration separate from storage and analysis work. |

**Move** means existing behavior can follow its dependencies into a module.
**Inspect** means prove the named boundary first. **Keep** means changing
ownership needs a separate design decision and failure-path evidence.

### View

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Window, controls and connections | `MainWindow`, `ConnectionWidget`, `MotorPositionWidget`, `SimplePositionWidget`, `CommandQueueWidget`, `KeyboardShortcutsDialog`, `ShortcutTableWidget`, `OptionsDialog`, `RefreshingComboBox`, `CustomSpinBox` | Inspect signal wiring, connection guards and shutdown. Move self-contained controls as a group when needed. |
| Configuration review | `ConfigurationHistoryWindow` | Keep history and restore with the current writer. Check [proposal identity and rejection](#configuration-review). |
| Calibration and motion | `BaseCalibrationDialog`, `PlateCalibrationDialog`, `RackCalibrationDialog`, `OpticsCalibrationApproachWizardDialog`, `PressurePlotBox`, `SpeedProfilesTab`, `PreprogrammedSequencesTab` | Keep session ownership and movement interlocks. Check cancellation and camera cleanup before a split. |
| Plate | `WellPlateWidget` | Keep the tracked calibration write site with the plate widget. |
| Experiment editing and optimization | `ExperimentDesignDialog`, `EditableCopyNameDialog`, `_DesignEditGuard`, `_BusyUiContext` | Keep job lifetime, edit locks and save/reload in the editor. |

### Controller

The 657 methods of `Controller` span connection and updates, balance,
pressure, homing, configuration, rack and plate calibration, printing,
capture and recovery. [ArrayControlState.py](../FreeRTOS-interface/ArrayControlState.py)
now reads plan termination and loaded-stock progress independently.
A finished stock can permit a head exchange while a finished experiment
blocks printing. The controller still owns the order of checks and dispatch.
Use [print guards](../tests/test_controller_print_guards.py) to check the
decision, [Qt controls](../tests/test_view_array_controls.py) to check what
the operator sees, and the smoke and two-stock workflows for integration.

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Application decisions | `Controller` | Use the [USB rules](#usb-port-classification) for classification. Keep enumeration, active printer identity, permission checks, command order, pause, resume and credit ownership here. |
| Balance | `ExperimentalBalancePort` | Inspect port metadata separately from live balance service. |
| Update checks | `AppUpdateCheckWorker`, `AppRollbackCheckWorker` | Keep until launch, thread teardown, error and rollback behavior are covered together. |

### Model

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Design and planning | `ExperimentModel`, `FactorSpec`, `OptionSpec`, `SingleStockPlan`, `TwoStockPlan`, `_StockAllocationDeadlineReached`, `_StockAllocationWorkLimitReached` | Inspect solver inputs and results separately. Keep deadlines and actual enumeration with their callers. |
| Execution | `_AuthoritativeFileIdentity`, `_AuthoritativeRuntimeProjection`, `_SameSessionRackSnapshot`, `_ActiveAuthoritativeExecutionSession`, `_AuthoritativePrintPreflight` | Keep file identities, checkpoint writes and live state updates together. See [interrupted dispense recovery](#interrupted-dispense-recovery) for the decisions. |
| Workflow guide | `_GuideCalibrationReader` | Create one per [guide snapshot](../FreeRTOS-interface/experiment_task_list.py). Keep controller and command checks independent. |
| Composition, machine and locations | `Model`, `MachineModel`, `LocationModel` | Keep signal routing and verified configuration writes intact. |
| Inventory and plate | `RackModel`, `Slot`, `PrinterHead`, `PrinterHeadManager`, `WellPlate`, `Well` | Preserve stock and reaction references when updating inventory and wells. |

### Machine and transport

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Session, commands and recovery | `Machine`, `Command`, `CommandQueue`, `_DispenseReview` | Keep handshake, ACK, retirement, credits, timeout and reconnect transitions together. Require stale and duplicate reply tests before splitting. |
| Receive and logs | `_SerialFrameBuffer`, `SerialReader`, `LogReader` | Inspect framing separately using split and malformed frames. Preserve reader thread lifetime, ordering, protocol and diagnostics. |
| Cameras | `DropletCamera`, `RefuelCamera`, `_DropletCaptureBackend`, `_OwnerCaptureBackendAdapter`, `StaleCaptureBackend` | Keep backend ownership, cancellation and cleanup until interrupted captures and stale callbacks are reproducible. |

### Calibration view

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Rack correction | `RackCalibrationFixDialog` | Preserve the rack writer inventory and check refused changes. |
| Imaging and exports | `DropletImagingDialog`, `RefuelCameraWindow`, `NozzlePositionDatasetCaptureWindow`, `_CalibrationRecordExportWorker` | Keep device and worker lifetimes intact. Separate display from applying results before moving controls. |

### Calibration model

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| History and storage | `CalibrationManager`, `CalibrationProcessRecorder`, `RefuelDatasetCaptureStore` | Keep publication, persistence, shadow comparison and rollback with the current owners. |
| Cameras and analysis | `DropletCameraModel`, `RefuelCameraModel`, `ImageAnalysisThread` | Inspect pure image analysis on recorded inputs separately from acquisition and thread shutdown. |
| Pressure and characterization | `BaseCalibrationProcess`, `PressureCalibrationProcess`, `PressureBandCalibrationProcess`, `PressureSweepCharacterizationProcess`, `PressureTrajectoryCalibrationProcess`, `OnlineStreamCalibrationProcess`, `TrajectoryCalibrationProcess` | Keep shared cancellation, safe stop and state transitions in place. |
| Head setup and imaging workflows | `HeadPrimeCalibrationProcess`, `NozzleFocusCalibrationProcess`, `NozzlePositionCalibrationProcess`, `PreBreakupDatasetAcquisitionProcess`, `PreBreakupMorphologyCalibrationProcess`, `DropletSearchCalibrationProcess`, `DropletEmergenceCalibrationProcess`, `DropletTimecourseProcess` | Inspect one process at a time. Changes to image processing can use stored frames. Physical claims still require appropriate equipment. |
