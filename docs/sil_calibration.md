# Calibration and recording workflows

Use the [SIL operator runbook](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) to choose a workflow.
These scenarios exercise data storage, lifecycle and dialog behavior.
Milestone results below describe the recorded revisions. They do not set current test requirements.
Run command examples from the repository root.

## Calibration storage-contract SIL

Milestone 1 adds two current-writer scenarios without changing production
calibration behavior or persisted schemas:

- `calibration_storage_contract_v1` runs the seven reviewed fixture families
  through the real `CalibrationManager` writers, then closes and reopens the
  MVC composition and selects/applies a persisted row through the real UI.
- `calibration_storage_legacy_baseline_8x25_v1` freezes eight synthetic heads
  with 25 process runs per head: 200 process recordings and 232 structured
  updates. Workload captures are disabled; a separate two-frame probe proves
  recorder drain behavior.

Run the focused host coverage with unique temporary roots outside the
repository when the default pytest root has stale Windows permissions:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_storage_contract_fixtures.py `
  tests\test_calibration_storage_fixture_sanitizer.py `
  tests\test_calibration_storage_scripted_process.py `
  tests\test_calibration_storage_baseline.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_calibration_storage_contract_lifecycle.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_calibration_storage_contract_performance.py
```

The developer-only sanitizer reads one explicitly selected legacy run/phase,
verifies that the source hash does not change, removes identities and paths,
and refuses to overwrite its reviewed output. Tests never invoke it and never
read `FreeRTOS-interface/Experiments`:

```powershell
.\env\Scripts\python.exe -m tools.sil.calibration_storage_sanitizer `
  --source <explicit-calibration.json> `
  --output <new-reviewed-fixture.json> `
  --fixture-id <fixture-id-v1> `
  --process-id <synthetic-process-id> `
  --run-index 0 `
  --phase <phase-key> `
  --step-index 0
```

Use repeated `--step-index` arguments to retain ordered multi-update shapes.
Review every generated fixture before adding it to the catalog.

The qualified Pi collection is explicit and uses the existing Bubblewrap
private-device lane:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <qualified-pi-host> `
  -Scenario calibration_storage_legacy_baseline_8x25_v1 `
  -HostLabel pi5-calibration-storage-legacy-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 3 `
  -SpeedMultiplier 1000 `
  -TimeoutSeconds 1800
```

After the wrapper retrieves and validates the report set, freeze the
storage-specific candidate baseline. The command refuses to overwrite an
existing baseline and requires one clean warm-up plus exactly three clean,
passing measured Pi reports:

```powershell
.\env\Scripts\python.exe -m tools.sil.calibration_storage_baseline `
  --report-set <retrieved-report_set.json> `
  --output tests\performance\baselines\calibration_storage_legacy_pi5_v1.json
```

The baseline preserves the source/Pi/storage/Python/Qt identity, fixture and
workload hashes, exact counts, rewrite/append and first/last-quartile latency,
reload/history latency, RSS, and artifact growth. Result-finalize and index
latency remain `not_available_until_m2` because those artifacts do not exist
in the current writer.

The Milestone 1 candidate is tracked at
`tests/performance/baselines/calibration_storage_legacy_pi5_v1.json`. It was
qualified on a Raspberry Pi 5 with NVMe/ext4, Python 3.11.2, and PySide/Qt
6.7.1 from clean source commit
`ddea246c2aa89f492abf9cc8d4755e92af92d9f0`. It is valid only for the exact
environment, fixture, and workload identities embedded in the baseline.

If Qt session creation reports `WinError 5`, choose a new `--basetemp` under
`$env:LOCALAPPDATA\Temp\LabCraft`; do not place a SIL session root inside the
repository. If the baseline tool rejects evidence, retain the report set and
raw reports: count, hash, clean-source, Pi identity, safety-proof, and
environment mismatches are intentionally fail-closed.

This coverage proves only structured current-writer storage, recording,
summary isolation, reload, UI application, and deterministic capture-policy
proxies. It does not prove camera acquisition, image analysis, physical
calibration quality, firmware, serial/GPIO, motion, dispense, balance, or
pressure response.

