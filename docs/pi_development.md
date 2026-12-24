# Pi development from Windows

Use only the operations authorized for this task. A simulated app still uses
the shared Pi. For local UI work start with [Windows simulation](simulation.md).
For provisioning a new Pi use [setup](pi_setup.md).

| Task | Route |
| --- | --- |
| Inspect a shared target | Use Status and read the blockers. Preflight turns blockers into a nonzero exit. |
| Launch with simulated dependencies | From a clean pushed revision use Status, Sync, Validate, then Launch. Configure only the first binding. |
| Flash or restore | [Firmware and recovery](pi_firmware.md) |
| Run an attended test | [Specific profile](pi_profiles.md), [Water](hil_10p_water_pilot.md) or [hardware launch](pi_firmware.md#attended-hardware-development-preflight) |
| Check isolation or investigate a historical result | [Isolation requirements](pi_development_workflow_plan.md#safety-and-isolation-invariants) and the relevant record there |

Use the verified host, key, operator and external data location for this deployment.
The commands use example values. Run them from the repository root. The production
checkout `/home/labcraft/LabCraft_printer` and shared environment are read-only.
Use the [Pi development wrapper](../tools/run_pi_development.ps1) to manage
the detached checkout. Never repair a blocker by writing production data,
changing installed packages or editing state.
Use the wrapper's external evidence and compare protected state on exit.

## Development app against machine data

### Inspect the target

The first read-only status action inventories both checkouts, the shared
interpreter, running processes and store evidence without changing the worktree.

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Status `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519
```

Use `-Action Preflight` when a nonzero exit is required for policy blockers.
`Status` still records blockers but exits zero after a complete collection.
Use `-DryRun` to display the intended target and paths without SSH or report
creation. JSON evidence is written beneath the ignored
`verification_reports/development-workflow/status/` root.

### Check access from the actual operator environment

Run `Status` from the agent session that would oversee the test, with the
same verified Pi address, identity and external workflow configuration. Do
this before staging a fixture or requesting an attended grant. A preview
checks arguments only. An inventory collected in a separate PowerShell
window proves connectivity for that window alone.

| Observation | Next action |
| --- | --- |
| `ssh_connect_denied` | The connection failed before authentication. Check outbound SSH policy for this task and the specific Pi and port. Leave working credentials alone. |
| `ssh_host_key` | Verify the printer identity independently. Keep host key checks enabled. |
| `ssh_authentication` | Check the verified account, identity selection and key access in this environment. |
| Current inventory received | Compare the machine UUID, selected development store, protected and development revisions, running processes, firmware role and blockers before any next operation. |

If managed policy prevents direct SSH or rejects the request before the
wrapper starts, use an approved local session with access to that printer.
Do not change network policy, install a relay or widen access from the test
runner. Recheck `Status` there. The check grants no permission to flash or
move the machine. During an interrupted run, use the original receipt and
[recovery procedure](pi_firmware.md) before any new launch.

### Sync the pushed revision

After committing and pushing a development branch, create or update only the
dedicated Pi development worktree at the exact Windows commit:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Sync `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -DevelopmentMachineDataRoot "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development/main-65ba38df-machine-data"
```

`Sync` requires a clean, pushed Windows HEAD and clean Pi state. It fetches the
configured upstream ref, selects the exact commit in detached mode under
`/home/labcraft/LabCraft_printer-dev`, and proves that the protected checkout,
retained worktrees, shared interpreter, running processes, and development
machine-data evidence did not change. It never resets, cleans, deletes, or
switches the protected production worktree.

### First binding only

If the development store has not been provisioned, see [store preparation](#prepare-a-development-data-store).

After the first successful `Sync`, bind the shared interpreter and the intended
development store explicitly:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Configure `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -DevelopmentMachineDataRoot "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development/main-65ba38df-machine-data" `
  -Operator "Operator Name"
```

`Configure` requires the Pi development worktree to be clean, detached, and at
the exact pushed Windows commit. It confirms that the tracked root dependency
files are byte-identical in the production and development commits, runs the
production interpreter's version check, `pip check`, and bounded imports, and
fingerprints the installed distributions before and after. It never invokes a
package installer. It also revalidates the development-store marker, authorized
active pointer, and matching machine identity before atomically creating:

```text
/home/labcraft/.config/LabCraft/development_workflow.json
```

The external file contains only explicit paths, machine/store identifiers,
dependency evidence, and configuration provenance. It is outside every Git
worktree, so a branch or checkout change cannot redirect the development app to
another store. An existing different or invalid file is never overwritten.

### Validate the binding

On later sessions, validate and reuse that binding without repeating or guessing
the machine-data path:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Validate `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Operator "Operator Name"
```

If validation reports a dependency mismatch, do not install packages into the
shared production environment. Either restore matching dependency declarations
for this workflow or use a later, separately approved isolated-environment
workflow. If configuration or store evidence is invalid, preserve the JSON
report under `verification_reports/development-workflow/status/` and investigate
the named mismatch; the tool does not repair, replace, or fall back to another
store.

### Launch with simulated hardware

Once `Sync` and `Configure` have succeeded for the current pushed commit, launch
the Pi application in normal visible no-hardware development mode:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Launch `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -LaunchMode Visible `
  -Operator "Operator Name" `
  -LaunchTimeoutSeconds 1800
```

Close the main window normally when testing is complete. `Launch` first repeats
the path-free Slice 3 validation, requires the Pi development worktree to be
clean and detached at the exact pushed Windows commit, and uses only the
persisted development-store binding. It does not accept a machine-data path or
expose a hardware-enable switch. The main window identifies itself as a
development/no-hardware runtime, uses `SimulatedMachine`, blocks every physical
peripheral factory, and disables updater access.

For an unattended smoke qualification, use the offscreen lane with a short
automatic close:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Launch `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -LaunchMode Offscreen `
  -AutoCloseSeconds 5 `
  -LaunchTimeoutSeconds 120 `
  -Operator "Operator Name"
```

The offscreen lane uses Bubblewrap with a read-only host root, private `/dev`,
and no network namespace, while `strace` checks for serial, GPIO, camera, I2C,
USB/DFU, and updater-tool access. Both lanes write logs and launch evidence
beneath the external Pi directory:

```text
/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/sessions
```

The Windows status report records the corresponding Pi report path and hash.
Only `development_sessions/` and `development_runtime/` writes are permitted in
the development store. Production code/data, the shared Python packages, Git
worktrees, and relevant process state must be identical before and after. If a
launch times out, the supervisor signals only its own process group and records
the cleanup actions; do not kill unrelated Pi processes or bypass a failed
postflight. Install `bubblewrap` and `strace` through the documented Pi setup if
the offscreen lane reports either prerequisite missing.

### Rehearse Water on the Pi

For a [Water rehearsal](hil_10g_pi_water.md) on LC-001 use
`-Action Launch -LaunchMode Water -LaunchTimeoutSeconds 360` after
Status, Sync and Validate. It exercises a simulated printer and scripted
operator checks offscreen against a private copy of the configured store.
Review the external evidence and run Status again. Live D04 stays closed.
For the [HIL-10H Water run sheet](hil_10h_water_run_sheet.md), add
`-WaterReviewer $Reviewer` to show the four simulation checkpoints on the
Pi's local Wayland screen. The D04-only fixture uses 200 µL and an
operator-reported nominal 10 nL. No imaging measurement is claimed.

## Prepare a development data store

Use this provisioning step only when the task calls for a new development
store. An ordinary launch reuses the verified binding. Do not switch a deployed production checkout to an arbitrary development commit
and launch it against the production machine-data root. Production stores are
bound to the exact commit authorized by the protected updater.

Create a separate external development clone while the production app is
closed. The target must not already exist; the command never overlays it:

```powershell
.\env\Scripts\python.exe tools\prepare_development_machine_data.py `
  --source-root "C:\absolute\production\machine-data" `
  --development-root "C:\absolute\development\machine-data" `
  --operator "Operator Name"
```

On the Pi, use the same tool with absolute Linux paths:

```bash
./env/bin/python tools/prepare_development_machine_data.py \
  --source-root "/home/labcraft/.local/share/LabCraft/LabCraft Printer/machine-data" \
  --development-root "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development/main-machine-data" \
  --operator "Operator Name"
```

The default development launch uses the cloned configuration and calibration
data but a simulated machine. Serial, cameras, GPIO, firmware/DFU, and app
updates are blocked, and the window displays a persistent development banner:

```powershell
.\env\Scripts\python.exe tools\run_development_app.py `
  --machine-data-root "C:\absolute\development\machine-data" `
  --operator "Operator Name"
```

Each launch writes an external `development_sessions/<uuid>.json` record bound
to the exact Git commit, active pointer, store marker, operator, and hardware
mode. An attended Pi development launch goes through the [hardware wrapper](pi_firmware.md#attended-hardware-development-preflight).
The app also checks `--enable-hardware` and the literal below. The literal
alone confers no authority.

```text
I UNDERSTAND THIS DEVELOPMENT BUILD CAN CONTROL HARDWARE
```

Even in attended development mode, application updates and firmware/DFU remain
blocked. Use a protected tagged release to change the production deployment.
To refresh a development store, choose a new empty target directory; retain or
archive the old directory rather than deleting or overlaying it during a test.
