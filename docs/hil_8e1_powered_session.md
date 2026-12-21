# HIL-8E.1 | From the inhibited demonstration to a powered session

**Decision.** Proceed to offline implementation and interruption tests (HIL-8E.2).
Keep powered batching closed. One grant could cover the two fixed app tests if
the same fixture works throughout, the first test proves a safe handoff and
the complete plan fits the time limits. Otherwise retain separate campaigns.
The [operating procedure](pi_development_workflow_plan.md) is unchanged.
This review authorizes no publication, admission, flash, reset or machine work.

[HIL-8E.2](hil_8e2_simulation.md) implements the offline profile and closes
the generic image filter gap described below. Live admission stays closed.

## What the demonstration proved

Replayed LC-001 session `efe21b0e-583f-447a-922c-8416b9814e8e` with its
original verifier at `5e9a4f89`. The only changes above `7d0bfafc` were the
inhibited image at `3555f064` and its one-line parent pin. The staging and run
manifests each verified 23 files. Preserve that verifier for the original receipts.

- The two read-only samples agreed on software watchdog start (`WDG_SW=1`)
  before installation. The prior released boot was 172. Candidate boots 173
  and 174 both reported pin reset. Exactly one application reset separated
  the suites. The prior sticky count stayed at 172. No new crash or recovery.
- Both suites passed 1054, 2210, 2090 and the expected rejection of 1049.
  All four candidate SAFE reports passed 30/30 with an armed watchdog and
  4/4 tasks live. Two CP2102 captures each covered six generations with
  zero starts. Maximum print / refuel sample gaps and dispatch delays were
  14.001 / 13.691 / 1.383 ms and 13.000 / 13.001 / 1.385 ms. No review flag.
- One attended grant, no attendance gap, one installation and one restoration.
  Release SAFE passed 30/30. Independent final Status confirmed released
  state revision 732, normal access and unchanged protected data.

The command took **195.076 s**. Candidate and release DFU took 59.320 and
61.830 s. The 49.434 s between stages includes work beyond the reset.
This proves the [inhibited sequence](hil_8d1_inhibited_pair.md) on this board.
Powered handoff, actual watchdog expiry, cold boot, software reset and formal
C01 remain open. For [S20](hil_8a_session_checks.csv), two transfers instead
of four is a design comparison. Measure matched standalone and paired runs
from initial to final Status, including prompts, waiting, captures, reset,
work and recovery. Report failures separately. No measured saving yet.

## Frozen build for review

**Historical build.** The image below predates the vacuum and regulator
home fixes. Keep its reservation for replay. Use the
[HIL-8E.3b.1 build record](hil_8e3b1_integration.md) for the next review.

Select the integrated M9C.6 code with the HIL recorder and enlarged main
stack. Preserve the inhibited-only reservation by building a separate Debug
Pressure v3 image once. Use these exact bytes for any future C01 through C04
proposal. A rebuild with a different timestamp requires a new review.

| Identity | Value |
| --- | --- |
| Integration source | `7d0bfafcf5f3e693c98cc3d7ec7cc3f209894c4f` |
| App tree / firmware Core tree | `1db122a2ee56e2254cc8dc344f3d490005cdb517` / `c531964686c63c409a524fa1641a04cec34291e5` |
| Proposed Pressure v3 | `Dec 20 2026 20:05:35`, SHA-256 `98add47a9cb75a89155df721acc362e3ee2f2c4a71beb5ed35c8f34c196103a0` |
| HIL-8D.2h inhibited only | `Dec 20 2026 19:05:21`, SHA-256 `27a1ea7689bae197589112429aa39faaa718d27e3d7d5a0f4ec118ea49e13e25` |
| Unchanged tracked Production | SHA-256 `5a25a6e5c226ac3b5599092e4eae6c24f666924d55cee7971d2331d652ec61fd` |
| Restore v1.3.1 | `7349a5492f096c2537ecc07a632016c1b625fbb9`, SHA-256 `ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45` |

