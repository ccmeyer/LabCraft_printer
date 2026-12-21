# HIL-8E.7g | Pressure v4 C02 preparation

Prepare a single [ten-pair open-air session](hil_8e6_c02.md) to
investigate the [previous rejection](hil_8e7d_shutdown.md). The
command sequence, pressure control, screens and recovery are unchanged.
Both previous C02 failures stand. No C03, C04 or application testing
is included.

## Reviewed C01

The [passive C01](hil_8e7f_c01.md) passed on the exact Pressure v4 ELF
export. All 112 archived files matched. Offline replay verified both
watchdog reads, four passive checks, entry and final SAFE on boot 192,
72 visits, zero dispense starts, no timing flags, release SAFE on boot
194 and restored access. The retained release reached revision 756
through the verified v1.3.1 recovery sequence. The session closed with
one candidate and one restoration.

| Evidence | Required identity |
| --- | --- |
| C01 session | `34f3a1ee-c54e-445c-b31f-0b3cc9242a07` |
| C01 bench commit | `d166e1a8738a33b9348b87a919d7ac6427bb6f30` |
| Pressure v4 SHA-256 | `ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397` |
| Build stamp | `Dec 21 2026 12:40:07` |
| Grant digest | `dc70340d5e928520bf352b62bfc10b095a8ad95e5a1acc8d74c6dbdd7200bc59` |
| Service digest | `0b71074ce83cee6dff0e2159450cb632334ec059193c42441ba88252b1aff1dc` |
| Closed journal report digest | `14cee1a6e8315f2c8e5ff95523b514c0315a1611c413afc6822861735b696a30` |
| Released state SHA-256 | `ce8baa0de859c8d622c856f41106e19147d7a8b33a2aa87c25414303bdd30cad` |

The Pi checks its immediately preceding session under the owner lock.
The closed report must match the reviewed digest, including the Pi boot.
An intervening attempt, reboot, changed release or different report
stops the route. Preserve the journal. Never reinstate an older state.
The Windows and Pi checks bind the same image, release and plan.

## Assessing the run

Follow the [attended procedure](pi_development_workflow_plan.md#c02-on-lc-001)
for all approvals, preflight, physical setup, shutdown and restoration.
Use one CP2102 reader. Require matching entry SAFE, 2149 SAFE and 2149
FULL identities, all 20 timer completions, five peak records, the
original trace export and healthy regulator startup diagnostics.
The full pulse train must fit between the recorder origin and the idle
snapshot with the existing clock tolerance.

Replay three complete generations from the exact build. Require two
readings before and four after each port's vent command per generation,
36 visits in all. Compare timing, heap, stack and reader drain with
the passive capture. Recorder updates reached the 5 µs limit in three
passive generations. Retain the existing screens, including 15 ms active
sample gaps, 20 ms passive gaps and 25 µs critical sections.

A rejected sample fails the session even if every timer completed.
For a complete stream with a matching trace, inspect the failed item's
`rejected_samples` and original log. Compare the raw values, first
rejection time relative to the opening command and its position in the
longest print sample interval. If the capture or trace is inconsistent,
preserve the raw files and withhold attribution. A GPIO reading cannot
confirm mechanical movement. A clean repeat cannot establish the cause
of the earlier failure.

## Verification and withdrawal

The firmware gate ran 683 host tests. Production matched its ELF and
changed only in the build stamp. The bench stage reuses the archived
347,872-byte v4 image. The integration branch has no parent pins.
The simulated supervisors exercise restoration and refusal paths. A
temporary database accepted the real C01 report and refused 12 stale
or changed cases. See `LabCraft-verification/HIL-8E7g-f7351f59` under
the Windows profile for evidence.

Leave the bench unpinned to withdraw before admission. Never merge the
bench image or pin into integration. During an interrupted run, use
the original session recovery procedure and require independent Status
before releasing the bench.
