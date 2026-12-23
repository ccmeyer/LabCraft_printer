# HIL-5C | What can move to Python?

**Keep all firmware tests for now.** Python can already check several results.
No case has enough independent hardware evidence to remove its existing route.
The most useful next measurement is the wait immediately before a long valve
interval. The current recorder loses that association when it adds up waits.

This assessment uses the HIL-5B checkout at `1647ddcd`, with application code
through M7A. It includes archived hardware data and synthetic tests. No new
hardware run, firmware probe, protocol change or release approval is involved.

## Coverage

The [audit command](../tools/qualification/hil/coverage.md#diagnostic-coverage)
checks the [100-row inventory](hil_1_inventory.csv) against the compiled-profile
guards in the source registry, current SAFE sets and active manifest consumers.
It found 61 shared and 39 Developer-only descriptors. The 25 active manifests
reference 91 distinct IDs. Another 29 manifests are archived. The other nine
IDs have separate calibration or sweep consumers. No unreferenced row is
automatically disposable.

| HIL-1 disposition | Count | What remains on the controller |
| --- | ---: | --- |
| Check in Python first | 2 | Measurements, gates and the original verdict until equivalent coverage is demonstrated |
| Split | 56 | Local acquisition, timing, fault handling, abort and teardown. Python can select cases or evaluate results. |
| Reuse | 5 | Existing pressure trace capture and calibration selectors |
| Keep | 37 | Local checks, safety, fault injection, service or timing evidence |

SAFE requires 19 executed checks and 11 explicit non-actuation results. Its
inventory overlaps the categories above. Preserve all 30 even if a FULL case
later moves. The [recovery conflict](hil_5_recovery.md) is a separate open
application issue. No recovery behavior changed here.

## Representative comparisons

| Case | Evidence replayed | What still prevents retirement |
| --- | --- | --- |
| Ordinary XY bounds, 2002 | Ten distinct historical FULL reports. Each reported zero maximum error and no bound violation. One whole run failed at 2003. Its failure is retained. | Collect the actual reference, both retired endpoints and both successful move outcomes on the coordinated 4,000 Hz path. Retain home, SAFE and Developer rejection checks. |
| Print and refuel cycles, 2214 and 2215 | One complete 2299 pressure suite. The aborted attempt is ineligible. Both summaries agree with the current candidate limits. | Capture the fresh-home result, original target, each accepted transition and six endpoint samples per channel. Retain the local slew, pressure, travel and stop protections. |
| Valve balance, 2475 | Synthetic success, failed aggregate and rejected prerequisite cases. No matching hardware 2499 set was found in the available local reports. | Bind 2473, 2474 and 2475 to the same build and run. Retain failed-home handling and independent physical trace analysis. Check the manifest and report consumers before changing an emitted row. |

Raw FULL files alone lack a verified build identity and an independent trace.
The historical check compares the reported fields and preserves original
failures. The [detailed comparisons](../tools/qualification/hil/factory.py)
use synthetic observations to prove the calculation separately. Pairing a
future trace with a report requires matching device, image, session, selector,
run and channel. This tool does not make that pairing from a filename.

**Motion.** Check outbound X and Y against 400 steps and both return axes
against their measured reference. Both positions must lie in 0–450, inclusive.
The maximum of the four absolute errors must be at most four steps. Require
three consecutive retired positions on one reader generation. A successful
summary alone cannot reproduce those four errors. The Developer head-free
legs and a 30,000 Hz app move are different workloads.

**Pressure.** After a successful home, the firmware approaches 2 psi in
steps no larger than 874 raw counts. It cycles 1, 2, 3, 2 psi three times,
then restores the original target. From ambient this gives 16 waits. The
Python comparison computes the range of the three downward low positions and
three upward high positions, settling and error maxima, excursion, travel
and largest jump. Restore contributes to settling, error and travel, but
the firmware excludes it from excursion. Aborted or guarded steps cannot
supply a complete comparison.

| Historical run 4089725473 | Maximum settle | Maximum error | Low span | High span | Peak absolute / transition travel |
| --- | ---: | ---: | ---: | ---: | ---: |
| Print | 2,380 ms | 4 counts | 747 steps | 69 steps | 32,040 / 13,088 steps |
| Refuel | 2,579 ms | 8 counts | 793 steps | 199 steps | 30,645 / 20,484 steps |

Use the [manifest](../tools/qualification/manifests/pressure_regulator_v1.json)
for candidate warnings. Print and refuel have different error limits. The
firmware travel guard trips **at** 80,000 absolute or 50,000 transition steps.
A candidate maximum alone cannot establish that travel was permitted. The
simulation-only print cycle between 0.75 and 1 psi exercises a different recipe.

## What delayed the 200-pair train?

The following captures used the same application plan and Pressure image
`e54b6045…`. Each contains 200 starts per valve, 399 alternating intervals
and 199 intervals per valve. Timing is measured at the MCU. No liquid
delivery is inferred.

| Measurement | Earlier 200 pairs | HIL-4 | Review above |
| --- | ---: | ---: | ---: |
| Mean adjacent interval | 30.852 ms | 30.216 ms | 30.852 ms / 0.95 |
| Maximum adjacent interval | 65.015 ms | **94.981 ms** | 75 ms |
| Maximum print interval | 99.040 ms | **121.000 ms** | 110 ms |
| Maximum refuel interval | 99.991 ms | **125.000 ms** | 110 ms |
| Adjacent gaps over 50 ms | 18 | 23 | Histogram bin only |
| Print / refuel pressure readiness polls | 385 / 583 | 255 / 609 | Counts only |

The rate calculated from the mean rose from 16.21 to 16.55 pairs/s
(+2.10%). **All three peak flags remain open.** They could overlap. The
recorder cannot count intervals over 75 ms, identify the delayed valve or
correlate the peak with a particular poll. The maximum accepted sensor
interval was 12.030 ms and the maximum regulation interval was 5.015 ms in
HIL-4. Neither exceeded its screening budget. No stale or invalid holds
were recorded. Totals cannot rule out an individual scheduling delay.

A separate 10-pair 2104 diagnostic on the same Pressure image retained the
individual starts. Its last refuel pulse followed a **63.246 ms** gap.
The record shows 38 ms waiting for readiness with fresh data, 2 ms in
the other category and a 3 ms sample age at start. Refuel preparation can
start 2 ms early. Do not add all wait categories to the 25 ms spacing.
The [existing verifier](../tools/pressure_cadence_report.py) and trace decoder
agreed with the archived short run. Its status traffic was paused, so this
observation cannot explain the longer app run.

## Smallest useful instrumentation experiment

> [HIL-6D](hil_6d_timing.md) implements this proposal in a local Pressure
> build and compares it offline with full synthetic traces. The hardware
> experiment and the original timing review remain open.

Use the [offline prototype](../tools/qualification/hil/peaks.py) as a design
test. It reproduced the short-run adjacent, print and refuel maxima of
63.246, 74.725 and 91.981 ms. A synthetic 400-start test compares all three
maxima and threshold counts with a full series, including clock rollover.
The production application and MCU do not emit this proposed record.

1. In a future standard Pressure build, maintain counts above the three
   existing review limits. Retain the earliest maximum in each class.
   One ending pulse describes the longest adjacent gap. Two consecutive
   ending pulses describe each same-valve gap, so both contributing waits
   remain visible. Keep normal status and existing real-time checks active.
2. A proposed 20-byte record holds the start and gap in microseconds, pulse
   ordinal, four wait totals in milliseconds, start sample age and reason
   mask. Check print-first alternation and timer completion independently.
   Reject incomplete data, overflow and mismatched identities. A lack of
   observed waits still leaves scheduling or other causes unresolved.
3. Five retained records take 100 bytes. Two working records and three
   32-bit threshold counters bring the estimate to **152 bytes**, excluding
   bookkeeping, alignment and export buffers. Storing all 400 would take
   8,000 bytes. The current cadence buffer holds 20 pulses and the single-
   channel trace holds 192 events. Neither can capture 400 starts in place.
4. Export only after shutdown through the numbered logger with explicit
   version and completeness checks. At 115,200 baud with 8N1, 100 raw
   bytes need at least 8.7 ms. The existing HIL-4 workload summary took
   1,994 logged bytes (about 173 ms of wire time). Text encoding, framing
   and pacing add cost. Respect the 512-byte logger ring and the 1 s
   export deadline. Never print per pulse from the timing path.
5. Before admitting a new image, measure linked flash, static RAM, stack,
   heap, update time, critical-section time, export loss and impact on
   pulse spacing. Preserve the [M4.5D limits](tmc2208_production_reliability_plan.md#L550),
   including 5 µs per update and 25 µs per critical-section body. The HIL-4
   maximum update was already 4 µs. A fixed record count bounds storage. Execution time still needs measurement. Any physical comparison needs separate authorization.

## Flash decision

The rebuilt Production image uses **329,456 of 393,216 bytes**. Free flash
is 63,760 bytes. Five embedded time digits changed. No code was retired and
no additional flash was used. The linked symbol measurements below come from
`arm-none-eabi-nm -S --size-sort -l -C` on the matching Debug Production ELF.

| Pressure helper | Source line in Diagnostics.cpp | Function bytes |
| --- | ---: | ---: |
| Hold | 8289 | 520 |
| Cycle | 8370 | 858 |
| Hysteresis | 8488 | 760 |
| Ladder | 8600 | 488 |
| **Combined** | | **2,626** |

These are linked function sizes. Net savings remain unknown because acquisition,
guards and new evidence still cost space. The effect of removing one helper
also depends on inlining, strings and remaining callers. Compare equivalent
builds with and without one migrated family after hardware parity is proven.
The first proposed family is the paired 2214/2215 cycle comparison. The 858
bytes are shared across the two channels.

## Evidence keys

- Earlier sustained run `bbdf5323-a213-4a9a-bb67-3217d7b55e8b`
- HIL-4 sustained run `c26ccc7b-79fe-46f2-af64-7d30a0c4892c`
- Short reference `b949d946-f6f0-498d-b479-70d4a7b50736`
- Historical FULL motion run with a separate failed 2003 result `219154467`
- Incomplete pressure suite excluded from analysis `4089601381`

Reports and raw inputs stay outside Git. Revert the HIL-5C commit and its
same-build artifact together to roll back the tooling. No device action is needed.
