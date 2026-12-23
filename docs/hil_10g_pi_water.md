# HIL-10G offscreen Water rehearsal

> This page records the original 20 µL control. The [HIL-10H run sheet](hil_10h_water_run_sheet.md)
> covers the current 200 µL nominal fixture and optional Pi screen review.

Use this mode to check the Windows-to-Pi launch and Qt process handling
with the configured LC-001 development data. Everything that would touch
a device is simulated. This mode cannot run an attended D04 campaign,
collect hardware evidence, or change firmware. No head or plate is needed.

## Run

Use a clean Windows worktree at the exact approved, published rehearsal
commit. Reserve the shared Pi development checkout. Close other LabCraft
apps and updater jobs. Follow the [development workflow](pi_development.md#development-app-against-machine-data)
with the same host, identity, operator and a fresh external output root
for each action. Run Status, Sync and Validate in order and check the
reports. Require the configured LC-001 store and verified released
firmware. Do not change the shared interpreter or the store to clear a
failure. Run Launch with the fixed Water mode and then Status even if
Launch failed.

```powershell
.\tools\run_pi_development.ps1 -Action Launch -LaunchMode Water `
    -PiHost $PiHost -SshIdentityFile $Key -Operator $Operator `
    -LaunchTimeoutSeconds 360 -OutputRoot $LaunchEvidence
```

The supervisor uses the configured paths only. No auto-close timer,
hardware grant, manual data-root override or real operator responses
are accepted. Keep enough free memory for a temporary copy of the
development store and at least 1.5 GiB of headroom.

## Isolation and observations

The wrapper repeats validation. The [Pi supervisor](../tools/pi_water_sandbox.py)
checks the idle journal under the shared machine lock, captures the
protected inventories and starts one bounded process group. Bubblewrap
provides a read-only host, private devices, no network and temporary
storage. The configured store is exposed read-only at a private input
path. A new memory filesystem covers its original path. The
[runner](../tools/run_water_rehearsal.py) verifies these mounts and
checks every copied file against the validated inventory before opening
the application. No marker is rewritten. Only the external evidence
directory is bound writable from the host.

The runner reuses [the Windows application test](hil_10f_development_water.md)
and the same app controller, saved-target checks, machine reader, session
owner and Qt worker. Scripted offscreen dialogs check fixture, first
Open, loaded clearance and withdrawal. A simulated 20 µL head and 10 nL
calibration exercise slot 1 pickup, A1 through D1, Pause and Resume at B1,
four credits of ten pairs, parking, return and five isolated history
lookups. The Qt dialogs test scripted responses. Human response time,
the main window, actual liquid, physical travel and live history remain
outside this evidence.

A second independent worker exits at the first Open. Its simulated session
must stay blocked with a pending rack transfer and no restore. The
temporary copy disappears when the sandbox exits. This is never a reason
to clear a real rack marker or HIL journal. For a physical interruption,
stop for Conary when possession or clearance is uncertain.

## Review and rollback

Review the Windows status reports and the referenced Pi session directory.
Check `water.json`, `application.log`, `system-calls.log` and
`simulation/result.json`. The normal recording and SQLite copy are in
`simulation/route/`. Match the commit, store, machine and copied tree.
Require the recorded interruption, no forbidden device access, clean
process exit and identical inventories including both stores, firmware
state, packages, checkouts and workflow binding. A timeout stops only
the owned process group. Retain failed evidence and resolve any drift
before another launch.

The workflow changes no application or firmware source. Revert the
HIL-10G commit including its matching Production artifact to return to
`5efa6395`. If a checkout rollback is needed, use Sync at the previously
published revision followed by Validate and Status. No flash is needed.
