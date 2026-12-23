# HIL-10N Water launcher and no-device rehearsal

Physical D04 and D05 remain closed. The [monitored adapter](hil_10m_monitored_water.md)
now has a [Pi launcher](../tools/qualification/hil/d04_launcher.py). Both a
direct attended request and a D04 field mixed into another request must fail
before SSH. Keep the preview, lower contract and serial factory closed.

## Pilot integration

The firmware owner retains the lock, attendance, journal, debug capture and
release postflight. The launcher takes one item. It binds the clean published
development revision, LC-001 store, configuration, session paths and released
state to Status. The parent owns the local Wayland panel. Only the spawned
application worker can open the exclusive UART after its existing permit.
The worker runs offscreen and checks the opened device against the locked node.

The [bench helper source](../tools/lc001_bench.py) adds a read-only
`uart-idle` action under the same reservation. The helper checks the node
before and after a privileged holder scan. Incomplete inspection, a changed
device or a holder blocks progress. Check again before restoration and at
postflight. The separate debug reader may still own the CP2102.
A worker exit cannot establish rack clearance. Preserve the recovery hold
when possession or clearance is uncertain. Require trained inspection and
operator intervention before further action. A failed release check or a
missing postflight cannot earn credit.

The [D05 workload](../tools/qualification/hil/d05_history.py) creates a fresh
96-record synthetic history in the session, separate from the Water experiment
and saved machine data. Exercise idle and busy searches, repeat, cancellation
and refresh. These records provide workload only and cannot calibrate a head.

## Three levels of checks

1. During edits, select affected history, launcher, helper and pre-SSH
   refusal cases. Keep the physical gate closed in every public entry point.
2. Run the feedback route and independent interruption, then the monitored
   launcher with simulated success, invalid debug evidence, uncertain rack
   clearance and failed postflight. Use real reader callbacks, Qt events,
   separate workers and fresh journals.
3. Run the affected suites on the committed candidate, check archived LC-001
   geometry, source identity, preview refusals and the required firmware
   build and artifact checks. With separate publication and shared checkout
   approval, rehearse on the Pi using the published revision. Preserve the
   final Status even if the rehearsal fails.

Use the [development workflow](pi_development_workflow_plan.md) in order.
Run Status, Sync and Validate, then Launch with
`-LaunchMode Water -LaunchTimeoutSeconds 360` and a final Status.
Omit `-WaterReviewer` for scripted offscreen responses. The optional named
reviewer uses the Pi panel. Keep applications and updaters closed.

The [rehearsal](../tools/run_water_rehearsal.py) uses a temporary copy,
a simulated controller and a separate simulated worker loss at first Open.
The v2 result requires replay of the recording, four decisions, ten tracked
pairs in each of A1 through D1, all five history phases and simulated release
verification. The interrupted journal must retain a claim without a receipt
or clearance and show recovery required. Retain the recording and journal
digests, device audit and unchanged source and firmware state checks.
Earlier v1 evidence remains historical. Neither version qualifies physical
motion, pressure, head capture, dispensing or recovery.

The sandbox never runs the administrative helper, physical serial factory
or firmware transaction. Before any live admission, review those paths,
lost-owner recovery and the exact recorder image. An installed helper update,
fixture readiness and attended operation require their own approvals.
The paired Production artifact is separate from the recorder.

For rollback retain the external evidence and revert the HIL-10N commit
including its paired artifact to return to `a90d6763`. No installed change
is part of this milestone.
