# HIL-6E.3b.1 | Shared startup and framework audit

## What a test author owns

For a case that uses an existing adapter, write a finite sequence and separate
checks in [cases.py](../tools/qualification/hil/cases.py). Declare the fixture,
revision and required observations. Use the existing [plan builder](../tools/qualification/hil/plans.py)
for commands and timeouts. The [session owner](../tools/pi_hil_session.py)
and its supervisor own access to the printer, the initial handshake, shutdown
and recovery. A recipe must never open a serial port, sleep to guess readiness,
choose an image, grant itself a permit or retry failed work.

Two application recipes have attended adapters today. A new recipe can run
offline first. A new live action still needs a reviewed fixture, bounded work,
independent command checks, admission and recovery tests. Eligible actions
in the app pressure catalog inherit the startup profile. A new transport or
firmware status layout needs its own compatibility review.

## Session startup versus the workload

The common sequence for the four Pressure v2 campaigns is preflight, exclusive
ownership, debug capture, exact candidate flash, initial plain SAFE, the
approved workload, teardown, verified release restoration and final status.
Each campaign has its own approval. Only the first candidate SAFE waits for
a post-HELLO idle queue status. The app's connection and regulator startup
are separate operations under test.

| Campaign | What happens after initial SAFE | Recorder generations on a single run |
| --- | --- | --- |
| Passive service | Four selector checks and a same-image SAFE witness with motor power inhibited | Initial SAFE, four checks, witness |
| Standard 2104 | SAFE selector probe, then one admitted FULL train with idle trace export | Initial SAFE, probe, train including export |
| App startup | Real controller commands including dry regulator transitions, shutdown and a SAFE witness | Initial SAFE, app session, witness |
| App sustained | One 200-pair app command with normal status, shutdown and a SAFE witness | Initial SAFE, app session, witness |

The released image has a separate SAFE validation. It contributes no candidate
recorder generation. A multi-train 2104 grant adds one probe and one train per
additional repetition on the same image. No extra initial SAFE is inserted.

## What changed here

- [The shared contract](../tools/hil_pilot_contract.py) selects the recorder
  and idle wait by approved action and exact image. A version number alone
  cannot enable the wait. Both offline previews and execution use that policy.
  The 600-second pilot recovery reserve has one definition for expiry,
  admission and previews.
- [The Pi supervisor](../tools/pi_development_firmware.py) recomputes the
  profile from the staged bytes. It clears inherited collector flags and
  permits before issuing the appropriate ones. The wait is confined to
  candidate-1. A bad or missing check refuses the workload. The supervisor
  retains responsibility for recovery after a candidate flash.
- [The collector](../tools/run_selftest.py) keeps the validated frame-boundary
  reads and one-second deadline from HIL-6E.3a. The existing
  `passive_startup_status` and `passive_startup` fields describe this
  non-actuating exchange even when powered work follows.
- [The timed runner](../tools/run_timed_safe_pilot.py) and
  [app replay](../tools/qualification/hil/evidence.py) share the v2
  restoration checks. The Pi, Windows wrapper, timed assessment and v2 app
  replay require the initial SAFE receipt to agree with the collector and
  workload run IDs. Archived app replay also compares the saved timing
  details. Later witnesses cannot supply this proof.

## Remaining opportunities

Priority reflects the risk of inconsistent behavior when adding a new case.
The items below are recommendations. No new hardware action is enabled.

