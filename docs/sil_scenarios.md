# Virtual workflows and scenarios

Use the [SIL operator runbook](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) to choose a workflow.
This reference covers the registry, scenarios, matrices and seeded exploration.
Milestone results below describe the recorded revisions. They do not set current test requirements.
Run command examples from the repository root.

## Real-UI Virtual Print-Array Workflow

Slice 5 adds a separate verification CLI that constructs the real Model,
Controller, MainWindow, 16-by-24 well widget tree, and execution persistence
under explicit simulation dependencies. It connects only to the literal
`SIMULATED` port and completes 96 wells (rows A-D) through the UI start button.
No MCU, serial port, camera, GPIO, balance, updater, or manual operator action
is used.

Prerequisites:

- the repository `env` virtual environment with real PySide6;
- a writable output root;
- `QT_QPA_PLATFORM=offscreen` for headless use (set automatically by the CLI
  unless `--visible` is supplied).

### SIL scenario registry and capability manifest

The `legacy_experiment_read_only_v1` scenario materializes a deterministic
older experiment with one complete well and one partial well. It uses the real
Experiment Editor to select **View Older Experiment**, verifies the exact saved
targets and progress in the main window, validates the prefilled plate-reader
analysis preview, then opens the read-only editor directly and creates a fresh
editable copy with its **Create Editable Copy...** button. The report records
source hashes, disabled hardware controls, and zero machine/simulator dispatch.

Run it offscreen or visibly:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario legacy_experiment_read_only_v1 `
  --output-root verification_reports\legacy_read_only

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario legacy_experiment_read_only_v1 `
  --visible `
  --output-root verification_reports\legacy_read_only_visible
```

The lifecycle pytest entry point is:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_virtual_workflow_legacy_read_only.py
```

The 24-well smoke, 96-well regression, and 384x10 stress IDs are
registered in
`tools/virtual_workflows/registry.py`. The CLI obtains its `--scenario`
choices from that registry. All three IDs dispatch through generic composed
journeys. The 384x10 legacy `VirtualPrintArrayScenarioConfig` runner remains
directly callable as a parity oracle while Slice 8 terminal validation is
pending.
For compatibility, the CLI default remains `virtual_print_array_96_v1`;
suite selection is not a CLI feature yet.

The tracked current-truth portfolio is
`tools/virtual_workflows/manifests/capability_coverage_v1.json`, with schema
identity `labcraft.sil_capability_coverage` version 1. It records capabilities,
registered scenarios, planned/active suites, intended schedules, embedded
action/assertion IDs, limitations, and freshness policy. Generated reports do
not rewrite it. The `standard` suite is active and selects only
`print_array_smoke_24_v1`. The active `lifecycle` suite includes the verified
editor, older-experiment read-only, and 24-well soft-stop/resume scenarios.
Candidate gates remain executable directly but do not join the suite until
they pass; suite/capability CLI selection is not available yet.

Validate registry/fixture drift, manifest references, portable paths, test
nodes, Pi safety requirements, and current capability claims with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_virtual_workflow_manifest.py `
  tests\test_virtual_workflow_contract_freeze.py
```

Validation failures identify the manifest field or stable ID that drifted.
Keep all manifest paths repository-relative with POSIX separators, do not store
credentials or machine-local paths, and do not mark a capability `covered`
without an active assertion-backed scenario. This validation is read-only and
does not launch Qt, a workflow, physical hardware, or a remote Pi operation.

Reusable scenario actions live in `tools/virtual_workflows/actions.py`. The
legacy scenario adapter now composes those actions through one per-run context
and global deadline while preserving the two registered IDs, fixtures, CLI,
report-v1 envelope, and comparison behavior. Each report records ordered
action, milestone, and cleanup evidence beneath
`metrics.workflow.values`. Validate the action contracts without launching a
workflow with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_virtual_workflow_actions.py `
  tests\test_virtual_workflow_manifest.py `
  tests\test_virtual_workflow_contract_freeze.py
```

The reusable layer lazily imports Qt only for UI operations, accepts only the
literal simulated machine path supplied by the existing adapter, and always
attempts the full cleanup sequence even after timeout or failure.

### SIL pytest tiers

The standard Python test selection runs one composed real-UI SIL scenario:
`virtual_print_array_24_v1`, covering A1 through A24 with one virtual stock.
It constructs the real MainWindow, Controller, Model, 16-by-24 plate widget,
authoritative execution files, and simulated machine. It must complete within
60 seconds and retain the normal report-v1 evidence and five named
screenshots. After the final well completes, the same live session reopens the
printer-head calibration dialog and generates a synthetic diagnostic result.
The report proves the preview and diagnostic controls remain available while
Apply is unavailable and authoritative execution artifacts remain unchanged.
It then returns the final printer head through the normal rack UI, opens the
editor directly in read-only mode, and activates **View Completed Experiment**.
Any saved-progress choice popup is treated as a workflow failure.
The `execution.same_session_completed_projection_exact` assertion proves the
displayed assignments, targets, and completed progress match the authoritative
plan while the Controller stays idle, no machine/simulator command is
dispatched, and all experiment-directory files remain byte-identical. Its
evidence is stored at
`metrics.persistence.values.same_session_completed_projection`.

Run the standard smoke directly with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\system\test_virtual_workflow_smoke.py
```

Longer composed SIL tiers are opt-in:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-regression `
  tests\system\test_virtual_print_array_96_composed.py `
  tests\system\test_virtual_print_array_workflow.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_virtual_print_array_384x10_workflow.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle
```

To exercise the completed-execution fresh-session boundary directly, run:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_virtual_workflow_randomized_calibration_lifecycle.py
```

This reload check requires the printer-head diagnostic launcher to be disabled
with historical-analysis guidance and verifies that activation causes no
machine or simulator dispatch. If either boundary fails, retain the generated
report and inspect the `execution.completed_terminal_reload_exact` or
`calibration.post_completion_diagnostics_available` assertion evidence. For
the same-session completed-display boundary, inspect
`execution.same_session_completed_projection_exact` under
`metrics.persistence.values.same_session_completed_projection`.

The lifecycle command runs create/finalize, prepared rename/refinalize,
post-start lock/editable-copy, and the 24-well soft-stop/resume workflow.
Without these flags, tests marked `sil_lifecycle`,
`sil_regression`, or `sil_stress` are collected but skipped; all editor
fixture contracts are still checked.
Fast registry, manifest, report, comparison, and local Pi safety-contract
tests continue to run normally.
The `sil_pi_contract` marker never launches a remote Pi operation; remote Pi
execution remains an explicit, separately authorized command.

Run the editor create/finalize lifecycle directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_create_finalize_v1 `
  --timeout-seconds 60
```

This scenario clicks the real Experiment Editor button, creates a fresh design,
selects A1 and A2 through the Printable Wells dialog, enters one fixed 1x
droplet stock, updates reactions and stock solutions, and presses `Finalize Experiment`. It validates the
prepared execution plan, immutable revision, compact progress, both key CSVs,
and the absence of calibration/printing history. It then reloads the saved
design and activates the authoritative runtime without rebuilding the design.
A passing report retains `editor_opened`, `generated`, `finalized`,
`reloaded`, and `validated` screenshots and reports every declared lifecycle
assertion as `pass`.

Run the prepared rename/refinalize regression directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_prestart_rename_refinalize_v1 `
  --timeout-seconds 60
