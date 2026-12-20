# HIL-7A | Framework expansion review

**Keep a single session owner. Give test authors a finite recipe and a
separate check when they need commands, or just a check when a recording
already answers the question.** Start the next change with a read-only
decoder for failed staged limit trials. Keep new live actions closed.

This is the HIL review of [B14](m9b_hil_handoff.md) on
`codex/python-hil-framework` at `aac327fb`, after the
[verified M9B.4 integration](hil_6f2_integration.md). It supersedes the
handoff's older code baseline for this review. The
[coverage map](hil_7a_refusal_coverage.csv) links all 12 refusal groups
to 40 verified test functions and the relevant [49 M9 cases](m9_qualification_matrix.csv).
Each row separates existing evidence from the proposed control, mutations,
first rejection, side effects and remaining work. **All 12 have starting
coverage. Each still needs checks specific to any new action.** A link to a
case describes relevance, never qualification.

## What a test author writes

These two examples ran offline using the current API. They take a fresh
pytest `tmp_path` and the offscreen `qapp` fixture. Neither registers an
action. The first changes the sequence. The second reuses saved inputs.

```python
from tools.qualification.hil.cases import Case
from tools.qualification.hil.evidence import replay
from tools.qualification.hil.simulation import simulate


def recipe(p):
    p.home_regulators()
    p.enable_regulation()
    for _ in range(2):
        p.set_pressure(print_psi=1.0)
        p.set_pressure(print_psi=0.75)
    p.disable_regulation()


def check(run):
    changes = run.stages("set_pressure")
    assert len(changes) == 4
    assert all(set(s.refuel_steps) == {250} for s in changes)
    assert run.perf.starts == (0, 0)


def test_example(qapp, tmp_path):
    case = Case("two_cycles", "simulation only", recipe, check)
    simulate(case, tmp_path)
    result = replay(case, tmp_path)
    assert result["status"] == "passed"
    assert result["authority"] == "offline only"
```

Seven stages expanded to nine application commands. The check observes the
other regulator and confirms there were no valve starts. Selecting this
recipe at the bench remains impossible through the current pressure catalog.

```python
from dataclasses import replace
from tools.qualification.hil.cases import CASES
from tools.qualification.hil.evidence import replay
from tools.qualification.hil.simulation import simulate


def stricter(run):
    CASES["sustained"].check(run)
    assert run.perf.adjacent.min_us >= 26_000, "analysis-only bound"


def test_analysis(qapp, tmp_path):
    case = CASES["sustained"]
    simulate(case, tmp_path)
    original = replay(case, tmp_path)
    revised = replay(replace(case, check=stricter, check_revision=2), tmp_path)
    assert original["inputs"] == revised["inputs"]
    assert original["status"] == "passed" and revised["reference"] == "passed"
    assert revised["status"] == "failed" and "analysis-only bound" in revised["error"]
```

The deliberate 26 ms screen fails on the same synthetic run that satisfied
the existing 25 ms minimum. It tests the independence of the verdicts. The
existing check, original result, recipe revision and bytes stay intact.

## What to share

The [startup audit](hil_6e3b1_audit.md) still applies. Session startup and
the regulator startup *workload* serve different purposes. A new pressure
case on an already reviewed profile inherits the session procedure. A
different profile or command still needs compatibility and refusal tests.

| Responsibility | Current implementation | Expansion decision |
| --- | --- | --- |
| Preview and authority | [Case and checks](../tools/qualification/hil/cases.py), [Builder](../tools/qualification/hil/plans.py), [Trial](../tools/qualification/hil/attended.py) and the independent [app command list](../tools/qualification/app_pressure_report.py) | Keep the two fixed attended choices. Before adding another, share the host's option, fixture, evidence key, profile, budgets and adapter lookup across preview and collection. Refuse duplicate or unknown options. Keep independent Pi authorization, command expectations and byte guards. |
| Entry and closure | [Session owner](../tools/pi_hil_session.py), [startup policy](../tools/hil_pilot_contract.py), [supervisor](../tools/pi_development_firmware.py) and [timed runner](../tools/run_timed_safe_pilot.py) | Reuse the owner, lock, deadline, recorder and cleanup. Consolidate read-only preflight reporting. A saved preflight cannot replace the live check. Preserve the first candidate SAFE idle-status wait only for the matching action and image. Keep app HELLO, diagnostic probe and later witnesses distinct. |
| Collection | [Service](../tools/qualification/production_service.py), [app observer](../tools/qualification/app_mcu_suite.py), [attended pressure](../tools/attended_pressure.py) | Preserve one writer. Observe actual Controller, queue, reader and disk effects. Observers cannot open the command port, initiate recovery or change a recipe. Keep service, diagnostic and application traffic separate. |
| Replay | [App evidence](../tools/qualification/hil/evidence.py), [assessment](../tools/qualification/hil/assessment.py), [peaks](../tools/qualification/hil/peaks.py) and [recorder reader](../tools/pressure_performance_log.py) | Factor read-only session and provenance checks before adding readers. Parse numbered records once, expose validated fields, version the common budgets and name each mode-specific override. Preserve historical startup rules. Keep result interpretation specific to the workload. |

