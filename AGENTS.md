# Working on LabCraft Printer

Start with the behavior the user needs. Fix one concrete path through the existing
system, show that it works and stop when the request is satisfied.

## Start in the right place

- For an independent implementation, use a separate Windows worktree and a
  `codex/<change>` branch from freshly fetched `origin/main` or the requested base.
  Reuse a supplied worktree after checking its base. Continue existing work on its
  current branch. Before edits report the absolute path, branch, starting commit
  and status. Protect unrelated changes. Never reset or clean someone else's work.
- Read only the applicable additional guidance. Follow [application](FreeRTOS-interface/AGENTS.md)
  for Qt, controls, machine data and hardware composition, [tools](tools/AGENTS.md)
  for test infrastructure, Pi, state, migration and wrappers, and
  [firmware](firmware/AGENTS.md) for MCU, build, artifact, flash and device
  contracts. Follow each relevant boundary on a cross-layer change.
- Read-only investigation can use an existing checkout. Documentation work needs
  no environment. For Python use this worktree's [Windows setup](docs/windows_worktrees.md)
  and independent `env`. Keep runtime data and test output out of Git.

## Choose a workflow when useful

Load only the skill that helps with the current decision. For routine edits,
proceed directly.

- [Implement a feature](.agents/skills/implement-feature/SKILL.md) from a concrete example.
- [Diagnose a bug](.agents/skills/diagnose-bug/SKILL.md) when the failure is unexplained.
- [Select validation](.agents/skills/select-validation/SKILL.md) when test scope or a verdict is unclear.
- [Review code](.agents/skills/review-code/SKILL.md) for defects in a particular change.
- [Review architecture](.agents/skills/review-architecture/SKILL.md) for recurring costs or competing designs.

## Make the smallest useful change

1. Trace the affected behavior to its owner. Find an existing action, test,
   fixture or runner that already does the closest thing. Extend it. Before
   adding a framework, explain the concrete gap and why an extension falls short.
2. For a nontrivial change, state the intended result, affected files and how
   you'll check it. For mechanical actions, pressure, imaging, timing, data or
   recovery changes, include failure behavior and rollback. Resolve reversible
   details from the repository and proceed without repeated approval.
3. Prefer a small change observable through the public interface. For a bug,
   reproduce it or use a saved failing record first when practical. Cover the
   relevant failure as well as the working path. Avoid unrelated cleanup,
   speculative abstractions and new milestone documents for routine work.
4. If a decision requires the operator, identify the specific missing fact or
   permission once. Keep working on independent parts. Do not invent a blocker
   from an example, an old milestone or a precaution you chose.

## Extract a component

- Start from the [code map](docs/repo_map.md). For coordinated work use the
  [application plan](docs/application_restructuring.md). Give each shared file
  one writer. Each implementer owns the tests for their change.
- Run the same behavior checks before and after the move. If the baseline
  fails, isolate that cause first. Keep fixture repairs and product fixes
  separate from the move. Preserve callers and assert the reason for a refusal.
- Review a coherent batch once. Focus on concrete regressions, missed behavior
  and interactions with other changes. Recheck affected paths after fixes.
  Record unrelated observations without expanding the batch.

## Choose tests by consequence

Run the smallest check that can expose the mistake. Add another check when the
change affects that boundary, the first result is inconclusive or you need
evidence the current layer cannot provide. A path name alone never sets scope.