```

This scenario first creates the minimal A1/A2 prepared experiment, then
reopens the real editor and changes the name, replicate count, selected wells,
printed/final volumes, reagent targets, reagent mode, and fill mode. It
updates again and presses `Finalize Experiment`. Its target contract requires a single
renamed directory, a fresh revision-1 prepared plan for A1-A6, archived
superseded prepared artifacts, zero progress, consistent key files/runtime
assignments, and a `ready_to_start` reload.

An untouched `PREPARED` execution remains editable after disk reload. Both
Save and `Finalize Experiment` publish material pre-start edits through the same transactional
replacement path. Started, progressed, resumed, calibrated, or invalid
executions remain fail-closed and require the editable-copy workflow instead.

The Experiment Editor exposes five explicit lifecycle actions:

- `Finalize Experiment` is enabled for a new draft or editable `PREPARED` design.
  A `ready_to_start` eligibility result does not relabel an editable design.
- `Load Experiment` is enabled for a locked, inactive saved experiment whose
  authoritative runtime can be reconstructed.
- `View Completed Experiment` is enabled only for a valid authoritative
  `COMPLETED` execution. It closes the editor and populates the main plate,
  stock, reaction, well-assignment, target, and final-progress display from
  the saved plan and progress. Every assigned well is shown complete and the
  Experiment Guide reports `Next: Experiment complete`.
- `Experiment Loaded` is disabled when that saved experiment is already
  active.
- `Experiment Locked` is disabled for blocked, stopped, invalid, ambiguous, or
  otherwise non-activatable saved executions.

`Load Experiment` only restores the saved experiment setup and progress. It does not start or
resume printing; the operator must still use the applicable print/start or
resume action. Locked executions show a full-width lifecycle banner while the
lower status line remains available for transient details and errors.

`View Completed Experiment` is display-only. It does not activate the
authoritative runtime, create or repair a resume checkpoint, rewrite exports
or audit files, assign saved reagent heads to physical rack slots, change the
Controller out of `idle`, or send machine/simulator commands. Start Array,
plate calibration, and stock-preparation controls remain disabled while this
completed projection is displayed. Use `Create Editable Copy...` for any
change; the completed source remains byte-identical.

Run the post-start editor boundary directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_post_start_lock_v1 `
  --timeout-seconds 60
```

This scenario creates and activates the minimal experiment, durably advances
its plan to revision 2 with `lock_reason=printing_started`, and opens the real
editor without issuing a print command. It requires every in-place mutation
surface to be read-only, a visible lifecycle banner with explicit copy
guidance, and an enabled
`Create Editable Copy...` path before it attempts the copy. The active source
remains byte-identical, while the copy accepts a tolerance-only edit and
finalizes as a distinct revision-1 `PREPARED` execution that is
`ready_to_start`. `Create Editable Copy...` always uses the currently loaded
`experiment_design.json`, asks only for a new name in a widened dialog, and
publishes the fresh copy beside the source directory. The simulation checks
that only the editor changes until finalization. It also verifies that the
copy starts without execution, progress, calibration or printing history.
The scenario is active in the lifecycle suite.

Milestone 7 Slice 6 routes this scenario through the shared composed journey
runner. The normal editor controls still own source creation, locked-state
inspection, in-place rejection, editable-copy creation, tolerance editing,
finalization, and prepared-copy reload. The deliberate zero-progress
authoritative activation and `printing_started` lock are recorded as `model`
actions and are excluded from UI coverage; no machine is connected and no
print command is issued. Raw QTest/modal handling now has one owner in
`ExperimentEditorDriver`, and the retained direct runner delegates to the
same page driver, authoritative evidence, and assertion policy for parity.

Run the focused composed Slice 6 gate and a visible replayable journey with:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_virtual_workflow_editor_post_start_composed.py `
  tests\system\test_virtual_workflow_editor_post_start_lifecycle.py

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_post_start_lock_v1 `
  --output-root verification_reports\milestone7-slice6-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 60
```

Execute the exact `run.replay_command` retained in `report.json`. The stable
fixture hash, action IDs/multiplicity/surfaces, assertion decisions,
screenshots, source immutability, copy freshness, classification, and cleanup
must match; generated identities, paths, timestamps, durations, and
identity-bearing hashes may differ. If a Qt node materially exceeds its
normal bounded runtime, rerun that exact node with a fresh `--basetemp` below
`$env:TEMP\LabCraft`. The complete Python suite remains deferred until the
final Milestone 7 validation.

Milestone 7 Slice 7 migrates the default `virtual_print_array_96_v1`
regression to the same shared one-stock composed journey as the 24-well
smoke. The normal editor selects A1-D24, machine/rack/calibration/array
controls report truthful UI surfaces, and a reusable regression evidence
profile adds the 48-completion midpoint, responsiveness, resources,
persistence I/O, queue-starvation, injected-stall, report-set, comparison,
and paired local Pi-evidence contracts. The 384x10 stress runner remains
unchanged.

The frozen fixture still describes a 5 nL prepared design value and a 10 nL
design target at 1300 us and 1.2 psi. The application-owned pulse-aware SIL
calibration model deterministically measures 9 nL at 1300 us; the normal
calibration dialog therefore applies 9 nL. Slice 7 records and validates the
5-to-9 nL selected/applied result while preserving the fixture bytes and the
10 nL design target. This is synthetic application-path evidence, not a
physical volume-accuracy claim.

Run the composed/direct parity and retained failure gates with:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-regression `
  tests\system\test_virtual_print_array_96_composed.py `
  tests\system\test_virtual_print_array_workflow.py

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_96_v1 `
  --output-root verification_reports\milestone7-slice7-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 90
```

Inspect the six named screenshots (`editor_opened`, `generated`, `ready`,
`printing`, `mid_array`, and `completed`) and execute the exact retained
`run.replay_command`. A calibration-dialog timeout fails closed with retained
evidence; retry that exact run once in a fresh output root. Two consecutive
failures block the migration. The complete Python suite remains deferred to
the final Milestone 7 validation.

Before the first pressure-sweep, stream-volume, droplet `Calibrate All`, or
stream `Calibrate All` start while the authoritative plan is still
`PREPARED`, the UI requires `Start Calibration` confirmation. `Cancel` is the
safe default and occurs before calibration mode preflight, machine-setting
changes, queue creation, or callbacks. The model remains authoritative for the
durable `calibration_started` lock when a result-producing calibration starts
against a prepared or active authoritative execution. A completed or aborted
execution in the same live session can still run and record pressure-sweep,
stream-volume, and recheck diagnostics without relocking or revising the
terminal plan; **Apply** remains unavailable. Reopened historical executions
remain analysis-only and cannot launch calibration processes.

Run the print-array soft-stop/resume lifecycle directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_soft_stop_resume_24_v1 `
  --timeout-seconds 60
```

