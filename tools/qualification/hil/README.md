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

## Change a test

To repeat the simulated cycle, change the loop in `cycle_print_pressure`, the
expected number of changes in its check, the case revision and the plan test.
The [builder](plans.py) accepts a bounded subset of application operations.
Changing either reference plan breaks its comparison with the existing command
list. Keep new experiments separate from the approved workloads.

Include an interruption in each new HIL case. In simulation, inject a fault
at the first consequential step and check the last command, the work that
must never run, and the evidence needed for cleanup. Also interrupt cleanup.
Preserve the first failure and any later error separately. For a new
dispense or transfer, exercise uncertainty after dispatch and verify that
neither retry nor credit can occur on that evidence.

The [shared pressure test](../../../tests/test_hil_offline.py) injects an
unexpected pause in every registered recipe at the first regulator enable
(or the first step if there is no enable). It checks the sent commands and
one shutdown, then removes or changes shutdown evidence. A second run
fails the shutdown write itself and checks both errors. Run it with
`-k interruption_cancels_remaining_recipe`. Add a focused test for any
additional failure boundary introduced by the case.

Replay of a pressure simulation's `incomplete.json` always fails. Its
`diagnostic` identifies the armed step, primary failure and whether the
simulated shutdown exchange was acknowledged. Missing or conflicting
acknowledgements leave cleanup unverified. No replay establishes physical
clearance.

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

## Pick the path that answers the question

| Question | Start with |
| --- | --- |
| Did the assertion change? | Replay a saved folder with the new check. Keep the previous finding. |
| Does a supported Python sequence work? | Preview, then simulate the changed case. Use a targeted refusal test for a new failure mode. |
| How does an operator action behave? | [Qt app scenarios](../../../docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) and the [four-well rehearsal](rehearsals.md#four-well-rehearsal). |
| Did a Water96 app print save the correct count in every well? | [Replay the trace and experiment](../../../docs/execution_plan_v1.md#checking-a-complete-pass-offline) or [repeat the simulation](../../../docs/application_restructuring.md#water96-evidence-m41). |
| Do I need real timing, motion or a physical observation? | [Attended cases](#attended-pressure-cases) or the [Water procedure](../../../docs/hil_10p_water_pilot.md) for the specific supported profile. |
| Am I inspecting an older recording? | [Pressure v5 and v4 replay](recordings.md) and [diagnostic coverage](coverage.md). |

For D04, compare the intended four saved credits and resume behavior.
[Immediate Pause during B1](d04_feedback.py) differs from the [UI soft stop](../../virtual_workflows/actions.py)
after a well. Keep each trigger explicit. For controller feedback changes,
start with `.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_d04_feedback.py')`.

The current Water procedure permits one attempt. The integration revision does
not authorize a run. The owner confirms readiness and permission together. First Open,
pickup and return are fresh observations. Do not spend another physical run
to diagnose a check that can be reproduced offline.

Before staging, check the [Water source comparisons](../../hil_pilot_contract.py)
against the [reviewed bases](../../../docs/hil_10o_water_stage.md#check-the-two-revisions).
They include documentation under `FreeRTOS-interface/` and `firmware/`.
Changing either nested AGENTS file can block staging without changing a single
command. Preserve the reviewed bench revision and its reader. A rebuild cannot
resolve a source mismatch.

## More rehearsals

- [Dry regulators](rehearsals.md#dry-regulator-rehearsals) and [vacuum recovery](rehearsals.md#d03-vacuum-recovery-replay)
- [C01 and C02](rehearsals.md#rehearse-c01-and-c02), [inhibited pair](rehearsals.md#inhibited-pair-integration) and [two-test simulation](rehearsals.md#two-test-sessions-in-simulation)
- [Pressure v4 comparison](rehearsals.md#c03-and-c04-with-pressure-v4) and [standalone workloads](rehearsals.md#standalone-pressure-v4-simulation)

Keep a functional failure, a bad recording and a timing screen distinct.
Follow [the result policy](../../../AGENTS.md#judge-the-result). A review
can block qualification sign-off without requiring a new development effort.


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