Milestone 2 adds a non-authoritative canonical shadow store alongside those
unchanged writers and readers. Every calibration process now attempts to write
`calibration_recordings/<process>/<run>/updates.jsonl`, `result.json`, and
schema-v2 `run_meta.json`, followed by one rebuildable
`calibration_index.jsonl` event. The operator recorder toggle still controls
diagnostic events, analysis, verdicts, and captures; it does not disable the
structured shadow attempt. Existing `calibration.json` history and all current
application/UI readers remain authoritative.

The shadow path reports failures and continues through the legacy completion
path. For emergency developer rollback, set
`LABCRAFT_CALIBRATION_STORE_SHADOW=0` before launching the application. This is
not an operator data-retention control and must not be treated as the Milestone
3 capture-policy UI.

Run the Milestone 2 contract and composed SIL coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_recording_store.py `
  tests\test_calibration_recording_store_failures.py `
  tests\test_calibration_storage_scripted_process.py `
  tests\test_calibration_storage_shadow_baseline.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_calibration_storage_shadow_contract_lifecycle.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_calibration_storage_shadow_performance.py
```

The explicit qualified-Pi comparison uses the frozen Milestone 1 workload:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <qualified-pi-host> `
  -SshIdentityFile <optional-private-key-path> `
  -Scenario calibration_storage_shadow_8x25_v1 `
  -HostLabel pi5-calibration-storage-shadow-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 3 `
  -SpeedMultiplier 1000 `
  -TimeoutSeconds 1800

.\env\Scripts\python.exe -m tools.sil.calibration_storage_shadow_baseline `
  --report-set <retrieved-report_set.json> `
  --legacy-baseline tests\performance\baselines\calibration_storage_legacy_pi5_v1.json `
  --output tests\performance\baselines\calibration_storage_shadow_pi5_v1.json
```

The shadow baseline requires a clean one-warmup/three-measured report set,
exact 200-process/232-update/200-result/200-index counts, matching Pi/storage
and fixture identities, and no material regression against the Milestone 1
candidate limits. It freezes separate candidate limits for canonical append,
result-finalize, and index latency. No camera, image-analysis, firmware,
protocol, motion, dispense, balance, or physical calibration claim is made.

The tracked Milestone 2 candidate is
`tests/performance/baselines/calibration_storage_shadow_pi5_v1.json`. It was
qualified from clean commit `0f93e037c26c8fa8d165e433a129f918b671643e`
on the same Raspberry Pi 5 NVMe/ext4, Python 3.11.2, and PySide/Qt 6.7.1
identity as the Milestone 1 baseline. All common timing/RSS comparisons pass.
The candidate upper limits are 17.514 ms for canonical update-append p95,
1.276 ms for result-finalize p95, and 4.416 ms for index-append p95. See
`docs/calibration_recording_store_milestone_2_completion.md` for the report
hashes, exact measurements, limitations, and rollback.

Milestone 3 makes the canonical store authoritative for every new calibration
process while retaining the legacy `calibration.json` dual-write and all
legacy readers. Each application session starts with `Key evidence` capture
retention. The calibration dialog now offers `Structured only`, `Key
evidence`, and `Full`; this choice is session-scoped and cannot change while a
process or capture-owned queue is active. `Structured only` still writes
canonical updates, terminal results, index events, diagnostic events, and
explicit capture-omission records—it only omits pixels. Dataset processes and
stream-gravimetric/refuel dataset acquisition require `Full` and reject lower
policies with operator guidance.

Canonical run creation and update fsync occur before the process starts and
before each legacy step is exposed. Completion is emitted only after capture
drain, minimum-evidence enforcement, result commit, index fsync, and final
metadata. New authority-marked legacy rows are applicable only when their
canonical reference, update hash chain, parity state, completed application
result, and committed index event validate. Historical legacy-only rows remain
available.

Run the Milestone 3 host coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_recording_store.py `
  tests\test_calibration_recording_store_failures.py `
  tests\test_calibration_storage_terminal_adapters.py `
  tests\test_calibration_capture_retention_policy.py `
  tests\test_calibration_storage_scripted_process.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_calibration_storage_authoritative_contract_lifecycle.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_calibration_storage_authoritative_performance.py
```

