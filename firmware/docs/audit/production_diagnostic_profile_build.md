# Offline production diagnostic build

The two builds used the same F446 Debug target, source and compiler options apart from the production diagnostic definition. The firmware base was `7f9f997a`, with the [diagnostic inventory](production_diagnostic_inventory.md) at `1e0912cd`. At the time of this comparison the normal gate built Developer and Production was opt-in. Both included the three independently selectable service observations. For the current integration defaults see the [firmware build instructions](../../../README.md).

## Linked images

| Measurement | Developer | Production |
| --- | ---: | ---: |
| Diagnostic entries matched in the binary | 100 | 61 |
| Flash image bytes | 373,776 | 311,632 |
| Free in 393,216-byte partition | 19,440 | 81,584 |
| Linked RAM bytes, including linker reserve | 97,192 | 97,192 |
| Free linked RAM in 131,072 bytes | 33,880 | 33,880 |
| `.text` bytes | 332,204 | 282,828 |
| `.rodata` bytes | 39,476 | 26,708 |
| `.data` / `.bss` bytes | 1,608 / 93,684 | 1,608 / 93,680 |
| `.noinit` / aligned heap-stack reserve bytes | 364 / 1,536 | 364 / 1,540 |
| Compiler-reported `runSelfTest` frame bytes | 3,600 | 3,000 |

The 62,144-byte flash saving consists of 49,376 bytes of code and 12,768 bytes of read-only data. Production has 20.7% of the application partition free. The previous integration binary occupied 371,672 bytes, so the new developer build grew by 2,104 bytes and the production build gains 60,040 bytes against that historical baseline. The stack figure is for one function. Peak stack and heap under workload require runtime evidence.

| Artifact | SHA-256 |
| --- | --- |
| Developer | `0b78e5c9bfcf6ff445b05a1258677e16ef2e128e376a4c95fcceb35a546cf5ed` |
| Production | `6b934b22bf6bd60e366454e432694883a816a50e6eb916e64d501ea725fd9fca` |
| Known-good tagged v1.3.1 recovery binary | `ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45` |

## Verification

* **Build and inventory.** The normal Debug gate passed 512 firmware host tests. Both headless builds linked and contained exactly the audited result names for their profile. The compiler command lines match after removing the single profile definition. Checked-in project settings are identical to the starting revision. The existing file-specific optimization in Diagnostics.cpp applies to both builds.
* **SAFE and recovery.** For both profiles, fixed-request ARM compiler checks confirmed that plain SAFE retains the 19 executing rows and 11 explicit non-actuation gates. The ordinary check bodies, gate predicates and terminal watchdog logic matched the audited source. The strict recovery validator accepted a recorded LC-001 SAFE 30/30 receipt. The v1.3.1 Git image hash matched its release manifest. The recovery workflow tests separately exercise provenance mismatches, SAFE evidence and restoration using test doubles. These checks do not constitute a new 30/30 run on either binary or a physical restoration.
* **App calibration.** On each profile the app constructed each of its five requests, including the custom refuel parameters for 2110. The collector encoded the expected FULL profile, trace flag and selector. Fixed-request ARM builds retained the calibration dispatch. Custom validation, preset definitions, recorder/export code and the ordinary capture path matched the audited source. Focused app tests covered applying and restoring the previous regulator profile after success and failure.
* **Trace export.** Native fixtures compiled the actual firmware recorder, export body, result emitter and wire encoder from both source trees. They provided simulated pressure samples, events, clock and serial transport. The real collector decoded the streams, and the app discovered the resulting artifacts. The five selectors × two capture shapes × two profiles produced 20 matching replays. The full case contained 512 samples and 192 events in 148 frames. The rearmed case contained 5 samples and 12 events in 4 frames. Empty and disabled exports produced zero frames. Matched streams were byte-identical across profiles. The 2104 streams also matched the archived integration fixture byte for byte. These results cover serialization, receipt and decoding. Physical sampling cadence, recovery dynamics and valve timing still require the attended pressure fixture.
* **Field observations.** Sixteen native cases ran the passive measurement implementation across 1054 and 2210 with healthy ports, either port missing or stale, a latched fault, busy hardware and cancellation. A failed port was reported independently of the healthy peer. The existing fault injection selector is unavailable on production. The driver's service result describes the initialization snapshot and successful or failed writes.
* **Motion fixture compatibility.** Developer selector 2019 retains the plate raster. Production uses the 2012, 2013, 2015 and 2016 rows, and requires an interactive empty-envelope confirmation before Z travel. A separate service manifest preserves the matching thresholds. A host test verified that automatic confirmation cannot answer this fixture prompt.

After the firmware milestone commit `e9e1e4b3`, all 92 offline firmware-state, SAFE-pilot and recovery workflow tests passed. Another 146 focused app, receipt, collector and manifest tests passed. The unmodified supervisor checked both measured binaries against their Git objects and the real v1.3.1 release. For production, a detached commit `9dc1325a` in the external evidence clone bound the measured bytes at the canonical artifact path. The only difference from the feature commit was that binary. The working feature branch retains the default developer artifact.

The external evidence directory is `%LOCALAPPDATA%/LabCraft/qualification/diagnostic-profiles/9f3267adcf8b4cecaa2d02528412fd4e`. It contains both binaries, ELF files, link maps, stack reports, build logs, request compiler dumps, native fixture sources, wire streams, collected trace JSON, `comparison.json` and `offline-provenance.json`. Embedded build stamps can change SHA-256 on a later rebuild. [Build commands](../../../README.md) · [selector policy](../../Core/Inc/DiagnosticProfile.h) · [strict recovery validator](../../../tools/firmware_safe_hil.py)

For release qualification, the next attended pressure session can exercise plain SAFE and app trace export on the exact production-profile image, then restore the known-good release through the existing workflow. The production comparison binary is external to the tracked development artifact. The current Pi supervisor requires a candidate bound to the exact tracked Git artifact, so a future attended candidate needs that binding before authorization. The offline build itself changes no installed firmware.
