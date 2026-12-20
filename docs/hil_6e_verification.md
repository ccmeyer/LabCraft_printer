# HIL-6E independent verification and Pressure candidate

**The two HIL-6C.1 corrections passed independent offline checks.** The
[HIL-6D recorder](hil_6d_timing.md) now has a local bench candidate.
No Pi sync, flash, attendance or physical qualification is part of this
milestone. Keep M9 hardware acceptance open.

## Reliability decision

Merge `bd6b6013` incorporates reliability `38d94231` into HIL `83e1414f`.
The application matches the reliability tip. Firmware sources match HIL-6D.
The 68 original HIL cases passed with `--runxfail` before any regression
edits. Three expected failures from [HIL-6C.1](hil_6c1_verification.md)
are now required passes. Seven added cases use disposable experiments,
fresh models and simulated serial delivery.

| Boundary | Observed result |
| --- | --- |
| Clear and an accepted or duplicate ACK | After a lost Clear ACK, a newly received stale zero frontier cannot reopen transmission. A request may queue locally. No frame leaves until confirmation retires sequence 1. The next frame uses 2. |
| Retired six of ten followed by a conflicting ten | Intact storage records a dispute. A simulated full disk during conflict creation preserves the earlier hold. Both paths prevent credit, activation and review after restart. |
| Checkpoint replacement fails | Injecting an I/O error at the initial observation, durable hold or release leaves the previous bytes and blocks review after reopen. Repeated disconnect cannot retry a failed release. A fresh model opened during the hold sees six and cannot approve it. |
| Clear with reader work outstanding | A matching final frame permits review. A buffered contradiction or disconnect with work outstanding keeps review blocked. |
| Clean disconnect and an undisputed six | Declining review preserves the snapshot. Explicit approval persists six credited, four remaining, one review and no repeat approval. |

See the [independent tests](../tests/test_hil_recovery_boundaries.py),
[sequence regressions](../tests/test_clear_acceptance.py) and
[partial receipt controls](../tests/test_retired_dispense_review.py).
The crash checks reopen real files at controlled boundaries. They do
not simulate interrupted filesystem flushes or physical power loss.
An existing checkpoint cannot reveal a dispute that was never persisted
under an older policy. Preserve the full experiment folder and withhold
the affected plate if there is external evidence of such a dispute.

### Receipt ordering assumption

