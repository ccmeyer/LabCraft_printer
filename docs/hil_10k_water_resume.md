# HIL-10K | Resume a tracked Water array

**Offline review complete. Physical D04 and D05 remain closed.** The
[HIL-10J failure](hil_10j_water_feedback.md) occurred when a queue message
released the next well before the app knew regulation was active. The
application correction from `8f6cbb8c` was independently tested and applied
as `4853f71f`. The [D04 preview](../tools/qualification/hil/d04_qualification.py)
checks that complete application tree. The HIL updater, firmware source,
protocol, planned v5 image and empty admission pin are unchanged.

## What changed

Resume can let a suspended dispense finish. The application can also save
a verified completion that arrives during Pause. It keeps the next move
and the next saved dispense intent on hold until the following checks pass.

- Fresh unpaused reports from the same serial reader and controller session
  describe the same retired dispense. One reports an empty queue. The other
  carries XYZ and reports both regulators active. Either can arrive first.
- The reader has finished processing the current input. Both reports remain
  current and the application model agrees that regulation is active.
- The saved well still belongs to the running array and the same verified
  dispense. Its completion callback has returned, even if a Qt dialog
  processed feedback while the callback was running.

The final park has no next well. Its existing completion check still
applies. Keep ordinary Pause separate from Finish Current Well and Stop,
Clear and rack review. A missing report leaves the next well on hold.
Never retry to fill a gap in the evidence.

## Independent checks

The unmodified two-well probe on the parent sent XY 43 on depth alone,
refused the B1 dispense and left B1 without a sequence. Position first
could release both commands immediately. The corrected versions sent
neither after one report. After the second they sent XY 43 and DISPENSE 44
once each, retained one A1 credit and reopened B1 bound to 44.

A separate 16-case reader check exercised both orders, split input at the
259-byte read limit, a one-byte prefix, stale input across Resume, repeated
reports, one inactive regulator, a second Pause and completion after
Resume. The same tests ran on the baseline, the two candidate application
files and the integrated application. The candidate and integrated runs
also checked progress on reopen.

[Water feedback tests](../tests/test_hil_d04_feedback.py) inspect the
actual decoded messages between Resume and the first move toward C1.
They cover a suspended B1, B1 completing with both regulators stopped,
and B1 completing with activity still reported during Pause. Retain the
separate transmission guard and inactive rejection case. The old
four-well and rack fixtures now supply reader identity and separate
activity and depth reports. Zero activity cannot release the next well.

Run these checks with the isolated Windows wrapper, along with the
[Water regression suites](hil_10j_water_feedback.md#reproduction-and-limits).

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q','--runxfail','tests/test_array_pause_dispatch.py',
    'tests/test_hil_array_integration.py','tests/test_hil_four_wells.py',
    'tests/test_hil_rack_array.py','tests/test_hil_d04_feedback.py',
    'tests/test_hil_d04_process.py','tests/test_hil_d04_qualification.py'
)
```

## Limits and rollback

All new observations come from Windows simulations with disposable
experiments. Saved LC-001 geometry and the earlier Pi recording are
offline controls. These checks cannot establish physical position,
pressure recovery, grip, liquid delivery or Pi timing. The
[run sheet](hil_10h_water_run_sheet.md) still requires a reviewed
physical connection, fixture, interruption and restoration procedure
and a separate attended grant. No session or earlier grant carries over.

To undo this integration locally, preserve the evidence and revert
HIL-10K with its matching Production binary, then `4853f71f`, returning to
`db1e8a6d`. Keep affected experiments on hold. The earlier application
has the Resume defect.
