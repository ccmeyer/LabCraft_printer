# HIL-5D | M9 qualification matrix

**The Python comparisons are ready for candidate testing. Recovery sign-off
is blocked.** The app can still credit an unproven count after conflicting
results. See the [reliability handoff](hil_5_recovery.md). The three HIL-4
timing peaks also remain under review. Neither issue is closed by a successful
offline run.

Local merge `5d7a85f0` combines HIL-5C `20abf516`, M7B `08801379` and M8
`fc8c9b5c`. This work adds no live recipe, device command or firmware logic.
Only the existing startup and sustained pressure recipes have an attended
route in this framework. The pressure cycle remains simulation-only.

## What the exports can prove

The [integration tests](../tests/test_hil_integration.py) dispatch a tracked
ten-pair request through the application queue with a simulated serial peer.
They trigger the loss handler, wait for the recorder, read the redacted ZIP
and open the temporary experiment in a fresh model. Exporting recovery JSON
must preserve the three saved experiment files. The [checks](../tools/qualification/hil/integration.py)
use the original dispatch, wire bytes, observed sends and credit callbacks
as a separate reference. Comparing two app exports alone could miss a shared
mistake.

| Wire evidence for the first well | M7B recovery after restart | M8 primary incident |
| --- | --- | --- |
| Six complete pairs, cancelled at a boundary | Zero credited. Review may leave four. Only explicit review commits six. | Same four counters, phase, reason and command |
| Seventh print start unverified | Uncertain, no suggested count | Seven print starts, six print completions |
| Between valves | Uncertain, no suggested count | Six print completions, five refuel starts |
| Sixth refuel completion unverified | Uncertain, no suggested count | Six refuel starts, five refuel completions |
| No receipt | Uncertain, no suggested count | Missing receipt flagged, no invented counters |
| Contradictory 10 and 6 | **Defect.** The export offers review and predicts zero remaining. HIL rejects the comparison. | A single snapshot cannot resolve two contradictory receipts. |

Match the experiment session and plan revision separately from the MCU
session and command number. Match the recorder session, reader generation
and unique primary snapshot to the observed disconnect. Check the redacted
references for plan, intent, well, stock, head and calibration. Missing
identity stays unknown. Preserve the original observations. No report
authorizes motion or proves liquid delivery.

## Coverage by scenario

