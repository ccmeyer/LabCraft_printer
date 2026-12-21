# HIL-8E.5a | Verifying the return to v1.3.1

**Decision.** Keep the original LC-001 C01 result failed. The new check
recognizes the restored release in both archived sessions. It grants no
new hardware credit. Both integration pins stay empty and C02 stays closed.

## What changed on LC-001

| Recorded session | Candidate boots | Retained count during candidate | Restored boot | Restored count | Original result |
| --- | --- | ---: | ---: | ---: | --- |
| HIL-8D.2h at `5e9a4f89` | 173 and 174 | 172 | 176 | 174 | Passed |
| HIL-8E.5 at `5ab37f87` | 177 | 174 | 179 | 176 | Failed final history check |

C01 completed all four passive checks. Both candidate SAFE reports passed
30/30 on boot 177 with four live tasks and no current watchdog setup events.
The six recorder generations had no valve starts or timing flags. Normal
access returned and the independent final Status matched released revision
736. The historical rule in [HIL-8E.4](hil_8e4_qualification.md) required
the retained count to stay unchanged across restoration. That last
comparison failed.

The retained count tracks watchdog **setup events**. The separate watchdog
reset and fault counts were zero. In the source at tag `v1.3.1`,
`Watchdog_ShouldRunRecoveryReset` in `WatchdogSupervisor.c` records a
setup timeout and requests recovery. `main.c` calls `NVIC_SystemReset`.
On a recovery boot `Watchdog_InitIwdg` can record another setup event and
arm. `CrashLog.c` associates the recovery flag with the software reset.
The final reports match this sequence. Neither intermediate boot has its
own SAFE report, so the sequence is inferred from the two endpoints.

## What the verifier accepts

The [shared verifier](../tools/qualification/hil/inhibited_evidence.py)
requires the original candidate checks, including unchanged retained history
from the initial release through entry and the same-boot final witness.
The following comparison applies only to restoration of the pinned release
from the C01 image. It uses the candidate witness as its starting point.

| Evidence | Direct startup | Observed release recovery |
| --- | --- | --- |
| Boot count change | +1 | +2 |
| Reset cause | Pin, code 2 | Software, code 3 |
| Retained history in 1041 | Unchanged flag, count and status | Flag 1, count +2, status 3 |
| Current status and setup events in 1042 | 0 and 0 | 3 and 1 |
| Recovery flag in startup and 1042 | 0 | 1 |

Both paths require a complete SAFE exchange with a fresh run ID, the
expected release build, matching reset records and retained flags,
no pending recovery, no active command, no late task, zero faults and zero
watchdog resets. The supervisor must be enabled and armed with four required
and four live tasks. The release hashes, flash transaction, raw SAFE,
collector, access restoration and independent final state must agree.
Missing evidence, overflow, skipped boots, mixed signatures and all other
count changes fail. The Windows replay still needs a successful original
transaction. The no-download and interrupted recovery procedures are
unchanged. Synthetic rehearsals without real release startup reports cannot
demonstrate this transition.

## Offline review and follow-up

The original verifiers reproduced both outcomes. The 23 prior files and 44
C01 files matched their saved checksums. The prior restored state and SAFE
hashes matched the C01 baseline, which supplied the raw prior release SAFE.
The new verifier checked both restorations and the three candidate captures.
The [regression tests](../tests/test_c01_qualification.py) exercise both
startup paths and malformed reports with recomputed outer hashes. The
[wrapper test](../tests/test_timed_safe_pilot.py) checks that a generic
pressure request cannot select the C01 image.

Evidence is outside Git in `LabCraft-verification/HIL-8E5a-1ceaae01`.
See `replay.json`, `pair-reproduction.json` and `c01-reproduction.json`.
Preserve the original reports and journals. Before C02, repeat
[the C01 procedure](pi_development_workflow_plan.md#c01-on-lc-001)
on a new bench revision with the reviewed Pressure image, a new reviewed
pin and fresh authorization. No change to regulator tuning or firmware
source is required. To withdraw this host change, leave it unpublished
or revert the milestone with its matching Production build. This restores
the stricter historical comparison.
