# HIL-9D | Deliberate refuel exit

**Local integration only.** M9D.3 resolves the direct switch conflict in
the offline cases. D03 remains on hold pending a way to measure the
handoff on the board and agreement on the vacuum fixture. Keep the
reliability task paused on firmware changes while selecting the next build.

## Requalification scope

The change is internal to a single EXIT. The app still waits for the saved
width before Restore/Close. Switching to Refill still waits for EXIT to
retire before sending 5,000 µs. Neither path sends a separate ambient
command. C03 deliberately settles in vacuum at zero before EXIT. It
cannot cover the direct transition from Pull Back.

Use the [requalification rule](m9_qualification_plan.md) and
[case IDs](m9_qualification_matrix.csv). The R sensor shares its task and
bus with print. The change also touches timer admission and memory.
A replay cannot measure scheduling or pressure on a different image.

| Cases | Disposition for the next candidate |
| --- | --- |
| B01–B06, B12–B14 | Bind source, image, build stamp and profile. Check linked budgets, sensor validation, timer guards, home and fault handling, stops, service eligibility and offline refusal tests. Measure live task margins separately. |
| B07–B11 | Preserve the offline app, queue, recovery and storage results where source and inputs match. Recheck the EXIT callers, ownership and retirement. A firmware change alone does not call for re-running unrelated storage scenarios on the printer. |
| C01 | Repeat the inhibited passive suite and verify restoration before powered use. |
| C02, C03, C04 | Repeat the short ten-pair run, startup and vacuum cycle, and sustained 200-pair run on the same reviewed diagnostic image. Check both ports, dispatch, pulse timing and shutdown. Preserve the original vent rule and thresholds. |
| C05 | Electrical measurement remains deferred. No new electrical claim. |
| D01 and D02 | Still pending. Retain the combined home, reset and independent pressure plan with one connection. Use the final qualified image and approved fixture limits. |
| D03 | Still pending. Run separately only after a raw handoff record, the adapter and the vacuum fixture have been reviewed. Require the actual Recovery dialog, settled dwell and saved target. Refill, edited zero, ordinary restore and interruptions are separate offline controls. |
| D04–D05, E01–E05 | Retain workload and task margin checks, staged home and limit cases with their own builds and fixtures. Keep E05 conditional. No credit from the direct EXIT test. |
| F01–F09, G01–G09 | Keep Production passive, tracked dispense, fault recovery, loaded home, operator and recovery checks in the existing plan. Exercise affected live paths on the final pair. Preserve unchanged offline file inspections. |
| H01–H02 | Verify released recovery and access after each session. Reconcile all approvals, evidence and residual risks against the exact images. |

Freeze the diagnostic evidence format **before** repeating C. If D03
needs a firmware change, review it first so the same recorder can cover
C and dry work. Keep the original C01–C04 runs with image `ebd9c4cb`,
including C02's documented exception and C04's timing decision. Neither
exception applies automatically to a new run. Keep D01+D02 combined.
Shared powered sessions still require separate qualification.

## Offline verification

Starting from HIL `fd0ec220`, apply the firmware and host test delta
from reliability `58a73884` to `2cc29bbc`. Ten of the thirteen files
match the reliability revision byte for byte after line ending
normalization. The only differences in the other three are the existing
HIL vent and sensor observations and the appended task tests. Keep the
HIL stack reservation and shutdown recorder. No change to the app,
protocol, pressure filter, tuning or operational permissions.

* The original filter rejected every first ordinary conversion after raw
  764. Raw values below 1,200 violate the rail and all others exceed the
  250-count step limit. Across the 17 qualifying ambient values and all
  65,536 possible next words, 8,517 combinations passed. The recorder
  retained all 1,105,595 first errors after good readings resumed. These
  are exhaustive input combinations. They do not measure failure rates.
* [Independent sensor tests](../firmware/tests_host/tests/test_hil_refuel_exit.cpp)
  feed the real pressure channel, EXIT guard and v4 first-error recorder.
  They cover 4,096 six-read schedules, timer and ID wrap, reads crossing
  the command or closure, missing data, slew and freshness boundaries.
