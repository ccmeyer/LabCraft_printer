# R2 · Recovery across application launches

Scope is the coordinated reliability application and controller. This is an
offline review of blocks affecting startup, ordinary motion and printing.
It covers the existing plate policy without changing it. A message in a log
is not by itself a lock. Start by identifying which state is still blocking
work, even if several symptoms arrived together.

## Recovery order

1. Stop and keep clear. If the head or gripper may be seated in the rack,
   resolve physical clearance first. Never use Home to pull it out. Follow
   the approved machine procedure or call support.
2. Preserve the original experiment, machine folder and diagnostic evidence.
   If delivery verification is pending, keep the app and plate open. Emergency
   stops and disconnect remain available. Resolve any startup or communication
   failure and wait for current status from the correct controller.
3. Complete any required Clear. For a retained regulator fault, confirm
   **Rehome Regulators** separately when safe. This does not confirm the rack.
4. If prompted, use **Review Rack** and then **Home**. A gantry fault also
   requiring Home can use the same inspected full Home after its Clear.
   If **Contents unverified** appears, deliberately return the loaded head
   to its verified original slot. This includes a matching ID after restart.
   Check stock, volume and locations before reconfirming the rack.
5. Check **Recovery and History** for the original plate before deciding
   whether to continue. Machine recovery never authorizes a dispense count.

## What survives

| State and scope | What survives restart | Supported exit and limits |
| --- | --- | --- |
| [Interrupted rack transfer](rack_transfer_recovery.md), machine | The external machine metadata file `rack-transfer.pending` names a transfer, session, head and slot. Neither the original liquid nor the operator decision can be recovered from that file. | Review physical location and clearance again. Verify the full Home. A loaded head without its original live assignment requires a separate original-slot return. An unreadable, replaced or inconsistent record, missing verified geometry or uncertain grip requires support if the original evidence cannot be restored. |
| [Regulator interlock](print_recovery.md#when-a-regulator-stops), controller | The MCU can report an existing fault to a newly launched app. Its retained RAM can survive controller reset. Retention through total power loss is not guaranteed. | Inspect the fault, confirm Clear and then Rehome Regulators with compatible firmware. Sensor and motion checks must pass. Full Home follows. Persistent failure, incompatible recovery firmware or an unresolved physical cause requires service. |
| Gantry failure, failed Home, interrupted vacuum, controller and connection | A new host process has no valid Home. A live controller can still require cancellation or a fresh reference after reconnect. The host XY recovery state itself is not a disk record. | Confirm Clear as prompted, then successful full Home. Interrupted vented travel needs a fresh refuel reference even after Clear. The full Home includes both regulators. No automatic pressure or print restart. Check [firmware command admission](../firmware/Core/Src/Orchestrator.cpp) and [host interlocks](../FreeRTOS-interface/Machine_FreeRTOS.py). |
| Pause, uncertain Clear, command timeouts, interrupted parking, application session | Host queue controls are in memory. Pending device work, faults, an active plate or a rack record may remain. A reset report is diagnostic history. | Deliberate Resume only for a still-valid Pause. Resolve a failed Clear by a new confirmed Clear or synchronized reconnect as directed. Re-establish position before moving. No blind replay of the queued tail. |
| [Dispense evidence and execution state](print_recovery.md#review-an-interrupted-plate), specific experiment | Plan, progress, checkpoint, review history and disputes remain in the experiment folder. Later verification of a held observation relies on live evidence that cannot be reconstructed by relaunching. | Inspect the original plate. Approve only when offered with intact evidence. A missing ACTIVE checkpoint, uncertain count or conflict can prevent continuing this plate. Keep the original. Completed and aborted plans cannot print again. These are not machine-wide locks. No override or change to plate policy here. |
| Calibration and editable copies, specific experiment | Saved plan, progress and applied calibration boundaries survive. A live measurement or pending callback is not proof that a calibration was applied. | Reopen the correct experiment and verify history and current context. Use the supported refresh or recovery action where offered. Never replace an interrupted execution with an editable copy to release the original plate. |
| [Configuration transaction](../FreeRTOS-interface/MachineDataTransactions.py), machine or saved target | Journal, backup, history and target verification survive. A failed live install can require a restart. | Startup reconciles a verifiable pending transaction. Changed targets require normal guarded verification. Inconsistent history, damaged backups or unknown live contents require support. Do not overwrite configuration or disable authorization. |
| [Bootstrap](../FreeRTOS-interface/MachineDataBootstrap.py), migration, [update or rollback](machine_data_update_and_rollback_runbook.md), installation | Active machine identity, receipts, migration and update journals can prevent launch. A writer lock may also be held by another process. | Close the legitimate competing application normally. Use supported startup recovery or the runbook for the exact state. Unknown ownership, identity mismatch or unresolved transaction needs service. Do not delete locks, switch stores or hand-edit records. |

## Storage defect and verification

The previous rack writer created the final file before writing the payload.
A creation or sync error could leave an empty in-memory hold even with no
file, or an unusable record after restart. A second writer hitting an existing
record also lost access to its contents in that process.

The corrected path stages a unique same-directory file before publication.
It flushes and syncs complete data, installs it exclusively by Windows
rename or POSIX hard link, and syncs the directory on POSIX before sending.
The existing final name and payload are unchanged. No-overwrite publication
is required. An orphan staging file alone never authorizes transmission.
On failure the app distinguishes an absent final name from an existing or
unreadable record. A confirmed pre-send refusal needs a deliberate new
request after storage recovers. Existing evidence is never overwritten.
If removal or final directory sync fails, stop and verify storage and the
physical state. Keep the original folder for support.

Evidence comes from Windows tests using disposable machine data, fake serial,
Qt and simulated positions. See [rack tests](../tests/test_rack_transfers.py),
[storage failures](../tests/test_rack_hold_storage.py),
[retained faults](../tests/test_regulator_motion_recovery.py),
[interrupted plates](../tests/test_execution_recovery_workflow.py),
[reader and process boundaries](../tests/test_recovery_reader_boundaries.py),
[configuration](../tests/test_machine_data_transactions.py) and
[bootstrap](../tests/test_machine_data_bootstrap_recovery.py).
The tests cannot prove actual grip, manual extraction, controller scheduling,
power-loss durability on a specific filesystem or recovery of a damaged
machine store. No physical qualification or change to machine-data policy.

Rollback requires resolving any outstanding physical uncertainty first.
Preserve original records. Revert the storage correction before R1 if both
are withdrawn. Do not run an older app to bypass a pending record.
