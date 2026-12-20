# M9C.5 · Main stack reservation

**Ready for independent offline review.** All four Debug builds now reserve
2,048 bytes for the main stack (MSP). The smallest calculated margin is
192 bytes with the conservative fault allowance. This corrects the linked
budget. The investigation found no runtime evidence of a collision or
connection to a customer reset.

## Change and provenance

The isolated branch `codex/tmc2208-m9c5-main-stack` starts at
`93925950bd4709a8991c5c71aa396091cf0d116e`. The sole runtime input change is
[`_Min_Stack_Size`](../firmware/STM32F446ZETX_FLASH.ld) from `0x400` to
`0x800`. The initial vector and `_estack` remain `0x20020000`. The RAM
linker script, application, RTOS configuration, interrupt priorities,
tasks, watchdog, pressure control, diagnostics and admission pins are unchanged.

The [combined gate](../firmware/scripts/run_fw_checks.ps1) requests the
[resource check](../firmware/scripts/check_firmware_resources.py) during
each of the four Debug builds before the artifact copy. The check requires
an unambiguous symbol of at least 2,048 bytes and the matching location
counter advance after the heap within RAM. It checks the binary's initial
MSP and the adjacent top and size constants in the mapped `_sbrk` body.
This targets the current GNU map and Debug code generation. A layout change
requires review. The check does not prove arbitrary allocator logic or
calculate a new interrupt bound. The full Production task check still runs.

[Regression tests](../tests/test_firmware_resources.py) cover a matching
map, the old stack hidden by a larger heap, insufficient placement,
overrun, missing or duplicate evidence, an incorrect vector, stale constants
and constants outside the function. In addition, the new check refused all
four actual archived 1,024-byte builds and all four old binaries paired
with the corresponding new maps.

## Linked resources

All sizes below are bytes. Limits remain 393,216 flash and 131,072 RAM.
RAM includes `.data`, `.bss`, `.noinit` and `._user_heap_stack`. Only the
last grew, by 1,024. Its new size is 2,560, with four additional alignment
bytes on Pressure v3.

| Debug profile | Flash before and after | Flash left | RAM before | RAM after | RAM left |
| --- | ---: | ---: | ---: | ---: | ---: |
| Production | 330,352 | 62,864 | 101,320 | 102,344 | 28,728 |
| Pressure v3 | 343,616 | 49,600 | 103,056 | 104,080 | 26,992 |
| PressureLimitRefuel | 340,664 | 52,552 | 101,768 | 102,792 | 28,280 |
| PressureLimitPrint | 340,648 | 52,568 | 101,768 | 102,792 | 28,280 |

In [`_sbrk`](../firmware/Core/Src/sysmem.c) the maximum break is
`_estack - _Min_Stack_Size`. Each disassembly loads the two literal words
at offsets `+0x5c` and `+0x60`, subtracts, compares the requested break
and branches past the ENOMEM return when it fits. The ceiling moved from
`0x2001fc00` to `0x2001f800`. The stack descends from RAM top. The linker's
combined section checks capacity starting at the low end of the available
space. Its end is not the runtime stack boundary.

| Profile | Unchanged `_end` | Maximum C heap span before | After | Unchanged `ucHeap` start |
| --- | --- | ---: | ---: | --- |
| Production | `0x200185c8` | 30,264 | 29,240 | `0x2000aed8` |
| Pressure v3 | `0x20018c90` | 28,528 | 27,504 | `0x2000b59c` |
| Both staged | `0x20018788` | 29,816 | 28,792 | `0x2000b098` |

The spans include the unchanged 512-byte C heap minimum plus the RAM
left above. These quantities overlap. They must not be added together.
The separate FreeRTOS `heap_4` arena remains 54,272 bytes in BSS.
All 18 task allocations, fixed-frame estimates and margins match each
prior build. MotorInit remains tightest at 1,024 allocated less 656
modeled calls and 208 context, leaving 160. Compiler stack reports match
byte for byte across the 96 files in each profile.

## Main stack analysis

The M9C.4 model was rerun against each fresh ELF, listing and binary, with
25 compiler frame cross-checks per profile. Boot, interrupt paths,
preemption windows and modeled usage reproduced exactly. Reference the
reliability branch's `docs/m9c4_interrupt_review.md` at `86abb93f` for the
original reachability argument. The following are calculated scenarios,
in bytes, for separate phases of operation.