This scenario starts A1-A24 through the real UI, queues the real
`Stop After Well` click when completion 6 is observed, and requires the
confirmed watermark/clear/park path to reach an empty paused checkpoint with
`ready_to_resume`. It observes 250 ms of stopped quiescence, clicks
`Resume Print` through the real UI, and requires 24 exact terminal
stock/well completions. A passing report contains `ready`, `printing`,
`stop_requested`, `stopped`, `resumed`, and `completed` screenshots and
reconciles every begun, discarded, reissued, and completed intent. This is
functional lifecycle evidence; responsiveness, resources, and performance
are `not_applicable`.

Run the strict authoritative reload scenario directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario authoritative_reload_resume_24_v1 `
  --timeout-seconds 60
```

This scenario uses one `QApplication` but constructs two independent
Model/Controller/MainWindow/simulator sessions over the same isolated
scenario root. The first session reaches a clean paused checkpoint and tears
down. The second opens the real Experiment Editor, selects the persisted
folder, and selects `Load Experiment` before a real UI resume.

The scenario is active in the lifecycle suite. The persisted design is loaded
through the real editor without changing its authoritative disk identity,
`Load Experiment` restores the exact partial progress without starting or
resuming printing, and the real
`Resume Print` path completes A1-A24 without replaying any pair completed by
the first session. A passing report contains eight ordered screenshots, both
session cleanup records, disk/model/plan identity evidence, per-session
command-sequence evidence, and exact combined intent reconciliation. This
proves a fresh MVC/simulator composition within one SIL process; it is not an
operating-system restart or physical-hardware resume.

Run the multi-stock virtual-head lifecycle directly with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_multi_stock_24x2_v1 `
  --timeout-seconds 60
```

This composed scenario promotes the former stress-derived reduced test into a
strict tracked A1-A24 by two-stock fixture. It creates the design, stages and
returns both distinct virtual heads, calibrates both heads, and starts each
stock pass through normal Qt controls. It requires an idle, drained simulator
queue before the initial stage, between-pass exchange, and final return.
The first pass must leave the original plan `ACTIVE`; the second must finish
the same plan as `COMPLETED`. A passing report proves the stock/head identity,
effective pulse width and pressure, two durable pass boundaries, and all 48
stock/well pairs exactly once with no discarded or outstanding intents.
It also retains `editor_opened` and `generated`, followed by
`stock_1_ready`, `stock_1_printing`, `stock_1_completed`,
`stock_2_staged`, `stock_2_printing`, and `completed` screenshots.
Responsiveness, resources, and performance are `not_applicable`.

Lifecycle scenarios are single-run functional evidence. They reject Pi
evidence, injected-stall controls, report-set repetition, and baseline
creation. `--visible`, `--qt-platform`, `--output-root`,
`--timeout-seconds`, and `--speed-multiplier` remain accepted; speed changes
only the isolated simulator configuration and is not performance evidence.

Run the normal one-timescale characterization:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_96_v1 `
  --speed-multiplier 1 `
  --timeout-seconds 180
```

Run the accelerated probe self-check, which deliberately blocks the Qt thread
for 300 ms after well 48 and requires both phase attribution and a captured
main-thread stack:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_96_v1 `
  --speed-multiplier 100 `
  --inject-ui-stall-ms 300 `
  --inject-after-completion 48 `
  --timeout-seconds 180
```

Use `--visible` for local visual inspection. If `QT_QPA_PLATFORM=offscreen` is
already set in the shell, remove it before a visible run.

Reports are retained beneath:

```text
verification_reports/virtual_workflows/virtual_print_array_96_v1/<UTC>_<commit>/
```

### Opt-in 384-well by 10-stock stress workflow

`virtual_print_array_384x10_v1` exercises the same real UI, Controller, Model,
simulator, and authoritative persistence path for ten sequential stock passes
over all 384 wells. The fixture contains ten calibrated droplet-mode heads and
3,840 distinct stock/well completions. Between passes, the scenario performs a
virtual operator head exchange through the reusable rack Swap/Load/Unload
driver while the command queue is idle; no physical head, port, camera, or
other hardware dependency is used. The byte-identical fixture retains its
10 nL design target and original head metadata. The composed recipe uses a
fixed 1,355 us synthetic calibration, whose integer pulse-aware model result is
9.99 nL, to preserve one normal-UI dispense per stock/well. This is synthetic
application-path evidence, not a physical calibration claim.

This is an opt-in characterization, not part of routine pytest or the accepted
96-well comparison baseline:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_384x10_v1 `
  --speed-multiplier 100 `
  --timeout-seconds 1800
