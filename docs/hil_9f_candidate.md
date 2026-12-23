# HIL-9F | One Pressure v5 candidate for six offline workloads

**Ready for review of the inhibited C01 workflow.** All hardware
admissions remain closed. The independent review found four problems
with evidence interpretation. The host fixes below preserve the exact
[HIL-9E image](hil_9e_exit_evidence.md#local-evidence) and the controller's
existing limits. No Pi contact or printer operation occurred.

## What changed

Use the [v5 preview and replay commands](../tools/qualification/hil/recordings.md#pressure-v5-qualification-replay)
to check one candidate against [the batch order](hil_9e_exit_evidence.md#proposed-order).
The [Windows and Pi contract](../tools/hil_pilot_contract.py) reserves
SHA-256 `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a`.
The source is `3b7358cb12d4db85c6889f532e533aa055850aa9`.
The CLI checks source ancestry, application and firmware files, image
bytes and stamp. A normal Production timestamp rebuild is excluded
from the source comparison. The generic pilot also rejects the v5
recorder marker. Existing v4 pins, receipts and historical dispositions
stay separate. No former decision qualifies this image.

The [case reader](../tools/qualification/hil/candidate.py) requires the
released baseline, the initial SAFE report, the independent CP2102
recording and the workload evidence. It reconstructs the HELLO IDs,
MCU boot and app regulator session from the other streams. A different
boot, conflicting evidence, incomplete drain or truncated recording
fails replay. On success the outer result always remains **review**.

| Workload | Evidence applied beyond the v5 byte decoder |
| --- | --- |
| C01 | Four service cases, ambient checks, closing SAFE, six unique HELLOs, no regulator arm decisions or dispensing, live resource and timing screens. |
| C02 | Separate 2149 SAFE and FULL, current build and boot witnesses, probe-to-train binding, home and complete 20-timer trace, five matched peaks and cadence. Only the matched full trace can classify a shutdown rebound. Preserve the original rejection. |
| C03 | Existing 15-command startup, ambient before EXIT, monitored reset, observed endpoint before retirement, return to 2,075 and closing SAFE. |
| C04 | Existing ten-command sustained case, 200 pairs, status progress, 400 completions, pulse spacing, workload rate, shutdown and closing SAFE. |
| D01+D02 | Existing single 28-command monitor, home and rehome, resets, both pressure channels, pause/resume, holds and closing SAFE. |
| D03 | Direct Restore/Close, settled 60 s dwell, saved width, width retirement before EXIT, observed reset and restoration. A proposed diagnostic sequence is checked offline. The actual adapter, fixture and independent measurements are still pending. |

## Independent findings and regression coverage

1. **Passive activity and missing counts.** A regulator arm observation
   means the firmware reached a start decision, even if the driver never
   started. Reject any such decision in passive generations. Require
   coverage for an EXIT that claims travel. Check status durations against
   sends and update totals against all critical calls, sensor observations
   and paired status calls. Retain arm decisions and updates in the cost
   report. The original v5 parser fixtures had inconsistent counts and
   were replaced with internally consistent test data.
2. **Impossible travel.** From opening to terminal observation, allow
   one immediate transition and 2 ms of coarse timing uncertainty.
   TIM14 at 90 MHz with prescaler zero permits one transition per 2,250
   ticks at 40,000 units/s. A claimed 19,500 transitions in 1 ms fails.
   Keep the existing strict upper deadline measured from driver admission.
3. **Overlapping clocks.** Compare the last EXIT conversion with both
   retained R visits before the shutdown vent opens, using the measured
   minimum sensor gap, raw values and 2 ms tolerance. The application
   handshake bounds the MCU clock origin. The request cannot predate TX
   or publish after observed retirement. Check the working status halves,
   position, return to 500, peer regulation and shutdown order. Use the
   existing 85 ms status observation budget around phase changes. A
   1,561 ms return paired with a trace showing a 3,560 ms return fails
   even when the two streams separately decode.
4. **Same-tick false rejection.** A board conversion starting and
   finishing within the request millisecond is valid only when the
   serial is exactly one beyond the start fence. The following conversion
   still needs a distinct completion tick. Synthetic ACK-clock rules
   remain separate.

A failure's stage denotes the last recorded hook. Cleanup can advance
it even after cancellation. Flags, stop bits, reset outcome and retirement
remain essential. Keep the original failure log. No inferred motion or
successful stop can be recovered from silence.

## Verification and remaining work

The native reviewer records for both 0→0 and 0→1 ms conversions decoded
in synthetic envelopes with historical sampling rates. The passive
inventory accepted the archived C01 counts and rejected each mutation.
All 15 original v4 generations produced identical parser results,
including the C02 rejection. All six synthetic case files replayed
against the exact local v5 image. These exercises supply no physical
qualification or restoration receipt.

All 712 focused analysis and rehearsal tests and 397 workflow and
admission tests passed. The CLI test uses a private Git fixture so a
concurrent build cannot change its source checks. The six command-line
replays also ran against the actual local checkout and archived build.

The required Debug gate passed 713 firmware tests. Production occupies
337,968 flash bytes and 102,392 linked RAM bytes. Its independent ELF
export matched the tracked binary. Only five stamp digits changed from
HIL-9E. The pre-existing three compiler warnings and separate Developer
flash overage remain. Pressure v5 was reused without rebuilding.

Workstation evidence is in `LabCraft-verification/HIL-9F-20261221-190215`.
See the independent review in `Review-9E-3b7358cb-2cc29bbc/review.md`
under the same verification root. Revert this commit with its Production
binary to roll back locally. Keep v5 off all bench branches after a
rollback because the earlier contract lacks its digest reservation.

**Next** connect only the inhibited C01 supervisor and independent
postflight to this build. Check both hosts with simulated success,
refusal and recovery before a separately reviewed image-only stage.
Measure real observer drain, stack margins and timing before powered
work. C01 exercises only the empty EXIT row. Recheck the full nine rows
under load. The same binary can be reused across cases. Sharing a
powered installation or resetting between cases remains unqualified.