The proposed image matched the ELF extraction and differed from the tested
image in four timestamp digits only. Ordinary 2104 timer and v3 markers
matched. Flash used 343,504 of 393,216 bytes. Linked RAM used 104,072 of
131,072 bytes including a 2,048-byte main stack. All 18 modeled task paths
matched HIL-8D.2d. Minimum margin was 160 bytes for MotorInit after 208 bytes
of context. Dynamic frames, indirect calls and live high-water marks still
need separate assessment. The diagnostic build earns no Production credit.

**Keep the image outside Git.** The current C01, C02, C03 and C04 filters
each refused it. The generic SAFE image filter accepted the bytes alone.
That filter cannot grant a session. Before staging, reserve the digest
across both hosts and deny all uses except the reviewed action, fixture,
source, parent, build stamp and plan combinations. Test generic SAFE,
development, app, repeat, staged, reduced-home and cross-profile substitutions.
Keep the previous reservations, historical replay rules and empty integration
pin. Do not globally enable the recorder digest. Review the final host diff
and pin a clean bench revision separately after HIL-8E.2.

## Qualification order

The reliability proposal at `f04a8a54:docs/m9c1_candidate_review.md` calls
for four separately granted and restored sessions. Only the last two are
candidates for a joint amendment. Require owner and reliability review of
the fixture, work limits and replacement for the intermediate restoration
before using a pair. Keep M9D qualification on hold.

| Gate | Required result before proceeding |
| --- | --- |
| HIL-8E.3 C01 | Separate inhibited grant. Candidate SAFE, 1054 sampling, 2210 ambient, 2090 shared driver configuration, exact 1049 refusal, same-boot SAFE. Six generations, zero starts. Review raw service results and verified release restoration. |
| HIL-8E.3 C02 | Separate powered open-air grant. Candidate SAFE, non-actuating 2149 probe, one scoped 2149 FULL with 2104 trace. Three generations, 24/24, ten alternating pairs, 20 timers, 19 adjacent gaps, nine per valve, five peaks matched to trace. Review results and verified restoration. |
| HIL-8E.4 C03 then C04 | Only after both predecessors pass on the same candidate. One fixed order, one candidate install, one application reset between tests and one release restoration if approved. No warm continuation, extra train, retry, third item or edits during the session. |

