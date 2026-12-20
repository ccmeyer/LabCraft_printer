# HIL-3 | Offline Python pressure cases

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

## Other comparisons

[Replay-only helpers](comparisons.py) have [synthetic examples](../../../tests/test_hil_comparisons.py).
They are outside the pressure CLI.

- **Valve 2475** checks one matched set of 2473, 2474 and 2475 from a FULL 2499 report. The caller supplies the campaign's build, selector and run binding. A matching failed aggregate stays failed. Failed home and missing prerequisites are ineligible for the ordinary calculation.
- **Motion 2002** checks both retired XY endpoints against the recorded reference, 0–450 bounds and four-step maximum error. The 4,000 Hz comparison excludes the 30,000 Hz app path. SAFE and Developer rejection coverage stay in place.
- **Tracked arrays** compare decoded receipts to the original dispatch, resume checkpoint, durable progress and independent app event counts. A reviewed paired interruption can preserve partial progress without a completion credit. Schema 3 needs the M6B parser. This branch tests its record shape separately from M5. No reconnect or recovery action runs here.

For focused checks run
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_offline.py','tests/test_hil_comparisons.py','tests/test_app_pressure.py','tests/test_pressure_performance_log.py')`.
The [combined firmware gate](../../../firmware/AGENTS.md) still applies to HIL tooling changes.
The existing attended wrapper remains the only supported live pressure entrypoint.
No firmware test has been removed. Rollback consists of reverting this isolated tooling
change with its same-build artifact. No printer-side rollback is needed for offline use.
