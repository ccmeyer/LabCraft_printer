# HIL-10D.1 · An interrupted Water session

> [HIL-10D.2](hil_10d2_rack_integration.md) integrates the application
> that was tested separately here. The HIL hold still applies.

**D04 remains a Windows rehearsal.** The normal path still uses one
simulated installation, pickup, A1–D1 with Pause during B1, park, return
to slot 1, withdrawal, shutdown and restoration. D05 observations share
the same run. See [the preview and recipe](hil_10c_attended_water.md).

## Why the session needs its own hold

An application transfer can finish with a head in the gripper. That
removes the application's transfer marker. It does not establish that
the gripper is empty or clear of the rack. An interruption during return
can also leave the head in the slot with the gripper still engaged.

In the previous rehearsal a new recovery-only owner could open the
journal of a lost worker by matching the released image. The local
reproduction stopped at admission. No restore was attempted. A reset or
ordinary disconnect is consequential here. The firmware handles
`GOODBYE` by shutting down gripper maintenance.

## What the Windows rehearsal enforces

1. [Reserve the work and hold](../tools/qualification/hil/d04_attended.py)
   in one transaction. The row in `hil_rack_hold_v1` binds the original
   session to the worker request. Each simulated write checks that the
   same hold is outstanding inside the permission lock.
2. [Check the returned head](../tools/qualification/hil/d04_session.py)
   against the original rack, slot and head objects, the expected Water
   assignment and the empty gripper. Reject conflicting inventory,
   pending recovery, a changed endpoint or changed progress. Recheck
   inventory during shutdown, including immediately before the worker
   sends `GRIPPER_OFF` and `GOODBYE`.
3. Retire the worker only after the normal shutdown and its replies.
   Verify closing SAFE, replay the recording and seal the service receipt.
   Quiesce the worker. Check the fixture, inventory, receipt and original
   binding again before recording the receipt digest as clearance.
   Released restoration and SAFE remain separate requirements.
4. If that proof is missing, stop issuing commands. Leave the hold
   outstanding even after a process exit. [Session exclusion](../tools/pi_hil_session.py)
   refuses new ownership including recovery-only, a new flash request,
   DFU permit issue or redemption, verified completion and normal access.
   The failure report can still be recorded and inspected. Earlier dry
   journals do not require a rack table.

The hold is deliberately conservative from work reservation onward.
A worker lost before pickup or after return can also leave a hold.
Closing the mock port sends no cleanup frames. Already transmitted
commands might still execute. Neither that close nor an empty queue
proves the hardware stopped. If a fault appears after gripper-off, that
command may already have run. The guard can only withhold later writes.

## Verification and next boundary

Use the isolated Windows test wrapper from the HIL checkout.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_d04_qualification.py','tests/test_hil_d04_session.py','tests/test_hil_rack_interruptions.py','tests/test_pi_hil_session.py')
```

The [fault tests](../tests/test_hil_d04_qualification.py) stop after
pickup, at park, after release before withdrawal, after return and
during shutdown. They also change slot inventory, position and the
write permission. They check the last actual write, saved credits,
withheld restore and a second owner's refusal on a different mock boot.
A separate Windows child exited inside a pipe write. Its claim survived,
a second child could not reuse the permission and a new recovery-only
owner was refused.

The [rack assertions](../tests/test_hil_rack_interruptions.py) exercise
both directions and three Clear orderings. This branch still has the
earlier empty-only application. A separate frozen application import
exercised the proposed inspected Home for both empty and loaded cases.
The marker must survive inspection and all three Home commands until
fresh idle position evidence arrives. The test then deliberately asks
for return when appropriate and checks the original well credits.

The R1.1 snapshot at `3191e95c` passed 34 independent checks. Reloading
the same plan after an interrupted pickup left the original 7 µL unknown.
The app blocked printing. A separately confirmed return succeeded with
the test rack calibrated and was refused without coordinates. A displaced
slot stayed unconfirmed until the first click, which sent no motion.
These are offline results against a separate import. Integration and
a new D04 application source review remain open.

All 209 focused HIL and session cases passed. The audit found 54
temporary journals. Both full Water simulations restored and replayed,
including one using archived LC-001 geometry. All 23 interrupted or
invalid workers withheld restoration. The rest covered seven permission
fixtures and 22 lifecycle cases. All 713 firmware tests passed. The
rebuilt Production artifact matched the ELF and differed from the prior
binary only in five timestamp bytes. Three existing compiler warnings
remain.

**If clearance is uncertain, stop for Conary.** Follow the existing
trained inspection procedure. Do not use Home, a jog, gripper release,
reset, a new session or firmware restoration to resolve uncertainty.
The reviewed Home cases assume the whole gripper is already clear.
No automated disengagement, manual journal release or live D04 entry
point is provided. Any physical decision requires separate review.
A successful application review cannot clear an unfinished HIL session.

For rollback revert this milestone together with its matching Production
artifact to `54ccd5fb`. The Pi and installed helper were unchanged.
