# HIL-9I | Pressure v5 on open-air C02

Prepare one [ten-pair C02](hil_8e6_c02.md) on the same Pressure v5 image
as [C01](hil_9g_c01.md). The question is whether the recorder captures
regulator activity and dispenser timing under load. This case never enters
vacuum. A nonempty EXIT record is a failure here. A later vacuum case must
exercise the full EXIT record.

## Reviewed C01

HIL-9H passed. All 53 archived files matched their checksums. Replay of
the Pi's closed journal verified the watchdog option evidence, four passive
checks, entry and closing SAFE on MCU boot 204, six v5 generations and 72
shutdown visits. There was no dispensing, rejected sample or timing flag.
Restoration reached v1.3.1 revision 772 with SAFE 30/30 on boot 206.
This is the state observed at C01 close. Verify it again before C02.

| Evidence | Required identity |
| --- | --- |
| C01 session | `9c2beff2-4d58-450c-8a7e-6490db9ce8fd` |
| C01 bench commit | `e1ea3f022604720b77ed89e2a16164f1814f3ec9` |
| Firmware source | `3b7358cb12d4db85c6889f532e533aa055850aa9` |
| Pressure v5 SHA-256 | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |
| Build stamp | `Dec 21 2026 18:37:59` |
| Grant digest | `11eeb8fda368e56cc0d2a4c27a5ca47ad1fcefeaa9fce135fbbd6d098e91aaa1` |
| Service digest | `3069b1d9bbb4385fb7a9b1c87490bbea90ffb3bf8b8186acadb3dba21dfcf99f` |
| Closed journal report digest | `f85f8177754cad78a41b855a006ce00bd1967974f752dccbb43dad95cdc0964e` |
| Released state SHA-256 | `10b72269278c00511a317e86a2b699ab7a4ed5ad8aebe00f6e629f8054bef354` |

Use the journal report as stored on the Pi. The Pi checks the immediate
predecessor under the owner lock, including the original Pi boot, grant,
service and entire report. A reboot, intervening session or changed
restoration blocks this route. Preserve the journal.

## Local checks and bench boundary

The 358,264-byte ELF export matches the C01 commit. Use these exact bytes
for the untagged image-only stage. The integration branch retains Production
and all pins empty. Only C01 and C02 recognize v5. Both stay closed on the
stage. A separately approved one-line child can name only `C02_PARENT`.
The wrong selector must refuse that policy commit. The app campaigns
retain their v4 evidence and cannot use this image.

The offline tests cover a simulated Pi, Windows supervisor, lock, single
probe and train, loss of contact, interrupted writes, invalid recordings,
timing review and restoration. The supervised decoder and offline reader
agree on the three synthetic generations. The real HIL-9H report passes
the predecessor check in an isolated database. Replacing the report,
Pi boot, session or closing state, or inserting another attempt, fails.

Follow the [attended procedure](pi_development_workflow_plan.md#c02-on-lc-001)
for approval, publication, exclusive preflight and a fresh operator grant.
This preparation gives no powered result. Keep the machine inhibited
during preflight.

## Assessing a later run

- Match idle SAFE, 2149 SAFE and 2149 FULL to three independent UART run IDs
  on one candidate boot. Require 36 shutdown visits and three empty EXIT
  summaries. Only FULL can record regulator arm decisions. A successful
  FULL must include them because homing backoff goes through the instrumented
  stepper move. The count measures timer decisions, not physical movement.
- Check both home reports, the two regulator starts, all 20 timer completions,
  five peaks and the full 2104 trace. Preserve the narrow [venting rule](hil_8e7g_c02.md#c02-shutdown-venting-note)
  and every independent timing flag. No threshold or controller changes.
- Compare the active generation with [v4 C02](hil_8e7g_c02.md) and idle
  overhead with HIL-9H. Retain raw bytes, drain time, sample gaps, ACK
  and dispatch delays, updates, arm decisions, stack scans, free stacks
  and heap. Check operator observations, automatic release restoration,
  independent Status, released access and the closed journal before review.

To withdraw locally, leave the stage unpublished and revert the integration
milestone with its Production artifact. After any installation, use only
the [original session recovery](pi_development_workflow_plan.md#pi-session-ownership-expiry-and-reconnect).
An unsuccessful test stays unsuccessful after recovery. Keep applications
blocked if restoration is uncertain.
