# M9B · Proposed Python qualification interfaces and refusal tests

**Coordination draft for the HIL task. No execution authority.** This is B14
of the [qualification matrix](m9_qualification_matrix.csv). The reliability
review is [here](m9b_offline_review.md). The reference is the local Git
object `86d7c4c1` on `codex/python-hil-framework`. The HIL task retains
`tools/run_selftest.py`, the recorder, framework, admission, operator and
attended workflows. No merge, adapter, new firmware sequence, protocol
change or hardware grant is part of this handoff.

## Order of work and ownership

1. **HIL first.** Preserve the initial HIL-6E.3 passive timing review,
   the accepted .3a repeat and the successful .3b active train. The .3b
   first SAFE again exceeded two thresholds. Keep both original verdicts
   and logs. The handshake versus status-send interaction remains a
   hypothesis. The shared wait was present in [the .3c startup archive](m9b3_review.md#c03-offline-evidence).
   Keep .3d separate, including retries and ordinary connection behavior. Record
   old/new collector revisions, exact plan and image, first SAFE timeline,
   dispatch and ACK wait, status intervals, sample gaps, flags, workload
   and restoration. Separate setup cost from steady-state cost. Never drop
   the first SAFE from analysis. See the [evidence review](m9b2_review.md#m9c-evidence-review).
2. **Reliability first for tracked work.** Independently replay the
   [M9B.4 candidate](m9b4_review.md) at `f8f66ddd` before integration.
   Use the seven unchanged HIL-6F packet files including the revised
   release tests. Require all 160 passes unmasked. Keep the
   [original 75-case result](m9b3_review.md#verification) separate.
   Recheck the [mock UART suite](../tests/test_recovery_reader_boundaries.py)
   and packet on any future combined tree. Include both result orders,
   invalid reason, duplicate fields, missing and truncated receipts,
   opaque values, an unusable first receipt, actual controller teardown, storage
   failures and reopening. Require a durable hold through Clear
   and shutdown, including total storage loss and termination. Capture the
   later non-dispense ACK and completed status, or both shutdown ACKs and
   synchronized fresh session, before testing explicit review on reopen.
   Retain the release-write failure case at the actual third replacement.
   No adapter integration or hardware acceptance is implied.
3. **Joint interface review.** HIL owns action registration, independent
   command lists, transport guards, custody and failure export. Reliability
   supplies expected outcomes, file comparisons and case-specific rejection
   fixtures. Agree on exact case IDs, inputs and sample evidence before
   coding. Use immutable source references on each branch. Compare trees
   again after either task changes its inputs. Do not import a bench binary.
4. **Later implementation only after review.** Begin with offline trace
   readers and synthetic negative controls. Then add one guarded action per
   reviewed scope to the existing owner. Review previews and failed cleanup
   evidence before live use. An accepted proposal never authorizes execution.

## Common contract

- Keep `tools/qualification/hil/cases.py`, `plans.Builder`, `attended.Trial`
  and the current `app_pressure_report.steps` comparison for the two existing
  workloads. Preserve case, recipe and check revisions, canonical plan digest,
  analyzer version and original result. Keep the simulation-only cycle,
  offline CLI, passive service and staged diagnostics separate.
- For a new action, bind the exact app, controller and adapter commits,
  configuration, artifact hash and live stamp, machine and boot, operator,
  immutable fixture/plan IDs, data binding, limits and allowed recovery to a
  fresh grant. Compare the generated command sequence to a separately authored
  expectation, including arguments, multiplicity, order and phase. For arrays
  derive permitted windows from the frozen finalized plan, verified outcomes
  and explicit decisions. Do not learn the allowlist from the captured TX.
- Preflight must be side-effect free with respect to the device. Only the
  existing owner controls the port, lock, reset and release restoration.
  No direct serial writes from observers. No ad hoc Python action, new
  selector, implicit retry or conversion of a denied request into a launch.
  Keep the existing expiry and recovery reserve. On loss of authority, stop
  new work, contain using only the authorized path, preserve evidence and
  restore. A refusal before activation produces zero activation and work.
- Use an external manifest binding the original input files and output
  digests, run and session identifiers, monotonic time source, units, gaps,
  verdict, first failure and teardown. Current receipts stay unchanged.
  Correlation keys must include MCU session and command sequence, reader
  generation and callback sequence, plus experiment, plan revision, intent,
  well, stock, head and calibration for tracked work. Represent absent
  observations as unknown. Record a replay verdict separately.
- Keep the [existing acceptance gates](m9_qualification_plan.md#acceptance-gates-for-the-matrix).
  Require successful controlled closure, verified exact released image and
  SAFE 30/30, final read-only status, protected invariants and zero owned
  processes. Failed restoration blocks both apps. Do not count a synthetic
  observation toward an electrical, physical or loaded acceptance gate.

## Adapter boundaries

| Cases | Smallest route for the HIL owner to review | Evidence required by reliability |
| --- | --- | --- |
| C01–C04 | Keep the pinned service, 2104, startup and sustained actions independent. Reassess archives with the original and revised analyzer. Preserve all shutdown summaries and both status streams. | Identity, handshake attempts, sequence, ACK queue and reception times, 6/3/3/3 summaries, 20 short-train rows, five retained peak records and three counts for each target train. Keep the single-train recorder limits. |
| C05 | Deferred. No logic analyzer investigation in M9B. | Leave electrical timing open. Summary statistics and synthetic full traces cannot establish all 400 real edges. |
| D01–D03 | Separate finite plan using existing home, manual reset and target commands. Use the independently checked home and target sequence as the model. Do not modify the frozen startup or turn on the simulation cycle. | Approved port, initial state, absolute endpoint, timing and stop bounds, pressure and valve stages, command acceptance, termination, held targets and independent motion witness. No unapproved dwell. |
| D04–D05 | Read-only application observer and workload-specific resource validation. Identify which tasks actually ran, ended or were never observed. | Linked profile and task allocations, generation boundaries, measured stack and heap minima, logger continuity and observer cost. The current 0/200 app check cannot accept a multi-well trace. Never disable flags. |
| E01–E05 | Retain single-port staged images, hands-off passive checks, required immediate predecessor and original time/travel/pulse caps. Add offline **staged failure** analysis before any trial. Keep the reduced-home path separate. | Exact origin, raw and confirmed switch, trigger/stop, vent, release, pressure recovery, continuation and every failed condition available. See below. |
| F01–F02 | Keep inhibited service and normal `app_mcu_suite` reconnect/Clear. Use a separately guarded busy WAIT/Pause/Clear case, with finite wait, distinct sequences and no motion. | HELLO, queue ACK result and expected prefix, Clear request and confirmation, depth-bearing status, four counters, pause and watermark, fresh generation, reset provenance and no replay. |
| F03–F06 | Observe the normal UI and Controller through an `ObservedMachine`-style collector. Extend `tracked.Dispatch` and `integration.check_recovery` comparisons offline across windows, review, restart and revisions. Use one bounded action per expected interruption. | Actual TX and RX including fragments, receive and delivery watermarks, queue and reader state at every decision, raw receipt, persistence events and reopened file fingerprints. Require exact cut evidence. A missed cut ends that attempt. |
| F07–F09 | Separate retained-fault recovery from ordinary Clear. Only accept a known, reviewed benign trigger or a verified, independently authorized retained state. Preserve two human decisions. Use `integration.check_incident` per incident. | First fault, original interrupted identity, pre/post boot evidence, state before any app reassertion, ambient and idle proofs, both homes, primary incident and historical records. No automatic resumption. |
| G01–G09 | Use an approved operator workflow with real preflight and a separate read-only correlation pass. Keep a different action and allocation for interrupted runs. | Immutable inputs, physical setup, checkpoint before TX, terminal count before credit, well ledger, calibration segments, observer timings, original and copied folder hashes, post-restart keys and uncertainty. |

### Staged failure export

The reduced-home `pressure_cadence_report.failure_evidence` requires
`home_2104` and `h_port`. The staged report identifies `limit_2104` and
`l_port`. Keep that discrimination. Select a separate failed-run decoder,
validate the original scope, report ID, controller identity, boot, counts
and channel. Preserve raw 2104 and any available 2150–2152 rows, summary,
trace status and first failed guard even if the trace cannot be exported.
A partial report remains incomplete. Never pass a staged failure to the
reduced verifier or a failed report to the success path to obtain credit.

The current staged code captures `pressureStop` and calls
`PressureRegulator::logPressureFailure` on the debug channel. First check
availability of that existing signal for the approved image. Correlate the
first diagnostic or control record by run, port, time and phase. Retain
check, incoming and previous raw values, age, rejection, assertion and age
of vent, elapsed time and travel. A missing, stale, truncated or ambiguous
line cannot name the cause. The 512-byte logger ring can overwrite unread
data. If reliable correlation fails, flag a bounded first-failure snapshot
for review with size and timing cost. No new MCU sequence is proposed.

## Required offline refusal tests

For each family start from one accepted synthetic control. Change one
condition at a time. Check the exact first rejection, side effects and
retained evidence. For a live-state simulation, also check the permitted
containment and restoration path. Require an independent replay to reach
the same disposition. Test cancellation during setup, action, export and
shutdown separately.

| ID | Mutations and adverse ordering | Required observation |
| --- | --- | --- |
| N01 | Wrong machine, board, boot, commit, stamp, artifact, data binding, fixture or profile. Swap diagnostic and Production roles. | Refuse before activation or stop before the first affected command on a live mismatch. No fallback. |
| N02 | Expired, reused, revoked, concurrent or wrong-stage grant. Missing operator or lock. Dropped heartbeat. Less time than action plus reserve. | No extra work, owner-only recovery and intact protected state. A second client cannot take over. |
| N03 | Change case, check revision, digest, setting, opcode, order, parameter, repetition, bounds or expected bytes. Use simulation data as live evidence. | Independent comparison refuses the plan or mismatched TX, even with a recomputed digest. No permissive default. |
| N04 | Delayed first status, ACK before status, repeated HELLO, startup report between messages, busy old session, stale boot, first SAFE over budget, missing generation or negative 1049 for the wrong reason. | No early dispatch or duplicate session. Preserve timing review. Bad identity, unexpected frames or incomplete inventory cannot pass. |
| N05 | Wrong port or predecessor, intervening session, changed boot, other channel moves, early contact, ambiguous origin, bad release, expired train, stale pressure, incomplete tail, log gap or missing first-failure fields. | Refuse wrong setup. Stop on live failure. Keep actual origin and uncertainty. No new pulses, limit changes or credit for missing evidence. |
| N06 | Pause before acceptance, timeout with accepted or duplicate ACK, GAP repair, stale idle frontier, late callback, reader restart, incomplete frame, queued contradiction, status after Clear, second chunk without depth. | No sequence reuse, stale resume, premature closure or following dispense. A matching continuation drains once. Exercise R3–R5 as release blockers. |
| N07 | Split status at header, body and CRC. Split combined valid frames at the 259-byte cap. Stall, corrupt or drop the suffix. Duplicate, reorder, fail a callback or issue a new HELLO. | Preserve byte/arrival ordering and the silence timeout. No credit from unknown data. Bound any hold, report failures and prevent late callbacks from releasing old work. |
| N08 | Unknown or mismatched session, command, counts, phase, plan, calibration or head. Missing intent, failed hold or release, complete storage loss then contradiction and process exit, stale transition, expired review or crash between saves. | Refuse activation, approval, credit and replay while held. Preserve incident and original bytes. After verified release a clean paired partial has one explicit decision, never a second increment. |
| N09 | Lost link before and after approval, retained versus reasserted fault, stale ambient sample, unstable peer, rejected home, second interruption, automatic restart request or incomplete operator confirmation. | Preserve first fault and pending work. No fabricated success or automatic retry. Separate Clear and Rehome, then require full motion trust and deliberate restart. |
| N10 | Slow or stale history, callback backlog, wrong rack, changed source, inherited progress in a draft, suspect head, active plate missing checkpoint, interrupted revision or export. | UI remains observable. Block stale decisions, silent defaults, cross-plate credit and automatic reprint. Original and new records reconcile independently. |
| N11 | Missing active task, low stack, falling heap, wrong generation, v2 overflow, dropped logger bytes, inconsistent clock mapping or observer overrun. | No invented samples or zero-fill. Use the original hard and review thresholds. Hold unexplained delays and leave missing workload claims open. |
| N12 | Collector error, full disk, revocation during export, failed restore, wrong released readback, missing final SAFE or status, leftover owned process, changed protected file. | Record both the primary and cleanup outcomes. Fail the campaign. Keep custody and block the next action when restoration cannot be verified. |

Return a proposed action list, independent expected commands, synthetic
positive and refusal results, proof of prior coverage, resource impact and
rollback for review before any new admission. Leave implementation with
the owning task. A new shared adapter is unnecessary for a check that can
be completed by independent replay alone.