| Changed behavior | Start here | When to expand |
| --- | --- | --- |
| Documentation, examples | Check diff, links, referenced commands and rules together. | Check source comparisons if a frozen workload includes the edited paths. |
| Python analysis, report or assertion | Replay a saved observation and a relevant counterexample. | Collect new data only for missing evidence or a changed measurement. |
| Python HIL sequence with supported commands | [Preview and rehearse](tools/qualification/hil/README.md) the affected case and its failure path. | Use guarded hardware for physical claims. No rebuild for Python-only changes. |
| UI, app state or persistence | Test the changed behavior. For a workflow, reuse the [app simulator](docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane). See [focused recovery checks](docs/repo_map.md#rack-and-print-recovery) for rack and print interruptions. | Exercise affected persistence, cancellation, interruption or transport boundaries. |
| Supervisor, access, flash orchestration | Use fake SSH, subprocess or state tests for the affected success and refusal paths. | Check cleanup and recovery on changed transitions. Verify exact artifacts before actual deployment. |
| Firmware source, firmware build or artifact generation, MCU-side protocol or self-test contract | Iterate with focused host tests. Run the [combined Debug checks](firmware/AGENTS.md#required-local-validation) before committing the firmware milestone. | Exercise both sides of a changed interface. Qualify physical effects separately. Host-test-only edits need the relevant host tests. |
| Integration or release | Cover interacting changes at integration. Before releasing to users follow the [complete release checks](docs/release_process.md#release-test-coverage). | Account for every applicable suite, platform, fixture and hardware result. Report missing evidence explicitly. |

For example, from the repository root run
`.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_array_pause_dispatch.py')`.
For a shared file, [find tests by behavior](docs/sil_virtual_workflow_operator_runbook.md#find-a-focused-test)
with `--recommend-changed --focus pause` or another relevant term. Pick the
smallest check that can expose the mistake. If nothing matches, look for a
direct test. Avoid a full run on each local iteration.

## Judge the result

State what failed before changing code. Separate product behavior, test or
evidence problems, observations and machine state. A harness failure before
the behavior ran leaves that behavior unverified. Assert outcomes such as
“refused before SSH” or “one saved well credit.” Require exact wording,
ordering or timing only when it is part of the requirement.

Use the [existing metric levels](tools/qualification/analyzers.py). Record
informational values. Warn on provisional thresholds. Fail a claim on a
validated acceptance limit, a violated requirement or missing required proof.
Keep protective deadlines, stop conditions and evidence checks effective.
Do not invent thresholds, waive limits by percentage or tune them to pass.

Record an incidental deviation with its context and evidence. Defer investigation
unless it threatens correctness, safety, the intended result or an agreed
performance goal, or the applicable qualification requires it before sign-off.
For example, record an unexplained extra 10 ms after a verified shutdown. A
missed stop, failed Home or uncertain credit blocks dependent actions.
Preserve actual runner verdicts and required reviews even when the functional
part succeeded. Do not turn every warning into a new project.

## Use the authority already granted

- Local changes and offline checks need no printer approval. Shared Pi use,
  flashing and hardware operations require their respective scope. Use the
  [Pi procedures](docs/pi_development.md) and the applicable guarded wrapper.
  Keep production read-only during development. Default to simulated hardware.
- Obtain the fixture, clearance, attendance and intended operating scope once
  for an attended session. Honor the user's stated bounds and end condition
  across turns. Within that scope and the runner's supported limits, proceed
  through tests, edits, repeats and retries. A new test name, commit or script
  version alone is no reason to ask again. Verify each actual revision and
  resulting commands automatically.
- Ask only for a changed scope or setup, an expired or exhausted grant, lost
  attendance, a required new observation or unresolved safety or recovery state.
  Initial clearance cannot establish later pickup or return. If the runner
  requires a new grant, name the exact constraint. Never fabricate confirmations,
  reuse spent permits or convert a simulated approval into live authority.
- SAFE is non-actuating. Never run FULL or actuating HIL unattended. Use the
  authorized close and verify released firmware, SAFE and final Status.
  **If position, load or clearance is uncertain**, preserve the hold and evidence.
  Follow [rack recovery](docs/rack_transfer_recovery.md) before any dependent
  retry, reset, motion or restoration. Never bypass a guard or edit durable
  state to force a pass. Do not launch either app while recovery is unresolved.

## Finish

- Preserve protocol formats, opcodes, payloads and parsing unless the user
  requests a protocol change. Protect machine data and evidence. Git alone
  cannot prove installed firmware.
- Update the one current procedure that owns changed behavior. Update its
  index only when navigation changes. Keep history distinct from instructions.
- Keep commits coherent. Exclude environments, caches, logs and transient
  outputs. Follow the [release procedure](docs/release_process.md) for metadata,
  bundles and tags. Never move published tags. Obtain explicit release authority
  before pushing `main`, `stable` or release tags.
- Report the result, checks actually run, gaps and any remaining risk or
  rollback action. Distinguish simulation from physical verification.
