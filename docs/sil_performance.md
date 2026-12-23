# Workflow comparison and performance probes

Use the [SIL operator runbook](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) to choose a workflow.
For workflow selection see [scenario details](sil_scenarios.md).
Milestone results below describe the recorded revisions. They do not set current test requirements.
Run command examples from the repository root.

## Virtual Workflow Baselines and Comparison

Slice 6 repeats the real-UI workflow without blending samples across runs,
builds same-host report sets, and compares a candidate against compact tracked
baseline evidence. It retains every canonical Slice 5 report and verifies its
SHA-256 hash before baseline creation or comparison.

Use a stable, non-secret host label. The initial Windows comparison host uses
`windows-sil-primary-v1`. Baseline collection requires a clean worktree, one
warm-up, five measured runs, one source commit, no injected stalls, and
compatible real PySide6/Qt evidence:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --scenario virtual_print_array_96_v1 `
  --speed-multiplier 1 `
  --warmup-runs 1 `
  --measured-runs 5 `
  --host-label windows-sil-primary-v1 `
  --threshold-maturity candidate `
  --accept-baseline tests\performance\baselines\virtual_print_array_96_v1_windows_sil_primary_v1.json
```

The command prints the generated `report_set.json` path. A repeated candidate
uses the same options without `--accept-baseline`. Compare that report set
without rerunning the scenario:

```powershell
.\env\Scripts\python.exe tools\run_virtual_workflow.py `
  --compare `
  tests\performance\baselines\virtual_print_array_96_v1_windows_sil_primary_v1.json `
  verification_reports\virtual_workflows\virtual_print_array_96_v1\<run>_report_set\report_set.json
```

The candidate directory receives `comparison.json` and `comparison.md`.
Classification separates workflow correctness, environment compatibility,
measurement noise, and performance. The initial tracked baseline is
`candidate`: relative or absolute performance findings warn but return `0`.
Exit codes are:

- `0` for pass, improvement, or candidate warning;
- `2` for workflow, safety, persistence, timeout, or teardown failure;
- `3` for setup/reporting failure, incompatible identities, missing evidence,
  tampered/missing raw reports, or excessive primary-metric noise; and
- `4` for a performance regression against a baseline explicitly reviewed at
  `acceptance` maturity.

Compatibility is intentionally strict: scenario/workload/timing, host label,
OS, CPU, Python executable/version, PySide/Qt versions, and Qt platform must
match. Git commits may differ. Dirty candidates are labeled and may be used for
review, but a dirty run can never create an accepted baseline. Cross-Windows/Pi
or copied reports from another computer are historical evidence, not valid
comparisons. Repository-local interpreter paths are normalized relative to the
repository so the tracked summary does not expose a workstation user path.

Do not overwrite a baseline as part of ordinary collection. An explicit
reviewed regeneration must repeat the full clean run and pass
`--replace-accepted-baseline`. Raw reports and report sets remain ignored and
must be retained locally so their hashes can be checked; only the compact
summary under `tests/performance/baselines/` is tracked.

The candidate policy uses run-level medians, robust MAD-based noise floors, and
CV/outlier evidence. It is designed to expose host UI/persistence regressions,
not physical printer behavior. It still does not validate firmware, protocol,
motion, pressure, cameras, balance, or droplet quality.

## Execution Persistence Microbenchmark

The Slice 0/2 persistence tool measures the durable execution path that writes
print intent, progress, and resume state and then reloads the authoritative
bundle. It does not launch the UI or construct the Controller, communication
stack, serial port, cameras, GPIO, balance, MCU, or firmware updater.

Prerequisites:

- the repository `env` virtual environment and normal application dependencies;
- real PySide6 is recommended so the report records the representative binding,
  although this Slice 0 workload does not run a Qt event loop;
- no printer or MCU connection is required.

The default remains the original versioned 384-completion workload (96 wells
and four stock-array passes) with one warm-up and five measured runs:

```powershell
.\env\Scripts\python.exe tools\characterize_execution_persistence.py
```

Reports are written beneath:

```text
verification_reports/virtual_workflows/execution_persistence_v1/
```

