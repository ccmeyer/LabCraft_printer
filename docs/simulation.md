# Interactive app simulation

Use the [SIL operator runbook](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) to choose a workflow.
Start with the [interactive launcher](#interactive-hardware-isolated-simulator).
Milestone results below describe the recorded revisions. They do not set current test requirements.
Run command examples from the repository root.

## Safe Application Construction

`ApplicationComposition` exposes one programmatic composition seam for the real `Model`,
`Controller`, and `MainWindow`. Production startup continues through
`FreeRTOS-interface/App.py`; simulation uses the separate interactive and
verification launchers described below.

`ApplicationComposition.production_dependencies()` selects the existing
Machine, serial, camera, log-reader, and legacy balance implementations.
`simulation_dependencies(run_root, machine_factory=...)` instead requires a
caller-supplied safe machine factory and creates `config/`, `experiments/`, and
`calibration-memory/` beneath the supplied run root. It never falls back to
production hardware if construction fails.

Simulation windows show a persistent
`SIMULATION — NO HARDWARE CONNECTED` banner. The production connection,
firmware/DFU, MCU reset, physical camera, machine qualification/calibration,
balance, and application update controls remain visible but disabled. The
dedicated simulator control accepts only `SIMULATED`. The Controller rejects
direct physical calls before port enumeration, worker construction, or
peripheral access.

Prerequisites for offscreen construction tests:

- the repository `env` virtual environment with real PySide6;
- `QT_QPA_PLATFORM=offscreen`;
- a fresh temporary run root;
- an explicit construction-safe machine factory.

Slice 4 provides the repository-owned, protocol-free implementation. It must
still be selected explicitly:

```python
from ApplicationComposition import (
    build_application_components,
    simulation_dependencies,
)
from hardware.profile import CURRENT_PROFILE
from simulation import (
    SIMULATED_PORT,
    SimulationConfig,
    SimulationTimingPolicy,
    make_simulated_machine_factory,
)

config = SimulationConfig(
    timing=SimulationTimingPolicy(speed_multiplier=100.0),
)
dependencies = simulation_dependencies(
    temporary_run_root,
    machine_factory=make_simulated_machine_factory(config),
)
components = build_application_components(CURRENT_PROFILE, dependencies)
components.machine.connect_board(SIMULATED_PORT)
```

Create a `QApplication` before building the components and drive its event loop
until the asynchronous connection and command callbacks complete. The
simulator uses owned single-shot Qt timers: requested waits and calculated
dispense durations advance simulated time, while `speed_multiplier` reduces
their wall-clock delay. Even accelerated commands retain at least one Qt event
loop turn.

The initial simulator supports connection through the literal `SIMULATED`
sentinel, motor and homing state, absolute motion, print/refuel targets and
regulation, axis acceleration/speed, print profile, waits, dispensing,
gripper state, pause/resume, pause-after, clear, disconnect, and deterministic
fault plans. Relative motion, raw protocol frames, serial transports, physical
cameras, calibration imaging, balance, GPIO/DFU, firmware updates, and physical
motion/pressure dynamics are intentionally unsupported and fail visibly.

This is an application-contract simulator. Passing its tests does not verify
firmware behavior, collision safety, physical motion, pressure response,
camera analysis, or droplet quality. Synthetic calibration and physical
response modeling remain outside the Milestone 1 launcher.

Run the focused construction and safety tests:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
.\env\Scripts\python.exe -m pytest -q `
  tests\test_simulated_machine.py `
  tests\test_safe_application_construction.py `
  tests\test_view_window_icon_contract.py `
  tests\test_local_config.py `
  tests\test_mainwindow_closeevent.py
```

Do not use this programmatic seam as a production launcher and do not pass a
factory that can construct real hardware into `simulation_dependencies`.
Application-owned configuration and experiment writes are isolated, but the
API cannot prove that an arbitrary third-party machine factory is safe.

## Interactive hardware-isolated simulator

Milestone 1 adds a dedicated launcher for manually exercising the real
application UI against `SimulatedMachine`:

```powershell
.\env\Scripts\python.exe tools\run_simulated_app.py
```

The window shows both persistent simulation identity surfaces. Connect only
through the non-closable `SIMULATOR CONTROL` dock. The production connection
widget remains disabled and does not enumerate ports.

The normal UI may then be used to enable/home, regulate pressure, move,
operate the gripper, create or edit experiments, and disconnect. These are
application-contract simulations only; they do not validate collision safety,
pressure response, camera output, firmware, or physical motion.

Fresh sessions use a unique root under:

```text
%LOCALAPPDATA%\LabCraft\SIL\interactive-sessions\
```

A clean fresh session is removed on close. Retain it for inspection:

```powershell
.\env\Scripts\python.exe tools\run_simulated_app.py --keep-session
```

Reopen a retained root:

```powershell
.\env\Scripts\python.exe tools\run_simulated_app.py `
  --session-root "C:\path\printed-by-the-previous-run"
```

The session ID is preserved and a new application-session record is added.
Open a retained experiment manually through the normal Experiment Editor.
The launcher does not auto-load or mutate an experiment.

Choose deterministic timing when useful:

```powershell
.\env\Scripts\python.exe tools\run_simulated_app.py `
  --seed 1 `
  --speed-multiplier 2
```

The seed is instance-local and does not change Python's global random state.
The speed multiplier changes only simulator wall-clock acceleration.

Each retained root contains `session.json`, `logs\`, `artifacts\`, `config\`,
`experiments\`, and `calibration-memory\`. Session metadata and launcher logs
remain outside experiment directories. Application roots are passed directly
to the real Model, so normal writers retain production file names and formats.

Milestone 2 adds simulation-owned, read-only state evidence. Use **Show State
Inspector** in `SIMULATOR CONTROL` to open the hidden-by-default
`SIL STATE INSPECTOR - READ ONLY` dock. **Export State Snapshot** records an
explicit cross-layer snapshot without changing application state. Each launch
uses its own contained artifact directory:

```text
artifacts\state\<application_session_id>\
  events.jsonl
  latest_snapshot.json
  terminal_snapshot.json
```

The JSONL remains complete while the live inspector retains a bounded 512-event
tail. Reopening a retained root creates a new application-session directory and
does not modify the prior trace. The schema contract is documented in
`docs/sil_state_trace_schema_v1.md`. If recorder or snapshot persistence fails,
the observer stops, the root is retained and marked failed, and the ambiguous
write is not retried.

## Synthetic calibration and milestone records

The following implementation notes and suite decisions apply to their original
milestones. For current checks use [test selection](../AGENTS.md#choose-tests-by-consequence).

Milestone 3 adds a pure deterministic synthetic-calibration developer API in
`tools.sil`. Its provider remains independent of the interactive launcher and
calibration UI. A caller constructs `CalibrationGenerationRequestV1`, selects one of
the eight versioned profiles, and calls
`SyntheticCalibrationProvider.generate(request)`. The returned request and
result fingerprints, virtual timestamp, calibration values, provenance, and
limitations are byte-reproducible for the same request and seed.

Valid results expose existing-compatible summary-row and calibration-step
adapters. Negative profiles remain inspectable, but application validation and
both adapters reject them before injection. The provider never writes files or
uses Qt, Model, Controller, cameras, balances, serial ports, hardware factories,
or process-global random state. It provides no evidence of camera processing,
physical ejection, volume accuracy, pressure response, refuel behavior,
collision safety, firmware, or protocol behavior. The exact schema is
documented in `docs/sil_calibration_schema_v1.md`.

Milestone 4A is complete. It connects the valid `nominal_droplet` profile to the interactive
simulator without enabling the production camera/calibration launcher. After
connecting, homing, regulating print pressure, finalizing an experiment, and
loading its exact virtual droplet head, select **Nominal droplet** and use
**Generate / Open Synthetic Calibration Result** in `SIMULATOR CONTROL`. A
camera-free presentation of the real
calibration dialog shows an amber **Synthetic** row and an explicit no-physical-
evidence banner. Select the row, inspect the normal design-impact preview, and
use the existing Apply control.

The candidate remains in memory only. Apply continues through the real Model
calibration-revision path and normal Controller-driven simulated print
settings. Canonical request/result evidence is retained outside experiment
directories under:

```text
artifacts\synthetic-calibration\<application_session_id>\<result_fingerprint>\
  request.json
  result.json
```

The presentation mode never starts a camera/read stream, runs a physical
calibration process, enables a print profile, or writes a synthetic run into
`calibration.json`. It does not validate camera processing, physical ejection,
volume accuracy, pressure response, collision safety, firmware, or protocol
behavior.

Milestone 4B is complete. Its original simulation-only surface added
**Droplet → stream** and
**Nominal stream** results. The retained schema-v1 droplet-to-stream profile
requires a finalized
single-stock droplet context above 20 nL and below 40 nL; the standard visible
exercise uses 25 nL and deterministically reaches the 40 nL stream boundary.
The presentation shows the requested/applied mode pair and stream evidence
warning, while Apply continues through the real mode-switch confirmation,
execution-plan revision, printer-head mode, and Controller settings paths.

Applying stream calibration leaves the existing manual-refuel preflight in a
required state. After regulating both print and refuel pressure, use the
clearly labeled **Simulated manual-refuel check — no physical evidence** group
to record Passed, Deferred, or Failed. These controls call the existing
Controller/Model recording API with source
`sil_simulated_manual_refuel_check`, a virtual five-droplet trial, and canonical
seed/provider provenance in the existing notes field. Bypass is intentionally
not exposed. Required, deferred, failed, stale, or settings-mismatched evidence
continues to block stream printing; only a matching pass clears that preflight.
The operator manual-refuel dialog is unchanged, and no physical refuel evidence
is claimed.

The visible Windows fresh/reload gate completed on 2026-08-03. It applied a
25 nL droplet-to-stream result, exercised deferred/failed/passed refuel states,
applied a second nominal-stream result that invalidated the prior pass, recorded
a new matching pass, and reloaded the retained authoritative revision through
Experiment Editor without printing.

Milestone 4C is complete. Its consolidated focused automated gate and visible
Windows fresh/reload validation passed. In the canonical simulator, use the
normal application workflow instead of dock workflow buttons:

- the normal connection surface exposes the single read-only `SIMULATED`
  target and its Connect/Disconnect button delegates to `SimulationSession`;
- **Calibrate Printer head** opens the real three-panel calibration dialog in
  an explicitly synthetic, camera-free mode;
- the Droplet and Stream tabs retain their real **Calibrate All**, summary,
  preview, mode-switch confirmation, and Apply behavior;
- applied synthetic rows are reconstructed read-only from matching canonical
  artifacts and `execution_calibrations.json`, including after retained-root
  reload; synthetic evidence is never inserted into physical `calibration.json`;
- finalized experiments preview and Apply against the authoritative execution
  plan rather than requiring the creation-session `plans_per_option` cache;
- all physical acquisition, camera, movement, optics, debug, and individual
  calibration controls remain visible but disabled;
- the normal Manual Refuel Check window runs its existing commands against the
  simulated machine and records the operator's Passed, Failed, or Unclear
  judgment with the actual trial metadata;
- Refuel Only, Print Only, and relative refuel-pressure controls traverse the
  normal Controller and deterministic simulated command queue;
- choosing No in the post-Apply prompt records an explicit zero-trial deferred
  outcome through the same simulation evidence bridge.

The new additive `stream_to_droplet` profile lets the Droplet tab transition a
stream stock back below 40 nL. Existing schema, profile, and provider versions
are unchanged, so all earlier canonical request/result fingerprints remain
stable. `SIMULATOR CONTROL — NO HARDWARE` now contains diagnostics, the state
inspector launcher, and snapshot export only. It contains no connection,
calibration, or refuel workflow buttons.

The completed Milestone 4C low-volume transition correction lets the normal
Stream-tab **Calibrate All** action accept any valid
droplet source volume from 1 nL up to (but not including) 40 nL, including the
normal 9 nL default. An additive schema-v2 request records the authoritative
source volume and an exact 40 nL stream target. Schema v1 remains readable and
byte-stable, and v1/v2 evidence may coexist in retained history. The dialog
shows the directional readiness text before generation; preview, confirmation,
Apply, authoritative persistence, and manual-refuel preflight remain the
existing application paths.

Milestone 4D and its generated-history correction are complete. Focused
automated validation and the visible Windows/retained-root gates passed. New
synthetic application results are pulse-aware:
droplet mode maps 1300–1800 us linearly from 9–18 nL, while stream mode maps
2500–10000 us linearly from 60–250 nL. Pulse widths outside the target mode's
inclusive range cannot generate a result. **Calibrate All** instead opens the
normal settings-check surface, where a compatible configured print profile can
be selected and applied through Controller and the simulated command queue. An
already-valid pulse width is preserved.

The response is deterministic and explicitly non-empirical. Pressure is
retained in provenance but does not change volume. Schema-v3 details are in
`docs/sil_calibration_schema_v3.md`. V1/v2 artifacts remain readable and
fingerprint-stable, but historical pre-v3 synthetic rows are read-only for new
application because they lack pulse-response provenance. Production
calibration preflight remains unchanged.

Each distinct canonical synthetic result now remains in the real calibration
table as `Pending Apply`, `Generated — Not Applied`, or `Applied History`.
Generating another profile does not replace an earlier unapplied result, and
identical deterministic fingerprints occupy one row. Schema-v3 generated rows
rehydrate from their retained canonical request/result pair and may be applied
later only when their exact head, stock, requested mode, and normal idle/queue
guards still match. The execution-calibration sidecar and SIL snapshots
continue to count only authoritative applied records.

The closing retained root and exact artifacts, fingerprints, snapshots, and
limitations are recorded in
`docs/sil_interactive_simulation_milestone_4d_completion_record.md`.

Milestone 5 manual full-lifecycle characterization is complete. Three fresh,
retained Windows journeys used only normal application controls and existing
authoritative writers:

- one 24-well, one-stock droplet execution, including prepared reload,
  `Stop After Well`, process restart from `resume_ready`, nonrepeating resume,
  completion, and terminal reload;
- one 24-well, two-stock droplet execution with a real rack head exchange and
  exact 24 + 24 completion;
- one 24-well mixed droplet/stream execution with 9 nL/1300 us droplet and
  60 nL/2500 us stream calibrations, a real five-droplet manual-refuel trial,
  Passed judgment, and exact 24 + 24 completion.

Every qualifying terminal and retained-root snapshot reconciled with zero
mismatches. Completed reloads preserved plan IDs/revisions, calibration and
refuel records, progress, and clean checkpoints without relying on prior
process memory. The focused defects exposed during characterization were
corrected and separately tested: zero-target fill omission, exact-stock
selection in multi-stock synthetic calibration, and acceptance of the
application's own manual-refuel sidecar write by the active authoritative
runtime. The full suite was intentionally not rerun; Milestone 5 used the
approved focused gates documented in
`docs/sil_interactive_simulation_milestone_5_completion_record.md`.

Milestone 5 qualifies the application-contract simulator for shared automation
harness planning. It does not validate physical fluid behavior, cameras,
balances, collision safety, firmware, protocol, or hardware performance.

Milestone 6 is complete. The deterministic `virtual_print_array_24_v1` smoke
now runs as a short composition over a shared `SimulationSession` harness and
surface-specific QTest drivers. Connection, motor enable/home, experiment
creation/finalization, print settings, rack volume/confirm/load, pressure
regulation, normal synthetic calibration generation/selection/Apply, and
array start all use visible, enabled normal Qt controls. Every action records
its actual `ui`, `controller`, `model`, `simulator`, or `harness` interaction
surface; successful normal-UI coverage fails if a required operator action is
missing or labeled with another surface.

Run the migrated smoke offscreen or visibly:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_24_v1 `
  --output-root verification_reports\milestone6 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_24_v1 `
  --output-root verification_reports\milestone6-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 300
```

The report directory retains `report.json`, summary, JSONL events, screenshots,
separate action/assertion ledgers, and a SHA-256 evidence manifest. The report
also records an exact replay command and links the retained isolated session
root under `%TEMP%\LabCraft\SIL\composed-sessions`. Session roots intentionally
remain outside the repository and production data roots. Unexpected dialogs,
deadlines, unhealthy recorder evidence, incomplete assertions, and ambiguous
cleanup fail closed with retained failure evidence.

Replay compares fixture hash, seed, action order/surfaces, assertion decisions,
calibration values, completion order, and terminal state. UUIDs, timestamps,
durations, generated plan/head/run identities, and their identity-bearing
hashes are expected to differ. Other workflow families retain their legacy
runners until Milestone 7 parity gates; this milestone adds no Pi, protocol,
firmware, hardware, performance, or production fault-injection behavior.

Milestone 7 Slice 1 also migrates
`experiment_editor_create_finalize_v1` to the shared harness. It creates and
finalizes the tracked A1/A2 design through the normal editor controls, validates
the revision-1 prepared bundle, and reopens it through **Experiment Editor →
Load Design…** and Qt's folder dialog. Reload intentionally leaves the plan
`PREPARED`, eligibility `ready_to_start`, the authoritative runtime inactive,
and the resume sidecar absent; it does not use the legacy verification-only
direct Model activation.

Run the composed editor lifecycle offscreen or visibly:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_create_finalize_v1 `
  --output-root verification_reports\milestone7-slice1 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 60

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_create_finalize_v1 `
  --output-root verification_reports\milestone7-slice1-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 120
```

The create/finalize and prepared-load actions must report `ui`; assertions,
screenshots, reporting, and teardown report `harness`. The legacy direct runner
remains temporarily callable as a parity oracle, while prepared
rename/refinalize and post-start lock/copy remain on the legacy editor runner.

Milestone 7 Slice 2 migrates `print_array_multi_stock_24x2_v1` to the same
composed harness. The normal Experiment Editor creates both A1-A24 reagent
rows; normal rack controls set volume, Confirm, Load, and Unload each head;
the normal calibration dialog applies 9 nL at 1300 us and 18 nL at 1800 us;
and the normal array control starts both passes. Only deterministic fixture
head-ID binding is a recorded `model` action, so it is excluded from UI
coverage. The schema-v4 recipe uses 3.0x and 1.5x stocks to retain exactly one
dispense per stock and a 27 nL final reaction volume.

Run the Slice 2 journey offscreen or visibly, then execute the exact
`run.replay_command` retained in `report.json`:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_multi_stock_24x2_v1 `
  --output-root verification_reports\milestone7-slice2 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 90

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_multi_stock_24x2_v1 `
  --output-root verification_reports\milestone7-slice2-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 300
```

The first pass must settle `ACTIVE`, idle, drained, and intent-clean before
the first head is returned. The second must settle `COMPLETED` with 48 exact
stock/well intent lifecycles before the final head is returned. Both retained
heads, all three expected dialogs, action/assertion ledgers, observer evidence,
screenshots, hashes, seed, and replay command remain inspectable.
The full Python suite is deferred until the final Milestone 7 validation; each
slice uses its documented targeted gates.

Milestone 7 Slice 2.5 consolidates the three composed runners before another
workflow is migrated. `JourneyDefinition`, `JourneyRuntime`, `SemanticStep`,
and `JourneyExecutor` now own generic identity, execution, failure, restoration,
artifact, report, and teardown behavior. Typed phase specifications own machine
startup, editor preparation, and ordered stock/head passes. Registry dispatch
calls one generic composed runner instead of branching on each scenario ID.

The compatibility runners are now two-line delegates. The smoke, editor, and
multi-stock journey bodies are 35, 50, and 56 lines respectively; changing
validated stock values or stock order produces a new normalized plan without a
new runner. Active parameter matrices and seeded sequence generation remain
future work, but this typed boundary is their intended input rather than
another monolithic workflow function.

Run the Slice 2.5 focused composition and lifecycle gates:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_virtual_workflow_composition.py `
  tests\test_virtual_workflow_journey_phases.py `
  tests\test_virtual_workflow_report.py `
  tests\test_virtual_workflow_manifest.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_virtual_workflow_smoke.py `
  tests\system\test_virtual_workflow_editor_composed.py `
  tests\system\test_virtual_workflow_multi_stock_composed.py
```

On Windows, if pytest's reused default temporary root reports an access error,
select a fresh `--basetemp` below `%TEMP%\LabCraft`; do not place it inside the
repository because `SimulationSession` correctly rejects roots overlapping
repository or production data.

Milestone 7 Slice 3 migrates
`experiment_editor_prestart_rename_refinalize_v1` onto that composition layer.
The journey creates the initial A1/A2 droplet design, then reopens the untouched
prepared design and drives rename, six-well selection, 120 nL volumes, stream
mode, 0.5x/1.0x targets, regeneration, and refinalization through normal Qt
controls. It finally reloads the renamed directory through **Experiment Editor
→ Load Design…** and Qt's folder dialog. It remains disconnected throughout
and does not execute print commands.

`PreparedEditorRevisionSpec` holds the varying names, wells, modes, targets,
and volumes. `ExperimentEditorDriver` reuses the existing bounded modal QTest
mechanics through the harness action runner, while one read-only assertion
family owns the authoritative plan/archive/progress/key/audit checks. The
scenario body is 76 lines and contains no QTest loop, report writer, or cleanup
path. Ordinary prepared-design values therefore do not require another
runner. Active matrices and seeded action-order exploration remain later work.

Run the Slice 3 focused gates:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  --basetemp "$env:TEMP\LabCraft\pytest-m7-slice3-unit" `
  tests\test_virtual_workflow_actions.py `
  tests\test_virtual_workflow_page_drivers.py `
  tests\test_virtual_workflow_journey_phases.py `
  tests\test_virtual_workflow_assertions.py `
  tests\test_virtual_workflow_composition.py `
  tests\test_virtual_workflow_report.py `
  tests\test_virtual_workflow_manifest.py `
  tests\test_virtual_workflow_contract_freeze.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  --basetemp "$env:TEMP\LabCraft\pytest-m7-slice3-lifecycle" `
  tests\system\test_virtual_workflow_editor_composed.py `
  tests\system\test_virtual_workflow_editor_refinalize_composed.py `
  tests\system\test_virtual_workflow_editor_lifecycle.py

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario experiment_editor_prestart_rename_refinalize_v1 `
  --output-root verification_reports\milestone7-slice3-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 60
```

The emitted replay command must reproduce the fixture hash, seed, 23 ordered
actions and surfaces, ten passing assertions, ten screenshot names, prepared
terminal state, and pass classification. Generated IDs, paths, timestamps,
durations, and identity-bearing hashes are intentionally nondeterministic. The
full Python suite remains deferred until the final Milestone 7 validation.

Milestone 7 Slice 3.5 consolidates the evidence and reporting added by the
editor migrations. `authoritative_evidence.py` captures one immutable,
JSON-safe view of design, plan/history, progress, resume, calibration, runtime
assignments, key files, audit rows, and directory hashes without activating or
repairing execution. The composed editor journeys, legacy authoritative reload
validator, and legacy post-start lock/copy validator use the same readers and
inventory contracts. `editor_reporting.py` supplies the common zero-print
editor payload and leaves each journey adapter at 12 lines.

Action-order assertions validate an explicit complete ledger window, including
interleaved harness milestones, while retaining the existing UI-only evidence
projection. Slice 3.5 adds no workflow, fixture, registry entry, capability
claim, UI action, page-driver operation, or production behavior. Run its
targeted gates with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_virtual_workflow_authoritative_evidence.py `
  tests\test_virtual_workflow_editor_reporting.py `
  tests\test_virtual_workflow_assertions.py `
  tests\test_virtual_workflow_composition.py `
  tests\test_virtual_workflow_report.py `
  tests\test_virtual_workflow_contract_freeze.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_virtual_workflow_editor_composed.py `
  tests\system\test_virtual_workflow_editor_refinalize_composed.py `
  tests\system\test_virtual_workflow_editor_lifecycle.py `
  tests\system\test_virtual_workflow_editor_post_start_lifecycle.py `
  tests\system\test_virtual_workflow_authoritative_reload_lifecycle.py
```

The complete Python suite remains deferred until the final Milestone 7 gate.

Milestone 7 Slice 4 migrates `print_array_soft_stop_resume_24_v1` to the
generic composed runner. The normal editor, machine, rack, calibration, and
array controls create the A1-A24 design, start printing, request `Stop After
Well` at completion 6, prove the paused empty checkpoint and 250 ms
quiescence window, and confirm `Resume Print Array` before completing all 24
wells. `ArrayDriver` owns the bounded QTest start/stop/resume mechanics;
`SoftStopResumeSpec` and the stop-boundary/resume phases are reusable by the
later authoritative-reload journey. The legacy runner remains directly
callable only as a parity oracle and for the still-unmigrated reload workflow.

Run the composed lifecycle offscreen or visibly, then execute the exact replay
command from `report.json`:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_soft_stop_resume_24_v1 `
  --output-root verification_reports\milestone7-slice4 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 60

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario print_array_soft_stop_resume_24_v1 `
  --output-root verification_reports\milestone7-slice4-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 60
```

The report retains eight screenshots (`editor_opened`, `generated`, `ready`,
`printing`, `stop_requested`, `stopped`, `resumed`, and `completed`), exact UI
action surfaces, paused and terminal oracle evidence, action/assertion
ledgers, hashes, seed, replay command, and clean teardown. A direct run with
`--speed-multiplier 1000` is useful for automation; use a smaller multiplier
when visually inspecting transitions. If several Qt lifecycle tests share one
process and a parity node is transiently incomplete, rerun that exact node in
a fresh process/root before diagnosing the workflow. The full Python suite is
still deferred until the final Milestone 7 validation.

The Slice 4 migration is complete. Its touched runtime growth was net 598
physical lines against the planned 450-line consolidation gate; the variance
was explicitly accepted because most of the added code is reusable
page-driver, phase, observer, and assertion infrastructure.

Milestone 7 Slice 5 migrates `authoritative_reload_resume_24_v1` to generic
composed dispatch. It creates and partially prints A1-A24 through normal UI
controls, proves the soft-stop boundary, cleanly closes the first application
composition, opens a fresh composition on the same retained SIL root, loads
and activates the authoritative execution through Experiment Editor, reuses
the persisted calibration, and resumes without replaying completed work. The
legacy path remains directly callable as the fixed parity oracle.

Run the composed lifecycle offscreen or visibly, then execute the exact replay
command emitted in `report.json`:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario authoritative_reload_resume_24_v1 `
  --output-root verification_reports\milestone7-slice5 `
  --seed 1 --speed-multiplier 1000 --timeout-seconds 60

.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario authoritative_reload_resume_24_v1 `
  --output-root verification_reports\milestone7-slice5-visible `
  --visible --seed 1 --speed-multiplier 2 --timeout-seconds 60
```

The report retains eight cross-session screenshots, both application-session
recorder roots, exact UI/harness action surfaces, paused/load/activation/
resume/terminal evidence, hashes, seed, and replay command. A visible run and
its exact replay passed on 2026-08-06 with identical stable projections. If a
nested editor or folder dialog is unexpected, mislabeled, or left open, the
journey fails closed and retains its traceback, ledgers, manifest, available
recorders, and failure screenshot. The complete Python suite remains deferred
until the final Milestone 7 validation.

The final retained Windows evidence is:

```text
C:\Users\conar\AppData\Local\LabCraft\SIL\interactive-sessions\20260805T124515193488Z-ebd5d6342b4d
```

Using normal application controls, it applied an exact 9 nL Droplet to 40 nL
Stream transition, completed a real five-droplet manual-refuel trial while the
post-Apply dialog remained open, recorded Passed, exported a reconciled
snapshot, and closed cleanly. Reopening the root through Experiment Editor
restored stream mode, 40 nL, plan revision 3, the synthetic history row, and
the matching Passed refuel record. Both application sessions completed with
healthy closed recorders and zero terminal reconciliation mismatches.

Retain and reopen the session to inspect the authoritative result:

```powershell
.\env\Scripts\python.exe tools\run_simulated_app.py --keep-session --seed 1
.\env\Scripts\python.exe tools\run_simulated_app.py `
  --session-root "C:\absolute\retained\session-root"
```

Load the experiment through the existing Experiment Editor after reopening;
the launcher never auto-loads an experiment.

Run its focused contract tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_synthetic_calibration.py
```

Run the Milestone 4A focused tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_calibration_application.py `
  tests\test_sil_calibration_ui.py `
  tests\test_sil_calibration_dialog_driver.py `
  tests\system\test_sil_synthetic_calibration_lifecycle.py
```

Run the Milestone 4B focused tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_calibration_application.py `
  tests\test_sil_manual_refuel.py `
  tests\test_sil_calibration_ui.py `
  tests\test_sil_calibration_dialog_driver.py `
  tests\test_simulator_control.py `
  tests\system\test_sil_stream_calibration_lifecycle.py
```

Run the Milestone 4C focused tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_normal_ui_convergence.py `
  tests\test_connection_widget_disconnect_state.py `
  tests\test_pressure_plotbox_buttons.py `
  tests\test_safe_application_construction.py `
  tests\test_simulation_session.py `
  tests\test_simulator_control.py `
  tests\test_sil_synthetic_calibration.py `
  tests\test_sil_calibration_application.py `
  tests\test_sil_calibration_ui.py `
  tests\test_droplet_imaging_summary_table.py `
  tests\test_manual_refuel_check_dialog.py `
  tests\test_sil_manual_refuel.py `
  tests\test_sil_calibration_dialog_driver.py `
  tests\test_simulated_machine.py `
  tests\test_sil_state_projection.py `
  tests\test_authoritative_execution_load.py `
  tests\system\test_sil_normal_ui_convergence_lifecycle.py
```

This milestone intentionally uses the focused affected suite rather than the
full pytest suite. If an implementation failure identifies another direct call
path, add only that path's test module to the focused command.

Run the Milestone 4D focused tests with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_ejection_response.py `
  tests\test_sil_synthetic_calibration.py `
  tests\test_sil_calibration_application.py `
  tests\test_sil_normal_ui_convergence.py `
  tests\test_sil_calibration_ui.py `
  tests\test_sil_calibration_dialog_driver.py `
  tests\test_droplet_imaging_summary_table.py `
  tests\test_print_profiles.py `
  tests\test_online_stream_ui_integration.py `
  tests\test_simulated_machine.py `
  tests\system\test_sil_stream_calibration_lifecycle.py `
  tests\system\test_sil_normal_ui_convergence_lifecycle.py
```

Do not use the full Python suite as a Milestone 4D completion gate unless a
focused failure identifies a wider production call path.

## Launcher troubleshooting

- `session is already locked`: close the other simulator using that root.
- `missing a valid session.json marker`: select an empty directory or a root
  previously created by this launcher.
- root-overlap rejection: do not select the repository, production data, the
  user profile, or a drive root.
- checkpoint access denial: the session is retained and fails closed. Inspect
  the printed root and `logs\launcher.log`; do not overwrite production files.
- disabled camera, updater, qualification, regulator-calibration, balance, or
  firmware controls are expected in Milestone 1.

Run the focused launcher/session tests:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_sil_state_recorder.py `
  tests\test_sil_state_projection.py `
  tests\test_sil_state_observer.py `
  tests\test_sil_state_inspector.py `
  tests\test_simulation_session.py `
  tests\test_simulation_session_owned.py `
  tests\test_simulator_control.py `
  tests\test_simulated_app_launcher.py `
  tests\test_safe_application_construction.py `
  tests\test_mainwindow_closeevent.py
```