| Scenario | Production and both staged | Pressure v3 | Remaining from 2,048 respectively |
| --- | ---: | ---: | ---: |
| Boot logger including indirect string copy | 1,136 | 1,136 | 912 / 912 |
| Extent then ACK, including SVC residue | 1,112 | 1,072 | 936 / 976 |
| With TIM6 underneath | 1,200 | 1,160 | 848 / 888 |
| With PendSV and possible FP context underneath | 1,224 | 1,184 | 824 / 864 |
| Conservative terminal fault allowance included | 1,856 | 1,816 | 192 / 232 |

The boot logger reaches 1,128 on the direct path including the 12-byte
variadic argument save. String output through `__ssputs_r` reaches 1,136.
Early initialization and flash logging screen at 432 and 1,088. Boot and
post-scheduler peaks are separate. The previous reservation fell short by
112 at boot and by 200 / 160 for the largest ordinary scenario.

After the switch to process stacks, 32 bytes of SVC residue remain on MSP.
The initial task exception frame goes on PSP. At priority 6, EXTI15_10
exposes 248 bytes through priority validation before BASEPRI masking.
Priority 5 USART2 can then add a 32-byte entry and 800 / 760 bytes through
the ACK copy. The ACK queue has nonzero item size and a polling consumer,
excluding mutex disinheritance and receiver wakeup on that path. Equal
priorities cannot nest. Allow either 52 + 36 for TIM6 and aligned entry
or 8 + 104 for PendSV and extended entry including lazy floating-point
context. The terminal screen adds 128 for assertion reporting, 108 + 224
for fault entry and capture, and 36 + 136 for NMI. These maxima need not
coincide. This screen cannot bound arbitrary fault escalation, recursion,
damaged frames or new indirect paths.

## Exact build evidence

Windows used a dedicated CPython 3.13.14 environment, CppUTest
`79c066ef278263b25d7c4512ccddce81345050a3`, MSVC 14.51.36231,
CubeIDE 1.18.1 and GNU Arm 13.3.1. Each clean gate passed 615 host
tests with 5,687,422 checks and zero ignored. The verbose host rerun
also passed. The three existing warnings in each build are the unused
watchdog crash helper and two C++17 init statements. All 97 compile
commands per build, the 61 shared descriptors and profile markers
match the reviewed builds. Pressure retains v3. Staged ports remain
refuel 1 and print 0.

Each binary matched the output of a fresh objcopy from its ELF and its
copied artifact. Only Production is tracked. Compared to the exact M9C.3
and M9C.4 binaries, the differences are the embedded build time and the
single byte shown below, changing from `04` to `08` in the stack literal.
Offsets are decimal from the start of the binary.

| Profile | Stack byte | SHA-256 |
| --- | ---: | --- |
| Production | 243797 | `139cb38e98cf47420c1a4dd5b738dfd2a88fe86dd8671c5304bd95e5a29202ff` |
| Pressure v3 | 254901 | `39d1e925d5eb9fda5258fee4987c6ff7b461b62f6d23dba8e1e6f354e450bb63` |
| PressureLimitRefuel | 252973 | `729b974b9a2c5a353b9f3c9cd8eb00df5729fba9faeb7124d2179e7eb034613b` |
| PressureLimitPrint | 252957 | `76c5d7d990171689681014b9c62d8b6f9ebdd0dabcf74a288dbfb40f97c394f5` |

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile Pressure
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile PressureLimitRefuel
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_checks.ps1 -Config Debug -DiagnosticsProfile PressureLimitPrint
```

All 550 tests in the same eleven focused Python suites as M9C.4 passed
in 217.04 seconds with `--runxfail`, including nine new cases. Coverage
includes resources, build isolation, profile and pilot controls, assessment,
cadence, mock pressure workflows, refuel and regulator recovery. The exact
test list and arguments are in the archived `run.json`.

The external archive `LAB-113-M9C5-93925950` contains the logs, test
command and results, four binaries and ELFs, maps, listings, stack reports,
disassembly, build comparisons (`builds.json`), modeled paths (`msp.json`)
and `SHA256SUMS`. The checks also reverified all 101 M9C.3 and 51 M9C.4
manifest entries. The recorded base in precommit test metadata identifies
the parent. The reviewed source delta and Production digest identify the
tested correction. Later builds can have a different embedded time.

## Review boundary

Independent review and explicit candidate admission remain open. The new
hashes convey no authority to deploy. Before acceptance, verify runtime
stack and heap headroom where observable, including startup and representative
nested interrupt load. Task watermarks cannot establish MSP low water or
C heap high water. If these measurements are unavailable, record that gap
for joint review. Keep the existing timing, fault, watchdog, task, fixture
and restoration criteria. No Pi, hardware, release, merge or M9D action
was taken.

For local rollback revert this one commit together with its tracked binary.
That restores the known insufficient reservation. Keep those builds out
of qualification. No device rollback is needed.
