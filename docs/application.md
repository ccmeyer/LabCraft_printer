# Application startup, editor and diagnostics

Use [Windows setup](windows_worktrees.md) and the [simulator](simulation.md#interactive-hardware-isolated-simulator) for local checks.
Run command examples from the repository root.

## Application startup

After the single-instance lock is acquired, LabCraft paints a loading splash
before importing the machine-data bootstrap modules. The splash displays
`Checking machine data...` while a hardware-free worker inspects the external
store and opens an already-ready store under its configuration lock. Qt keeps
servicing events during these checks. All existing identity, configuration,
receipt, deployment, recovery, and authorization checks still precede Settings
consumption and hardware-capable application construction.

The machine-data verification window opens only when setup, migration/resume,
or recovery needs attention. The splash hides while that window or a startup
error is shown. On successful authorization, it displays `Loading interface...`
until the main window is ready. Clicking the splash does not dismiss it;
closing it requests cancellation and waits for the worker's safe checkpoint
and thread shutdown before releasing locks. Widget construction stays on the
GUI thread, so the splash may remain static while the interface is built.

The live status is white text beneath the LabCraft wordmark, with no filled
background. The editable `FreeRTOS-interface/Presets/LabCraft_logo.svg` and its
PNG export omit the former static `Initializing...` text; Qt draws the current
status in that position, scaling longer cancellation messages to fit.

Focused hardware-free startup validation:

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q',
  'tests/test_startup_presentation.py',
  'tests/test_app_machine_data_bootstrap.py',
  'tests/test_machine_data_bootstrap_dialog.py',
  'tests/test_view_window_icon_contract.py',
  'tests/test_safe_application_construction.py')
```

## Experiment editor and stock allocation

The editor and import wizard calculate stock allocations on a dedicated Qt
worker. Automatic calculations allow continued editing; explicit calculations,
import, Save, preview, and finalize pause design edits until publication. Cancel preserves the previous
results. Save, preview, and finalize wait for successful publication. Calibration
transactions and non-UI model APIs remain synchronous.
Composed software-workflow checks wait for the optimizer and its UI publication
to settle; completion no longer depends on a transient progress window.

Automatic updates wait while you type in the same field, including pauses
within a comma-separated target list. Leaving that field, including Tab into
another input, starts a short debounce. New typing cancels obsolete work and
defers its replacement until that field is committed. Only one job runs, and
only results matching the current editor inputs can publish. **Recalculate
Stocks** commits the current inputs explicitly. Pending edits mark stock results
as out of date. Turning automatic updates off permits explicit recalculation only.

The experiment designer's **Fixed Stock Conc** field accepts one positive
concentration or two comma-separated concentrations, such as `5, 500`, in the
reagent's selected units. A pair fixes both stocks even when automatic two-stock
selection is disabled. The designer chooses the nearest accepted droplet
combination within the printed-volume limits and retains both stocks if one is
unused. Either stock can contribute zero droplets to a reaction. Blank retains
automatic concentration selection. Both fixed values must respect any maximum
stock concentration and must have distinct stock IDs (two decimal places).
Saved pair designs use the optional `forced_stock_concs` array; existing
single-stock designs retain `forced_stock_conc`. Open pair designs with a
version of the application that supports fixed pairs, since older versions do
not understand this constraint.

Calculation progress occupies a permanently reserved footer in the editor and
import wizard. Status, a short progress bar, and Cancel share one fixed-height
row; the full status is also available in a tooltip. Idle controls retain their
space, preventing layout movement as jobs start and stop. The editor uses more
available desktop height; its left settings and design tools scroll when needed,
while Save/Finalize and the other experiment actions stay visible below them.
Expanded Advanced Settings never compress the buttons. Updating text and Cancel
are available immediately; animation and blue footer text appear only after
500 ms, so quick updates stay quiet. The Design Information panel stays neutral
during normal processing: out-of-date results alone are not an error. Actual
validation or computation failures appear immediately in red. After one second
the footer adds elapsed time and phase-specific activity
counts, refreshed twice per second. Automatic stock calculations reaching three
seconds pause future automatic updates for that design and explain how to use
**Recalculate Stocks**. Re-enabling Auto-update honors that choice for the rest
of the design session. The current calculation continues, with Cancel available.

Run the opt-in no-hardware optimizer responsiveness qualification separately
from ordinary tests (one warm-up and five measured runs per workload):

```powershell
.\env\Scripts\python.exe tools\benchmark_optimizer_async.py `
  --output "$env:TEMP\labcraft-optimizer-async.json"
```

Opening an unrun design and **Create Editable Copy** also compute stock
allocations in the cancellable editor worker. Loading uses the saved model's
precise inputs without rebuilding them from rounded UI controls. Editable copies
validate allocations, generate reactions, serialize and verify staged files in
the worker. Publication checks the source bytes and destination again, renames
the staged folder and opens the copy in the editor. Canceling the copy or a
publication failure leaves the source in place and cleans up staging.

