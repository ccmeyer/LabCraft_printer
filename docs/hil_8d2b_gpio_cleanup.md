# HIL-8D.2b GPIO cleanup and bench exit on LC-001

**The Pi reset code could retain a GPIO chip handle after releasing both pins.**
The original scan cannot establish who held a device or even whether the scan
completed successfully. This investigation and fix are local and offline.

## Two independent failures

Session `2ab4799d-9094-4016-9337-6900005361ed` ran on `01f54229`.
All 26 listed session files and 13 host recovery files matched their saved
SHA-256 manifests.

1. The first passive suite passed on boot 168. After one commanded reset,
   the first complete report showed boot 170 with a software reset and
   recovery mode. Boot 169 was unobserved. The second suite was skipped.
   That failure stands. The watchdog investigation belongs to M9C.6.
2. After restoration of v1.3.1 and SAFE 30/30, the bench refused to restore
   ordinary access. The error identifies the `fuser` check in `check_holders`,
   before the separate GPIO line check. The original report kept no process
   ID, device label, status code or error detail. A later clear scan cannot
   reconstruct the first one. The previously approved host recovery on
   `10c334b8` restored access with the original verdict and release revision
   728 intact.

## Why the owner might see its own handle

The [inhibited session](../tools/qualification/hil/inhibited.py) spends its
one reset permission and runs `BootReset` in the Pi process that will later
ask the [bench helper](../tools/lc001_bench.py) to leave. The DFU subprocess
can exit before that check. The session owner is still alive.

The old [reset helper](../FreeRTOS-interface/dfu_update.py) made a new local
class for each pin. Its methods captured the line or request. A Python class
can survive until cyclic garbage collection. A line can in turn hold the
chip, as in the [v1 binding source](https://kernel.googlesource.com/pub/scm/libs/libgpiod/libgpiod/%2B/refs/heads/v1.1.x/bindings/python/gpiodmodule.c).
Releasing the pin left chip closure to object lifetime. The
[chip API](https://libgpiod.readthedocs.io/en/master/python_chip.html)
documents an explicit close operation. If RESET acquisition failed, Python
also skipped the context exit that would release BOOT.

The revised helper owns both resources. It releases each requested line
before closing its chip, unwinds partial entry, and attempts cleanup of the
other pin even if the first cleanup raises. Errors still propagate.
The same code serves DFU and the desktop board reset. The session still
holds the lock, disables BOOT on GPIO24, waits 20 ms and pulses GPIO23
for 200 ms. No reset, watchdog, timing or evidence rules changed.

## Offline verification

The reset, owner and bench files used for the investigation matched between
`01f54229` and the integration base `416ed83a`. On Windows CPython 3.13,
a probe replaced the GPIO binding with ordinary read-only file descriptors.
It paused cyclic collection, counted open descriptors at context return
or exception, then forced collection with and without retained references.
The probe covered normal return, a live owner, an exception in the body
and failure on the second request. Counts below are before collection.

| Model | Old normal | Old live owner | Old exception | Old second request failure | New in each case |
| --- | ---: | ---: | ---: | ---: | ---: |
| v1 line retains chip | 2 | 2 | 2 | 2 | 0 |
| v2 request independent of chip | 0 | 0 | 0 | 2 | 0 |
| v2 request retains chip, sensitivity check | 2 | 2 | 2 | 2 | 0 |

With v1 and normal return, collection reduced the old count from two to
zero. With a retained owner or exception the two remained until those
references were dropped. All 12 patched trials explicitly closed both chips.
The deployed binding and garbage collection timing were unavailable.
Another process or an incomplete scan could also explain the incident.

Reproduce the regression checks from a prepared Windows worktree.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_dfu_gpio_cleanup.py','tests/test_lc001_bench.py','tests/test_inhibited_pair.py')
```

The paired simulator runs the reset code with file-backed GPIO substitutes.
Failed RESET acquisition and failed BOOT release consume the permission,
skip the second suite and still require verified restoration. A separate
injected holder after restoration leaves the journal `recovery-required`.

## Reading the next refusal

Inspect `bench_exit_error` and `bench_exit_owner_pid` in the original
journal report. A completed, refused scan records the exit code, up to 16
numeric PID entries, the total number of PID entries, recognized device
labels, stream lengths and whether stderr contained the English text
`Permission denied`. Raw process paths and arbitrary scan output stay out
of the summary. PID entries and labels come from different streams. Do
not infer a PID-to-node mapping or treat a missing PID as proof of absence.

A matching owner PID warrants checking the reset path. Other PIDs or
permission errors warrant investigating those processes or scan coverage.
Only exit 1 with both streams empty after trimming passes this check.
The remaining device, GPIO, process and access checks still apply. Never
retry a failed scan to clear the original verdict or bypass the journal.

## Before another bench attempt

The installed root helper must match the Git blob for the selected bench
revision. This change needs a separately authorized [helper update and
lock trial](pi_development_workflow_plan.md#lc-001-bench-mode) on an idle,
released machine. Keep the previous helper and matching revision together
for rollback outside a reservation. Never replace the helper mid-session.
The non-bench writer inventory also checks `dfu_update.py` against its
reviewed bytes. Keep all identity checks in force.

Review the watchdog work independently before staging another
[inhibited pair](pi_development_workflow_plan.md#inhibited-pair-on-lc-001).
The original bench pin and operator grant do not cover a new run.