```

The run requires exactly 3,840 cached progress updates and no full progress
rebuilds or hot-path authoritative reads. It preserves 11,520 resume and 3,840
progress `fsync`/atomic-replace calls. Its 15,380 identity guards comprise four
guards per completion plus a read-only preflight identity guard and a
preparation identity guard for each of the ten stocks. The final checkpoint
must retain zero intents and the terminal authoritative bundle must validate.

The report additionally records ten pass transitions, active pressure-render
intervals, resident-memory growth, bounded event-retention counters, cumulative
serialized progress bytes, and the final file sizes. Cumulative serialized
bytes are write volume over the whole run, not simultaneous disk usage.
Service gaps or active pressure-render intervals above 250 ms produce an
informational stress warning. A maximum above 1000 ms, or scheduling-lateness
p99 above 250 ms, is a functional stress failure. These limits apply only to
this opt-in stress workload and do not change comparison policy v1.

Reports are retained beneath:

```text
verification_reports/virtual_workflows/virtual_print_array_384x10_v1/<UTC>_<commit>/
```

Each successful run contains the validated JSON report, text summary, bounded
event trace, stack diagnostics, retained isolated config/experiment/calibration
roots, and ready/printing/mid-array/completed screenshots. Failed runs retain a
traceback and failure screenshot when possible. Generated reports are ignored
by Git and are machine-specific.

Slice 8 implementation, offscreen terminal validation, visible Windows
qualification, and exact replay validation are complete.
The reusable rack, final-pass deadline, pressure-readiness, and guarded
ACTIVE-plan cache corrections remain in place. The diagnostic closeout adds a
rolling 120-second no-progress watchdog with bounded Controller/simulator/
checkpoint evidence and separates the composed and legacy-direct stress test
nodes. Focused 100x/1,000x simulator and Controller soaks each preserved 4,000
handler-driven lookahead operations, so no scheduler correction was made.

An isolated real 384-completion persistence run completed in 4.009 seconds
with a 12.573 ms maximum per completion, all 1,536 `fsync` and replacement
calls, zero hot-path reads, and zero full progress rebuilds. Two subsequent
composed stress runs each completed all 3,840 operations without failed actions
or queue starvation. The first proved that nine apparent pressure-render gaps
were the nine intentional inactive windows between stock passes. Active render
intervals are now segmented by pass; the corrected run excluded those nine
boundaries and measured a 256.192 ms maximum.

The follow-up revision-history remediation now validates one calibration
successor against the active session's already validated in-memory history.
It preserves the existing atomic writes and pre/post-write file-identity
guards; cold activation, partial-commit recovery, and terminal closeout still
validate the complete immutable chain. Seven injected write failures prove
that partial commits never advance the cache and recover through the existing
full-validation path.

The final composed 384x10 node passed all 3,840 operations in 383.65 seconds
with zero starvation. Maximum event-loop gap was 685.460 ms,
scheduling-lateness p99 was 81.616 ms, and active pressure-render maximum was
252.072 ms. Nine cached calibration commits had a maximum of 181.185 ms and
performed no full bundle refresh; terminal closeout retained one full-chain
validation. The separate direct-parity node also passed.

The retained pre-correction visible run and exact replay failed closed at
1,536 operations on the same fifth-head rack Swap interaction. A focused
real-session test now reaches that UI boundary without printing: it seeds ten
heads, assigns four slots, and cycles the remaining six through the real rack
Swap combobox. Diagnostics showed that Qt highlighted the correct popup row
but suppressed the release inside its post-open double-click guard. The shared
mouse-only driver now waits out that bounded guard before the item click.

Run the fast rack-only gate headlessly or with a real Windows window:

```powershell
.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle tests/system/test_virtual_workflow_rack_swap.py
$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe -m pytest -q -s --run-sil-lifecycle tests/system/test_virtual_workflow_rack_swap.py
```

Three fresh visible rack-only processes passed all six swaps in under nine
seconds each. The subsequent full visible workflow and its exact emitted
replay both completed 3,840/3,840 operations with zero failed actions, failed
assertions, or starvation and drained terminal queues. Slice 8 is complete;
the full pytest suite was deferred to final Milestone 7 validation.

### Mid-array disconnect fail-closed workflow

Milestone 7 Slice 9 adds the composed
`print_array_disconnect_mid_array_24_v1` lifecycle. It creates the normal
24-well one-stock experiment, starts through the real array control, and uses
the normal connection button to disconnect after exactly six durable
completions. The canonical simulator confirms that its queue is drained before
the Controller retires the two canceled look-ahead intents. Unconfirmed or
physical-runtime cancellation is never treated as safe to discard.

The passing boundary retains an ACTIVE plan, Controller `resume_ready`,
authoritative `ready_to_resume`, six completed stock/well pairs, a disconnected
and unhomed machine, zero pending intents, and 250 ms of quiescence. It does not
resume or finish the remaining wells; this focused scenario proves the
disconnect boundary independently.

Run it offscreen or through a visible Windows window:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_disconnect_mid_array_24_v1 `
  --seed 19 `
  --speed-multiplier 20 `
  --timeout-seconds 60

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_disconnect_mid_array_24_v1 `
  --seed 19 `
  --speed-multiplier 20 `
  --timeout-seconds 60 `
  --visible
```

Reports retain the action/assertion ledgers, six named screenshots, state
trace, hashes, seed, exact replay command, and cleanup evidence beneath
`verification_reports/virtual_workflows/print_array_disconnect_mid_array_24_v1/`.
If a visible teardown ever opens a command-error dialog, verify that application
component cleanup blocks deferred child-widget signals before hiding and
deleting the window. Slice 9 and the final Milestone 7 Python validation are
complete; seeded exploration and manual suite selection remain Milestone 8
work.

### Mixed droplet/stream composed lifecycle

Milestone 8 Slice 1 registers `print_array_mixed_mode_24x2_v1` in the manual
lifecycle suite. The journey reuses the composed editor, rack, calibration,
stock-pass, persistence, and teardown phases. It drives a 9 nL droplet pass
and a 60 nL stream pass through normal Qt controls, performs two five-droplet
trials in the real `ManualRefuelCheckDialog`, records Stable, and then crosses
the normal stream array-start preflight. This is synthetic application-facing
SIL evidence, not proof of physical printing, flow, pressure, or refueling.

Run it offscreen or visibly, then use the exact replay command emitted in the
report:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_mixed_mode_24x2_v1 `
  --output-root verification_reports\milestone8-slice1 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_mixed_mode_24x2_v1 `
  --output-root verification_reports\milestone8-slice1-visible `
  --seed 1 --speed-multiplier 20 --timeout-seconds 120 --visible
```

Run the focused tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_virtual_workflow_page_drivers.py `
  tests\test_virtual_workflow_actions.py `
  tests\test_virtual_workflow_journey_phases.py `
  tests\test_virtual_workflow_assertions.py `
  tests\test_virtual_workflow_manifest.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\test_manual_refuel_check_dialog.py `
  tests\test_sil_manual_refuel.py `
  tests\system\test_sil_stream_calibration_lifecycle.py `
  tests\system\test_virtual_workflow_mixed_mode_composed.py `
  tests\system\test_virtual_workflow_multi_stock_composed.py `
  tests\system\test_virtual_workflow_smoke.py
```

Reports retain nine screenshots, exact UI/harness action surfaces, the two
calibration records, the passed manual-refuel record and ordering, 48 durable
completion intents, hashes, seed, replay command, and clean teardown. The full
pytest suite remains deferred to the final Milestone 8 validation.

### Manual SIL selection and changed-source recommendations

Milestone 8 Slice 2 adds a read-only planning surface over the validated
capability manifest. Dry runs do not schedule or execute tests. Operators
still decide when to run a journey; Milestone 8 Slice 3 adds explicit host
execution for the same suite and capability selectors.
Listing, recommendations, and dry runs print deterministic JSON to stdout and
return before importing Qt or constructing the application; they do not create
anything beneath `verification_reports/`.

Inspect the catalog or produce plans with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list all

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite standard --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite lifecycle --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --capability execution.mixed_droplet_stream_lifecycle --dry-run
```

The standard plan is frozen at `print_array_smoke_24_v1`, order 1, seed 1,
and a 60-second timeout. A different explicit seed or timeout fails closed.
Lifecycle plans retain the manifest order and each scenario's declared
timeout. Omitting `--dry-run` now executes the selected Windows plan through
the Slice 3 fresh-process aggregate runner.

Request recommendations for all staged, unstaged, and untracked paths, or
override Git discovery with one or more explicit repository paths:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --recommend-changed

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --recommend-changed `
  --changed-path tools/virtual_workflows/page_drivers.py
```

Recommendations report matching capability status, source-area reasons, and
ordered active scenarios, but never authorize execution. Deferred capability
matches remain visible as gaps and cannot be selected. Pi plans additionally
require `--target-pi`, `--pi-preflight`, and `--pi-hardware-proof`; those files
are validated before a plan is emitted. Direct `--scenario` execution remains
unchanged, and `--dry-run` alone plans the legacy default scenario.

Run the Slice 2 focused gates with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests/test_virtual_workflow_selection.py `
  tests/test_virtual_workflow_manifest.py `
  tests/test_virtual_workflow_contract_freeze.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests/system/test_virtual_workflow_smoke.py
