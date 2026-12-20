# Prompt for the reliability task

> **Historical record.** The eleven original findings now pass their offline
> checks. See [HIL-6C.1](hil_6c1_verification.md) for current results and the
> [updated reliability handoff](hil_6c1_verification.md#reliability-handoff).

Continue on `codex/tmc2208-production-reliability` with your completed
`8f91307c` recovery fix and `e9e26778` calibration checks. The original
pre-retirement 10-then-6 case now passes. Keep that fix. Hold M9 acceptance.

Use `codex/python-hil-framework` as a read-only reference. Read
[HIL-6A/B](hil_6_review.md) and [HIL-6C](hil_6c_review.md). The matching
tests are `tests/test_hil_reliability.py`, `tests/test_hil_experiment_recovery.py`
and `tests/test_hil_tracked_array.py`. Port the relevant cases to your
own worktree with its own app imports. Reproduce them without expected
failure masking. Do not merge the HIL branch or edit its checkout.

1. **Recovery first.** Fix B1, B2 and C1 together at the design level.
   Compare buffered contradictions even after retirement, before dispatching
   the next well. Prevent review after a partial-first conflict when creation
   of the conflict file fails before writing any bytes. Block a repeat
   allocation when an ACTIVE plate loses its first checkpoint. Preserve
   valid first starts, identical duplicates, old-session rejection, one-time
   review and historical volume estimates. Never guess or replay delivery.
2. **Transport.** Fix B3 and B4. Gate direct Resume on verified transport
   state and keep ordinary work blocked after an unconfirmed Clear. Preserve
   protective stop and pause. Test B5 with HELLO during queued, paused and
   in-flight work. Ensure a new session cannot release old work or claim
   idle prematurely.
3. **Experiment integrity.** Fix C2–C4. Invalidate the runtime after rollback
   if historical revisions changed. Reject stale calibration results between
   worker validation and Qt delivery. Block draft edits, resets and
   finalization when an orphan conflict stage exists.
4. **Pressure.** Verify A1 and A2 through the actual task transitions.
   Preserve outstanding response limits across pause. Distinguish an
   interrupted home from a second limit while retaining repeat-home
   protection. Correct confirmed problems with tests for both channels.

Use separate, reviewable commits. Check storage compatibility and rollback
before changing durable formats. Follow the repository instructions, run
focused tests and the required firmware gate for firmware changes, and
report each finding's disposition, commit, test evidence and remaining
hardware verification. Work offline with disposable data. No Pi access,
flashing, physical operation, pushes, protocol changes or release actions.
Leave HIL review and the pressure timing experiment to the HIL task.