The [reliability plan](tmc2208_production_reliability_plan.md#qualification-matrix)
defines the required results. **Python** means an offline check is available.
**MCU** means keep local measurement, protection or fault injection.
**Bench** requires fresh attended candidate evidence. **Measurement** marks
a gap in the available diagnostics. These categories can overlap.

| Scenario | Where to verify | Available evidence | Still required |
| --- | --- | --- | --- |
| Pressure recovery delays either half of a pair | MCU + measurement | Python checks minimum spacing, order and counts from the pressure recorder. Timer cancellation stays in firmware host tests. | Link the preceding readiness waits and sample ages to each peak. Keep fresh pressure, idle checks and no catch-up on the MCU. |
| Healthy sustained array with repeated automatic homes | Bench + measurement | The 200-pair open-air recipe and [replay](../tools/qualification/hil/replay.py) exercise ordinary status traffic. | Collect extended automatic homes on both channels under representative load. Correlate starts, returns, travel, pressure, progress and timing. An open-air train cannot qualify loaded heads. |
| Full print return after a software trigger and each regulator's extent-triggered return | MCU + bench | Retain the [staged automatic-home procedure](pi_development_workflow_plan.md#staged-automatic-home). The earlier print trial stopped after 40 reverse steps. | Validate vent and return diagnostics offline first. For 1B.3B print and each independent 1B.3C extent path, witness trigger, pause, vent, reversal, release, fresh recovery and three resumed pulses. |
| Editable copy and untouched reagent calibration | Python | [Application recovery](../tests/test_calibration_application_recovery.py), [two-stock](../tests/test_execution_two_stock_workflow.py) and [fill](../tests/test_execution_fill_workflow.py) fixtures exercise saved calibrations. | Check one application per selection, reload, stale contexts and preservation on error. Verify the operator workflow on the candidate. |
| Switch stays asserted or motion never starts | MCU + Python | Inject switch and motion failures offline. Check [regulator recovery](../tests/test_regulator_motion_recovery.py) and array containment. | Keep bounds, fault latching and stop local. Confirm the channel and phase, no next dispense and bounded stop. Use normal reversals for physical checks. |
| Fresh but flat, stale, wrong-way or slow pressure | MCU + bench | Use M4 synthetic traces to distinguish no progress, bad direction, freshness and slow control. | Keep detection and containment on the MCU. Capture representative response and stable readiness before deliberate resume. |
| Stack-intensive errors, vacuum and concurrent control | MCU + bench | Startup and dry vacuum have an attended recipe. Use the M4.5D limits for stack, control timing and throughput. | Measure the exercised paths including concurrent faults offline and active task margins on target. Require at least 25% measured free stack per exercised task. |
| Six of ten paired pulses complete, no seventh starts | Python + blocker | The [tracked array](../tests/test_hil_tracked_array.py) and [export checks](../tests/test_hil_integration.py) verify six paired completions, one review and four remaining. | Resolve contradictory receipts before accepting recovery. Confirm the original binding and no automatic retry across restart. |
| Six print pulses, five refuel pulses | Python + MCU | Replay the between-valves phase. Preserve six print and five refuel completions across loss and export. | Keep timer and cancellation witnesses on the MCU. No review or suggested reprint while the pair is unresolved. |
| Seventh pulse in flight, lost result or uncertain pre-reset state | Python + MCU | Replay an unverified print start, unverified refuel and missing result. Reject a fabricated receipt even with matching identifiers. | Preserve the known prefix and uncertainty. Require fresh device evidence for any claim about completion across reset. |
| Two-well lookahead across a cancellation | Python | Verify one tracked dispatch at a time, no second send on fault and one credit on duplicates. [Recovery workflow](../tests/test_execution_recovery_workflow.py) covers two uncertain pending intents. | Exercise pause, clear and deliberate resume on the combined candidate. Check the last credited well and every pending intent. Never assume two simultaneous hardware dispatches. |
| Refilled head, changed calibration or suspect delivery | Python + bench | Check review and replacement across restart and export. Six prior pairs at 10 nL retain a 60 nL estimate. Two at 20 nL remain toward 100 nL. | Keep the suspect flag, original head, calibration and decision. Compare with independent physical observations for the loaded fixture. |
| Long history lookup, startup report, reconnect and two link losses | Python + bench | [M8 incidents](../tests/test_incident_evidence.py), [reader](../tests/test_mcu_reader_liveness.py) and [lookup](../tests/test_stream_history_responsiveness.py) tests cover history and stalled traffic. | Measure lookup under Pi traffic. Compare reader generations, raw and valid frame ages, UI lag, boot history and each primary snapshot. A reconnect alone cannot establish reboot. |
| Aborted source and editable draft | Python + bench | [Copy isolation](../tests/test_editable_copy_isolation.py) and the aborted tracked run keep the original progress and review history separate. | Review the read-only source and independent draft with the operator. Verify that a copy cannot continue the source run. |
| Upgrade, incompatible pairing or interrupted rollback | M10 | Keep the [release process](release_process.md) separate. | Run isolated upgrade, compatibility, interruption and rollback fixtures against the actual package. Verify device data, history, refusal and recovery. |

## Timing decision

Replaying the two original HIL-4 archives reproduced the startup pass and
the sustained review. The maximum adjacent gap was 94.981 ms against a
75 ms review limit. Print and refuel maxima were 121 and 125 ms against
110 ms. Keep the 25 ms adjacent and 50 ms same-valve minima, 200 starts
per valve, 399 alternating gaps, 199 gaps per valve, complete progress
and 30 s host limit for this recipe. Apply the full M4.5D criteria.

M8 identifies the command during a loss. It has no per-start record linking
one long gap to the preceding pressure checks. Evaluate the [HIL-5C peak
proposal](hil_5_diagnostics.md#smallest-useful-instrumentation-experiment)
against an independent trace under normal status traffic before assigning a
cause. The short 2104 capture has different traffic. Keep existing firmware
tests and all 30 SAFE results.

## Before M9 acceptance

1. Integrate the reliability correction in a separate change. Exercise the
   [strict reproducer](hil_5_recovery.md#reproduce) without the expected
   failure, check recovery and export across restart, then retire the marker.
   Record the timing disposition and repeat affected cases after changes.
2. Freeze the combined candidate. Record the app revision, actual firmware
   image digest and profile, fixture, reference, limits, trial counts and
   exceptions. Run the focused tests and firmware gate. Keep qualification
   images separate from the release binary.
3. Follow the [Pi workflow](pi_development_workflow_plan.md) for a published
   exact revision, isolated data, Status, Sync and Validate. Use fresh
   operator authority and preflight for each attended campaign. Simulate
   harmful faults only. Record physical observations separately and compare
   them with saved progress and export history.
4. Preserve evidence externally and verify released restoration, SAFE 30/30,
   final read-only status and process cleanup. If restoration fails, keep
   both apps closed. Obtain owner disposition before accepting exceptions.

For local rollback revert the HIL-5D checks and same-build binary together.
The M7B/M8 merge is separate. Reverting the checks requires no device action.
