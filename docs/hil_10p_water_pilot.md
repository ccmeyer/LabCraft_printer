# HIL-10P • One Water session on LC-001

**Local preparation.** The integration branch carries Production. The separate
bench stage changes only the binary to the exact D03 Pressure v5 recorder.
Both leave `D04_PARENT = None`. A preview, practice dialog or passing offline
test gives no authority to operate the machine.

## Review and preflight

1. Follow the [stage checks](hil_10o_water_stage.md). Compare the clean
   untagged stage with the integration commit and preview the four wells,
   controller build, helper digest and D03 receipt. Recompute the recipe
   from the checked-out sequence. Rehearsal always leaves admission closed.
2. With owner approval for that exact stage, the only permitted next commit
   on the bench branch changes `D04_PARENT` to its full parent SHA. No other
   pin may be set. Both hosts compare the Git objects, including the entire
   policy file with the one expected substitution. Use the resulting child
   commit as the candidate. Do not merge this branch into Production.
3. Obtain approval for bench publication and shared checkout use. The
   [helper installation](hil_10o_water_stage.md#bench-review) and lock
   trial need separate authorization. Verify the previous installed
   helper, preserve rollback and match the new file to the Git blob.
   Run Status, Sync, Validate and Pilot-Lock-Status on the exact revision
   with drives inhibited. Verify contention, CP2102, UART availability,
   original D03 journal on the same Pi boot, released digest and returned
   access. Stop on a mismatch. Keep the original D03 timing disposition.
4. Only after a successful preflight, obtain the fresh operator name, physical
   readiness and exact grant below. One 45-minute window includes a ten-minute
   recovery reserve. The timed supervisor rechecks host custody before starting.

> I confirm the D04 Water setup is ready and I am at the Pi screen. I authorize a read-only watchdog option check and one attended D04 Water pickup, 40-pair print with Pause and Resume, and return to slot 1 on LC-001

## After the HIL-10R refusal

On LC-001 the first Water launcher compared the v1.3.1 tag to the resolved
commit and stopped before the watchdog check. The HIL-10R.1 launcher and
post-stop inspection verify each identity separately against the approved
release and require the same artifact digest. Recovery still uses the commit.

The original D03 precedes the closed refusal `8f29ac81`. The second attempt
`9c1fffcc` timed out at the fixture dialog after installation and before
connection. The separate inspected recovery `0dd92a58` restored v1.3.1
and verified SAFE. Both attempts remain failed. Preflight and entry check
this exact sequence on the same Pi boot, including the failed reports,
inspection and recovery. Entry replays D03 against its original state.
The next attempt starts from the recovered release.

The third attempt `965ec53e` expired at the pre-installation dialog. No
device request or rack reservation occurred. A busy mount prevented normal
exit. The host-only recovery `26efcf4f` verified unchanged v1.3.1 and
restored access. HIL-10R.7 checks this cancellation and recovery as well.
Other intervening work, changed evidence or a reboot requires review.
A new attempt needs a new ID, an approved revision, successful preflight
and a fresh attended grant.

## Attended procedure

Use the [Water run sheet](hil_10h_water_run_sheet.md#what-to-confirm-at-the-pi)
and [loaded stop procedure](hil_10d1_loaded_stop.md). Confirm the sole Octopus
on USB 3-1, unchanged wiring, both sensors and CP2102, ambient pressure,
released switches, clear travel and safe venting and reset. Keep other apps,
viewers and updaters closed. Check the normal Water head in **slot 1**,
200 µL, empty gripper and empty shallow 384 plate in the saved orientation.
Use the owner's −2/+5 psi sensor limits. Confirm drive readiness and remain
at the unlocked Pi display through restoration, clear of travel with the
E-stop accessible. A host stop or lost link cannot stop already sent work.
Use the E-stop for unexpected operation, breached limits or failure to stop.

Use the timed supervisor with `--d04-candidate` set to the approved child,
a new run ID, an external output root, operator, original confirmation
and UTC expiry. **Send the combined chat grant only when ready at the Pi
and watch the screen immediately.** There is no separate setup dialog or
second launch confirmation. The first prompt follows the first gripper
opening. No retry runs automatically.

The workflow records setup from the grant, checks the watchdog option
twice, conditionally installs the recorder once and verifies entry SAFE.
The worker must match the confirmed setup to the prepared Water assignment
and hold the rack before connecting. A refused installation can still
require release recovery.

The three Pi observations have 29 seconds each. Confirm first Open
before pickup, secure possession clear of the rack before printing, and
return to slot 1 with an empty withdrawn gripper before shutdown.
Confirm only what is visible. No repeated grant or separate D05
installation is required. The Water profile uses 0.6/0.3 psi and 1300/3000 µs
at requested 20 Hz. A1, B1, C1 and D1 each receive ten commanded pairs.
Check Pause during B1, one Resume and four distinct saved credits. The
nominal 10 nL assignment belongs to this disposable experiment.

If clearance is uncertain, stop for Conary. Keep the hold and original
evidence. No automatic motion, retry, Home, release command, reset or flash
is permitted under that hold. Follow [rack recovery](rack_transfer_recovery.md).
The separate inspection after a supported stop can allow release recovery only.
Neither inspection nor successful restoration changes the print verdict.

## Evidence and rollback

The [Pi owner](../tools/qualification/hil/d04_monitored.py) records bounded
reads, callbacks, command writes, receipts, saved progress, history and all
four decisions. The first records chat readiness. The other three are
live Pi observations. Qt and the application parser run in a separate
process so they can release libraries on the protected mount. The owner
closes the display channel and waits for process exit on success or error
before the standard lock cleanup. Keep all existing verification and hold
rules if cleanup fails. After verified return and application shutdown, it checks
a closing SAFE and the CP2102 recording, then the outer pilot restores
v1.3.1 and verifies SAFE. The report carries the original stream and the
redacted request. A complete stream rejected at clearance is retained as
`rejected_recording` and cannot substitute for an accepted receipt.

[Windows replay](../tools/qualification/hil/d04_evidence.py) checks the
original grant digest, six UART observations, candidate, watchdog evidence,
operator decisions, application recording, service digest, released state
and SAFE bytes. The timed wrapper also checks the adapter, Pi boot and
UART against preflight and collects a fresh final Status. Preserve the
external `timing.json`, firmware report, original Pi journal and raw evidence.
A sealed timing review returns 2 and stays on review. A missing, inconsistent
or incomplete record cannot pass. Never retry a spent run ID.

D05 observes idle, busy, repeat, cancellation and refresh against isolated
history data. The report includes lookup and UI timing, stack and heap
observations and unobserved paths. These results cannot certify every task,
physical capture, delivered volume or pressure accuracy.

For local rollback keep the evidence, leave the bench revision unpinned
and revert the integration commit together with its Production artifact
to `3bfe8faa` for HIL-10R.7. No installed helper change is required.