The present builder requires home first, forbids a second home, caps the
plan at 64 stages, constrains targets and widths, permits only the fixed
200-pair dispense and requires shutdown. A loop is expanded before
execution. A new check cannot add a command. Avoid a general serial escape
hatch, a user-supplied live plan or a recipe that decides when to retry.

## Two gaps reproduced offline

### B05 and E01 through E04 | A failed staged trial needs its own reader

Both ports and both simulated origins decoded 93 completed timers on the
success path. Changing the 2104 outcome to failure was refused by both
existing paths. Eight further failures covered both ports with zero through
three trailing rows, all available trial rows marked failed, no trace and
consistent summary counts. The success reader rejected unsuccessful runs.
The [failure reader](../tools/pressure_cadence_report.py) rejected the
automatic-home identity. The original reports stayed unchanged.

That distinction is correct. `save_pressure_failure` also pins the
reduced-home image. Keep `home_2104/h_port` and E05 intact. Give
`limit_2104/l_port` an offline failure reader with these rules.

1. Bind transaction, boot, image, stamp, candidate, authorized fixture,
   port, immediate passive predecessor and run ID independently. Preserve
   the original receipt and the ordered 1006, 1041, 2148, 2104 prefix,
   available 2150–2152 rows, summary, trace availability and debug bytes.
   Reject mixed identities, gaps, duplicates and count mismatches. Short
   or malformed evidence remains incomplete. Even fully explained failure
   earns no success credit.
2. Keep the first trial fault, phase and actual trigger separate from
   pressure-specific detail. The [trial](../firmware/Core/Inc/PressureLimitTrial.h)
   preserves the first fault. The [diagnostic](../firmware/Core/Inc/PressureLimitDiagnostic.h)
   checks **both** sensors and supplies the selected regulator's vent state.
   A peer fault can legitimately name the other channel. Bind the selected
   port and observed failing channel separately. A wrong fixture still fails.
3. The [debug line](../firmware/Core/Src/PressureRegulator.cpp) carries
   source, check, port, sample age, incoming and previous raw values,
   rejection, vent state and age, elapsed time and travel. It has no run
   ID or phase. Both staged `pressureStop.capture` sites omit elapsed time
   and travel. The [capture defaults](../firmware/Core/Inc/PressureResponsePolicy.h)
   are zero, and an unseen vent uses `UINT32_MAX` for age. Preserve raw values
   and mark those measurements unavailable where applicable. A non-pressure
   stop may have no pressure line.
4. Correlate source, channel, run window, clock uncertainty and phase from
   independent evidence. The [512-byte ring](../firmware/Core/Inc/Logger.h)
   [can overwrite unread data](../firmware/Core/Src/Logger.cpp). Preserve
   missing, ambiguous, stale or truncated lines as unknown. No claim about
   the physical cause of E03 follows from a synthetic record. Check an
   actual archived image and log for signal availability before proposing
   any bounded MCU snapshot.

### B08, B09 and F06 | A receipt alone cannot prove release

A two-well Qt fixture used the real reader with a fake UART, Clear, a
matched six-of-ten receipt, fresh models and exported recovery JSON.
[Dispatch](../tools/qualification/hil/tracked.py) could replay the receipt
in both clean states. The saved checkpoints differed. The current
[export comparison](../tools/qualification/hil/integration.py) infers a
review candidate from an unreviewed pair boundary and checks one original
allocation. It cannot validate the legitimate held report.

