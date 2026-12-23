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

The original run failed on any rejection. Current C02 assessments use
the [shutdown venting rule](#c02-shutdown-venting-note) below.
For a complete stream with a matching trace, inspect the failed item's
`rejected_samples` and original log. Compare the raw values, first
rejection time relative to the opening command and its position in the
longest print sample interval. If the capture or trace is inconsistent,
preserve the raw files and withhold attribution. A GPIO reading cannot
confirm mechanical movement. A clean repeat cannot establish the cause
of the earlier failure.

## C02 shutdown venting note

A single print reading rejected during shutdown can now be a note in
`details.vent_spike`. This rule applies only to ten-pair C02 with a complete
trace on the reviewed v4 or [v5](hil_9i_c02.md) image. The MCU still rejects the reading. The raw
decoder still reports every rejection. The C02 verifier checks the
following evidence before it can issue a passing receipt.

- The two SAFE recordings have no rejections. FULL finished all 20
  pulses and passed the normal trace, timing and diagnostic checks.
  Through export, print gaps are at most 15 ms. Export snapshots show
  no rejection or bus fault. Vent opening follows export by more than
  the 2 ms clock tolerance.
- The only rejection is an upward print spike with regulation paused.
  The first reading after the open command fell. The second rose by
  251–300 counts and stayed below the pre-vent value. The next two
  readings were accepted below the spike. All four pin readings were high.
- The longest accepted print gap runs exactly from the drop to the first
  recovery reading. All six print visits in the recorded window are at
  most 15 ms apart. The receipt retains the raw gap, the maximum through
  export and the rejected reading. Other timing flags still require review.

The 300-count ceiling is a C02 reporting choice for a small rebound near
the 250-count filter limit. It does not change sensor validation, pressure
control or dispensing readiness. The classification describes timing.
The pin reading alone cannot establish physical valve movement or cause.

### LC-001 result

**Investigation closed.** Record the isolated reading as a shutdown
venting note. Retain the original result. No further spike investigation,
regulator change or repeat solely for this observation is planned.
[C03 and C04 preparation](../tools/qualification/hil/rehearsals.md#c03-and-c04-with-pressure-v4)
uses the verified v4 build in simulation.

The archived v4 run completed all 20 timers. Print pressure fell from
2,487 to 2,015 counts. At 15.456 ms after the vent command it rose to
2,283. The MCU filtered the 268-count rise, then accepted 2,204 and
2,159. The surrounding visits were 10 ms apart. The gap between accepted
readings was 20 ms and the maximum through export was 14 ms.

Offline replay **passes with a venting note** under this rule. The original
failed session `f9e0b777-533b-4983-a8b1-a42f603a8378` remains closed
with verified v1.3.1 restoration, SAFE 30/30 and no qualification receipt.
The earlier v3 logs cannot establish these conditions. The archived
session cannot be reopened or reused as an operator grant.

## C02 qualification decision

**2026-12-21 · Accepted by owner review for LC-001.** The owner accepted
C02 as the prerequisite for C03 and C04 on the [exact v4 build](#reviewed-c01)
after independent reliability review. All 20 timers completed, the
[revised rule](#c02-shutdown-venting-note) accounts for the isolated
reading and the verified v1.3.1 restoration passed SAFE 30/30.
The original journal remains failed. No pass receipt was issued.

| Evidence | Identity |
| --- | --- |
| C02 session | `f9e0b777-533b-4983-a8b1-a42f603a8378` |
| C02 bench commit | `0dcbebd562efb19cc78ca26c8f056a8b5c92b8d4` |
| Image SHA-256 | `ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397` |
| Original 120-file archive manifest SHA-256 | `5f4cbfada25992080a33db5d034af7c743a59ef5a6955695dff715f0e22e5885` |
| Revised C02 rule | `3eb27aff422fe10b1301f969c0aa42e5c9f94d85` |
| HIL-8F and HIL-8G `replay.json` SHA-256 | `fbddb65d622e4405a318f6c2951195c3017c00a6c8bab26508c85ad9ad34f8db` |

This decision grants no machine access and covers no other build,
session or rejected app sample. Keep [C03 and C04](../tools/qualification/hil/rehearsals.md#standalone-pressure-v4-simulation)
separate. Require C03 review before C04. Withdrawing the rule also
withdraws this decision. Retain the historical record.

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