Run and freeze the qualified Pi candidate with:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Scenario calibration_storage_authoritative_8x25_v1 `
  -HostLabel pi5-calibration-storage-authoritative-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 3 `
  -SpeedMultiplier 1000 `
  -TimeoutSeconds 1800

.\env\Scripts\python.exe -m tools.sil.calibration_storage_authoritative_baseline `
  --report-set <retrieved-report_set.json> `
  --shadow-baseline tests\performance\baselines\calibration_storage_shadow_pi5_v1.json `
  --output tests\performance\baselines\calibration_storage_authoritative_pi5_v1.json
```

The tracked Milestone 3 candidate is
`tests/performance/baselines/calibration_storage_authoritative_pi5_v1.json`.
It was qualified from clean commit
`430123e0312d308a5ee8fb4be87b869d9aad6f27` on the same Raspberry Pi 5
NVMe/ext4, Python 3.11.2, and PySide/Qt 6.7.1 identity as Milestone 2. All
200-run/232-update/result/index counts are exact, integrity failures are zero,
and every Milestone 2 timing/RSS comparison passes. See
`docs/calibration_recording_store_milestone_3_completion.md` for raw report
hashes, measured distributions, candidate limits, artifact growth, and the
qualification boundary.

Set `LABCRAFT_CALIBRATION_STORE_AUTHORITATIVE=0` and restart the application
for operational rollback to the Milestone 2 legacy-authoritative checkbox and
recorder-toggle behavior. This leaves additive canonical artifacts intact.
Image analysis, physical camera behavior, firmware, protocols, motion,
pressure, and dispense remain outside this storage qualification.

Milestone 4A makes the canonical compact index the default source for
calibration prerequisites, characterization history, persisted selection,
preview/load, recheck context, and application. History reads only
`calibration_index.jsonl` plus the legacy compatibility document; result and
update bundles are opened only after a row is selected. New terminal results
carry `labcraft.calibration_recording.summary_projection` v1 rows, and applied
execution-calibration records use schema v2 with nullable result, process-run,
and update identities. Existing schema-v1 application records remain readable.

The canonical reader is mandatory as of Milestone 7. Set
`LABCRAFT_CALIBRATION_LEGACY_FALLBACK=0` to reject historical unmarked legacy
fallback. Authority-marked incomplete/corrupt data and canonical/legacy parity
conflicts are always blocked. Obsolete writer/reader rollback environment values
block new calibration startup with a diagnostic instead of silently selecting a
retired persistence path.

Index repair is never automatic. Preview an offline rebuild first, using the
exact experiment directory, then repeat with `--apply` only after reviewing the
reported bundle counts and errors:

```powershell
.\env\Scripts\python.exe -m tools.calibration_index_repair `
  --experiment-dir <experiment-directory>

.\env\Scripts\python.exe -m tools.calibration_index_repair `
  --experiment-dir <experiment-directory> `
  --apply
```

Apply refuses any invalid canonical bundle, atomically replaces the index, and
retains a content-hash-named backup of an existing index. It does not modify
run bundles or `calibration.json`.

Run the Milestone 4A host coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_recording_reader.py `
  tests\test_calibration_primary_reader.py `
  tests\test_calibration_index_repair.py `
  tests\test_execution_calibration_store.py `
  tests\test_calibration_storage_primary_reader_baseline.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_calibration_storage_primary_reader_contract_lifecycle.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_calibration_storage_primary_reader_performance.py
```

Run and freeze the qualified Pi candidate with:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Scenario calibration_storage_primary_reader_8x25_v1 `
  -HostLabel pi5-calibration-storage-primary-reader-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 3 `
  -SpeedMultiplier 1000 `
  -TimeoutSeconds 1800

.\env\Scripts\python.exe -m tools.sil.calibration_storage_primary_reader_baseline `
  --report-set <retrieved-report_set.json> `
  --milestone3-baseline tests\performance\baselines\calibration_storage_authoritative_pi5_v1.json `
  --output tests\performance\baselines\calibration_storage_primary_reader_pi5_v1.json
```

This qualification covers structured persistence and reader integrity only. It
does not exercise camera acquisition, image analysis, physical motion,
pressure response, dispense behavior, firmware, or device protocols.

