# HIL-8D.1 | Two inhibited service checks under one owner

**Offline implementation. Hardware admission is closed.** This change connects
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
2. Start a read-only Pi debug reader. Install one exact Pressure v3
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

## What remains before hardware

- Resolve and independently review the main stack reservation change on
  the integrated source. Rebuild and validate the exact candidate. The
  pair admission pin is empty. The old recorder and this milestone's
  Production binary cannot opt in. Enabling a reviewed image requires
  a separate code review, publication, preflight and fresh grant.
- Review the proposed reset signature. Require one new boot and matching
  pin cause in the startup report and result 1041. The
  [boot code](../firmware/Core/Src/main.c) can request another software
  reset if [watchdog initialization](../firmware/Core/Src/WatchdogSupervisor.c)
  finds sticky status. A prior installation ended with a software reset.
  That does not establish the outcome of a reset without a download.
  A double increment, software cause at the boundary, missing report or
  fault stops item 2. Preserve both reports for review. Never retry or
  silently accept an alternative signature.
- Confirm real GPIO, observer permissions and costs, heartbeat delivery,
  pressure and reset identity during a separately authorized inhibited
  demonstration. Keep powered batches, C02 and M9D outside this scope.

## Verification and rollback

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
