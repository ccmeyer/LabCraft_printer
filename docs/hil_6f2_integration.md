# HIL-6F.2 | Integrated recovery verification

**B08 passed on the local HIL merge `839ca414`.** The 18 incorrect
approvals from [HIL-6F](hil_6f_verification.md) stayed blocked. The clean
six-of-ten controls still permit one explicit decision. The independent
verification and integration requested by the [M9B.4 handoff](m9b4_review.md)
are complete on this branch.

## Revision and scope

| Item | Verified source |
| --- | --- |
| HIL first parent | `86d25b9a` |
| Reliability second parent | `4ba2d0f8`, including the M9B.4 fix `f8f66ddd` |
| Application | Identical to M9B.4, Git tree `06ced433bbbdf59181d68f297616f6dc388c1501` |
| Firmware, including tracked image | Unchanged from HIL, tree `ef5d7cd7105f96ca181198572cec37927a9c8505` |
| Tools | Unchanged from HIL, tree `9799d39682f57843d5a7dfeb104815fdd98b15ca` |

Git combined the [operator instructions](print_recovery.md#review-an-interrupted-plate)
and the HIL instructions without conflict. The only HIL adjustment in the
merge was the prepared [release-test update](../tests/test_hil_recovery_boundaries.py).
It was applied once with Git whitespace cleanup. The saved packet still
matches after line-ending normalization and removal of the one trailing
blank line in that test file. Do not reapply the patch.

The tests follow the Qt controls through the controller, experiment model,
serial queue, reader and saved checkpoint. Simulated status
and acknowledgment frames stand in for the controller. Clear, a local
disconnect request and repeated idle at the old sequence keep the hold.
A valid release requires either a later acknowledged non-dispense command
and confirmed idle, or a verified shutdown and synchronized new session
on the same controller. The test's WAIT is synthetic. Approval never
starts another dispense.

## Results on the committed checkout

| Selection | Passed | What was compared |
| --- | ---: | --- |
| Integrated recovery | 379 | Same test identities as the [preview](hil_6f1_verification.md). Includes 160 HIL-6F cases, 63 fragment checks and 156 application reader and operator cases. |
| Remaining application | 539 | Together with the 156 above, matches all 695 independently verified application cases. |
| Framework and construction | 587 | Offscreen application construction, HIL workflow, pressure and recorder tests. |
| **Distinct cases** | **1505** | No skipped, masked, failed or errored cases. |

The framework and construction run emitted 120 Qt deprecation warnings
for `QChart.axisX` and `QChart.axisY` in the application view. These calls
remain in place.

The saved plate states, approvals and credits matched the M9B.4
candidate in all 77 first-receipt, late-receipt and threaded button
cases. All 18 formerly incorrect outcomes left both wells at zero with
no approval. Twelve clean controls credited six once in A1, left four
remaining and kept B1 at zero. Truncated, duplicated and disputed
evidence could not authorize further dispensing through restart.

The third replacement failure was exercised after a real acknowledged
test command and confirmed idle. Duplicate callbacks could not retry
the failed write. Single and buffered dispatch probes each performed
five saves. Callback times were 28.572 and 29.384 ms on this desktop.
These observations do not establish printer throughput.

## Reliability handoff

Record B08 as independently verified and locally integrated on HIL.
Use the merge and [HIL-6G evidence](hil_6g_qualification.md) as read-only
references when updating the reliability matrix. The seven historical
session archives replayed with their original three passes, three reviews
and one failure. C04 ran twice. Preserve the v2 rejected sample and the
three v3 interval flags as separate findings. Carry forward both original
first-SAFE timing reviews. Regulator tuning and C05 electrical work remain
deferred. The results support an offline M9C evidence review. Candidate
equivalence, hardware qualification and M9 acceptance remain open.

The source reliability branch was left at `4ba2d0f8`. Its earlier hold
and pending-measurement entries record the state before this handoff.
No push, bench sync, Pi operation, firmware build, physical actuation or
production data change was performed.

## Replay and rollback

The integration evidence is under
`C:\Users\conar\LabCraft-verification\HIL-6F2-86d25b9a-4ba2d0f8`.
See `verification.json` for tree identities, module counts and plate checks.
Each suite directory contains the exact command, test hashes, JUnit and
pytest log. The tests used the HIL worktree environment, offscreen Qt,
explicit pytest-qt, disabled plugin autoload, unique temporary data and
`--runxfail`. Select all three `hil_6f*.py` modules explicitly when repeating
the integrated group. Default discovery omits them.

To undo the code integration on HIL, revert merge `839ca414` relative
to its first parent and retain the evidence. That returns the older recovery behavior.
Keep any suspect plates on hold. The fix cannot reconstruct a previously
discarded receipt or validate historical credit. No device restoration
is involved.
