# HIL-8E.7c | C02 repeat on LC-001

## Decision

The new passive C01 passed on the unchanged Pressure v3 image.
The [C02 contract](../tools/hil_pilot_contract.py) now requires that
session and its verified release. The [earlier C02](hil_8e7a_diagnostics.md)
remains failed. Replaying its original measurements verifies the Python
diagnostic correction. Only a fresh attended run can qualify C02.

## Reviewed C01

The Windows receipt and the Pi journal agree on the following inputs.
The service digest covers the complete C01 service report, including
the installation, entry, raw records and completion receipt.

| Input | Value |
| --- | --- |
| Session | `c2b192e1-3bed-4c24-95ab-1e94c9ab84c2` |
| C01 bench commit | `3d10253ab0a87e598970e0587760950b73655f9e` |
| Grant digest | `7ef0caeb5219b706b4c80a3c3a071a943cbf2de8c24f71d37adec207bd8622a5` |
| Service digest | `1297468f934cff72a0c8056ae196612cd35e87a396728a986f4a64c8615fbf20` |
| Restored v1.3.1 state at revision 748 | `651001ccf9b2fc56592264ba4d9cef7d9b2b5add4f6f59848f445101cdd8fae8` |
| Pressure v3 image | `3a57e9dea37aa0069d9163b4e644e7a6093f3bf7f0792c657468c3d57f29ef4e` |

All 81 files matched the archived manifest. Replay on the original
C01 checkout verified the complete session. Both read-only option
samples agreed. Both candidate SAFE inventories passed on boot 186.
Six recorder generations showed zero valve starts and no timing flags.
Release SAFE passed on boot 188. The retained count advanced from 180
to 182 during the [verified recovery sequence](hil_8e5a_restoration.md).
The journal closed with one installation and one restoration. Access
returned to normal and no printer process remained.

## Repeat boundary

Use the [C02 procedure](pi_development_workflow_plan.md#c02-on-lc-001).
All three pins stay empty on integration and on the image-only stage.
Review the new stage before a separate bench-only C02 pin. Publication,
preflight and a new attended grant are separate steps. The Pi must
still have this C01 as the immediately preceding closed session on the
same Pi boot. The Windows and Pi checks require the exact released state.
Recheck the live records before the run. A reboot, intervening attempt
or change to that state stops this route. Preserve the journal.

The [original sequence](hil_8e6_c02.md#shared-lifecycle-and-powered-boundary)
is unchanged. It permits one 2149 SAFE probe and one 2149 FULL train of
ten dry open-air pairs at requested 20 Hz. Retain the raw CP2102 stream,
the trace and all timings. Apply the [four-message check](hil_8e7a_diagnostics.md)
and verify release restoration independently. No threshold, regulator
setting or firmware source changed.

## Offline evidence

The original policy rejected the new record. An in-memory journal with
the updated reference accepted it and rejected the old C01, a different
boot, an intervening attempt, altered service or release evidence and
incomplete cleanup. The simulated benches now set all three parent pins
explicitly so a C01 checkout cannot supply a second pin to a simulated
C02. The tests also inject mixed pins deliberately and require refusal.

The focused suite passed 452 tests. The firmware gate passed 679 tests.
The Production binary matched the ELF and differed from the previous
build only in its timestamp. The unused watchdog helper warning and two
C++17 extension warnings remain. Review records are under
`LabCraft-verification/HIL-8E7c-951e97fc` in the workstation user profile.

To withdraw the preparation, leave the bench stage unused. Revert the
integration milestone and its matching Production binary together if
needed. Keep the closed reports and the original failure intact.
