# HIL-6F.1 | Independent M9B.4 verification

**B08 passed independent offline verification on `f8f66ddd`.** The 18
incorrect approvals from [HIL-6F](hil_6f_verification.md) reproduced on
the parent. All 18 stayed unresolved on the fix. Both valid release paths
still work. The reliability branch is ready for local integration with
the release-test update described below. No branches were merged.

## What changed

The only application change from `dee47a29` to `f8f66ddd` is in
`FreeRTOS-interface/Machine_FreeRTOS.py`. The decoder now waits for a
complete tag, length and value before advancing to the next field. When
the first incomplete field begins with receipt tag `0x59`, it preserves
an unusable result. The existing machine handler can then revoke review
before shutdown or reconnect clears ordinary transport faults. A missing
receipt and bytes inside another field still behave as before.

We used the clean HIL tree at `f114ea55` and fresh disposable Git exports.
The HIL and reliability evidence manifests matched their recorded digests. The parent
and candidate used byte-identical copies of all seven HIL-6F packet files,
the HIL framework and inventory from `4927f3a8`, and their own application
and Core. A separate candidate export ran the application tests without
the packet overlay. All runs used CPython 3.13.14, offscreen Qt, explicit
pytest-qt, disabled plugin autoload, isolated temporary folders and
`--runxfail`. No diagnostic injection, skips or test errors.

| Verification | Parent | M9B.4 |
| --- | ---: | ---: |
| Revised HIL release and integration suite | 76 passed | 76 passed |
| HIL-6F reader and saved-plate checks | 62 passed, 12 failed | 74 passed |
| HIL-6F threaded connection button | 4 passed, 6 failed | 10 passed |
| **Original seven-file review packet** | **142 passed, 18 failed** | **160 passed** |
| Additional HIL-6F.1 fragment checks | 19 passed, 44 failed | 63 passed |
| 24 application suites, including the real reader thread and shutdown callbacks | — | 695 passed |

The 160 test names and the 18 baseline failure messages match the original
independent run. The application case names and outcomes match the
reliability run. Counts below overlap these suites.

## What the plate files showed

- Across 77 first-receipt, late-receipt and button cases, 18 changed from
  six credited in A1 and one approval to zero and no approval. B1 remained
  zero. Six cases involved the first receipt, six a held result and six
  the threaded connection button. A failed first result can leave an
  attached intent in the printing checkpoint. A held partial stays
  uncertain. Neither permits activation or inferred credit after restart.
- Twelve clean controls in those groups retained exactly one approval
  for six and four remaining at unchanged calibration. Declining preserved
  the original bytes. A repeat decision was unavailable. The only dispense
  sent in the malformed cases was the original one.
- A conflicting ten and six in either order blocked the next well. A
  matching full result advanced once after the reader drained. An actual
  replacement failure at observation, hold or release blocked recovery.
  The release failure occurred on the third replacement after the later
  command ACK and synchronized idle. Duplicate idle and shutdown did not
  retry the write.
- The single and buffered callback probes each made five checkpoint saves
  before the next dispatch. Parent measurements were 31.647 and 29.490 ms.
  M9B.4 measured 28.831 and 30.786 ms. These are isolated desktop
  observations with no inference about physical throughput.

## Additional checks

[The new opt-in module](../tests/hil_6f1_fragments.py) exercises a complete
CRC-valid status with an incomplete inner field separately from a valid
outer frame split across serial reads.

| Probe | Candidate evidence |
| --- | --- |
| Every two-read split | 5,259 split positions across 27 frames. No early decode, byte loss, CRC fault or extra frame. All 21 incomplete receipt prefixes and a declared length of 255 produced an unusable marker. |
| Delayed CRC between BYE_ACK and BYE_DONE | The same 27 variants ran through a held six, orderly reconnect and fresh plate loads. Nothing changed on disk before the trailing CRC arrived. A missing receipt, an opaque value containing receipt bytes and a matching six preserved legitimate review. |
| Idle with unread trailing evidence | Nine variants delivered a later acknowledged WAIT, then an idle frame plus another status in one burst. With 90 bytes buffered, review stayed blocked. After drain, the malformed and competing receipts still blocked credit. |

The parent failed 22 decoder and 22 shutdown cases. These are additional
observations of the same lost-marker defect. The nine reader-backlog
controls passed on both revisions.

## Integration handoff

The dry preview combined HIL `f114ea55` and reliability `4ba2d0f8` in a
temporary Git object directory. The latter adds documentation only after
`f8f66ddd`. Git combined README cleanly. The preview's application tree
matched M9B.4. Firmware and tools matched HIL. The preview left both worktrees, the shared index and branch references unchanged.

**Apply the prepared transition patch once at integration.** Without it,
the seven focused historical release cases still give four passes and
three failures. Two expect release on local disconnect and one expects
matching Clear reports to release a partial. The local request and old
sequence remain insufficient. The approved proof requires a later
non-dispense ACK and completed idle or matched shutdown followed by
a new, synchronized session. WAIT is a test stimulus only.

The patch is `review-pack/transition.patch` under the original
`HIL-6F-4927f3a8-5d169d25` evidence folder. Its SHA-256 is
`9c470cc8ce44be77b8c297c8b3f2c1ee42323b6844cc71b3f83f559c098d9705`.
It changes only `tests/test_hil_recovery_boundaries.py`. After application
in the temporary preview, all seven test files matched the original
packet after normalizing line endings. Keep the frozen 75-case outcome
separate. Do not update the release assertions against the older HIL app
in isolation.

The original patch adds one blank line at EOF. At integration use
`git apply --whitespace=fix` with that patch. In a fresh export this
removed only the final blank line after newline normalization. All 23
boundary cases passed again. The original packet stayed unchanged.

The updated preview passed **379 tests** in one run. These were the 160
packet cases, 63 fragment checks and 156 application reader and operator
cases. Repeat on the actual integration commit, explicitly selecting all
three `hil_6f*.py` modules alongside the five packet suites and two
application suites. The three opt-in files target the candidate contracts.
The existing HIL branch still contains the older application.

## Evidence and limits

The external folder is
`C:\Users\conar\LabCraft-verification\HIL-6F1-f114ea55-f8f66ddd`.
See `comparison.json`, `plate_checks.json`, `preview.json`, per-run
commands, logs, JUnit and `sha256.json`. The original seven files and
their manifest were read only. The new module is separate from that
packet.

No Pi, hardware, production checkpoint, firmware build, release artifact
or pressure setting was touched. The tests cannot validate delivery on
a physical plate or reconstruct a receipt discarded by an earlier app.
Keep suspect historical plates on hold. The [HIL-6G pressure findings](hil_6g_qualification.md)
remain independent. No M9C or hardware sign-off follows from B08.
Reverting this milestone removes only the verification note and the
additional opt-in module. Retain the external evidence.
