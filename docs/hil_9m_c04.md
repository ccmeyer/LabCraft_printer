# HIL-9M | Sustained open-air C04 on LC-001

Prepare one supervised C04 on the same Pressure v5 bytes used for
C01–C03. HIL-9M covers local preparation and replay only.

## C03 decision

The owner accepted the [C03](hil_9k_c03.md) functional evidence and
deferred investigation of the two timing observations. The original
journal remains closed and failed. Its item has no receipt. The owner
decision is separate from the 86 sealed files. No post-run operator
observation was supplied.

The app completed 15 commands and 11 checks with zero rejected samples
and zero dispense starts. The last vacuum reading was −0.925 psi. The
recorder reported 18,152 step edges, an end position of 500, 50 settling
waits and restoration of the saved target. The last restore reading was
+0.498 psi. These are controller observations. Independent travel was
not measured.

The candidate SAFE checks shared boot 210. Restoration to v1.3.1 reached
revision 780 and boot 212. Release SAFE passed 30/30, Status showed
production ready and normal access returned. The release startup reset
message was absent. This reviewed prerequisite uses the saved baseline
and restoration evidence. The normal release checks for C04 remain in force.

| Evidence | Required identity |
| --- | --- |
| C03 session | `ec2e30a4-6aeb-4796-bf2d-0ed3a2ed5a2f` |
| C03 bench commit | `ad18449af9571c9a83e283478cfdb7e47d9f56d9` |
| Pressure v5 SHA-256 | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |
| Grant digest | `c781a9e1bae048b5eeb272a1882c1557ccc1cdc72c7dd85e13e214454b6bd07a` |
| Journal report digest | `145b924e90ba6c21808b7a651ae93aba816a031ddd9910943908ec8f06cba08d` |
| Service digest | `27889cad9188cf1a71e0ad06ef6f86c722f56ab489a1615ad5086a09d46af8e1` |
| App file SHA-256 | `f969e269599714e969d6bb9b0c3e48001f5fff1df31f000f47075fcbe6f1f507` |
| Released state SHA-256 | `b813fe575bba15f8017cd0fcdb1170e2564988e7ff27707f44225b8b60061b91` |
| Original verification file SHA-256 | `ad1b0809db6e3147c3fcbbd69c528f5bb64db4520b6c5a099c3e9d29513716f5` |

Before installation the Pi must find this exact C03 as the immediate
predecessor on the same Pi boot. It verifies the original failure reason,
absence of a receipt, service and app evidence, command checks, watchdog
evidence and restored baseline. A reboot, intervening session or changed
report blocks admission. The historical v4 decisions remain separate.

## Comparing the two clocks

In C03 the recorder and Pi disagreed by about 0.83% over 23 seconds.
The old check treated elapsed microseconds on both clocks as equal.
The host also observed a gap of 87.898 ms against an 85 ms review
threshold. Both observations stay in the record.

Use a single origin inside the HELLO exchange for vent opening and
closing, and for the EXIT request and retirement when present. Try the
original rate first. Only if no origin fits for C03 or C04, estimate
the rate from the first-to-last status span on each side. Require matching
interval counts and at least ten seconds on the host. Multiply the recorder
count by its integer mean plus 0.5 µs to center the truncation interval.
Divide by the host span in microseconds. Record the result as
`mcu_per_host`. For the archived C03 this gives 1.008327.

The ±1.25% comparison limit covers the rates observed on LC-001
(about 0.83–0.97% difference) with a small margin. This limit applies only to the comparison.
Oscillator accuracy has not been measured. Preserve the 2 ms boundary allowance.
Reject inconsistent ordering, excessive rate differences and missing data.
Do not rescale pressure samples, host deadlines, pulse intervals or review
thresholds. The independent host gap remains visible on replay.

## C04 scope

Follow the [LC-001 procedure](pi_development_workflow_plan.md#standalone-pressure-v4-apps-on-lc-001).
Keep all pins empty on integration. On an untagged bench branch stage only
the [reviewed v5 binary](hil_9f_candidate.md), 358,264 bytes from source
`3b7358cb12d4db85c6889f532e533aa055850aa9`, stamp `Dec 21 2026 18:37:59`.
Check it against all three earlier bench commits. All six previews must
refuse execution. C01 through C04 recognize the image. The inhibited
pair and D12 retain their own prerequisites.

An owner-approved child may change only `C04_PARENT` to that exact stage.
Publication and shared Pi preflight require separate approval. Keep the
drives inhibited for preflight. A later attended grant covers 45 minutes
including ten minutes reserved for recovery.

- Require both outlets clear and open to air, with no heads or reagent.
  Use two watchdog option reads, verified installation, idle SAFE, a
  single monitored app session and closing SAFE on the same boot.
- Check ten commands in six stages. Home both regulators, set 1.0/0.5 psi,
  enable regulation, set widths to 1,300/3,000 µs, request 200 pairs at
  20 Hz once and stop. The 30 s host deadline cannot stop a disconnected
  controller. No automatic retry or further item is permitted.
- Require three complete recorder generations with 12 shutdown observations
  each, zero EXIT records, arm evidence in the app only, 200 starts per
  port, 400 timer completions and five peak records across three interval
  classes. Check spacing, pressure, status, rejected samples and shutdown.
  Record the achieved rate separately from the requested rate.
- Verify v1.3.1 restoration, release SAFE, normal access and final Status.
  Preserve the original result, observations and timing flags. Minor
  deviations with intact functional evidence can be reviewed together.
  Unexpected operation, incorrect counts, missing evidence and unverified
  recovery still block sign-off. Regulator tuning remains deferred.
