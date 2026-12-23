# Printer app updates and rollback

For release preparation use the [release procedure](release_process.md). Development sessions keep the updater disabled.

## Application updates

Operators can update the Python application from the Firmware tab.



### Isolated exact-tag upgrade rehearsal

Before rolling a machine-data release out to legacy cohorts, use the
[exact-tag Pi upgrade rehearsal](machine_data_rc7_upgrade_rehearsal_plan.md).
It creates a standalone clone and unique external cancellation/activation roots
for one preserved `VERSION` plus `local/` wrapper. It does not move the
production or development worktree, reuse either established machine-data
store, launch the normal application, or touch firmware.

Prepare one run per source cohort:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_upgrade_rehearsal.ps1 `
  -Action Prepare `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -SourceRelease v1.2.0-rc.6 `
  -TargetRelease v1.3.0-rc.8 `
  -SourceWrapper "/absolute/pi/path/to/preserved-wrapper" `
  -ExpectedMachineId "EXPECTED-MACHINE-ID" `
  -Operator "Operator Name"
```

Record the returned run ID and progress explicitly through `Status`, `Update`,
`Cancel`, `Activate`, and `Verify`. After two distinct source cohorts are
verified, `Summarize` seals their shared exact target. There is no cleanup
action: a fresh run ID supplies a fresh destination, while failed and passing
evidence remains available for review. Real coordinates stay in private Pi
evidence; ignored Windows reports contain only hashes, counts, tags, commits,
and results.

Expected flow:

- Click `Check for Updates`.
- The online check fetches tags, reads the upstream `releases/latest.json`, and compares the local checkout with the latest stable release tag.
- Leave `Include release candidates` unchecked for normal updates.
- For support-guided testing only, check `Include release candidates` before clicking `Check for Updates`; the app targets the exact `release_candidate` named in `releases/latest.json`, or the newest valid tag in the optional `release_candidate_series`.
- Release candidate updates are still applied by a named release tag, and `Update App` remains disabled until a fresh check succeeds.
- If the app is already current with the selected release, it stays open and reports that no update is available.
- If an update is available, the app shows the target release version, release summary, release notes, rollback version when defined, and pending commit summaries, then enables `Update App`.
- Click `Update App`; the app confirms that application code will update and firmware will not be flashed.
- If the machine is connected, the normal disconnect/close flow runs first.
- A `LabCraft Updater` window appears after the main app closes, resolves the same confirmed release, and applies it with a fast-forward merge of the release tag.
- For rc.2 and later, the updater first binds the exact external machine/root, acquires the update and configuration locks, and reopens a verified external backup. It verifies exact protected bytes and the target commit before authorizing relaunch.
- On success, the updater shows the status, installed release, commit range, installed commit summaries, and log path.
- Close the updater window, then launch LabCraft again using the normal shortcut or launch command.

Release-candidate series discovery is opt-in metadata. A stable release can allow future RC tags in the same line without knowing the final RC number:

```json
{
  "release_candidate": "v1.2.0-rc.6",
  "release_candidate_series": {
    "tag_prefix": "v1.2.0-rc.",
    "minimum": "v1.2.0-rc.6"
  }
}
```

If the update is blocked or fails, the updater window stays open and shows the log path. Support should ask for the path shown in the updater window, usually under:

```text
<machine-data-root>/machines/<machine-uuid>/update_history/updater_logs/
```

For dirty worktrees, network failures, credential failures, or non-fast-forward Git state, the updater does not stash, reset, clean, or overwrite local changes. `Reopen Current Version` is shown only when the current deployment can still be reopened safely. A failure after Git mutation or ambiguous machine-data verification enters recovery and offers no normal relaunch.

Offline operator flow:

- Copy the support-provided `LabCraftUpdates` folder to a USB drive.
- Plug the USB drive into the machine.
- Click `Install Offline Bundle`, select the support-provided manifest JSON, and review the displayed release details.
- If the bundle is valid and newer than the installed app, click `Update App` to install it through the same updater window and safe close flow.
- The regular `Check for Updates` flow still tries the normal online check first.
- If the online check cannot contact the remote repository, the app scans removable drives for `LabCraftUpdates/*.json` manifests.
- If a valid fast-forward offline bundle is found automatically, the same `Update App` button updates from that bundle.

### Create offline update bundles (support only)

When a machine cannot reach GitHub, support should package a named release as a portable Git bundle plus manifest. A full release bundle is the safest default:

```powershell
.\env\Scripts\python.exe tools/create_update_bundle.py --release v1.1.2
```

Release-aware bundles include the target release version, release manifest, release notes, and rollback version in the generated manifest so the app can show the operator which release will install.

If support intentionally needs to package the current deployment branch without release metadata, use:

```powershell
.\env\Scripts\python.exe tools/create_update_bundle.py --branch stable
```

For smaller machine-specific bundles, ask the operator for the current commit on the offline machine:

```bash
git rev-parse HEAD
```

Then create an incremental bundle from the support checkout using that commit as the prerequisite base:

```powershell
.\env\Scripts\python.exe tools/create_update_bundle.py --release v1.1.2 --since <offline-head-sha>
```

As a convenience, support can package approximately the latest 20 commits when confident the offline machine already has `stable~20`:

```powershell
.\env\Scripts\python.exe tools/create_update_bundle.py --release v1.1.2 --last 20
```

Incremental bundles are smaller, but they require the target machine to already have the base commit. If that prerequisite is missing, `git bundle verify` and the app updater reject the bundle cleanly. Incremental bundles omit tags by default; add `--include-tags` only when tag refs are needed.

Release-aware incremental bundles include tags by default so the target release tag is available inside the bundle.

The files are written under:

```text
local/LabCraftUpdates/
```

Copy the generated `.bundle` and `.json` files, or the full `LabCraftUpdates` folder, to the USB drive that will be sent to the operator. This workflow packages application code only; it does not flash firmware.

Pre-M6 development checkouts can invoke an offline updater directly. On rc.2
and later, use the authorized app flow because direct apply also requires the
exact external machine-data launch binding:

```powershell
.\env\Scripts\python.exe tools/update_and_restart.py --repo-root . --offline-manifest path\to\labcraft-stable-....json --no-relaunch
```

The shortened example intentionally fails closed on an M6-capable production
apply. See `docs/machine_data_update_and_rollback_runbook.md` for support and
recovery procedures.

### Controlled release rollback

Prepared rc.12 has no configured historical rollback target. Retain the current
version or obtain a qualified compatible release-aware bundle through the
protected updater. Release bundle creation now supports RC manifest schemas
v1/v2 and verifies the captured commit; the recipient branch must match
`--branch`. See [release preparation and packaging](release_process.md).

Version-4 execution calibration files require a compatible reader and the
volume-bounded allocation policy. Declaring releases enforce
`FreeRTOS-interface/execution_data_compatibility.json` during online/offline
update and rollback selection and again before installation. Incompatible
targets leave Restore disabled while the current app stays open. If a later
check stops the standalone updater before installation, use **Reopen Current
Version** when offered, or obtain a qualified compatible release/bundle. Do not
downgrade experiment files or restore older progress to force a rollback. This
floor also applies before the first version-4 save because experiments may be
stored on external media. See
`docs/machine_data_update_and_rollback_runbook.md` for the complete recovery path.

The Firmware tab includes support-guided rollback controls for restoring a previous application version without allowing arbitrary tag selection. Use rollback only with support guidance after confirming the machine is idle and no print, calibration, capture, or firmware operation is active.

Expected UI flow:

- Click `Check Rollback`.
- If the installed release defines a rollback target, the app shows the exact path such as `v1.2.0 -> v1.1.2`.
- If the online rollback check cannot fetch release tags, the app scans removable drives for `LabCraftUpdates/*.json` release-aware rollback manifests.
- For an M6-capable rollback target, click `Restore Previous App Version`; the app confirms that application code will move backward and firmware will not be flashed.
- If the target is a legacy checkout-local release, the normal restore button remains disabled and LabCraft support is required.
- A `LabCraft Rollback` window appears after the main app closes, verifies the same target again, and applies it.
- For explicit support-provided bundles, click `Restore From Offline Rollback Bundle` and select a release-aware manifest directly.

M6-capable backend apply/rollback requires the full authorized binding. Do not
reconstruct it from guessed paths when the main app cannot launch; preserve
evidence and follow the recovery runbook.

Online rollback uses the installed `VERSION`, reads that release tag's manifest, and resets to its configured `rollback_version`:

```powershell
.\env\Scripts\python.exe tools/update_and_restart.py --repo-root . --rollback --no-relaunch --record-result
```

Offline rollback requires a selected release-aware bundle manifest for the target release:

```powershell
.\env\Scripts\python.exe tools/update_and_restart.py --repo-root . --rollback --offline-manifest path\to\labcraft-stable-....json --no-relaunch --record-result
```

The rollback command checks for a dirty worktree before fetching or resetting and verifies target release metadata. For M6-to-M6 rollback it also verifies an external pre-change backup and protected bytes before authorizing relaunch. Legacy rollback is exact-profile-only, requires explicit operator/service/firmware attestations, and creates a verified checkout-local compatibility export before Git reset. Review external evidence under `<machine-data-root>/machines/<machine-uuid>/update_history/`; see `docs/machine_data_update_and_rollback_runbook.md`.
