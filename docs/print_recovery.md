# Print recovery and pause behavior

For a pickup or return interruption, first check [rack recovery](rack_transfer_recovery.md).

Mid-run recalibration preserves earlier per-well estimates in a version 2
execution plan. Read the [review and recovery procedure](tmc2208_production_reliability_plan.md#2b--record-and-apply-mid-run-recalibration-at-confirmed-well-boundaries)
before changing calibration on a stopped pass. Updates and rollback from
this build require readers that preserve `execution_plan_boundaries_v2`,
`execution_dispense_results_v2`, `execution_dispense_recovery_v3` and
`execution_dispense_observations_v4`.

Physical **Print Array** requires matching firmware and a finalized experiment
with a durable execution checkpoint. The app waits for both valve timers to
complete every requested pair before crediting a well and planning the next.
If a run stops, the [dispense result](tmc2208_production_reliability_plan.md#5--preserve-partial-pulse-counts-and-distinguish-cancellation-from-success)
can show separate print and refuel counts and an unverified start. Those
counts cannot establish liquid volume. Preserve the original experiment and
its checkpoint. Do not repeat an uncertain well or edit the saved counts.
Recover the machine separately from deciding what remains on the plate.

## Review an interrupted plate

Keep the original experiment open while verification is pending.
In **Experiment Design**, select the original experiment and open
**Recovery and History…**. You can inspect the saved plate even while
disconnected. Check the plan ID and revision. Filter the table by status
or select **Flagged suspect**. Counts refer to a specific well and stock.

When a saved dispense blocks printing, check the well and stock in the
message. Earlier credits remain saved. **No verified terminal result**
means the app cannot establish the outcome. **Conflicting dispense results**
means the saved reports disagree. In either case, keep the plate on hold.
Only use **Review interrupted dispense** when the app offers it for a
verified count. Opening the review leaves the saved progress unchanged.

| What you see | What to do |
| --- | --- |
| Complete | Leave that target alone. Earlier pulses retain the volume estimate from their original calibration. |
| Remaining | Check **Outstanding** and the head and calibration. Loading a saved run does not start printing. |
| Awaiting review | Inspect **Commands and calibrations**. **If approved, left** shows the remainder at the current calibration. The **Saved** count can include an interrupted write that is still awaiting approval. |
| Uncertain | Keep the plate on hold. A missing result, an incomplete valve pair or inconsistent records can make the remaining count unknown. Preserve the original folder for investigation. |
| Flagged suspect | The recorded count is retained. Check whether the plate is usable. The app never schedules a replacement for suspect delivery. |

**Conflicting dispense results.** If the controller reports two different
outcomes for the same pending command, the app preserves both observations.
For example, 10 pairs followed by six leaves the delivered count unknown.
Neither count is credited. The app blocks approval and further printing on
that run. A success reported before command retirement also stays on hold
until the controller confirms it. Restarting, reconnecting and clearing the
queue cannot settle a conflict. Keep the plate on hold, export the recovery
report and retain the complete original experiment folder for investigation.
Do not edit the checkpoint or repeat the well.

**Interrupted dispense with a saved count.** A second report can still
arrive after Clear. Follow the message on the main window or in Experiment
Design. Keep emergency controls available at all times.

| Message | What to do |
| --- | --- |
| Waiting for delivery verification | Keep the app and experiment open. Select **Cancel** if warned before exiting, starting a new experiment or replacing the loaded plate. Complete the usual machine recovery. If needed, use **Disconnect** and reconnect to the same controller on the same port without exiting. |
| Delivery review available | Open **Recovery and History…**. Complete machine and rack checks before deciding whether to approve the count. Approval never starts printing. |
| Delivery unresolved | Hold the plate. Preserve the entire original folder and incident records for investigation. Do not repeat the well, edit the checkpoint or guess the remaining count. |

The app needs a later acknowledged and completed non-dispensing command
during recovery or a verified shutdown and fresh synchronized session.
Clear or idle alone cannot release a count. Do not command extra work to
force verification. Disconnect and emergency procedures remain available.
If the app loses the live evidence before verification, a restart cannot
recover it. An invalid receipt or multiple result fields in one status
also prevent review. Investigate any failed evidence write, including
one from an earlier version. A single saved count cannot rule out an
unsaved dispute.

**Missing checkpoint.** An active plate with zero saved progress may already
have received liquid. If its checkpoint is missing, keep the plate on hold
and recover the complete original experiment folder. The app cannot suggest
a remaining count. An untouched prepared plate can still start normally.

**Interrupted connection.** Resume requires a synchronized connection with
no unconfirmed Clear or blocking fault. If Clear times out, retry Clear Queue
or reconnect and wait for confirmed idle status. Follow any required homing
or regulator recovery prompts. A reconnect during queued or active work can
require another handshake while the controller cancels the old work.
Restoring communication does not approve a well or repeat a dispense.
An idle report behind a command the controller has already acknowledged
cannot confirm Clear. Wait for confirmed retirement or follow the recovery
prompt if confirmation times out.

For multiple warnings or a restart, see [recovery order and persistent
blocks](persistent_recovery_audit.md).

If **Review Rack** is visible, follow the [interrupted rack transfer
procedure](rack_transfer_recovery.md). Confirm clearance and head
location before a deliberate Home. After an interrupted transfer and an
app restart, even a matching head ID cannot establish the remaining liquid.
If the gripper is loaded and **Contents unverified** appears, confirm a
separate return to the original empty slot. Verify assignments and volumes
before reconfirming slots. Clearing the queue cannot establish gripper occupancy.

For an active run, resolve any retained machine fault, reconnect as needed,
home the machine and wait for a verified idle queue. Return the head to the
rack and reopen the review. Select **Review interrupted dispense** if offered.
Match the physical plate, stock and head to the saved run. Accept only if
the timer counts are appropriate. Cancel if delivery is suspect. Six verified
pairs out of ten leave four at the same calibration. A new calibration can
change the remaining count while preserving the estimate for the first six.

For a clean saved run use **Load Experiment**. Check the head and apply any
required calibration before choosing to print from the main window. A
completed or aborted run is history only. **Create Editable Copy** always
starts a new design for a fresh plate and cannot resume the old one.

When you select **Resume Print**, check the stock and recorded progress in
**Resume Print Array**. The bar shows completed wells for the loaded stock
only. A partly printed well still counts as one remaining well. Only its
outstanding droplets count toward the remaining total. Choose **No** if the
summary looks wrong. This leaves the queue and progress unchanged. **Yes**
continues to the usual print checks.

Loading saved progress for continuation requires a fresh **Evaporation Plate
Dock Check**. Saved well counts cannot establish the plate position. Verify
that the evaporation plate is seated in the dock and its travel area is clear.
Choosing **No** leaves progress and the queue unchanged. The check remains
required until a confirmed print starts. An ordinary Stop After Well and
Resume in the same session does not add this check.

**Export report…** writes a separate JSON snapshot with revision history,
counts, pending commands, accepted reviews and calibration changes. Choose
a new file outside experiment folders. Windows uses a rename that refuses
an existing destination. Other platforms require a disk that supports hard links.
Keep the original experiment for recovery. The report cannot be loaded as
a checkpoint. See the [reconnect procedure](tmc2208_production_reliability_plan.md#6b--reconcile-experiment-progress-after-communication-loss-and-reconnect).

## Print-Array Pause and Queue-Clear Safety

**Move Error during Print Array startup** means the printer could not complete
the command sequence for the `pause` waypoint. This is a physical location.
If either approach is refused, the app stops the launch before enabling the
print profile or queuing a well. It preserves saved progress. The gripper may
already be closed and earlier moves may have started.

Keep clear until motion stops. Wait for a confirmed empty queue and resolve
any fault or pending Clear. Check the loaded head, gripper and plate, and
correct the reported positioning problem. If any approach motion was queued,
use **Home** once safe and wait for fresh position readings. Confirm the
evaporation plate is docked before deliberately starting or resuming the array.
The app does not automatically open the gripper, park, home or retry.

The full-height `Pause` button in the Connection group requests a pause
and holds new array commands. A completed well can still be saved while
paused. Ordinary `Resume` waits for fresh unpaused controller status and
the reader to finish processing pending data before releasing the next
well or final park. If the app cannot confirm that Pause was sent, the
printer may still be running. Check the connection and retry Pause.

During an active print array, `Finish Current Well and Stop` resumes only
through the frozen current-well boundary, clears confirmed look-ahead work,
and parks. The app saves a verified well before clearing later commands.
Resume if work remains. Finishing the last well completes the array.
`Keep Paused` is the safe default.

After ordinary `Resume`, a suspended tracked dispense can finish. If a
well finishes during Pause, the app still saves its verified count once.
Before moving to the next well or creating its intent, the app waits for
two fresh reports on the same connection. Both must show the completed
command with transport unpaused. One confirms an empty queue and the
other reports XYZ and both regulators active. Either can arrive first.
Missing or inconsistent feedback keeps the next well on hold. Do not
retry the print or assume that a Resume request proves pressure recovery.
The normal Pause, stop and recovery controls remain available.

When Resume finds an interrupted coordinated XY command already terminal at
its exact retained endpoint, firmware retires that command without waiting for
one-shot completion bits that may have been consumed during Pause. During an
immediate-pause safe stop, the Controller also watches only the narrower case
where fresh post-Resume X/Y telemetry proves the active XY command is at its
endpoint but its retirement frontier remains stalled for four seconds. That
guard reasserts Pause and requires Retry Safe Stop or confirmed abort; it never
clears the queue, parks, homes, or times ordinary motion and dispensing.

`Abort Array and Clear Queue` requires a second confirmation. It permanently
aborts the active experiment and the interrupted well may be uncertain. Every
application queue clear is classified and guarded by the Controller. An
automatic calibration cleanup cannot clear an active or uncertain experiment.
After a confirmed abort, the print-array control changes to disabled
`Experiment Aborted`; the terminal experiment cannot be resumed even when its
loaded reagent still has partial progress. Create or load a new experiment
before printing again. A completed terminal experiment is likewise
non-resumable and remains represented by a disabled completion control.

An ordinary queue clear is confirmed when one MCU status frame reports zero queued
commands, an unpaused transport, and matching current and retired command
numbers. The app uses the last completed command if the retired number is
absent. A status frame without queue depth leaves the clear pending until a
qualifying frame arrives or the existing confirmation window times out.
While a queue clear is pending or could not be confirmed, new print arrays and
printer-head transfers remain blocked. Keep the machine clear and use the
supported confirmed Clear Queue retry or motion-recovery workflow. If recovery
requires an MCU reset, follow the normal reset, inspection, dock-check, and
homing procedure before further motion.

After reconnecting, the desktop holds queued commands until it receives the
MCU status frame with queue depth, command counters and pause flags. Position
updates can arrive first. A retained gantry fault opens the recovery dialog
and cancels queued work. Use Clear Queue and then complete the required full
Home. A healthy, unpaused reconnect resumes queued work automatically.

### When a regulator stops

If the app reports a stopped print or refuel regulator, inspect the indicated
regulator and its switches. The recovery bar shows the failed phase and reason.
Keep the array stopped and review the interrupted well. Its volume may be
uncertain even when the preceding wells were recorded successfully.

During **pressure regulation**, the app explains whether the readings went
stale, pressure changed too little or moved the wrong way, or a recovery
limit was reached. Check both readings, the indicated syringe and the air
line. A response failure alone cannot tell you whether the sensor, drive,
valve or tubing is responsible. Save the controller log
before disconnecting. Its `[Pressure]` entry identifies the failed check,
channel and readings. See the [pressure response checks](tmc2208_production_reliability_plan.md#4--detect-ineffective-pressure-control-and-bound-regulator-recovery).

Refuel vacuum uses a lower sensor floor only during active vacuum control.
The print sensor keeps its normal limits. Clearing the queue, reconnecting,
shutdown or a regulator fault ends vacuum control. Check both readings and
the state of the syringe before restarting. Canceling a command does not
establish that the line is at ambient pressure.

1. Confirm **Clear Queue** to discard pending work. The controller must confirm
   the matching clear, an empty queue and a **paused** transport. Dispensing
   stays blocked.
2. Once both syringes can move and vent safely and everyone is clear, confirm
   **Rehome Regulators**. The controller checks both sensors before allowing
   motion. After both regulators home, the readings must settle near ambient
   pressure. A failed or interrupted attempt leaves the block in place.
   If the result is unconfirmed, reconnect with compatible firmware and
   follow the current recovery bar. Stop and arrange service if the check
   keeps failing or an overpressure fault remains active.
3. After verified homing, use **Home Machine** and review the interrupted
   well before deciding whether to restart. Recovery does not restart pressure
   control or printing. Reconnecting alone cannot clear a known fault. When
   you restart pressure control, verify the target readings before printing.

See the [regulator recovery protocol and verification plan](tmc2208_production_reliability_plan.md#3b--verify-regulator-motion-and-report-latched-homing-failures)
for version compatibility, reset behavior and bench checks.

On the LC-001 qualification fixture, a fault from an earlier boot can
survive flashing. Plain SAFE verifies firmware identity and its 30 checks
while the machine remains blocked. It grants no permission to move. For
the specific M4.5C retained print limit, use the separately authorized
[attended regulator recovery](pi_development_workflow_plan.md#retained-print-limit-recovery-on-lc-001).
No other fault or customer machine is covered by this fixture procedure.

### Pausing Printer Head Recovery

On the HIL firmware candidate, **Pause** during a vacuum transition
can leave the refuel syringe finishing one move that already started
with the vent open. Keep clear. The paused indicator alone cannot
confirm standstill or ambient pressure. If the initial home was canceled,
**Resume** can restart that home. Once the controller holds a partially
applied transition for clearing, **Resume** cannot replay it.

After an interrupted transition, wait for movement to stop and check
both pressure readings. Use **Clear Queue** and wait for confirmation.
After vented travel the controller also requires a new regulator home.
When both syringes can move and vent safely, select **Home Regulators**
and wait for success before requesting recovery again. For a regulator
fault, follow the recovery bar procedure above.

If you pause that new home, **Resume** can restart homing. **Clear Queue**
or disconnect cancels it. After cancellation, check the fixture and issue
a new home when safe. Reconnecting alone leaves the requirement in place.
See the [firmware review](hil_8e3b1_integration.md) for the scope of
the offline checks.
