# Pi firmware, launch and restoration

**Guarded operations only.** Use the [shared Pi procedure](pi_development.md) for development.
Confirm the actual machine, fixture, revision and granted operations. Example hosts,
commands and prior approvals confer no authority. Simulation cannot certify hardware.
Run command examples from the repository root.

Use [Status, Sync and Validate](pi_development.md) before development. Use the
[firmware wrapper](../tools/run_pi_development_firmware.ps1) for firmware operations
and the [hardware wrapper](../tools/run_pi_development_hardware.ps1) for attended app launches. Verify
the Windows and Pi bytes, released recovery artifact, configuration, state and
idle machine before the first flash. Use [the applicable session procedure](pi_profiles.md)
for multiple candidates or a specific attended workload.

| Operation | Boundary |
| --- | --- |
| Roundtrip | Explicit development and released flash authority. Fixed non-actuating SAFE only. |
| Safe-Pilot | One exclusive lease for the named candidates. Check deployed locks, one ROM identity and USB port, and each image's UART build stamp. Restore once at close. |
| Activate-Development | Requires the execute switch and the operator's exact current confirmation. Use the hardware wrapper for the approved campaign only. |
| Restore-Released | On normal close or a failed launch recover the prevalidated release, require strict SAFE and final read-only Status. |

**Uncertain physical state takes precedence.** With a loaded head, unclear rack
clearance or a recovery hold, follow the [interruption procedure](rack_transfer_recovery.md)
and the applicable session's stop rules before a retry, reset, restoration or
other movement. Preserve ownership and evidence. If released operation cannot
be verified, leave access blocked and report the unresolved recovery. Never
launch either app to work around it.

## SAFE development-firmware round trip

After the exact feature commit has been built, committed, pushed, and synced to
the clean detached Pi development worktree, use the dedicated firmware wrapper.
The tag in this example is illustrative. Verify the actual released recovery
source and artifact for the target before dispatch.

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development_firmware.ps1 `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -ReleasedTag v1.3.0-rc.8 `
  -Operator "Operator Name"
```

This command has no FULL, selector, camera, or benchmark option. Before touching
the MCU it requires clean/pushed Windows state, a clean detached Pi development
worktree at the same commit, byte-identical tracked development firmware, a
release manifest/tag/protected-checkout recovery artifact with identical
SHA-256, a valid persisted development-store binding, the shared interpreter,
`dfu-util`, the serial port, and no conflicting process. Reports and logs are
written only beneath the external `development-workflow/firmware-sessions`
directory on the Pi and `%LOCALAPPDATA%\LabCraft\development-workflow\firmware`
on Windows. Use `-OutputRoot` for another absolute external directory.

The fixed sequence is development flash, plain SAFE, released-artifact flash,
and a second plain SAFE. The strict validator requires the exact 30-result SAFE
inventory, verifies that all eleven FULL actuation rows were skipped with zero
actuation metrics, and proves the flash session/output remained disarmed. Once
the development flash begins, released restoration is attempted even if its
SAFE run fails. Success means both SAFE stages passed, protected invariants are
unchanged, and the final role is released. A restore failure is
`recovery-required`; preserve its evidence and do not launch either app.

Each roundtrip records Windows preflight and postflight durations and Pi timings
for DFU, serial-port readiness, collection and validation. On an unexpected MCU
reset, the collector checkpoints the decoded crash before continuing teardown.
For an authorized roundtrip with a corrected build, `-RetestOf` accepts the
absolute path to the failed Windows `roundtrip.json` and links both attempts.
The existing roundtrip restores the release after each candidate.

If SSH drops, use the Windows report path printed before dispatch. The Pi
owner continues its bounded operation and saves the original result. Query
that receipt from a new Windows shell. A new roundtrip starts a new request.

```powershell
.\tools\run_pi_development_firmware.ps1 -PiHost 192.168.0.33 -StatusOf $roundtripReport
```

Set `$roundtripReport` to the absolute path of the original `roundtrip.json`
and use the same SSH identity as at entry. `-CloseOf $roundtripReport` asks
the active SAFE roundtrip to stop admitting candidates and finish its release
restoration. Query status until the Pi receipt shows closure. A failed
candidate keeps its failed verdict after a successful release restore.

Preview the fixed path without SSH or flashing:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development_firmware.ps1 `
  -PiHost 192.168.0.33 `
  -Operator "Operator Name" `
  -DryRun
```

The older general-purpose `firmware/scripts/run_fw_hil_windows.ps1` now defaults
to SAFE, but it is not the isolated development workflow: it can upload into
the selected repository and still exposes FULL/actuating options. Do not use it
for autonomous development qualification.

## Attended hardware-development preflight

The hardware-development supervisor is separate from both no-hardware launch
and firmware flashing. Its normal first step is read-only policy preflight:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development_hardware.ps1 `
  -Action Preflight `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Operator "Operator Name"
```

It requires the exact clean/pushed Windows commit, matching clean detached Pi
worktree, persisted development-store identity, external firmware-state file,
matching firmware role/commit/artifact/SAFE evidence, and no app/updater/DFU/HIL
process. When development and released firmware differ, released, stale,
unknown, or recovery-required state cannot authorize the hardware app.

`Cancel` records an external canceled receipt without reading hardware or
starting the app. The successful `Launch` action is deliberately harder: it
requires `-Execute` and the exact attended text printed by the live workflow
plan. It creates a five-minute external authorization bound to operator,
commit, development store, and the current firmware-state bytes. Both the
launcher and App bootstrap revalidate that receipt and the two confirmations.
Updater, rollback, in-app DFU, and the production machine-data store remain
blocked. The supervisor owns only the process group it starts and records
normal exit or bounded cleanup plus protected postflight.

Do not use `Launch` unattended. Slice 6 automated/Pi qualification exercises
only dry-run, preflight, cancellation, and fail-closed paths. The first
successful hardware-enabled window is part of the final attended campaign.

## Durable firmware state and exact restoration

Firmware state is recorded outside every worktree at:

```text
/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/firmware-state.json
```

Every flash first atomically records `recovery-required`. Only an exit-zero
flash plus a strict plain-SAFE report can transition it to `development` or
`released`. Each transition increments a revision and writes an external
receipt containing the state hash. State binds machine, role, exact source
commit, artifact path/SHA-256, flash transaction/operator/timestamps,
flash/SAFE evidence, and the previous known-good released artifact. A checkout
alone never changes or proves installed firmware.

The normal autonomous qualification remains:

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development_firmware.ps1 `
  -Action Roundtrip `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
  -Operator "Operator Name"
```

It records recovery-required, flashes/SAFE-verifies development, records
development, then always records recovery-required and restores/SAFE-verifies
the released artifact before recording released. Exact released recovery can
also be requested idempotently with `-Action Restore-Released`.

`-Action Activate-Development` intentionally leaves development firmware
installed and is available only inside the final attended campaign. It requires
`-Execute` and the exact physical confirmation. Never run it as an unattended
test. Hardware-development preflight remains blocked until its resulting
development state exactly matches the current development commit/artifact; the
attended campaign must restore released firmware immediately afterward.

Any absent, corrupt, development, unknown, or recovery-required state makes
production readiness false. If restoration cannot reach released plus strict
SAFE, preserve all evidence, do not launch either app, and request attended
recovery rather than editing the JSON.
