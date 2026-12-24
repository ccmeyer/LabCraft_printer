# HIL-10B · One simulated Water session

**Windows only.** One temporary session owns a simulated candidate, one
application connection, the [D04 round trip](hil_10a_water_geometry.md),
D05 observations and one release recovery attempt. The app starts
disconnected, unhomed and unregulated. The fixture still supplies the Water
head in slot 1, empty gripper, stock, calibration, experiment and approvals.
Only the geometry in the private repeat comes from the saved development
store. No physical setup, Pi operation or deployment is authorized.

## What the rehearsal checks

[The adapter](../tools/qualification/hil/d04_session.py) uses the real
controller calls, machine queue, reader, handoff checks and application
callbacks against a [fake peer](../tests/hil_water.py). The peer feeds the
reader directly. It does not open a port or start a hardware factory.

| Phase | Required evidence |
| --- | --- |
| Start | A single fresh HELLO with regulator and tracked dispense capabilities, followed by idle status at zero command counters. |
| Home | Enable motors, Home Z, XY and both regulators. Check X, Y, Z and both regulator positions at 250 before setting pressure. |
| Prepare | Preset 0.6/0.3 psi, start both regulators, verify settling and set 1300/3000 µs with 20 Hz reported. Startup uses ten queued commands. |
| Load | Run the normal slot 1 action. The first Open is sent **before** the confirmation prompt. Model the operator response through the specific pending rack transfer. No approach may follow an unanswered prompt. |
| Print | Use Print Array, ten pairs each at A1, B1, C1 and D1. Request ordinary Pause after B1 acceptance. Persist B1 while paused and verify Resume before C1. Keep the history and UI checks from [HIL-9Z](hil_9z_water_round_trip.md). |
| Return | Park, verify four durable credits, return the same head, check final withdrawal and empty gripper. Require separate simulated clearance before proceeding. |
| Stop | Return print then refuel to ambient, stop both regulators, disable motors and turn off the gripper. These six commands must retire at the expected position with 40 pairs counted. Verify both GOODBYE replies before accepting disconnect. Reopen and compare saved progress. |

The saved `home` location remains (500, 500, 500). Startup never commands
that waypoint. The [D04 route](../tools/qualification/hil/d04.py) starts
at the 250-unit backoff. Reject a report of the waypoint before pickup.
The [bench source check](../tools/hil_pilot_contract.py) still identifies
the earlier application. A future hardware run needs a separate review
of the updated source and travel from this starting position.

The app's disconnect callback can run after a timeout. Replay requires
the matching BYE_ACK and BYE_DONE from the byte stream. A closed port
alone cannot satisfy that check.

One reader generation and one set of receive counters span the full
connection. Replay decodes the original reads and checks command bytes,
ACKs, split status frames, saved intent, handoffs and credit. Compare
the recorder with **all** status messages, including startup and shutdown.
The smaller route-only count must fail this check. History workers may
outlast a status interval. The simulated peer continues to send both
status chunks while Qt waits. When B1 is executing it reports the preceding
retirement until the completion arrives. No watchdog limit changed.

## Failure and recovery

[The simulator](../tools/qualification/hil/d04_simulation.py) uses the
existing exclusive lock and session journal under a new temporary root.
The 45-minute model reserves ten minutes for recovery. The simulated
owner checks two raw watchdog samples, a candidate SAFE inventory,
same-boot closing SAFE and restored SAFE. Tests supply simulated option
bytes, image identity, SAFE reports, recorder, elapsed time, boot,
operator and postflight evidence. No DFU permission is issued.

- A refused fixture stops before installation. After an attempted
  installation, including an option refusal or interrupted download,
  the owner quiesces the fake app and attempts the pinned release once
  if clearance is established.
- From the start of pickup through confirmed withdrawal, any unresolved
  stop blocks further commands and simulated reset or restoration.
  The journal stays in `recovery-required`. This models the requirement
  to stop for Conary. It does not implement a physical emergency stop
  or a way to clear a live lock.
