# M9C.6 · Independent watchdog startup

**Production defect corrected offline. Physical acceptance remains open.**
The first HIL-8D.2 pair still failed its reset check. The second suite
never ran. Keep the requirement for one pin reset, one boot increment and
no recovery boot. The GPIO cleanup investigation is separate.

## What the operator could see

The old firmware could restart itself during a perfectly ordinary startup.
It could take longer to connect and tell the app that software had reset
the controller, obscuring the original cause. A customer could encounter
this after an update, a physical reset or an app operation that resets the
board. A HELLO on an already armed board does not repeat initialization.
This path runs before normal dispensing begins. It does not establish
that a watchdog timeout, syringe problem or mid-print reset happened.

The most serious defect was claiming that protection was ready before
verifying the settings. The reports cannot establish the actual timeout
on the old images. They also cannot establish that the watchdog was off.

## Evidence and limits

The external evidence set is `HIL-8D2a-01f54229`, session
`2ab4799d-9094-4016-9337-6900005361ed`. All 26 manifest entries verified.
The candidate and release hashes in the roundtrip agree with the tracked
binaries at `01f54229` and `v1.3.1`. Each report below passed 30/30 SAFE.

| Archived report under review/ | Boot | Cause / recovery | Sticky total / this boot | 1042 raw SR |
| --- | ---: | --- | ---: | ---: |
| candidate-1/safe-report.json | 168 | software / 1 | 168 / 1 | 3 |
| item-1/witness.json | 168 | software / 1 | 168 / 1 | 3 |
| item-2/startup.json | 170 | software / 1 | 170 / 1 | 3 |
| released-restore/safe-report.json | 172 | software / 1 | 172 / 1 | 3 |

Both watchdog-reset and fault counts stayed zero. Four of four participants
were live. The first performance log has six completed v3 records, including
the closing witness. The second contains only the generation-one restart
SAFE record. Neither recorder saw boot 169. The transfer back to v1.3.1
provides an additional example on released firmware. Restoration and host
recovery do not change the failed verdict.

The reset request was spent once. The bench code at `01f54229` disables
BOOT and calls the 200 ms pulse once. The plan's `boot_high` describes
polarity. No electrical measurement of NRST or independent record of
boot 169 exists. The reported `reset_flags=5` denotes retained valid
and sticky flags. The RCC reset register is a separate value.

### Most likely sequence in the old build

1. [Early boot](../firmware/Core/Src/CrashLog.c) increments the retained
   boot count, stores the latest reset flags and classification, then clears
   RCC flags. The counter rose twice. Assuming intact exclusive storage,
   two sticky events occurred and only one belongs to the final boot.
2. On a non-recovery boot, `Watchdog_ShouldRunRecoveryReset` called
   `Watchdog_ConfigureIwdg` before logger, communications or scheduler startup.
   It enabled LSI, unlocked and wrote PR and RLR, then waited up to 20 ms
   for both update bits **without starting the watchdog**. A timeout recorded
   a sticky event, set the recovery request and caused `main` to call
   `NVIC_SystemReset`. This explains why the intermediate boot was silent.
3. On the next software boot, the retained request suppressed the probe.
   The first accepted HELLO repeated the same write and wait. On another
   timeout, the recovery branch started and immediately refreshed the
   watchdog, sampled SR and declared it armed without waiting for transfer
   completion or checking either register. `raw_sr=3` is that saved sample.
   It does not mean both bits remained high throughout the suite.
4. A successful normal reset sequence should need no extra software reset.
   The simulated pre-fix path reproduced 168 → 169 → 170, two sticky
   increments, one software reset and an armed result with SR 3 and zero
   readbacks. The model assumes transfers cannot finish until start.
   The firmware ordering and false assurance are demonstrated. The pin cause
   of boot 169 and exact silicon timing remain inferred.

The guard normally limited the extra reset to one by recognizing the
retained request on software reset. Lost backup data or another intervening
reset could defeat that guard. A marker left before HELLO could also
mislabel a later software reset. Only the latest reset cause is retained.
An earlier watchdog count can survive while the latest cause becomes
software. A changed cause can affect inclusion of regulator evidence in
[reset reports](../firmware/Core/Src/ResetReportPolicy.cpp) and the existing
sticky-history exception in [1041](../firmware/Core/Src/CrashWatchdogSelfTestPolicy.cpp).
Row 1042 historically accepted armed/live with SR 3 and a specific
unarmed sticky skip. A passing old SAFE report alone cannot verify IWDG.

### Applicability and manufacturer guidance

