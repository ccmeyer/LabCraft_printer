---
name: implement-feature
description: Implement a requested LabCraft capability or change to user-visible behavior. Use for feature work where an end-to-end example can guide the code, from UI and reports to device commands. For an unexplained failure, diagnose the bug first.
---

# Implement one observable change at a time

1. Turn the request into a concrete example. State the starting condition, user action and observable result. Identify what must remain unchanged. Resolve minor choices from existing conventions.
2. Find the closest working example and its test. Trace only the affected path in the [code map](../../../docs/repo_map.md). Look for an existing action, model operation, command, report or fixture to extend. Put the change where the decision already lives.
3. For testable behavior, write or adapt one focused test through a public interface. See it fail for the expected reason. A broken fixture tells you nothing about the feature. If existing coverage already shows the gap, use it.
4. Make that example work with the smallest coherent edit. Run the check again. Add the next example only when it exercises another requirement or a consequential failure mode. Keep unrelated refactors out.
5. Simplify while the checks pass. Before introducing a shared abstraction, show which existing complexity it removes and how a second concrete caller would use it. Follow the [validation table](../../../AGENTS.md#choose-tests-by-consequence) for any wider checks.

For example, to display the number of completed wells after an interruption, start with a saved run. Show the credited wells and keep the pending well visibly unresolved. Use the existing checkpoint reader. Reproduce the display locally without moving the printer.

Finish with what changed, the evidence for it and any remaining limitation. Avoid a separate plan or report file for ordinary work.
