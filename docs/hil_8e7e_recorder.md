# HIL-8E.7e | Offline shutdown recorder

The standard Pressure build now records enough detail to test the
[shutdown hypothesis](hil_8e7d_shutdown.md) on a future C02. The two
original C02 failures stand. **Pressure v4 is offline only.** No new
firmware was installed. No bench parent or attended route was enabled.

## What a recording can answer

At shutdown, compare each port's open command with its last two sensor
observations before the command and the first four after it. Check the
first rejected word, the committed readings and both ends of the longest
gap between accepted print samples. This distinguishes a skipped reading
inside that gap from a rejection elsewhere. A GPIO level describes a pin.
Neither that level nor command timing proves that a valve physically moved
or explains why pressure changed.

The [fixed recorder](../firmware/Core/Inc/PressureShutdown.h) observes each
generation, including passive ones. Each channel has its own rolling pair
and four fixed slots. The [orchestrator](../firmware/Core/Src/Orchestrator.cpp)
arms the command recorder immediately before the shutdown vent sequence.
[Valve writes](../firmware/Core/Src/PressureRegulator.cpp) mark TIM5 just
after the GPIO command, inside the existing critical section. Earlier
homing or regulation commands do not set those markers.

The [sensor task](../firmware/Core/Src/PressureSensor.cpp) supplies the
same validation outcome and observation stamp used for the counters.
An attempted select without a frame is retained. The pin field reuses
the existing opening-window test and GPIO result. There are no additional
bus transactions, GPIO reads, delays, dynamic allocations or log writes
on the sampling path. The independent [first rejection](hil_6e3d1_rejections.md)
survives even if the event is outside the window. Only a new generation
clears the recorder. A matching HELLO retry keeps its partial evidence.

## Debug log and replay

[PressureProbe](../firmware/Core/Src/PressureProbe.cpp) exports the
numbered v4 rows after BYE_DONE, before the existing update-cost row.
The application serial protocol, SAFE inventory and control rules are
unchanged. All new fields use the existing debug UART.

| Record | Meaning |
| --- | --- |
| One `vent` | TIM5 origin and end, both opening and closing command stamps in print/refuel order, and the endpoints of the earliest maximum accepted print interval |
| Twelve `visit` rows | Fixed port and slot, TIM5 stamp, incoming word, previous and resulting committed raw values, rejection reason and pin observation |
| Slots 0–1 / 2–5 | Chronological pre-command / post-command visits on that port |
| Reason 0 / 1–5 | Accepted / low rail, high rail, spike, acquisition failure or sensor status. Failed acquisitions have no incoming word in Python. |
| Pin 0 / 1 / 2 | Unobserved / low / high. The driver checks the pin only during its existing vent-opening window. |
| Error bit 64 | Incomplete, repeated or out-of-order shutdown, missing samples or inconsistent gap. Any nonzero recorder flags invalidate the capture. |

[Python replay](../tools/qualification/hil/shutdown.py) uses unsigned
timer differences across rollover. It checks session duration, edge order,
the existing 500-tick settle interval, sample continuity, counters, the
first rejection, export snapshots and retained pulses. It requires the
reviewed digest and stamp from independent build evidence, plus the
expected ordered run IDs. A complete rejected stream still raises
`RejectedSamples` after CLOSED. Its affected generation contains
`shutdown.first_rejection_from_open_us` (signed) and
`shutdown.first_rejection_in_print_gap`. Corrupt or truncated evidence
cannot supply a conclusive diagnosis. Existing v1–v3 streams retain
their original formats.

## Offline verification on the HIL integration worktree

| Debug image | Flash | Linked RAM including reservations | Estimated spare stack in pressure task |
| --- | ---: | ---: | ---: |
| Production | 333,072 B | 102,344 B | 288 B |
| Prior Pressure v3 | 346,336 B | 104,072 B | 288 B |
| Pressure v4 | 347,872 B | 104,264 B | 280 B |

The rebuilt Production image differs only in four timestamp digits.
All three ELF exports matched their binaries. The Pressure v4 build
leaves 45,344 B in the application partition. Static direct-call
analysis includes 208 B for context. It excludes unmodeled indirect
calls and cannot establish runtime headroom. The minimum modeled
margin remained 160 B in MotorInit.

The offline image digest is
`ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397`
with build stamp `Dec 21 2026 12:40:07`. The
[contract](../tools/hil_pilot_contract.py) reserves both the preview
and final images. Neither is eligible for C01, C02, general pilots,
other pressure tests or release restoration. The v3 C01/C02 pins remain
empty on integration. Rebuilding changes the timestamp and digest.

Both firmware gates passed 683 host tests. The compiler still reported
the existing unused watchdog helper and two C++17 extension warnings.
Synthetic clean and rejected windows from the native recorder and logger
formats agreed with the Python decoder across a TIM5 wrap. A simulated
2,022 to 2,287 step was located 15,000 µs after the command and inside
a 19,992 µs accepted gap. These are synthetic times. All six archived
v1–v3 results matched the preceding investigation byte for byte.

Local verification records, binaries exported from the ELF files and
the synthetic examples are under `LabCraft-verification/HIL-8E7e-148a24ff`
in the Windows user profile. See the [replay guide](../tools/qualification/hil/recordings.md#offline-pressure-v4)
for the offline checks.

## Remaining decision

Before any powered use, review the exact image and prepare a separate
inhibited C01 assessment. Measure complete UART drain, sample timing,
update cost, critical sections and runtime stack and heap margins.
Retain the existing 5 µs update, 25 µs critical-body and 5 ms stack-scan
screens. The new rows add traffic only after shutdown. Neither timing
nor drain on LC-001 has been measured. Hold C02, C03 and C04 pending
that review. No regulator tuning or threshold adjustment is proposed.

To withdraw this work, leave the image offline. If reverting, revert the
milestone with its Production binary and retain the original archives.
Keep the v4 images excluded from all live paths.
