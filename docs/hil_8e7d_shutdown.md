# HIL-8E.7d | Print pressure during shutdown

**Keep C02 failed and C03/C04 on hold.** The MCU rejected a rising
print reading after dispensing ended. The check behaved as designed.
The timing points to early shutdown venting. The recording cannot
explain the rise. Keep the existing thresholds, regulator behavior and
qualification criteria.

## What the repeat established

The [repeat](hil_8e7c_c02.md) on LC-001 used the same Pressure v3 image as
the first C02. Both archives show 20 completed timers, no vent flag on
any queued pulse, and the same four startup messages. The [diagnostic
correction](hil_8e7a_diagnostics.md) accepted those messages on the repeat.
The original C02 failed its observer check. This repeat failed the
independent sensor check. Neither session earned a qualification receipt.

| Event in FULL run 1883531529 | Time from recorder start | Print evidence |
| --- | ---: | --- |
| Both regulators idle and valves closed | 6,609 ms | No rejections, largest accepted gap 13.000 ms |
| Export started | 7,054 ms | Unchanged |
| Export completed | 7,919 ms | Unchanged |
| One rejected conversion | 8,039 ms | 2,022 to 2,287 counts, regulator inactive |
| Recording stopped | 8,524 ms | 19.992 ms maximum gap, one rejection |

The rejection occurred 1.660 s after the final valve start and 1.430 s
after idle. The read succeeded, its sensor status bits were clear and
the step exceeded the 250-count limit by 15. Conary reported no unexpected
motion, sound, pressure behavior or intervention. The attended session
closed on released v1.3.1, revision 752, with SAFE 30/30 and access restored.

## Where venting fits

[Diagnostics](../firmware/Core/Src/Diagnostics.cpp) pauses both regulators,
closes their vents, checks idle, ends the cadence trace and exports it.
The detailed trace followed **refuel** and stopped before shutdown.
The independent [recorder](../firmware/Core/Src/PressureProbe.cpp) continued
sampling. The [Pi collector](../tools/run_selftest.py) sent GOODBYE after
the self-test completed. In [performShutdown](../firmware/Core/Src/Orchestrator.cpp)
the MCU opens both vents, disables the motors, waits 500 scheduler ticks
at 1 kHz, closes the vents and sends BYE_DONE before stopping the recorder.

The rejection was 485 ms before recorder stop. On a nominal clock that
falls about 15 ms into the 500 ms wait, plus any time between the end of
that wait and recorder stop. The valve commands precede the wait.
This estimate cannot date either physical valve movement. The scheduler
uses SysTick, the recorder counts HAL milliseconds on TIM6, and the Pi
timestamps buffered serial reads. The host saw 500.624 ms between the
two goodbye acknowledgements. That supports the sequence but cannot
synchronize the three clocks.

## What the filter proves

The [sensor task](../firmware/Core/Src/PressureSensor.cpp) keeps visiting
both ports while regulation is paused. It checks the received frame before
the recorder observes the decision. [PressureChannel](../firmware/Core/Inc/PressureChannel.h)
allows certain fresh, falling readings during the first 100 ms of an open
vent command with the GPIO high. An upward step still goes through
[normal validation](../firmware/Core/Src/PressureRegulatorMath.cpp).
The default print step limit and shutdown vent sequence also exist in
the v1.3.1 source. These captures only establish the event on the candidate.

The portable C++ replay reproduced the rejection with the opening flag
both clear and set. The first spike retained 2,022 as the comparison
value, marked the channel invalid and broke readiness continuity.
Consequently the next observation was ineligible for the falling exception.
Across all 65,536 words with both flag choices at both observations,
the next valid word could only be **1,772 through 2,272** inclusive.
A direct return to the 1,550–1,725 ambient band would have caused a
second rejection. The exact neighboring values were never recorded.

For example, a synthetic fall from 2,512 to 2,022 while venting, then
2,287, 1,900, 1,710 and 1,640 yields just this one spike. Starting
instead at 2,222 with the vent flag clear gives the same rejection.
The recorded pair alone cannot distinguish these histories.

A later accepted sample is required by the data. The recorder counted
850 print intervals with a truncated mean of 10,019 µs. Their combined
span was at least 8,516,150 µs, longer than the 8,039 ms to the rejection.
The accepted-sample counter advances only on valid readings. A synthetic
sequence with one intervening rejection reproduced a 19.992 ms gap
without a stalled sensor task. The record lacks the endpoints of the
largest gap, so this remains a plausible explanation. The [15 ms
screen](../tools/qualification/hil/peaks.py) applies to the whole FULL
generation. The rejection independently fails the run.

## Archived comparisons

These four complete ten-pair streams have an after-export snapshot.
In each one the recorder ran another 605 ms and counted 60 further
attempts on each port. The repeat had 59 accepted print readings in
that interval. The other three had 60. This comparison is descriptive.
Different images and a small sample cannot establish a failure rate.

| Session prefix | Recorder | Maximum print gap at export / final | Print rejects |
| --- | --- | ---: | ---: |
| M4.5C `b949d946` | v1 | 14.000 / 14.000 ms | 0 |
| HIL-6E.3b `1ff11347` | v2 | 12.000 / 13.001 ms | 0 |
| HIL-8E.7 `1342e509` | v3 | 12.000 / 12.000 ms | 0 |
| HIL-8E.7c `33b8f31d` | v3 | 13.000 / 19.992 ms | 1 |

The [earlier 200-pair failure](hil_6e3d1_rejections.md) had one print
rejection and a 20.000 ms gap. Its v2 record lacks the reason and time.
The later v3 sustained run had zero rejections. Treat those app sessions
separately. The comparison excludes incomplete generations, simulations
and early logs without the export markers.

## Proposed next measurement

Use a qualification-only recording on the existing debug channel. Start
with an offline prototype and a replay of synthetic shutdowns. Keep the
Production path and the application protocol unchanged.

1. Timestamp each port's shutdown vent open and close commands on TIM5.
   Save the vent predicate and any GPIO value already read for each
   sample. Mark unobserved values explicitly. A high pin cannot prove
   physical valve movement.
2. Keep a small fixed window of consecutive print and refuel visits
   around vent opening, including the prior two visits per port and
   the next four. Retain the first rejection independently. Include
   port, timer, incoming word or acquisition failure, previous committed
   value, validity and reason. Record the two accepted timestamps
   spanning the largest print gap. Use the existing observations,
   with no extra sensor transactions, waits or logging in the control loop.
3. Export after BYE_DONE. Bind the additional records to the exact
   recorder version, image, run and generation. Test overlap, missing
   samples, counter wrap, timeout, duplicate records and incomplete
   close. Keep old recordings readable and every rejection disqualifying.
   Measure RAM, flash, stack, update time and critical-section cost
   before considering a powered test.

A rise aligned with the command would direct attention to the pneumatic
or sensor response. A mismatch in channel, frame or timing would direct
attention to acquisition. Physical attribution may still require a separate
measurement. A clean repeat alone cannot identify this event's cause.
No repeat, bench change or new admission is part of this investigation.

## Verification

The external folder `LabCraft-verification/HIL-8E7d-d51cbf6a` contains
the comparison, replay source, logs and checksums. Both original C02
manifests matched (49 and 99 files). Three damaged copies of the repeat were refused.
All 679 firmware host tests and 166 focused Python tests passed. The
standalone compiler warned about an existing conversion in the refuel
vacuum branch of `pressureValidation`. The print replay never selected it.
This milestone changes documentation only. Withdrawing the note has
no effect on firmware, qualification policy, the Pi or the original evidence.