```

If selection reports manifest drift, validate the tracked manifest before
running a scenario. If a Pi plan is rejected, regenerate or transfer matching
preflight/hardware-isolation evidence rather than bypassing validation. No
unattended scheduler, suite artifact writer, or cleanup command is introduced
by this slice.

### Isolated host SIL suite execution

Milestone 8 Slice 3 executes `--suite` and `--capability` selections only when
an operator invokes them. Each selected journey runs sequentially in a fresh
Python child process through the unchanged direct `--scenario` CLI. This keeps
Qt and application state out of the parent process and prevents state from one
journey leaking into the next.

Run the standard lane, a capability, or the complete lifecycle portfolio with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite standard --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --capability execution.mixed_droplet_stream_lifecycle `
  --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --suite lifecycle --output-root verification_reports\suites `
  --seed 1 --speed-multiplier 1000
```

Without an explicit output root, aggregates use
`verification_reports/suites`. Each run contains the hashed selection plan,
`aggregate.json`, `summary.txt`, and ordered `children/<order>_<scenario>/`
directories. Child stdout/stderr and the authoritative report-v1 tree remain
separate; the aggregate references and hashes them rather than copying their
evidence.

Every selected child runs even after an earlier failure. A child passes only
when its process result agrees with exactly one valid, identity-matched report.
The aggregate returns 0 for pass or warning, 2 for a completed failing
selection, and 3 for orchestration or aggregate-writing failure. A per-child
watchdog uses the selected scenario timeout plus 60 seconds, then terminates
and, after five seconds, kills a still-running child while retaining logs.

Pi execution, repetition, fault injection, report sets, baselines, comparisons,
and performance-threshold controls remain unavailable for aggregate runs.
Use direct `--scenario` execution for supported single-scenario controls. For
visible qualification, set `QT_QPA_PLATFORM=windows`, add `--visible`, and run
the exact replay command printed by the aggregate summary.

### Capability coverage and source freshness

Milestone 8 Slice 4 adds an offline, operator-invoked join from retained Slice
3 aggregates to the tracked capability manifest. It does not schedule or run a
workflow. Name every input explicitly; the evaluator validates the aggregate,
its selection plan, child reports, and all referenced hashes before assessing
required scenarios, assertions, semantic actions, declared interaction
surfaces, verification layers, and source identity:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --coverage-from verification_reports\suites\capability__execution.mixed_droplet_stream_lifecycle\<run>\aggregate.json `
  --output-root verification_reports\suites
```

Repeat `--coverage-from` to supply an explicit multi-aggregate evidence set.
Coverage mode rejects scenario/suite execution, planning, Pi, visibility,
timing, repetition, fault injection, baseline, and comparison controls. It
never scans for a convenient latest result and never writes generated status
back into the tracked manifest.

Each evaluation creates
`verification_reports/suites/coverage/<timestamp>_<run-id>/coverage.json` and
`summary.txt`. Capabilities are classified as `pass`, `fail`, `incomplete`,
`missing`, or `stale`. A narrower suite cannot claim a whole capability when
other manifest-active scenarios are absent, and an action recorded through a
different interaction surface cannot satisfy a UI claim. Exit code 0 means all
in-scope capabilities passed, 2 means the evaluation completed with at least
one non-pass capability, and 3 means input validation or artifact writing
failed.

Report-v1 source identity now includes a versioned source-tree fingerprint.
It covers Git-tracked and non-ignored execution/verification inputs while
excluding documentation, retained reports, caches, and runtime artifacts.
This makes intentionally uncommitted but byte-matching evidence comparable
without letting a later source change appear current. Legacy reports remain
readable, but without the fingerprint they are `incomplete`; a complete
otherwise-passing report with a different fingerprint is `stale`. Evidence
age is always retained as informational metadata and does not schedule or gate
manual testing.

### Parameterized SIL calibration matrix

Milestone 8 Slice 5 adds the operator-invoked
`mixed_mode_calibration_v1` matrix. Its eight typed cases reuse the existing
mixed-mode journey and tracked reference fixture while varying droplet/stream
pairing, stock order, calibration profile, and manual-refuel outcome. Generated
case data stays in memory; the matrix does not create a fixture or workflow
body for each variation.

Milestone 9 Slices 3-5 add `calibration_requantization_v1`. Its first three
one-stock, 24-well droplet cases freeze exact catalog-owned count oracles for an
idempotent `10 -> 10` calibration, an 8 nL to 9 nL volume increase producing
`10 -> 9`, and a 10 nL to 9 nL volume decrease producing `10 -> 11`. Passing
evidence reconciles the prepared plan, visible preview, calibrated plan,
zero-progress persistence, runtime, durable intents, simulator commands, and
terminal added counts by exact stock and well identity.

Three appended grouped-oracle cases cover mixed `1 -> 1` and `10 -> 9`
multi-target wells with zero fill omitted from dispatch, an executed stream
`40 nL / 4 drops -> 10.8 nL / 15 drops` mode transition with exact completed
bundle reload in a fresh application session, and fill-stock `4 -> 5`
requantization while non-fill remains at 6 drops. Their positive intent counts
are 36, 48, and 48 respectively.

The final two cases complete the eight-case catalog. The missing-fill
safeguard first records a valid 9 nL calibration, then drives a real
`droplet_to_stream` 60 nL Apply whose zero-drop reagent preview would require
an absent fill stock. It passes only when the real `Apply failed` dialog is
shown, the authoritative bundle remains byte-identical, and no array start,
durable intent, or simulator dispense occurs. The two-reagent isolation case
completes reagent 1 at one drop per well before recalibrating reagent 2 from
one to two drops. It requires 48 unique stock/well intents, exactly 72 total
commanded droplets, and unchanged reagent-1 identity, assignments, targets,
calibration linkage, and completed progress.

List the catalog, inspect a deterministic plan, run all cases in isolated
children, or run one replayable case with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list matrices

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix mixed_mode_calibration_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix calibration_requantization_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix mixed_mode_calibration_v1 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix mixed_mode_calibration_v1 `
  --case mixed_ba_baseline_unclear `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 20 --timeout-seconds 120 --visible
```

An all-case run writes
`verification_reports/matrices/mixed_mode_calibration_v1/<run>/` with the
hashed `matrix_plan.json`, `aggregate.json`, summary, ordered child logs, and
references to each authoritative report-v1 evidence tree. Children continue
after an earlier failure, but any timeout, launch error, missing or ambiguous
report, identity/hash mismatch, return-code disagreement, or failed case makes
the aggregate fail.

Three negative cases exercise the real “Manual Refuel Check Required” guard.
They accept the initial Start confirmation, select the default-safe Cancel
response, and pass only when the matching non-passed check and calibration
fingerprint persist while completion count, plan state, queue, gripper, and
execution intents prove that printing was not bypassed. Matrix aggregates are
separate evidence and do not satisfy registered capability-manifest coverage.
Pi, scheduling, repetition, fault injection, baseline, comparison, and
performance controls remain unavailable in matrix mode.

Run a selected requantization case offscreen with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix calibration_requantization_v1 `
  --case stream_to_droplet_40_to_10_8 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90 `
  --qt-platform offscreen
```

Inspect `metrics.persistence.values.dispense_count_evidence` in each retained
report. `oracle_scope` must be
`calibration_requantization_v1_catalog_oracle`, all reconciliation checks must
pass, and the joined command count must match the catalog-owned positive intent
count (24, 36, or 48). For the stream transition, also require
`execution.completed_terminal_reload_exact` and the `terminal_reloaded`
screenshot. Use the retained replay command; do not reconstruct a case from
remembered values.

