# HIL-9K | Pressure v5 startup and dry vacuum on LC-001

C03 is the first case in this series to leave vacuum. The question is
whether the refuel regulator returns to its saved positive target **after**
the monitored syringe reset and fresh readings, while print remains active.
This preparation covers offline checks only.

## C02 decision

The owner accepted the functional evidence for [C02](hil_9i_c02.md) and
deferred regulator optimization. Conary subsequently reported the following.

> Everything sounded normal and I did not intervene during C02.

The closed journal remains **failed** and its completed item remains on
**review**. The third refuel pulse ended both flagged intervals. The adjacent
interval was 77.925 ms against 75 ms and the refuel interval was 111.291 ms
against 110 ms. The log recorded 53 ms waiting for pressure readiness
with fresh samples. All 20 timers completed and all five peak records
matched. There were no rejected samples. The observed rate of 15.28 pairs/s
was 0.31% below the matched reference and below the requested 20 Hz.
Both thresholds and flags stand. This decision applies only to this result.

Restoration to v1.3.1 reached revision 776, boot 209 and SAFE 30/30.
The original 76 files, owner review and later operator observation have
separate checksum records outside Git. The reviewed comparison digest
identifies the offline replay. The Pi checks the journal and saved state.

| Evidence | Required identity |
| --- | --- |
| C02 session | `7d5d5c0f-fc74-4fdf-9486-388fbac4a80d` |
| C02 bench commit | `f696237661d59016348c6a43c089ad9d9aef647a` |
| Pressure v5 SHA-256 | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |
| Grant digest | `d4cfc05d8edc16e7dace3f19e0f70180d5b435744cf9b0e370e4e91a74603ecf` |
| Journal report digest | `4fba5d0ab21289c6f7d0991402b70c67bbb2f7e700d8ab252bfece20a5acb32c` |
| Service digest | `ef80cc1363efc5d63974dad26e34a3e27c9523e32c8ae2fe4842476f91636034` |
| Item receipt digest | `b0d9b19a753817ee5896853fb48261357486dd8ce89cd4b569544a9482c3aebe` |
| Released state SHA-256 | `b81944b880ad2c0fb6c1a8ef7c6c4cacc674429e47ae47e31bf4cd5b00881af5` |
| Comparison file SHA-256 | `2b399c39c8e558217ab18f44d7f8265652ac51f14a4b93d181b63ea50683c5a8` |

The immediate predecessor must be that same closed session on the same
Pi boot. Before a candidate install the owner process rechecks the release,
watchdog evidence, exact review reason, both timing flags and the original
receipt reconstructed from the evidence. A reboot, intervening session,
missing receipt, rejection or changed report blocks C03. The earlier
[v4 C02 decision](hil_8e7g_c02.md#c02-qualification-decision) involved a
different image and a rejected sample. Its exception stays separate.

## Bench and operator boundaries

Keep Production and all pins empty on integration. For the untagged
image-only stage, reuse the 358,264 bytes exported from the reviewed
[Pressure v5 build](hil_9f_candidate.md) at firmware source
`3b7358cb12d4db85c6889f532e533aa055850aa9`, stamp `Dec 21 2026 18:37:59`.
Confirm the bytes match C01 and C02. All six previews must refuse execution.
C01, C02 and C03 recognize these bytes. C04 and D12 retain their v4
prerequisites. The inhibited pair retains its own build.

Follow the [LC-001 procedure](pi_development_workflow_plan.md#standalone-pressure-v4-apps-on-lc-001).
A separate owner decision may name the exact stage in a one-line
`C03_PARENT` child on the bench branch only. Publication and shared Pi
preflight need approval. Keep drives inhibited for preflight. A fresh
operator grant and confirmation of the dry fixture are required for a
single 45-minute session including the ten-minute recovery reserve.

## Evidence for a later attended run

- Use the existing two watchdog option samples, verified installation,
  one CP2102 reader, idle SAFE, one app connection, same-boot closing SAFE
  and drain. No application reset, second item, retry or dispense is allowed.
- Keep the existing 15 commands and 11 host checks. Home both regulators,
  apply the independent targets, stop and restart, enter dry refuel vacuum
  at −1 psi once, request ambient, exit to +0.5 psi and stop. Keep the
  app stream, diagnostic lines and shutdown evidence.
- Match three generations to the SAFE boot and independent UART run IDs.
  Both SAFE generations require empty EXIT summaries. Only the middle
  generation may contain the nine EXIT rows, bound to the app HELLO
  session and command 13. Check prior target 1638, saved and restored
  target 2075, four fresh conversions, reset to position 500, edge counts,
  50 settling waits and successful retirement. The two status streams
  must corroborate timing, peer activity, movement and settled position.
- Reuse the [offline assessment](../tools/qualification/hil/recordings.md#pressure-v5-qualification-replay)
  for the EXIT and shutdown clocks. Check all 36 shutdown visits, reader
  lifetime, recorder costs, zero starts and zero rejected samples. Save
  any timing flags for owner review. Recorded motion and commanded edges
  alone cannot establish physical travel.
- Restore v1.3.1 and verify release SAFE, access and independent Status
  even after failure. Preserve the original journal, comparison and
  operator observation. Stop for review before any further campaign.
