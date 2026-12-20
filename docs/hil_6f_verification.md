# HIL-6F independent verification of M9B.3

**Keep B08 open and hold integration.** M9B.3 fixed all twelve previously
demonstrated incorrect approvals. A malformed final receipt can still allow
approval of six after reconnect. The affected path requires a person to
approve the count. No second dispense was sent in any of the failing cases.
These are simulated host failures. There is no evidence from this exercise
that the controller emitted such a status or that a physical plate was affected.

The reviewed application is `5d169d25`, compared with its parent `259d9e8f`.
The following documentation commit `dee47a29` has the same application, tests,
Core and tools. HIL started at `4927f3a8`. Tests used disposable Git exports,
the HIL worktree's Python 3.13 environment, offscreen Qt, temporary two-well
experiments, in-memory serial ports and real checkpoint files. No branch merge,
app changes, Pi access, hardware, firmware changes or regulator work.

## What failed

1. Use the original tracked ten-pair A1 dispense, session 123, sequence 42.
   Clear and receive six. Verify the original checkpoint is uncertain and
   cannot be reviewed. Alternatively, inject the unusable status first,
   before Clear or after its ACK, then deliver the valid six.
2. For a held partial, inject the malformed field just before Disconnect or
   between the matched BYE_ACK and BYE_DONE. Each outer status has a valid
   size and CRC. Only the final tag-length-value field is malformed.
3. Complete the requested shutdown. Reconnect on the same mock port with a
   new reader, session 456, matched HELLO_ACK, negotiated capabilities and
   synchronized idle at zero. The app offers review. Decline leaves the
   original bytes unchanged. In the reader cases, explicitly approve the
   offered count on a fresh model and open again. The saved plate contains
   one approval, six credited, four remaining. A second approval is refused.
4. The threaded Qt check separately uses the connection button, normal board
   cleanup and application controller. With readiness simulated, the UI
   offers review. Approval persists across two fresh opens. The only transmissions
   after the original dispense are Clear, GOODBYE and HELLO.

| Final bytes in the CRC-valid status | Expected | M9B.3 |
| --- | --- | --- |
| `59` alone, missing length | Unresolved | Six reviewable |
| `59 14` and only 19 of 20 value bytes | Unresolved | Six reviewable |
| `59 15` and all 20 bytes of a seven-pair value | Unresolved | Six reviewable |
| `59 13` and 19 value bytes, complete but invalid field | Unresolved | Blocked |
| One valid matching six in a separate status | Review once after proof | Passed |

Each malformed field starts at a known field boundary in a complete frame.
A valid status can also omit the receipt entirely.
The host cannot infer a trusted count, including seven, from the malformed data.

## Cause and limits

At `5d169d25`, `FreeRTOS-interface/Machine_FreeRTOS.py:3831–3885`,
`parse_tlv_payload` requires two bytes to enter its loop. A trailing lone
`0x59` falls outside the loop. An overlong declared length breaks the loop
before the receipt handler. In both cases there is no `Dispense_result` key
when this is the first receipt field in the frame. The final ambiguity check
only invalidates a receipt if the key already exists.

`Machine.update_status` near line 8206 uses key presence to revoke the pending
or held writer before ordinary session filtering. Invalid regulator status may
block work temporarily. Shutdown can bypass that filter, and reconnect can
clear the ordinary fault. The missing receipt marker allows the old six to
survive until verified release. There is no evidence of a second send.

A diagnostic pytest fixture preserved `Dispense_result = None` only for the
exact injected payloads. All 84 probes passed with that fixture. Use that result only
to locate the missing signal. The fixture stays outside the replay packet. Do not scan arbitrary value
bytes for `0x59`, infer a count or relax the transition rules.

## Verification ledger

All runs used `--runxfail`. Totals overlap. The 20 original scenarios are
a subset of the 55 late-status cases. The UI exercises the same underlying
defect with a different delivery path.