For `zero_fill_missing_fill_rejected`, inspect
`metrics.persistence.values.calibration_rejection_evidence` and require every
check to pass, zero values for all dispatch counters, and screenshot
`calibration_apply_blocked`. For `two_reagent_second_1_to_2_isolated`, inspect
`metrics.persistence.values.two_reagent_isolation`; the support-stock progress
and linkage checks, primary-only retarget check, exactly-once execution check,
and 72-droplet total must all pass.

Milestone 9 qualification completed against source commit `792a7b0`. The
complete requantization and mixed-mode matrices, their exact aggregate
replays, the eight-scenario lifecycle suite and replay, the 96-well host
regression and replay, and visible `10 -> 9` and `10 -> 11` cases and replays
all passed. The final default Python suite result was `4123 passed, 78 skipped`.
Exact aggregate/report paths and hashes are retained in
`docs/sil_interactive_simulation_milestone_9_slice_6_completion_record.md`.
Use its commands and the current runner-emitted replay rather than treating
these historical paths as a substitute for source-current qualification.

### Experiment-design SIL matrix

Milestone 10 adds the manually invoked `experiment_design_pairwise_v1`
matrix. Its nine literal, independently derived cases cover a single-reagent
control, multiple reagents and seeds, one- and two-stock feasibility, sparse
custom wells and exclusions, exact capacity, capacity rejection, and fixed
stock infeasibility without forming a Cartesian product.

List or inspect the ordered catalog, run every case in a fresh Qt process, or
run one visible representative with:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list matrices

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix experiment_design_pairwise_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix experiment_design_pairwise_v1 `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90 `
  --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix experiment_design_pairwise_v1 `
  --case custom_wells_with_exclusions `
  --output-root verification_reports\matrices `
  --seed 1 --speed-multiplier 20 --timeout-seconds 120 --visible
```

Positive cases manipulate normal experiment-editor controls, finalize the
design, reload the authoritative bundle, and compare the reconstructed stock,
reaction, and well assignment to the catalog oracle. The two-stock case also
proves the rejected one-stock attempt did not mutate authoritative execution
artifacts. Negative cases stop at the real Finalize warning and require the
experiment directory to remain byte-identical with no execution plan,
runtime activation, durable intent, or simulator dispatch.

For visible review, inspect `generated`, `well_picker_configured`,
`finalization_rejected`, and `prepared_reloaded` screenshots when emitted.
Run the exact replay printed by the aggregate or report. Matrix evidence is
outside registered capability-manifest aggregation and does not replace
source-current lifecycle or regression selection.

Milestone 10 qualification completed against source commit `a373433`. The
nine-case matrix and exact replay, five visible case/replay pairs, lifecycle
and host-regression suites/replays, and default Python suite all passed. The
suite result was `4146 passed, 88 skipped`. Exact retained paths, hashes, and
limitations are in
`docs/sil_interactive_simulation_milestone_10_slice_6_completion_record.md`.

### Milestone 12 safeguard matrices

Milestone 12 adds three Windows host-SIL matrices. They exercise real Qt
operator actions and pass only when the exact typed/UI outcome and the shared
no-mutation/no-dispatch oracle agree:

- `editor_safeguards_v1` (8 compact Finalize/Upload Design boundaries);
- `execution_preflight_safeguards_v1` (17 calibration, durable-identity, and
  lifecycle boundaries, including one reordered-row positive identity case);
- `authoritative_persistence_safeguards_v1` (9 isolated one-fault reload
  classifications).

Use the repository virtual environment on Windows. List or dry-run first, then
run a complete catalog or one visible case:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list matrices

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix editor_safeguards_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix execution_preflight_safeguards_v1 `
  --output-root verification_reports\milestone_12 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 180

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --matrix authoritative_persistence_safeguards_v1 `
  --case unreflected_pending_intent_blocked `
  --output-root verification_reports\milestone_12_visible `
  --seed 1 --speed-multiplier 20 --timeout-seconds 240 --visible
```

Run the exact replay command printed by each report or matrix aggregate; do
not reconstruct a negative fixture from memory. A complete matrix writes a
plan, aggregate, child logs, report-v1 trees, catalog/manifest hashes, and the
tracked matrix-registration row. Persistence faults are created before launch
only in test-owned copies beneath the current SIL scenario root. Never point a
fault case at a user experiment.

For a rejection report, inspect
`metrics.persistence.values.safeguard_boundary`: `failed_checks` must be empty,
all checks must be true, the observed typed/UI record must equal the literal
expected record, and dispatch counters must remain unchanged. Persistence
reports additionally retain `prelaunch_fault`, source/faulted inventories, and
the one-path fault manifest. Visible reports retain the rejection dialog or
locked-state screenshot; a missing-file screenshot naturally differs across
replay because it shows the new isolated absolute path.

The immutable Milestone 11A
`optimizer_360_calibration_reload_execution_v1` scenario remains the complex
positive control and is not a negative-case fixture. The preexisting
`print_array_stress_384x10_v1` pulse-width fixture/staging mismatch is also not
a Milestone 12 product failure. Use direct Milestone 12 matrices, the selected
optimizer-360 compatibility run, `lifecycle`, and `host_regression` as the
Milestone 12 gates; do not require or weaken evidence to make the entire
`host_stress` aggregate green.

If pytest cannot access its shared `%TEMP%\pytest-of-<user>` root in a sandbox,
give focused runs a unique repository-contained `--basetemp` beneath
`verification_reports`. The required final suite remains:

```powershell
.\env\Scripts\python.exe -m pytest -q
```

Allow at least 900000 ms when an external runner supplies a timeout.

### Bounded seeded editor exploration

Milestone 8 Slice 6 adds the manually invoked `editor_prepared_guard_v1`
campaign. It generates one legal and one intentionally invalid prepared-editor
sequence for each frozen seed `1, 7, 19, 42, 101`. All ten sequences reuse the
tracked prepared-editor fixture and one dynamic journey; no per-seed fixture or
journey body is written.

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py --list explorations

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration editor_prepared_guard_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration editor_prepared_guard_v1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 60

$env:QT_QPA_PLATFORM = "windows"
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration editor_prepared_guard_v1 `
  --sequence seed_101_illegal `
  --output-root verification_reports\exploration `
  --speed-multiplier 20 --timeout-seconds 120 --visible
