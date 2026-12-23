---
name: review-code
description: Review a LabCraft patch, commit, branch or pull request for concrete regressions, unnecessary scope, maintenance cost and verification gaps. Use for an assessment of changed code or readiness to merge. Keep broad redesign questions separate.
---

# Review the change against its intended behavior

1. Establish the requested behavior and comparison base. For a branch, inspect the diff from the intended merge base. For local work include staged, unstaged and relevant new files. Preserve the author's work. Review without editing or publishing unless requested.
2. Follow the changed path into its actual callers and consumers. Read the relevant scoped instructions from [the root guide](../../../AGENTS.md#start-in-the-right-place). For each suspected defect, find a reachable input or state and the resulting consequence. Check whether another layer already handles it.
3. Inspect relevant adverse paths, such as rejection, duplicate delivery, cancellation, partial persistence or recovery. Check that simulation stays isolated and a changed authorization cannot silently grant additional operations. Limit the review to affected behavior.
4. Look for a test that would catch the regression. Check that its inputs establish the claimed state and its assertion measures the outcome. Compare the reported evidence with [the required level](../../../AGENTS.md#choose-tests-by-consequence). Reuse existing observations or run a focused local check when it would resolve doubt.
5. Challenge unrelated changes and duplicated machinery by showing the extra maintenance they impose. Keep optional simplifications separate from blockers. Avoid style churn and speculative failures.

Lead with actionable findings ordered by impact. Give the file and line, triggering condition, consequence and smallest useful correction or test. Mark unresolved assumptions explicitly. If no material issue is supported, say so and name any meaningful untested risk. A clean review alone cannot establish release readiness.
