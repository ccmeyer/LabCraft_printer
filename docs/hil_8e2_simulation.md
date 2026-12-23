# HIL-8E.2 | Powered pair in simulation

**Offline only.** The [HIL simulator](../tools/qualification/hil/rehearsals.md#two-test-sessions-in-simulation)
now accepts `powered-v1`. It exercises the proposed C03 then C04 session.
A pass verifies the host decisions against simulated inputs. The Pi has no
powered pair command, grant or reset permission. Use separate attended
campaigns until the operating procedure changes.

## What ran

One temporary owner and one synthetic grant covered one simulated candidate
installation, one application reset and one simulated release restoration.
Each item ran the existing [Qt app path](../tools/qualification/hil/simulation.py)
in a new process against an in-memory board. The two recipe digests, check
revisions and independent UART lists come from the [frozen review](hil_8e1_powered_session.md).

| Phase | Required evidence |
| --- | --- |
| Installation | Released baseline, matching simulated watchdog option reads, candidate digest and stamp, reader ready and first idle SAFE on a later pin boot |
| C03 | 11 stages, 15 commands, dry vacuum and return, zero starts, app shutdown, drain, post-vent window, same-boot SAFE and drain |
| Transition | First result sealed and rechecked after the second reader becomes ready. Exclusive claim spent before one simulated pulse. Fresh fixture evidence, next boot exactly +1 with pin cause, unchanged retained history and a fresh idle SAFE. |
| C04 | Six stages, ten commands, fresh entry and home, one request for 200 pairs at 20 Hz, 400 starts, progress, spacing, peak and shutdown checks |
| Close | Independent simulated clearance, release readback, strict release SAFE and final access, process and protected-state checks |

The [collector peer](../tests/fakes/powered_pair.py) runs the existing
`run_selftest.run` over in-memory frames. The two entry and two closing SAFE
reports use the same watchdog, history and inventory checks as the inhibited
pair. The release has its own inventory check. Replay reads all five raw
files and checks their bytes, run identifiers, command handshakes, results,
boot evidence and journal. The two Pressure v3 logs each have three ordered
generations. Their fixtures derive app status counts from simulated events.
They cannot measure delivery, sensor latency or actual lost frames.

## When the second test must stop

A clean GOODBYE and SAFE alone cannot prove pressure or standstill.
[The new checks](../tools/qualification/hil/powered.py) require three
alternating pairs of plain status frames after the new HELLO and before
the closing SAFE starts. Both pressures must be within 44 counts of 1,638.
Positions must be stable, regulators inactive, queue empty and pause clear.
The completed count stays at zero after C03 and 200 after C04, with none
remaining. Historical targets can still be positive.

The fixture explicitly supplies independent conversion counters and ages,
and a physical observation immediately before the reset or restoration.
The simulation rejects samples older than 20 ms, non-advancing conversions,
missing evidence or uncertain motion. This 20 ms bound is a test assumption.
**Current UART status has no conversion ID.** The aggregate recorder cannot
prove the age of those particular samples or confirm valve position. Neither
the fixture inputs nor the simulated operator observation may become live
defaults. Define how to establish fresh conversions and final physical
clearance on LC-001 before considering automatic powered reset. If one
attended checkpoint cannot supply the missing evidence, keep separate runs.

## Time and cancellation

Use 390 / 600 / 60 / 390 / 600 seconds for installation, C03, handoff,
restart and C04. The work cap totals 2,040 s. The original 2,700 s maximum
includes 600 s reserved for recovery and 60 s spare. Each 1,000 s reader
starts before readiness and covers at most 990 s of planned work.
The 340 s app and 30 s host dispense limits stay unchanged.

The proposed 170 s closing collector budget covers 8 s for HELLO, 1 s for
observation, 2 s for START ACK, 120 s SAFE, 2 s for BYE ACK and 5 s for
BYE DONE. The remaining 32 s must cover launch, scheduling, transport and
output. No live timeout changed. The simulation checks elapsed limits and
the collector configuration. It does not establish worst-case Pi costs,
real process cleanup time or an enforced hardware stop.

The [owner](../tools/qualification/hil/batch_simulation.py) checks the
remaining plan before issuing work. Each app write requires a current
claim under the owner lock. The reset claim stays spent on cancellation,
changed evidence or uncertain reply. No retry. A failed or skipped item
stays failed or skipped after recovery. Unknown boot, work, fixture or
release evidence leaves the simulated journal in `recovery-required`.
Preserve the first stop and any recovery error separately.

## Verification and limits

The [new tests](../tests/test_hil_powered_pair.py) extend the
[original checks](hil_8a_session_checks.csv) and [interruption tests](../tests/test_hil_batch_safeguards.py).

| Checks | Coverage |
| --- | --- |
| S01 through S08 | Exact profile and refusal paths, remaining work and reader clocks, image and option checks, owner and fresh app claims |
| S09 through S14 | Stop during app work, reader loss, malformed or stale status, timing review, changed first result after spending the claim, lost reset reply and wrong boot |
| S15 through S19 | Separate work and recovery outcomes, independent final status, worker and file substitutions, no repeats or warm continuation, prior profiles retained |
| S20 | Two simulated transfers. A saving still needs matched hardware trials including operator wait and recovery. |

External record at `C:\Users\conar\LabCraft-verification\HIL-8E2-40cbfbe9`.
All 616 focused Python tests passed, including 72 new tests. The copied
session replayed independently. Ten direct admission probes rejected the
reviewed Pressure image, including generic SAFE and both app actions.
The combined Debug gate passed 643 host tests. The same three build warnings
remain. Production used 330,240 flash bytes and 102,344 linked RAM bytes.
The image matches the ELF and differs from `40cbfbe9` in five timestamp
digits only. Production SHA-256 is
`8ddebbbf79308fb69857bdb578c79e0c5c3a05ed5176f413be1b85bf0c60cddb`.
The reviewed Pressure image stays outside Git and is denied by the common
image guard. The old inhibited reservation and empty parent pin remain.

Before C01 and C02, review the final application revision, its refusal tests,
the diagnostic image and the separate action permissions. No C or M9D credit
follows from this simulation. For rollback disable use of the new offline
profile. If reverting this milestone, include its matching Production binary
and keep the reviewed diagnostic image out of any staging branch. No device
rollback is needed.