The current MCU has one latest dispense snapshot, including the existing
pre-dispatch cancellation path. See [snapshotDispense](../firmware/Core/Src/Orchestrator.cpp#L1441).
The [status producer](../firmware/Core/Src/Comm.cpp#L619) takes a snapshot
for each chunk and sends it synchronously before taking another
([second chunk](../firmware/Core/Src/Comm.cpp#L732)). An ACK can overtake a
status. There is no history replay by this producer. The
[reader](../FreeRTOS-interface/Machine_FreeRTOS.py) stamps frames within a
generation and accounts for callbacks before release. This supports the
current comparison window on one ordered, non-replaying stream per session.

The four-well injection deliberately violates that order. A contradiction
for the most recently verified dispense removes its ten usable credits.
After one or two **later verified dispenses**, an injected old contradiction
leaves the first ten credited. No additional command was sent in response
to that frame. The earlier dispatch of another command alone does not
close the comparison window. See the [ordering tests](../tests/test_dispense_receipt_window.py).
Revisit the window if a second producer, replay or reordering becomes
possible. Check frame order and disconnect behavior on the actual link
before physical acceptance.

## Candidate

The integration branch `codex/python-hil-framework` tracks Production.
The local child `codex/hil-6e-pressure-bench` substitutes only
`firmware/artifacts/LabCraft_firmware.bin` with the exact Pressure build.
Keep the child out of release branches. A rebuild changes the digest and
requires a new review.

| Debug profile | Flash bytes | Free flash | Linked RAM with reservations | Modeled PRNT margin | Build stamp on Dec 19 2026 |
| --- | ---: | ---: | ---: | ---: | --- |
| Production | 330,352 | 62,864 | 101,320 | 400 | 20:32:43 |
| Pressure v2 | 342,888 | 50,328 | 103,024 | 416 | 20:17:16 |

Both builds passed 613 host tests and 5,687,387 checks each, zero ignored.
The two C++17 extension warnings and the unused watchdog crash test remain.
The stack model reserves 208 bytes and every margin is positive. MotorInit
has the smallest modeled margin at 160 bytes. The Pressure Orchestrator
margin is 13,704 bytes. Each live task allocation used by Python was checked
against the firmware resource model. This cannot establish observed stack use.

- Production SHA-256 `58d7509910136aa9020c9a3379b85061eaf868fc4cae4ca01d56ea2d9234af41`.
  Only five timestamp bytes differ from HIL-6D Production at zero-based
  offsets 325816, 325817, 325819, 325820 and 325823.
- Pressure SHA-256 `147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79`.
  Only six timestamp bytes differ from HIL-6D Pressure at offsets 338220,
  338221, 338223, 338224, 338226 and 338227. The instrumentation adds no
  further firmware bytes in this milestone.

## Offline evidence

The expanded 27-suite reliability run passed 663 tests with expected failures
disabled. A separate 15-suite tooling run passed 526 tests. A focused rerun
after status and restoration checks passed 295 tests. These runs overlap.
The original HIL-4 startup archive passes. Sustained retains the original
completed command and the three review triggers of 94.981 ms adjacent,
121 ms print and 125 ms refuel. The old data cannot identify the underlying
waits. The two real app logs contained 171/171 and 141/142 received status
chunks respectively, matching controller counts.

The [shared contract](../tools/hil_pilot_contract.py) selects the format by
image hash. The [timed runner](../tools/run_timed_safe_pilot.py) checks the
local image against the returned stage and requires a live stamp match for
v2. The [logger verifier](../tools/pressure_performance_log.py) rejects
incomplete, mixed, misnumbered or inconsistent sessions.
[App replay](../tools/qualification/hil/evidence.py) rechecks the saved
plan, checks, restoration and raw logger evidence. The synthetic full pulse
file is exclusive to simulation. A real sustained log has five retained
records and three threshold counts. It cannot replay every edge.

Run focused checks in a prepared Windows worktree with disposable test data.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_recovery_boundaries.py','tests/test_hil_reliability.py','tests/test_hil_experiment_recovery.py','tests/test_hil_tracked_array.py','tests/test_hil_integration.py')
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_peak_log.py','tests/test_app_pressure.py','tests/test_attended_pressure.py','tests/test_production_service.py')
```

From the clean bench child only, preview the four **separate** campaigns.
These previews read local Git objects. Each must select the pinned Pressure
digest, version 2, CP2102 observation and a 600-second recovery reserve.
From HIL-6E.3b.1 onward, all four previews must also show
`candidate_waits_for_idle_status: true`. See the [framework audit](hil_6e3b1_audit.md).
Use a confirmed Pi address for any subsequent authorized work. The example
below is offline.

```powershell
$candidate = git rev-parse HEAD
foreach ($action in 'production-service','open-air','startup','sustained') {
    $option = "--$action-candidate"
    .\env\Scripts\python.exe -B tools\run_timed_safe_pilot.py $option $candidate --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --dry-run
}
```

## Bench sequence

No preview authorizes execution. Only after separate approval to publish
and use the shared checkout, follow the [Pi workflow](pi_development_workflow_plan.md#pressure-performance-capture).
Use the exact published child. Check status, sync, validation, lock exclusion
and CP2102 inventory before requesting each fresh grant. Preserve external
receipts, debug log, release SAFE and final status. Stop on incomplete
evidence or failed recovery. A review requires disposition before sign-off.

1. Start with [passive service](pi_development_workflow_plan.md#passive-production-checks)
   under motor inhibition. Require six complete sessions and no valve starts.
   Check the live image and released restoration before considering power.
2. Use a separately attended standard [2104](pi_development_workflow_plan.md#lab-18-attended-open-air-2104).
   Require 20 completed timers and a one-to-one match of the five retained
   records, three threshold counts and timing summaries against the independent
   reconstruction from all 20 MCU pulse results. Require both channels to
   advance during export. Record every span and compare the median with
   619,914 µs on matched trains. A single excursion prompts review.
3. Run [app startup](pi_development_workflow_plan.md#attended-app-pressure-checks)
   separately. Verify dry regulator transitions, the three summaries and
   matching counts for both status chunks. Short diagnostics suspend status.
4. Use a separate grant for one 200-pair sustained app command with normal
   status. Compare the mean adjacent interval with 30,852 µs. Preserve the
   host deadline and loss-of-link procedure. For independent edge validation,
   capture both valve start signals, align clocks explicitly and compare all
   400 starts, alternation, spacing, timer completion and threshold crossings.
   MCU summaries alone cannot validate electrical timing or delivered volume.

Keep the [M4.5D limits](tmc2208_production_reliability_plan.md#L540).
Minimum spacing is 25 ms adjacent and 50 ms per valve. Review rate loss over
5%, gaps over 75/110 ms, sample gaps over 15 ms active or 20 ms passive,
continuous regulation gaps over 6 ms, counter updates over 5 µs, critical
bodies over 25 µs and scans over 5 ms. Inspect all resource and latency
observations, including setup, export and equivalent repetitions. Require
at least 25% measured free stack per exercised task and investigate minimum
heap below 12,000 bytes. Unmeasured paths remain open. The check does not
assign a cause to a peak.

For offline rollback, retire the local candidate and revert the HIL-6E
tooling commit with its matching Production artifact. Retain the reliability
corrections. A source rollback does not recover hardware.