| Priority | Finding and evidence | Recommended change and verification |
| --- | --- | --- |
| 1 | Campaign setup still branches in the [timed CLI](../tools/run_timed_safe_pilot.py) and [supervisor](../tools/pi_development_firmware.py). Each maps options to action names, evidence keys, fixtures and previews. The two app cases already use a shared [trial](../tools/qualification/hil/attended.py). | Use a fixed Python catalog for action, option, report key, required signals, and approved adapter. Derive preview and host routing from it. Require a parity test for every entry, including mixed options, wrong image and unknown action. Keep independent Pi authorization and image verification. |
| 1 | [App evidence](../tools/qualification/hil/evidence.py) has an offline replay entry point. Passive service and short 2104 still require the timed runner or separate review code to assemble the original receipts, log and checks. The [train verifier](../tools/run_timed_safe_pilot.py) also writes a trace during validation. | Extract pure readers for the common session envelope and workload-specific reports. Have live collection save the bytes once and offline replay consume them without writes. Test mismatched transaction, image, release, run IDs, truncated capture and duplicate inputs. Version the startup requirement explicitly for historical evidence. Preserve original verdicts. |
| 1 | [Activation and preflight](pi_development_workflow_plan.md) require the same status, sync, validation, adapter inventory and lock trial before the grant. The timed command repeats live checks under the grant. | Offer a reusable preflight command with no execute path, an external receipt and a clear list of blockers. Test refusal on stale state, missing CP2102 or a lock conflict. A saved receipt must never replace the live recheck or grant. |
| 2 | [App screening](../tools/qualification/hil/replay.py) and [diagnostic screening](../tools/qualification/hil/peaks.py) repeat active sensor, regulation, gap and measurement-cost limits. Dispatch, ACK, status and throughput criteria intentionally differ. | Define a versioned budget table with common values and explicit per-mode overrides. Test below, equal and above every threshold. Keep mandatory minimum spacing, counts, freshness and failure rules independent of review thresholds. |
| 2 | [The recorder reader](../tools/pressure_performance_log.py) validates a numbered log, then [train comparison](../tools/qualification/hil/assessment.py) parses some text again for hold counts and histogram bins. | Expose those validated fields from the reader. Preserve the original digest and compare old and new results on archived captures, including malformed or partial repetitions. |
| 2 | [Failure extraction](../tools/pressure_cadence_report.py) recognizes reduced-home evidence. The staged limit profile uses different markers and the [timed runner](../tools/run_timed_safe_pilot.py) saves a special failure artifact only on the reduced path. | Share read-only failure capture, then dispatch to separate strict decoders for reduced home and staged limits. Reject wrong port, profile or grant. Retain raw evidence even when undecodable. No automatic retry. |
| 3 | [Receipt recovery tests](hil_5_recovery.md) need the original UART burst boundaries as well as decoded frames. R3-R5 concern the application's reader, callbacks, disk state and next transmission. | Reuse a raw-byte replay fixture and event timeline across recovery cases. Exercise fragmentation, repeated receipts, late contradictions and reopening. Keep the application decision logic independent of the HIL oracle. Coordinate with the reliability owner before integration. |

### What must remain independent

- Keep the application command allowlist in [app_pressure_report.py](../tools/qualification/app_pressure_report.py)
  independent of the recipe. Generating both from the same steps would hide
  an erroneous command.
- Keep [service selectors](../tools/qualification/production_service.py),
  [direct UART probes](../tools/attended_pressure.py) and
  [real app connections](../tools/qualification/app_mcu_session.py) distinct.
  They exercise different interfaces, stop rules and fixture permissions.
  Never import the HIL idle wait into normal application startup to mask a
  production symptom.
- Preserve independent restoration proof, controller measurements and any
  future electrical observations. Equal software counts cannot establish
  physical edges, valve motion or liquid delivery.

## Evidence and limitations

The accepted passive repeat waited 84.932 ms for idle status. The original
2104 session used the earlier handshake and measured a 22.852 ms print gap
and 13.240 ms dispatch in its first SAFE. The owner accepted its active
results and kept those flags open. It cannot demonstrate the new wait.
Keep the original review. The timing comparison does not identify a cause.

Run the [offline and attended verification plan](hil_6e_verification.md).
This change does not requalify hardware. At the next separately approved
campaign, check the exact image, unique startup receipt, both first-SAFE
timings, complete workload, recorder generations and release proof. Review
any excursion under the original limits before sign-off. Use the historical
collector to interpret old evidence where necessary. Never manufacture a
missing wait or silently reclassify a prior run.

For source rollback, revert this milestone in the integration branch.
The previous bench revision `f2e06f8d` retains the passive-only wait. Any
subsequent bench work needs its own verified revision and grant. A source
rollback cannot restore a printer.
