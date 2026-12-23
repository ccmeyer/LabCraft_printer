# HIL-8E.4 | One passive suite on the integrated candidate

**Decision.** Reserve the [integrated Pressure v3 image](hil_8e3b1_integration.md)
in the Windows and Pi code. Prepare a separate image-only bench commit.
Keep `C01_PARENT` and `INHIBITED_PARENT` empty on the integration branch.
This milestone grants no bench access, installation or hardware credit.

| Campaign | What the code permits |
| --- | --- |
| C01 | Local preview. A reviewed parent pin can admit one separately authorized motor-inhibited suite, one reader, six generations and no application reset. |
| C02 | Local preview only. Even the C01 pin cannot enable the open-air test. Require reviewed C01 evidence and restoration before considering a powered route. |
| C03, C04 and D03 | No change. The two powered app cases remain separate and the shared-session rehearsal stays offline. |

## Image and policy

The source is `9e6a073c2d88aa4d15665fae81fbf43b4a089d3d`. The firmware
Core and application trees match the [reviewed integration](hil_8e3b1_integration.md).
The Pressure image comes from that build. Rebuilding would change its identity.

| Build | Embedded time | Flash bytes | SHA-256 |
| --- | --- | ---: | --- |
| Production on integration | Dec 21 2026 09:27:28 | 333,072 | `a6c4c68d93576f42158826354d884049665d0eef93e86ba983cd0890b3d58a27` |
| Pressure v3 on bench only | Dec 21 2026 08:36:45 | 346,336 | `3a57e9dea37aa0069d9163b4e644e7a6093f3bf7f0792c657468c3d57f29ef4e` |
| Recovery v1.3.1 | Oct 16 2026 13:41:34 | 367,968 | `ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45` |

The [shared contract](../tools/hil_pilot_contract.py) keeps the new and
earlier images reserved, including the superseded `98add47a` build.
Both hosts check ancestry, unchanged firmware and application, a single
untagged image-only commit, and the exact one-line pin in its child.
The filters reject it for generic SAFE, development activation, the old
pair, standalone service, open-air trains, app actions and recovery. Release-only recovery remains available on a
bench checkout with the original, verified release.

## What one grant covers

Use the [C01 procedure](pi_development_workflow_plan.md#c01-on-lc-001)
and [offline previews](pi_profiles.md#multi-candidate-safe-pilot). The
[timed runner](../tools/run_timed_safe_pilot.py) passes the original
released-state digest and fresh confirmation through the
[Windows wrapper](../tools/run_pi_development_firmware.ps1). The
[supervisors](../tools/pi_development_firmware.py) independently derive
the same fixed request and single attempt. Both the checkout and
controller identity must match. The two earlier passive suites and this
new suite share the [owner](../tools/qualification/hil/inhibited.py),
one-use service permissions and [watchdog checks](../tools/pi_hil_session.py).

1. Prove baseline release SAFE, current protected state, live attendance
   and exclusive reader. Reserve 390 seconds for installation, 570 for
   the service including its witness and 600 for recovery. Keep the
   original 45-minute limit. A stale heartbeat or short budget stops work.
2. Read the predecessor and two matching F446 option samples from the
   same USB device before download. Require software watchdog start.
   Verify candidate pin boot, idle startup and 30/30 SAFE.
3. Collect 1054, 2210, 2090 and the expected 1049 refusal in order. Follow
   with 30/30 SAFE on the same boot. Verify all six recorder generations,
   run identities, timing, stack margins, zero starts, reader drain and
   closure. Only one item may be claimed. There is no reset slot.
4. Restore the exact release. The [evidence checks](../tools/qualification/hil/inhibited_evidence.py)
   bind the released state and raw SAFE to the flash, session and final
   status. Recovery requires an advancing boot and unchanged retained
   history for qualification under the original rule. The
   [HIL-8E.5a follow-up](hil_8e5a_restoration.md) supersedes that rule only
   for the transition back to v1.3.1. Windows verifies the evidence independently.
   Restoration cannot erase an earlier failure or timing flag.

The original journal remains authoritative for interrupted recovery.
A rejected option check can still require a release download. Lost target
identity or uncertainty about cleanup blocks automatic writes. A refusal
before any transfer request requires a verified unchanged release and
earns no new SAFE result.

## Offline results

- The [new tests](../tests/test_c01_qualification.py) and [shared fixture](../tests/test_inhibited_pair.py)
  execute both hosts with fake USB, serial, reader and process boundaries.
  Coverage includes scope changes, lost contact, option errors, incompatible
  boot history, incomplete logs, review flags, stale receipts and restoration
  failures. A simulated release initially reported two different boot numbers.
  The check rejected it. The fixture now advances both reports together and
  retains explicit stale-boot and changed-history tests.
- The 42-file run passed 1,498 of 1,500 Python tests before commit.
  Both remaining tests compare the working binary with HEAD. The refreshed
  Production image differed from that earlier commit by its stamp. Keep
  both checks intact and verify the committed image with the supervisor
  suite. See `postcommit.log` and `checks.json` in the evidence folder.
- The combined Debug gate passed 679 host tests with 5,701,699 checks.
  Both builds matched their ELF extractions. Only five timestamp digits
  changed in Production. Its linked RAM is 102,344 B with a 2,048 B main
  stack. The smallest modeled margin is 160 B in MotorInit. Three existing
  warnings remain in Orchestrator and callbacks. No live margin was measured.
- The actual image failed all 11 unauthorized local selections. PowerShell
  refused a missing operator, overlapping scopes and closed admission.
  The three earlier simulated replays preserved their success, review and
  failure outcomes. Both historical LC-001 recordings met the new service
  format and duration checks. Neither provides evidence for this image.

Workstation evidence is under `LabCraft-verification/HIL-8E4-9e6a073c`.
See `builds.json`, `firmware.log`, `integration.log`, `commit.json` and the
two staged previews. No Pi changes were made. To roll back, retire the
bench branch from use before reverting the host milestone with its matched
Production binary. The previous generic filter cannot protect this new
digest. Never use the earlier supervisor with this staged image.