Milestone 4A was qualified on 2026-08-15 from clean commit `62d0e74e` on the
Raspberry Pi 5 NVMe/ext4 lane. The tracked candidate baseline is
`tests/performance/baselines/calibration_storage_primary_reader_pi5_v1.json`;
it passes every inherited Milestone 3 timing/RSS limit and records zero reader
integrity, fallback, or conflict events. Exact report hashes, reader limits,
host-test results, synchronization evidence, and rollback details are in
`docs/calibration_recording_store_milestone_4a_completion.md`.

## Calibration recording store Milestone 4B

Milestone 4B moves calibration memory, experiment audit references, record
export, recording-summary CSVs, pressure-sweep replay, and online-stream
emergence lookup to canonical recording identities. New calibration-memory
summaries use schema v2 and resolve their exact canonical session without
requiring `calibration.json`. Legacy files and diagnostic `analysis.jsonl`
remain readable and are retained in exports when present.

The secondary-consumer reader defaults to canonical. To roll back only this
slice for one application process, set this value and restart:

```powershell
$env:LABCRAFT_CALIBRATION_SECONDARY_READER = "legacy"
```

Run the focused and registered SIL coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_recording_reader.py `
  tests\test_calibration_recording_updates.py `
  tests\test_calibration_memory_store.py `
  tests\test_calibration_memory_aggregator.py `
  tests\test_calibration_record_export.py `
  tests\test_calibration_recording_summary_tool.py `
  tests\test_calibration_secondary_consumer_inventory.py `
  tests\test_calibration_storage_secondary_reader_baseline.py

.\env\Scripts\python.exe -m pytest -q --run-sil-lifecycle `
  tests\system\test_calibration_storage_secondary_reader_contract_lifecycle.py

.\env\Scripts\python.exe -m pytest -q --run-sil-stress `
  tests\system\test_calibration_storage_secondary_reader_performance.py
```

The storage journeys emit one-line `SIL_PROGRESS` JSON at phase boundaries
and every 25 processes in the 200-process workload. The Pi wrapper streams
remote SSH output immediately, so a terminal advances through 0, 25, 50, ...,
200, then `fresh_reload`, `secondary_memory`, `secondary_summary`, and
`secondary_export`. Long gaps can still be normal because the retained legacy
writer rewrites its growing whole-file document.

Pi qualification and baseline freezing use:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Scenario calibration_storage_secondary_reader_8x25_v1 `
  -HostLabel pi5-calibration-storage-secondary-reader-v1 `
  -WarmupRuns 0 -MeasuredRuns 1 `
  -SpeedMultiplier 1000 -TimeoutSeconds 3600

.\env\Scripts\python.exe -m tools.sil.calibration_storage_secondary_reader_baseline `
  --report-set <retrieved-report-set.json> `
  --milestone4a-baseline tests\performance\baselines\calibration_storage_primary_reader_pi5_v1.json `
  --output tests\performance\baselines\calibration_storage_secondary_reader_pi5_v1.json
```

Milestone 4B uses no warm-up and one measured Pi pass. The resulting
baseline is candidate, single-sample evidence; it detects large regressions
but does not claim multi-run statistical stability. Use the 3,600-second
scenario budget on the qualified Pi. The retained
whole-file legacy writer made the frozen 200-process workload take about 37
minutes during qualification; 1,800 seconds can therefore expire after the
workload succeeds but before final artifact inspection.

The complete consumer inventory is tracked at
`tools/virtual_workflows/fixtures/calibration_storage_secondary_consumers_v1.json`.
Image-analysis SIL, historical conversion, stopping legacy writes, firmware,
and physical-device behavior remain outside this milestone.

## Calibration recording store Milestone 5

Milestone 5 provides an explicit offline converter for historical
`calibration.json` records. It creates additive canonical run bundles, index
events, and `calibration_history_migration.json`; it never rewrites the source
`calibration.json` or matching diagnostic recordings. Ambiguous diagnostic
links and unsupported shapes are reported and skipped instead of guessed.

Always begin with a dry run against one exact experiment directory:

```powershell
.\env\Scripts\python.exe tools\convert_calibration_history.py `
  --experiment-dir <exact-experiment-directory>

.\env\Scripts\python.exe tools\convert_calibration_history.py `
  --experiment-dir <exact-experiment-directory> --apply

.\env\Scripts\python.exe tools\convert_calibration_history.py `
  --experiment-dir <exact-experiment-directory> --resume

.\env\Scripts\python.exe tools\convert_calibration_history.py `
  --experiment-dir <exact-experiment-directory> --validate