- A close request during the B1 pause preserves A1 and B1 and sends no
  Resume. No retry, automatic gripper action, park, Home or return is
  issued to resolve uncertainty. Preserve the pending transfer record
  and follow [Review Rack](rack_transfer_recovery.md) after trained
  inspection, safe clearance and reconciliation.
- Failed restoration, incomplete released SAFE or failed postflight
  keeps subsequent sessions blocked. A successful restoration after
  a failed test leaves the test failed. D05 resources are observations
  only. No physical task coverage or margin is certified here.

## Add or run one interruption

For a new failure, change the feedback in [WaterPeer](../tests/hil_water.py)
and add a case at the corresponding stage in [TestInterrupted](../tests/test_hil_d04_session.py).
Reuse the normal app commands. For example, `stale-width` acknowledges
the refuel width command but keeps reporting the old value. The session
must stop at the width check before Open or pickup. A later failure for
another reason cannot pass this case.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', 'tests/test_hil_d04_session.py::TestInterrupted::test_startup', '-k', 'stale-width'
)
```

Drop the `-k` pair for all startup refusals. Run `test_lifecycle` for a
successful round trip or the session file for changes to shared behavior.
Use `review=True` for an uncertain handoff or clearance. It checks the
recovery hold and forbids restore. Otherwise check one verified restore.

Startup refusals need no history and must fail before the first lookup.
For later stages the shared `peer` fixture prepares 96 recordings once per
module. Each case gets a new queue, journal, experiment and writable
history store. Lookups still validate the original recordings. Use private
recordings for any test that changes them.

In the M32 Windows pilot, pytest time for the same successful session and
15 interruptions fell from 96.53 s to 27.30 s. All four completed lookups
still validated 96 records each. The separate stale-width case took 0.36 s
including setup and teardown, or 10.48 s for the full worktree command.
These times describe one local comparison.

## Reproduce on Windows

Use the [isolated worktree](windows_worktrees.md).

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--tb=short', '--runxfail',
    'tests/test_hil_d04_session.py', 'tests/test_hil_d04_geometry.py',
    'tests/test_hil_d04.py', 'tests/test_hil_four_wells.py'
)
```

The isolated `test_lifecycle` directory contains `water-session.json`.
The separate, private Windows evidence directory
`LabCraft-verification/HIL-10B-0bd195cf` holds the two synthetic
recordings, journal receipts, saved-geometry test, replay script and
build review. Run its `replay_session.py` from the tested checkout with
the worktree interpreter and the original HIL-10A archive available.
Machine-specific geometry stays outside Git.

## Verified results

The original HIL-10B run passed all 391 Windows cases without skips, including the 22 session
cases and a private repeat using the previous LC-001 snapshot. The two
archived traces replayed exactly. Each contained one HELLO, 51 queued
commands, Pause, Resume and GOODBYE. Both captured 106 messages of each
status type in this run, including 57 of each during the Water route.
Counts can vary with the history worker. Both preserved all four credits.

A separate audit of 23 temporary journals found two normal completions,
one preflight refusal, eleven failures followed by verified simulated
restoration, six stops for inspection and three interrupted or unverified
recoveries. These were intentional fault cases. The audit found zero DFU
permits. The private archive includes `journal_audit.py` for reproduction.

The 713 firmware tests passed. The Production binary matched the ELF
and changed only in four timestamp bytes. Ten existing Qt deprecation
warnings and three compiler warnings remain.

## Next boundary

Connect the same sequence to the attended workflow behind closed
admission. Test with simulated transport and device ownership first.
Before a bench run, verify fresh machine data and the actual app's
preflights, head assignment, water volume, calibration, dock confirmation,
A1 orientation, travel and operator response to the first Open. Retain
the −2/+5 psi sensor limits and the loaded-fixture restrictions. Review
safe stop and release recovery with the head potentially engaged.
Keep one D04 session with [D05 observations](hil_9s_tracked_resources.md)
and a later matched Production comparison.

Revert this local milestone together with its matching Production
artifact to return to `0bd195cf`. No Pi rollback is needed.