| Offline run | Parent | M9B.3 |
| --- | --- | --- |
| Reconstructed original matrix, four injection points by five result forms | 8 passed, 12 failed | 20 passed |
| Independent late status, including after a later queue ACK | 24 passed, 31 failed | 49 passed, 6 failed |
| Unusable first status before or after Clear ACK | 3 passed, 9 failed | 6 passed, 6 failed |
| Two statuses in one read stream | 7 passed | 7 passed |
| Real Qt reader thread and connection button | Fixture introduced in M9B.3 | 4 passed, 6 failed |
| Twelve related application suites | — | 333 passed |
| Frozen HIL five-file suite from `86d7c4c1` | — | 72 passed, 3 failed |
| HIL release contract updated in disposable export | — | 76 passed |

The final clean export ran the 76 updated cases and 84 independent probes
together. **142 passed, 18 failed**, with no skips or test errors. Twelve
reader failures and six UI failures demonstrate one issue. The 18 failures
also reproduced in the separate probe run. All production files stayed unchanged.

- [Reader probes](../tests/hil_6f_receipts.py) check invalid reason, repeated
  fields in both orders, identical fields, a complete short field, separate
  identical reports, other sessions, legitimate conflicts and the malformed
  suffixes. The seven bursts use 191 and 205 bytes, a 259-byte read limit and
  a 68-byte buffered fragment. Both 10/6 orders suppress the next dispense.
  Matching full reports advance once after drain.
- [Operator probes](../tests/hil_6f_operator.py) extend the candidate's
  threaded fixture. Normal repeats allow one explicit review. A structurally
  complete invalid reason blocks review. The malformed cases allow approval of six.
- The historical failures assumed a local disconnect or matching Clear frames
  could release a hold. The reviewed rules need a later acknowledged real
  non-dispense command and synchronized idle, or a proven session change.
  The packet keeps the old-sequence hold, adds a negative local-disconnect
  case and injects I/O failure at each real file replacement. The third
  attempt occurs only after the later WAIT ACK and idle. Repeated idle and
  shutdown cannot retry a failed write. WAIT is a test stimulus only.
- The original tracked callback checks remain intact. Both revisions saved
  five times and credited ten once before the next dispatch. Single and
  buffered callbacks took 31.955 and 29.150 ms on the parent, 28.447 and
  29.540 ms on M9B.3. These are individual desktop observations. They do
  not establish hardware throughput or a performance trend.

## Reliability handoff

Address this as a bounded M9B follow-up before M9C. Preserve unusable evidence
for a recognized receipt tag with an incomplete header or value, including
during Clear and shutdown. Verify missing fields remain distinct, opaque TLV
values containing `0x59` remain opaque, and correct matched duplicates in
separate statuses still permit exactly one approval after proof. Cover the
parser, first pending result, held result, fault and reconnect paths. Keep
the plate unresolved after restart with no extra credit, send or review.
Do not change firmware, protocol, thresholds, controller tuning or shared HIL.

The verification folder on the development machine is
`C:\Users\conar\LabCraft-verification\HIL-6F-4927f3a8-5d169d25`.
The `review-pack/tests` overlay contains the five HIL files with the updated
contract and both independent modules. `review-pack/transition.patch` is the
same boundary-test change for inspection. Use one copy of the updated file.
Synthetic plate files, injected receipt bytes, JUnit results, commands and hashes are
kept outside the worktrees. The primary reports are in `clean-candidate`,
`exact-parent`, `exact-diagnostic`, `frozen75`, `contract` and `related`.
`results.json` indexes the reviewed runs. Other runs are exploratory.

To replay, export the candidate application, tests, tools, docs, pytest
configuration and firmware Core to a new disposable folder. Overlay HIL
`4927f3a8`'s `tools/qualification/hil` and `docs/hil_1_inventory.csv`, then
copy the seven packet files into the export's tests directory. Run pytest
from the export with offscreen Qt, plugin autoload disabled, the explicit
`pytestqt.plugin`, a new temporary base and `--runxfail`. Select the five
`test_hil_*` files in the packet plus both `hil_6f_*.py` files explicitly.
The latter are candidate-only probes. The current HIL application predates
the contract and lacks the Qt fixture. Its default suite is unchanged.
Require all 160 passes on the actual fix, rerun related application tests
and repeat independent verification before integration. Retain the frozen
result separately. No diagnostic plugin, expected failures or skips.

To roll back the HIL work, revert this verification commit. It adds only
this report and two explicitly invoked probes. Preserve the external evidence.
There is no application or device state to restore.