`main.c`, `WatchdogSupervisor.c`, `CrashLog.c`, `CrashLogCodec.c` and
`CrashWatchdogSelfTestPolicy.cpp` were byte-identical at `v1.3.1`,
`v1.3.4`, `86abb93f`, `d2f8adf9` and `01f54229`. Production and
Pressure use the same delayed arm. The v1.3.1 and v1.3.4 tags contain the
same firmware binary. The following assessment assumes software-start
option bytes, which were not read in this review.

| Entry | Exposure and evidence |
| --- | --- |
| Power-on | Same old pre-start probe when the application enters main. No isolated physical cold start here. A fresh backup domain can restart counts. The existing classifier prioritizes pin over power if both bits are set. |
| Hardware reset | Strong evidence for an extra software boot in the inhibited pair. The first classified cause remains unknown. |
| Software reset | Same old probe unless a recovery marker was recognized. Software recovery was observed. A standalone clean software reset was modeled only. |
| After DFU | Same probe on entry to the application. Both the candidate and released installation reported software recovery. ROM entry and GPIO transitions were not independently measured. |
| Watchdog reset | The first application entry increments the watchdog count. The old probe could replace the latest cause with software before the host connected. Verify the original cause on a controlled future expiry. |

[ST RM0390 Rev 9 §§6.2.9 and 20.3–20.4](https://www.st.com/resource/en/reference_manual/dm00135183.pdf#page=630)
distinguishes oscillator readiness from starting IWDG. SR bit 0 (PVU)
and bit 1 (RVU) indicate transfers into the watchdog clock domain.
PR and RLR readback is valid when the corresponding flags are clear.
[ST's F4 HAL initialization](https://github.com/STMicroelectronics/stm32f4xx-hal-driver/blob/master/Src/stm32f4xx_hal_iwdg.c)
starts IWDG before unlocking, programming, waiting and reloading. Neither
source requires a sacrificial software reset. The manual does not establish
that every pre-start write must stall on every device.

[ES0298 Rev 8 §§2.2.6 and 2.9.1–4](https://www.st.com/resource/en/errata_sheet/es0298-stm32f446xcxe-device-errata-stmicroelectronics.pdf)
covers Stop during an update, an APB clock below twice the watchdog clock,
and an MPU access issue at unity bus division. No Stop transition occurs
here. [SystemClock_Config](../firmware/Core/Src/main.c) selects 180 MHz
with APB1 divided by four. The configured 45 MHz is well above twice even
47 kHz. These conditions do not explain this incident. Actual option bytes,
silicon revision and clock rates were not measured.

## Correction and failure behavior

- [Startup](../firmware/Core/Src/main.c) initializes supervisor state only.
  [The HELLO handler](../firmware/Core/Src/Orchestrator.cpp) still arms
  immediately before sending the first accepted HELLO ACK. The optional
  immediate build mode uses the same arming function.
- [The supervisor](../firmware/Core/Src/WatchdogSupervisor.c) checks LSI,
  starts IWDG with `0xCCCC`, checks for prior writes, unlocks with `0x5555`,
  writes PR 4 (divide by 64) and RLR 1999, waits for both flags to clear,
  verifies both fields and rechecks SR. Only then does it refresh with
  `0xAAAA` and publish armed. Duplicate HELLO does not restart or feed it.
- Earlier and later transfer waits share a 20 ms tick budget. LSI keeps its
  own 20 ms budget. Unsigned subtraction handles wrap and a finite poll
  count bounds a stalled tick. That backstop is not a wall-clock guarantee
  if the timebase fails. The 100 ms service cadence, task deadlines,
  healthy grace period and nominal timeout are unchanged.
- The old one-shot marker is recognized and consumed on early boot even
  without HELLO. It never permits a bypass. No new recovery request is
  written. Historical sticky counts, raw samples and pending faults are
  retained. Historical 1041 SR 3 can coexist with healthy current 1042 SR 0.
- An actual arm failure blocks acknowledgment, never feeds the counter
  and requests a system reset. This is an intentional fail-closed change.
  When backup storage is accessible, a real busy flag adds a sticky event.
  With no pending fault, the failure records `error` on `wdog`. An existing
  pending crash takes precedence. No new format was introduced to separate
  LSI failure from readback mismatch or preserve two full fault records.
  A missing backup domain cannot retain a new record.
- In the default mode a persistent failure can recur on another HELLO.
  The [app](../FreeRTOS-interface/Machine_FreeRTOS.py) has bounded handshake
  retries including board resets. Stop on an unexpected reset during
  qualification. The immediate-mode override could retry on each boot.
  The existing earlier backup-domain helper waits for DBP and LSI before
  the supervisor runs. Complete failure there could still stall cold boot.
  It was not observed and changing global backup-domain failure policy
  is outside this correction.

### Timing and protection

The old inferred path incurred two roughly 20 ms status waits and a
second board initialization. The new path removes the preflight wait
and redundant reboot. The old 20 ms limit was already generous compared
with an update of up to five oscillator cycles, about 0.29 ms at 17 kHz.
This estimates transfer time only. No wall-clock improvement was measured.

[STM32F446xC/E datasheet Table 42](https://www.st.com/resource/en/datasheet/stm32f446ze.pdf#page=106)
specifies LSI at 17–47 kHz, nominally 32 kHz. The programmed interval is
`(1999 + 1) × 64 / fLSI`, nominally 4.0 s, approximately 2.72–7.53 s over
that range. Before reload, the default 4096 counts at divide-by-four give
about 349 ms even at 47 kHz. The firmware can verify the configuration.
Oscillator rate and expiry need independent measurement. The old reports prove neither.

## Follow-up to 1de606c7 · Readiness and health sampling

The independent review on `622243d8` identified two additional defects.
Both reproduced on reliability `1de606c7`. Neither establishes what
happened on unobserved boot 169. The original pair remains failed.

* An accepted HELLO could start the counter and report 4/4 with nobody
  to refresh it. Startup now allocates the TX mutex, status task and
  watchdog task in the existing order before publishing communications
  or enabling RX. Watchdog readiness requires both successful creation
  and a non-null handle. An early arm attempt does nothing. The first
  accepted HELLO still verifies and arms before ACK, duplicates do not
  rearm, and immediate mode arms only after creation succeeds. A host
  sending before RX opens may need to retry. If creation fails, there is
  no usable session, no healthy 1042, no startup feed and no intentional
  reset. Existing initialization fault recording preserves pending
  evidence where backup storage is available. This failure leaves the
  controller unavailable until a successful startup.
* The service could subtract a newer check-in from an older clock sample,
  permanently stopping refresh. Readers now compare the selected
  timestamps across a reference tick and verify an unchanged even
  enrollment generation. If either changed, the reader samples again.
  The enabled bit validates the seeded timestamp. Zero is valid after
  wrap and the healthy-boot grace period has explicit state. Check-ins
  still perform one aligned store. No new interrupt masking, timeout
  extension, age clamp, protocol change or compensating refresh is used.
  Use these reads from task context only.

1042 reads required, live and late together. A latched starvation keeps
its late identity even if current counts recover. The fault's regulator
and pressure watchdog ages come from the failing evaluation. Other
telemetry still describes its own capture time. The only regulator edit
obtains participation and age in the same telemetry read.

### Offline results on the reliability branch

The original independent probe produced byte-identical source and output
on the baseline. The follow-up replay uses the same cases with the new
host seams. The [permanent tests](../firmware/tests_host/tests/test_watchdog_startup.cpp.in)
exercise the production service loop, with simulated task scheduling,
registers and retained evidence sinks.

| Scenario | Before | After |
| --- | --- | --- |
| Failed or absent supervisor | 1 feed, 1042 passes 4/4 | 0 feeds, 1042 fails |
| Normal creation | 1 initial feed, 4/4 | Same |
| Check-in at 101 during service at 100 | Age 4,294,967,295 ms, latched | Age 0 ms, both passes feed |
| Tick zero read at 1 | Latched | Age 1 ms, both passes feed |
| Regulator age 1,000 / 1,001 ms | Live / latched | Same, late identity survives disable |
| Sensor age 501 ms with concurrent regulator check-in | Additional control | Sensor latched, regulator age 0 |

Four new readiness cases failed before the first fix. An intermediate
allocation-order check also failed. The corrected Debug gate passed
621/621. Seven new timing cases failed on that revision. The final
Debug gate passed 631/631 including an additional sensor deadline case,
with zero ignored. Ten Python suites passed 131/131 with `--runxfail`.
Both builds had the same three existing compiler warnings.

| Reliability Debug Production | Flash bytes | Linked RAM bytes | Estimated Wdog margin after context |
| --- | ---: | ---: | ---: |
| Readiness only, 8081e065 | 330,400 | 101,320 | 840 B |
| Readiness and sampling | 330,240 | 101,320 | 832 B |

Final SHA-256 is `621049afbe924771367503c424bc6d11c3e975854b3981ed908cec8a840ab408`.
The watchdog task still has 1,536 bytes, with 496 estimated call bytes
and a 208-byte context allowance. These are static estimates. Sampling
does a second read pass and can retry under preemption. Runtime cost,
stack high-water marks and scheduling remain unmeasured. Sustained
inability to finish a sample cannot force a refresh.

### HIL integration

[HIL-8D.2d](hil_8d1_inhibited_pair.md#hil-8d2d-firmware-integration)
integrated the source and tests from all three changes and rebuilt the
four Debug profiles on HIL. Use that record for the receiving images
and rollback. The reliability builds and earlier smoke tests below
document development history only.

### Original source-only handoff

Use the combined `86abb93f` to follow-up diff under `firmware/Core` and
`firmware/tests_host` for a receiver without the original startup fix.
Use only the incremental diff from `1de606c7` if that fix is present.
The combined patch passed an offline applicability check against files
exported from `622243d8`. The reliability task left the integrated
build to HIL. Preserve HIL tests, instrumentation and M9C.5's 2,048-byte
main stack. **Do not use the reliability binary on hardware.**
Rebuild on the receiver and independently repeat the host and resource
checks before considering the existing physical evidence requirements
below. Paired-session validation and artifact admission remain with HIL.
For local rollback revert sampling first, then readiness, each with its
own tracked binary. No device restoration is required.

## Original 1de606c7 offline verification and integration handoff

Development remained on `codex/tmc2208-production-reliability` at parent
`86abb93f`. Its required Debug gate passed 614/614 host tests. Its tracked
same-build binary is 330,240 bytes, SHA-256
`00e1cd684f7c9f5bab35c55fbe673ea32d0285a1fee63b9a9f5cd14a76e1be7e`.
**Do not stage this branch binary.** The older branch still reserves only
1,024 bytes for MSP and lacks the integrated Pressure v3 instrumentation.

For integration transfer only the changes under `firmware/Core` and
`firmware/tests_host` plus these docs. Keep M9C.5 and the HIL recorder.
Rebuild and bind the exact images on the receiving branch. The smoke
comparison used a detached local copy of `d2f8adf9` plus exactly the seven
changed source and test files. No HIL branch or admission pin was changed.

| Integrated Debug build | Flash before → after | RAM including reservations | Flash / RAM free |
| --- | ---: | ---: | ---: |
| Production | 330,352 → 330,240 | 102,344 | 62,976 / 28,728 |
| Pressure v3 | 343,616 → 343,504 | 104,080 | 49,712 / 26,992 |
| PressureLimitRefuel | 340,664 → 340,552 | 102,792 | 52,664 / 28,280 |
| PressureLimitPrint | 340,648 → 340,536 | 102,792 | 52,680 / 28,280 |

All four integrated Debug gates passed 626/626 host tests each, zero
ignored, with the same three compiler warnings. The focused Python suites
passed 131/131 on reliability and 140/140 on the integrated snapshot with
`--runxfail`. Two new assertions failed on the old implementation before
the fix. The [11 new host cases](../firmware/tests_host/tests/test_watchdog_startup.cpp.in)
compile the production startup decisions with simulated register timing,
clock and backup storage. They exercise both transfer flags, readback
mismatch, frozen tick, wraparound, legacy markers, prior faults, unavailable
storage, duplicate arm and subsequent recovery. They do not model the
physical reset pulse, RTC electronics or scheduler timing.

The four integrated binaries matched their ELFs. The 2,048-byte stack
check passed. The previous calculated boot maximum (1,136 bytes), ordinary
interrupt estimates (1,224 / 1,184), conservative fault allowances
(1,856 / 1,816), 18 task budgets, 54,272-byte RTOS heap and RAM totals all
matched M9C.5. The indirect calls relocated with the code and matched by
offset within each function. Runtime headroom was not measured.

The external archive `LAB-113-M9C6-86abb93f` includes the pre-fix model,
logs, exact per-profile hashes in `builds.json`, linked startup disassembly,
stack comparisons in `msp.json`, and a source-only patch. Roll back the
local change as a unit with its matching binary. No device rollback is needed.

## Minimum subsequent physical evidence

1. Independently review and rebuild, confirm the board's software-start
   watchdog option and retain the approved M9C.5 stack. With separate
   authorization, repeat the inhibited HIL-8D.2 pair. Require both suites,
   one pin increment without recovery, 1042 armed, current SR 0, no new
   sticky events, four live participants, clean timing and verified release
   restoration. Preserve old sticky history. Stop on any unexpected boot.
2. On the intended Production build check post-DFU, cold power-on and
   controlled software reset separately. Capture the first boot, flags and
   time to HELLO, distinguishing loss of backup power and combined reset
   flags. If an extra boot recurs, obtain independent NRST and early reset
   evidence before another attempt.
3. For a real timing claim use a separately approved, inhibited expiry test
   with independent timing from the last refresh and a known LSI rate, or
   direct readback after synchronization plus a separate functional expiry
   check. Require a single IWDG increment, preserved cause and fault evidence
   on reconnection. Do not infer exact seconds from the nominal metric.

No physical test, GPIO change, admission, merge, push or M9D acceptance
is part of this review.
