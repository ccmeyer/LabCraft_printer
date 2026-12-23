# HIL evidence and comparisons

Use [the local guide](README.md) to choose a case. These records describe what the checks establish.

## Diagnostic coverage

[HIL-5C](../../../docs/hil_5_diagnostics.md) checks the 100-entry registry,
SAFE membership, build guards and active manifest consumers. It can also
compare two archived 200-pair runs or screen ordinary historical FULL summaries.
All commands read local files only. Supply the original external evidence paths.

```powershell
.\env\Scripts\python.exe -m tools.qualification.hil.assessment
.\env\Scripts\python.exe -m tools.qualification.hil.assessment --trains $referenceFolder $candidateFolder
.\env\Scripts\python.exe -m tools.qualification.hil.assessment --full $motionJson --full $pressureJson
```

Exit 0 reports a completed comparison, 1 indicates invalid evidence or a
failed source result, and 2 retains review flags. Inspect the JSON for the
original verdicts, input digests and missing observations. The inventory
alone makes no hardware claim. The FULL reader expects the 28-row ordinary
factory inventory or the 10-row pressure regulator suite. A single summary
cannot prove endpoint or transition parity.

[Factory checks](factory.py) compare independent observations against
the 2002 and 2214/2215 summaries. The [pulse analysis](peaks.py) accepts
verified short-run observations, synthetic time series and version 2 peak records.
See [the examples and failure cases](../../../tests/test_hil_assessment.py).
No additional live cases or permissions are introduced.

## Other comparisons

[Replay-only helpers](comparisons.py) have [synthetic examples](../../../tests/test_hil_comparisons.py).
They are outside the pressure CLI.

- **Valve 2475** checks one matched set of 2473, 2474 and 2475 from a FULL 2499 report. The caller supplies the campaign's build, selector and run binding. A matching failed aggregate stays failed. Failed home and missing prerequisites are ineligible for the ordinary calculation.
- **Motion 2002** checks both retired XY endpoints against the recorded reference, 0–450 bounds and four-step maximum error. The 4,000 Hz comparison excludes the 30,000 Hz app path. SAFE and Developer rejection coverage stay in place.
- **Tracked arrays** use the real M6B schema 3 reader. [Dispatch replay](tracked.py)
  checks immutable copies of the plan, checkpoint and progress before and
  after one command against raw result bytes, well credits and subsequent sends.
  Missing receipts allow only a check that progress stayed blocked.

### Tracked dispense and restart tests

Run the [offline array suite](../../../tests/test_hil_tracked_array.py) with
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_tracked_array.py')`.
The fixture starts a two-well array with a tracked ten-pair request for A1.
It supplies synthetic status through the application's queue and writes only
temporary experiments. A fresh model reopens those files for recovery tests.
Neither the pressure CLI nor the attended catalog exposes this fixture.

For example, a test can supply a cancelled dispense between valves, then
check the recorded evidence independently.

```python
def test_between_valves(trial):
    trial.status(_outcome(seq=trial.seq, counts=(6, 6, 5, 5), phase=18, reason=2))
    cases.test_interrupted_well(trial.capture().replay())
```

Counts are print starts, print completions, refuel starts and refuel completions.
Changing the third count to six requires the unverified refuel phase. A lost
receipt is different from either case. Use `capture.check_unresolved()`
to verify containment without making any delivery claim.

The [original HIL-5B conflict](../../../docs/hil_5_recovery.md) is covered
by a passing regression. A later contradiction can still be lost if storage
fails after a partial was retired. See [the restart case](../../../docs/hil_6c1_verification.md#r2-a-later-dispute-can-be-lost-across-restart).

### Checking M7B and M8 together

The [offline export tests](../../../tests/test_hil_integration.py) use a
real recovery JSON file and a redacted connection-loss ZIP from the same
simulated command. Run them alongside the tracked array suite.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','-rx','tests/test_hil_integration.py','tests/test_hil_tracked_array.py')
```

For the first interrupted allocation, compare each export separately with
the original dispatch and saved evidence. Supply the recorder session,
reader generation and snapshot ID observed at the loss.

```python
dispatch = trial.capture(reopened_experiment)
check_recovery(dispatch, report)
check_incident(dispatch, manifest, bodies,
               session=session, generation=generation, snapshot_id=snapshot_id)
```

[Both checks](integration.py) reject conflicting wire results. The incident
check covers the pending command before review. The recovery check uses the
original plan revision. A separate test verifies the later head change and
preserved volume estimate. See the [M9 matrix](../../../docs/hil_5d_qualification.md)
for outstanding hardware measurements and the recovery blocker.

### Checking interruption and recovery faults

[HIL-6E independent verification](../../../docs/hil_6e_verification.md)
covers the original eleven findings and the [HIL-6C.1 follow-up](../../../docs/hil_6c1_verification.md).
The [boundary tests](../../../tests/test_hil_recovery_boundaries.py) exercise
acknowledged sequence reuse, buffered receipts, failed checkpoint replacements
and restart in disposable experiments. All three old expected failures are
now required passes. The result assumes one ordered status stream per session.

For focused checks run
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_peak_log.py','tests/test_hil_recovery_boundaries.py','tests/test_hil_experiment_recovery.py','tests/test_hil_reliability.py','tests/test_hil_offline.py','tests/test_hil_assessment.py','tests/test_hil_comparisons.py','tests/test_hil_tracked_array.py','tests/test_hil_integration.py','tests/test_app_pressure.py','tests/test_pressure_performance_log.py')`.

Use [the test-selection table](../../../AGENTS.md#choose-tests-by-consequence)
for the changed behavior. Only the applicable guarded workflow can run a
physical case. Offline analysis requires no printer-side rollback.
