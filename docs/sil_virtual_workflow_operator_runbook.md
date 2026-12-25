# SIL Virtual Workflow Operator Runbook

## Operating model

Run workflows explicitly for the task. No scheduler or background process
starts them. An agent working on a local change can run the affected host
scenario without another question. Use the [root guidance](../AGENTS.md)
for shared Pi access and [release coverage](release_process.md#release-test-coverage)
before shipping. Retain the emitted command and evidence.

| Reference | Use it for |
| --- | --- |
| [Interactive app](simulation.md#interactive-hardware-isolated-simulator) | Explore a user path in the real Qt interface. |
| [Scenario reference](sil_scenarios.md) | Reuse registry entries, fixtures, actions, matrices and seeded exploration. |
| [Calibration workflows](sil_calibration.md) | Verify storage, reload and dialogs. |
| [Baselines and probes](sil_performance.md) | Compare equivalent environments and separate warnings from validated limits. |
| [Pi workflows](sil_pi.md) | Exercise the simulated application on an authorized target. |

The workflow runner constructs the real application with `SimulatedMachine`
and drives normal Qt controls through QTest. It does not validate firmware,
serial protocol behavior, physical motion, pressure response, droplet quality,
camera segmentation, or real printer-head handling.

Use the repository interpreter on Windows:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list all
```

Listing, dry-run planning, and changed-source recommendations never start a
workflow. A plan's `execution_authorized: false` means it is descriptive; only
an explicit non-dry-run selector starts children.

## Reading array status in the running app

[ArrayDriver](../tools/virtual_workflows/page_drivers.py) exercises the
ordinary Start Array and Pause controls in simulation. Its `inspect_status()`
and the [admitted operator app](../tools/operator_print.py) can read the
same [snapshot](../tools/virtual_workflows/array_status.py). Call
`snapshot(components)` on the Qt thread with the existing
`ApplicationComponents`. It needs no simulator, event pumping, disk reads
or additional connection.

[Exercise the controls](../tests/test_virtual_workflow_array_status.py)
in simulation. The first check prepares Water96 while disconnected,
reconnects, homes and takes the same simulated head out and back without
printing. The second checks Pause with the four-well Water fixture.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_virtual_workflow_array_status.py'
)
```

During preparation, read `plan_well_count` for the current experiment
(`null` before a plan exists). A prepared Water96 plate has 96 wells while
`loaded_array.target_well_count` can still be zero with an empty gripper.
`rack_controls` follows the visible slot order, starting with slot 1 at
index 0. Check its text and enabled state alongside `gripper_has_head`
and `review_rack_visible`. These show what the app believes and displays.
Physical pickup and return still need eyes on the machine. An enabled button
does not establish clearance. A refusal is a reason to inspect the state
before doing anything else.

The simulation uses the same **Load Water96** control as the admitted
operator window. Its Qt drivers stay in simulation. The running printer's
[session lookup](pi_development_workflow_plan.md#attended-production-operator-print)
only observes. The attended print requires a completed calibrated array, so
do not use it to qualify a pickup-only run.

In the pause check, expect one completed well when B1 starts, then two after **Keep Paused**
and B1 settlement. The controller can still say `running`. Read `paused`
for the UI, `transport_paused` for the last board report and
`operator_pause_held` for the local dispatch hold. The hold may outlast
the Resume click. A transport without a local hold indicator reports
`null` for that field. Disconnected counters also read `null`.
`loaded_array` follows the loaded stock and resets to `no_head` after
return. Use [receipt replay](execution_plan_v1.md#checking-a-complete-pass-offline)
to verify saved counts.

**Boundary for attended use.** The [workflow harness](../tools/virtual_workflows/harness.py)
owns a simulated session and its drivers can answer modal prompts. Keep
those helpers in simulation. For a future attended pilot, use the existing
session owner and the already admitted Qt window. Start with a single
pre-agreed Pause during a tracked dispense. Observe settlement and the
hold before deliberate Resume. Stop automation on stale or conflicting
state, unexpected dialogs, faults or revocation. Leave the app's recovery
controls and evidence intact. Keep the [physical checks](application_restructuring.md#water96-evidence-m41)
with the operator, including travel and plate clearance, grip, actual
calibration and deposition, head return and safe restoration.

## Choosing a manual lane

For a local change to pickup, Pause, disconnect or delivery review, start
with the [focused Qt and serial tests](repo_map.md#rack-and-print-recovery).
Use the table when selecting a suite for broader behavior or release checks.
Use the [code map](repo_map.md#choose-an-existing-test) to find a specific
check when the suggestions are broad or incomplete.

| Changed behavior | Minimum lane | Add when warranted |
| --- | --- | --- |
| Shared Qt driver, application construction, or basic editor/start controls | `standard` | visible standard plus replay |
| Editor lifecycle, persistence, stop/resume, reload, disconnect, calibration, or manual refuel | `lifecycle` | affected direct scenario |
| Calibration values, droplet/stream modes, stock order, or manual-refuel safeguards | `mixed_mode_calibration_v1` matrix | visible positive and safe-block cases |
| Calibration volume or exact prepared/preview/commanded/completed droplet counts | `calibration_requantization_v1` matrix | visible boundary or `stream_to_droplet_40_to_10_8` case |
| Experiment formulation, stock feasibility, well selection/randomization, capacity, or Finalize safeguards | `experiment_design_pairwise_v1` matrix | visible positive and rejected-boundary cases |
| Prepared-editor ordering or activation guards | `editor_prepared_guard_v1` exploration | selected legal/illegal visible sequences |
| Composed editor, calibration, persistence, identity, and lifecycle orderings | `design_calibration_lifecycle_v1` exploration | frozen campaign plus required visible representatives; diagnostic seeds stay non-gating |
| General execution or durability changes | `host_regression` | `host_stress` for sustained effects |
| Rack, revision history, responsiveness, resource growth, or scalability | `host_stress` | retained visible 384×10 evidence or a separately justified visible run |
| Pi transport, process isolation, bundle, replay, or Pi-specific environment | `pi_primary` | separately authorized `pi_stress` only for sustained Pi characterization |
| Release to users | standard, lifecycle, matrix, exploration, regression, stress | include applicable Pi workflows and [all release checks](release_process.md#release-test-coverage) |

### Find a focused test

Run from the repository root. These commands only suggest tests.

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --recommend-changed --changed-path FreeRTOS-interface\OperatorPause.py

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --recommend-changed --changed-path FreeRTOS-interface\View.py --focus pause
```

The first command finds the dispatch tests through the module link in the
[code map](repo_map.md#choose-an-existing-test). Without `--focus`, exact
module or direct test paths select `focused_tests`. The manifest still supplies
the full workflow list and gaps. Omit `--changed-path` to use Git changes.

For a shared file, `--focus` searches the whole table by behavior, independent
of path. All words must occur in the row title, test link label or test name.
The compact result gives the original path scenario count for context.
Choose the `pytest` target that would expose the mistake.

- `pause` offers the dialog, serial dispatch and simulated array checks.
- `"water pause"` narrows this to the simulated array. For one variant run
  `.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_rack_array.py::test_water_pause_in_application','-k','pause_at_B1')`.
- `"audit timeline"` finds the Qt workflow that adds a note and reopens the window.

A file can contain many tests. Select one function or case when it answers
the question. An empty result means the table has no match. Check the
affected code and tests directly. Release coverage stays unchanged.

## Planning and execution

Inspect a selection before executing it:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list suites
.\env\Scripts\python.exe tools\run_virtual_workflow.py --suite lifecycle --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py --matrix mixed_mode_calibration_v1 --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py --matrix calibration_requantization_v1 --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py --matrix experiment_design_pairwise_v1 --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py --exploration editor_prepared_guard_v1 --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py --exploration design_calibration_lifecycle_v1 --dry-run
```

Common Windows commands:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite standard --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite lifecycle --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix mixed_mode_calibration_v1 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix calibration_requantization_v1 `
  --case stream_to_droplet_40_to_10_8 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix experiment_design_pairwise_v1 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90 `
  --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration editor_prepared_guard_v1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 60

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite host_regression --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite host_stress --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000
```

### Milestone 13 frozen and diagnostic exploration

The frozen `design_calibration_lifecycle_v1` campaign contains six reviewed
normalized sequences in this exact seed order: `13, 29, 47, 83, 131, 197`.
Run the complete campaign for its release gate. Select one sequence only for
focused diagnosis or visible review:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --sequence seed_131_illegal_identity_activation_recovery_terminal `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --seed-tier diagnostic --diagnostic-seed 1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen
```

Diagnostic selection is explicit and capped at four seeds per invocation. Its
aggregate must say `release_gate.status: not_applicable`; never copy a sampled
seed into the frozen set or use it to change release classification without a
reviewed catalog/version update. Always execute the report or aggregate's
`run.replay_command` verbatim. Frozen replay reads and hashes the retained
normalized bytes. Do not reconstruct the sequence from its seed, edit an
original failure, or replace it with a reduced derivative.

Accept the frozen aggregate only when all six children pass and
`semantic_coverage.json` reports complete passing-child coverage of 12 states,
34 transitions, 26 admitted operations, and eight rejection classes. Confirm
the aggregate budget checks: no more than 108 semantic operations, 480 action
rows, 18 sessions/12 rotations, 24 screenshots, 1,600 files/320 MiB, 24
reactions, 12 stocks, 48 intents, 264 droplets, or 1,800 seconds. Per-sequence
limits are 18/80, three sessions/two rotations, four screenshots, 256 files/48
MiB, four reactions/two stocks/eight intents/44 droplets, a 270-second
deadline, and a 300-second watchdog. Any overrun fails closed.

For illegal sequences, inspect the literal typed rejection, immediate
Milestone 12 no-mutation/no-dispatch snapshot, unchanged authoritative
identity, valid same-lineage recovery, terminal reload, and cleanup. Do not
accept a recovery that closes, resets, or hides unsafe state. Retain the four
screenshots (`prepared`, `fresh_loaded`, `fresh_activated`, and
`terminal_reloaded`) for required visible direct/replay representatives at
seeds 13, 47, 131, and 197. This campaign is supplemental; run its assigned
Milestone 9-12 deterministic compatibility and the separate immutable
optimizer-360 control for qualification. Keep the 384 × 10 workload separate from this campaign.
These host simulations provide no evidence of physical printer behavior.

For visible Windows evidence, set `QT_QPA_PLATFORM=windows`, add `--visible`,
and use a realistic bounded speed such as 20x. Run the exact replay command
printed by the report or aggregate rather than reconstructing it manually.
The requantization catalog has eight ordered cases. Cases four through six
require exact grouped stock/well evidence: 36 positive intents for the
multi-target case, 48 for the stream-to-droplet case, and 48 for the fill
transition. The stream case must additionally retain a passing
completed-terminal fresh-session reload; the application reports that terminal
bundle as `COMPLETED` and `analysis_only`, with zero remaining progress and
hardware activation blocked.

The experiment-design catalog has nine ordered cases. Positive cases must
reach prepared state through normal editor controls, reload the authoritative
design and execution plan, and reproduce catalog-owned stock, reaction, and
well assignments. For `two_stock_required`, require the rejected one-stock
attempt to leave authoritative execution artifacts unchanged before the
two-stock attempt succeeds. For `custom_wells_with_exclusions`, inspect
`well_picker_configured`: selected wells are `A1`, `A3`, `A4`, and `A6`, while
excluded `A2` and `A5` remain disabled and unassigned. The seed-4321 and
seed-1234 cases must retain the same reaction multiset and distinct catalog
assignments.

`capacity_plus_one_rejected` must show `Insufficient Well Capacity` with five
required reactions and four available wells.
`fixed_stock_exceeds_max_rejected` must show `Optimization failed` with fixed
35 mM exceeding max 20 mM for `Infeasible A`. For both, require byte-identical
draft state, no new or modified finalization-owned authoritative artifact, no
runtime activation, and zero durable-intent or simulator dispatch. Retain and
exactly replay visible representatives rather than reconstructing their
inputs manually.

Case seven retains the replay ID `zero_fill_missing_fill_rejected`.
Inspect `metrics.persistence.values.calibration_shortfall_evidence`.
Declining the mode switch must leave the saved experiment byte-identical.
Accepting it must report the 9 nL shortfall, preserve the absence of fill,
and record a deferred refuel check against the new stream calibration.
All 24 wells have zero targets and no dispense commands. The plan remains
active and the recovery check reports `complete` because no drops remain.

Case eight, `two_reagent_second_1_to_2_isolated`, prints reagent 1 in 24
wells before changing reagent 2 from one to two droplets per well. The
offscreen Qt journey connects and homes once. It checks the assigned head,
applies calibration, prints, verifies credits and returns that head for each
stock. Both returns must succeed before Home Position and Disconnect. Inspect
`metrics.persistence.values.two_reagent_handoff` alongside
`dispense_count_evidence` and `two_reagent_isolation`.

| Checkpoint | Required saved progress |
| --- | --- |
| `first_pass` and `before_apply` | The plan is active. Each well has one droplet credited to reagent 1 and zero to reagent 2. |
| `after_apply` | Reagent 1 retains its assignments, calibration, targets and credits. Each reagent 2 target is two droplets, with zero credited so far. |
| `second_pass` | The plan is complete. Each well has one droplet credited to reagent 1 and two to reagent 2. Reconcile 48 unique commands and 72 droplets. |

Run the continuous case with the command below. Add `--resume-second-pass`
to exercise Stop After Well and Resume during reagent 2. This option applies
only to this case and is included in its replay command.

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --matrix calibration_requantization_v1 --case two_reagent_second_1_to_2_isolated --qt-platform offscreen --speed-multiplier 1000 --timeout-seconds 90
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--run-sil-lifecycle','tests/system/test_two_reagent_interruptions.py')
```

Check `two_reagent_handoff.pause` for all 24 first-stock credits, partial
second-stock progress and zero outstanding intents. In the resumed case the
`execution.intent_durability_exact` assertion retains `second_pass_reissue`.
It pairs one canceled queued command with its completed replacement after
the confirmed stop and queue clear. Only 48 commands earn credit.

On interruption, inspect the last verified checkpoint and any rack hold.
For raw receipt and reopened progress checks, use the separate
[memory-only two-head rehearsal](../tools/qualification/hil/rehearsals.md#two-head-exchange).

To rehearse a disconnect during the second pass and a fresh application
session, run the following focused checks.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--run-sil-lifecycle','tests/system/test_two_reagent_restart.py','tests/test_two_pass_review.py','tests/test_two_pass_recovery.py')
```

In `two_reagent_restart.json`, compare the completed commands separately
for each session. The simulator confirms cancellation after 24 first-stock
and six second-stock completions. The fresh simulator starts with an empty
gripper and the heads available in the rack. The app restores the saved
calibration and head identity. Declining the dock check must preserve the
checkpoint. After explicit confirmation, only the 18 remaining second-stock
wells may print. Verify return, Home Position and Disconnect.

The memory-only peer tests cover a different outcome. A verified interruption
after one of two pulse pairs allows [explicit review](print_recovery.md#review-an-interrupted-plate).
Accepting the count starts no printing. A new print request must send just
the remaining pair for that well. Missing or conflicting receipts leave the
well unresolved and prevent a retry. Simulator cancellation never establishes
the state of a physical head, rack or plate.

The Milestone 9 closeout baseline at source commit `792a7b0` passed both
complete matrices and exact replays, visible `10 -> 9` and `10 -> 11` cases
and replays, lifecycle and host-regression suites and replays, and the default
Python suite. See
`docs/sil_interactive_simulation_milestone_9_slice_6_completion_record.md`
for exact retained paths and hashes. Those artifacts document the accepted
baseline; new changes still require a source-current selection and its emitted
replay.

The Milestone 10 closeout baseline at source commit `a373433` passed the
complete nine-case experiment-design matrix and exact replay, five visible
positive/negative representatives and replays, lifecycle and host-regression
suites and replays, and the default Python suite (`4146 passed, 88 skipped`).
See
`docs/sil_interactive_simulation_milestone_10_slice_6_completion_record.md`
for retained paths, hashes, source fingerprint, and limitations. The baseline
does not make historical artifacts a substitute for source-current
qualification.

## Randomized calibration/reload lifecycle

Start with the [two-seed comparison](../tests/system/test_virtual_workflow_experiment_design_matrix.py).
For seeds 1234 and 4321, check the saved targets and replicates before
comparing each seed's assigned wells. Prepared fill uses whole drops that
fit within the volume budget. Compute expected CSV concentrations from the
case's stock counts, drop volumes and any nonprinted liquid. Rounding can
make them differ from the requested targets. See the [execution rules](execution_plan_v1.md).

For a [fresh reload](../tests/system/test_virtual_workflow_randomized_calibration_lifecycle.py)
after calibration, check that the original clean checkpoint matches the
plan ID and revision and contains zero pending intents. Validate recovery
eligibility against saved progress before dispatch. An active plate with
a missing checkpoint must stay blocked even if no wells have printed.

Use the singleton `randomized_calibration_reload_execution_v1` scenario when
a change can affect the join between experiment randomization, stock-specific
calibration, clean application-session reload, execution, or terminal
persistence. It creates the qualified seed-4321 multi-reagent design through
the real Qt editor, calibrates Design A across the 10 nL to 18 nL count
boundary, rotates into a clean application session, calibrates Water and
Design B, executes all three stock passes, and performs a third-session
completed read-only reload.

Inspect selection without executing:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario randomized_calibration_reload_execution_v1 --dry-run
```

Run retained offscreen evidence:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario randomized_calibration_reload_execution_v1 `
  --output-root verification_reports\m11-s5\offscreen `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 180 `
  --qt-platform offscreen
```

Run visible Windows evidence:

```powershell
$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario randomized_calibration_reload_execution_v1 `
  --output-root verification_reports\m11-s5\visible `
  --seed 1 --speed-multiplier 20 --timeout-seconds 240 --visible
```

Execute the exact replay list printed in `summary.txt` and stored at
`run.replay_command`; do not reconstruct it from memory. For visible
replay, retain `QT_QPA_PLATFORM=windows` in the caller environment. The
qualified direct replay shapes are:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario randomized_calibration_reload_execution_v1 `
  --output-root <exact-output-root-from-report> `
  --seed 1 --speed-multiplier 1000.0 --timeout-seconds 180.0

$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario randomized_calibration_reload_execution_v1 `
  --output-root <exact-output-root-from-report> `
  --seed 1 --speed-multiplier 20.0 --timeout-seconds 240.0 --visible
```

Require the literal reaction mapping `A1:R8`, `A2:R6`, `A3:R3`, `A4:R2`,
`A5:R7`, `A6:R4`, `A7:R1`, `A8:R5`. Final keyed droplet counts are Design A
`1,1,1,1,1,1,1,1`, Design B `3,3,1,3,1,3,1,1`, and Water
`6,6,8,6,8,6,8,8` for wells A1 through A8. Require 24 unique intents and
completed simulator DISPENSE commands, 80 droplets, pass boundaries 8/16/24,
revisions 1-6, three distinct application-session IDs, zero dispatch in
sessions 1 and 3, and terminal `completed`/`analysis_only` state.

For failure triage, inspect the report, action/assertion ledgers, and evidence
manifest from the exact failed run before changing timeouts:

```powershell
$run = "<exact-run-directory>"
Get-Content -LiteralPath "$run\summary.txt"
Get-Content -LiteralPath "$run\report.json" | ConvertFrom-Json |
  Select-Object classification, source, workload, metrics
Get-Content -LiteralPath "$run\evidence_manifest.json" | ConvertFrom-Json
```

Cleanup is successful only when `scenario.teardown` passes, every application
recorder closes, `close_succeeded` is true, and `session_lock_present` is
false. Verify those fields in the retained report:

```powershell
$report = Get-Content -Raw -LiteralPath "<exact-run-directory>\report.json" |
  ConvertFrom-Json
$report.metrics.workflow.values.cleanup_results |
  Select-Object status, failure_message, evidence
```

Do not delete the retained run after validation. The Milestone 11 closeout
baseline at source commit `a385b1b` passed offscreen and visible direct runs
and exact replays, lifecycle and host-regression suites and exact replays, and
the default Python suite (`4192 passed, 90 skipped`). See
`docs/sil_interactive_simulation_milestone_11_slice_5_completion_record.md`
for retained paths, hashes, exact evidence, and limitations.

## Optimizer 360 calibration/reload host stress

Use `optimizer_360_calibration_reload_execution_v1` for changes that can affect
optimizer-selected stocks, high-cardinality randomized designs, repeated
calibration requantization, ID-keyed execution, or terminal reconstruction.
It is Windows-only and belongs only to `host_stress`; never select it through a
Pi lane.

Inspect and run offscreen evidence:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario optimizer_360_calibration_reload_execution_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario optimizer_360_calibration_reload_execution_v1 `
  --output-root verification_reports\milestone_11a\offscreen_direct `
  --seed 1 --speed-multiplier 20 --timeout-seconds 600 `
  --qt-platform offscreen
```

Run visible Windows evidence:

```powershell
$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario optimizer_360_calibration_reload_execution_v1 `
  --output-root verification_reports\milestone_11a\visible_direct `
  --seed 1 --speed-multiplier 20 --timeout-seconds 900 --visible
```

Always run the emitted `run.replay_command` exactly. Require optimizer stocks
222.22222222222223, 100, 555.5555555555555, and 20; seven approximate and zero
unreachable targets; 360 assigned wells in rows A-O; all 24 row-P wells
unassigned; and five applied calibration records. Terminal evidence must show
pass boundaries 360/720/1080/1440/1800, 1,800 unique begins/attachments/
DISPENSE commands/completions, 46,208 droplets, revisions 1-8, three distinct
application sessions, no dispatch in sessions 1 and 3, and zero overflow,
discard, duplicate, or starvation evidence.

## 384 by 10 stress recipe

Run the [fast pass check](../tests/system/test_virtual_print_array_384x10_composed.py)
`test_compact_passes_preserve_reviewed_stress_pulse_and_volume` first.
The composed workflow stages and verifies 1,355 µs (9.99 nL) for each head.
The fixture's 1,300–1,390 µs values describe the original heads. Substituting
them for calibration would round a 5 nL target to zero from head seven onward.
The opt-in composed run checks all 3,840 stock/well completions. A full
`host_stress` result also needs the other registered workloads.

The M19 Windows run at `e6f92d8f` (seed 1, 1,000×, run ID
`c09fd651-4d9a-4b03-89d0-11b9355742e8`) **failed** the responsiveness check.
The standalone 600 s test had stopped at 3,684 completions. With the existing
1,800 s host budget the child finished in 658 s. All 3,840 unique commands
completed, all ten checkpoints were clean and the queue never starved.

Scheduling lateness reached 418 ms at p99 (limit 250 ms). The ten event-loop
gaps above one second each overlapped a different pass start. The longest
was 2,014 ms. The recorded calibration commit overlapped only 158 ms of that
gap. Inspect the surrounding UI work before attributing the delay to a write.
The failure screenshot caused a second artifact mismatch and the resource
assertion remained incomplete. Preserve the failed verdict when comparing
with a smaller run at normal speed.

### Locating UI delays during a print pass

M22 found two patterns in the M19 report above. A late heartbeat measures
how far a Qt timer missed its 10 ms interval. The gap includes those 10 ms.

| Symptom | Evidence from the 384 × 10 run | Where to look |
| --- | --- | --- |
| Ten gaps longer than a second | One per calibration Apply action. Apply covered 89–99% of each gap. None overlapped the Start click. The longest gap was 2,014 ms, including a 158 ms cached commit. | Follow the [Apply dialog](../FreeRTOS-interface/CalibrationClasses/View.py) through preview refreshes and the [model's](../FreeRTOS-interface/Model.py) calibration transaction. |
| Repeated late heartbeats | The [workflow guide](../FreeRTOS-interface/experiment_task_list.py) ran for most of the gap in 342 out of 358 cases where the timer was over 250 ms late. Its 828 snapshots took 144.8 s in total and accounted for 10,703 of 10,922 calibration file opens. | Check how often a snapshot loads and validates the same calibration document across heads. The median snapshot took 14 ms during pass one and 388 ms during pass ten. |

The ten authoritative print preflights together took 62 ms. Keep the file,
identity and preflight checks. Timing spans can nest. Never add the time
of a child to its parent's inclusive duration or treat overlap as guaranteed
time savings.

**Recheck a saved report first.** Use `metrics.responsiveness.values`
and the [heartbeat definitions](../tools/virtual_workflows/metrics.py).
Check for dropped samples and phase records. Subtract each stack capture's
`observed_gap_ms` from `captured_at_monotonic_ns` converted to milliseconds
to recover the preceding heartbeat time. Match these times against cumulative
`raw_event_loop_gap_ms` at the **start** of each interval. All 360 captures
in M19 agreed on the same time origin to 0.01 ms. If there is no reliable
alignment, report durations separately. Compare aligned intervals with
`workflow.values.action_results` and `phase_timings.records` on the same clock.
Group guide spans by start time from one `array.start_via_ui` start to the
next, ending the last group at teardown. Use
`persistence.values.authoritative_io.read_opens.by_phase` for read counts.

**Smaller checks on Windows at `51f48b48`.** The existing
[two-stock journey](../tests/system/test_virtual_workflow_multi_stock_composed.py)
at 1× completed all 48 stock/well pairs. Apply took 266 and 244 ms.
On the 384-well fixture at 1× the first Apply took 1,116 ms with a 1,028 ms
Qt gap. The initial plan lock took 214 ms. Temporary timers recorded five
calls to `_refresh_bridge_preview_from_selection` (244 ms total) and eight
to `_calibration_execution_context` (146 ms, partly inside preview). Check
which preview requests see identical state before combining them. Start
took 219 ms, including 4.5 ms of authoritative preflight.
The first two Apply actions at 1,000× took 1,143 and 1,056 ms. The 384-well
diagnostics deliberately stopped after the first or second Start and recorded
failed reports. They do not establish a new stress verdict.

**Two isolated comparisons.** These are observations from disposable saved
simulations, with no changes to the shipping application or timing limits.

- Using the [existing widget fixture](../tests/test_experiment_task_list_widget.py)
  with a real reloaded model, ten simulated heads and a 1.91 MB calibration
  file, alternate normal guide snapshots with one validated load per snapshot.
  Across five pairs, the median fell from 312 ms to 21 ms and the number
  of opens fell from 20 to one. All ten head contexts
  and the full snapshot matched. In a separate comparison, each new refresh
  matched the original behavior for a missing file, malformed JSON and a
  valid document from another plan. All three changed the guide
  snapshot. Restoring the file restored the original snapshot.
  Keep any reuse local to one refresh. Leave controller preflight independent.
- On copies of an earlier 384-well fixture with seven saved calibrations,
  apply a calibration to the next unused stock. Sharing one deep-copy memo
  across the six rollback fields in `_calibration_publication` reduced median
  time in the six copy calls from 364 ms to 117 ms and total model Apply
  from 759 ms to 489 ms over three runs per variant. The median cached commit
  took 131 and 126 ms respectively. This was a model replay, with no Qt dialog.
  Sixteen [two-stock](../tests/test_execution_two_stock_workflow.py),
  [four-stock](../tests/test_execution_calibration_volume_budget.py) and
  [recovery](../tests/test_saved_plate_recovery_integrity.py) rollback and
  retry cases passed with the temporary change. Check shared object ownership
  after rollback before adopting it. The first pass also performs the initial
  plan lock and repeated preview work, so a faster snapshot alone may leave
  a visible delay.

### Calibration reads and rollback during Apply

M23 compared the same 384 × 10 recipe on Windows at `e69a217d` (seed 1,
1,000×, 1,800 s budget, run ID `8bc20fc1-5a42-40e9-bad3-503f39c07d19`) with M19.
The run **failed** responsiveness.
All 3,840 simulated DISPENSE commands completed once. The ten checkpoints
were clean with no outstanding intent or queue starvation. The saved progress
showed one credit for each stock/well pair. All ten records matched the
expected head, 1,355 µs pulse and 9.99 nL volume.

| Observation | M19 | M23 |
| --- | ---: | ---: |
| Elapsed time | 657.5 s | 478.3 s |
| Guide snapshots and total time | 828 in 144.8 s | 755 in 21.7 s |
| Calibration file opens during guide snapshots, including controller checks | 10,703 | 1,493 |
| Median guide snapshot during pass ten | 388 ms | 41 ms |
| Scheduling lateness at p99 (250 ms limit) | 418 ms | 113 ms |
| Timers over 250 ms late, with guide taking most of the gap | 342 of 358 | 1 of 17 |
| Qt gaps over one second | 10 | 8 |
| Longest gap | 2,014 ms | 1,433 ms |
| Longest active pressure display interval | 723 ms | 1,228 ms |

Seven of the eight long gaps overlapped Apply. The longest covered 1,375 ms
of Apply on pass nine, including a 141 ms cached commit. In pass seven, a
1,196 ms gap during well completion overlapped the only pressure display
interval over one second. The file identity guard took 1,100 ms that time.
A stack sample showed path resolution. The next slowest of 15,482 guard
calls took 8 ms. Check for recurrence before changing file validation.
The extra failure screenshot again caused a secondary artifact mismatch.
The resource assertion remained incomplete.

For local work, start with the two affected checks.

- [Guide refresh](../tests/test_experiment_task_list_widget.py). Use a new
  reader for each snapshot. Share a validated document or a read failure
  across displayed heads and inactive stream checks. Keep the controller's
  live preflight independent. Test replacement, corruption and restoration.
  A later fix at `5b4a5870` blocks the displayed Print step when the live
  imaging check raises mid-refresh. This exception path was tested separately.
- [Calibration rollback](../tests/test_execution_two_stock_workflow.py).
  Interrupt publication after installation, check that the restored session
  and model share their plan and bundle, then retry. A caller holding the old
  records must be unable to change the restored records.

On the saved ten-head fixture, the full displayed state matched across the
change. Five refreshes per version gave medians of 332 ms and 19 ms, with
20 document reads and one respectively. Three model-only replays per version
on the seven-calibration fixture gave median snapshot times of 374 ms and
129 ms. Median Apply time fell from 681 ms to 512 ms. Use these comparisons
for diagnosis. Neither establishes a release verdict.

### Calibration preview and progress checks

The [simulator](../tools/sil/calibration_application.py) clears a temporary
result and refreshes history during Apply. Both operations update the
[Qt dialog](../FreeRTOS-interface/CalibrationClasses/View.py). Measure the
final preview separately from table notifications. A physical session may
produce a different sequence.

M24 repeated the first Apply on the 384-well fixture at 1×. Over three runs
per version the median action took 1,173 ms before and 1,050 ms after.
Preview requests fell from five to one and calculations from three to one.
The four explicit context validations still ran. These timed diagnostics
stopped after Start. Only the complete run below gives a stress verdict.

On five copies per version of a saved plate with seven calibrations, median
time building and checking execution context fell from 73 to 41 ms.
Model Apply took 534 and 500 ms respectively. The model still checks live
counts and saved state each time. Only read-only comparisons reuse the
freshly decoded map for both checks. The two progress maps returned in a
preview must remain independent.

M24 used the same Windows workload at `9c1d5875`, seed 1, 1,000× and
the 1,800 s budget (run ID `302b3b5f-35de-4204-8627-91bb20b9dda4`).
The run **failed** responsiveness. All ten checkpoints were clean and all
3,840 distinct DISPENSE commands completed once. Each stock/well pair
had one saved credit. All ten calibration records matched their heads,
1,355 µs pulse and 9.99 nL volume. There was no queue starvation.

| Observation | M23 | M24 | M25 |
| --- | ---: | ---: | ---: |
| Median of ten Apply actions | 1,201 ms | 985 ms | 877 ms |
| Longest Qt gap | 1,433 ms | 1,168 ms | 870 ms |
| Qt gaps over one second | 8 | 3 | 0 |
| Scheduling lateness at p99 | 113 ms | 112 ms | 115 ms |
| Longest active pressure display interval | 1,228 ms | 382 ms | 323 ms |
| Total time in Apply actions | 12.0 s | 10.1 s | 8.6 s |
| Total time waiting for well completions | 441.95 s | 462.15 s | 445.94 s |
| Elapsed time | 478.3 s | 497.9 s | 479.0 s |

Every M24 Apply action was faster than its M23 counterpart. The M24 run
spent 20.2 s more in `array.wait_for_completions`. One run per version
does not establish the cause. The three long Qt gaps in M24 were 1,012,
1,073 and 1,168 ms during Apply on passes seven, nine and ten. Each stack
sample showed the rollback copy in `_calibration_publication`. A sample
shows what was running at that instant. Time it separately. The longest gap outside
Apply was 529 ms. The pressure display delay from M23 did not recur.
The extra failure screenshot again caused an artifact mismatch and the
resource assertion remained incomplete.

### Calibration rollback snapshot

For changes to the snapshot, start with the
[failure after installation](../tests/test_execution_two_stock_workflow.py)
and [predecessor checks](../tests/test_saved_plate_recovery_integrity.py).
Only the immutable [plan revisions](../FreeRTOS-interface/ExecutionPlan.py)
can be shared. Revisit this assumption if any plan field becomes mutable.
After rollback, the model and session must share the restored bundle.
An old reference must not be able to change restored progress or calibrations.

M25 replayed Apply on disposable copies of saved 384-well plates, five runs
per version and fixture. At one saved calibration the original snapshot
copied four plan objects and 15,360 dispense objects. At seven it copied
ten plans and 38,400 dispense objects. The median snapshot fell from
48.8 to 5.6 ms and from 200.2 to 12.6 ms respectively. Late model Apply
fell from 456 to 268 ms. These replays exclude the Qt dialog.

Leave live checkpoint files closed while monitoring on Windows. Follow the
runner log and inspect saved state after exit. In M25 an external progress
check read the resume file around the time `persistence.save_resume`
raised `PermissionError`. Run `a9461799-6eeb-41e8-be92-37013362d2cc`
stopped with 1,502 credits and an uncertain checkpoint. The trace cannot
establish which process caused the error. Preserve that result separately.

The fresh M25 run at `13291313` used the M24 workload and settings
(run ID `840ee285-a6cc-4ebe-82d4-c86fdd1ca321`). All 16 required assertions passed.
The runner returned **warning** for 17 Qt gaps and four pressure display
intervals over 250 ms, plus a 197 MiB increase in resident memory
(401 to 598 MiB). No gap exceeded one second. Each of the ten Apply actions
was faster than its M24 counterpart. Of the 18.9 s reduction in elapsed
time, Apply accounted for 1.55 s and waiting for well completions for
16.21 s. Compare like actions before attributing a change to the snapshot.

All 3,840 distinct simulated DISPENSE commands completed once. Each
stock/well pair had one saved credit. All ten checkpoints were clean
and all ten calibration records matched the expected head, pulse and
volume. No queue starvation occurred.

## Milestone 12 safeguard qualification

Select the smallest catalog matching the changed boundary:

| Boundary | Matrix |
| --- | --- |
| Finalize, formulation, capacity, uploaded/excluded wells | `editor_safeguards_v1` |
| Calibration settings, durable stock/head binding, activate/start/resume/edit/recalibrate/head exchange | `execution_preflight_safeguards_v1` |
| Authoritative plan/progress/resume/revision/calibration conflicts | `authoritative_persistence_safeguards_v1` |

List and dry-run before executing. A complete matrix uses fresh child
processes and embeds its tracked capability-manifest registration in the
aggregate:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list matrices
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix authoritative_persistence_safeguards_v1 --dry-run
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix authoritative_persistence_safeguards_v1 `
  --output-root verification_reports\milestone_12 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 180
```

For every negative child, require a passing report, the exact typed
classification/code/message and UI title/control, and an empty
`metrics.persistence.values.safeguard_boundary.failed_checks`. Every shared
oracle check must be true, especially persistence/model/lifecycle/queue/
dispatch unchanged and no activation. The reordered-stock-row case is a
positive identity control: it must validate by durable IDs and still dispatch
nothing.

Persistence cases must additionally retain one `prelaunch_fault` manifest,
one changed relative path, distinct original/mutated hashes, equal source and
faulted inventories everywhere else, `application_launched: false` at fault
creation, and a locked inactive load. Fault roots must be descendants of the
current scenario root. Never edit, copy over, or delete user experiment data.

Run visible representatives with `--visible`, inspect the actual modal or
locked banner, then execute the emitted replay exactly. The required set is
three editor, four preflight, and three persistence cases documented in the
Milestone 12 execution plan. Missing-file screenshots include the unique
case-owned absolute root and therefore need not be byte-identical across
replay; the literal portable classification and all other oracle fields must
remain exact.

Closeout also requires optimizer-360 direct/replay as the immutable complex
positive control, lifecycle direct/replay, host-regression direct/replay, the
focused safeguard tests, and the default Python suite. Do not use the full
360-reaction journey for individual negative guards. For local changes to editor locks or stock recalibration, pair the
[standalone guards](../tests/system/test_virtual_workflow_execution_preflight_safeguards.py)
with [seed 197](../tests/system/test_virtual_workflow_m13_exploration_execution.py).
The standalone Apply panel uses one isolated completed well. Seed 197
uses the saved first pass and checks return-to-rack guidance while the
head is still loaded.

## Evidence layout and authority

Generated data remains beneath the ignored `verification_reports/` tree:

```text
verification_reports/
  suites/<selector>/<run>/
  matrices/<matrix>/<run>/
  exploration/<campaign>/<run>/
  virtual_workflows/pi-sil/<suite>/<run>/
```

For a suite, `selection_plan.json` records the requested order and
`aggregate.json` records each fresh child process, logs, result, and report
hash. Matrix and exploration runs use their corresponding plan and aggregate
schemas. The authoritative workflow evidence remains each child's report-v1
tree; aggregates reference and hash it instead of copying its contents.

Inspect at minimum:

- aggregate/plan selector, manifest hash, seed, source identity, and replay;
- child PID, return code, timeout state, stdout/stderr, and report hash;
- report classification, workload, actions, assertions, interaction surfaces,
  unexpected dialogs, errors, queue/starvation state, and teardown;
- screenshots for visible state and the `SIMULATION — NO HARDWARE CONNECTED`
  banner;
- evidence-manifest hashes and required snapshots/ledgers.

Never accept a successful process without exactly one valid matching report,
or a passing report whose process failed. Do not choose an arbitrary report
when discovery is missing or ambiguous.

## Exit codes and failure triage

- `0`: completed pass or warning; inspect warnings before acceptance.
- `2`: execution/evaluation completed with a failing, missing, incomplete, or
  stale result; retain all artifacts and follow the recorded reasons.
- `3`: planning, orchestration, validation, launch, or evidence-writing error;
  inspect parent output and child logs before rerunning.

`timeout` means the bounded child watchdog expired. `missing_report` and
`ambiguous_report` mean authoritative evidence could not be selected.
`identity_mismatch` includes workload, seed, source, platform, or Pi-safety
drift. An unexpected dialog, ambiguous write, stale state, or process/report
disagreement fails closed.

Reproduce a failure with the exact retained replay. Do not increase a timeout
until logs and progress evidence show a slow but advancing workload; do not
wait out a clearly stalled process merely because a larger watchdog remains.
If a correction changes an execution input, treat older reports as historical
and regenerate affected current-source evidence.

## Source freshness and capability coverage

The source-tree fingerprint covers tracked and non-ignored execution and
verification inputs. Documentation, retained reports, caches, and runtime
artifacts are excluded. A matching fingerprint establishes byte-level source
freshness for the current platform checkout; evidence age is informational and
never schedules a run.

Coverage evaluation uses only aggregates named explicitly by the operator:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --coverage-from <standard-aggregate.json> `
  --coverage-from <lifecycle-aggregate.json> `
  --coverage-from <host-regression-aggregate.json> `
  --coverage-from <host-stress-aggregate.json> `
  --output-root verification_reports\suites
```

Run the emitted coverage replay exactly. `pass`, `fail`, `incomplete`,
`missing`, and `stale` are distinct outcomes. Coverage never writes generated
status into the tracked manifest and cannot turn matrix or exploration
evidence into registered scenario coverage.

A Windows-only evidence set is expected to leave Pi-only capabilities
`incomplete`, so the combined evaluator can return nonzero even when every
Windows capability passes. Review the per-capability counts: a Windows closeout
requires zero failed, stale, or missing Windows capabilities. Validate Pi
capabilities separately from an authorized, source-current Pi aggregate and
bundle.

## Pytest temporary roots

SIL session tests intentionally reject any session root that overlaps the
repository. Therefore, do not place pytest `--basetemp` below
`verification_reports` or anywhere else in the checkout. The default Windows
pytest temp directory may also have inherited permission problems. Use a fresh,
explicit root below `%LOCALAPPDATA%\Temp\LabCraft`, for example:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  --basetemp "$env:LOCALAPPDATA\Temp\LabCraft\pytest-<purpose>-<unique-id>"
```

Use a new suffix for each invocation. Do not weaken the session repository-
overlap guard to accommodate an in-repository basetemp.

## Raspberry Pi safety

Pi execution requires authorization covering the named host and workload.
Reuse current authorization when it covers this operation.
Before access, confirm a clean checkout at the intended branch/commit and run a
wrapper dry run. The wrapper never updates code, installs packages, changes Pi
configuration, or cleans artifacts.

Only `pi_primary` and explicit `pi_stress` suite selectors may execute. Pi
capability selectors remain planning-only so they cannot select stress
indirectly. The complete aggregate parent and children remain inside one
Bubblewrap private-device, read-only-root, no-network boundary. Every child
must match the preflight, traced proof, source, Qt/Pi identity, proof/trace
hashes, and zero prohibited-device-access result.

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <authorized-host> -PiUser <authorized-user> `
  -Suite pi_primary -Seed 1 -SpeedMultiplier 100 -ReplaySuite -DryRun
```

Remove `-DryRun` only after authorization and exact-source confirmation. Suite
mode retrieves and validates one bundle containing the original and replay
aggregates. Remote evidence remains in place. Never run `pi_stress` merely as
part of ordinary primary qualification.

## Retention and future cleanup policy

Slice 8 implements no deletion or automatic retention timer. Until a separate
cleanup operation is approved:

- retain milestone, release, baseline, visible, replay, stress, and Pi
  qualification evidence referenced by a completion record;
- retain every failure until its cause and replacement evidence are reviewed;
- retain authoritative raw reports required by accepted baseline summaries;
- keep remote Pi roots until the retrieved bundle and every member hash have
  validated locally;
- never delete by glob, guessed timestamp, “latest” selection, or an
  unvalidated path.

A future cleanup operation must be separately approved, restricted to cleanup
roots from a validated manifest beneath `verification_reports/`, previewed
before execution, reject traversal/symlinks/overwrites, preserve tracked files
and accepted baselines, and report exactly what was removed and whether a
validated local copy remains. No such operation is authorized by this runbook.