```

A full campaign runs ten fresh child processes and writes a hashed
`exploration_plan.json`, `aggregate.json`, summary, child logs, and references
to each authoritative report-v1 evidence tree beneath
`verification_reports/exploration/editor_prepared_guard_v1/<run>/`. The full
campaign uses its frozen seed set and rejects an explicit `--seed`; a selected
sequence derives its seed from the sequence ID and rejects a mismatch.

Illegal sequences temporarily set printed volume above final reaction volume,
attempt Finalize through the real Qt control, dismiss the real `Invalid
volumes` warning through QTest, and pass only when plan revision, files, audit
history, directory identity, runtime activation, and modal state remain
unchanged. They then restore valid values, regenerate, refinalize, and reload a
prepared, `ready_to_start`, runtime-inactive design. Legal runs use 18 actions;
the longest illegal run uses 23 of the 25-action limit. Exploration aggregates
remain separate from registered capability coverage and do not schedule tests.
Pi, hardware, protocol, firmware, unbounded random walks, fault injection,
repetition, baselines, and comparisons remain unavailable in exploration mode.

### Bounded design/calibration lifecycle exploration

Milestone 13 adds the separately versioned
`design_calibration_lifecycle_v1` campaign without changing the Milestone 8
campaign or its schema-v1 replay contract. Its six release-blocking frozen
sequences use seeds `13, 29, 47, 83, 131, 197`; explicitly selected diagnostic
seeds are retained but never alter the frozen gate unless deliberately reviewed
and promoted.

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 --dry-run

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --sequence seed_47_illegal_editor_recovery_terminal `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --exploration design_calibration_lifecycle_v1 `
  --seed-tier diagnostic --diagnostic-seed 1 `
  --output-root verification_reports\exploration `
  --speed-multiplier 1000 --timeout-seconds 270 --qt-platform offscreen
```

Always run the emitted `run.replay_command` verbatim. Frozen replay consumes
the retained normalized sequence or campaign plan and verifies its SHA-256; it
does not regenerate authoritative failure evidence from a seed. The aggregate
must report complete semantic coverage for all 12 states, 34 declared
transitions, 26 admitted operations, and eight rejection classes. Seed count
and action count are not coverage.

Each sequence fails closed above 18 semantic operations, 80 action rows, three
sessions/two rotations, four screenshots, 256 retained files/48 MiB, a
270-second scenario deadline, or a 300-second child watchdog. The six-sequence
campaign caps those values at 108/480, 18/12, 24, 1,600 files/320 MiB, and
1,800 seconds. Normal fixtures stay compact at four reactions, two stocks,
eight intents, and 44 droplets per sequence. The immutable
`optimizer_360_calibration_reload_execution_v1` case remains a separate stress
oracle; do not substitute it into every generated sequence.

Illegal/recovery sequences drive the real Qt rejection, require the exact
typed operator evidence, immediately reuse the Milestone 12 no-mutation/no-
dispatch oracle, and recover through valid actions on the same authoritative
lineage. Original failing normalized sequences are immutable evidence. The v1
campaign deliberately has no reducer; any future reduction must be separately
labeled diagnostic evidence and may never replace the original. Exploration
remains supplemental to deterministic Milestones 9-12 evidence and is not a
registered capability-coverage aggregate.

The report's responsiveness phase timings include `ui.pressure_render`, the
count and duration distribution for the real pressure-plot update slot. The
text summary shows its count, p95, and maximum. This diagnostic covers the
synchronous pressure-series/label update, not deferred native paint or
compositor work, and it is not yet a performance gate. Pressure update signals
are coalesced through a 100 ms single-shot timer, so the chart redraws at no
more than approximately 10 Hz while always reading the latest model state.
`pressure_render_assessment` records incoming signals, actual renders,
coalesced updates, their ratio, the interval, excluded inactive pass
boundaries, and timer teardown state.

Individual well-state signals update only the named well label. Experiment
loads, reagent changes, clears, plate changes, unknown well IDs, and explicit
`all` notifications retain the batched full-plate refresh. These optimizations
change only UI work; machine status processing, execution persistence, and
completion ordering remain unchanged.

Active authoritative executions retain their last validated immutable bundle
and resume document in memory. Before every runtime persistence write, the app
checks the expected identities of the design, plan, progress, resume,
calibration/migration files, and immutable revision history. This removes
repeated per-well JSON reload and history-validation work without changing the
durability contract: each well still performs three atomic, fsynced resume
writes and one atomic, fsynced progress write in the original order.

The resume file is now a bounded recovery checkpoint rather than a completed
command history. It contains only unresolved pending intents; after durable
progress proves a completion, the third resume write removes that intent.
With the normal two-well lookahead its size is therefore bounded by in-flight
work instead of total completed wells. Existing schema-v1 files containing
completed intents remain readable. Passive inspection leaves them untouched,
and explicit activation validates them against progress before compacting them
in the activation checkpoint write. No additional history file, journal,
digest, or migration is created.

If an authoritative file changes outside the running app, printing fails
closed with an execution synchronization error instead of overwriting the
change. Reload the experiment, inspect or repair its authoritative bundle, and
explicitly reactivate it before continuing. Ordinary save failures leave the
last coherent in-memory document available for an unambiguous retry.

Real-UI reports expose this evidence beneath
`metrics.persistence.values.authoritative_io`: hot-path read counts, resume
disk loads, full-bundle refreshes, guard/reconciliation counts, and phase-bound
fsync/replace counts. The 96-well scenario requires zero hot-path reads while
retaining 288 resume and 96 progress durable operations. It also requires 384
identity guards: one immediately before each durable write. These fields are
diagnostic additions; comparison policy v1 and existing baseline metric paths
are unchanged.

The reviewed `ea509c7` remediation evidence completed the accelerated Windows
scenario in 6.185 seconds with zero hot-path reads, a 99.812 ms maximum
event-loop gap, and unchanged durability counts. A clean fail-closed Pi 5 set
of one warm-up plus five measured speed-1 runs passed every functional and
relative comparison rule with acceptable noise. Its median duration was
17.286 seconds, scheduling-lateness p95/p99 were 51.057/61.914 ms, and progress
write p95 was 14.303 ms. The candidate remains an informational warning because
one run's 287.122 ms maximum service gap exceeds the 250 ms warning budget.
These values characterize only the recorded hosts and software identities.
All four durable writes per completion remain visible costs; this remediation
does not batch or weaken them.

The bounded-checkpoint implementation was characterized at commit `48f1e0c`.
All three Windows persistence workloads retained at most one sequential
benchmark intent, ended with zero intents, and held the clean resume file at
499 bytes while preserving every expected durable operation. The accelerated
real-UI scenario retained at most the Controller's two-well lookahead, ended
with a clean 499-byte checkpoint, and completed 96/96 wells in 6.002 seconds.
On the Pi the clean checkpoint was 485 bytes; two independent one-warm-up plus
five-measured sets passed all functional, safety, boundedness, durability,
compatibility, and primary responsiveness checks with acceptable noise.

Both Pi sets reported a secondary progress-write warning. Nested evidence
attributed it to the unchanged progress-phase `fsync` (p95 rose from 9.012 ms
in the immediately preceding set to 15.212 ms in the first bounded-checkpoint
set), while atomic replace stayed near 0.070 ms and total scenario duration
improved. The bounded resume change does not alter the progress payload or its
durability call. The warning is retained as storage evidence; it was not
suppressed by batching, skipping, or weakening `fsync`.

Progress reports split the same write into full-rebuild or cached-update
construction, version-specific serialization, atomic-write, serialized
byte-volume, and non-durable timing evidence. The observer is tooling-only,
restores the real instance methods after every run, and leaves the existing
`persistence.write_progress`, `fsync`, and atomic-replace measurements intact.
This instrumentation supports same-host before/after analysis; it does not
create a new acceptance threshold or make copied cross-environment reports
comparable.