Each run writes `report.json` and `summary.txt`. Raw reports are local,
machine-specific, and ignored by Git. A passing Slice 0 result means the
workload and durability invariants completed. A warning means provisional
within-run growth was observed, but it is still informational and returns exit
code 0. Neither result is a performance acceptance threshold.

Select one of the three targeted Slice 2 workloads:

```powershell
# 96 wells, one stock, 96 lifecycle completions
.\env\Scripts\python.exe tools\characterize_execution_persistence.py `
  --workload execution_persistence_96_single_v1

# Original default: 96 wells, four stocks, 384 lifecycle completions
.\env\Scripts\python.exe tools\characterize_execution_persistence.py `
  --workload execution_persistence_v1

# Full 384-well plate, one stock, 384 lifecycle completions
.\env\Scripts\python.exe tools\characterize_execution_persistence.py `
  --workload execution_persistence_384_single_v1
```

Each workload has its own directory beneath
`verification_reports/virtual_workflows/`. Reports include per-phase and
per-completion timing, per-run first/last-quartile growth, progress/resume file
growth, real `fsync` and atomic-replace timings, final authoritative validation,
and process CPU time. Candidate growth is reported only when the median
last/first ratio is greater than 1.25 and the median absolute increase is
greater than 10 ms.

Useful options:

```powershell
.\env\Scripts\python.exe tools\characterize_execution_persistence.py `
  --output-root verification_reports\virtual_workflows `
  --warmup-runs 1 `
  --measured-runs 5 `
  --keep-workload-artifacts on-failure
```

Exit codes are `0` for a valid informational run, `2` for a workload,
durability, or safety failure, and `3` for setup/reporting failure. On failure,
inspect `failure_traceback.txt` and the retained workload directory named in
`report.json`. If Qt is reported as `stub` or `missing`, use the repository
virtual environment and verify PySide6 with:

```powershell
.\env\Scripts\python.exe -c "import PySide6; from PySide6.QtCore import qVersion; print(PySide6.__version__, qVersion(), PySide6.__file__)"
```

Generate and compare performance evidence only on the same host and compatible
Python/Qt environment. Raw reports copied from a different computer are
historical evidence, not an accepted baseline.

## Qt Event-Loop Verification Probe

The Slice 1 probe launches a real PySide6 event loop with the offscreen Qt
platform and injects named 50, 100, 250, and 350 ms blocking callbacks. It
measures timer service gaps, scheduling lateness, probe callback overhead,
phase attribution, main-thread stack capture, and optional process resources.
It does not construct the application MVC, communications, MCU, or any physical
interface.

Prerequisites:

- the repository `env` virtual environment;
- a real PySide6 installation (stubs are rejected);
- `psutil` for complete resource metrics; missing or unsupported counters are
  reported without failing the probe;
- no display server, printer, or MCU connection.

Run one warm-up and five measured offscreen iterations:

```powershell
.\env\Scripts\python.exe tools\run_qt_event_loop_probe.py
```

Reports are written beneath:

```text
verification_reports/virtual_workflows/qt_event_loop_probe_v1/
```

Each run writes `report.json`, `summary.txt`, and `stall_stacks.txt`. A passing
result means every deliberate stall was detected and attributed, the expected
long-stall stack was captured, and the timer and observer shut down cleanly.
Latency bands and distributions remain informational; they are not application
acceptance budgets. The offscreen probe measures Python and Qt event-loop
service, not compositor/GPU rendering, and it is separate from the production
freeze watchdog.

Useful options:

```powershell
.\env\Scripts\python.exe tools\run_qt_event_loop_probe.py `
  --output-root verification_reports\virtual_workflows `
  --warmup-runs 1 `
  --measured-runs 5 `
  --inject-stall-ms 50 100 250 350 `
  --heartbeat-ms 10 `
  --stack-capture-ms 250 `
  --observer-ms 5 `
  --resource-ms 100
```

Exit codes are `0` when injected behavior and cleanup are verified, `2` for a
probe correctness or cleanup failure, and `3` for environment or reporting
failure. On failure, inspect `failure_traceback.txt`, `summary.txt`, and
`report.json`. If Qt is reported as `stub` or `missing`, use the repository
virtual environment and run the PySide6 identity command in the preceding
section. If Qt cannot initialize a display plugin, set
`QT_QPA_PLATFORM=offscreen`; the tool selects that value by default.
