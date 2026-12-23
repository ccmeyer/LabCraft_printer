# Qt application and machine control

Use the [root test selection and session rules](../AGENTS.md). Trace the
parts of the path affected by the change, from a user action through the
controller, model, communications and relevant firmware handler. Explain a
boundary when it affects the result. Keep behavior in its existing owner.

## Application workflows

- For a user workflow, look for an existing [Qt action](../tools/virtual_workflows/actions.py),
  [page driver](../tools/virtual_workflows/page_drivers.py) or [SIL scenario](../docs/sil_virtual_workflow_operator_runbook.md).
  Use real user controls to prove UI behavior. A controller-only test cannot
  prove that the button, dialog or event wiring works.
- Share the intended steps and observable outcomes where semantics match.
  “Stop After Well” and a controller pause during an active well have different
  completion boundaries. Check the expected saved credits on resume. Never
  replay an uncertain well, infer liquid volume from counts or edit checkpoints.
- For hardware effects, inspect dispatch, queue, timing and cancellation.
  Identify safe input bounds and the state after rejection, interruption or
  disconnect. Check that a rejected command cannot still be dispatched.

## Runtime and data

- Use explicit external data roots. Validate the development store marker,
  identity, active pointer and authorized root. Never infer the store from the
  working directory, seed or fall back to production, or revive legacy `local/`.
- Use guarded transactions for configuration, location, plate, obstacle,
  settings and calibration changes. Preserve backups, validation, atomic
  replacement, target verification, recovery and additive history. Preserve
  every plate coordinate and before/after evidence. Apply configured review
  bounds. Do not rewrite migration records or canonical JSON directly.
- Simulation uses isolated dependencies and session data. Never import, probe
  or instantiate physical serial, GPIO, camera, balance or DFU dependencies
  through a simulated path. Keep hardware access in the guarded composition.
- A hardware-capable launch needs explicit enablement, both confirmations and
  short-lived authorization bound to operator, commit, store, firmware state
  and artifacts. Revalidate at bootstrap. Updates, rollback, release switching
  and in-app flashing stay blocked in all development modes.
- When changing these boundaries, test the affected refusal and isolation
  properties as well as the permitted path. Use [Pi development](../docs/pi_development.md)
  for a shared target.
