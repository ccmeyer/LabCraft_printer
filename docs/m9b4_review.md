# M9B.4 · Truncated dispense receipts

**B08 stays open.** Independently verify `f8f66ddd` on
`codex/tmc2208-production-reliability` before integration or further
M9C work. This is an offline application correction. No protocol, firmware,
regulator, shared HIL, checkpoint or operator policy changes.

## What failed

The HIL-6F report at `9db783ea` confirmed the twelve earlier incorrect
approvals were fixed. It also demonstrated a different way to lose evidence.
A CRC-valid status could end with a single `59` byte, `59 14` and 19 value
bytes, or `59 15` and 20 value bytes (hexadecimal headers). In each case
the app lost the fact that a receipt field had started. Reconnect could
clear a general status fault and offer the earlier six of ten for review.
Explicit approval then credited six and left four. No second dispense
was sent in the failure cases.

[The status decoder](../FreeRTOS-interface/Machine_FreeRTOS.py) now
advances past the header only when the complete field fits. On truncation
the cursor still points to the field tag. A recognized `0x59` there
produces `Dispense_result = None`. The decoder never searches inside
values or guesses the session or count.

| Input during a pending or held dispense | Result |
| --- | --- |
| Receipt omitted or `0x59` inside another field | No receipt key. Continue normal verification. |
| Truncated receipt, invalid value or duplicate receipt fields | The existing fault path revokes the live writer before ordinary session filtering, including during Clear and shutdown. The original intent or durable hold blocks approval, credit and further dispensing through restart. |
| Clean matching six in a separate status | Keep waiting for a verified transition. Explicit approval can then credit six once and leave four. A valid unrelated session cannot dispute the original count. |

The [approved release rules](m9b2_review.md#release-conditions) still
require a later acknowledged non-dispense command and synchronized completed
idle, or orderly shutdown and a verified new session in the same live app.
Clear or a lone idle frame cannot release the hold. If delivery remains
unresolved, preserve the plate, original folder and incident evidence.
See the [operator workflow](m9b3_review.md#operator-workflow).

## Verification

The unchanged HIL-6F review packet produced identical case names and
baseline outcomes to the independent `clean-candidate` run. All runs below
used `--runxfail`. There were zero skips, expected failures or test errors.

| Packet group | Baseline `dee47a29` | Candidate `f8f66ddd` |
| --- | --- | --- |
| Five suites with the approved transition contract | 76 passed | 76 passed |
| Reader probes including first result, held result and bursts | 62 passed, 12 failed | 74 passed |
| Threaded Qt connection button | 4 passed, 6 failed | 10 passed |
| **Total** | **142 passed, 18 failed** | **160 passed** |

The [reader regressions](../tests/test_recovery_reader_boundaries.py)
cover all 21 incomplete prefixes of the 22-byte receipt field, ambiguous
evidence before and after ACK, during shutdown and in the new session,
storage failure, abrupt child termination, two fresh opens, rejected
approval and blocked direct and queued sends. The [Qt regressions](../tests/test_dispense_operator_workflow.py)
exercise ordinary disconnect and reconnect. Both use simulated serial
traffic and disposable files. The 24 application suites passed 695
cases, including all twelve suites named in HIL-6F.

A separate comparison exercised 655,872 synthetic status bodies across
all one-byte tags and declared lengths, with and without a prior valid
receipt. The only changes were 16,770 newly exposed unusable receipt
markers. Values containing `0x59` stayed opaque. An extra byte beyond a
complete value begins a new field. This comparison checks decoded output
only. It makes no claim about physical delivery, timing or whether a
controller has emitted such a frame.

## Independent replay and rollback

1. Follow the reliability handoff in `docs/hil_6f_verification.md` at
   `9db783ea` on `codex/python-hil-framework`. Export the candidate app,
   tests, tools, docs, pytest configuration and firmware Core to a fresh
   temporary directory. Overlay only `tools/qualification/hil` and
   `docs/hil_1_inventory.csv` from `4927f3a8`.
2. Copy all seven test files from
   `C:\Users\conar\LabCraft-verification\HIL-6F-4927f3a8-5d169d25\review-pack\tests`
   once. The updated boundary file already includes the contract patch.
   Keep the [historical frozen suite](m9b3_review.md#verification) separate.
3. Select all seven explicitly, including both `hil_6f_*.py` modules.
   Use offscreen Qt, disabled plugin autoload, explicit `pytestqt.plugin`,
   a fresh temporary base and `--runxfail`. Require 160 passes with no
   diagnostic injection. Recheck the application tests on the same source.

Evidence is under `C:\Users\conar\LabCraft-verification\LAB-113-M9B4-f8f66ddd`.
See `verification.json`, commands, logs, JUnit results, comparison script
and `sha256.json`. All 12 entries in the manifest were verified. Its SHA-256 is
`27cc024a174d420375ed761b7d4370806cd489cf055debb1f891d430633772bb`.
The independent packet was read only.

For local rollback revert the documentation follow-up and then `f8f66ddd`.
This reintroduces the approval defect. Preserve all incident files. The
fix cannot reconstruct an earlier discarded receipt or validate a count
already approved by an older app. No device restoration is involved.
