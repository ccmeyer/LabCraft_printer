---
name: select-validation
description: Choose proportionate LabCraft tests for a change, decide whether simulation, replay, firmware builds or hardware are needed, interpret warnings and test failures, or check release coverage. Use when the right scope or meaning of evidence is unclear.
---

# Choose evidence for the specific claim

1. Identify what could break and the smallest observable result that would reveal it. Use the [test selection table](../../../AGENTS.md#choose-tests-by-consequence). Distinguish a local iteration, integration of interacting changes and a release to users.
2. Pick the [closest existing check](../../../docs/repo_map.md#choose-an-existing-test). Run it for implementation or verification. When extracting code, run it before and after the move. If asked for a plan, provide the command and the condition for expanding it. Stop expanding once the evidence answers the question.

| Question | Useful first check |
| --- | --- |
| Does a changed check reject corrupt data? | [Replay](../../../tools/qualification/hil/README.md#change-a-test) a known run and a controlled bad input. |
| Does a user action reach the right state? | Select the relevant [Qt scenario](../../../docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane). Inspect the actual control and its effect. |
| Does a button send the right command and wait for the right reply? | Follow the [Qt and fake serial example](../../../tests/test_regulator_recovery_workflow.py). Check what is written, which reply permits progress and what stays blocked. |
| Does a wrapper refuse unsafe input? | Use the existing fake transport and check for side effects. |
| Can this candidate ship? | Reconcile the [release inventory](../../../docs/release_process.md#release-test-coverage), including opt-ins, skips and unavailable fixtures. |

For example, start a local Pause dispatch check from the Windows checkout with

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_array_pause_dispatch.py')
```

Escalate to physical testing only when an unresolved claim needs real hardware.
Apply [session scope](../../../AGENTS.md#use-the-authority-already-granted) once.
Check the actual runner limit and remaining permission. A changed test revision
alone does not require renewed consent. A required new observation, spent grant
or uncertain machine state changes the decision.

Interpret results using [the existing metric policy](../../../AGENTS.md#judge-the-result).
Keep a provisional timing excursion in the run notes unless its consequence
or an applicable sign-off rule warrants investigation. Protect validated
limits regardless of the size of the miss. If setup prevented the action,
report that claim as unverified. Preserve any stricter recorded verdict.
State what passed, what remains open and why any wider check is needed.
