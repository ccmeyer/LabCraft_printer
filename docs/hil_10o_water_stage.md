# HIL-10O Water stage and bench review

**Local staging only.** Keep the D04 parent empty. The [Water run sheet](hil_10h_water_run_sheet.md)
still describes one proposed attended session with the normal Water head in
slot 1 and D05 observations during the same four wells. Do not set up the
machine or use a dry qualification grant. The public request and the timed
runner continue to refuse execution before SSH.

## Check the two revisions

The integration revision contains the normal Production build. In a separate
local bench worktree stage only the existing recorder from the reviewed D03
commit `bb7f59ed`. The [shared checks](../tools/hil_pilot_contract.py)
compare the application to `4853f71f` including the Resume and rack fixes,
firmware sources to `3b7358cb`, and the single v5 stamp and bytes to D03.
The stage must have one parent, change just the tracked binary, carry no
tag and coexist with no pressure admission pin.

Run the local preview from the clean stage.

```powershell
.\env\Scripts\python.exe -B tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --d04-candidate (git rev-parse HEAD) --dry-run
```

Require `reviewed_image` true, both `admitted` fields false and a null
parent. Compare `stage_review` with the exact stage, base, app, firmware,
recorder and helper hashes. A fresh Production build will instead report
`reviewed_image` false. No preview creates a journal entry or grants a flash.

## Bench review

The [helper](../tools/lc001_bench.py) keeps its existing machine check,
administrative lock, group and device policy. Its new UART observation from
[HIL-10N](hil_10n_water_launcher.md) requires the active reservation, an
unchanged character device and a complete empty holder scan. It never opens
the UART. The [session checks](../tools/pi_hil_session.py) now also run at
bench exit after privileges have been dropped. Missing journal evidence or
an unresolved rack hold blocks normal access. Closing a Water session with
a rack record requires a completed restore for that reservation and the
matching released transaction. A lost owner cannot substitute a new
confirmation or use a generic recovery while clearance remains unknown.
Stop for Conary. Keep the journal and restrictions intact.

A separately approved installation must use the exact Git bytes listed by
the preview in the existing root-owned location. Keep a verified copy of
the previous helper. Match the development checkout to the helper before
any trial. No service, rule, group or package change is needed. Follow
the [bench procedure](pi_development_workflow_plan.md) for an idle, released
machine with drives inhibited. Publication, shared checkout use, helper
replacement and temporary restrictions require approval.

For this unpinned Water stage, the host-only lock trial checks the exact
revision on both hosts, CP2102 inventory, the [reviewed D03 and Water
history](hil_10p_water_pilot.md#after-the-hil-10r-refusal) on the same boot,
command UART and restored access with the recovered release digest.
A refused inventory still attempts verified exit. Preserve the failed
result and stop on an unresolved exit. The entry check for an eventual
physical session still requires full replay of the reviewed D03 exception.
The original timing flags and journal are unchanged.

## Verification and rollback

Exercise focused permission, stage and holder tests first, then the
monitored launcher with success, interrupted pickup, corrupt debug,
uncertain clearance and failed postflight. Run operator timing cases on
their own. Check the full affected suites, exact staged bytes, closed
preview and mandatory firmware gates before handoff. A worker now samples
time after reading the heartbeat. A renewal during the read cannot make
a valid observation appear to be in the future. The three-second contact
limit and original deadline still apply.

Keep real operation closed until attended request validation, independent
Windows replay and the final recovery procedure are verified together.
No installed changes are part of this step. To roll back, retain the
evidence, leave the bench branch unpinned and revert the integration
commit and its paired Production binary together to `cc19726e`.