For a durable authoritative completion, the Controller now passes the pending
intent ID to progress persistence. The model validates that intent against the
coherent cached payload, frozen target, and live post-command count, then
copy-on-write replaces only the affected well/reagent before performing the
same complete-file serialization, flush, `fsync`, and atomic replace. Missing,
stale, regressing, overflowing, or mismatched state fails closed; it never
falls back to enumerating every well. Argument-free, initialization, reset,
export, and non-authoritative writes retain full reconstruction.

The reviewed Pi before/after sets reduced median cached-construction p50 from
0.7319 ms to 0.0405 ms. Median per-run non-durable progress p95 improved from
4.9003 ms to 4.7272 ms, while all primary and relative comparison rules
passed. The candidate retains the existing informational maximum-service-gap
warning. Because copy-on-write preserves optional validated reagent metadata
that full reconstruction previously omitted, this fixture's median serialized
snapshot increased from 34,368.5 to 54,624.5 bytes. That result motivated the
compact authoritative progress format described below.

New authoritative executions write `progress.json` schema v2. The immutable
execution plan remains the authority for well/reaction identities, stock
metadata, targets, plate metadata, and applicability; progress stores only the
canonical well order and one added-droplet array per stock. An array element is
an integer where the stock applies to that well and `null` where it does not.
The file is deterministic compact UTF-8 JSON. It remains a complete atomic
snapshot: every completion still flushes, `fsync`s, and atomically replaces the
entire file before its intent can retire.

Schema-v1 progress remains readable. Positive v1 files and any v1 execution
with a resume checkpoint stay v1, avoiding a silent format change during an
active or recorded run. A validated zero-progress v1 execution can adopt v2
only when no resume checkpoint exists. Legacy reconstruction, analysis-only
executions, editable copies, administrative reset/export paths, and
non-authoritative progress retain their existing v1 behavior.

Compact files are less convenient to inspect by hand. Use the application’s
status views, or convert a validated experiment before downgrading to an older
application:

```powershell
.\env\Scripts\python.exe tools\convert_execution_progress.py `
  --experiment-dir <path-to-experiment> `
  --to-v1
```

The converter validates the complete authoritative bundle, atomically writes
the derived v1 snapshot, validates it again, and requires the progress
fingerprint to remain unchanged. Back up or close the experiment first; this
is an offline maintenance command and must not race an active print.

Reports expose `progress_format` with the schema version, encoded size,
schema-v1-equivalent size, ratio, and reduction fraction. They also retain
cumulative serialized bytes. Report envelopes and comparison policy v1 paths
are unchanged.

The reviewed full Pi 384×10 characterization completed all 3,840 stock/well
updates with a final 11,082-byte v2 snapshot versus a 590,982-byte equivalent
v1 snapshot (98.12% smaller). Total progress serialization was 42.55 MB rather
than the prior 4.088 GB projection. It retained zero hot-path reads and exact
15,369 guards, 11,520 resume writes, and 3,840 progress writes.

That run still failed the separate stress responsiveness gate: isolated
event-loop and active pressure-render intervals reached 3.65 and 3.82 seconds,
although scheduling-lateness p99 was 186.7 ms. Captured stacks implicate
pass-start execution-plan/history validation and full experiment-guidance UI
rebuilds as remaining contributors. On Windows, both allowed full-stress
attempts instead failed closed on the existing `execution_resume.json` atomic
rename contention. Compact progress therefore solves the serialization-volume
problem but does not claim to eliminate every large-workload UI stall or
Windows rename failure.

Pass startup now reuses the guarded authoritative runtime session for
target-preserving lock and printer-head-binding transitions. Each stock pass
checks cached file identities and the immutable-revision inventory, then
either performs a guarded no-op or validates one successor in memory before
retaining the existing atomic writes. It never silently reloads and overwrites
an externally changed bundle; a mismatch invalidates the session and requires
explicit reload/repair. Explicit activation, target-changing calibration,
recovery, and terminal completion still perform full validation.

On the reviewed Pi 384x10 before/after pair, the ten pass starts fell from a
2.286-second median (2.592-second maximum) to 0.101 seconds (0.120-second
maximum). Pass-window immutable-revision reads fell from 492 to zero and full
bundle refreshes from 21 to zero, while all 11,520 resume and 3,840 progress
durable writes remained. Guidance rebuilds were at most 104 ms. The optimized
run still recorded a separate 3.44-second terminal-completion event-loop gap:
the required terminal recovery/full validation remains synchronous and is a
separate remediation target.

Successful terminal completion now advances the same guarded in-memory
authoritative session. It checks the active checkpoint and file identities,
constructs and incrementally validates one completed successor, retargets the
cached progress and resume documents, and preserves the crash-recoverable
write order: immutable revision, current plan, progress, then resume. It does
not rewrite CSV exports because completion cannot change wells, stocks, or
targets. Only after those writes does it perform one synchronous full
authoritative validation and expose the completed state. Hard abort,
already-terminal retry, missing-session recovery, and partial-commit repair
retain the conservative disk path.

The 384x10 Pi evidence reduced the cached terminal transaction from the prior
multi-second recovery sequence to 549 ms, including a 374 ms full validation,
with four real `fsync`/replace pairs and one read of each revision. It also
identified and removed two measurement-path scaling costs: structural
equality of the full execution plan and copying the observer's complete I/O
history at the transaction boundary. The observer now uses constant-time
cumulative counters for live deltas while retaining raw samples for the final
report. The last Pi report predates that tooling-only observer fix, so its
1.039-second measured event-loop gap and 1.698-second pressure interval remain
conservative diagnostic evidence rather than a closing responsiveness pass.
Windows `execution_resume.json` rename contention remains a separate issue.

If Windows reports `WinError 5` while rapidly replacing an execution file,
retain the failed diagnostics and retry once with a fresh ignored
repository-local output root, for example:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_96_v1 `
  --output-root tmp\virtual_workflows
```

Do not disable atomic replacement or `fsync` to work around host filesystem
contention. Windows offscreen SIL runs use the normal application font,
`Segoe UI` at 9 points, from `%WINDIR%\Fonts`. Font discovery and sample-glyph
rendering are fail-closed: a missing `segoeui.ttf`, an empty or invalid
caller-provided `QT_QPA_FONTDIR`, or an unresolved Qt font stops the run instead
of accepting unreadable screenshots. Visible runs retain Qt's native font, and
non-Windows headless runs retain the font supplied by their native fontconfig
environment.

Exit code `0` means the functional workflow passed, `2` means a workflow,
safety, persistence, timeout, teardown, or required-artifact failure, and `3`
means setup/environment/reporting failed. Responsiveness data is informational
in Slice 5: it is unsuitable for cross-host, cross-Python, or cross-Qt
comparison, and raw latency cannot fail until Slice 6 defines same-host
comparison and acceptance rules.

The scenario validates the application-facing workflow only. It does not prove
firmware protocol behavior, collision safety, physical motion, pressure
response, camera analysis, balance behavior, or droplet quality.
