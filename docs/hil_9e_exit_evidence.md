# HIL-9E | Vacuum EXIT evidence and next qualification batch

**Offline candidate only.** The change in [HIL-9D](hil_9d_vacuum_exit.md)
shares the pressure sampling path with printing. Recheck C01–C04 on
one reviewed image before dry work. Use the same bytes for each case.
The existing supervisors still select their historical builds. This
milestone grants no hardware or release authority.

## Why two vacuum cases matter

C03 lets refuel pressure return to ambient before the app asks the
controller to leave vacuum mode. In D03 the Recovery dialog asks for
the saved positive target while refuel is still at −1 psi. The controller
has to manage the return itself. A five-reading pressure average can
hide the transition between the two validation modes.

Pressure v5 keeps four original conversions, the reset result and the
publication decision. It adds one summary to the existing debug log.
Changing the sequence or assertions in Python needs no new firmware
while these observations suffice. No command, control setting, filter,
status payload, safety interlock or admission rule changes.

## Proposed order

Follow the [qualification matrix](m9_qualification_matrix.csv) and
[requalification scope](hil_9d_vacuum_exit.md#requalification-scope).
Each row starts at generation 1 on a fresh boot. Stop for review on a
failed check, missing evidence, open disposition or uncertain restoration.
Never infer successful hardware operation from a Python replay.

| Order | Workload and expected observer layout | Evidence before advancing |
| --- | --- | --- |
| C01 | Drives inhibited. Six passive generations, zero EXIT. | All passive checks, matched boot and image, complete debug drain, resource and timing screens, released restoration. |
| C02 | Open air. Idle SAFE, 2149 SAFE, 2149 FULL with ten pairs. Zero EXIT. | Independent pulse trace, all 20 timers, peaks, interval minima, shutdown windows and owner review of any flags. |
| C03 | Startup and dry vacuum. SAFE, 15-command app workload, SAFE. One EXIT in generation 2 at sequence 13 from 1,638. | Check the explicit ambient step, the v5 handoff and reset, both targets, zero dispense starts, ordinary validation and shutdown. |
| C04 | Open air. SAFE, 200 pairs at requested 20 Hz, SAFE. Zero EXIT. | Check both channels, all 400 starts and completions, peaks, throughput and any review flags against the matched reference. |
| D01+D02 | SAFE, one combined 28-command app session, SAFE. Zero EXIT. | Review fixture range and travel first. Check independent homes, resets, target steps, holds and the uncommanded channel. |
| D03 | Separate approved dry vacuum fixture. Proposed SAFE, 11-command app session, SAFE. One EXIT in generation 2 at sequence 9 from 764. | Held for the adapter and fixture review. Require the real dialog, settled dwell, width retirement, direct return, independent observations and both SAFE boundaries. |

Do not transfer the original C02 vent disposition or C04 timing acceptance.
Keep the C02 ten-pair trace requirement. No change to the 30 s C04 host
deadline. D03 still needs approval of the path, range, calibration,
pressure bands, 60 s settled dwell, return and stop conditions. Other
Recovery dialog operations stay separate. Electrical measurement and
regulator tuning remain deferred.

The immediate next step is a review of this exact candidate and the
offline integration with the case verifiers. Preserve all earlier
watchdog, lock, identity, fixture, restoration and freshness checks.
Reserve the digest and source on both hosts before any bench staging.
A common image does not qualify a shared powered session. Only D01+D02
already has a combined recipe. Any reset or handoff between powered
cases still needs its own qualification.

## What the recorder proves

[PressureExit.h](../firmware/Core/Inc/PressureExit.h) is a fixed slot
owned by the standard Pressure probe. It uses the existing HELLO crash
snapshot for the boot count. A retry retains the slot. A new generation
starts empty. Only a non-factory R exit from vacuum starts recording.
A second such request saturates the count at two and fails the report.
All recording is task-context work under the existing locks. No extra
sensor transaction, delay, timer command or per-read debug output.

[The emitter](../firmware/Core/Inc/PressureExitReport.inc) runs after
BYE_DONE between the shutdown visits and recorder update costs. All
numbered lines include the HELLO run and generation. Each session adds
one `exit` row with boot and count. One monitored EXIT adds eight more.

| Rows | Interpretation |
| --- | --- |
| request | Regulator session from HELLO P2, command sequence, elapsed HAL ms since HELLO, acquisition fence, previous and requested restore targets, starting continuity and cumulative rejection count. |
| read 0–1 | Last two vacuum conversions. Require adjacent starts beyond the request fence, distinct completion ticks and raw values within 1,638 ±8. A transfer reserved before entry cannot count. |
| read 2 | First ordinary attempt. Freeze it even on rejection. Require the very next serial, normal rails and a step of at most 250 counts. |
| read 3 | Latest ordinary conversion started beyond the closure fence. Require the publication serial and age at most 20 ms. |
| reset | Mode switch before 12 s, handoff serial, open command and sampled GPIO high, move timeout origin after driver admission, initial position, requested rate and timeout. |
| settle | Terminal observation, requested and emitted edges, endpoint, motion reason, closure, serial fence, sampled GPIO low, completed waits, scheduler ticks and guarded reset result. |
| outcome | Last stage, sampled stop bits and fault ID on failure, interrupted travel, terminal marker, decision time, latest serial, actual restored target and agreement of both retirement counters. |

Stage 0 is empty. Stages 1–9 are request, switch, first ordinary read,
opening, admitted move, observed terminal, closure, settle and publication.
Stop bits 0–4 denote pause requested, paused, clear, shutdown and session
reset at failure handling. These snapshots can miss a transient stop.
A partial failure freezes its observations. Error bit 128 covers
incomplete, duplicate, failed or inconsistent EXIT recording. Any
nonzero flags rule out a successful decode. Preserve the raw capture,
including partial results. A missing shutdown may leave no terminal
report. Empty fields then supply no evidence.

Use unsigned 32-bit acquisition differences and request-relative HAL
milliseconds. Serial zero can follow wrap. Starts fence same-tick
events. The move budget is min(30,000, 4,000 + ceil(edges / 40)) ms.
Require actual travel to 500, equal counts, terminal observation strictly
inside the budget, 50 waits and at least 1,000 scheduler ticks. Allow
2 ms between clock domains without extending the 12 s or 36 s guards.
Compare with the recorded session origin, R sampling intervals and first
shutdown opening. No synthetic ACK clock is assigned to board samples.

A sampled output level cannot prove valve travel or flow. Motor counts
cannot prove physical displacement. The app trace still has to show
the right command, dwell, order, width, ownership, retirement and absence
of another command. Validate external boot, session and build evidence.
A lost link can prevent both a stop and report delivery.

## Local evidence

| Debug build | Flash used / free (B) | Linked RAM (B) | SHA-256 |
| --- | --- | --- | --- |
| Production | 337,968 / 55,248 | 102,392 | `cbfb1f8178ec182c3124a58bbefe3490c452950e6ab18af68aad6525fe841c31` |
| Pressure v5 | 358,264 / 34,952 | 104,520 | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |

Both gates passed 713 host tests. Independent ELF exports matched the
artifacts. Production differs from `e1795d24` only in the build stamp.
The Pressure stamp is `Dec 21 2026 18:37:59`. Relative to the HIL-9D
Pressure build the change costs 5,448 flash bytes and 200 RAM bytes.
All 18 static stack estimates retained positive margin. The minimum was
160 bytes, with 272 for Pressure and 768 for PReg in v5. The three
existing compiler warnings remain. The separate Developer flash overage
from HIL-9D remains outside this work.

A conservative decimal width bound includes the prefix and CRLF.
The longest added line is at most 228 bytes in the 512-byte logger.
The nine lines total at most 1,462 bytes, about 127 ms of wire time
at 115,200 baud, 8N1. This excludes scheduling and prior data. Measure
full drain against the existing one-second report budget. Check update
cost, critical sections, stack scan, sample and dispatch timing, live
stack and heap on C01 and again under load. The probe cost timer covers
record updates. It excludes argument evaluation such as the two GPIO
reads. Keep existing review thresholds.

The 1,074 focused Python tests passed, covering the new evidence,
historical formats, app plans, simulated sessions and admission failures.
The native formatter matched the nine D03 fixture lines including
counter and clock wrap. All six synthetic layouts decoded against the
actual image. The previous and current parsers produced identical
results on 15 archived v4 generations, including the C02 rejection.
See the [replay guide](../tools/qualification/hil/recordings.md#offline-pressure-v5)
and external workstation folder `LabCraft-verification/HIL-9E-20261221-182900`.
Only the Production binary is tracked. Roll back by reverting this
milestone with that binary. There was no deployment.
