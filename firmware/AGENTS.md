# STM32 firmware

Follow the [root guidance](../AGENTS.md) for session scope, risk and test
selection. `Core/Inc` and `Core/Src` hold target code. Use the
[firmware map](docs/repo_map.md) for ownership and update it when entry
points, module boundaries or protocol handling change.

## What belongs here

- Keep scenario sequencing and analysis in Python when the app already
  supports the operations. Add target code for device behavior or evidence
  that cannot be obtained reliably on the host. Check time, memory, firmware
  size and measurement overhead when adding instrumentation.
- Keep HAL and RTOS I/O at the edge. Test pure logic, bounds, parsing,
  queues, timeouts and faults with deterministic inputs. Use minimal
  `tests_host/stubs/` declarations. Do not emulate peripheral startup,
  interrupts or register behavior to claim target coverage.
- For CubeMX files edit only `USER CODE BEGIN` to `USER CODE END` regions.
  If uncertain, treat the file as generated. Change `.ioc` only on explicit
  request. Preserve the protocol unless its change was requested.
- Self-tests use stable IDs and names, structured metrics, bounded timeouts
  and abort handling. SAFE remains strictly non-actuating.

## Required local validation

From the Windows worktree root use the [firmware setup](../docs/windows_worktrees.md#firmware-and-shared-resources)
before firmware implementation or validation. Supply the actual x64 Python
3.13 path. The firmware option checks prerequisites and the pinned CppUTest
submodule even if the normal environment already exists.

```powershell
.\tools\setup_worktree.ps1 -Python "$env:LOCALAPPDATA\Python\pythoncore-3.13-64\python.exe" -IncludeFirmware
```

For host-test changes or iteration, use
`powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_unit_tests.ps1 -Config Debug`.
For a firmware milestone meeting the [combined-build criteria](../AGENTS.md#choose-tests-by-consequence),
run both host and target checks before committing.

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
```

If that wrapper is unavailable, run the host command and
`powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug`.
Use isolated build directories and one configuration at a time. Commit the
matching `firmware/artifacts/LabCraft_firmware.bin` with production firmware
changes. Inspect timestamp changes and record exact bytes. Keep optional
[diagnostic builds](../docs/firmware_checks.md) and transient outputs untracked.
A documentation edit, Python replay, test recipe or wrapper change alone
does not require a rebuild or a replacement binary.

## Deployment boundary

Use [guarded firmware procedures](../docs/pi_firmware.md) for exact artifact
preflight, authorization, recovery and postflight. Never substitute an
arbitrary binary, use the legacy FULL launcher for autonomous work, or treat
a simulation as evidence of a physical reset. The [inhibited reset record](../docs/hil_8e1_powered_session.md#what-the-demonstration-proved)
applies to that session only. Preserve the separate admission and observer
requirements for each profile.

Require structured, external, complete evidence. A strict SAFE pass has all
30 expected results, no failures or abort, skipped actuation gates and zero
actuation or dispatch metrics. Missing reports, framing faults or incomplete
required metrics cannot establish a pass. Track the released restoration
obligation until verified, including after a failed launch. Respect any
[physical recovery hold](../docs/rack_transfer_recovery.md).