**Create Editable Copy** creates a fresh design for a new plate. Closing the
editor after publication leaves the saved draft on disk. The main window keeps
its current plate, printer heads, calibrations and progress. Browsing another
folder in the editor works the same way. Choose **Finalize Experiment** to
load a fresh plate with zero printed wells. To work with recorded progress,
open the original folder and use **Load Experiment** when available. A copy
cannot resume a partially printed plate. Keep the original folder, including
any recovery records, even if the original run was aborted.

If the app reports that a draft already contains execution data, reopen the
saved folder for inspection. Keep all files together. If rebuilding the plate
fails after the previous wells were cleared, reload the desired saved
experiment before printing. A successful load never starts dispensing.

## MCU receive diagnostics

MCU response monitoring uses validated frame reception in the serial-reader
thread, independently of Qt callback delivery. The response timeout remains
2.5 seconds. Queued commands wait until every received frame has completed its
handler, including any later ACK, status fault or reset report. Each reader has
a connection generation; callbacks from replaced readers are ignored. A failed
handler or stopped reader cannot authorize dispatch. Genuine silence retains
the existing blocked-transport/reconnect behavior. A connection
loss warning is not itself proof of an MCU reset.

The reader keeps short reads and looks for the next frame after a bad length,
a checksum failure or an incomplete frame followed by an idle read. It holds
at most one maximum-size frame (259 bytes). Noise cannot extend the timeout.
The existing debug bundle includes `transport.response_observation` in the
black-box snapshot. Compare these fields for the same reader generation.

| Observation | How to interpret it |
| --- | --- |
| `reader_last_return_age_ms`, `reader_in_read_ms` | An ongoing read and the last return from the serial driver. A long gap can include thread scheduling delays. |
| `raw_input_age_ms`, `decoder_rejection_age_ms`, `validated_frame_age_ms` | Recent bytes with old validated traffic point to incomplete or rejected frames. Recent empty reads with old raw input indicate silence at the reader. `last_frame_age_ms` also accounts for connection grace. |
| `reader_receive` | Cumulative reads, raw bytes, short and empty reads, buffered and discarded bytes, zero lengths, checksum errors, expired fragments, payload rejections, valid frames and completed handlers. Peak read time and time between reads are in nanoseconds. Raw serial contents are omitted. |
| `pending_callbacks`, `last_callback_lag_ms` | Frames awaiting completion and the receive-to-callback delay for the last delivered frame. |
| `qt_heartbeat_age_ms`, `watchdog_check_gap_ms` | Compare UI and watchdog delays with the reader timestamps. |

Passive UI stack capture starts at one second. The local stack dump in
`last_ui_stall` is limited to 64 KiB. Support ZIPs retain the stall's timing
and omit the stack. Compare timestamps before attributing a loss to a stall.

### Reading a reset or connection loss bundle

Open `manifest.json` in the exported ZIP (`reset_debug_bundle_v2`). Start
with the one `primary_trigger` entry. Its snapshot ID, app session and reader
generation must match the incident. A reader generation starts with a new
serial reader. Repeating HELLO on the same reader keeps that generation.
`same_generation_context` and `historical_context` are supporting evidence.
Older unscoped bundles lack that guarantee. If `capture.primary_missing` is
true, check `missing_files`. A pending write may finish before a second export.
Keep the original ZIP and never substitute an earlier file for the trigger.

In `host_black_box_v3`, read `incident.connection`, `incident.gaps` and
`transport.response_observation` together. Use monotonic times within one
app session and UTC for correlation. `mcu_log_history` contains only the
current reader interval. `retained_mcu_log_history` is stale. Startup and
repeated reset reports are historical evidence. A reset request records
intent. Only an observed increase in the MCU boot count confirms a later
boot between observations. It cannot place a reboot at the moment of a loss.
A falling or absent counter leaves the timing unresolved.

`incident.execution.receipt` reports valve timer starts, completions and
the last verified phase when available. A missing receipt leaves progress
unknown. Counts do not measure liquid delivery. The app version comes from
startup. Firmware identity is available only from a validated launch binding.
An unknown identity requires independent verification.

Fault handling queues local evidence without waiting for disk. Four writes
can wait behind one active job. Abrupt shutdown may lose pending writes.
Snapshots are capped at 2 MiB each and recording stops at 256 JSON files or
64 MiB in the existing black-box directory. The reset JSONL stops at 2 MiB.
Archive existing logs securely before freeing space. The app never rotates
them automatically. The ZIP includes up to eight snapshots and the last 32
eligible reset history rows from a 128 KiB tail for reset exports. Look for
truncation flags. Share the ZIP instead of raw local logs. It uses hashed
experiment references and omits free text, source paths and hostnames.
MCU text is reduced to technical keywords. No hardware is required for
`tests/test_incident_evidence.py`.

