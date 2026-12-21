# HIL-8E.6 | One attended C02 on the C01 Pressure build

## Decision

Prepare one powered open-air check on the exact image from the successful
C01 repeat. The integration branch has no bench pin. A local stage supplies
the image for review. The [procedure](pi_development_workflow_plan.md#c02-on-lc-001)
requires separate owner approval, preflight and fresh attendance.

C02 asks whether the firmware can home both regulators and complete ten
alternating pairs while the independent recorder agrees with the valve
timers. Requested cadence is 20 Hz. Report the measured span and timing
flags separately. This check gives no evidence about a loaded printer,
200-pair performance, regulator optimization, C03, C04 or M9D.

## Evidence carried forward

The original [failed C01](hil_8e5a_restoration.md) remains failed. The
repeat on `0cab0dff0dbdc39ce9e5f6d0ee614edefc66ba66` passed. All 58 files
matched the saved manifest. The offline replay verified the release after
candidate boot 180, including the observed software recovery on release
boot 182. The retained sticky count went from 176 to 178 on that recovery.

| Reviewed input | Value |
| --- | --- |
| C01 transaction | `ffaf0522-fafe-4e6e-b60b-7c119be7e1ad` |
| Restored v1.3.1 state | `e8210f9d0dc2ee07b07512796e6d93e3fdf2e0174abeca2526d51083d4920c8d` |
| Pressure v3 | `3a57e9dea37aa0069d9163b4e644e7a6093f3bf7f0792c657468c3d57f29ef4e` |
| Recovery v1.3.1 | `ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45` |

The [contract](../tools/hil_pilot_contract.py) binds the C01 grant digest,
service record digest and restored state to the C02 plan. Windows checks
the starting state. The Pi requires that exact closed transaction as the
immediately preceding session on the current Pi boot. It verifies both the
candidate and restoration again under exclusive custody, before opening a
reader or requesting a download. A different state, reboot, intervening
attempt or missing record requires review. Preserve the journal.

## Shared lifecycle and powered boundary

The [owner](../tools/qualification/hil/inhibited.py) supplies the same
deadline, contact check, CP2102 ownership, watchdog reads, verified
installation, initial idle SAFE and release close as C01. A single
[pressure worker](../tools/qualification/hil/c02.py) receives its own
permission for item 1. The regular service, generic 2104, inhibited pair,
app campaigns and simulated permits cannot use it.

1. Record one non-actuating 2149 SAFE probe. Verify its handshake, firmware
   stamp, trace and timer capabilities, unchanged boot and crash history.
2. Reserve the only 2149 FULL attempt before UART transmission. Bind its
   run ID to the probe and entry. Recheck live build and boot witnesses
   before permitting RESUME. Keep the existing firmware lease and
   collector timeouts. A lost acknowledgement consumes the attempt.
3. Check the FULL inventory of 24 results, both homes, idle completion,
   all 20 timer completions and the refuel trace. Check three independent
   recorder generations with starts of 0/0, 0/0 and 10/10. Match the five
   peak records to the trace and require 19 adjacent gaps and nine per
   valve. Apply the [existing timing thresholds](../tools/qualification/hil/peaks.py),
   reader lifetime and stack checks. A timing flag holds the result for review.
4. Restore and verify v1.3.1. Compare release startup with the boot and
   retained history verified in FULL. Check the independent final Status,
   restored device access and protected invariants. A successful restoration
   cannot turn a failed train into a pass.

## Local checks and rollback

The [tests](../tests/test_c02_qualification.py) substitute a simulated
printer and UART. They exercise the Windows and Pi supervisors, durable
one-use claims, reader, stale or mixed grants, lost contact, interrupted
writes, unverified restoration, and independent replay after tampering.
The old C01 archive was also checked against the new predecessor verifier.
No powered qualification was attempted.

The combined Debug gate passed 679 host tests. The tracked Production
binary matches the ELF and differs from the prior 333,072-byte Production
build only in the timestamp. The three existing compiler warnings concern
an unused watchdog test and two C++17 selection statements. Evidence is
under `LabCraft-verification/HIL-8E6-d170d138` in the workstation user
profile. See `builds.json`, `production-gate.log` and the focused test logs.

To withdraw the change, retire the unused bench branch and revert the
integration milestone together with its matching Production binary.
Retain the C01 journal and raw evidence. Any later interrupted hardware
session still needs the original owner's recovery procedure.
