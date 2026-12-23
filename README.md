# LabCraft Printer

LabCraft runs a PySide6 printer app, STM32 firmware and Python verification
tools. For a first look, launch the real interface with the simulated machine.

**Interrupted print or transfer?** Preserve the original experiment, receipts
and checkpoint. Do not repeat an uncertain well. Follow [plate recovery](docs/print_recovery.md#review-an-interrupted-plate)
or [rack recovery](docs/rack_transfer_recovery.md) before resuming or moving hardware.
A valve count cannot establish delivered liquid volume.

## Start on Windows

From the repository root in PowerShell, use an installed Windows x64 CPython
3.13. Adjust the interpreter path if needed. Run setup once per worktree.

```powershell
.\tools\setup_worktree.ps1 -Python "$env:LOCALAPPDATA\Python\pythoncore-3.13-64\python.exe"
.\env\Scripts\python.exe tools\run_simulated_app.py
```

Use **SIMULATOR CONTROL** to connect. This exercises the UI without opening
physical ports. See [interactive sessions](docs/simulation.md#interactive-hardware-isolated-simulator)
to keep or reopen a session. Use the [Windows setup guide](docs/windows_worktrees.md)
for parallel checkouts, dependency locks and troubleshooting. The root
`requirements.txt` targets the Pi.

## Run a focused check

For example, test the dispatch behavior of Pause.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_array_pause_dispatch.py')
```

| What you need | Where to start |
| --- | --- |
| Change code or choose validation | [Agent guidance](AGENTS.md) · [Code map](docs/repo_map.md) |
| Drive app workflows with simulated hardware (SIL) | [Choose a scenario](docs/sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) · [Interactive app](docs/simulation.md) |
| Change a Python hardware-in-the-loop (HIL) test | [Preview, rehearse or replay a case](tools/qualification/hil/README.md) |
| Run a real machine qualification | [Attended campaigns](docs/qualification.md) · [Pi development and permissions](docs/pi_development.md) |
| Investigate editor behavior, optimizer latency or reports | [App and optimizer](docs/application.md) · [Performance probes](docs/sil_performance.md) |
| Analyze a plate or camera recording | [Plate reader](tools/data_analysis/README.md) · [Optics and calibration exports](docs/calibration_tools.md) |
| Prepare a release | [Release test coverage](docs/release_process.md#release-test-coverage) · [Release and tag process](docs/release_process.md) |

## Operate and troubleshoot

- [Pi provisioning and normal startup](docs/pi_setup.md) and [application startup checks](docs/application.md#application-startup)
- [Pause and queue clear](docs/print_recovery.md#print-array-pause-and-queue-clear-safety), [regulator stops](docs/print_recovery.md#when-a-regulator-stops) and [connection diagnostics](docs/application.md#mcu-receive-diagnostics)
- [Application updates](docs/app_updates.md) and [machine-data rollback](docs/machine_data_update_and_rollback_runbook.md)
- [Shared Pi development](docs/pi_development.md), [firmware restoration](docs/pi_firmware.md) and [profile-specific checks](docs/pi_profiles.md)

## Firmware local checks

Use [STM32CubeIDE and host tests](firmware/AGENTS.md#required-local-validation)
for target changes. See [build profiles and diagnostics](docs/firmware_checks.md)
for the output and limits of each build. Local checks never flash a printer.
Use the guarded wrappers for an authorized bench session.
