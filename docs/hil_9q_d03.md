# HIL-9Q · Dry refuel vacuum recovery on Pressure v5

**Prepared offline.** D03 checks the actual Printer Head Recovery dialog
on a dry fixture. It answers whether Pull Back can hold vacuum and whether
Restore/Close returns to the saved settings. C03 exercised a separate
ambient command. D03 leaves the return through ambient to the firmware.

## D12 decision

Conary reported normal sights and sounds with no intervention, accepted
the functional evidence and deferred timing investigation. The run
completed all 28 commands and 26 checks through 4.5 psi. All 969 status
messages arrived. Seven host gaps exceeded 85 ms, peaking at 125.230871 ms.
The original failed journal, review receipt and timing limits stand.
Release v1.3.1 was restored at revision 788, SAFE passed 30/30 and normal
access returned. This decision applies only to the tested dry functions.

The [contract](../tools/hil_pilot_contract.py) binds the immediate closed
D12 session `3f1541cb-99fa-4c5a-9fb6-412ada997ce3` at `783aa112` to
the reviewed receipt, original report and released state. Check the same
Pi boot before proceeding. The external archive retains the original
manifest and separate owner decision. Neither grants another run.

## Fixture and pressure limits

Conary confirmed the dry fixture can sustain the proposed vacuum and
specified a lower sensor limit of **−2 psi gauge**. The upper stop remains
**+5 psi** for both paths. Confirm both limits, uninterrupted attendance,
travel, venting, reset and the direct return on the actual setup. Apply
the physical and emergency stop procedure in the
[runbook](pi_development_workflow_plan.md#d03-dry-vacuum-hold-on-lc-001).

The [conversion](../firmware/Core/Inc/PressureQualificationMath.h) uses
1,638 counts at ambient and 13,107 counts per 15 psi. A −2 psi reading
would require about −110 counts, outside the unsigned measurement range.
The [active refuel vacuum validation floor](../firmware/Core/Inc/PressureChannel.h)
is 240 counts (about −1.6 psi). The commanded minimum stays at −1 psi.
D03 stops advancing on reported refuel pressure at or below 240 counts,
print below its normal 1,200-count rail, or either port at or above 6,007
counts (+5 psi). It also checks the tighter hold bands below.

These checks operate on received status. Filtering, rejected samples or
a lost connection can conceal real pressure. The host cannot enforce
the physical sensor limit or prove that every transient stayed within it.
Use the E-stop immediately for unexpected operation or a limit breach.
Independent pressure accuracy, calibrated travel, physical vent timing
and electrical edges remain unqualified.

## One connection and six stages

Use the [existing v5 image](hil_9f_candidate.md) with SHA-256
`fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a`.
The [dry recipe](../tools/qualification/hil/dry.py) has SHA-256
`2d79184f6f98b1e245876ee771e5f63a43e0fa94f45f002a6b6bd28b72e93dac`.
The monitored worker and offline simulation share the dialog dispatch.
Only monitored evidence can qualify the fixture.

| Stage | Queue | Expected behavior |
| --- | --- | --- |
| Home | 1 | Both regulators report the home endpoint with regulation off. |
| Preset | 2–4 | Set print +0.75 psi, refuel +0.5 psi and saved refuel width 3,000 µs. |
| Enable | 5–6 | Both pressures settle under regulation. |
| Pull Back | 7 | Hold refuel −1 psi with print +0.75 psi for at least 60 s after settling. |
| Restore/Close | 8–9 | Verify width retirement before direct EXIT to +0.5 psi. Require accepted dialog closure. |
| Stop | 10–11 | Disable both regulators, then close the transport and vent. |

The 213 s total stage budget fits the 340 s application worker. The 105 s
Pull Back deadline includes 45 s to settle. Start once after three retired
pressure reports and three retired position reports confirm both targets
and active regulation. During the hold require print within 44 counts,
refuel within 120 counts, no queue work and both streams spanning the full
60 s. Require alternating messages, increasing time and at most 170 ms
between readings of the same kind. Keep the combined 85 ms review flag.
Do not restart the clock after drift. No dispensing, Pause/Resume, extra
board reset, automatic retry or regulator tuning is part of D03.

## Evidence and rollback

Review entry SAFE, the app and closing SAFE on one boot. Require zero
dispense starts, matching commands and status totals, all 36 shutdown
observations and one v5 EXIT tied to the app session and command 9.
Check the prior 764 and restored 2,075 counts, raw ambient handoff,
monitored refuel reset to 500 steps, uninterrupted settling, publication
and retirement. Preserve failures, flags and the operator account.

The offline test uses simulated UART and recorder input. It exercises
the real dialog, timing checks, loss of regulation, altered limits,
missing width retirement, malformed EXIT and recovery. Keep all parent
pins empty on integration. To withdraw the local stage leave it unpinned.
Revert HIL-9Q with its timestamp-only Production rebuild for code rollback.
Retain the D12 records and the separate fixture decision.