At each installation retain the [watchdog and reset checks](hil_8d1_inhibited_pair.md#hil-8d2c-startup-and-watchdog-checks)
and [two option reads](hil_8d1_inhibited_pair.md#watchdog-option-before-physical-use).
Match prior released evidence, pinned readback, 1006, live stamp, boot cause,
1041 history and 1042 health. For each fresh candidate boot use the shared
first-SAFE idle check after HELLO_ACK within 1 s, with raw plain status,
run and predecessor binding. Require SAFE 30/30. Keep ordinary app HELLO,
probe, closing witness and released SAFE distinct from first startup.

## Proposed scope of one powered grant

**Fixture.** Require one operator at LC-001 through restoration. Confirm
the sole Octopus on USB 3-1, unchanged wiring, both sensors and CP2102,
no heads or reagent, empty gripper, ambient pressure, released switches
and clear syringe travel. Both outlets must stay open to air and the dry
refuel path must permit -1 psi without intervention. Require safe venting
and reset with drives powered. Close competing apps and viewers. Enable
drives only after preflight and clearance. Keep a visible stop control
and E-stop in reach. Loss of contact can leave a command running.
If the setup needs any change, split the campaigns.

Use [attended.select](../tools/qualification/hil/attended.py) and the
[independent UART allowlist](../tools/qualification/app_pressure_report.py).
Freeze both recipe and check revisions at 1. The sums below exclude
connection, initial observation, shutdown, SAFE and evidence handling.

| App test | Stages / commands / sum of step limits | Plan SHA-256 |
| --- | --- | --- |
| C03 startup | 11 / 15 / 213 s | `580a74f615e576beb1396fa7fde3c2207e64c97304b27213f2c017cda698f9d2` |
| C04 sustained | 6 / 10 / 114 s | `d08b6c7ce082e6998cc5243d12750fa3ecedca08178c2b92aecc15ed4ed91ee6` |

- **C03** Home both to 250, enable, set 1.0/0.5 psi individually, stop,
  preset print to 0.75 and restart. Maintain print while entering dry vacuum
  once (refuel positioning 20,000 at 5,000), return to ambient, exit to
  +0.5 and stop. Include internal homing and vent travel. Zero pulse starts.
- **C04** Start fresh, home both, preset 1.0/0.5 psi before enabling,
  set widths 1,300/3,000 us and issue `DISPENSE(200,20,0)` once. Keep the
  30 s host deadline. It cannot stop the MCU on link loss. Require monotone
  intermediate progress, 200 complete / zero remaining, 200 starts per
  valve, 400 completed timers, all 399 adjacent gaps at least 25 ms and
  199 per valve at least 50 ms. Retain all five peak slots and counts.

### What must be true before resetting

All three archived app runs passed UART replay. Removing BYE_DONE failed.
Replacing the final stop pressures with ambient values also passed.
C03 actually reported 2,291/2,057 counts just before shutdown. The close
events contain only GOODBYE, BYE_ACK and BYE_DONE.
[Shutdown](../firmware/Core/Src/Orchestrator.cpp) commands a vent, waits
500 ms and commands closure. A completed exchange cannot establish actual
pressure or mechanical standstill. The [simulated boundary](../tools/qualification/hil/batch_evidence.py)
supplies those conditions as inputs.

1. Require full retirement, both status streams, a clean app shutdown,
   owned child exit and recorder drain. In the same-boot SAFE witness,
   separately collect live post-vent status before issuing SAFE. Proposed
   minimum for offline trials is three consecutive fresh frames of each
   half with both sensors advancing, raw pressures 1,638 +/-44, stable
   positions, inactive regulators, idle queue, no pending pairs, pause or fault.
   Bind raw frames to this HELLO, boot and time window. Reject stale,
   synthetic, default or mixed data. Keep historical targets distinct
   from measurements. [Board status](../firmware/Core/Src/Comm.cpp) reports
   pressure values without a sensor sample ID. Repeated frames alone cannot
   prove fresh conversions. Correlate the v3 capture with this window and
   prove a maximum sample age through witness closure or refuse the handoff.
2. Verify same-boot SAFE 30/30, shutdown and drain. Recheck physical
   clearance, released switches, stationary drives and closed valves at
   the transition. Retain the basis for each observation. An inactive
   flag alone is insufficient. If human observation is needed, show a
   bounded safety checkpoint under the same grant. If the evidence cannot
   cover the final shutdown or goes stale, stop. No automatic reset on
   uncertainty. Apply equivalent clearance before release recovery.
3. On the Pi verify and seal the entire first result before issuing the
   reset. The current `Trial.confirm` checks UART alone. Require two
   independent CP2102 files across the pair. Before reset, verify the first
   boot alone. For each boot require entry SAFE, app and closing SAFE in
   order with at least 1.1 s drain after app and witness shutdown.
   Verify raw hashes, zero flags, exact generation order, run, PID, boot,
   transaction and item binding. Reject leftovers, skipped or duplicate
   records. Recompute on Windows from original bytes. Retain operator
   observations separately per item. Any unresolved review blocks progress.
4. Start the second reader. Under the same owner spend a single fixed
   application reset permission before GPIO. Require the
   same target, installation and Pi boot, exactly one MCU boot increment,
   pin cause 2, unchanged history and a new idle SAFE. Require a new app
   process and HELLO with both targets at 1,638, ambient readings, empty
   queue and zero completed and remaining pairs before home. Never carry
   C03 status or permission into C04.

## Time limits to test in HIL-8E.2

The [simulation](../tools/qualification/hil/batch.py) uses 340 + 680 + 340
+ 680 = 2,040 s. Using the [inhibited allowances](../tools/hil_pilot_contract.py)
of 390 s for installation and restart with the existing 680 s app check
would require **2,140 s** against 2,100 s available. Each capture could
need 1,070 s against 1,000 s. The 680 s check is only an admission floor.
It cannot establish a worst case.

**Proposed offline budgets, in seconds.** Keep the 2,700 s maximum and
600 s recovery reserve. Test the following limits before changing any
live timeout. Recompute time needed for all remaining work at every gate.

| Gate | Stage cap | Remaining work including this stage |
| --- | ---: | ---: |
| First observer, installation and entry SAFE | 390 | 2,040 |
| C03 through witness and reader shutdown | 600 | 1,650 |
| Sealed result and physical handoff | 60 | 1,050 |
| Second observer, application reset and entry SAFE | 390 | 990 |
| C04 through verified closure | 600 | 600 |

- Each setup includes 15 for reader readiness, 300 for the stage, 10 for
  child cleanup, 30 for validation and 35 for other checks and journaling.
- Each app slot keeps 340 for the app, proposes **170 instead of 300**
  for the passive closing collector only, 30 for validation, 20 for two
  child cleanups, 2.2 for drains, 17 for observer cleanup and 20.8 for
  coordination and durable evidence. Prove the complete collector path
  including launch, HELLO, status, the unchanged 120 s SAFE limit, BYE and
  flush. Charge every additional wait, including validator cleanup.
- At full duration only 60 s remains outside work and recovery. Each
  observer has at most 990 s planned, leaving 10 s. Start its clock before
  readiness. Check actual observer life independently of the Pi boot clock,
  slot deadlines and original expiry. The 60 s handoff is a cap, never a
  required wait or a freshness allowance. A shorter remaining lease, stale
  proof, unbounded wait or overdue cleanup blocks further work.

Arithmetic checks accepted exact fits and rejected a 1 ms shortfall. These
are proposed budgets. If the proof fails, use separate sessions. Preserve
all active command limits and the recovery reserve.

## HIL-8E.2 exit criteria

Extend the [20 checks](hil_8a_session_checks.csv) with the real app and
collector adapters on simulated peers. Keep physical interfaces disabled.

- **S01-S08** Recompute the exact plan at both hosts. Reject changed scopes,
  bindings, budgets, queued requests and grants. Keep the existing
  [one-use app claim](../tools/qualification/app_mcu_session.py) intact.
  Use a separate journal keyed by session and ordinal. Bind predecessor
  receipt, boot, worker PID, token, exclusive UART and expiry. Require a
  live owner, heartbeat age under 3 s and no stop request before each work command.
- **S09-S14** Inject partial commands, late results, missing observations,
  forged idle frames, recorder loss, concurrent claims and stop at each
  boundary. Journal reset consumption atomically, recheck immediately
  before the pulse and never reinterpret it as DFU authority. Lost replies,
  duplicate claims, stale boots or uncertain effects cannot trigger a retry.
- **S15-S20** Preserve first failure, partial evidence, skipped items and
  separate work and recovery verdicts. On disconnect use only status and
  close for the original transaction. Unknown work, target or cleanup keeps
  both apps blocked. Once safe and under verified custody, restore once,
  verify release readback and SAFE 30/30, compare protected data and check
  independent final Status. A successful recovery cannot erase a failure.
  Retain all single-action regressions and require independent replay.

Apply the full M9C.1 timing and resource criteria. Fail any sample rejection
even with the v3 first-rejection record. Review gaps above 75/110 ms
(adjacent / same valve), active/passive sample gaps above 15/20 ms and
app/diagnostic dispatch above 2/12 ms. Preserve the [earlier results](hil_6g_qualification.md),
including first-SAFE flags, the C04 v2 rejection and the v3 gap review
(93.290 / 120.011 / 122.681 ms). No regulator tuning, staged trials,
electrical measurements or C05 work here.

## Verification and rollback

External record at `C:\Users\conar\LabCraft-verification\HIL-8E1-7d0bfafc`.
Verified 140 archived inputs, the original inhibited receipts, three app
event streams, both recipe hashes, image filters and arithmetic bounds.
All 394 focused Python tests and 643 firmware host tests passed. The Debug
Pressure build passed `-CheckMainStack` with three existing warnings
(one unused helper and two C++17 extensions).
The record contains the ELF, image, map, listing, test logs and review
script. Withdraw the proposal by leaving admission closed and reverting
these documentation changes. No machine rollback is needed.
