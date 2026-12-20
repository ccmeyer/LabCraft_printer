# HIL-6D pressure timing investigation

> [HIL-6E](hil_6e_verification.md) pins a later build for offline bench preparation.
> The untracked HIL-6D build below remains excluded.

**The offline recorder is ready for review. The three HIL-4 peaks remain
unexplained.** The old summary cannot identify the affected pulses. The new
standard Pressure build keeps five records and three counts so Python can
associate each maximum with the readiness checks preceding it.

## What the example shows

Run the [synthetic example](../tools/qualification/hil/README.md#replay-a-delayed-pulse).
It runs the same sustained app plan against a simulated board. Its separate
logger fixture reconstructs one possible pattern from [HIL-6A](hil_6_review.md#peak-timing-and-resource-limits).
The following starts are consecutive.

| Ending pulse | Valve | Gap from previous | Gap from same valve |
| ---: | --- | ---: | ---: |
| 200 | Refuel | 26.019 ms | 51.019 ms |
| 201 | Print | 94.981 ms | 121.000 ms |
| 202 | Refuel | 30.019 ms | 125.000 ms |

The two same-valve maxima share pulse 201. Each class crosses its review
threshold once. The example inserts 60 ms of fresh-but-unready observations
before 201. Those waits and ordinals are invented. The original HIL-4
histogram had 23 gaps above 50 ms. This example has one. No estimate of
physical delivery or the actual delay follows from the reconstruction.

## What runs on the MCU

- Only `LC_PRESSURE_QUALIFICATION == 1` includes the observer. It targets
  one paired train at 20 Hz, either the 10-pair 2104 trace or a 200-pair
  queued workload. The existing app path keeps its own sensor check and
  admission rules. It never receives a diagnostic cadence row.
- [Printer](../firmware/Core/Src/Printer.cpp) observes the existing readiness
  decision, freshness rejection and final admission. TIM5 provides start
  times. Each interval between polls is charged to the previous observed
  condition. A freshness-only check cannot establish independent readiness,
  so a rejection on that path counts as mixed. The 2 ms refuel preparation
  can overlap nominal spacing. Never add the waits to 25 ms to infer a gap.
- [The recorder](../firmware/Core/Inc/PressurePeaks.h) requires alternating
  print-first starts with fresh samples aged at most 20 ms. A pulse enters
  the maxima only after the existing idle and timer rollover checks succeed.
  The first maximum wins ties. Comparisons are strict, above 75,000 µs for
  adjacent starts and above 110,000 µs per valve. Both legs of each same-valve
  interval survive. A record occupies 20 bytes. Five retained and two working
  records occupy 140 bytes before counters and bookkeeping.
- The [probe](../firmware/Core/Src/PressureProbe.cpp) measures updates under
  its existing critical-section guard. It chooses windows after timer completion,
  outside the valve-start critical section. There is no per-pulse logging,
  allocation or change to the command protocol, safety thresholds, status
  policy or SAFE inventory. Flag 32 invalidates incomplete or inconsistent
  peak evidence, including overflow and multiple trains. Existing clock,
  interruption and counter flags still invalidate a summary.

## Shutdown log and Python checks

After BYE_DONE the numbered USART1 log starts with `begin v=2`. Every
session includes `peaks pairs=... done=... over=...` between `updates` and
`end`. Counts are adjacent, print and refuel in that order. A valid train
adds slots 0 through 4. Slot 0 is the ending pulse of the largest adjacent
gap. Slots 1 and 2 end the two print legs. Slots 3 and 4 end the refuel legs.
Each line carries run, generation, one-based ordinal, start and gap in µs,
four wait totals in ms, start sample age in ms and observed reason bits.

| Logged wait order | Meaning | Mask bit value |
| --- | --- | ---: |
| `reg_ms` | Fresh but not ready | 2 |
| `stale_ms` | Freshness missing while independently ready | 4 |
| `mixed_ms` | Unready or unknown with no fresh sample | 8 |
| `other_ms` | Ready at preceding observation, including other delay | 1 |

[The log reader](../tools/pressure_performance_log.py) defaults to version 1
for all previously admitted images. Version 2 requires explicit selection
for the complete capture. It rejects errors, missing or reordered lines,
wrong identities, bad timer totals, inconsistent intervals and conflicting
copies of shared pulses. The [offline analyzer](../tools/qualification/hil/peaks.py)
also compares the five records, counts and summary statistics with a supplied
full series. Synthetic replay checks the digests of both files. A bounded
record alone cannot prove the accuracy of every individual observation.

For a two-digit line number, the six extra lines take at most 763 bytes
at the field widths above, including CRLF. The longest line is 142 bytes.
Each waits separately for the 512-byte logger ring to drain. At 115,200
baud 8N1, 763 bytes need about 66.2 ms of wire time. Pacing and contention
also consume the unchanged one-second deadline. A partial export fails.

## Offline validation on HIL base 108d0c7c

| Debug build | Flash used | Free flash | Linked RAM with reservations | Modeled PRNT margin |
| --- | ---: | ---: | ---: | ---: |
| Production | 330,352 | 62,864 | 101,320 | 400 |
| Pressure before | 340,704 | 52,512 | 102,856 | 384 |
| Pressure with peaks | 342,888 | 50,328 | 103,024 | 416 |

All sizes are bytes. Pressure adds 2,184 flash and 168 linked RAM bytes
over its own baseline. The offline model reserves 208 bytes for context.
All modeled margins are positive. Orchestrator has 13,704 bytes and the
smallest margin is 160 bytes on MotorInit. Static modeling cannot establish
actual stack or heap headroom.

- Both gates passed 613 host tests with zero ignored. Existing compiler
  warnings concern two C++17 extensions and an unused watchdog crash test.
  [Host tests](../firmware/tests_host/tests/test_pressure_peaks.cpp) cover
  timer and tick wrap, ties, exact limits, stale data, bad order, missing
  completions, mixed trains and overflow.
- A local host comparison compiled the recorder header and the shutdown
  format block with a console sink. Its numbered output agreed with Python
  on 257 synthetic trains, 54,160 pulses, including both train lengths.
  The three-peak fixture matched byte for byte after newline normalization.
  The six added lines used 551 bytes with CRLF in that fixture.
- All 410 focused Python checks across 11 suites passed. The
  [Python tests](../tests/test_hil_peak_log.py) compare the short diagnostic
  with the existing reader and exercise adverse log edits, cost thresholds,
  replay and trace binding. The synthetic 400-pulse example and replay
  produced identical reports with exit 2 for three timing flags.
- Production SHA-256 `ef80e3f3f117893d1e76bfa817dfc6206f2048a266038a22dd938a6a48a2cc37`.
  Only build time digits at offsets 325819, 325820, 325822 and 325823 changed,
  from 19:20:57 to 19:47:48 on Dec 19 2026. The offline Pressure image
  SHA-256 is `05e05e1274b15b6f65be6f860170f1ec60f90d9aedf4b71a78754501695b7d91`.
  This untracked image is excluded from live admission.

## Before a bench decision

1. Integrate the pending reliability fixes and repeat the two builds and
   [recovery checks](hil_6c1_verification.md#reproduction) on the exact candidate.
   Review the image and capture contract separately before considering admission.
2. Under separate attended authority, compare the short trace with all
   20 existing 2104 pulse results. That diagnostic pauses normal status.
   It cannot substitute for a sustained run with ordinary status active.
3. For the sustained case, compare against an independent capture of both
   valve start signals under matched traffic. Check all 400 starts, order,
   spacing, timer completion and threshold crossings. Align clocks explicitly.
   Electrical observations alone cannot establish dispensed volume.
4. Preserve the [M4.5D review limits](tmc2208_production_reliability_plan.md#L550).
   Check measured free stack of at least 25% on each exercised task, heap,
   update maximum 5 µs, critical body 25 µs, shutdown scan 5 ms, sensor
   continuity, export completeness and change in spacing versus baseline.
   The existing cost counters exclude some probe and scheduler overhead.

No hardware was accessed. Roll back this local milestone by reverting it
with its matching Production binary. Earlier logger captures remain valid
for their original checks. No printer-side recovery is needed for this work.