```

The default text progress is flushed immediately. Use `--progress json` for
machine-readable `CALIBRATION_MIGRATION_PROGRESS` lines or `--progress none`
for quiet operation. A completed conversion is idempotent; interrupted work
must be continued explicitly with `--resume`. The CLI refuses the repository,
the complete `Experiments` directory, the user's home directory, and a
filesystem root as conversion targets.

To create a review fixture from selected historical shapes, use the separate
sanitizer with explicit `RUN_INDEX:PHASE:STEP_INDEX` selectors and a new output
path. It hashes every selected source before and after, refuses to overwrite,
redacts identities/timestamps/paths/notes, and never copies pixels:

```powershell
.\env\Scripts\python.exe -m tools.sil.calibration_history_conversion_sanitizer `
  --source <experiment>\calibration.json `
  --fixture-id <review-fixture-id> `
  --select 0:pressure_sweep_characterization:0 `
  --output <new-fixture-path>.json
```

Generated migration results are included by default after their completed
manifest validates. To hide all generated conversion results without deleting
anything, set the following value and restart the application:

```powershell
$env:LABCRAFT_CALIBRATION_MIGRATED_RESULTS = "0"
```

Run the focused and compact lifecycle coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_history_conversion_fixtures.py `
  tests\test_calibration_history_conversion.py `
  tests\test_calibration_history_conversion_failures.py `
  tests\test_calibration_history_conversion_cli.py

.\env\Scripts\python.exe -m pytest -q -s --run-sil-lifecycle `
  tests\system\test_calibration_history_conversion_contract_lifecycle.py
```

The lifecycle converts a reviewed 12-step fixture into nine canonical bundles,
retains one already-canonical record, reports two explicit skips, fresh-loads
the real MVC composition, applies one migrated calibration through the
simulator, and validates export and idempotence. It normally completes in a
few seconds and prints MVC, planning, bundle, index, validation, reload, and
export checkpoints. Milestone 5 intentionally does not rerun the earlier
200-process/232-update performance workload; the converter does not change the
online writer path. The Pi gate is likewise one compact run:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Scenario calibration_storage_historical_conversion_contract_v1 `
  -HostLabel pi5-calibration-storage-migration-v1 `
  -WarmupRuns 0 -MeasuredRuns 1 `
  -SpeedMultiplier 1000 -TimeoutSeconds 120
```

This coverage claims structured storage conversion, canonical-reader use, and
source immutability only. It does not claim camera/image-analysis correctness,
physical calibration quality, firmware, motion, pressure response, or dispense
behavior.

## Calibration recording store Milestone 6

New experiment designs now persist this explicit storage policy and use the
canonical recording store without creating or rewriting `calibration.json`:

```json
{
  "calibration_storage": {
    "schema_name": "labcraft.calibration_storage.policy",
    "schema_version": 1,
    "legacy_writer_mode": "canonical_only"
  }
}
```

Designs created before this field existed remain `legacy_compatible`, so their
existing `calibration.json` remains readable but is never rewritten. A design-only duplicate is
a new design and therefore starts canonical-only with no copied calibration
history. Structured persistence remains mandatory and capture retention remains
independent.

Milestone 7 retired the emergency writer and legacy-primary-reader switches.
The frozen persistence-safeguard fixtures retain their original schema-v2
record shape and reviewed hashes independently of the current version-4 writer.
Qt test cleanup also shuts down the application optimizer through its bounded
shutdown protocol before deleting widgets; a smoke subprocess must exit cleanly.
`LABCRAFT_CALIBRATION_LEGACY_WRITER=1`,
`LABCRAFT_CALIBRATION_STORE_AUTHORITATIVE=0`, or a legacy primary/secondary
reader selection now blocks new calibration startup until the value is removed
and the application is restarted. Historical files remain readable.

Run the focused and compact lifecycle coverage with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_legacy_writer_policy.py `
  tests\test_calibration_storage_scripted_process.py `
  tests\test_experiment_duplicate_design.py

.\env\Scripts\python.exe -m pytest -q -s --run-sil-lifecycle `
  tests\system\test_calibration_storage_new_store_only_contract_lifecycle.py
```