| Observation | Application after reopen | Current comparison |
| --- | --- | --- |
| Six while held | `blocked_uncertain_checkpoint`, no review | Rejects the real report on `status`. Substituting the later report also fails on `checkpoint`. |
| Same six after synthetic WAIT ACK and completed idle | `blocked_ambiguous_intent`, explicit review available | Accepts. Decline changes nothing. One approval saves six and leaves four. No next dispense. |
| Six then seven instead of release | Review blocked, zero credit and no following dispense | Rejects conflicting evidence. |

This is a coverage gap in the HIL comparison. The application behaved as
expected in these controls. Preserve B08 and add an independent transition
comparison before extending to arrays. Keep the original file snapshots,
RX byte chunks, ACKs, receive and callback watermarks, pending writes,
decisions, fresh reopen and next TX. Prove either a later non-dispense ACK
plus completed idle or both shutdown acknowledgments plus a synchronized
fresh session on the same controller. Old idle, local disconnect and Clear
alone keep the hold. Never derive expected release from the report under test.

## Minimum work by M9 case

These are proposed command expectations and observation boundaries.
Any unbound value or unapproved fixture blocks execution. Exact arguments,
bytes, counts and time limits belong in an independently reviewed
expectation before admission.

| Cases | Route and independent expectation |
| --- | --- |
| B01–B06 | Reuse inventory, build and task evidence, host motion tests, simulated UART and pressure replay. Add staged failure interpretation for B05. Keep physical response and measured margins open. |
| B07–B09 | Preserve the stamped reader fixtures, both release branches, storage loss, R3–R5 and first command after drain. Keep the original 191 and 205 byte frames together where observed. At the 259-byte read limit, 68 bytes of the second frame fit and 137 remain unread. Reframing loses this test. |
| B10–B14 | Reuse plate, history, incident and compatibility tests. Revalidate source, copy and revision separately. Keep B14 open for joint review of fixtures, independent expectations and negative results for each proposed change. |
| C01–C05 | Keep [the seven historical sessions](hil_6g_qualification.md) separate. C01 passive repeat and C02 active train accepted within scope. Preserve both sample and dispatch flags on the original C01 and C02 first SAFE. C03 passed one dry transition. C04 v2 failed sample quality and v3 still has three interval flags. Preserve 6/3/3/3 generations on the single-run profiles. C05 electrical work and regulator tuning remain deferred. |
| D01–D03 | Propose a distinct finite dry action. Check one `RESET_P` and one `RESET_R` to 500 without a switch seek. Verify two homes per port with backoff 1,000 and endpoint 250. Check supported low, working and high targets independently per port and return to ambient. Bind starting travel, peer behavior and stop limits. Only include a bounded vacuum dwell and return with separate approval. Keep the simulation cycle offline. |
| D04–D05 | Add a read-only task and resource observer to F03–F04 where compatible. Match task allocations to the profile, distinguish active, ended and unseen tasks, track stack, heap and log continuity. Require separate evidence for remaining fault paths. The 0/200 app recorder cannot validate a multi-well workload. |
| E01–E05 | Preserve one matching passive predecessor immediately before each staged trial. E01/E02 are refuel step and switch, E03/E04 print step and switch. Keep the original limits of 1,000 refuel or 1,300 print pulses, 80 s train, 100,000 steps and three resumed pulses. Record actual origin even on mismatch. E05 retains its own reduced procedure. |
| F01–F02 | Reuse inhibited SAFE selectors 1054, 2210, 2090 and the exact unsupported 1049 response. Keep the existing normal app phases HELLO, GOODBYE, HELLO, WAIT(10,0,0), CLEAR, GOODBYE. For a separate busy case require synchronized HELLO, one bounded WAIT accepted before PAUSE, a verified pause watermark, CLEAR confirmation and idle with reported depth zero and all four counters reconciled before GOODBYE. Freeze duration and frontier semantics before coding. The present writer rejects PAUSE. |
| F03–F04 | Observe the normal UI and Controller over four mapped wells, starting with ten pairs. Derive each permitted dispense from the frozen plan and verified checkpoint before TX. Bind one pause and deliberate resume. Compare matched idle and busy history on 96 records, repeat, cancel and refresh. No extra observer commands. |
| F05–F06 | Budget each interruption separately. Require actual cut evidence before the first start, between valves, or at six completed pairs with no seventh. A missed cut ends the attempt. No suggested remainder between valves. Verify held and released states on same-app and fresh-app paths. Require explicit approval, restart and an independent next-command check. |
| F07–F09 | Separate verified retained fault from later app reassertion. Require independently approved fault provenance, ambient and idle evidence, separate human Clear and Rehome decisions, both homes and deliberate restart. Extend single-incident comparison to each loss, including two different synthetic exports. |
| G01–G03 | Reserve loaded baseline, natural returns and pressure envelope for an approved operator workflow. Compare per-well counts to the finalized ledger and actual deposition separately. |
| G04–G07 | Observe imaging, stock and calibration decisions, changed head, partial credit and history under load. Preserve each volume segment. A copied or changed plan needs its own bindings. |
| G08–G09 | Compare original and editable copy, rack and head selection, interrupted versus untouched progress, exports and independent reopen. Reconcile every exercised plate. No automatic reprint. |
| H01–H02 | Require custody, closure and protected-state checks for every grant. The reliability owner reviews each exact pairing, unresolved gap and affected repeat against the [M9 gates](m9_qualification_plan.md#acceptance-gates-for-the-matrix). No automatic promotion. |

## Conditions for implementation and acceptance

- **Before coding** HIL and reliability agree on case IDs, immutable sources,
  fixture, expected commands, sample successes and failures, budgets and
  rollback. Reliability owns M9C evidence dispositions, application behavior
  and expected outcomes. HIL owns transport, admission, collection and
  independent replay. Compare changed inputs again before integration.
- **Evidence** Keep original bytes, hashes and verdicts. In a separate
  manifest bind operator, scope, machine, boot, build and live stamp, store,
  fixture, recipe and check revisions, plan digest, analyzer, session, command,
  generation and callback sequence. For arrays include plan revision, intent,
  well, stock, head and calibration. Record monotonic clocks, units, time
  mapping uncertainty, gaps, first failure, teardown and replay result.
  Hard failure, review and unobserved requirements remain distinct.
- **Refusal tests** Run one positive control, then change one condition at
  a time from the CSV. Assert the first failing check, exact outbound prefix,
  downstream silence, file effects and independent replay. Test cancellation
  at setup, action, export and shutdown individually. Before activation expect
  zero activation and work. After activation permit only authorized owner
  containment and recovery. Never silently replay a denied action.
- **Closure** Retain the timed pilot's 45-minute ceiling and 600-second
  reserve. Record primary and recovery outcomes separately. Verify exact
  released readback, SAFE 30/30, final read-only status, protected files
  and zero owned processes. Failed restoration blocks both apps. A successful
  restore cannot erase an earlier failure.
- **Cost** This review adds no controller bytes, serial traffic or active
  process. For a future observer compare paired captures with and without
  observation at matched load. Record CPU, memory, bytes per event, dropped
  events, callback backlog, drain and next-TX latency plus MCU stack, heap
  and timing. Bound buffers and flush time. Missing signals or excess cost
  block the affected claim. Use the original hard and review thresholds.

## Verification and next step

| Source | Evidence checked |
| --- | --- |
| HIL-6F.2 merge `839ca414` | Rechecked the archived digests and JUnit for 379 integrated, 539 application and 587 framework cases. No test, tool, app or firmware changes through `aac327fb`. These are prior results. |
| Complete export of `aac327fb` | 106 passed across `test_pressure_limit.py`, `test_production_service.py` and `test_hil_offline.py`. The 24 HIL offline cases overlap the earlier set. |
| Temporary review probes | Eight passed for the two examples, two recovery branches and four staged profile controls. Eight additional failed-prefix probes passed. Expected refusals and observed comparison limitations are recorded separately from the pytest result. |

The first partial export omitted `firmware/hil/flash_and_test.sh` and
caused nine fixture failures before service entry. The full export restored
the input and all 106 passed unchanged. Tests used offscreen Qt, fake
ports, disposable data and `--runxfail`. Logs, probes, findings and hashes
are outside Git in `C:\Users\conar\LabCraft-verification\HIL-7A-aac327fb`.

**Recommended HIL-7B** Start with B05 and E01–E04 offline. Agree on
a complete failed sample and a missing-signal sample per port, plus a peer
fault. Test unknown fields, wrong provenance, ambiguous origin and every
tail length. Preserve existing success and E05 results. Next address the
B08/B09/F06 transition comparison before any multi-well observer. Both
steps can proceed independently of M9C once the relevant fixtures are
agreed. Neither requires a new live action.

Rollback is a revert of this documentation commit alone. No changes to
application, firmware, permissions, the reliability branch or machine state
are part of HIL-7A.