Focused no-hardware regression checks for this behavior:

```powershell
$mcuTestTemp = Join-Path $env:TEMP ("labcraft-mcu-tests-" + [guid]::NewGuid())
.\env\Scripts\python.exe -m pytest -q `
  tests\test_mcu_reader_liveness.py tests\test_host_black_box_log.py `
  tests\test_serial_reader.py tests\test_serial_reader_failures.py `
  tests\test_command_queue.py tests\test_app_freeze_watchdog.py `
  tests\test_optimization_jobs.py tests\test_experiment_duplicate_design.py `
  --basetemp $mcuTestTemp
```

See the [MCU/editor milestone](mcu_liveness_editor_milestone.md) for evidence,
qualification limits and rollback.

## Optimizer qualification

The optimizer responsiveness harness uses simulated editor dependencies, renders Qt offscreen by default,
and requires evidence outside the repository. It measures complete editor
updates and import calculations against synchronous computation, a 20 ms UI
heartbeat, cancellation, and phase timing.
An additional automatic dense-target case exercises the slow-update pause and
records whether it occurred, alongside the normal manual and import workloads.
Qualification requires every measured heartbeat gap to be at most 250 ms and
cancellation to complete within one second. It reports a failed gate without
changing optimizer work limits. Windows results do not qualify the Pi.

The bounded [optimizer merge-readiness checks](optimizer_merge_readiness.md)
document the import-volume contract, dense single-stock feasibility proof,
visible Qt walkthrough, final integration procedure, and the accepted Pi timing
limitation. They do not relabel failed responsiveness measurements as passing.

Import Apply stages the replacement design, allocation reuse and reaction
generation in the worker. Cancel, failed computation, stale inputs or a newly
active interlock retain the committed design and calibration history. No file
is saved by Apply. Inputs stay disabled through publication and table refresh.
Bulk reagent loading performs one final table layout; the import composition
table uses fixed initial widths without measuring every cell. Columns remain
manually resizable.

To rerun the import responsiveness regression, select
`--suite realistic --case groups_import --case dense_384_10 --runs 5` with a
unique external `--output`. Evidence includes `ui_work` timings for Apply setup,
publication and table refresh, alongside worker phases and heartbeat gaps.
This focused run does not certify the full realistic workload matrix. Existing
input-volume limitations and infeasible cases remain reported as blockers.

For Pi qualification, commit/push the feature branch and use the documented
`Status -> Sync -> Validate` development workflow below. Run the same harness
and focused optimizer/UI tests from the exact validated development checkout,
using its bound shared interpreter read-only, `PYTHONDONTWRITEBYTECODE=1`, and
external output/pytest temporary directories. Use the existing offscreen
no-hardware `Launch` lane for application smoke testing and collect final
read-only status. Do not run against the production checkout or install packages.

The default `--suite baseline` retains the original nine regression benchmarks.
Its 88-row and 384-row synthetic designs are sparse (at most one nonzero reagent
per row); they do not represent dense mixtures of eight or twelve reagents.
Use the realistic qualification suite for dense explicit mixtures and manual
designs with additive and choice groups:

```powershell
.\env\Scripts\python.exe tools\benchmark_optimizer_async.py `
  --suite all --fixture-root "C:\LabCraftQualification\optimizer-fixtures" `
  --output "$env:TEMP\optimizer-realistic-$([guid]::NewGuid().ToString('N')).json"
```

The fixture root must be outside all Git worktrees and contain the three
directories listed in `tests/fixtures/optimizer_real_designs.json`, with their
exact design and stock CSV bytes. Recipes are not committed to Git. Missing or
hash-mismatched fixtures fail the requested suite before calculation. A focused
rerun can use `--suite realistic --case real_68` (repeat `--case` as needed).
Both stock modes and all applicable routes are selected automatically. The
full realistic matrix contains 49 route/mode cases, including an automatic
ten-reagent case, and may take substantially longer than the baseline suite.

The real cases have 25, 68, and 60 rows with nine reagent/mix columns. Synthetic
explicit cases cover 96/384 rows with 5/8/10 reagents all present together and
3–8 positive targets per reagent. Manual cases cover 243 reactions with five
varying additives, 256 with four varying plus four fixed additives, 144 with
two independent choice groups and six additives, and 64 requiring three
simultaneous two-stock plans. The grouped design also has an explicit-import
case. Ordinary tests separately cover 288 replicated group reactions, zero and
absent options, and an additional control.

For a bounded memory-stability check in one continuously running Qt application:

```powershell
.\env\Scripts\python.exe -B tools\benchmark_optimizer_memory.py `
  --fixture-root "C:\LabCraftQualification\optimizer-fixtures" `
  --output "$env:TEMP\optimizer-memory-$([guid]::NewGuid().ToString('N')).json"
