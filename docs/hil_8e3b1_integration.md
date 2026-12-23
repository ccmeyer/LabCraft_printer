# HIL-8E.3b.1 | Vacuum interruption and regulator homing

**Decision.** The [HIL-8E.3b finding](hil_8e3b_review.md#blocking-finding-during-the-required-fresh-home)
is resolved in the offline tests. Integrate the M9C.10 and M9C.11 firmware
and host tests on the HIL branch. Keep the new Pressure v3 build outside
Git for review. C01 through C04, powered batching and D03 remain on hold.

## What happens when the controller receives a stop

A stop can arrive between taking a command from the queue and starting
either regulator. It can also arrive after both workers have been told to
run but before either has opened a vent. A correct command counter alone
cannot show whether the hardware was asked to start.

| Point of interruption | Behavior in this candidate |
| --- | --- |
| Pause before vacuum motion starts | Withhold timer start, pressure publication and success. |
| Pause during the initial vacuum entry home | An explicitly canceled home can restart on Resume. A completed home cannot authorize replay of an interrupted pressure change. |
| Pause after a vented syringe move starts | Only the already armed move may finish under monitoring. Close the vent and withhold the target, dispense permission and success. |
| Pause during settling or before target publication | Do not apply the target. An already completed publication stays complete. |
| A transition is held | Require a confirmed Clear. If vented travel began, also require a new successful refuel or paired home before admitting pressure or dispensing. |
| Stop during that required home | Check before each new worker and signal cancellation to any active worker. A completion event alone cannot establish the reference. Explicit Resume can restart a paused home. Clear or disconnect cancels it. |
| A real regulator fault | Preserve the fault and its separate recovery procedure. |

See [operator guidance](print_recovery.md#pausing-printer-head-recovery) and
the [firmware map](../firmware/docs/repo_map.md#vacuumgrippervalves).
The receive interrupt sets flags. The workers check their cancellation
tokens before opening the vent and before starting the timer. The
ordering is based on MCU receipt. A running home cancels cooperatively.
The tests cannot measure host-to-MCU delay, extra physical steps, valve
closure time, actual pressure or the position of a syringe.

## Independent checks

The integration starts from HIL `85b5ac52`, including the reviewed Recovery
application. The firmware sources come from reliability `be37de62` and
`4d714188`. Preserve the HIL recorder in Printer, the existing host
coverage, the 2,048 B main stack and the HIL updater protections. There
are no protocol, pressure tuning, watchdog or live runner changes.

- Reproduced all 12 original stop schedules on the M9C.10 preview. Ten
  allowed late work, with 13 worker notifications after a stop. With
  M9C.11 the same 12 schedules produced zero late notifications, vent
  openings or timer approvals. The old success
  counter and outstanding reference stayed unchanged in every case.
- Discarded a mixed harness run that retained the earlier worker code.
  Regenerated the receive and worker paths from the corrected source
  and checked the cancellation tokens against the active worker slots.
  All six independent tests passed, including 238 vacuum transition cases.
- Deferred both workers together. Ran print first and refuel first under
  Pause, Clear, GOODBYE, busy HELLO and an uninterrupted control. In all
  eight stopped cases both workers canceled even when completion events
  won the wait. Both uninterrupted controls succeeded. The ten schedules
  are deliberate test cases. They do not measure failure frequency.
- The checked-in [vacuum tests](../firmware/tests_host/tests/vacuum_interruption.inc.in)
  and [home tests](../firmware/tests_host/tests/fresh_home.inc.in) also cover
  fault precedence, missing workers, retry ordering and a new Pause
  superseding a stale Resume. The combined Debug gate passed twice with
  679 tests, 5,701,699 checks and zero ignored on each run.
- The initial Python run passed 1,376 tests and exposed two obsolete
  source assertions. The edge-count test failed on the HIL base too.
  It now requires observed edge counts across a pause. The interlock test
  requires the stricter Resume, Clear and command completion guards.
  Deliberately replacing the observed count with the programmed count or
  removing the fault guard made the corresponding check fail. All 116
  focused contract tests passed. The complete rerun passed all 1,378 tests with
  21 deprecation warnings and no skips.
- All three [HIL-8E.3a replays](hil_8e3a_qualification.md) matched the
  saved success, review and failure results, including exit codes 0, 2
  and 1 respectively. These are simulated sessions.

## Integrated Debug builds

| Profile | Embedded stamp | Flash used / free (B) | Linked RAM (B) | SHA-256 |
| --- | --- | ---: | ---: | --- |
| Production, tracked | Dec 21 2026 08:40:10 | 333,072 / 60,144 | 102,344 | `bef979a838c05a6ae386f2ae4e9a127ccabcfb10dd0ccab8f4ca051b45fb1595` |
| Pressure v3, external | Dec 21 2026 08:36:45 | 346,336 / 46,880 | 104,072 | `3a57e9dea37aa0069d9163b4e644e7a6093f3bf7f0792c657468c3d57f29ef4e` |

Both binaries matched independent ELF extractions. Only Pressure contained
the v3 recorder markers. The two HIL Production builds differed only by
time. Against the reliability binary the only other difference was the
linked `_sbrk` stack reservation, 2,048 B here versus 1,024 B there.
The 384 KiB application flash and 128 KiB RAM checks passed. The smallest
modeled task margin was 160 B in MotorInit on each build. Each regulator
home task retained 320 B in Production and 296 B in Pressure. These static
estimates exclude unmodeled indirect calls, dynamic frames and assertion
termination. Live stack usage remains unmeasured. Three existing compiler
warnings remain, one unused helper and two C++17 extension warnings.

## Before any staging

**Follow-up.** [HIL-8E.4](hil_8e4_qualification.md) closes the generic
image admission gap described below. It keeps C01 admission closed on
the integration branch and C02 limited to preview.

The new digest is outside the current reservations. Offline filter calls
rejected it for C01, C02, repeat, reduced and staged homes, the inhibited
pair and both app actions. The generic single-candidate filter accepted
the bytes with a distinct comparison stamp. That check alone cannot grant
a session. Keep the older `98add47a` image reserved for historical use.

Review restrictions on both hosts for the exact new digest, source, stamp,
action and fixture before staging. Preserve old reservations and replay.
Check refusal paths, watchdog sampling, deadlines and release recovery.
Keep the parent pin empty pending separate review. Follow the
[qualification order](hil_8e1_powered_session.md#qualification-order)
and [attended procedure](pi_development_workflow_plan.md). C01 needs an
inhibited fixture, verified restoration and review before the separate
powered C02 on the same image. No live verification took place here.

The workstation evidence directory is
`LabCraft-verification/HIL-8E3b1-85b5ac52`. See `comparison.json`,
`after.log`, `extra.log`, `final-gate.log`, `final-builds.json`,
`contract-checks.log`, `final-tests.log`, `filters.json` and `commit.json`.
For rollback, revert this integration together with the matching tracked
Production artifact. That restores the earlier interruption behavior.
Discard the external build from consideration. No device rollback is needed.
