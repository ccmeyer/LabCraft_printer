# M9B.3 recovery evidence and operator workflow

**B08 remains open for independent verification.** The owner approved
the [M9B.2 release conditions](m9b2_review.md#release-conditions).
Reliability commit `5d169d25` follows `259d9e8f`. The changes are local
to the application and reliability tests. No firmware, protocol, decoder
contract, checkpoint schema, shared HIL or performance changes.

## Reproduction and correction

The independent `test_held_receipt.py` first establishes a held six
of ten at session 123, sequence 42. It then sends a second valid-CRC
status before a later WAIT, before Disconnect, between BYE_ACK and
BYE_DONE, or after the new HELLO_ACK before synchronized idle.

| Late evidence | At 259d9e8f | At 5d169d25 |
| --- | --- | --- |
| One matching six in another frame | Four explicit approvals, four remaining each | Preserved |
| One conflicting seven | Four blocked | Preserved |
| Two receipt fields, six then seven | Four incorrect approvals | Four blocked |
| Two receipt fields, seven then six | Four incorrect approvals | Four blocked |
| Seven with invalid reason zero | Four incorrect approvals | Four blocked |

In all 12 baseline failures an explicit decision credited six. A second
open confirmed the incorrect credit. Every case sent only the original
dispense. These injections demonstrate a host defect. There is no evidence
here that a deployed MCU sent duplicate fields.

The decoder already distinguishes an absent result from a present
but unusable one. After Clear, the comparator looked only for decoded
dictionaries. That allowed a later transition to publish the first count.
[The serial handler](../FreeRTOS-interface/Machine_FreeRTOS.py) now
checks for unusable evidence while a command is pending or held, before
normal connection filtering. It cancels the live release and stops
dispatch before fault callbacks. A subsequent good frame, controller
transition or reconnect cannot restore that opportunity.

- A valid competing receipt for the held command follows the existing
  conflict writer. An unattributable or duplicated field, even two
  identical fields in one status, cannot establish a count. No synthetic
  count or new persistence record is needed. If storage fails, the
  original durable intent or uncertain checkpoint still blocks review.
- A valid receipt in a separate frame from another session cannot
  resolve or dispute the held command. A malformed field has no trusted
  identity and is conservatively rejected during observation.
- The [loaded model](../FreeRTOS-interface/Model.py) also blocks other
  combined, print-only and refuel-only sends while the tracked allocation
  remains pending. Even an unusable **first** receipt can leave only the
  attached intent. The original live writer can transmit its own matching
  intent, session and sequence before observation. Normal first starts
  and matching repeats remain covered.

## Operator workflow

The [controller](../FreeRTOS-interface/Controller.py) checks the original
experiment and exact held document before invoking the existing guarded
save. Normal Disconnect emits a completion signal that performs local
board cleanup. Previously that cleanup lost the shutdown proof. The app
now carries it through cleanup only after both matched shutdown ACKs on
a drained connection. Release still needs a new reader, same port,
different session, matching HELLO_ACK and synchronized zero-counter idle.
The alternative requires a real later non-dispensing ACK and matching
completed idle status. Clear and repeated idle at the old sequence
remain insufficient. No extra command is generated to prove recovery.

The [main window and experiment editor](../FreeRTOS-interface/View.py)
describe three states. See [operator instructions](print_recovery.md#review-an-interrupted-plate).

| State | Available action |
| --- | --- |
| Waiting for delivery verification | Keep the live owner. Complete normal recovery or use Disconnect and reconnect on the same controller. No approval. |
| Delivery review available | Verify machine readiness, rack, head and plate. Decline preserves the checkpoint. Approve once to retain six and leave four at unchanged calibration. Printing requires a separate action. |
| Delivery unresolved | Hold the plate, save the original folder and incident evidence. No review, automatic retry or inferred remainder. |

Exit, New Experiment and applying a different editor selection warn with
Cancel as the default and Escape action while a live opportunity exists.
Cancel keeps the original owner and bytes. Browsing an isolated draft
does not detach the plate. A confirmed exit proceeds through the normal
disconnect path. Ordinary Disconnect, protective shutdown and emergency
controls do not require delivery approval. Clearing a running array with
the explicit abort action still terminates that experiment.

## Verification

- On `5d169d25` the 37-suite expanded run passed **993 tests** with
  129 Qt deprecation warnings, zero skips and zero expected-failure
  masking. This includes the eight threaded operator tests. The final
  run used the worktree interpreter, isolated test environment, offscreen
  Qt and explicit UTF-8 logs after a Windows log decoding error in an
  earlier diagnostic run. Counts across suites overlap.
- The unmodified standalone probe went from **8 passed, 12 failed** to
  **20 passed**. The probe digest and raw outcomes are retained with
  the test reports.
- [Reader tests](../tests/test_recovery_reader_boundaries.py) cover both
  transition paths, conflicting fields in either order, identical fields,
  an invalid reason, split delivery, unrelated sessions, failed storage
  and a lost release replacement. Child processes terminate without Qt
  teardown after a conflict or ambiguous receipt with storage unavailable.
  Two fresh opens reject explicit approval and runtime activation.
- [Qt tests](../tests/test_dispense_operator_workflow.py) use the two-well
  allocation, disposable files, the application controller, machine model,
  real serial reader thread, Qt event loop, connection button and editor.
  The test starts recovery with the interrupted runner idle. It verifies
  the controller Clear, GOODBYE and HELLO traffic, genuine cleanup callbacks,
  identity changes, failed final saves, cancellation, deliberate exit and
  review after reconnect. Hardware, initial positioning and motion readiness
  are simulated. A separate no-hardware construction suite covers app startup.
- The frozen five-file HIL suite from `86d7c4c1` against the exported
  application and Core of `5d169d25` remains **72 passed, three failed**.
  Two assertions expect the third checkpoint replacement on a local
  disconnect request. One expects review after matching Clear frames.
  Preserve the [independent follow-up](m9b2_review.md#independent-checks)
  and actual third-write failure coverage. Neither the probe nor the
  shared tests have been modified. No expected-failure masking was used.

Evidence is retained in `C:\Users\conar\LabCraft-verification\LAB-113-M9B3-5d169d25`.
The baseline and final independent probe files had matching SHA-256
`464845a8d99d0f073d63d516a8a206aebad2bbfd7d568dbd472e53293d1e5581`.
See `verification.json`, command lists, raw logs, JUnit XML,
`c03_crosscheck.py` and `c03.json`. The 15 entries in `sha256.json`
were verified after copying. Manifest SHA-256 is
`ac9eb58e4633d43f34a3eaad73552a83fdab1953bb4d17f7f793ec0bcd72fbdb`.

## C03 offline evidence

The archived HIL-6E.3c run `37cb8b71-a77f-455f-b462-d0f5eb7d5d0d` on
LC-001 used **bench 20cd872e**, boot 152, Pressure v2 image
`147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79`.
All nine recorded run hashes and three preflight hashes matched.
The local cross-check compared original roundtrip events, the recorded
analysis, offline replay, recorder summaries and restoration.

| Check | Result |
| --- | --- |
| C03 startup | 11/11 stages, 15/15 acknowledged commands in the planned order. Both positions at 250 through enable. Refuel remained at 250 during the print target. The stopped preset took effect on restart. |
| Pressure | Positive readings 0.996 / 0.500 psi, then 0.751 / 0.499 after restart. The last three vacuum samples were 867, 842 and 831 counts against target 764 with tolerance 120. Ambient reached −0.003 psi and positive refuel returned to 0.500 psi. |
| Communication | All 168 queue and 167 position reports matched sent totals. Maximum host ACK 5.597 ms, status gap 70.609 ms. Controller dispatch 1.493 ms and ACK wait 44.617 ms. Normal shutdown sequence confirmed. |
| Timing and resources | Three consecutive summaries, zero starts and zero sensor rejects. Active sample gaps 12.491 / 12.635 ms. Regulation gaps 5.011 / 5.062 ms. Minimum free stack fraction 197/512 words on Status, minimum free heap 12,648 bytes. No compared stage exceeded its setup threshold. |
| First SAFE | Shared startup wait 84.948 ms. Print gap 11.000 ms and dispatch 1.385 ms. Retain the original .3 and .3b first-SAFE flags. This comparison cannot establish their cause. |
| Restoration | Candidate, same-image witness and released SAFE each 30/30. Released v1.3.1 identity, final state and protected invariant matched. |

**Disposition** — The archived diagnostic startup passed C03 for that
bench pair. The dry transition was within tolerance and did not demonstrate
a steady −1 psi hold. This evidence cannot qualify the changed app,
tracked recovery, sustained C04, electrical timing or physical delivery.
Keep all original limits and final candidate selection open.

## Limits and rollback

This relies on ordered delivery, the current controller's receipt selection
and continued use of the original device. A port name alone cannot detect
a board swap. A crash before verified release can strand a genuine partial.
Earlier versions' already-released files cannot prove that a conflict was
never lost. Preserve known suspect plates and all evidence. No override
or retrospective correction is provided.

Revert the documentation commit and then `5d169d25` for local rollback.
This restores the defect. Never downgrade to authorize a held count.
There is no firmware or device restoration step. B08, integration,
candidate selection and hardware acceptance remain open.
