# Tools and test infrastructure

Use the [root decision table](../AGENTS.md#choose-tests-by-consequence) for test
scope. Read the procedure for the operation you are changing. Keep PowerShell
thin and validation in testable Python.

## Reuse the closest test path

| Need | Existing starting point |
| --- | --- |
| App workflow and visible effects | [SIL actions and suites](../docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) |
| Python printer sequence, simulation or recorded data | [HIL case guide](qualification/hil/README.md) |
| Commands over the application transport | [App–MCU suite](qualification/app_mcu_suite.py) and [Water bootstrap](qualification/hil/d04_development.py) |
| Thresholds, reports and qualification campaigns | [Analyzer](qualification/analyzers.py), [campaign runner](qualification/campaign.py) and [operator procedures](../docs/qualification.md) |
| Windows setup and test output isolation | [Worktree guide](../docs/windows_worktrees.md) |

Keep a case focused on its inputs, actions and independent observations.
Reuse session, transport, evidence and recovery code. A change to analysis
alone should work on saved data. Version a changed check and preserve the
original result. Keep reviewed workloads identifiable. A new case or local
simulation never grants access to a physical machine.

## Shared Pi and supervision

- Follow the affected path from [Windows wrapper](../docs/pi_development.md)
  through supervisor, SSH, Pi worker, entry point and postflight. Validate
  requests again on the Pi immediately before use. Preserve schema compatibility
  or provide an explicit migration and reject unknown versions.
- Windows setup and test wrappers stay local. Keep the production checkout and
  interpreter read-only, the development checkout clean and detached at the
  pushed revision, and machine data bound to the verified external store.
  Never install shared dependencies to resolve a mismatch.
- Use explicit external roots for requests, uploads, runtime, state and
  evidence. Reject traversal, broad roots and ambiguous containment. Compare
  worktrees, configuration, data, interpreter, firmware state and related
  processes around mutations and launches.
- Check for competing application, updater, DFU, flash or HIL processes.
  Signal only owned process groups, with bounded escalation and recorded
  cleanup. Exercise changed refusal, interruption, cleanup and recovery paths
  with fakes before relying on them.
- Distinguish permission, machine-verifiable checks and new physical actions.
  Use [existing confirmation handling](run_selftest.py) only where supported.
  Keep operator observations interactive. Never infer authority from example
  text, saved evidence or a request from another session.

## State and recovery

Use the [firmware procedure](../docs/pi_firmware.md). Transitions must be
atomic, compare-before-write, monotonic and allowed by the state graph. Write
an external receipt for each transition. Record `recovery-required` before
flash. Publish `development` or `released` only after exact artifact verification,
successful flash and strict SAFE. Preserve unresolved holds. Never provide a
manual state override or report readiness based on Git.

When changing a wrapper, update its help and owning procedure together.
Preserve the original reader for historical receipts. Confirm that tests make
the intended distinction between an unpinned preview and an admitted request.
