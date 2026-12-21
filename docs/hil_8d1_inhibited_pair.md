# HIL-8D.1 | Two inhibited service checks under one owner

**Admission is closed on the integration branch.** See the
[HIL-8D.2f read-only check](#hil-8d2f-read-only-watchdog-check),
[HIL-8D.2e candidate review](#hil-8d2e-candidate-and-guarded-verification),
[HIL-8D.2d firmware integration](#hil-8d2d-firmware-integration),
[HIL-8D.2c startup checks](#hil-8d2c-startup-and-watchdog-checks) and
[HIL-8D.2a observer preflight](#hil-8d2a-observer-preflight). This change connects
the [HIL-8A design](hil_8a_sessions.md) to the existing timed Windows supervisor
and detached Pi owner. The operator would approve one fixed plan after
preflight and stay at the machine through recovery. There is no prompt or
download between the two suites. The existing single-action procedures and
[simulation](hil_8c_session_review.md) remain separate.

## What the pilot would do

1. Establish verified released state, clean published candidate, fixed
   development data binding, exclusive LC-001 access, a pinned recovery
   image and a fresh operator grant. Keep both drives inhibited throughout,
   both sensors and the CP2102 connected, sole Octopus on USB 3-1, the
   fixture stationary, ambient, clear, empty and safe for reset and venting.
   Stay within reach of the E-stop. No app, updater or serial viewer may run.
2. Start a read-only Pi debug reader. Verify the watchdog option during
   the release readback, then install one exact Pressure v3
   candidate, wait for the idle queue and check SAFE 30/30, live build and
   retained boot. Run the four existing passive checks in order. They measure
   sample timing and ambient pressure, verify driver configuration and
   confirm the expected rejection of unsupported selector 1049.
3. Require a fresh SAFE witness on the same boot, complete shutdown,
   drain and six complete recorder generations. Close the reader. Replay
   the raw results on the Pi. A timing review, missing evidence or either
   ambient reading outside 1,638 +/- 44 counts stops the sequence.
4. Open a new reader on the same adapter. Spend one journaled permission
   for one 200 ms application reset. Verify a new idle SAFE, then repeat
   the full suite, witness and drain. There is no home, dispensing, recipe
   editing, warm continuation or retry.
5. Close once through the existing release workflow. Require the exact
   v1.3.1 image, predecessor readback, SAFE 30/30, verified durable state,
   unchanged protected resources, normal access and no remaining processes.
   Windows independently checks final status and replays both raw streams.

This is a boundary demonstration. Physical clearance and inhibited motor
power depend on the attending operator. The software cannot sense them
from SAFE. The demonstration earns no C01 or M9D qualification credit.

## Ownership and evidence

The [timed runner](../tools/run_timed_safe_pilot.py) selects a single
candidate. The [PowerShell wrapper](../tools/run_pi_development_firmware.ps1)
passes the initial released state with the passive suite UUID. The
[supervisor](../tools/pi_development_firmware.py) and Pi independently
check the [closed plan](../tools/hil_pilot_contract.py), release, fixture
scope and distinct fresh confirmation. The owner stores a grant digest.
No confirmation or reusable permit goes in the pair evidence.

The [Pi adapter](../tools/qualification/hil/inhibited.py) uses the same
machine lock, flash requests, close signal and Pi boot clock as the
one-action pilot. The existing three-second heartbeat now also timestamps
`inhibited_contact_v1` for this path. The separate `inhibited_work_v1` table
admits only item 1, reset and item 2 in order. Each spends a separate
permission bound to the parent, journal, predecessor, worker and deadline.
The reset permission stays with the owner. It is consumed before GPIO
and checked again under the transaction lock. BOOT stays disabled.
The standalone reset helper and the DFU permit have no new authority.

A bounded CP2102 reader runs locally on the Pi per boot, before the
download or reset. Each has a 15 s startup deadline, 1,000 s lifetime,
1 MiB input limit, 1,024 byte line limit and an owned shutdown. Windows
never starts a competing reader. The [service child](../tools/qualification/production_service.py)
uses the existing UART frames and analyzers. Retain each item's original
service report, SAFE files, recorder and diagnostics under the external
transaction. The journal and roundtrip link the child evidence and reset.
[Replay](../tools/qualification/hil/inhibited_evidence.py) checks original
bytes, ordered run IDs, handshakes, pressure, timing, startup and restoration.
A skipped child remains skipped. A restored failed test remains failed.

The 2,700 s limit includes 600 s for recovery. Admission budgets 390 s
each for installation and restart and 570 s per service item. These
allow for a 300 s SAFE process, 30 s validation, up to 180 s for the
service child and additional checks and shutdown. The complete 1,920 s
work allowance leaves 180 s for setup and overhead. The owner checks
the remaining suffix before each slot. These are conservative admission
limits. No physical duration or time saving has been measured.

## M9C.5 integration review

The HIL branch integrated [M9C.5](m9c5_main_stack.md) at `d54e4bd3`
with HIL-8D.1 at `0ddd2018`. All four fresh Debug images match the
M9C.5 binaries after accounting for their build timestamps. The linked
main stack is 2,048 bytes and the C heap ceiling is `0x2001f800`.
The smallest modeled margin is 192 bytes. Actual main stack and C heap
peaks remain unmeasured. FreeRTOS task watermarks cannot fill that gap.

| Integrated build | Embedded stamp | SHA-256 |
| --- | --- | --- |
| Production | Dec 20 2026 14:09:41 | `75d2cef78ec53b61c348582fa4d11ab3c8ae9c890ce37d17b4545e627971f828` |
| Pressure v3 | Dec 20 2026 14:09:52 | `fe1853709d5446168c7cc971f924eb096fccabffb8320e418ab81f6a2f3bf450` |
| PressureLimitRefuel | Dec 20 2026 14:10:03 | `0b8e3c5743f5310dc962fa72ce60473064b4dc85620496bba4e97592990baf99` |
| PressureLimitPrint | Dec 20 2026 14:10:14 | `da9b77d77d24234349703a855a352f424db190226748aa465c3db3ca287ce097` |

Each gate passed 615 host tests. The integrated ELFs, maps, binaries
and logs are under `C:\Users\conar\LabCraft-verification\HIL-M9C5-0ddd2018-d54e4bd3`.
Only Production is tracked here. The original HIL-8D.1 results below
describe the pre-merge build. Reverting the integration with the HIL
parent would restore the undersized stack. Keep that image off the bench.

## HIL-8D.2e candidate and guarded verification

The v2 and v3 plans use only the HIL-8D.2d Pressure v3 image from `ec1986d7`.
The original pair and its failed result remain historical. General pilots
and standalone service cannot use either image. The integration branch
tracks Production and leaves the parent pin empty.

| Offline evidence | SHA-256 |
| --- | --- |
| Pressure v3, `Dec 20 2026 19:05:21` | `27a1ea7689bae197589112429aa39faaa718d27e3d7d5a0f4ec118ea49e13e25` |
| HIL-8D.2e Production, `Dec 20 2026 19:12:09` | `75a113c553a4fed9c34101e0631bab12b3ae67d57f72c3df5f4c48618acd7913` |
| Reviewed [Pi helper](../tools/lc001_bench.py) | `c117c67b8b1defb2e55dad28d98ced60dde221ab10812241bf29bb73ff5dbf0f` |
| Prior helper on the previous bench revision | `f507bf77ae6b1466595110af8b67df130072b423d586cac17c3b99ef999651f4` |

The HIL-8D.2e Production rebuild passed all 643 host tests and differs from
`ec1986d7` only by its build timestamp. See external verification
`HIL-8D2e-ec1986d7`. Keep the staged branch `codex/hil-8d2e-inhibited-bench`
separate. Its first commit changes only the tracked binary. Require a
matching source tree, exact image and stamp, a closed local preview and
owner review. A separate admission commit may change only
`INHIBITED_PARENT` to that reviewed staging commit. Never merge either
bench commit back into HIL.

### Host preparation

Use the [attended procedure](pi_development_workflow_plan.md#inhibited-pair-on-lc-001).
With explicit approval, publish just the reviewed bench branch and
run Status, Sync and Validate. Separately authorize the helper replacement.
On an idle, released LC-001, verify the existing helper, retain the
previous bytes with their matching revision, and install the exact
Git blob as directed in [bench mode](pi_development_workflow_plan.md#lc-001-bench-mode).
Refuse a different machine, an outstanding session or reservation,
changed helper or release, or an occupied device. Leave the production
checkout, udev rules and service untouched. Verify the installed hash,
root ownership and mode 0644. Require a successful lock trial with the
exact revision and one CP2102, verified release and normal access after
exit. A rehearsal with admission closed requires a new trial on the
admitted commit. Roll back the helper only while idle outside custody,
with its matching revision. Preserve any original refusal.

## HIL-8D.2f read-only watchdog check

**Offline implementation. LC-001's option bytes are still unknown.**
The v3 plan adds this check to the first installation. A Pi host lock
trial and SAFE result 1042 cannot establish how the board starts its
watchdog. The earlier bench commit `a00d0191` lacks this check. Keep it
closed. Stage the same reviewed Pressure v3 bytes over this implementation
on a new bench branch before considering a separate parent pin. A fresh
[attended grant](pi_development_workflow_plan.md#inhibited-pair-on-lc-001)
must cover the read and both suites. Old grants and plan versions fail.

### Watchdog option before physical use

1. During the existing wired ROM visit, first identify LC-001 and verify
   the full installed v1.3.1 predecessor. The pair's first download permit
   is bound to this session and cannot be spent twice. There is no standalone
   read command, additional reset, second bootloader visit or new MCU code.
2. List descriptors with the pinned [DFU helper](../tools/lc001_restore_dfu.py).
   Require a unique STM32 ROM, USB 3-1, the same device number, serial
   descriptor, revision, 512 KiB flash layout and 16-byte option alternate.
   The [published F446 example](https://sourceforge.net/p/dfu-util/tickets/187/)
   supplies the expected layout for simulation. Its serial string is common
   across boards. The operator must still verify the sole board and wiring.
   A different descriptor on LC-001 stops the run for review.
3. [ST AN3156 section 4.1](https://www.st.com/resource/en/application_note/an3156-usb-dfu-protocol-used-in-the-stm32-bootloader-stmicroelectronics.pdf#page=10)
   requires the entire option block. Make two uploads with fixed arguments
   `-a 1 -s 0x1FFFC000:16 -U` into separate temporary files.
   Bound each tool invocation to five seconds. Neither the grant nor the
   command line can select an address or issue an option write, erase,
   unprotect or leave operation. A failed read ends the check without retry.
4. Require two exact, identical 16-byte results.
   [ST RM0390 tables 8 and 9](https://www.st.com/resource/zh/reference_manual/DM00135183.pdf#page=73)
   place USER first, then RDP. Require bit 5 set for software start,
   bit 4 clear and RDP `0xAA` consistent with the flash readback. Preserve
   other bytes without assuming a complement layout. A software-start
   result alone cannot establish that firmware actually armed the watchdog.
   The startup, four-task liveness and retained-history checks still apply.
5. Check the session, Pi boot, live attendance, original grant, reviewed
   images, closure flag and recovery reserve before each operation and
   at download admission. The Pi records both raw blocks, SHA-256, mode,
   descriptors, device number, time and binding in `lc001_watchdog_v1`.
   The stage records `rom_identity.watchdog_option` on success and
   `watchdog_attempt` on failure when available. The Pi and Windows
   recompute the mode and check the installation time window. The Pi
   also checks the journal against that receipt between steps.

A failed check never admits the candidate or an application reset.
With verified target custody, the existing owner still attempts one
v1.3.1 restoration after checking its predecessor again. This can write
the release even if no candidate bytes were sent. Restoration never
requires the option check. A changed device or conflicting layout blocks
both downloads. Preserve the lock and failed journal for attended recovery.
An interrupted session without verified restoration cannot earn a pass.

The offline fixture in [test_inhibited_pair.py](../tests/test_inhibited_pair.py)
runs the real admission, owner and replay code with synthetic USB, GPIO
and serial data. It covers hardware start, protected, malformed or
inconsistent bytes, read interruption, grant loss, identity changes,
recovery and altered evidence. It cannot establish the physical board
setting, installed tool behavior or real reset timing. No physical run
or production qualification credit follows from this simulation.

The offline sweep over all 65,536 USER/RDP combinations accepted only
the 64 values matching the three checks above. The Production gate passed
643 host tests. Its 330,240-byte binary differs from HIL-8D.2e only at
the build stamp `Dec 20 2026 19:31:51`. The SHA-256 is
`5a25a6e5c226ac3b5599092e4eae6c24f666924d55cee7971d2331d652ec61fd`.
See external evidence `HIL-8D2f-99a9865a`. To roll back, revert the
HIL-8D.2f commit as a unit and leave admission closed.

## HIL-8D.2d firmware integration

This milestone applies the reviewed [M9C.6 watchdog changes](m9c6_watchdog_startup.md)
to HIL `5c598504`. From the reliability changes between `86abb93f` and
`f04a8a54`, HIL took only firmware source, host tests and documentation.
HIL retained the recorder, the 2,048-byte main stack and the v2 pair checks.
Only the locally rebuilt Debug Production binary is tracked.

- `1de606c7` starts the watchdog at arming and verifies both settings before
  acknowledging HELLO. It removes the old preflight software reset.
- `8081e065` keeps communications closed until the watchdog service task
  exists. If creation fails, startup cannot claim a healthy session.
- `f04a8a54` samples check-ins around a single clock reading. It retries
  on a change and treats tick zero as valid. Deadlines stay unchanged.

| Debug profile | Flash bytes | Linked RAM bytes | Embedded stamp | SHA-256 |
| --- | ---: | ---: | --- | --- |
| Production | 330,240 | 102,344 | Dec 20 2026 19:05:09 | `e0c5b0cfc662b4490c8201b48ce28fd527aeecfc561283335c39135c8ae5980f` |
| Pressure v3 | 343,504 | 104,072 | Dec 20 2026 19:05:21 | `27a1ea7689bae197589112429aa39faaa718d27e3d7d5a0f4ec118ea49e13e25` |
| PressureLimitRefuel | 340,552 | 102,792 | Dec 20 2026 19:05:33 | `51f24fa620e5e305d8d7e3060d2d08d79a762ca109146edace7c1242f603390b` |
| PressureLimitPrint | 340,536 | 102,792 | Dec 20 2026 19:05:45 | `7be3b686943b0946cf071d010da14b09c3a6ac6a2e82e074b1535e760607d905` |

All four builds passed the same 643 host tests. Each image matched its
linked ELF and, apart from its timestamp, the independent review image.
All 18 task budgets remained positive in the static estimates. The watchdog
task has an estimated 832 bytes left after context. The 146 independent
simulations reproduced the review, including 24 missed deadlines that
still stopped refresh. See `HIL-8D2d-M9C6-5c598504` in the external Windows
verification archive for the logs, maps, images and source hashes.

**Bench admission remains closed.** No new digest, stamp or parent was
authorized. The previous failed pair retains its verdict. Confirm the
board's software-start watchdog option and separately review the candidate
and [matching Pi helper](hil_8d2b_gpio_cleanup.md#before-another-bench-attempt)
before another attempt. The [v2 procedure](#hil-8d2c-startup-and-watchdog-checks)
still requires physical evidence. A passing pair cannot establish actual
watchdog expiry or worst-case scheduling.

For local rollback, revert the full integration commit including its
Production image. The prior firmware has the known watchdog defects.
Keep it off the bench.

## HIL-8D.2c startup and watchdog checks

**Offline only.** The integration branch keeps admission closed. The first
bench pair failed at the reset boundary and retains that verdict. Its
[GPIO cleanup review](hil_8d2b_gpio_cleanup.md) covers the separate failure
to restore ordinary host access. The updated policy requires a new review
of the integrated watchdog firmware, helper and Pressure image before use.

The old procedure expected the extra software restart seen after download.
The [updater](../FreeRTOS-interface/dfu_update.py) finishes with BOOT
disabled and a physical pulse. The second suite starts after the same
kind of pulse with no download. For the corrected firmware, the
[fixed plan](../tools/hil_pilot_contract.py) expects pin cause 2 for both.
The actual post-download cause on a corrected board remains unverified.
An unexpected result stops the session for review.

The Pi owner checks the original bytes before releasing each service
permission. Windows runs [the same checks](../tools/qualification/hil/inhibited_evidence.py)
independently on the returned evidence. HIL-8D.2c introduced the v2 plan. Historical receipts keep their original plan and verdict.
Use the matching historical revision to inspect them. Never relabel a
v1 receipt or reuse an old bench grant.

| Evidence | Required for the candidate |
| --- | --- |
| Prior release | Before installation, authenticate the released state against the preflight digest and the existing v1.3.1 SAFE report against the state. Retain both files as `baseline_evidence` for offline replay. |
| Installation | Require a later retained boot with room for one more increment. Correlate the startup report with the SAFE run and row 1041. |
| Between suites | Require exactly one additional boot, a new run ID, pin cause and no recovery. Keep the single spent reset permission. |
| Both closing checks | Require the entry boot and cause, no new startup report and a complete drain. |
| Row 1041 | Preserve the prior sticky flag, count and saved status on all four observations. At each entry, match the startup counters, status and retained flags. Reject new, missing, cleared or conflicting evidence. |
| Row 1042 | Require enabled and armed, four of four tasks live, no late task, no recovery boot, zero current status and zero current sticky events. Missing fields and wrong types fail. |

A historical status of 3 can coexist with a current status of 0. The prior
SAFE report records the state at the previous verification. An intervening
boot of the older firmware could have changed history before installation.
Stop on a discrepancy and keep the original evidence. Its timing or cause
cannot be inferred from the two readings alone.

A malformed baseline stops before the first installation request. A later
failure skips remaining work and retains the normal close and release
restoration requirements. The restored release follows its own original
SAFE rules. No new UART command, GPIO action, grant or flash is added.

The [offline regression tests](../tests/test_inhibited_pair.py) cover
both clean and nonzero history, invalid startup and watchdog records in
each slot, replay with recomputed digests, refusal before installation,
interruption and restoration. Row 1042 alone cannot prove the supervisor
task exists or establish the physical timeout. The independent firmware
review and inhibited hardware demonstration remain separate gates.

## HIL-8D.2 bench review

This historical staging review used the Pressure v3 bytes from `d2f8adf9`.
Do not stage that image for the v2 procedure. Keep the
default Production build on `codex/python-hil-framework`. The local bench
branch is `codex/hil-8d-inhibited-bench`. Its first commit changes only the
tracked binary. The preview shows `reviewed_image: true` and `admitted: false`
there. A separately approved second commit can change only the single
parent ID in [the contract](../tools/hil_pilot_contract.py) to the full
staging commit. That ID stays empty on the integration branch.
Windows and the Pi check parentage, the exact policy
delta and firmware sources. The image hash, embedded stamp, live build and
known v1.3.1 restoration identity must also match. Any later edit requires
a new review. Never merge the bench branch back into HIL.

The two services each run SAFE selectors 1054, 2210 and 2090, followed
by the expected rejection of 1049. Each starts after an idle SAFE and ends
with a same-boot SAFE. Keep the new digest out of the shared pressure
recorder list because that list also enables powered app tests. The pair
has its own permit and drain checks. The existing passive, 2104 and app
grants do not cover the new image.

### Reset review

- [CrashLog](../firmware/Core/Src/CrashLog.c) increments the retained
  counter once per early boot. The [classifier](../firmware/Core/Src/CrashLogCodec.c)
  prioritizes watchdog and software causes over pin. The startup report
  uses cause 3 for software and 2 for pin. Its `reset_flags` field is
  crash-log metadata. Do not interpret it as raw reset register bits.
- The prior HIL-6E.3d.2 passive installation at `fd395a83` reported
  software recovery on boot 160 with the watchdog armed. The v1 plan
  required software startup on installation. The v2 plan requires pin
  startup on both entries. The
  [generic SAFE policy](../firmware/Core/Src/CrashWatchdogSelfTestPolicy.cpp)
  also permits a skipped watchdog. The paired service rejects that outcome.
- Require one new boot, no recovery boot and matching
  pin cause in the startup report and result 1041. The
  [boot code](../firmware/Core/Src/main.c) can request another software
  reset if [watchdog initialization](../firmware/Core/Src/WatchdogSupervisor.c)
  finds sticky status. A prior installation ended with a software reset.
  That does not establish the outcome of a reset without a download.
  A double increment, software cause at the boundary, missing report or
  fault stops item 2. Preserve both reports for review. Never retry or
  silently accept an alternative signature.
- Follow the [attended procedure](pi_development_workflow_plan.md#inhibited-pair-on-lc-001).
  Confirm real GPIO, observer permissions and costs, heartbeat delivery,
  pressure and reset identity during a separately authorized inhibited
  demonstration. Keep powered batches, C02 and M9D outside this scope.

The HIL-8D.2 Production rebuild passed 615 host tests. Its 330,352 bytes
differ from the M9C.5 integration only in four timestamp digits. The new
SHA-256 is `e023b8c756cbceb6d07cb2eab4ab08912d296297e0a244bf226ce684ccdd4267`.
The integrated Pressure image remains byte-for-byte unchanged.
Evidence is external under `C:\Users\conar\LabCraft-verification\HIL-8D2-d2f8adf9`.

HIL-8D.2 tests cover source and policy changes, release substitution,
wrong image and stamp, grant mixing, a skipped watchdog and contradictory
reset evidence. The original tests still cover cancellation, observer
loss and failed recovery. Local builds and simulated handoffs establish
neither real reset behavior nor elapsed time savings. To withdraw the
candidate keep the bench branch unpublished and use the integration
branch with the parent pin empty. Reverting the HIL-8D.2 integration commit
also removes these checks and restores the M9C.5 Production build.

## HIL-8D.2a observer preflight

The first LC-001 attempt on `2f4d32d5` stopped before opening the debug
port. Session `25533b19-3ce9-4f74-9256-ddc5cdcd78f8` closed with zero
requests, firmware transitions or resets. Both items were skipped.
The original v1.3.1 record stayed at revision 724 and normal access
returned. Preserve that failed attempt under
`C:\Users\conar\LabCraft-verification\HIL-8D2-2f4d32d5\review-25533b19-3ce9-4f74-9256-ddc5cdcd78f8`.
The original reader saved a generic refusal. A subsequent comparison
reproduced 657 file descriptor warnings with the bench group. Both
ordinary-user scans were silent. All three scans returned 1, so that
exit code alone cannot establish exclusive access.

The [shared inventory](../tools/hil_debug_adapter.py) runs the reader's
isolated Python with the bench group and no new privileges. It verifies
one CP2102, the matching character device and read permission. The owner
runs only `/usr/bin/sudo -n /usr/bin/fuser` with that validated tty path
for this check. The unused-device result must be exit 1 and two empty
streams. Repeat discovery and require the same node and device number.
The lock trial performs these steps under custody without opening a tty.
Its receipt binds the adapter to the exact checked-out revision.

At each live start, repeat the check and compare the adapter again in
the unprivileged reader before opening it read-only. Keep its file lock
and descriptor checks. Before installation or reset, require the owner
to see exactly that reader PID and the device label. A warning, timeout,
wrong PID or competing holder stops the run. The reader never invokes
sudo. No changes to sudo policy or the installed bench helper are needed
by the code. Actual availability of the fixed query needs Pi verification.
Windows checks both capture records against the trial during replay.
The header identifies the device node and number. It cannot distinguish
a physical replacement that reuses both. Keep the wiring unchanged.

A failed session with no requests, stages or firmware transitions can
report the existing released state as unchanged after rechecking the
evidence files, protected resources and processes. Windows also checks
the transaction, bench exit and independent final status. This never
earns a new SAFE result. A failure after installation still requires
the original owner's verified restoration. See the
[operating procedure](pi_development_workflow_plan.md#inhibited-pair-on-lc-001).

Use `codex/hil-8d2a-inhibited-bench` for a new image-only stage over
the corrected integration. Keep `codex/hil-8d-inhibited-bench` as history.
The same parent review, separate publication approval and fresh grant
apply. Withdraw by leaving admission closed or reverting this integration
commit with its Production binary. Do not rerun the old bench revision.

The [probe tests](../tests/test_hil_debug_adapter.py) and
[paired simulations](../tests/test_inhibited_pair.py) cover identity,
owner custody, competing readers, interrupted setup, reset refusal,
recovery and replay. The combined gate passed 615 host tests with three
existing compiler warnings. The 330,352 byte Production image differs
from `28b57c78` only in four timestamp digits. Its SHA-256 is
`10c57043671a62855b82dee724bee61175dd280c419fe65933cfef2c38fadcb1`.
Pressure v3 remains unchanged. Local evidence is under
`C:\Users\conar\LabCraft-verification\HIL-8D2a-28b57c78`. Physical
capture, the reset signature and elapsed savings remain unverified.

## HIL-8D.1 verification and rollback

The [offline integration tests](../tests/test_inhibited_pair.py) exercise
the embedded worker, temporary SQLite store, simulated DFU/GPIO and serial
peers, deadlines, cancellation after reset consumption, failure recovery
and independent Windows replay. The required combined Debug build passed
615 host tests with three existing compiler warnings. The 330,352 byte
Production image differs from `c6183703` only in three build timestamp
digits. The linked RAM reservation remains 101,320 bytes. Evidence is
external at `C:\Users\conar\LabCraft-verification\HIL-8D1-c6183703`.

After an interrupted session use status and close on the original
transaction. No reconnect may repeat a command. An unresolved target,
cleanup or restoration keeps both applications blocked. Follow the
[recovery procedure](pi_development_workflow_plan.md#pi-session-ownership-expiry-and-reconnect).
Preserve the journal and evidence. Revert the HIL-8D.1 commit including
its matching artifact to withdraw the adapter. Offline work requires
no printer rollback.
