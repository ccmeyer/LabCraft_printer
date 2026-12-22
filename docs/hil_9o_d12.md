# HIL-9O and HIL-9P · Dry D01 and D02 on Pressure v5

**Offline preparation only.** The [D12 procedure](pi_development_workflow_plan.md#combined-d01-and-d02-on-lc-001)
uses one installation, one application connection, one recording and one
restoration. D01 ends at the home position used to start D02. There is no
intermediate board reset, dispense, vacuum, automatic retry or D03.
The [v5 image](hil_9f_candidate.md) is exactly the one used for C01–C04.

## HIL-9P setpoints

The owner selected **4.5 psi** for both high points. Recipe revision 3
changes only commands 14 and 22 in the combined sequence. The application
controller now requests 4.5 psi and the independent frame checks expect
5,570 counts. Both ports still rise from 2 psi and return through 2 psi.
The plan SHA-256 is `78558cfbc1802a8d2683395e35ac4bf1b6830ff31c0c0fac79e1440662903cab`.
The old 5 psi plan, grant and recordings cannot qualify this revision.
The application and firmware retain their ordinary target limits.

A 4.5 psi request leaves a nominal 0.5 psi below 5 psi. Actual overshoot
has not been measured. The recorded values are sampled onboard readings.
The request clamp and settling band cannot enforce a physical ceiling.

## Before pinning

- Confirm the rating of each complete dry path, including sensors and
  fittings, allows the setpoint with transient margin. Confirm independent
  stop limits, venting, travel and safe reset. Hold if limits are unknown.
- The owner selected onboard pressure readings and visual checks of both
  syringes and venting. Record direction, apparent switch contact and release,
  final state and any intervention. Limit credit to dry function at the
  tested setpoints. Independent pressure accuracy, calibrated travel,
  unsampled motion, electrical timing and targets above 4.5 psi remain open.
- Review the [qualification matrix](m9_qualification_matrix.csv) and the
  exact local image-only stage with the owner before any pin. Publication
  and shared checkout use need separate approval. Obtain a fresh attended
  grant after preflight. Leave all integration pins empty.

## Reviewed predecessor

Only the original v5 C04 in the table can precede D12. The owner accepted
200 completed dry pairs and 400 timers and deferred the 88.500520 and
87.945335 ms status gaps. The journal remains failed with its review
receipt intact. There was no separate post-run observation. The independent
M9D.4 review found no need to repeat C01–C04. No new release or physical
qualification follows from this decision.

| D12_PRIOR field | Exact value |
| --- | --- |
| session | `29aba26c-a0ea-4213-b6f4-8eba7a4f30e6` |
| commit | `7dfdb11291897fa1f2971f2fbf0ea6ed081af04d` |
| image | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |
| grant | `0c48fc0fcc6c366d92eb3927a45f70fa5466b270a7b83a49fb1c05ff403f1203` |
| report | `fb821c39ceac0ab2679b67d254544d030683258013fa503193a1a0bab87be6b2` |
| receipt | `18fcb932be5bf212021a4a66508633c2476d7d63ef6bfe3974575eb5e297593c` |
| state | `feb7e3a20291fc09ea845cf18080f48a51b947af7170dc420ee8923391a2e1e4` |
| replay | `eec4089905940077c87401d82d613d908c23ba66f0522a23a2baa981843bf992` |
| service | `cb40c0ee3dfc93cdece939c717a7092d044e8da44d40985a25b8e1ef9c9ceb6b` |

[Predecessor verification](../tools/qualification/hil/app_qualification.py)
requires this closed session to be the latest on the same Pi boot. Check
the original timing flag and receipt, matching service, restored v1.3.1
state at revision 784 and release evidence. Compare again under lock.
A new session, reboot or changed state requires review. The v4 C04
decision cannot substitute.

## One monitored sequence

D01 checks both homes, each absolute reset with a stationary peer, then
both homes again. D02 enables regulation, holds 1.0/0.5 psi for 15 seconds
after settling and runs the fixed positive steps and trims on each port.
Pause once while refuel rises to 2 psi. Require command 21 to remain pending
and three stationary paired observations with both regulators inactive
before Resume. A missed window stops the attempt. Return both ports to
ambient and disable. Keep the 26 stages, 28 queued commands and 375-second
stage budget within the 45-minute session including ten minutes for recovery.

The [monitor](../tools/qualification/hil/dry_session.py) and replay enforce
the same [working hold cadence](../tools/qualification/hil/dry_cadence.py).
Pressure and position alternate. A 67 ms message interval yields a 134 ms
interval between two pressure reports. Require strictly increasing times,
alternation and a maximum of two 85 ms slots per stream. Keep the combined
85 ms review threshold, the 85 ms age limit on **each** latest report
before either control, the settled band, retirement and firmware freshness
checks. No sliding restart of the hold. D03 remains separate and still
needs a vacuum dwell timing review before any physical adapter.

[Recorder replay](../tools/qualification/hil/exit_evidence.py) checks
entry SAFE, the application and closing SAFE on the same boot. Require
12 shutdown observations in each generation, empty EXIT summaries, zero
dispense starts, zero rejected samples and regulator arm attempts in the
application only. These attempts do not prove travel. D12 shares the
[bounded clock comparison](hil_9m_c04.md#comparing-the-two-clocks)
with C03 and C04. Keep host deadlines and review limits unchanged.

## Offline verification and rollback

- Replayed the original 337 C03 and 285 C04 status messages through the
  cadence check. All 618 same-stream intervals exceeded 85 ms. The longest
  was 155.317 ms. Intact streams passed, removing one or two consecutive
  messages failed, and the original combined-gap flags remained visible.
  These traces test message timing only.
- Replayed the archived synthetic D01+D02 sequence and compared supervised
  and offline results. Verified refusal on damaged evidence and a changed
  predecessor. The local stage must show all six previews closed.
- Keep the diagnostic image on the dedicated bench branch only. To withdraw
  the candidate leave it unpinned. To roll back HIL-9P revert this
  milestone with its timestamp-only Production artifact change. Keep the
  previous 5 psi recipe closed. Retain the
  original C04 evidence and separate owner decision.
