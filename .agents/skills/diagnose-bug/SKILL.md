---
name: diagnose-bug
description: Investigate a LabCraft defect, failed test, intermittent regression, blocked launch or unexpected run result. Use when the cause is unknown or previous fixes did not resolve the symptom. Distinguish a product fault from a fixture, harness or evidence problem.
---

# Trace the first divergence

1. Recover one failing example and its context. Use the original input, revision, configuration and last confirmed state. Retain the raw record. For physical failures, check the [session and recovery rules](../../../AGENTS.md#use-the-authority-already-granted) before considering another attempt.
2. Establish how far the run got. Trace the first difference between expected and observed behavior. Separate setup, action, device feedback, saved state, analysis and teardown as needed. A later cleanup error can hide an earlier failure.
3. Pick the cheapest observation that distinguishes plausible causes. Compare a nearby good run, [replay an existing record](../../../tools/qualification/hil/README.md#try-it-locally) or isolate one boundary with the existing fake. Change one variable. If the evidence contradicts the explanation, discard it before adding another patch.
4. If asked to fix the defect, demonstrate it with a focused regression check where practical. Correct the responsible code or fixture, repeat the original observation and verify the closest counterexample. Remove speculative changes you introduced. If successive fixes fail, revisit the assumed contract and ownership.
5. Report the demonstrated cause or the remaining uncertainty. State what actually ran, what is still unverified and which observation would resolve it. Keep the [recorded verdict and incidental observations](../../../AGENTS.md#judge-the-result) separate.

For example, if a wrapper refuses a request before SSH but a test expects different text, check which admission state the fixture supplied. Verify no transmission occurred. Keep a reason-specific assertion only where the test establishes that reason. Never make the wrapper accept an invalid request just to satisfy the test.