```

This opt-in test keeps one worker thread throughout two warm-up rounds and six
measured rounds. Each round uses the real 68-row recipe in both stock modes and
the dense 384-row, ten-reagent two-stock design. Each editor applies the import,
recalculates, cancels a second calculation after the allocation-search phase
begins, then closes during another active calculation. It reopens for the next
scenario. Successful outputs/counts/search evidence must repeat exactly;
cancellation must preserve the committed allocation and calibration history.
Real CSVs retain their hash verification. The synthetic editor uses the catalog
10 nL setting after importing through the existing wizard mode defaults.

The supervisor samples resident memory and available system memory every 100 ms
from outside the Qt process, also recording the OS peak working set/high-water
mark. The worker reports its PID, which the supervisor verifies belongs to its
owned process tree; Windows virtual-environment launcher memory is not mistaken
for application memory. Windows private committed memory and Linux process swap are recorded where
available. Settled endpoints have no editor open and an idle persistent worker;
they include Python allocated-block counts and normal GC statistics. The test
does not force collection, trim allocators, disable GC, enable allocation tracing,
or retain every result graph. Fixed input payloads, compact expected-output hashes
and incremental diagnostic records remain resident. Validation hashing also
contributes to the observed process peak. Sampling gaps are recorded explicitly.

The campaign stops cooperatively after 30 minutes or if available RAM falls below
the greater of 256 MiB and 10% of physical RAM. Only the owned child process/group
may be terminated after cancellation grace; no Qt thread is forcibly terminated.
Results, 100 ms samples, child log and process cleanup evidence use the unique
external output prefix. Missing fixtures, failed jobs, cancellation/publication
changes and shutdown failures are reported as failures.

Memory growth is a screening result, not proof of a leak. Compare the medians of
the first and last three measured endpoints. RSS growth beyond max(32 MiB, 5% of
the early median), with median pairwise slope above 2 MiB/round, requires review.
Python-block growth uses max(10,000 blocks, 5%) and 1,000 blocks/round. Large jumps
without sustained slope, or fewer than six measured rounds, are inconclusive.
Small growth within these allowances is reported as `stable_within_bound`, not
an unlimited-session guarantee. Warm-up growth and allocator plateaus are retained
in the evidence. This lane does not change the separate UI responsiveness gates.
Use the existing Pi Status -> Sync -> Validate workflow, exact pushed revision,
external fixture/evidence directories and read-only interpreter; finish with the
offscreen smoke lane, final Status and protected-state comparisons.

Realistic evidence uses version 2, saves completed trials incrementally, and
reports actual selected two-stock keys, work counts, input/recipe hashes,
coverage, timings, and blockers. Import-editor measurements include Apply and
forced recalculation; the preceding feasibility report is measured separately.
The existing wizard uses mode-default ejection volumes (9 nL for droplets),
ignoring a stock CSV's requested 10 nL volume. The suite records this as an
input-coverage blocker and exercises the 10 nL setting through editor controls
after Apply. It does not override production parsing or suppress failed gates.
The wizard now warns explicitly when a nonempty ejection-volume column is
supplied; its displayed effective volume is the one transferred to the editor.

The supervisor's external 15-minute interaction watchdog requests cooperative
cancellation, then uses bounded cleanup only for its owned child process/group
if it cannot unwind. `.process.json`, `.worker.log`, and `.watchdog.json`
sidecars stay beside the unique external output. No running Qt thread is
forcibly terminated inside the application. A nonzero exit with completed
evidence means qualification found blockers, not that they have been fixed.

For external fixture integrity tests, set `LABCRAFT_OPTIMIZER_FIXTURE_ROOT` to
the same external directory and run `tests/test_optimizer_realistic_qualification.py`.
Without that environment variable only its three real-file checks are skipped;
synthetic correctness, UI routes, failure handling, and supervisor tests still run.
The six legacy recipe tests in `test_experiment_forced_stock_preview.py` also use
this explicit external-data lane. Their original assertions are unchanged;
requested qualifications fail on missing or mismatched bytes. In addition to
the six catalog CSVs, provide the two files listed under `additional_files` in
the manifest. No test falls back to ignored experiment folders in the checkout.

An isolated compiled-kernel investigation is available through
`tools/experiment_optimizer_native.py`. See
[the native optimizer experiment](optimizer_native_experiment.md) for
profiling, external builds, full-result/cancellation comparisons, and the exact
Windows/Pi procedure. It does not enable native code in the application or
change the shared Pi environment.
