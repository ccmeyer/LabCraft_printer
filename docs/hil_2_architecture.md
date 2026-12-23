# HIL-2 | Writing printer tests in Python

**Design for review · Based on [HIL-1](hil_1_audit.md) at `dff35b67` · No implementation yet**

A test author writes a short sequence and checks the evidence it should leave. The Pi builds the full sequence before opening a port. It executes one confirmed stage at a time through the application. The MCU controls timing and enforces local protections. The same Python checks can run again on saved evidence without connecting to a printer.

## What a test would look like

In these sketches, `p` records requested actions in memory. It has no connection to the machine. A separate `test_…(run)` function gets read-only observations after collection. The method names are proposed. These snippets belong in the design document until the interface is approved.

### 1. Did 200 pairs finish, and were they spaced correctly?

This is the first case I would port. It reproduces the [six stages of the existing sustained test](../tools/qualification/app_pressure_report.py#L48). The MCU receives one dispense command for the entire train.

```python
def sustained(p):
    p.home_regulators()
    p.set_pressure(print_psi=1.0, refuel_psi=0.5)
    p.enable_regulation()
    p.set_widths(print_us=1300, refuel_us=3000)
    p.dispense(pairs=200, rate_hz=20, timeout_s=30)
    p.disable_regulation()


def test_sustained(run):
    progress = run.stage("dispense").progress
    assert progress[-1] == (200, 0)
    assert all(done + left == 200 for done, left in progress)

    assert run.perf.starts == (200, 200)
    assert run.perf.adjacent.count == 399
    assert run.perf.adjacent.min_us >= 25_000
    for gaps in (run.perf.print_gaps, run.perf.refuel_gaps):
        assert gaps.count == 199
        assert gaps.min_us >= 50_000
```

The app supplies the completed and remaining counts. The [Pressure recorder](../tools/pressure_performance_log.py#L152) supplies the print and refuel starts and the intervals between them. The measurements cover the single train in the workload session. The 30-second host deadline includes final status confirmation. A requested rate of 20 Hz does not guarantee that throughput. Report actual duration separately.

A useful result tells the operator which observation failed. For example, a synthetic run could finish at 200/0 but still fail with **“Adjacent start spacing was 24,830 µs. Minimum allowed was 25,000 µs. All 399 intervals were present.”** With only 398 intervals the timing evidence would be incomplete, even if the recorded minimum looked good.

### 2. Does the untargeted regulator stay still?

This follows the [existing startup and dry vacuum case](../tools/qualification/app_pressure.py#L82), including enable before targets, a preset while stopped and a restart. It tests one vacuum transition. The 20-cycle factory characterization remains separate.

```python
def startup(p):
    p.home_regulators()
    p.enable_regulation()
    p.set_pressure(print_psi=1.0)
    p.set_pressure(refuel_psi=0.5)
    p.disable_regulation()
    p.set_pressure(print_psi=0.75)
    p.enable_regulation()
    p.enter_refuel_vacuum(psi=-1.0)
    p.set_refuel_vacuum(psi=0.0)
    p.exit_refuel_vacuum(psi=0.5)
    p.disable_regulation()


def test_startup(run):
    enabled = run.stage("enable")
    assert set(enabled.print_steps) == {250}
    assert set(enabled.refuel_steps) == {250}
    assert set(run.stage("print").refuel_steps) == {250}
    assert run.perf.starts == (0, 0)
```

The numbers are controller position estimates in steps. Comparing the set of all readings with `{250}` rejects both an empty series and a reported excursion that returns to 250. A live guard stops the sequence at the first unexpected reading. The Python assertions check the saved evidence independently after shutdown.

### 3. What if we want three cycles instead of one?

This is a new, offline-only proposal. An ordinary Python loop expands into a finite list of commands. During execution the runner would confirm settling after each target change under the shared pressure policy. There are no sleeps in the recipe.

```python
def cycle_print_pressure(p):
    p.home_regulators()
    p.enable_regulation()
    for _ in range(3):
        p.set_pressure(print_psi=1.0)
        p.set_pressure(print_psi=0.75)
    p.disable_regulation()


def test_cycle_print_pressure(run):
    changes = run.stages("set_pressure")
    assert len(changes) == 6
    for change in changes:
        assert set(change.refuel_steps) == {250}
```

The report would show each target, observed pressure range and time to confirmation. The proposed case isolates the print channel. It has no reviewed live fixture or grant and does not replace 2214. Changing three cycles to five changes `range(3)` to `range(5)` and the expected count from six to ten. It requires review of the new workload before any physical run. It needs no new firmware operation.

### 4. What happens if printing stops between the two valves?

This is a synthetic replay of a tracked array command. The fixture supplies the command, receipt, saved checkpoint and app events. There is no action function and no live fault injection.

```python
def test_interrupted_well(run):
    well = run.well("A1")
    result = well.receipt
    assert result.requested == 10
    assert (result.print_completed, result.refuel_completed) == (6, 5)
    assert result.phase == "between_valves"
    assert result.reason == "cancelled"
    assert well.saved_result == result
    assert well.completion_credits == 0
    assert run.following_well_dispatches == 0
```

The [receipt](../FreeRTOS-interface/DispenseResult.py) distinguishes this case from a sixth refuel start whose completion was unverified. Both have the same completion counts. A companion fixture with six refuel starts instead of five must report `refuel_unverified` and still withhold credit. Repeated copies of one receipt cannot create additional progress. The test can pass because cancellation was handled correctly while the well remains incomplete.

### 5. Can a calculation move to Python without touching a printer?

This is the first proposed comparison against a firmware result. Replay an existing, complete two-channel valve characterization, then compare Python's calculation with the [MCU aggregate](../firmware/Core/Src/Diagnostics.cpp#L9493).

```python
def test_valve_summary(run):
    print_row = run.result(2473)
    refuel_row = run.result(2474)
    total = run.result(2475)
    for key in ("pulses", "timeout", "ready", "fresh_to", "sc", "ec"):
        expected = print_row.metrics[key] + refuel_row.metrics[key]
        assert total.metrics[key] == expected
    assert total.passed == (print_row.passed and refuel_row.passed)
```

Use only the ordinary aggregate path with a successful home and complete rows from the same 2499 run. Missing prerequisites and failed-home rows have their own expected failure cases. A matching calculation leaves the original verdict intact, including a failed verdict. Keep the [independent valve trace analysis](../tools/qualification/valve_trace_artifacts.py#L531) for physical response and channel balance.

## How the runner would work

**Separate planning from measurement.** Python loops and parameters are convenient for writing a finite plan. A method on `p` appends a stage and returns no measurement. The catalog explicitly pairs each sequence with its checks, for example `sustained` with `test_sustained`. Replay-only entries can omit the sequence. The runner confirms each stage from controller evidence before the next begins. A failed guard ends the run immediately. Some evidence only becomes available after shutdown, so the test function sees the complete record afterward. This also lets us improve an assertion and apply it to old captures without repeating a physical test.

| Component | Responsibility | Starting point |
| --- | --- | --- |
| Case catalog | Associate a stable case and revision with its plan, check, allowed modes, fixture, required observations and time budget. Keep command definitions in Python. | [Manifest metadata](../tools/qualification/manifest.py#L14) and [existing actions](../tools/hil_pilot_contract.py#L49) |
| Plan | Expand finite repetitions. Validate types, units, limits, prerequisites, command counts, deadlines and cleanup before acquiring hardware. Show a readable preview and freeze the exact stages. | [Pressure steps](../tools/qualification/app_pressure_report.py#L32) |
| Application adapter | Map each supported operation to the real controller. A paired target or width setting can issue two commands within one stage. Reject unexpected writes, missing steps and unsupported operations. | [Controller calls](../tools/qualification/app_pressure.py#L82) and [observed machine](../tools/qualification/app_mcu_suite.py#L38) |
| Session owner | Own the exclusive port, permit, image identity, operator scope, shutdown and recovery. The scenario has no access to the port or permit. | [Attended session](../tools/qualification/app_mcu_session.py#L23) and [bench procedure](pi_development_workflow_plan.md#lc-001-bench-mode) |
| Evidence reader | Validate original events and instrumentation, then expose observations with units and source references. No hardware access during replay. | [App replay](../tools/qualification/app_pressure_report.py#L109), [performance verification](../tools/pressure_performance_log.py#L152) and [receipt persistence](../FreeRTOS-interface/ExecutionResumeStore.py#L496) |
| Report | Preserve the original verdict and raw files. Add named Python checks, observed and expected values, evidence references and review flags. | [Qualification report](../tools/qualification/report.py#L65) and [acceptance criteria](tmc2208_production_reliability_plan.md#L527) |

### What is automatic

**Admission.** A catalog entry describes a workload. Only an independent, reviewed session policy can admit it. For the initial two cases, compare every expanded stage with the existing fixed command list, including ordering, parameters and deadlines. The command checker cannot derive its only reference from the recipe under test. Preserve the exact-image checks and require a fresh grant for each attended session. Changes to counts, settings or command order invalidate a prior match. A live change may require new host policy and authorization even when the firmware bytes stay the same.

**Waiting.** The runner checks preconditions, calls the controller and matches acknowledgments in order. An ACK confirms acceptance. For pressure stages it then requires retirement, an empty queue and both fresh halves of status associated with the stage's last command. Retain the [current settling windows](../tools/qualification/app_pressure_report.py#L66), including six readings of each half for initial enable and three for the other stages. When regulation is disabled, verify the preset target without waiting for pressure to reach it. Keep the home and vacuum timeouts, position guards and stalled-stream checks. Never branch to the next command just because a sleep expired.

**Stopping.** A timeout, wrong generation, fault, forbidden frame, revoked permit or uncertain write blocks further test actions. Never retry a possibly accepted command. Use the existing authorized shutdown path when connected and permitted. On lost authority, release owned resources and defer recovery to the supervisor. Skipping the planned final disable cannot skip cleanup. A disconnected Pi cannot guarantee a local stop. Preserve MCU interlocks and lease enforcement wherever the original test requires them. Recovery success cannot erase an earlier failure.

**Checking.** Built-in checks remain mandatory even when a short example omits them. Preserve the full [existing pressure analyzer](../tools/qualification/app_pressure_report.py#L109), independent recorder verification, fixture rules, fault handling, and required SAFE and restoration evidence. Plain Python assertions are for additional observations only. Refuse optimized execution that could strip them. A missing test, unexpected exception or absent required measurement blocks a pass. Keep review thresholds separate from failures. For example, at the reference settings an adjacent gap below 25 ms fails, while a gap above 75 ms calls for [review](tmc2208_production_reliability_plan.md#L558). No hardware action may depend on an assertion executing.

### What each observation means

- `run.stage(name)` requires exactly one matched stage. The first two cases use the current stage names. For example, the first enable maps to `enable` and the second to `restart` in the startup plan. `run.stages(operation)` returns all instances in plan order, each with its own ordinal. Positions include the whole observed window, including transients. Settlement uses the final qualifying samples. Preserve command numbers, reader generation, MCU session and source event indices.
- `progress` holds reported (completed, remaining) pairs for the active command through confirmation. For this single-command case require a zero starting total, a nonempty intermediate observation, monotonic counts and a valid terminal report. Separate pre-start idle frames. The firmware publishes a [cumulative counter and a remaining count](../firmware/Core/Src/Comm.cpp#L594). A later multi-command test must establish its baseline independently.
- `run.perf` requires a complete, correctly numbered workload summary with matching session and generation. Map `phase`, `pulseP` and `pulseR` to adjacent, print and refuel intervals. These are MCU summary measurements in microseconds. Preserve empty intervals as unobserved. Never reconstruct individual pulse times or a well's outcome from session statistics. Measure app confirmation separately on the host clock.
- `run.well("A1")` is shorthand for one unambiguous intent in the synthetic fixture. Join the experiment revision, well, stock, calibration, session and command before comparing raw and saved results. Preserve start counts, phase and reason. Missing evidence is different from proof of zero credit. Use app history to establish credit and later dispatch, independently of the MCU receipt.
- `run.result(id)` requires exactly one measurement in the selected build, run, profile, selector and expected row name. Reused IDs, progress, gate failures and trace fragments cannot substitute for a measurement. Keep original files immutable, store replay results separately and identify the case revision, input digests and analyzer version.

### Which changes would require a firmware build?

| Change | What the author would edit |
| --- | --- |
| Recheck a recorded train against a different analysis threshold | Version the Python check and replay the same data. Preserve the original finding and the agreed release thresholds. |
| Repeat a supported operation or change a target | Edit the Python sequence and review the expanded plan, fixture and time budget. The live supervisor must admit the new workload. |
| Measure a new event inside a timer interrupt | Review the MCU probe, capacity, export and time cost first. Prefer bounded counters or a short trace to logging each event. A new measurement may need a firmware build. |
| Replace a move with an operation unavailable in the application | Keep that step on its existing qualified path. Identify the missing operation and evidence before designing any shared interface change. |

A case's diagnostic requirements belong in its catalog entry. The runner should check them before issuing a command. The existing Pressure build provides session summaries after shutdown. The normal application status provides progress during the run. The [local trace recorder](../firmware/Core/Inc/PressureTraceRecorder.h#L66) has limited capacity, so a detailed trace needs an explicit capture window and completeness check. No general runtime switch for arbitrary probes is assumed.

## First implementation boundary

**HIL-3 should begin offline.** Use saved observations for replay and the [existing fake board](../tests/test_app_pressure.py#L23) for application simulation. Replay has no transport. Simulation exercises the real controller and reader with synthetic inputs. Neither mode can escalate to hardware or certify a physical outcome. Live operation remains a later, separately reviewed integration with the attended wrapper. Ordinary pytest discovery must never open a port.

| Comparison | Required outcome |
| --- | --- |
| Original startup and sustained cases | Match the existing 11 stages and 15 commands for startup, 6 stages and 10 commands for sustained dispensing. Compare exact frames, timing rules, final outcomes and failure locations. |
| Negative replay | Reject missing status halves, stale generations, reordered ACKs, unexpected targets, truncated or mixed logs, missing intervals and missed deadlines. Test refusal before writes, lost permits, stalled status and cleanup with the fake transport. |
| Additional count check | The [current fake](../tests/test_app_pressure.py#L52) sends 75 completed and zero remaining during a 200-pair command. The [legacy window check](../tools/qualification/app_pressure_report.py#L96) accepts that intermediate count. Keep it as a negative example for the stronger [M4.5D requirement](tmc2208_production_reliability_plan.md#L539). Use 75/125 as the consistent positive fixture. Record this as a deliberate difference from legacy replay. |
| Valve comparison | Reproduce 2475 from matched rows. Reject ambiguous runs and preserve failed-home evidence. No row removal. |
| Motion comparison | Replay synthetic outbound and return positions for ordinary 2002. Keep the four-step error bound and both endpoint bounds. The [app XY call](../FreeRTOS-interface/Machine_FreeRTOS.py#L8962) requests 30,000 Hz while [2002](../firmware/Core/Src/Diagnostics.cpp#L10613) requests 4,000 Hz. Establish matched routing, speed and reference before claiming equivalence. Preserve SAFE and the Developer rejection case. |
| M5 and M6B | Exercise tracked arrays separately from the ordinary 200-pair case. Compare normal, cancelled, duplicate, missing and old-session receipts against durable progress. Coordinate reconnect behavior with M6B before adding a live adapter. |

The first version can live under the existing qualification package with offline tests under `tests/`. Leave the application reader, controller, firmware, protocol and live authorization policy unchanged. Defer general live scripting, automatic retries and firmware test removal. If a comparison disagrees, keep the existing route and show both results for review.
