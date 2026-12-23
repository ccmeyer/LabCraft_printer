# HIL-8E.3a | Rehearsing C01 and C02 before selecting firmware

**Offline result.** Both simulated campaigns passed. There is no selected
candidate, live admission or qualification credit. The
[qualification order](hil_8e1_powered_session.md#qualification-order)
still requires two separate sessions. C01 needs inhibited drives and C02
needs an open-air fixture with powered regulators. Restoration and review
between them allow the operator to change the setup safely.

## Independent application review

I checked reliability commit `227015c3` (M9C.9) in its own worktree.
All 431 focused application tests passed with 21 Qt deprecation warnings.
An independent offscreen Qt exercise used the actual queue pump with
mocked frame writes and ACK waits.

- While the imager owned Recovery, deliberately selecting Restore/Close
  still restored the previous width and queued one exit to the saved pressure.
- Force close, reject, hide and shutdown each invalidated the child while
  active, while the width change was pending and after its completion
  before Qt processed the callback. Late callbacks sent no positive target.
  Opening Recovery during deferred imager closure also failed closed.
- Closing Recovery during an executing refill command and clicking again
  left that command alone. Completion issued no automatic retry. An idle
  machine and a fresh click were needed to reopen. Late completion and
  finished signals from the old child could not affect the new one.

Both original application failures stayed fixed in this review. An EXIT
already accepted by the controller belongs to the firmware. The separate
Pause investigation and M9C.10 review cover that boundary. M9C.9 has
not been merged here. Repeat these checks after integration.

## What the rehearsal checks

Use the [local commands](../tools/qualification/hil/rehearsals.md#rehearse-c01-and-c02).
The [fixture](../tests/fakes/diagnostic_qualification.py) produces observations.
The [verifier](../tools/qualification/hil/qualification.py) derives the plan
independently from the saved inputs. It uses a synthetic image identity,
build stamp and operator. Each campaign gets its own session, scope, run
numbers and one attempt. No between-test reset or retry is permitted.

| Campaign | Sequence after simulated installation | Required evidence |
| --- | --- | --- |
| C01 | SAFE, 1054, 2210, 2090, 1049, same-boot SAFE | Six generations, zero valve starts and all four [service checks](../tools/qualification/production_service.py) in order. |
| C02 | SAFE, 2149 SAFE probe, one 2149 FULL | Three generations, a non-actuating probe, one ordinary 2104 trace and 24/24 results. |

1. Check the previous release SAFE, two matching watchdog option samples
   with software start and simulated exclusive access before installation.
   Verify readback, reader readiness, an advancing pin boot, startup idle
   status, 30/30 SAFE, build identity and unchanged watchdog history.
2. For C01 require both channels to report at least 49 samples for 1054
   and 490 for 2210. Check freshness, gaps, spans, raw ambient values
   (1,638 +/-44 for 2210), four successful driver writes and the exact
   Production refusal for 1049. Exit 2 on 1049 alone proves nothing.
   Require the expected selector, gate, frame counts and handshake.
3. For C02 bind the simulated FULL confirmation to the validated probe,
   boot and run. The intended settings are 1.0/0.5 psi and 1,300/3,000 us
   at 20 pairs/s. Review those constants against the eventual image.
   Require both homes, ten alternating pairs, 20 completed timers,
   19 adjacent gaps and nine gaps per valve. Match five peak records,
   three threshold counts and interval distributions against the full
   trace. Both sensors must advance through export.
4. Check the entire v3 capture, including drain and reader closure.
   Retain raw inputs on failure. A rejected sample fails the run even
   when the first rejection is complete and readable. Require at least
   25% free stack per reported task. Use the shared
   [timing and resource screen](../tools/qualification/hil/peaks.py).
   A review blocks progression. Keep any comparison against matched
   hardware setup times for the attended evaluation.
5. Attempt simulated release restoration on every path. Check v1.3.1
   readback, a later boot with release SAFE, retained history, normal
   access, unchanged protected state and no residual process. Preserve
   separate work and recovery errors. C02 depends on a clean C01 result
   and its actual recorded release SAFE. The simulation supplies the
   successful review decision. Real review stays with the owner.

The SAFE collector uses in-memory frames. The service and pressure
diagnostics use synthetic decoded responses, trace chunks and recorder
logs. The fixture supplies option reads, installation, FULL confirmation,
restoration and final status. It cannot establish live permissions, real
watchdog behavior, physical pressure, valve timing or recovery. The saved
digests check consistency within a rehearsal. They do not authenticate
a live run.

## Verification and handoff

- The 15-suite regression run passed 866 tests. After tightening the
  pre-install check and pressure identities, all 99 final
  [qualification tests](../tests/test_hil_qualification.py) passed. They
  include interruptions during execution as well as damaged evidence.
  Invalid options blocked installation. A failed probe and a revoked
  simulated grant each blocked FULL. A lost result caused no retry.
- A copy of `qualification.json` reproduced the same results independently.
  Injecting a 22.858 ms print gap against 20 ms stopped C01 for review
  (exit 2). With final access also unverified the replay failed (exit 1)
  and kept the timing flag. Clean replay exited 0.
- The combined Debug gate passed 643 host tests and the build and resource
  checks. Production used 330,240 B flash and 102,344 B linked RAM.
  Minimum modeled margin was 160 B on MotorInit. Three existing warnings
  remain, one unused helper and two C++17 extension warnings.
  The tracked binary matches the ELF extraction. Four timestamp digits
  changed from `fa959dc4`. SHA-256 is
  `0cc42d6fcf8990fa74d5c4876dea07b9d970a09ffda5b72e62634ae538149c6d`.
  Reports, the application replay script and build outputs are retained
  outside Git under `LabCraft-verification/HIL-8E3a-fa959dc4`.

**Next review.** Independently challenge M9C.10 (`be37de62`) at both
sides of Pause, Clear and shutdown, including interrupted homing. After
review, integrate the approved changes while preserving the HIL recorder,
stack allocations and updater protections. Rebuild and review one new
Pressure v3 image from that integration. The earlier image beginning
`98add47a` predates the firmware change and stays reserved. The rebuilt
Production binary here cannot stand in for the new diagnostic image.

Before live C01, review both hosts' image and action restrictions,
watchdog reads, session limits, restoration and refusal paths. Keep parent
admission closed until separate approval. Follow the
[attended workflow](pi_development_workflow_plan.md) for publication,
preflight, grants, capture, independent final status and review. Repeat
that process for C02 only after C01 passes on the same candidate.
[Powered batching](hil_8e2_simulation.md) and D03 remain on hold.

**Rollback.** Stop using the offline commands. Revert this milestone with
its matching Production artifact if needed. No printer state changed.