* The review of the first implementation showed that a terminal success
  could bypass the timeout. Matching counters could also represent the
  wrong displacement. Both cases are corrected in `2cc29bbc`. The
  [task tests](../firmware/tests_host/tests/vacuum_interruption.inc.in)
  exercise the guarded paths. A separate run against the integrated
  handler used the configured 40,000 units/s and reset from 20,000 to 500.
  Across 24 cases with tick wrap, only 19,500 edges observed before
  4,488 ms succeeded. All 250 simulated stops across the 50 settling
  waits withheld publication.
* The HIL-9C simulator previously opened the vent before the first ordinary
  result. The new replay requires that conversion to pass before venting,
  checks the reset deadline and rejects the old record. The revised
  simulation gave **review** with command and EXIT checks passed.
  The production and synthetic results remain separate.

The integrated Python run passed 1,744 cases and exposed two source
checks tied to a former direct motor call. Both now follow the guarded
helper. The [additional check](../tests/test_homing_move_start_contract.py)
also detected four in-memory bypasses of enable, forwarding, pin and
timer admission. All 439 focused tests passed on the final source,
including 144 dry cases. Matching the two test lists gives **1,752
distinct passes** across those runs. See `integrated.xml` and
`focused-final.xml` for the separate results.

## Integrated Debug builds

| Profile | Flash bytes used / free | Linked RAM bytes | SHA-256 |
| --- | ---: | ---: | --- |
| Production | 337,968 / 55,248 | 102,392 | `742a01fc681e93498b48ee57cdfd33eaaf5f0ffabcdf940edd5ba5170731e06d` |
| Pressure v4 | 352,816 / 40,400 | 104,320 | `19afbde17e25b16ada4eeb7c838f91d3676b5a9c5bdfa77c746887f57e313d75` |
| PressureLimitRefuel | 348,312 / 44,904 | 102,840 | `40ab760faa209973d0d8a41e6ed7e81c616d9a1e4602247e66994582c540fef4` |
| PressureLimitPrint | 348,296 / 44,920 | 102,840 | `4157d74ddcdfa170be2916692ce46fa2a6c18b5adc15cf170f7062cb02770012` |

The four Debug gates each passed 708 host tests. All four images matched
independent ELF exports. Only the build stamp changed between the two
Production builds. All 18 modeled task margins remained positive after
the 208-byte context allowance. The minimum was 160 bytes. The main stack
reservation remains 2,048 bytes. Live stack use and timing remain open.
The compiler reported the existing unused gripper crash test and two
C++17 extension warnings.

**The separate Developer build failed to link.** It exceeded flash by
5,584 bytes. Reliability measured 592 bytes over on its unchanged parent.
The combined build therefore cannot supply a Developer image for the
factory checks. No coverage was removed or build settings changed.

Only Production is tracked. Every new digest was refused by all eleven
specialized image checks tested against the released v1.3.1 binary.
The generic single-image filter accepts a distinct stamp. This alone
grants no access. Keep diagnostic binaries off bench branches until the
exact digest and source are reserved and reviewed on both hosts.
All six parent pins remain empty. No publication or device operation.

Evidence is in `LabCraft-verification/HIL-9D-20261221-172215` on the
workstation. Compare `original-rate.log` with `boundary.log` and see
`D03-final`, `final-replay.json`, `filters.json`, the profile reports
and build logs. For rollback revert this milestone with its matching
Production binary. The previous direct switch conflict would return.
There is no device rollback.

## Evidence boundary

[The D03 simulation](../tools/qualification/hil/rehearsals.md#d03-vacuum-recovery-replay)
checks command order and interprets a synthetic record. The existing
five-sample UART average hides the handoff and Pressure v4 cannot recover
it. One bounded, session-bound terminal record per EXIT could capture the
last two qualifying vacuum reads, first ordinary attempt and latest fresh
post-closure sample. It also needs the request and closure fences, phase
and stop information, reset result and counts, valve state, settling and
publication. Keep missing and failed observations distinct. Do not stream
every conversion. Decide recording and transport separately.

A delivered stop can cancel pending work. A silent link loss does not
deliver a stop. Host tests do not establish physical valve action, motor
travel, actual pressure or real-time response.