The lifecycle emits flushed `SIL_PROGRESS` checkpoints for setup, all 16
fixture processes, secondary consumers, and fresh application. It proves the
main experiment performs zero legacy writes while one historical canary remains
byte-identical as canonical data is added beside it. It normally completes in about
15 seconds on the Windows host. Milestone 6 does not rerun the retired
200-process/232-update workload; the Pi gate is one compact measured pass:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Scenario calibration_storage_new_store_only_contract_v1 `
  -HostLabel pi5-calibration-storage-new-store-only-v1 `
  -WarmupRuns 0 -MeasuredRuns 1 `
  -SpeedMultiplier 1000 -TimeoutSeconds 180
```

This coverage claims canonical structured persistence, canonical readers, and
legacy-reader compatibility only. It does not claim camera/image-analysis
correctness, physical calibration quality, firmware, motion, pressure response,
or dispense behavior.

## Calibration recording store Milestone 7 proving period

The legacy calibration writer has been removed from the production path.
`calibration.json` is a read-only typed-fallback source; new updates, terminal
results, and index events are committed only through `calibration_recordings`
and `calibration_index.jsonl`. The Capture retention selector controls pixels,
not structured persistence. Each application session defaults to `Full` so
every recorder-requested image is available for offline calibration diagnosis;
operators may select a lower-retention policy for future runs.

The proving tool scans only explicitly named experiment directories, validates
indexed terminal bundles, hashes every source file before and after collection,
redacts head/stock identities, refuses to overwrite reports, and prints flushed
`CALIBRATION_STORAGE_PROVING_PROGRESS` lines:

```powershell
.\env\Scripts\python.exe -m tools.calibration_storage_proving init `
  --campaign-id calibration-store-m7 `
  --source-commit <deployed-commit> `
  --output verification_reports\calibration-proving\campaign.json

.\env\Scripts\python.exe -m tools.calibration_storage_proving collect `
  --campaign verification_reports\calibration-proving\campaign.json `
  --experiment-dir <explicit-experiment-directory> `
  --output verification_reports\calibration-proving\snapshot-YYYYMMDD.json

.\env\Scripts\python.exe -m tools.calibration_storage_proving evaluate `
  --campaign verification_reports\calibration-proving\campaign.json `
  --snapshot <snapshot-1.json> --snapshot <snapshot-2.json> `
  --issue-ledger docs\calibration_storage_proving_issue_ledger_template.json `
  --pi-report-set <pi-report-set-1.json> --pi-report-set <pi-report-set-2.json> `
  --output verification_reports\calibration-proving\assessment.json
```

The gate requires at least 14 days, 20 completed calibrations across three
printer heads, two passing compact Pi report sets, unchanged sources, and no
open storage/integrity issues. Copy the issue-ledger template and set its
campaign ID before use. The compact SIL remains the 16-process
`calibration_storage_new_store_only_contract_v1` scenario (normally about 15
seconds); the retired 200-process workload is not part of Milestone 7.

Milestone 7 does not create release candidates, tags, or offline bundles.

## Calibration dialog application-lifetime lifecycle

The application constructs one calibration manager and one pair of calibration
camera models at startup. The primary Droplet Imager window is constructed on
first use and then reused. Closing it stops cameras and timers, disconnects its
session-only callbacks, and releases the calibration pressure profile, while
retaining completed prerequisites and the selected capture-retention policy.
Changing experiments resets experiment-scoped calibration state on the same
manager. Application shutdown performs the final writer and model cleanup.

Run the focused lifecycle coverage and the short eight-reopen SIL scenario with:

```powershell
.\env\Scripts\python.exe -m pytest -q `
  tests\test_calibration_subsystem_lifecycle.py `
  tests\test_pressure_plotbox_buttons.py `
  tests\test_controller_signal_scoping.py `
  tests\test_safe_application_construction.py `
  tests\test_droplet_imaging_refuel_panel.py

.\env\Scripts\python.exe -m pytest -q -s --run-sil-lifecycle `
  tests\system\test_calibration_dialog_reopen_lifecycle.py
```

The SIL scenario prints one `SIL_PROGRESS` JSON record containing stable object
identities, callback and camera start/stop counts, hidden receiver counts,
timer/thread observations, and capture latency. It uses simulated controllers
and does not access camera, serial, GPIO, firmware, or other physical devices.
