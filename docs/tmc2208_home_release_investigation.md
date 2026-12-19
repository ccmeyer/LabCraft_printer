# TMC2208 regulator home release investigation

[LAB-104](https://linear.app/labcraft-workspace/issue/LAB-104) · [Milestone 3A](tmc2208_production_reliability_plan.md#3a--investigate-tmc2208-regulator-reversal-and-home-switch-release)

## What stopped the customer run

The MCU logged a failed automatic refuel home. It opened the vent output, detected the home limit during approach, commanded the reversal and failed to confirm release before the fine approach. It canceled dispensing and latched an autonomous home failure. The firmware path pauses both regulators, which explains why pressure recovery and printing did not resume normally. The physical reason the switch input stayed high is unresolved.

The two later unresponsive bundles contain **one** identical, 321-entry pre-reset log, including its capture time. Entries 308–315 (zero-based) show the following sequence.

1. The last travel warning showed refuel at 98,560, target 1,900 and control 1,903 counts. It does not identify which trigger subsequently requested home.
2. The home input was initially released with a valid timebase. About 5.91 seconds later by log timestamps, the pre-fine release check failed after 6,400 steps. The final diagnostic read the active-high refuel home input high (`idr=1`). There is no continuous raw pin trace.
3. The regulator canceled dispensing. The orchestrator logged `autonomous_home_failed`. This is a separate event from the later serial timeouts. The log does not show two new home failures.

The per-move latch resets at each move. A cleared latch in the final backoff diagnostic does not contradict earlier approach detection. The cumulative hit count includes earlier homes. It cannot count switch bounces in this one move. No separate rejected-start, invalid-terminal or move-timeout error is recorded for this backoff.

## How the two paths differ

The tagged v1.3.1 and v1.3.4 versions of `Stepper.cpp` match each other. Before 3A, the branch added diagnostic measurements and staged-test protection to that file. The production release loop used the same guard and completion checks. This source comparison cannot identify the exact installed customer image.

* **Home.** [PressureRegulator.cpp](../firmware/Core/Src/PressureRegulator.cpp) routes the travel threshold, extent input and safety requests through `homeWithValveFast`. Commanded homes supply their own parameters to `homeWithValve`. The 2104 setup homes and default automatic homes request 30,000 logical steps/s coarse, 3,000 slow and a 400-step release chunk. Auto home pauses dispensing and opens the vent before calling [Stepper::home](../firmware/Core/Src/Stepper.cpp). A failed stepper home closes the vent output and cancels dispensing. [Orchestrator::latchHomeFailure](../firmware/Core/Src/Orchestrator.cpp) handles the autonomous failure notification.
* **Manual syringe reset.** The separate `CMD_RESET_PRINT` and `CMD_RESET_REFUEL` handlers call `resetSyringe`. This opens the vent and requests the difference between the current estimate and position 500. It polls busy with a timeout, closes the vent and on nominal success waits one second before resuming. It does not perform the switch seek, release test or reference zeroing. The current reset path also ignores move acceptance and lacks an endpoint check. No matched manual-reset trace was available. A successful reset cannot validate home release.

## Reading the step counts

On the dual-channel board both regulators command DIR low toward home, high away and low again for fine seek. Print uses PF9 STEP, PF10 DIR and PG11 home. Refuel uses PC13 STEP, PF0 DIR and PG12 home. The far extent inputs PG13 and PG14 are separate. Testing those inputs does not validate PG11 or PG12.

* **Coarse stop.** A confirmed input in the step interrupt takes the limit-abort path, stops the timer and drives STEP low, accounting for an outstanding half-cycle. The home code sets a soft-stop flag, but this confirmed-limit path calls `stop()` directly. Motion can continue during the 15 ms confirmation window. At a constant requested 30,000 logical steps/s that interval represents about 450 steps. This illustrates why a single 400-step reversal can be insufficient. It is not a measurement of contact position, braking distance or actual travel.
* **Release.** Pre-fine release always requests at least one chunk. Each accepted chunk must finish with completed state and reason, matching target, recorded endpoint and controller position. The release check can qualify the 15 ms interval during motion or while sampling at rest. An unconfirmed release requests another bounded chunk. A final check can accept a late release without more motion or reject an input that reasserts. The normal guard is 16 × 400 = 6,400 logical steps, subject to the axis cap. The release failure occurs before fine seek, zeroing and final backoff.
* **Counts and position.** [MotionUnitScale.h](../firmware/Core/Inc/MotionUnitScale.h) and the configured MRES 3 double-edge mode imply 200 high/low cycles per 400 logical steps. Sixteen complete chunks therefore imply 3,200 expected cycles or 6,400 STEP transitions. These are derived from controller accounting. There is no independent electrical edge count, per-driver verification or plunger position feedback. Successful fine seek requires a fresh limit hit, sets zero and commands another 100 steps away. The resulting position 100 alone does not establish that the final pin is clear.

## Comparison with retained 1B runs

Fourteen local 2104 collector reports, including failed trains, contain 28 successful setup homes. Five additional automatic homes completed. A sixth automatic home ended during coarse return. The 33 completed sequences ended at logical position 100. Three needed one pre-fine chunk and 30 needed two. The complete train verdict remains separate from each home observation.

| Setup group | Print | Refuel |
| --- | --- | --- |
| First train in each of ten sessions, software origin 0 | Coarse 152–92,634. One release at 400, nine at 800 | Coarse 154–7,450. Two releases at 400, eight at 800 |
| Four repeats without reboot on `2c0117b0` and `fd0645c2` | Coarse 12,122–13,100. Release 800 in 310–311 ms | Coarse 6,170–7,412. Release 800 in 310–311 ms |
| Four repeats, setup pressure settling | 1,851–1,861 ms | 1,299–1,319 ms |

The first group begins with a reset coordinate, with unknown physical position and temperature. The 400-step releases followed the three shortest seeks (152, 154 and 156). On same-boot repeats, coarse counts exceeded the starting coordinate by 466–494 print and 516–622 refuel. This difference is relative to the previous fine zero. No raw contact position was recorded, so it cannot give contact-to-stop distance. The print and refuel pressure targets also differed (1.0 and 0.5 psi), so their settling times do not isolate a motor difference.

| Automatic run and image | Channel | Start → coarse travel | Pre-fine steps / ms | Trigger to close, ms | Close to ready, ms | Ready to next selected pulse, ms |
| --- | --- | --- | --- | --- | --- | --- |
| 2912918595 · `83ed8f42` | Refuel | 6,590 → 7,154 | 800 / 311 | 916 | 1,230 | 3 |
| 3578557650 · `fd0645c2` | Refuel | 6,772 → 7,394 | 800 / 311 | 892 | 1,239 | 2 |
| 2124391413 · `fd0645c2` | Refuel | 6,728 → 7,392 | 800 / 311 | 886 | 1,220 | 3 |
| 1687912734 · `fd0645c2` | Print | 11,608 → 12,086 | 800 / 310 | 1,106 | 1,685 | 2 |
| 166968960 · `d69e82e8` | Refuel | 100,000 → 100,562 | 800 / unavailable | 4,007 | 1,364 | 4 |
| 3774506038 · `2ff02054` | Print | 100,000 → 40 | Unreached | Unavailable | Unavailable | Unavailable |

“Coarse travel” is the magnitude of software position change during the seek, not the ending coordinate. Both staged runs saw the step threshold first. Refuel completed another three pulses after recovery. Print stopped at position 99,960 when the diagnostic pressure guard intervened. That trial never exercised the release check. Two earlier staged print tests ended before triggering a home. Run 2912918595 completed the home but failed a later diagnostic guard. The initial 1B.2 cadence failure likewise does not invalidate its two setup home records.

## Reproduction and handoff

The [host tests](../firmware/tests_host/tests/test_stepper_limit_policy.cpp) exercise the same [release loop](../firmware/Core/Inc/StepperLimitPolicy.h) as the target. They supply move and switch-check outcomes at the task boundary. A permanently asserted input fails after 16 completed chunks and a final check. Tests also cover late release, reassertion between checks, cancellation, start rejection, timeout, a shortened guard and an idle check. The [source contract](../tests/test_homing_move_start_contract.py) checks reversal direction, terminal checks, defaults and the failure exit before fine seek. No peripheral or physical reversal is simulated.

**Diagnosis.** The observed failure is reproducible in software with a persistently asserted input. It did not recur in the bench records. Normal confirmation travel helps explain an 800-step release but does not account for the customer exhausting eight times that amount. A missing or ineffective reversal, intermittent mechanical binding, persistent electrical assertion or repeated loss of a stable release window remain distinguishable possibilities. The normal retraction sound and later recovery cannot separate them. Keep the existing travel guard.

**Deferred checks.** In 3B cover refused, canceled, timed-out and incomplete moves separately from completed moves without switch release. Preserve the failed channel and phase, terminate pending waits and keep printing blocked through reconnect or queue clearing until verified recovery. In 9 compare commanded, repeated and automatic homes against manual reset on each channel under separate attended authority. Correlate raw/confirmed switch levels and stopping positions with DIR, STEP, first reverse edge, independent travel observation, fine hit, final switch state, valve output and fresh pressure. Include the missing staged print comparison. No intentional jam or forced overtravel is needed.

**Rollback.** Revert the 3A commit together with its matching Production binary. No protocol, travel setting, diagnostic inventory or installed device changed in this offline investigation.
