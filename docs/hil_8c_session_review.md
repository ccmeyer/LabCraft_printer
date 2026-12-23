# HIL-8C | Offline checks for a two-test session

**Result.** The two simulated profiles passed. The Windows simulator is
the only implementation of the two-test path. The Pi still runs a
separate attended pressure campaign for each action. No new live grant,
combined workflow or reset authorization is available.

The [HIL-8A design](hil_8a_sessions.md) defines the intended handoff.
Use the [simulation commands](../tools/qualification/hil/rehearsals.md#two-test-sessions-in-simulation)
for local work. The [live procedure](pi_development_workflow_plan.md)
continues to govern the printer. The [original checks](hil_8a_session_checks.csv)
keep their IDs. The findings here apply to the synthetic owner only.

## Findings and changes

- A stop could arrive after the journal recorded consumption of the reset
  permission. The owner now checks the live claim and cancellation under
  the same database lock as the simulated pulse. A consumed claim stays
  spent even when the pulse is withheld.
- A copied SQLite journal could accept the same child token. Redemption
  now includes the resolved journal location. Completed records remain
  portable for read-only replay. A lookup returns only the original
  completed result for the exact claim.
- Worker heartbeats alone left gaps at handoffs. A separate simulated
  contact check spans setup, the worker, drain, reset, export and close.
  A gap of three seconds stops progress. Observer, checkout and boot checks
  protect child admission. This model exercises the timeout decision.
  Real Windows heartbeat delivery and the Pi clock still need integration.
- Two matching stale run IDs could defer detection until after a test.
  Entry now checks the expected synthetic SAFE run before issuing the
  next child permission. Replay also verifies run and request identities,
  transfer kinds, deadlines, ordering, distinct release boot and enough
  elapsed time to contain both recordings.
- A missing installation reply used to look like zero work if the fixture
  had no transfer count. A durable attempted request now triggers recovery
  review. If identity or standstill is uncertain the simulated owner retains
  custody. Recovery has an independent result even after an item fails.

## Coverage

The [interruption tests](../tests/test_hil_batch_safeguards.py) complement
the [original session tests](../tests/test_hil_batch.py). Existing
single-action guards still apply. The rows below describe offline results
and the relevant limit of that evidence.

| ID | Evidence and interpretation |
| --- | --- |
| S01 | Only two named profiles. Missing scope, changed operator, reordered recipes, live flags and additional commands are refused. The operator is synthetic. |
| S02 | Changed target, checkout, boot, store, protected state or image stops admission. Loss of target or protection blocks restoration. |
| S03 | The last full budget fits. One later tick fails. Wall time cannot extend the monotonic deadline. Keep 2,700 s including 600 s recovery. |
| S04 | One candidate only. Wrong readback and a stale matched SAFE and idle pair cannot open the first child. |
| S05 | Competing owner and standalone reset fail under the lock. A reported viewer conflict stops the batch. Existing launcher and updater exclusion tests remain separate. |
| S06 | Wrong worker, copied database, changed parent, old claim, revocation and expiry fence writes. |
| S07 | An unresolved slot cannot run twice. Reconciliation reads the original receipt by request and binding. |
| S08 | Recipe, command count, deadline and revision drift invalidate the permission. The existing app checks compare each outgoing frame with the independent list. |
| S09 | Missing ACK, incomplete goodbye, abort or stale pressure stops the pair. The single-action tests retain active pressure timeout and rejection coverage. |
| S10 | Simulated contact loss at seven phases and cancellation during a child prevent success and further work. Verified restoration can still complete. |
| S11 | Missing reader, changed port, wrong generation, joined logs, overflow and truncation fail. An incomplete log stays incomplete. |
| S12 | Unknown pressure, motion, switch, valve, clearance, fault or pending work stops handoff. Standstill is a separate fixture input. |
| S13 | Download and reset permissions are disjoint. A stop after consumption prevents the pulse. Lost reply and duplicate claims never issue another reset. |
| S14 | Missing idle, wrong stamp, crash, skipped, unchanged or wrapped boot disallows the second test. Existing entry checks reject stale targets and pair counts. |
| S15 | Work, recovery and overall verdicts remain distinct. Reviews, evidence loss, partial results and skipped members cannot produce a passing pair. |
| S16 | Lost restore reply, failed readback, failed SAFE, remaining child and protected-state drift retain custody. Repeating close returns the same disposition. |
| S17 | Refusal only. Repeats and a third slot are outside the fixed plan. |
| S18 | Refusal only. Warm continuation remains disabled. A separate arithmetic check on 96 archived samples does not validate physical continuity. |
| S19 | Replayed prior simulated pairs and checked seven historical single-action records. Mixed files, wrong versions and altered journal entries fail. |
| S20 | Two simulated transfers instead of four for two standalone round trips. Incomplete or impossibly short sessions are rejected. No measured hardware saving or operator wait estimate is available. |

## Verification record

The broad run passed 889 tests in 24 modules. After moving the last simulated
identity check ahead of the installation request, all 111 session tests
passed again, including 69 new cases. Both runs used `--runxfail` with
zero skips. The final session tests included 59 deliberately unsuccessful
runs. Of those, 36 verified recovery, 15 retained custody for reconciliation
and eight stopped before an attempt. Every unsuccessful run failed replay.

An independent read of the two earlier and two new simulated profiles
confirmed the claims, raw inputs, commands, fresh boots and single close.
All 140 historical input digests matched before and after checking the
seven [original campaigns](hil_6g_qualification.md). Their three passes,
three reviews and one failure stand. Eight adverse counter examples and
eight invalid timing comparisons were rejected in a separate offline check.

The combined Debug gate passed 615 host tests and the Production build.
Flash use was 330,352 B and linked RAM was 101,320 B. Four timestamp
digits changed from `63368596`. The three existing compiler warnings remain.
No firmware source, physical reset helper or live wrapper changed.

The external evidence on this workstation is in
`C:\Users\conar\LabCraft-verification\HIL-8C-63368596`. It includes the
initial failing probes, reruns, synthetic pair inputs, independent check
script, results and firmware log.

## Before any live demonstration

1. Review a separate, inhibited implementation using the existing timed
   wrapper and Pi owner. Bind the selected published source, firmware and
   release, operator, observed target, store, fixture and deadlines. Keep
   ordinary live pressure commands single-action until then. A simulator
   token or a previous operator reply has no authority.
2. Verify the physical reset-only path under continuous custody, a bounded
   read-only observer per boot, persistent stop and heartbeat behavior,
   physical clearance and independent status after verified restoration.
   The simulated reset label and provisional 340 s allowance cannot
   establish the actual reset signature or duration.
3. Seek fresh authorization for an inhibited pilot only after that review.
   Keep the C01 passive prerequisite and C02 diagnostic separate. Combining
   C03 and C04 requires joint fixture, timing and scope review. Keep M9D on
   hold. Retain the original C04 failure and review.
4. For a benefit claim compare two successful standalone actions against
   the same ordered pair on the same hardware, image, app, fixture and
   evidence criteria. Record prompts, waiting, transfer, reset, capture,
   work and recovery times through independent final status. Show failed
   attempts separately. Never count a skipped test as time saved.

Revert the HIL-8C commit including its same-build binary to restore HIL-8B.
Keep the external evidence. No machine rollback is needed.
