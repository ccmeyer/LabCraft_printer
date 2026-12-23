---
name: review-architecture
description: Assess a LabCraft design, recurring change cost, proposed refactor, overlapping frameworks or new abstraction. Use when deciding what to reuse, simplify, consolidate or retire across components. For defects in a specific diff, use code review.
---

# Evaluate the cost of the next change

Review first. Keep the checkout unchanged unless implementation is requested.

1. Pick a representative task the current design makes difficult. Trace it from the caller to its observable outcome. Use the [code map](../../../docs/repo_map.md) and one real test. Identify who owns each decision, where state crosses a boundary and what must be edited together.
2. Try a second realistic variation on paper. Change one input, step or check. List the edits, duplicated rules, setup and evidence each variation needs. Distinguish measured costs from estimates. Separate intrinsic device or recovery requirements from friction introduced by tooling.
3. Compare keeping the design, extending an existing path and the smallest useful alternative against the same examples. Consider caller effort, failure isolation, compatibility, test speed and what can be deleted. Prefer a small interface that hides real complexity. Challenge a new layer that simply forwards calls.
4. Check semantic differences before merging paths. For an app workflow, compare [Qt actions](../../../tools/virtual_workflows/actions.py) with the [existing Python cases](../../../tools/qualification/hil/README.md). Share intent and checks when their meaning matches. Preserve simulation isolation, physical admission and evidence ownership.
5. Recommend one direction. Name what stays, changes or retires, the main tradeoff and the smallest reversible experiment that could disprove the recommendation. Include a migration boundary for existing callers or recorded results. Stop there unless asked to implement.

A useful design makes the second change easier to explain. A lower file count alone is weak evidence.
