# M9B.2 recovery and timing review

**Review requested before integration.** Application commit `85f21fa3`
on `d9442939` closes the reproduced B08 storage gap offline. Keep B08
acceptance open. Three independent expectations still require a joint
decision. The only production edit is in
[Machine_FreeRTOS.py](../FreeRTOS-interface/Machine_FreeRTOS.py).
No controller, protocol, file format or shared tooling changes.

## Decision for the operator workflow

Recommend keeping **the same application and original experiment open**
until the machine completes recovery and the held result is released for
review. Allow ordinary recovery to supply the required evidence. If that
has no later command, the operator can use orderly Disconnect and reconnect
in the same application on the original controller and port. Do not send
a movement, valve command or extra work to force a decision.

After release the existing identity, homing, rack, idle and approval checks
still apply. A clean six of ten can be declined without a change, or
approved once with four remaining at the same calibration. Reopening
**after** release preserves this choice. Approval never starts dispensing.

A crash, lost connection, failed write or changed experiment **before**
release can strand even a genuine partial. The operator must keep the
plate on hold and preserve its entire folder and incident records. A new
app cannot distinguish a clean partial from one contradicted while
storage was unavailable. Never infer six, offer ten again or edit the
checkpoint. See the [recovery instructions](execution_plan_v1.md#resume-checkpoint-schema).

Review this loss of automatic recoverability and the proposed UI guidance
before qualification. Recommend a visible waiting state and a warning
before closing the experiment or exiting with live evidence. A later
restart should distinguish a hold requiring investigation from a result
awaiting approval. This patch retains the existing uncertain-checkpoint
screen. There is no override or new operator control.

## Release conditions

[The controller's receipt snapshot](../firmware/Core/Src/Orchestrator.cpp#L1441)
matches the current session and last **accepted** sequence. Clear can
retire that sequence while status continues to carry its receipt.
GOODBYE alone also leaves the old session insufficiently distinguished.
Even many identical idle reports at the original sequence cannot close it.

The existing [checkpoint writer](../FreeRTOS-interface/Model.py#L15934)
persists the observation, then the paired result under `uncertain`. The
earlier observation also blocks review if the second write fails. Only the
live callback for that held document can make the third replacement that
permits review. The app defers it until one of two proofs is complete.

| Path | Required evidence |
| --- | --- |
| Same session after Clear | An actually transmitted, higher, non-dispense command. A matching accepted or duplicate queue ACK stamped after send on this reader. A later status in the same session showing accepted, current, completed and retired all at that exact sequence, depth zero, no dispense result and no pause. A synthetic WAIT is used only by the tests. |
| Same app, new session | Clean old reader on the original port. Matched BYE_ACK then BYE_DONE at the requested control sequence with no trailing backlog. A new reader on the same port, a different nonzero nonce, matched HELLO_ACK, negotiated capabilities and synchronized zero-counter idle with no old receipt. |

Both require an idle, healthy transport without a pending gap, fault,
undelivered frames or buffered tail. The app rechecks the original
checkpoint identity. While waiting it blocks queued and direct combined,
print-only and refuel-only dispenses. Contradictions withdraw the result,
including during shutdown and reconnection. A failed release pauses
transport and cannot be retried by another idle callback.

This relies on ordered delivery and the current controller's receipt
selection. Verify those boundaries on the actual candidate. A port name
alone cannot identify a swapped board. Arbitrary historical replay after
a proven transition lies outside that guarantee. Old files already made
reviewable by an earlier version cannot retroactively establish which
receipts arrived. Keep known suspect plates quarantined across upgrades
and rollbacks.

## Offline reproduction

The 25 local suites on `85f21fa3` passed **723 tests** with nine existing
Qt deprecation warnings. A focused nine-suite run on the same code before
commit passed 431. Counts overlap. Both used `--runxfail`, with no skips.
The checkout uses the independent Windows environment and disposable data.
The archived `expanded-run.json` lists all suites for the worktree runner.

On `d9442939` the three targeted probes exposed review after a clean six
followed by seven or ten with unavailable storage, and after repeated idle
at the original sequence. The [new tests](../tests/test_recovery_reader_boundaries.py)
use a stamped serial reader, a real two-well checkpoint and mock hardware.

- With checkpoint writes failing after six, the later contradictory
  receipt stops transport. There is only the original transmit, no
  credit, no review and no remainder. A separate child exits abruptly
  after six then ten without Qt cleanup. Two fresh opens find the same
  held six. The controller cannot present approval and the model refuses
  runtime activation before another well can be dispatched.
- A real third file replacement injected to fail during verified release
  leaves the hold unchanged. Repeated idle and disconnect do not retry it.
  Healthy storage preserves disputes. The original ten then six, duplicate
  and other-session controls remain covered.
- All 41 cancellation boundaries are checked before and after advancing.
  Unpaired counts stay blocked. Both valid paths retain explicit review.
  Missing, stale and mismatched ACKs, timeout, busy or incomplete status,
  changed port, same nonce, unread bytes, queued conflicts, failed delivery
  and contradictions during shutdown or after HELLO cannot prove release.

## Independent checks

Unmodified recovery suites, tools and inventory from `86d7c4c1` ran with
`--runxfail` in a disposable export of the app and Core from the exact
tree of `85f21fa3`. **72 passed, three failed**. The failures are all in
`tests/test_hil_recovery_boundaries.py`. Leave these visible until the
HIL owner reviews the following changes to the independent tests.

| Existing assertion | Replacement for review |
| --- | --- |
| `test_restart_across_partial_checkpoint_replacements[release]` expects replacement three on local disconnect. | Verify two writes and held reopening there. Supply an actual transition, fail the third replacement and prove it is never retried. |
| The same test's `[clean]` expects three writes without a handshake. | Check the hold first, drive a verified transition, then require exactly three writes, a successful reopen and one explicit decision. |
| `test_clear_must_drain_reader_before_releasing_a_partial[matching]` expects review at the original sequence. | Require drain and continued hold, then release only on the verified transition. Keep the contradictory case blocked. |

Retain the existing failure injections and require an unmasked rerun on
the agreed tree before acceptance. No shared test was edited or skipped.

## Dispatch latency

The independent `test_checkpoint_work_through_following_dispatch` measured
from the first stamped callback through the following mock dispatch,
including test callbacks and file reads. Six Windows batches ran in
forward then reverse revision order, with 12 observations per revision
and input. All 72 credited once, with five saves and one following send.
The table uses the final application tree. Times are milliseconds.

| Revision | Single median (range) | Duplicate median (range) | Median total of five saves, single / duplicate |
| --- | ---: | ---: | ---: |
| Before M9B.1 · `7c51c0f7` | 34.39 (31.09–41.97) | 35.78 (29.88–49.96) | 6.03 / 6.01 |
| M9B.1 · `82b07e03` | 33.87 (28.86–42.80) | 32.20 (28.46–44.03) | 6.12 / 5.90 |
| M9B.2 · `85f21fa3` | 32.49 (29.40–42.10) | 32.44 (27.96–52.25) | 5.65 / 5.65 |

In-process probes on the final code measured median total reader readiness
checks of 0.145 / 0.156 ms and drain checks of 0.017 / 0.019 ms. Capturing
the authoritative files took 12.92 / 12.91 ms. The active checkpoint
writer took 16.92 / 16.59 ms including nested work. These intervals overlap.
Do not add them. The release callback did not run for successful pairs.
An earlier preview before extending the manual dispense guard measured
32.65 / 34.28 ms. The distributions overlap and the direction varies
across inputs. Retain the 52.25 ms maximum and raw observations. No
consistent incremental penalty or Pi deadline follows from these samples.

In a separate reader test the first bounded read left 68 bytes of the
second status in the decoder. A controlled delay before the next read
isolated waiting for more data. Eight runs per delay interleaved in both
directions produced these medians. This fixture has different callbacks.

| Injected delay | Observed wait | First feed through next send | Second feed through next send |
| ---: | ---: | ---: | ---: |
| 0 ms | 0.02 ms | 26.46 ms | 20.81 ms |
| 5 ms | 5.28 ms | 33.59 ms | 22.12 ms |
| 25 ms | 25.43 ms | 51.75 ms | 20.44 ms |

The first read withheld credit and dispatch in every run. The matching
continuation allowed one credit and one following send. Keep receipt and
file verification unchanged. Apply the [existing hardware gates](m9_qualification_plan.md#acceptance-gates-for-the-matrix)
on matched traffic. Measure physical workload, receipt arrival, backlog,
durable credit, next transmit and UI timing separately. A Python callback
duration cannot be compared to the MCU dispatch limit. Retain the 4.5D
repeat rule and the greater-than-5% confirmed rate-loss gate.

## M9C evidence review

Read-only review of local archives under `LabCraft-verification`. Both
identify bench `f2e06f8d`, Pressure v2 stamp Dec 19 2026 20:17:16, image
`147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79`.
Each records 30/30 candidate SAFE and 30/30 restored SAFE with the same
released v1.3.1 digest. No evidence here qualifies the changed app.

| Archive and boot | Independent checks and scope |
| --- | --- |
| HIL-6E.3a · 144 · `0b358d73-551c-45d8-8a3a-05ba236d67f2` | 20/20 recorded hashes matched. Six summaries, zero starts and four service checks including explicit 1049 refusal. Owner accepted C01 for this image. First SAFE print gap 11.000 ms and dispatch 1.384 ms. Retain original .3 alerts of 22.858 and 13.245 ms. |
| HIL-6E.3b · 148 · `1ff11347-ff59-46dd-925f-3d25c5a1cd7d` | 9/9 recorded hashes matched. Three summaries, 24/24 FULL. Active 2104 evidence accepted for C02 only. First SAFE print gap 22.852 ms and dispatch 13.240 ms exceed the 20 and 12 ms review thresholds. The overall recorded disposition remains **review**. |

For .3b run `3159906080`, trace selector 2149 records 20 alternating
starts and 20 completions. Recomputed 19 adjacent intervals of
25.225–53.371 ms, nine print intervals of 52.744–80.000 ms and nine
refuel intervals of 51.960–101.294 ms. All five retained peak records
match the raw ordinals, starts and gaps, with zero exceedances in each
window. The span was 626.562 ms against 619.914 ms reference, a 1.061%
rate loss. Both sensors advanced by 94 samples during export.

Startup causality is open. The HIL owner is centralizing synchronization
before .3c startup and .3d sustained dispensing. Retain both SAFE timing
reviews, all repeat rules, C05 electrical verification and final candidate
selection. This review confers no additional execution authority.

## Evidence and rollback

Windows evidence is in `C:\Users\conar\LabCraft-verification\LAB-113-M9B2-85f21fa3`.
The 56-file manifest `sha256.json` was verified after copying. Its SHA-256
is `da3a30e378971fd229c768267db5ab98e110fdd08d5f743fd56d29aec32b8c64`.
Use `verification.json` for run identities, `finalsamples.json` and
`split-samples.json` for the final timings and `m9c.json` for the archive
cross-check. The original bench receipts remain with the HIL owner.

To roll back locally, revert the M9B.2 documentation commit and then
`85f21fa3`. This reopens the original exposure. Keep all held plates and
incident evidence isolated. Never downgrade to release a partial. No
hardware, firmware restoration, merge or release change is involved.
