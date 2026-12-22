# HIL-10D.2 · Integrated rack recovery and D04

**Offline only.** D04 still starts with a Water head in slot 1 and an
empty gripper. It proposes one pickup, four ten-pair wells on the shallow
384 plate, ordinary Pause and Resume during B1, park and return. D05 shares
the run. Inspection after an interruption is a separate recovery decision.
It never continues the failed HIL session.

## Application reviewed

| Reliability commit | HIL commit | Change |
| --- | --- | --- |
| `77fa3096` | `2e22b0b4` | Require inspected Home after an interrupted transfer. Distinguish an empty gripper from a securely held head. |
| `b8c32bf8` | `9eb0809f` | Publish a complete interruption record before transmission. Preserve an existing record on storage failure. |
| `3191e95c` | `0c3fad46` | Retain a verified live assignment. Require deliberate return when the contents cannot be established. |

The five recovery modules match the reliability tip. The sole application
difference is the HIL branch's existing `dfu_update.py`. The
[D04 preview](../tools/qualification/hil/d04_qualification.py) checks
the full application against `0c3fad46`. The firmware source remains
`3b7358cb`. The v5 image, D03 predecessor, recipe, sensor limits and
closed admission remain unchanged. No new firmware handler is needed.

## What happens after an interruption

Follow the [operator procedure](rack_transfer_recovery.md) and
[recovery order](persistent_recovery_audit.md). If either the head or
gripper may be engaged, stop for Conary. The tests below assume a trained
operator has already established physical clearance before agreeing to
Home. They do not exercise disengagement.

[Review Rack](../FreeRTOS-interface/View.py) calls the
[controller](../FreeRTOS-interface/Controller.py). Inspection itself sends
no commands. [RackReview and RackHome](../FreeRTOS-interface/RackTransfer.py)
bind the decision to the head, slot, queue and connection. The
[machine queue](../FreeRTOS-interface/Machine_FreeRTOS.py) sends the
existing Home commands only on deliberate request. The
[firmware](../firmware/Core/Src/Orchestrator.cpp) reports retirement.
The app requires fresh idle position evidence after Z, XY and both
regulators complete. [Inventory reconciliation](../FreeRTOS-interface/Model.py)
and experiment progress remain separate.

| Evidence after inspection and verified Home | Application behavior |
| --- | --- |
| Head back in slot, gripper empty | Require slot confirmation before pickup. |
| Head securely held with its original live context | Preserve stock, volume and credits. Only deliberate commands start printing or return. |
| Head securely held with a reconstructed or changed assignment | Keep the record and block printing. A confirmed return to the original slot requires valid coordinates and verified withdrawal. Recheck assignments and volumes before confirming slots. |
| Identity or clearance still uncertain | Keep the hold. No automatic Home, release, print, retry or compensating movement. |

A completed application review cannot clear the
[HIL journal hold](hil_10d1_loaded_stop.md). The ordinary disconnect
path can turn off grip maintenance. The simulated worker closes its fake
port without sending cleanup frames on uncertainty. Already transmitted
commands may still run. No hardware stop, physical grip, loaded Home,
delivery, pressure accuracy or recovery time has been qualified here.

## Offline checks

Run from the HIL worktree using the isolated Windows wrapper.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_rack_interruptions.py','tests/test_hil_rack_array.py','tests/test_rack_transfers.py','tests/test_rack_hold_storage.py')
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','--runxfail','tests/test_hil_d04_qualification.py','tests/test_hil_d04_session.py','tests/test_hil_d04.py','tests/test_hil_d04_geometry.py')
```

The [interruption tests](../tests/test_hil_rack_interruptions.py)
require all twelve combinations of pickup or return, Clear ordering and
inspection choice. The loaded controls distinguish A1 followed by a
refill stop at 6.9 µL from a full A1–D1 run ending at 19.6 µL. These are
modeled values from starts of 7 and 20 µL. A reopened plan with the
same identifier and unknown volume must send zero dispense commands.

## Results

All 1,135 Windows cases passed with no skips. This covers 62 combined
rack and restart controls, 351 Water and session checks, and 722
application checks. Three external controls initially stopped at setup.
The reliability helper assumed a different fixture signature. Running
the original test bodies with the HIL four-replicate launcher resolved
that mismatch. The total counts only the final runs.

Both complete recordings replayed independently, including the archived
LC-001 geometry. The 54-journal audit found two verified simulated
restorations, 23 interrupted or invalid services held without restoration,
seven permission fixtures and 22 lifecycle cases. After a Windows child
exited inside a pipe write, a second worker could not reuse its permission
and a recovery-only owner could not take over.

All 713 firmware tests passed. The Production binary matched the ELF and
differed from the previous binary in four timestamp bytes. The 130 Qt
chart deprecation warnings and three compiler warnings remain.

## Rollback

Before any rollback, preserve unresolved records and follow the rack
procedure. Revert the HIL-10D.2 checks with their matching Production
binary, then `0c3fad46`, `9eb0809f` and `2e22b0b4` in that order to
return to `bcf288c7`. No Pi or installed helper change is involved.
