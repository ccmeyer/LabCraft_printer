# HIL-8E.7a | C02 startup diagnostics

## Decision

The first [C02](hil_8e6_c02.md) failed because the host treated four
normal startup messages as an observer error. The corrected Python check
accepts the recorded measurements. **The attended session remains failed.**
It closed without a successful item receipt. Both full replay and the
qualification close check still reject it. Keep its files and journal intact.

The approved bench commit was `e5318a336bd6ee61035fe1064e9d307c4817a237`.
The 21 December 2026 session was `1342e509-10c3-4bd1-8275-c2c321b1c0db`.
The operator reported no unexpected motion, sound, pressure behavior or
intervention. Restoration to v1.3.1 passed with 30/30 SAFE on boot 185.
Normal access was restored.

## Why the test failed

The [reader](../tools/pressure_performance_log.py) sends controller
diagnostics to the same stream as reader errors. The passive check
expected silence. During C02 both regulators home and start, so the
stream contains four ordinary messages. Simulations returned an empty
stream and missed this difference.

The [shared observer check](../tools/qualification/hil/inhibited_evidence.py)
still checks reader identity, ownership, log size and lifetime. Passive
runs require an empty diagnostic stream. Only the [C02 item check](../tools/qualification/hil/c02.py)
selects the powered rules after verifying the claimed work and plan.

1. Require exactly one released report each for axis 3 on pin 2048 and
   axis 4 on pin 4096. Homing is asynchronous, so either may come first.
   Each report must have active-high polarity, both initial readings
   released, zero stable cycles and a valid timebase.
2. Require a regulator start for refuel on port 1, then print on port 0.
   The task handles may vary. Each must be an eight-digit lowercase hex
   address prefixed by `0x`, aligned to eight bytes and inside the F446
   SRAM range from `0x20000000` through `0x2001ffff`. They must differ.
3. Match complete routed lines, including the final newline. Reject
   missing, extra, repeated, malformed or contradictory records and any
   fault or reader error. Preserve the original bytes in the evidence.
   A changed diagnostic stream invalidates a successful capture receipt
   even when the replacement would itself be a valid startup.

The [fixture](../tests/fakes/diagnostic_qualification.py) contains all
322 bytes from `debug-reader.stderr`. The [regression](../tests/test_c02_qualification.py)
checks its SHA-256 against the original. Both simulated readers now emit
these messages for C02. New offline rehearsals bind both streams to the
recording. Replay of older offline rehearsals recognizes their empty
stream only with the original log-only digest. This compatibility rule
has no role in attended checks.

## Offline verification

All 49 files in the original archive matched their manifest. The old
item check reproduced `Observer error or invalid lifetime`. The corrected
check verified ten starts per valve, all 20 completed timers, five
matching peak records and no timing flags. The first to last valve start
spanned 621.165 ms, about 0.20% above the 619.914 ms reference. That is
about 15.3 pairs per second over this span. The requested 20 Hz remains
unproven as a sustained rate. No timing threshold or regulator code changed.

The focused suite passed 450 tests. The firmware gate passed 679 tests.
Production matched the binary extracted from the ELF and differed from
`29d2f3c2` only in the build timestamp. The Pressure v3 and v1.3.1 image
digests still match the [reviewed inputs](hil_8e6_c02.md#evidence-carried-forward).
External evidence is under `LabCraft-verification/HIL-8E7a-29d2f3c2`,
alongside the original `HIL-8E7-5a348b99` archive.

## Next attempt

Replay of the archived C01 followed by C02 in an in-memory journal
confirmed that C01 is no longer the immediately preceding session.
A repeat under the [current procedure](pi_development_workflow_plan.md#c02-on-lc-001)
requires a fresh passing C01 on the reviewed Pressure v3 image, verified
restoration and a new review of the C01 reference before staging C02.
All admission pins remain empty on the integration branch. C03 and C04
remain on hold. This change grants no hardware access.

To withdraw the change, revert this milestone with its matching
Production binary. Retain the original journal and both evidence sets.
