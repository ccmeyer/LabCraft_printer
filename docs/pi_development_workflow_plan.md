# Pi development contracts and qualification history

Use the [shared Pi guide](pi_development.md) for commands and [firmware recovery](pi_firmware.md)
for normal startup and close. For an interrupted transfer follow [rack recovery](rack_transfer_recovery.md).
Read only the profile or contract relevant to the change.

| Question | Section |
| --- | --- |
| How are code, environment and data separated? | [Call paths](#architecture-and-call-paths) and [isolation](#safety-and-isolation-invariants) |
| Who owns the device after interruption? | [Session and reconnect](#pi-session-ownership-expiry-and-reconnect) and [bench mode](#lc-001-bench-mode) |
| Which tests can share a grant? | [SAFE pilot](#multi-candidate-safe-pilot), [inhibited pair](#inhibited-pair-on-lc-001) and [profile limits](pi_profiles.md) |
| What does a specific transport or recording establish? | [Transport](#app-to-mcu-transport-qualification), [capture](#pressure-performance-capture) and [app pressure](#attended-app-pressure-checks) |
| How do I check a v5 record? | [Preparation](#pressure-v5-preparation), [C01](#c01-on-lc-001), [C02](#c02-on-lc-001) and [standalone apps](#standalone-pressure-v4-apps-on-lc-001) |
| What does the dry fixture cover? | [D01 and D02](#combined-d01-and-d02-on-lc-001) and [D03](#d03-dry-vacuum-hold-on-lc-001) |
| Where is the Water procedure? | [Rehearsal](#four-well-rehearsal-boundary) and [D04 operator procedure](hil_10p_water_pilot.md) |
| Why was the workflow built this way? | [Implementation history, validation and handoffs](pi_development_history.md) |

The records below describe specific revisions and fixtures. Keep their original
measurements and decisions. A prior grant or worked example cannot authorize
a new session. Update the procedure that owns a change without appending routine
task logs or recopying instructions here.

## Recovery and optimizer checks

For offline recovery checks, preserve the original experiment directory,
including any staged dispense conflict. Follow the
[checkpoint compatibility rules](execution_plan_v1.md) before reopening it
on a different revision. Restoring firmware or resetting the connection
cannot resolve uncertain well counts.

The opt-in realistic stock-optimizer qualification uses this same no-hardware
workflow. After exact-revision Status -> Sync -> Validate, run
`tools/benchmark_optimizer_async.py --suite all` with an explicit external
`--fixture-root` and unique external `--output`. [Optimizer qualification](application.md#optimizer-qualification) documents the fixture
manifest and selectors. Use bytecode-disabled execution and the shared
interpreter read-only. The harness supervises only its owned Qt child process,
records completed trials incrementally, and reports failed correctness,
input-coverage, or responsiveness gates as qualification blockers. Finish with
the wrapper offscreen smoke lane and final read-only Status, preserving
production/data/environment/firmware evidence and confirming process cleanup.
This lane adds no hardware authority and changes no wrapper binding or recovery
rules. Its exact-revision measurements and blockers are stored externally.

The bounded optimizer memory lane uses `tools/benchmark_optimizer_memory.py`
under the same validated no-hardware workflow. It retains one Qt application and
worker through repeated real/dense imports, recalculation, cancellation and
editor close/reopen cycles. The default campaign has two warm-up and six measured
rounds, a 30-minute limit, external OS memory sampling and an available-memory
floor of max(256 MiB, 10% of physical RAM). It does not tune GC or change optimizer
behavior. [Optimizer qualification](application.md#optimizer-qualification) specifies the growth-screen thresholds and their limits; a
stable bounded run does not prove absence of every memory leak. Evidence stays
outside worktrees, and completion requires owned-process cleanup and final
production/data/environment/firmware comparisons. No shared packages are added.

## Architecture and call paths

### Application development

```text
Windows tools/run_pi_development.ps1
  -> Windows repository Python
  -> tools/pi_development_workflow.py
  -> SSH to the Pi
  -> /home/labcraft/LabCraft_printer-dev at an exact commit
  -> /home/labcraft/LabCraft_printer/env/bin/python (read-only dependencies)
  -> development tools/run_development_app.py
  -> explicit LABCRAFT_MACHINE_DATA_ROOT and development mode
  -> development FreeRTOS-interface/App.py
  -> machine-data bootstrap
  -> ApplicationComposition.development_dependencies()
  -> Controller / Model / View
  -> SimulatedMachine for Slices 1-4
```

### Firmware development

```text
Windows wrapper
  -> local firmware unit tests and STM32CubeIDE build
  -> committed firmware/artifacts/LabCraft_firmware.bin
  -> exact Pi development commit and binary hash
  -> firmware/hil/flash_and_test.sh
  -> dfu_update.py
  -> STM32
  -> firmware self-test or qualification
  -> report downloaded and bound to commit plus binary hash
```

## Safety and isolation invariants

1. `/home/labcraft/LabCraft_printer` remains the protected released checkout.
   Development synchronization never switches its branch, moves its HEAD,
   changes its index, or writes tracked or untracked files into it.
2. `/home/labcraft/LabCraft_printer-dev` is the only persistent code worktree
   managed by this workflow. It uses a detached exact commit for qualification.
3. Windows remains the source of development commits. The Pi workflow does not
   create commits.
4. The shared production virtual environment is read-only. Development may
   execute its interpreter but may not install, remove, or update packages in
   it.
5. Reuse of the shared interpreter is allowed only when the production and
   development dependency declarations match and the environment passes its
   integrity checks.
6. Development launch always passes an explicit, validated external
   development machine-data root. It never falls back to production data or a
   checkout-local `local/` directory.
7. No-hardware development cannot construct or access serial, cameras, GPIO, the balance,
   physical motion, pressure hardware, firmware/DFU, or the application
   updater.
8. A dirty or ambiguous worktree is a stop condition. Automation never runs
   `git reset --hard`, `git clean`, or an automatic deletion to recover it.
9. Use the wrapper’s designated evidence roots. Keep session data and staging
   outside protected worktrees.

Keep mid-run calibration fixtures in the isolated development store. A
version 2 execution plan requires a compatible reader. Validate update and
rollback refusal in [isolated release tests](release_process.md) with the
development launcher’s updater block left in place.

A checkout cannot establish installed firmware. Flashing requires explicit
scope and prevalidated recovery. Use [the firmware procedure](pi_firmware.md).

## Firmware and qualification profiles

### Call path

```text
Windows development-firmware wrapper
  -> exact clean/pushed feature commit and tracked artifact
  -> external-evidence SSH supervisor
  -> clean/detached Pi development worktree at the exact commit
  -> development flash_and_test.sh with exact SAFE-only arguments
  -> DFU BOOT/RESET and exact development firmware artifact
  -> tools/run_selftest.py --profile SAFE
  -> strict SAFE report/gated-actuation validator
  -> prevalidated released tag and recovery artifact for this target
  -> second DFU flash and SAFE validation
  -> released-firmware postcondition and protected invariance
```

### LAB-83 timing and offline crash retest

The Windows `roundtrip.json` contains the historical post-preflight start time and a
new `timing` object that starts at Python entry. Each phase has a start offset,
duration in milliseconds and call outcome. A returned call can contain a failed
test verdict. PowerShell also prints its elapsed time through Python exit, which
includes report writing. The Windows transaction ID links the Pi report to the
host inventory. Lock wait, operator input, build and sync occur outside these
timers. The pilot must measure them before reporting end-to-end savings.

Each Pi stage records its artifact digest, raw collector path and digest, runner
exit, strict SAFE verdict, validation time and total stage duration.
`phase-clock.tsv` contains Linux uptime markers for DFU (including its reset),
serial-port readiness and the collector (including teardown). Resolution is 10 ms.
An incomplete phase has no duration. Phase durations nest inside the parent
transaction. Adding host and Pi totals would count the same work twice.

The first unexpected in-test reset writes `safe-report.json.reset.json` immediately,
even if serial communication subsequently fails. A HELLO-associated startup
report stays separate. The final raw report records the time from observing the
reset through its checkpoint write. The worker saves `stage.json` before the
next flash. In a linked roundtrip the host reports `fault_to_corrected_safe_ms`
only for a passing corrected candidate when both monotonic timestamps came from
the same Pi boot. This interval includes time spent diagnosing, editing, building
and waiting between the two observations. Raw evidence stays on the Pi with
hashes and decoded crash details in the Windows report.

The current roundtrip can take `-RetestOf <failed Windows roundtrip.json>`. It
requires captured evidence of a mid-test crash, the same printer identity and
verified released-state digest, and a distinct corrected commit and artifact.
Every ordinary preflight and final restoration still applies. A checkpoint alone
supports diagnosis when the final collector report is missing.

The offline test drives the production stage runner and strict validator with
simulated transport. One in-memory SAFE grant admits the failed A and corrected B,
then the fixture restores the release once. It also exercises refusal on loss of
custody, unverified outputs, expiry, revocation and exhaustion of the recovery
budget. The [capability checks](../tools/hil_safe_pilot.py) remain offline.

### Pi session ownership, expiry and reconnect

The protected firmware wrapper now runs its work in a detached Pi process.
The [Pi owner](../tools/pi_hil_session.py) holds an exclusive SQLite file lock at
`/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/hil-control/machine.lock`.
The lock is independent of the request's port, state path, evidence directory and
checkout. The revised production app, updater and attended hardware launcher take
compatible shared locks. For the app the guard runs before Qt startup, MVC
construction and any serial connection. The separate SQLite journal persists
across SSH disconnects, owner death and Pi reboot.

The current fixed roundtrip admits one candidate and reserves one close operation.
Its 900 s ceiling includes a 400 s recovery reserve. Both use the Pi boot clock,
which includes suspend. The owner rejects a candidate whose bounded stage cannot
fit before the reserve. Close or expiry stops new candidate admission, permits an
already issued bounded stage to settle, then runs verified rollback while time
remains. If the hard deadline cannot accommodate rollback, the journal keeps the
machine blocked for separately authorized recovery. The proposed 45-minute pilot
has its own duration and scope. The roundtrip ceiling confers no bench authority.

Windows writes the transaction ID to its external report before sending a mutation.
The Pi records each request ID and its binding before flash. A completed duplicate
returns the stored result. An interrupted request stays unresolved. A status lookup
or repeated close signal cannot dispatch a flash. The Pi stores lock acquisition time,
boot ID, expiry, and the start and completion times of each issued stage.

| Observation on reconnect | Action |
| --- | --- |
| `unknown` | Check the original report and target. There is no receipt proving execution. |
| `open` or `closing` with a `started` request | Inspect the original session with `-StatusOf`. The journal describes the last durable state. A disconnected owner may still be running. |
| `closed` | Inspect the original test verdict, final role and `final_evidence_verified`. A preflight refusal can also close without issuing a flash. |
| `recovery-required` or an abandoned open request | Re-establish custody. An explicitly authorized `Restore-Released` with the same printer UUID, configuration and pinned release can reconcile it. An uncertain restore is never replayed by reconnect or close. |
| `reconciled` | A separate verified release recovery settled the outstanding session. Its original test verdict and request records remain available. |

Before publishing a verified close, the worker checks the release artifact, source
commit, flash receipt, strict SAFE evidence, installed role, target identity, protected
worktrees and process inventory. Content-addressed copies of the tagged release and
candidate live in the external transaction directory. Keep that directory and the
control journal with their firmware-state history. Revert the tooling only after
verified closure or explicit recovery.

The offline tests kill the transport process during a simulated flash, kill a
separate owner process during candidate and recovery requests, exercise idle
expiry, and count each candidate and release dispatch.

### App-to-MCU transport qualification

`app_mcu_transport_v1` exercises the production desktop Controller, Machine,
SerialReader and Qt event loop through the wired command UART. The runner uses
the marked development store and initializes only the peripherals needed for
this suite. Its first two cases share one candidate flash and one session.

| Case | Live action | Required evidence |
| --- | --- | --- |
| `app_reconnect_queued_wait` (LAB-20) | Connect to the idle MCU, observe empty and healthy status, disconnect cleanly, and reconnect. Queue a 10 ms WAIT in the HELLO acknowledgment callback. | Exactly one WAIT on the wire after the first complete healthy status and a matching MCU retirement. |
| `app_clear_confirmation` (LAB-19) | After WAIT retires, invoke the Controller's confirmed Clear Queue action. | One matching CLEAR acknowledgment, one app confirmation inside a single unpaused, zero-depth status with matching current and retired counters, and completion in the Controller. |

The report records whether a depth-less status actually arrived before the first
healthy frame or between CLEAR acknowledgment and confirmation. A false value
means that ordering has offline coverage only. A retained gantry fault is
exercised offline. On the printer it stops this idle-fixture suite and preserves
the fault evidence. No physical fault induction is required.

**Running the suite.** Start with the [profile preview](pi_profiles.md#app-and-device-previews-by-profile). Publish the reviewed
untagged candidate to the development remote before requesting bench time.
Obtain one fresh attended grant for the exact candidate, both handshakes and
shutdowns, the WAIT, CLEAR, candidate and final SAFE checks, and released
restoration. The operator confirms that LC-001 is idle, depressurized and
motor-inhibited, shutdown and venting are safe, the envelope is clear and the
emergency stop is reachable. The Octopus must be the only STM32, on Pi USB
port 3-1 with BOOT/RESET and command UART wiring fixed. Use a fresh run UUID
and the actual UTC grant expiry (at most 45 minutes, with 10 reserved).

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --app-mcu-candidate $candidate --output-root $evidence --operator $operator --expires-utc $expiry --attended-confirmation "I authorize the attended app-to-MCU transport suite on idle LC-001" --execute
```

The Windows wrapper handles sync, validation, lock qualification, the Pi owner
and final status. The Pi binds a single-use child permit to the owner, exact
candidate, verified development firmware state and development store. The child
checks the lease on every UART write. Only the planned HELLO, GOODBYE,
10 ms WAIT and CLEAR frames are admitted in their respective phases.
The owner runs a collector-only SAFE check after the two cases to corroborate
build and MCU boot continuity, and restores the released image and normal access
at close. Inspect the original transaction on interruption using the documented
session status and recovery procedure.

**Evidence and future cases.** The standard qualification report includes both
named host checks. Its sibling `app-mcu.json` contains the ordered app events,
receive sequence numbers, source commit and firmware digest. The Windows
wrapper verifies the trace digest and re-evaluates the case assertions. The
Pi retains partial evidence on failure. To extend this suite, add a named
scenario and independent evidence check under `tools/qualification/`, register
the name in the manifest, and exercise it with a byte-level offline exchange in
`tests/test_app_mcu_suite.py`. Explicitly revise the session's allowed commands
and grant when a case introduces a new physical capability. The generic
qualification CLI can analyze saved results. Live execution uses the attended
wrapper above.

For app-to-MCU, passive Production, 2002 and 2104 sessions Windows flushes a heartbeat byte every 0.5 s on the same
SSH stream that delivered the worker. The Pi owner monitors that stream.
The bootstrap consumes exactly the announced source length, including when
the first heartbeat arrives in the same pipe read. Git, bench, DFU, SAFE and
app subprocesses receive EOF on standard input.
On EOF, invalid data, a read error or 3 s without an accepted read, the monitor requests
session closure. The owner retains custody for the release restore and SAFE
check. The Windows receipt records the number of heartbeat bytes flushed and
the longest local gap in `windows_attendance`. The Pi records bytes received
and maximum receive gap in `remote_roundtrip.attendance`, plus a loss reason,
UTC observation time and time since the last heartbeat when loss is detected.
Both receipts store a `gaps` list for intervals strictly over 1.5 s, with
duration, local elapsed time and monotonic observation time. Each Pi entry also
identifies the phase, bytes read and whether the read delivered a heartbeat or
detected loss. Compare elapsed intervals within each host. Their monotonic clocks
have different origins. A logged gap on a healthy read allows the session to continue.
The two counts cover different intervals. Use the original session's
`-StatusOf` journal to confirm closure and the recovery receipt to confirm the
installed release. Earlier receipts contain only the close flag.

In LC-001 transaction `9a591c14-b8a3-4046-8ecc-cf5a6255e331` the Production
image passed SAFE 30/30. The Pi remained on the same boot with 31.8 minutes
of work time available when it refused app admission. The journal recorded
a close request, followed by one verified `v1.3.1` restore and SAFE 30/30.
The old receipt cannot identify its trigger. On the original supervisor,
two ordinary test subprocesses each consumed seven live heartbeat bytes,
and a coalesced first heartbeat stayed in the bootstrap reader's buffer.
Offline regression tests exercise both cases and disconnect during candidate
verification. [Heartbeat tests](../tests/test_attended_pressure.py) Â· [Release recovery tests](../tests/test_app_mcu_suite.py)

#### Heartbeat margin on LC-001

The physical head-free session `5cb4c229-7357-44fd-a327-822b2f8d4aa7` passed
on December 4, 2026. Windows' longest flush interval was 0.515 s. The Pi logged
six receive gaps over 1.5 s in the candidate stage, five entirely within DFU.
The longest ended about 25.06 s into DFU, when the monitor read five bytes
after 2.857 s. The historical receipt measures neither SSH input availability
nor the time the monitor spent waiting to run.

The offline replay used the actual Windows sender, OpenSSH client and Pi
monitor function with a loopback SSH server and a socket pair in place of the
Pi's input descriptor. All three timestamps came from the same monotonic clock.
The unmodified and corrected supervisors each ran two 120-heartbeat controls,
one idle and one with a subprocess repeatedly writing 256 KiB of captured
output. Every control stayed below 0.517 s between monitor reads.
The table shows controlled delays. The final column describes the updated
supervisor. A separate process sampled input readiness during the replay.

| Injected condition | Interval at SSH receipt | Interval at monitor | Input evidence and verdict |
| --- | ---: | ---: | --- |
| Hold encrypted input in transit | 2.858 s | 2.858 s | Input still empty 2.827 s into the gap. Session continued. |
| Delay the monitor | At most 0.516 s | 2.858 s | Input already readable at least 2.284 s before the read. Session continued. |
| Hold input past deadline and delay the monitor | 3.353 s | 3.600 s | The original supervisor accepted the batch. The updated supervisor requested closure and credited zero late bytes. |

The three-second deadline runs from the preceding accepted read. The monitor
checks the time remaining before it waits and checks the clock again when a read
completes. If the OS suspends the monitor, it can request closure only once it
runs again. A separate offline session test delivered late bytes during candidate
verification and checked that the app suite was refused, release SAFE passed
30/30 and the bench lock was released.

For future attended sessions the waiting SSH parent samples the owner's input
descriptor every 100 ms without reading it. It returns its observations in the
Windows receipt under `remote_roundtrip.ssh_input_observation`. Join each gap
to `remote_roundtrip.attendance.gaps` by `observed_monotonic_s`. The following
fields use the Pi clock.

- `last_empty_after_previous_read_s` is the time after the last accepted read
  when the observer most recently saw an empty input. A value near the end of
  the gap points to late delivery to this descriptor.
- `readable_before_read_s` gives a lower bound on how long input was already
  readable before the owner's read. A large value on a valid read shows time
  the bytes spent waiting for the owner. On loss, readability can also mean EOF.
- `samples`, `max_poll_interval_s` and the observer's `error` describe
  coverage. Missing samples or a long interval can leave the cause unresolved.

The observer has no role in granting work or requesting closure. The Pi journal
remains the recovery record if the Windows connection disappears. Review these
fields during the next planned inhibited run before extending qualification
to powered operations. Offline replay evidence and fixture sources are under
`%LOCALAPPDATA%/LabCraft/qualification/production-head-free/heartbeat-margin-8bd6d2c7`.

### Passive Production checks

Use a fresh UUID and the exact pushed HEAD carrying the pinned 311,632-byte
Production, 319,376-byte M1B.2B Pressure, 323,808-byte revised M1B.3A PressureHome,
reviewed M1B.3B limit image, an M4.5C Pressure image (340,816, 341,264, 342,136,
343,904 or 344,080 bytes), the 342,888-byte HIL-6E Pressure v2 image or
the 343,616-byte HIL-6E.3d.2 Pressure v3 image. All paths check the complete
SHA-256 in `tools/hil_pilot_contract.py`. Rebuilding changes the stamp and requires
review of the new digest. The attended fixture requires both pressure sensors connected,
both outlets head-free, empty gripper, ambient pressure, motor power inhibited
throughout, safe shutdown and venting, clear envelope and reachable E-stop.
Keep the sole Octopus on witnessed Pi USB port `3-1` with fixed BOOT/RESET and
UART wiring. Under one 45-minute grant the timed command checks initial status,
sync, validation and writer exclusion, flashes the candidate once and checks its
build stamp and SAFE 30/30. The Pi then admits four fixed SAFE requests.

| Selector | Required observation |
| --- | --- |
| 1054 | One second of new samples on both channels, at least 49 per channel. |
| 2210 | Ten seconds at ambient, at least 490 samples per channel. Both pressure checks require a fresh final sample, maximum gap at most 20 ms and zero rejects or latched faults. The raw reading and span are recorded for each channel. |
| 2090 | TMC2208 initialization snapshot with the expected register settings, four successful writes at initialization and zero failures. This check reads the snapshot with motor power inhibited. |
| 1049 | Exactly one failed result named `unsupported_diagnostic` with `gate=production_selector`, the matching DONE counts and clean transport teardown. The raw collector exits 2. The qualification counts this explicit refusal as a pass. |

#### Shared Pressure v2 startup

HIL-6E.3b.1 uses the same initial plain SAFE for inhibited passive service,
standard open-air 2104, app regulator startup and sustained app dispensing.
[The profile](../tools/hil_pilot_contract.py) uses the action and pinned
Pressure v2 or v3 digest. Both preview paths show `candidate_waits_for_idle_status`.
Confirm it is true for these four actions. The timed preview also requires
`recorder_version: 2` for v2 or `recorder_version: 3` for v3, with
`cp2102_capture: true` in either case. No operator option,
recipe field or request flag overrides the selection. All four grants,
fixture conditions and command allowlists stay separate.

Only candidate-1 uses the wait. The supervisor clears inherited permits
and startup settings before preparing each collector. The collector reads
to frame boundaries, checks the matching HELLO acknowledgment and allows
one second for complete idle queue status. A matching normal boot report
may precede status. A position chunk alone cannot release START. Invalid
framing, unexpected traffic, busy or paused state, backlog after queue
status or expiry refuses START. Missing or inconsistent startup evidence
blocks the subsequent workload. Preserve the recovery reserve and require
verified restoration after flashing even on failure.

The original `passive_startup_status` host check and `passive_startup`
receipt field refer to the non-actuating initial SAFE in every eligible
campaign. The supervisor requires one matching check and binds the run ID,
ordered status payloads and wait duration to the SAFE validation and collector
report. Windows verifies this binding against the workload's prior SAFE run.
The timed runner saves the details in `timing.json`. App replay requires those details
to agree for both v2 and v3. Preserve old receipts with their original
verdicts. Never substitute the subsequent probe, witness or release SAFE.

Other builds, generic pilots, individual selectors, FULL, app connections,
same-image witnesses and release SAFE keep their previous behavior.
See the [audit and rollback](hil_6e3b1_audit.md) for the boundaries.

**History.** The original passive candidate on `21bc18a8` recorded a
22.858 ms print gap and 13.245 ms dispatch against 20 ms and 12 ms limits.
The accepted passive repeat on `f2e06f8d` used the host wait and measured
11.000 ms and 1.384 ms. On that revision 2104 still used the original
startup and measured 22.852 ms and 13.240 ms. Its active results were
accepted separately. Both startup flags remain open. No threshold changed.

#### Passive service sequence

Each check uses its own run ID. The Pi journals the single-use permit and checks
it before each HELLO and START. The suite stops at the first failed check.
A second, collector-only SAFE proves continuity of the candidate build and MCU
boot. The final ten minutes are reserved for verified `v1.3.1` restoration, release
SAFE 30/30 and return to normal host access. Windows replays the raw per-selector
reports and writes `production-service.json` alongside the qualification verdict.

```powershell
$run = [guid]::NewGuid().ToString()
$candidate = git rev-parse HEAD
$evidence = Join-Path $env:LOCALAPPDATA 'LabCraft\qualification\production-head-free'
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --production-service-candidate $candidate --output-root $evidence --dry-run
# Use the attending operator and the actual approved expiry for the live run.
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --production-service-candidate $candidate --output-root $evidence --operator $operator --expires-utc $expiry --attended-confirmation "I authorize the attended passive Production checks on idle LC-001" --execute
```

### Retained print limit recovery on LC-001

This attended procedure applies only to the M4.5C print limit during
regulation on the earlier diagnostic command 1, with zero completed commands.
It is independent of passive service and open-air 2104. Never treat a
successful SAFE check, a flash or a missing SRAM record as regulator recovery.
Do not power-cycle the controller to remove a fault.

1. Use the reviewed Pressure image pinned by `M45_RECOVERY_IMAGE`. Compare its
   linker map with the faulting image before publishing. Both must place the
   24-byte regulator record at `0x20018b74`. After publication authority,
   require clean matching HEAD and binary, Status, Sync, Validate and the
   LC-001 `Pilot-Lock-Status -BenchMode` trial on the exact pushed revision.
   Use the verified release v1.3.1, external store and external evidence.
2. Prepare the session locally with a new run ID. The dry run cannot flash
   or open a serial device. Supply the existing SSH key and a new external
   evidence directory for the live campaign.

   ```powershell
   $run = [guid]::NewGuid().ToString()
   $recovery = @{
     Action = 'Attended-Regulators'
     AttendedRegulatorsId = $run
     PiHost = '192.168.0.78'
     ReleasedTag = 'v1.3.1'
     CandidateCommit = (git rev-parse HEAD)
     BenchMode = $true
     PilotMachineUuid = '29e9ecec-9fed-48e4-be7d-69d8e40bdea7'
   }
   .\tools\run_pi_development_firmware.ps1 @recovery -DryRun
   ```

3. Require separate attended authority for one recovery, up to 45 minutes
   including the 10-minute restoration reserve. Start with motor power
   inhibited. Keep both sensors connected, outlets head-free and vented to
   ambient, switches released, gripper empty, both syringes and workspace
   clear, app and serial viewers closed and E-stop within reach. Require the
   same sole STM32 on USB 3-1, fixed wiring, safe shutdown, reset and
   venting even with drives powered. Remain present through final status.
4. The operator opens the following confirmation console on the Pi using
   the new run ID. It reads only the current session's prompts. It cannot
   grant a firmware session.

   ```bash
   /home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
   ```

   On Windows use the operator name, actual authorized UTC expiry and
   fresh `ATTENDED_REGULATORS` confirmation for this session only.

   ```powershell
   .\tools\run_pi_development_firmware.ps1 @recovery -SshIdentityFile $key -OutputRoot $evidence -Operator $operator -PilotExpiresUtc $expiry -AttendedConfirmation $confirmation -Execute
   ```

5. The owner verifies the candidate, strict SAFE and live build before
   opening the app's restricted UART session. With motor power still
   inhibited confirm **Clear Queue** only at the first prompt. The app
   requires the specified old fault, empty work counters and paused status.
   It checks the clear acknowledgment and matching status receipt. Only
   at the second prompt, if safe, enable the regulator drives, keep clear
   and confirm **Rehome Regulators**. Each prompt expires after 120 seconds
   or sooner at the reserve. No manual switch presses. Decline if unsure.
6. Require both references, stable ambient pressure and the matching
   recovery result. Check the two operator receipts and the four UART writes
   (HELLO, CLEAR, RECOVER_REGULATORS, GOODBYE), matching shutdown and
   a second 30/30 SAFE on the same MCU boot. There is no target, dispensing,
   XYZ motion, retry or resume. Revocation stops further bench commands.
   An already accepted home has its own controller timeout. The owner
   allows 33 seconds on failure before attempting release restoration.
7. Inspect the external `roundtrip.json`, `attended_regulators` result,
   app events, firmware evidence and final read-only Status. Require
   verified release plus SAFE, unchanged protected state, restored bench
   access and no related processes. If the fault is absent, different,
   or recovery is unverified, stop and investigate. If restoration is
   unverified, leave both applications closed and preserve all evidence.
   A successful recovery still requires new passive and powered grants.

### Pressure performance capture

HIL-6E.3d.2 pins the [first-rejection recorder](hil_6e3d1_rejections.md)
as `HIL6E_V3_IMAGE` with SHA-256
`243197a4cbf303c88d5d31838c65ea4828a4053cac856cde8686acc5780ad71e`
and live build stamp `Dec 20 2026 01:08:49`. Keep the exact image on the
bench child. Any rebuild requires separate review. The integration branch
retains Production. A pin confers no authority to run a campaign.

For this investigation first qualify v3 under motor inhibition. Verify
all six sessions, both ports, zero starts and zero rejections. Check the
5 µs update, 25 µs critical body and 5 ms scan screens, free stack and
heap. This only measures exercised paths. Review the prior startup and
restoration and the v3 passive results before any separately granted
sustained repeat. Preserve the failed v2 archive even if a repeat passes.
No powered diagnostic or automatic retry is implied by a passive grant.

The [earlier HIL-6E bench child](hil_6e_verification.md) uses the [HIL-6D recorder](hil_6d_timing.md).
Check the dry run for `cp2102_capture` and `recorder_version`. The exact
`HIL6E_RECORDER_IMAGE` selects version 2. The five older Pressure images
(`M45_PRESSURE_IMAGE`, `M45_EXPORT_IMAGE`, `M45_STARTUP_IMAGE`,
`M45_RECOVERY_IMAGE` and `M45_RECORDER_IMAGE`) select version 1.
These pins enable automatic USART1 observation for the timed passive
and standard open-air 2104 procedures. A different v2 build requires
separate review. No grant, command frame, SAFE inventory or restoration
step changes.

Keep the single CP2102 (USB `10c4:ea60`) connected to the Pi and close
all serial viewers. For the [inhibited pair](#inhibited-pair-on-lc-001),
use its integrated lock trial and two Pi-owned readers. The separate SSH
inventory and reader below apply to the standalone pressure campaigns.
Before requesting attendance, use the normal status, sync, validate and bench
lock trial. With the same host and key, `pressure_performance_log.command(host, key)`
builds the read-only SSH inventory command. It checks the USB identity, device
node, read access and `fuser` results without opening a port. No manual switch
exercise is needed. Include debug observation in each attended grant.

After the repeated lock trial, a separate unprivileged SSH reader must open
the unique CP2102 for input at 115200 8N1 and signal readiness before the
firmware wrapper runs. It sends nothing to the controller. It restores the
terminal settings and closes on stdin EOF or expiry. The reader cannot command
the main UART, grant a permit or delay the wrapper's automatic release recovery.
Allow 1.1 seconds for each post-shutdown export before the next session. The
2104 selector probe also requires a correlated orderly shutdown on this image.

Review `pressure-performance.log` in the external timed run directory alongside
`timing.json`, the original qualification receipts and final status. The passive
sequence has six summaries (initial SAFE, four selectors and same-image SAFE).
Open-air runs have initial SAFE and a probe and workload summary per train.
The release does not export these summaries. Check the run IDs, generations,
zero flags, task inventory and histogram totals. A missing or partial report
leaves performance unqualified even when the underlying service checks pass.
Preserve partial logs and `debug-reader.stderr`. The latter retains selected
regulator, pressure, homing and stepper messages with the `LC-DIAG` prefix,
including when a failed session cannot be replayed. Review port, phase and
reason together with any pressure evidence before considering another grant.
Missing log lines cannot exclude a fault. Confirm released firmware,
SAFE and normal access before any further work. Do not automatically retry.

With either recorder image, the first timing summary must still be generation
1 with zero flags even if the collector repeats its initial HELLO. In the
original SAFE report, `hello_ack.details.retries_sent` counts **all** HELLO
sends, including the first. Record that count if the handshake repeats.
Keep the existing six passive or three single-train summaries and require
the three powered export observations. This image grants no additional
recovery actions. An earlier interrupted report remains a failed run.

The startup image also requires the three export observations. On a setup
stop check the `[PReg] setup` line in `debug-reader.stderr` against the
[regulator fault fields](../firmware/docs/repo_map.md#pressure-sensing-and-regulation-including-valve-behavior).
The wait channel alone cannot identify the faulting regulator.

For v2, preserve all numbered summary rows, including the empty peak
summary on each non-dispensing session. After restoration, the timed
runner checks the live build stamp, both channels, export progress and
every train against its 20 pulse records. Inspect `screening` in
`timing.json` for the short spans and resource review. The app cases use
`hil` instead and cross-check status counts against the two received
chunks. Missing or inconsistent evidence fails the run. A review holds
sign-off and requires investigation. Neither outcome authorizes a retry.
Follow the [comparison procedure](hil_6e_verification.md#bench-sequence)
before interpreting any long-train maxima.

The export comparison uses the same pressure targets, timers, selector, UART
frames and attendance requirements. Only the standard Pressure build sends
trace chunks at the cooperative result priority and stops export on a failed
send. After each FULL 2104 workload, compare the three cumulative debug
snapshots in `timing.json` under `performance.sessions[].export`. They cover
confirmed idle, immediately before trace transmission and immediately after.
The first interval includes result transmission. The second includes sample
and event export. Check the final summary as well for changes during shutdown.
The snapshot pairs give accepted sample interval counts, maximum intervals in
microseconds and rejection counts for print then refuel. The watchdog supplies
its maximum loop gap in milliseconds, multiplexer select failures, read
failures, bus recoveries and the last failed read's HAL error mask. Its
diagnostic window starts at self-test entry. The other counters start at HELLO.
Compare deltas within each series. The observer checks completeness and order.
Review delays, errors and missing progress separately before any further run.

### LC-001 bench mode

Use an exact pushed development commit for the Windows supervisor and detached
Pi development checkout. Run Status, Sync and Validate before reserving the Pi.
The dedicated Linux group `labcraft-hil` has no login members. The HIL owner
retains UID `labcraft` for external evidence and explicitly selects this group.
The installed operator account retains its existing administrator privileges.
The isolation covers ordinary launches and device opens.

Provision once on the authorized LC-001 host. Create the system group, install
the reviewed bytes of `tools/lc001_bench.py` from that exact commit as root-owned
`/usr/local/libexec/labcraft-lc001-bench.py` mode 0644, verify its SHA-256
against the Git blob, then run
`sudo /usr/bin/python3 -I -B /usr/local/libexec/labcraft-lc001-bench.py provision`.
This installs conditional udev rules and a boot service for outstanding reservations.
The helper checks the Pi's OS machine ID on every administrative call.

The [HIL-8D.2b GPIO investigation](hil_8d2b_gpio_cleanup.md) changed the
helper's refusal diagnostics. An older installed helper blocks the new
revision. Update only with separate authorization on an idle, released
machine and repeat the lock trial. On a refused exit, preserve the original
journal report. Compare `bench_exit_owner_pid` with the bounded PID list
in `bench_exit_error`. The list and device labels are independent. A later
clear scan cannot authorize access or erase the original refusal.

`Pilot-Lock-Status -BenchMode` takes the normal exclusive HIL lock for a
host-only entry and exit trial. It verifies the existing v1.3.1 release evidence,
checks device holders and saves kernel access metadata in a root-owned snapshot.
A read-only overlay preserves the protected checkout's bytes. Its two writer
directories allow traversal by the dedicated group. Ordinary app, updater and
DFU processes cannot read their entry files. Device ownership and ACL checks
cover the wired UART, BOOT/RESET chip and Pi GPIO memory nodes. The legacy GPIO
export controls are restricted during custody. The STM32 ROM rule follows USB
re-enumeration. The GPIO chip and ROM device use a dedicated seat with no active
login so a queued desktop ACL operation cannot grant access. Before each download the worker also checks the actual usbfs
device against its sysfs identity, group, permissions and ACL.

`Safe-Pilot -BenchMode` acquires this custody under the existing session lease,
rechecks it before each stage and restores ordinary access after the pinned
release and strict SAFE evidence verify. Entry, individual checks and exit have
separate elapsed times. Reconnecting uses the original transaction receipt.
Unresolved recovery leaves the reservation in place. After a disconnect query
the original report first. A reboot invalidates the previous firmware grant
and the boot service reapplies outstanding host restrictions.

For an interrupted host-only trial, read the reservation UUID from the
root-owned `/var/lib/labcraft-lc001-bench/active` record. Under the exclusive
HIL lock, the operator can run the same helper with `leave <reservation-uuid>`.
It verifies the exact release image, flash log and SAFE evidence and checks
the journal before restoring the captured ACLs and removing its own mounts.
An unsettled firmware operation needs attended release recovery before normal
access can resume. For the LC-001 descriptor `STM32FxSTM32` on port `3-1`,
`Restore-Released -BenchMode -RecoveryOf` requires the attending operator to
confirm the only STM32 target, unchanged USB cable, inhibited motor power and
depressurized machine. It accepts the original interrupted pilot on the same
boot only when its first permit was consumed and no download was admitted.
The pushed recovery controller uses the original clean, detached Pi revision
and pinned release. It verifies the actual ROM node, reads back the exact image
length and compares all bytes to v1.3.1 before permitting a single release
download. USB port, descriptor and device number must agree across readback.
The normal strict SAFE validation, UART build stamp and durable receipt precede
journal reconciliation and bench exit. To retire the idle policy, disable the installed service,
remove its matching unit, udev rules and helper, reload systemd and udev, and
retire the unused group. The protected checkout uses its original installation
throughout the operation.

### Attended LC-001 pressure freshness diagnostic

Use the exact pushed LAB-18 revision, an external evidence directory, an absolute SSH identity path and a fresh run UUID. Dry-run checks local provenance. Execute under an attended grant binding that UUID, candidate and absolute UTC expiry, with ten minutes reserved for recovery.

```powershell
$candidate = git rev-parse HEAD
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pressure-candidate $candidate --pi-host $piHost --run-id $runId --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pressure-candidate $candidate --pi-host $piHost --run-id $runId --operator $operator --ssh-identity-file $key --expires-utc $expiresUtc --output-root $evidenceRoot --execute
```

The command checks Status, Sync, Validate and installed writer exclusion. It takes LC-001 bench custody, flashes the candidate once and verifies plain SAFE 30/30 and live build identity. A separate UART collector runs selector 1049 with both regulators idle, motor power inhibited and the printer depressurized. It checks the same MCU boot and image and consumes zero flash permits.

Five measurement rows follow the build and boot witnesses. Rows 1050â€“1051 require an unacknowledged receive on each port, unchanged last-good tick, zero count-only pulse starts after failure, completed bus recovery and a new reading. Rows 1052â€“1053 measure silent-channel expiry, independent and paired admission, and recovery. Row 1054 measures both ports over one second of normal acquisition against the 20 ms limit. Electrical valve edges, a stuck bus and concurrent-load timing require separate evidence.

The owner closes by restoring v1.3.1, verifying strict SAFE 30/30 and returning normal host access. The Pi records `pressure-freshness/pressure-report.json`; the Windows roundtrip receipt includes the raw report and its digest. A failed diagnostic remains a failed session even when recovery succeeds. Reconcile an interruption with the existing session lookup/close and recovery procedure. Use the `pressure_freshness_v1` qualification manifest to normalize the raw report offline. LAB-11 covers per-port sample age and freshness-related pulse delays under representative load.

### Attended Water96 pickup and return

Use **Operator-Pickup** for one agent-operated slot 1 transfer on LC-001.
It uses the same guarded app, Production candidate and release restoration as
the [attended print](#attended-production-operator-print). Only the admitted
pickup window drives the existing Qt controls. The grant excludes calibration,
pressure setup, dispensing and a second attempt. A pickup receipt gives no
print credit. Never substitute a print grant or reuse a session ID.

The pickup, calibration and array actions each use one Water96 assignment.
Before Confirm, the application checks the imported plan, stock, head,
slot and accepted volume. A mismatch stops the action before Load.
The calibration result and array progress must belong to that assignment.
Follow the interruption rules below if identity changes during a transfer.

For an offline rehearsal, run the [worktree checks](windows_worktrees.md).
The Qt tests use an isolated simulator. The transport checks use memory-only
serial, and the owner tests use a fake bench.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--run-sil-lifecycle', 'tests/test_water96_pickup.py',
    'tests/test_pickup_transport.py', 'tests/test_operator_print.py'
)
```

Preview locally with a fresh UUID, the selected identity and an absolute
external evidence directory. Preview never contacts the Pi.

```powershell
.\tools\run_pi_development_hardware.ps1 -Action Operator-Pickup -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -PickupSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
```

1. Before live use, follow the exact revision, store, geometry, bench lock,
   artifact and [Pi checks](pi_development.md) below. Use the same operator
   terminal and time reserve as the print procedure. Obtain fresh permission
   for this scope including both firmware operations. Only then replace
   `-DryRun` with `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`.
   The pickup confirmation is `I authorize one attended Water96 setup, slot 1 pickup and return without dispensing on LC-001`.
2. Start inhibited as for the print. After candidate SAFE, the operator checks
   the Water head in slot 1, plate, empty gripper, venting and clearance once.
   **The fixture confirmation starts automatic Connect, Enable Motors and Home.**
   Follow the terminal prompt for motor power and keep the E-stop in reach.
   Watch Y travel, switch response and backoff. Stop on an anomaly.
3. The app waits for Home and prepares Water96. If the observed Home was safe,
   enter the actual slot 1 volume in the displayed dialog. Accepting the volume
   starts Confirm and Load. Answer any existing gripper readiness prompt in
   person. After verified withdrawal, confirm secure grip and a clear, empty
   slot only after inspecting them. This starts Unload. After the second
   withdrawal, confirm physical reseating, empty gripper and safe shutdown.
   The app disconnects and exits. Report any change or intervention immediately.
4. Verify unloading, standstill, venting, safe Z, motor inhibit and reset
   clearance after exit. Require verified release restoration, strict SAFE,
   bench exit and final Status. Inspect `remote_roundtrip.operator_pickup`
   in the original receipt, including ordered steps, assignment, volume, guard
   writes and both withdrawals. Use the same read-only `-StatusOf` lookup
   as for the print. A sampled button or gripper flag cannot establish grip.

**On interruption**, stop the trial. An automation stop or Pause request
does not establish standstill. A proven pre-motion refusal permits
guarded close but fails the trial. No automatic retry. After possible motion,
keep the original evidence and [rack hold](rack_transfer_recovery.md).
Shutdown or expiry can remove grip. Never infer physical clearance from
disconnect. With unresolved position, load or clearance, do not retry, reset,
restore, start another app or edit either hold. Follow the approved recovery
procedure. A separate release-only recovery after verified return cannot
override a pending hold. Revert the pickup changes only after recovery is
resolved. Keep the original receipts with the revision that wrote them.

### Attended Water96 imager calibration and park

**Operator-Calibration** extends the [pickup procedure](#attended-water96-pickup-and-return)
on LC-001. It permits one slot 1 pickup, one droplet calibration at the imager,
application to the new Water96 experiment, return and travel to the saved
**Home Position**. Array printing, direct dispense commands and another homing
cycle are excluded. Use a fresh UUID and preview from the intended checkout.

```powershell
.\tools\run_pi_development_hardware.ps1 -Action Operator-Calibration -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -CalibrationSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
```

1. Use the same publication, Status, Sync, Validate, geometry, bench lock,
   candidate and release checks as the [print procedure](#attended-production-operator-print).
   Use the same interactive operator terminal, 45-minute maximum and final
   10-minute recovery reserve. Require explicit approval for both flashes and
   the calibration scope, including pressure regulation, imager motion and
   droplet ejection. The live confirmation is
   `I authorize one attended slot 1 Water96 pickup with 200 uL, imager calibration only, return and park without array printing on LC-001`.
   Use the preview UUID once. Replace `-DryRun` with
   `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`.
2. Start with the same inhibited, stationary, vented setup as for pickup.
   Prepare **200 µL of Water** in slot 1 and the imager to receive droplets.
   Confirm fixture and power readiness at the terminal after candidate SAFE.
   This starts automatic Home. Watch Y travel, switch response and backoff.
   Stop immediately on an anomaly. The app enters the declared starting
   volume through Edit Volume and operates Confirm and Load automatically.
   The volume is a fixture input. It does not measure remaining fluid.
3. Check the gripper in person on first use or after idle. Confirm secure
   pickup and an empty, clear slot only after withdrawal. This authorizes
   travel to Camera, calibration and return. The agent verifies the Camera
   endpoint and sets initial print/refuel targets of 0.6/0.3 psi and pulse
   widths of 1300/3000 µs. It enables regulation and uses **Calibrate Printer
   Head** to run the droplet sequence. Starting calibration locks this new
   experiment's design. Each imager trigger, including a retry, requests
   zero or one droplet. The calibration adjusts settings during its sweep.
4. The agent selects a new eligible droplet result, preferring the smallest
   whole-drop error at 90 nL and then lower variation. It applies the result,
   checks the saved head and stock assignment, measurement and 96 recalculated
   targets, closes the imager and turns regulation off before Unload.
   After withdrawal, verify physical seating, an empty gripper, standstill
   and a clear route to Home Position. **Confirmation starts the park move.**
   The app requires fresh position reports at the saved endpoint before
   disconnect. After exit, verify standstill, ambient pressure, safe Z,
   inhibited power and clearance for reset. Check the restored release,
   strict SAFE, bench exit and final Status.

Inspect `remote_roundtrip.operator_calibration`, the recorded app log,
`droplet.png`, the saved plan and the ordered stages including `calibrated`,
`returned` and `parked`. Trigger counts describe requests, not measured
delivery. No well receives print credit. Use the existing `-StatusOf` lookup.
Follow the [interruption rules](#attended-water96-pickup-and-return) on any
failure. Preserve the hold through park verification. Do not resume a failed
calibration, re-home, retry, reset or restore while custody or clearance is
uncertain. Only revert software after recovery is resolved.

For calibration and array trials, inspect `imager` on the `calibrated`
step or the first `failed` step after `held`, when available. The last eight
`attempts` identify requests and individual attempts in order. Compare the
sweep setting (`pressure_psi`) with the cached reading at queue time
(`print_pressure_psi`). Times ending in `_ns` are host monotonic observations.
`ack_seen_ns` records a ready edge wait and `ack_consumed_ns` a successful
read. The edge has no request ID. The app does not sample the input level
(`ack_level` stays null). Check `reason` separately from `frame_reason`.
If a guarded trigger write fails, the worker attempts to lower the line,
records any cleanup failure and blocks another capture and automatic return.
An edge wait exception, controller deadline or imager close with an unresolved
capture also stops the guarded run. None qualifies as a confirmed edge
timeout. Keep the hold. Do not reopen the camera or requeue the request.

The optional `imager.status` samples retain separate controller packets
around the last trigger (or attempt start if the write is uncertain) and
at observation. Compare timestamps, command state and raw pressure fields
only where present. `Ext_counter` counts interrupts even when the controller
is busy. `Flashes` counts firmware flash calls. Neither counter proves an
individual trigger was accepted or a droplet was delivered. These observations
cannot clear a hold or authorize a retry.

For offline rehearsal, add `tests/test_water96_calibration.py` and
`tests/test_imager_attempt_diagnostics.py` to the pickup checks. The latter
uses simulated GPIO and a memory serial port. Simulation cannot establish
actual optical measurement or authorize physical actions.

### Agent-operated Water96 array

Use **Operator-Array** for one attended LC-001 run from automatic Home through
slot 1 calibration, a complete Water96 pass, return and Home Position. This
action has its own session ID and physical grant. The pickup, calibration-only
and manually operated print actions retain their original scopes.

1. Rehearse offline with the [worktree wrapper](windows_worktrees.md) before
   the trial. Include `--run-sil-lifecycle`, `tests/test_water96_array.py`,
   `tests/test_water96_array_transport.py`, `tests/test_water96_array_evidence.py`
   and `tests/test_operator_print.py`. The simulator checks the controls.
   Memory-only serial checks cover command binding, interruption and replay.
   Preview a fresh UUID from the intended revision. Use
   `-ArrayDiagnostics checkpoints` (default) for connected measurements,
   or `-ArrayDiagnostics passive` for the matching shutdown-only baseline.
   Keep the same mode for the authorized run. Other actions reject this option.

   ```powershell
   .\tools\run_pi_development_hardware.ps1 -Action Operator-Array -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -ArraySessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -ArrayDiagnostics checkpoints -DryRun
   ```

2. Follow the [deployment and bench procedure](#attended-production-operator-print)
   for the exact published revision, store, geometry, firmware images, operator
   terminal and recovery. Keep the 45-minute limit and 10-minute recovery
   reserve. Obtain approval for both flashes and the full physical sequence.
   The live confirmation is
   `I authorize one attended slot 1 Water96 pickup with 200 uL, imager calibration, one 96-well array with Pause and Resume, return and park on LC-001`.
   Replace `-DryRun` with
   `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`.
3. Use the [calibration fixture and initial power checks](#attended-water96-imager-calibration-and-park).
   Prepare 200 µL Water in slot 1, an empty shallow 384-well plate and the
   imager. Keep the E-stop in reach. The fixture prompt starts Home. Check the
   gripper when prompted. At **Check pickup**, verify grip, empty slot, the
   evaporation plate seated in its dock and clear travel. Confirmation permits
   calibration, printing and return with this setup.
4. The app applies a fresh measurement and checks the 96 targets. It lets
   pending status updates reach the app before **Start Array** and checks
   readiness again at the dock prompt. If a printer update is still arriving
   at the controller's final check, the same supervised Start can wait for
   up to one MCU response timeout (2.5 seconds). Nothing is dispatched
   during that wait. The session must remain authorized and the setup
   unchanged. The reader must finish processing the update and receive
   a new idle report after the bytes that prompted the wait. A resolved
   wait is informational. See `app.log` for the check count and elapsed time.
   The app pauses once after at least 48 credits, checks the held state and
   saved progress, and selects **Resume Entire Array** for that pause only.
   An operator pause or uncertain progress stops the automation. After the
   pass the app deregulates pressure, checks the completed experiment and
   replays the recorded commands and replies before **Unload**. Confirm physical
   return and clearance to move to **Home Position**. After exit, confirm
   standstill, venting, safe Z, inhibited power and reset clearance. Verify
   release restoration, strict SAFE, bench exit and final Status.
5. Inspect `remote_roundtrip.operator_array`, the app log, `droplet.png`,
   `water96.jsonl` and the completed experiment. Match calibration, 96 unique
   credits, pause and resume, return and reported Home Position. Record the
   whole-drop volume difference. Credits alone cannot establish physical
   deposition. Follow the [interruption procedure](#attended-water96-pickup-and-return)
   and [rack recovery](rack_transfer_recovery.md) on failure. Preserve the trace,
   checkpoint and hold. Never replay an uncertain well or retry motion, reset
   or restoration with unresolved custody. Roll back only after safe recovery.

#### Water96 performance observations

For an attended Water96 app session, inspect `remote_roundtrip.performance`
in the Windows `roundtrip.json` alongside the trial verdict. The owner adds
this informational summary after the recovery and postflight decisions.
It cannot establish permission, clearance, dispense credit or physical
delivery. A complete recording can describe a failed trial.

The admitted app records to `operator-print/telemetry.partial` in the
external session folder. It writes in the background with a bounded queue
and a 64 MiB budget. On shutdown the app tries once to publish
`telemetry.jsonl`, even if Qt signals shutdown again. If the app reports
`Water96 telemetry incomplete`, check the summary for gaps and the session
folder for both filenames. If both files exist, the summary marks coverage
unavailable. Preserve the original names and bytes, including any partial
file. To analyze an archived copy locally, pass the path and original
transaction ID as `$trace` and `$session` from the repository root.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-telemetry $trace --session $session
```

Replay exits with 0 for complete coverage and 1 for partial or unavailable
coverage. Check issues, session, digest, dropped rows and observation
counts before comparing runs. Keep any gaps visible. A missing channel
cannot establish zero faults. Partial captures retain individual
observations but omit timing comparisons across rows.

| Measurement | Interpretation |
| --- | --- |
| Status and commands | Host monotonic times within a transport epoch. Status gaps include host scheduling. Reader-to-Qt latency helps identify a stalled app. Command durations include queueing and communication according to the endpoints shown. These timestamps cannot measure individual motor pulses. |
| Pressure | Compare each reading with the target in the same packet. The first observed return within the reported band is descriptive. It cannot prove sustained settling. Cached PSI comparisons come from the slower app samples. |
| Imaging and printing | Trigger to observed acknowledgement measures host timing. Inspect retries, missing edges and frame results separately. Credit intervals include pauses. Use the required Water96 replay and original experiment to verify delivery records. |
| Faults and stalls | Check recorded events and the underlying MCU log lines. Keyword counts can include benign text. The status stack field is disabled in this Production build. Treat its zero as unavailable. |

**Production recorder replay.** The admitted M56 image includes the
[session recorder](firmware_checks.md#session-recorder) introduced in M54.
In both array modes the app copies up to 16 KiB of numbered
`[Perf]` lines from its existing CP2102 reader into one final `mcu_summary`
row. A matching BYE_DONE allows up to one second for the last lines within
the existing shutdown waits. No additional serial owner or command is needed.
Preserve the trace and the original Windows or Pi roundtrip report together.
Set `$roundtrip` to the report path for a combined replay.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-telemetry $trace --session $session --roundtrip $roundtrip
```

With `--roundtrip`, exit 0 requires complete host and MCU coverage. Check
`performance.mcu` in the owner report or `mcu` in the replay. The analyzer
matches the trace digest, candidate image, SAFE run and boot counter,
then checks the app HELLO and the second recorder generation. It compares
both status chunks, paired starts and within-train intervals with app
observations and checks saved credits by well. Single-pair imaging triggers
contribute one phase gap each. A new train resets the timing anchors.
An aggregate maximum cannot identify the well where it occurred.

Read `measured` for the available timing, stack, heap, pressure and shutdown
observations. Stack minima can span earlier activity on the same boot.
Inspect `review` after the run for provisional timing or headroom warnings.
Missing, inconsistent or interrupted evidence leaves `coverage` partial or
unavailable with reasons in `issues`. Older traces still support host replay.
These diagnostics never change a trial verdict, authorize recovery or
establish physical delivery. Keep the original Water96 and restoration
checks. The [Pressure profile](firmware_checks.md) retains its own evidence rules.

**Connected checkpoints.** The [snapshot controls](firmware_checks.md#connected-snapshots)
use the existing application reader. A compatible app HIL runner calls
`attach_telemetry` with its verified `image` and live `expired` callback,
then `checkpoint(stage)` on the Qt owner. Use `full=False` for a light
sample or `reset=True` for an explicit interval mark. Never enable this
on a case with an incompatible command allowlist, firmware or UART owner.
Only the matching interrupted-session recovery can use the pre-recorder
Water96 image. Historical Pressure cases retain their separate restrictions.

With checkpoints enabled Water96 requests full snapshots after Home, preparation, pickup,
calibration, printing, return and park when those stages occur. Between
normal steps the 100 ms timer allows up to 750 ms for both ACK and end
line, checked on the next tick. Expiry and stop checks run first. Recovery
does not depend on a diagnostic result. The app records intermediate lines
as they arrive, including in a partial trace.

Inspect `performance.diagnostics.stages` in the roundtrip or
`diagnostics.stages` in telemetry replay. `change.since` names the previous
usable checkpoint. Stack changes refer to the last full scan and show
changes in free words. `window` reports counts since the last explicit
mark. A lost mark can leave its interval unverified while later totals
remain useful. Check `issues`, the boot witness and per-stage `review`
separately. The replay exit code still describes host and requested final
MCU evidence. Busy, timeout and incomplete intermediate observations do
not override it or the original trial outcome.

**M57 matched comparison.** Preview and authorize each run separately.
Keep the same clean published revision, fixture settings and 200 µL Water
setup. Start each run with an empty plate in the same geometry. Keep the
CP2102 reader connected. First use `passive`. Verify the shutdown recording,
96 saved credits, Pause and Resume, return, park, restoration and final
Status before considering `checkpoints`. Repeat the [array procedure](#agent-operated-water96-array)
with a new ID and fresh grant. Never use a previous clearance for a new
pickup or restoration. Preserve both Windows session directories intact.

Set `$baseline` and `$checkpoints` to their respective Windows `roundtrip.json`
paths and run locally.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil compare-water96 $baseline $checkpoints
```

The comparison checks the Pi report digest, both SAFE reports, restoration,
the completed experiment, command replay and raw telemetry. The passive
trace must be free of diagnostic requests. The second must contain the
seven full, acknowledged snapshots in order on the witnessed boot, with
paired starts matching calibration and print activity. A missing stage,
different drop count, pause credit or revision leaves the comparison
unavailable. Preserve each original trial verdict. Investigate the gap
offline before considering another run.

`delta` gives checkpoints minus passive. Inspect calibration attempts and
time separately from print time, credit intervals, command latency, status
gaps and MCU maxima. `checkpoints.stages` retains each scan, copy, line and
export duration and provisional warnings. Neither a single pair nor the
two independent clocks can isolate a causal effect. Both use the same
recorder, so the comparison estimates the added checkpoint cost only.
See the [qualification plan](m9_qualification_plan.md) for outstanding
physical measurements and separate safety exercises.

#### Interrupted Water96 array

The array result stays **failed** after any interruption, even after a
verified return or a successful release restoration. Read
`remote_roundtrip.operator_array.diagnostic` alongside the original steps.
It identifies the likely operation from the last verified boundary, the
first failure, any cleanup failure, the last proven step and the journal's
rack hold. Check `observation_source` before interpreting a sample. A last
status may predate the failure. Neither a model observation nor a shutdown
acknowledgement establishes physical clearance.
For calibration failures, `last_imager_attempt` can come from the failure
step (`imager_source=failure`) or an earlier periodic sample while the head
was held (`last_status`). The latter may describe a different attempt.

**While the original attended array app is still running**, the agent may
attempt a return for four pre-print failures. It never retries a trigger,
applies an invalid result or starts the array after the failure.
The recorded steps must end at `held` before either sweep failure or at
`calibrated` before a preflight or Start refusal. A matching error message alone
cannot establish eligibility.

| First failure | Required evidence and response |
| --- | --- |
| Imager trigger timed out during calibration | Ejection is uncertain. Stop the active sweep once and verify the trigger was lowered. |
| Completed sweep produced only invalid fresh measurements | Before Apply, match the UI and saved results to the captured run and pressures. Check `guard.sweep_rejection` for the run ID and each invalid reason. Exit without restarting. Missing, mixed or stale results cannot authorize return. |
| Array preflight rejected the applied calibration | Require a pressure or pulse-width mismatch with the matching saved record, before any Start attempt. The camera and profile must already be off. Cancel the array and deregulate both channels. |
| Controller refused Start before dispatch | The single click is consumed and the run fails. Check `diagnostic.start_blocker` and `guard.start_refusal`. The controller must record the refusal for that same Start, including if its wait expires. Require the unchanged command number, fresh idle feedback, unchanged position and calibration, no pass started, no pending intents and zero progress. Never click Start again. |

For either sweep failure, exit without applying, shut down the camera and
profile and deregulate both channels. All four paths require verified
camera and capture shutdown, an empty queue and both regulators inactive
at the same retired command. The agent rechecks connection and position
trust, plan, dock, head and zero print progress. In **Pre-print failure**,
confirm secure grip, empty slot 1 and clear travel
only if observed. This allows one **Unload**. In **Check return**, verify
seating, withdrawal and the route before allowing **Home Position**.
The agent checks the endpoint and disconnects. Check the original failure,
`cleanup_verified`, `return_requested`, `returned` and `parked` in the
receipt. Check `guard.camera_stopped` from cleanup through park and keep
`water96.partial`. The usual physical reset clearance and
release checks still apply. Cancellation, a second fault, an interrupted
transfer or lost trust stops this sequence. Preserve the hold and evidence.
Leave unfamiliar dialogs unanswered. If dispatch is possible or uncertain,
hold the machine and preserve the partial trace and checkpoint for review.
Never infer completion from the last sent command, retry the well or
resume an interrupted print. A new session cannot inherit these actions.

**After app exit**, this sequence cannot resume. Keep both apps closed.
If the head remains held or clearance is uncertain, follow
[rack recovery](rack_transfer_recovery.md) and obtain an approved physical
recovery procedure or support. The software provides no extraction,
movement, Home or motor authorization. Do not edit the journal, remove
a marker, sync the Pi, reboot or reset to get past a refusal.

For the original closed-app trigger timeout or the archived LC-001 Start
refusal at `dd43b9d5`, preview the original Windows `roundtrip.json` as
`$receipt`. Both require a single verified candidate download and the
original unresolved HIL rack hold. For the archived refusal, preserve the
original `operator-print/water96.partial` and `operator-print/telemetry.partial`
beside the receipt on Windows and on the Pi. Only this reviewed session's
exact receipt, report and files qualify. These partial files cannot establish
clearance or authorize a return. The preview checks local evidence and
pinned images without SSH, approvals or machine access.

```powershell
.\tools\run_pi_development_firmware.ps1 -Action Restore-Released -BenchMode -PiHost 192.168.0.51 -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -ReleasedTag v1.3.1 -RecoveryOf $receipt -DryRun
```

Only after approved physical recovery, obtain a fresh attended release grant
and a session-specific inspection. Verify the Water head seated in slot 1,
gripper empty and clear, standstill, ambient pressure, safe Z, inhibited
motor power and safe reset. Use the reviewed published Windows controller
and the original detached Pi checkout. Keep the same Pi boot, store,
reservation, controller and wiring. Supply the normal SSH identity, external
evidence directory, operator, UTC expiry and execution flag. The wrapper
requires both `-AttendedConfirmation` (the array recovery declaration in
`tools/hil_pilot_contract.py`) and `-RackInspection` (the physical declaration
in `tools/pi_hil_session.py` naming the original transaction). Never derive
confirmation from a preview, prior approval or saved observation.

The owner checks the original grant, failed receipt, app claim, candidate,
firmware state, rack and bench. A pending app transfer marker blocks this
path. The inspection is consumed only with admission of the single release
request. Verify candidate readback, pinned v1.3.1 restoration, SAFE 30/30,
the reconciled original session with its failed result intact, bench exit
and independent final Status. If any check fails, stop and preserve both
receipts for review. Never repeat an uncertain download.

### Attended Production operator print

Use the [Water96 checklist](application_restructuring.md#water96-evidence-m41)
for one attended LC-001 print. Windows and the Pi check the [same binding](../tools/hil_pilot_contract.py)
for the app checkout, interpreter, fixture configuration, Production image
from `20d88956` (`4a43a6b3`) and recovery to `v1.3.1` (`7349a549`, image
`ff40b46f`). These prefixes identify the full hashes checked by the launcher.
The detached Pi owner retains the bench reservation from candidate readback
through verified restoration. Earlier grants, images and receipts stay with
their original sessions.

1. Preview locally first. The dry run checks the current app commit, its tracked firmware bytes, the fixture binding path and the recovery release without contacting the Pi. It cannot establish installed state or authorize a launch. Use a fresh UUID `$id`, SSH identity `$key` and absolute external Windows evidence directory `$evidence`.

   ```powershell
   .\tools\run_pi_development_hardware.ps1 -Action Operator-Print -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -PrintSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
   ```

2. Check the returned commit and image digests. [Check access from the session that will oversee this run](pi_development.md#check-access-from-the-actual-operator-environment). Before requesting the grant, sync and validate that exact pushed commit with the same workflow configuration. Verify the isolated development store, released LC-001 geometry and successful `Pilot-Lock-Status -BenchMode`. Keep the preview UUID for the operator terminal and one submission.

3. Obtain one attended grant for up to 45 minutes, reserving the final 10 for recovery. Start unloaded, vented and inhibited with the E-stop in reach and a safe Z position. Keep the sole Octopus on USB port 3-1 with fixed BOOT/RESET and UART. Open the operator terminal with the command below. Replace `-DryRun` in the preview with `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`. Use absolute UTC expiry and the fresh confirmation `I authorize one attended printer head calibration and full array on LC-001`.

   ```sh
   /home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
   ```

4. After candidate SAFE, answer the fixture prompt. **The app waits for the operator.** Connect, enable motors when ready, then Home with the gripper empty. Observe the Y switch and backoff. Stop before pickup on an anomaly.
5. In the empty session choose **Well Plate → Load Water96**. This development-only action imports the [bundled CSV](../tools/qualification/Water96.csv) into a fresh experiment without motion. A pre-existing Water96 folder stays intact. Wait for **Water96 loaded** and check 1× Water, 90 nL, shallow 384, rows A–P in columns 1–6. If setup fails, leave other designs untouched.
6. Check the actual head and volume in slot 1. Confirm and **Load**. Verify grip. Follow the [rack procedure](rack_transfer_recovery.md) on refusal or interruption. Use **Calibrate Printer Head** and apply the actual measurement. Check recalculated counts. Print with one deliberate Pause and Resume. Check the physical result. Allow time to park, unload, vent, support Z as needed, inhibit motor power and close the app before the working portion expires.
7. After the window closes, confirm that the head is unloaded, motion has stopped, the machine is vented, power is inhibited and reset is safe. Verify restored `v1.3.1`, SAFE 30/30, bench exit and final Status. Compare the [recorded evidence](execution_plan_v1.md#checking-a-complete-pass-offline) with the one new completed experiment. Track incomplete evidence and observed deposition separately from restoration.

The app receives a one-use authorization bound to the local owner, child PID, development store and verified firmware. Its launch and bootstrap use the same process ID. A regular desktop launch, updater and standalone DFU remain excluded. A Windows disconnect only interrupts observation. On explicit close or expiry the owner stops its app group and requires physical clearance before a recovery reset. If clearance expires or is declined, retain custody and the original receipt. A fresh release-only recovery grant must confirm unloading, venting, standstill, safe Z and motor inhibit. Retrieve the original receipt using `-StatusOf`.

**Inspect a running trial.** Use the original Windows `roundtrip.json` path
printed by the launcher. The following lookup requests no new hardware work.

```powershell
.\tools\run_pi_development_firmware.ps1 -PiHost 192.168.0.51 -SshIdentityFile $key -StatusOf $receipt
```

For an open trial in the default firmware session directory, `observation`
can include the latest [app sample](sil_virtual_workflow_operator_runbook.md#reading-array-status-in-the-running-app)
and a recent rack refusal. Check `app.observed_at_s` (Unix seconds). This is
a periodic view of the UI and last reported controller state. A missing or
old sample proves nothing about physical position or liquid. The lookup
reads only the last 64 KiB of this session's app log. After exit the
roundtrip report keeps this excerpt in `remote_roundtrip.operator_print.observation`.
Preserve the original log and trace for details. Check the app verdict and
each SAFE result separately even if the overall session failed.

### Attended Production motion 2019

This session runs one head-free Production motion envelope on LC-001. It checks reverse and diagonal XY travel (2012, 2013), long Z travel (2015) and homing from asserted switches (2016). The physical scope includes XYZ homing and motion, firmware flashing, and normal shutdown and venting. Remove every head, plate and fixture, empty the gripper and depressurize. Verify clear full XYZ travel, a square gantry, working limit switches, an independent motor-power inhibit and a safe means of supporting Z before removing power. Start with motor power inhibited. The operator attends throughout with the E-stop in reach. Keep the sole Octopus on Pi port `3-1` and its BOOT/RESET and UART wiring fixed.

Preview the untagged candidate locally. Supply the full commit and a new session UUID.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --envelope-candidate <full-commit> --run-id <session-uuid> --dry-run
```

After publishing the exact commit and obtaining one fresh 45-minute grant, use the same arguments with `--execute --operator <operator> --expires-utc <expiry> --ssh-identity-file <key> --output-root <external-directory> --attended-confirmation <confirmation>` in place of `--dry-run`. The grant text is `I authorize one attended Production 2019 on inhibited LC-001`. Reserve the last ten minutes for recovery. Windows starts sync and lock verification, then submits the grant once. The Pi flashes the candidate and runs strict SAFE. After sync, open a second, interactive Pi terminal as the ordinary `labcraft` user. Use the same UUID as the Windows command. This terminal displays the physical prompts and needs no device access.

```sh
/home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
```

At each prompt, type `Y` to confirm or `N` to decline, then press Enter. The terminal also accepts `yes` and `no` in either case. Empty or unrecognized replies let you try again within the original deadline. Each prompt discards any input queued before it appeared.

1. At the fixture prompt, check the empty envelope and verify Z is safe if holding torque drops anywhere during the run. Normal GOODBYE can disable motors before the recovery prompt. Enable motor power for travel before confirming. The runner checks the candidate's non-actuating capability probe and admits one FULL start.
2. Before long Z travel, verify Z is up and the path at X=43,000 and Y=13,000 is clear through Z=80,000 steps. Confirm within 60 seconds to authorize that leg. The collector binds the reply to the session, MCU run and stage. The MCU must acknowledge before any long-Z result counts.
3. At the recovery prompt, physically verify standstill, support Z, inhibit motor power and confirm reset is safe. Confirm only once those conditions hold. Fixture and recovery prompts each allow up to 120 seconds, subject to the session deadline. The Pi checks exclusive access again, restores the pinned `v1.3.1` bytes, verifies strict SAFE 30/30 and returns normal access.

The Pi owns 2019 through release recovery. An already authorized move continues if Windows sleeps or SSH disconnects. The MCU requires Pi renewal within 1.5 seconds and cancels motion on loss of renewals even if it cannot receive an abort frame. The operator remains at the machine with the E-stop in reach. An explicit session close revokes further work. A passing motion result requires MCU standstill evidence.

Windows automatically reconnects to read the original journal after SSH loss. Reopen an interrupted operator terminal with the same command and UUID above. A pending prompt keeps its original deadline and requires a fresh answer. If the entire Windows command exited, use the original Windows receipt to retrieve the result, including after grant expiry:

```powershell
.\tools\run_pi_development_firmware.ps1 -PiHost 192.168.0.51 -SshIdentityFile $key -StatusOf $roundtripReport
```

This lookup displays current state. Once the Pi seals its report, the lookup also saves `observed-roundtrip.json` beside the original receipt. Its `retrieved` status records evidence collection. The timed command supplies the separate Windows postflight and qualification verdict. An `awaiting-pi-result` Windows receipt can be checked again later with `-StatusOf`. Reconnection never submits another candidate or motion command.

The physical recovery check also applies after failure or loss of telemetry. When that check expires or is declined, the Pi retains bench exclusion and records recovery-required. Under a fresh attended release-only grant, use `Restore-Released` with `-BenchMode -Execute -RecoveryOf <roundtrip-report> -ReleasedTag v1.3.1 -PilotExpiresUtc <fresh-expiry>` and confirmation `I confirm LC-001 is stationary with Z supported and motor power inhibited for release-only recovery`. Supply the original report containing the Pi verdict, or the collected `observed-roundtrip.json`. Readback must match the previously admitted candidate before a download. Preserve the original transaction if target identity, process cleanup or prior download status is uncertain. [Offline qualification and artifact](../firmware/docs/audit/lc001_production_candidate.md)

### LAB-94 head-free motion 2002

Preview the exact untagged candidate with `env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --motion-candidate <full-commit> --run-id <new-uuid> --dry-run`. The attended command uses the same arguments with `--execute --operator <operator> --expires-utc <expiry> --ssh-identity-file <key> --output-root <external-directory> --attended-confirmation <confirmation>`. The fixture-specific confirmation is `I authorize one attended head-free 2002 on LC-001`. Allow 45 minutes from approval, including ten minutes for recovery.

Use the dedicated LC-001 Octopus on the witnessed USB port 3-1 with fixed BOOT/RESET and UART wiring. The operator attends with motor power available, the gripper empty, no heads fitted, pressure at ambient, a square gantry, working limits, unobstructed XYZ homing travel, safe venting and the emergency stop within reach. The single-use command verifies the installed bench lock, flashes the candidate, requires its strict SAFE 30/30 and a non-actuating build/boot probe, and admits one FULL run. Its MCU lease must renew during homing. Loss of attendance, a reset, timeout or failed motion check ends the attempt. The owner restores the exact v1.3.1 release, verifies SAFE 30/30 and returns normal host access.

The selected test homes Z for clearance, then X and Y individually. Each coarse seek retains the configured guard and is additionally limited to the fixture envelope plus 3,000 controller units (Z 25,000, X 45,000, Y 35,000), with 20 seconds per home. From the verified (100,100) home backoff, three bounded coordinated XY commands target (400,400), (100,100) and (200,200). Only the second terminal interrupt suppresses its own event-group post. The production waiter must publish the rejected completion exactly once. The test checks exact endpoints and edges, low STEP outputs, released timer ownership, one terminal callback per move and the existing 3,500-cycle ceiling. The per-leg masks and terminal cycle counts travel in result 2002. A host replay rejects missing or out-of-order path evidence. The test exercises the effects of a rejected post. Its result measures neither the frequency of real queue saturation nor the timing distribution of the broader 2100 suite.

### Attended app pressure checks

Use one of the following offline previews at a time. They require a clean
bench child carrying the [exact v3 image](#pressure-performance-capture),
the [HIL-6E version 2 image](hil_6e_verification.md#candidate)
or the historical `M45_RECORDER_IMAGE` from `5db695e5`
(SHA-256 `e54b60458ae62bbdff3816c35f026f1ac8fb9113b7f25ab9d8e4ae0d87d91de9`).
Keep Production on the integration branch. Both cases run the app Controller,
model, queue, serial reader and Qt loop through the isolated app-to-MCU
session. The host supplies the button actions. No camera, balance, gantry,
experiment or manual switch operation is part of either case.

```powershell
$candidate = git rev-parse HEAD
$piHost = '192.168.0.78'
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --startup-candidate $candidate --pi-host $piHost --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --sustained-candidate $candidate --pi-host $piHost --run-id ([guid]::NewGuid().ToString()) --dry-run
```

Each preview includes `hil_pressure` with the expanded command parameters,
stage deadlines, case and check revisions, and a plan digest. Startup must
have 11 stages and 15 commands. Sustained must have 6 stages and 10 commands.
Use the [Python pressure catalog](../tools/qualification/hil/cases.py) for
these two actions only. The controller frame allowlist remains independent.
The permit contains the plan identity, never a script or user-defined steps.
The Pi re-expands the plan on the exact detached checkout before a flash
and the collector compares it again before opening the command UART.
An optimized Python interpreter cannot run these checks.

[HIL-8B session simulation](../tools/qualification/hil/rehearsals.md#two-test-sessions-in-simulation)
uses an isolated synthetic owner, fresh application processes and a simulated
reset. Its plan and journal cannot authorize the printer or serve as a
qualification record. Keep the Pi, timed wrapper, reset guard and attended
confirmation rules below unchanged. A live reset needs a separately reviewed
capability, verified physical clearance and a measured reset signature.

The [HIL-8C offline review](hil_8c_session_review.md) checked cancellation
between the recorded claim and the simulated reset. It leaves the current
live workflow in place. Never combine separate pressure grants, manually
reset inside the lease or skip release restoration to mimic the simulator.
On lost contact stop further admissions, preserve the original transaction
and reconcile its status. Continue only the approved recovery path.
Unverified restoration blocks both applications.

[HIL-8E.2](hil_8e2_simulation.md) exercises C03 and C04 with simulated
peers only. The review image is reserved against standalone use on both
hosts. No timed pilot, app permit or development action can redeem the
simulation. Retain separate powered campaigns pending verified post-vent
evidence, time bounds and explicit review of the shared fixture.

[HIL-8F](../tools/qualification/hil/rehearsals.md#c03-and-c04-with-pressure-v4)
rehearses both app cases using the C01/C02 v4 build identity. The
[C02 review](hil_8e7g_c02.md#lc-001-result) closes the venting investigation.
The [owner decision](hil_8e7g_c02.md#c02-qualification-decision)
satisfies the C02 prerequisite only for the exact reviewed v4 image.
Preserve the failed journal and absent receipt. [HIL-8G](../tools/qualification/hil/rehearsals.md#standalone-pressure-v4-simulation)
supports separate offline app rehearsals. Keep the [qualification order](hil_8e1_powered_session.md#qualification-order).
Plan a separate installation and verified release restoration for each
app, with C03 reviewed before C04. The [HIL-8H workflow](#standalone-pressure-v4-apps-on-lc-001)
requires its own bench pin and separate grant. Automatic powered reset stays closed.

[HIL-8E.3a](hil_8e3a_qualification.md) rehearses C01 and C02 offline.
Its synthetic evidence cannot grant a session or select an image. Before
a powered C02, require a separately reviewed C01 pass and verified release
restoration on the same candidate, then fresh preflight and attendance.

The [inhibited pair](#inhibited-pair-on-lc-001) has a separate image,
procedure and grant. Never supply `InhibitedPairState` to a standalone
campaign. The following powered grants remain separate.

Before requesting **each** grant, check status, sync and validate the
published revision, run the bench lock trial and the
[debug adapter inventory](#pressure-performance-capture). Verify passive
qualification and restoration for the same image. Confirm LC-001, sole
Octopus on USB 3-1, unchanged wiring, both sensors, CP2102, empty gripper,
no heads or reagent, clear space and both syringes free to home. Begin at
ambient, extent switches released. Close apps and serial viewers. The
operator enables both regulator drives only after preflight, stays clear
with E-stop in reach and attends through automatic restoration. Reset and
venting must be safe with drives powered.

1. **Startup and vacuum.** Confirm the dry refuel path supports −1 psi
   and safe venting. An ordinary open-air confirmation is insufficient.
   Require `I authorize one attended regulator startup and dry refuel vacuum to -1 psi on LC-001`.
   Home both regulators. Enable both before targets, check position
   estimates, command print 1.0 psi then refuel 0.5 psi, stop, preset
   print 0.75 psi while stopped and restart. Enter vacuum once. This homes
   refuel, moves it vented to position 20,000 at 5,000 steps/s and targets
   −1 psi. Command ambient, exit vacuum with the normal syringe reset and
   verify return to +0.5 psi. No dispensing. This checks one app transition.
   The separate factory tests 2220 and 2221 characterize 20 cycles.
2. **Sustained dispensing.** Review startup and restoration first.
   Confirm both outlets unobstructed and open to air. Require
   `I authorize one attended 200-pair open-air dispense at 20 Hz on LC-001`.
   Home once, preset print/refuel 1.0/0.5 psi and enable. Verify widths of
   1,300/3,000 µs. Send one command for 200 alternating pairs at requested
   20 Hz. No staging, forced reset or automatic retry. Check progress,
   completion, 200 starts per valve and a minimum 25 ms between starts.
   The 30 s host deadline includes final status confirmation.

Use the same execution options as [2104](#lab-18-attended-open-air-2104)
with the selected candidate switch and a fresh UUID, operator, exact
confirmation and expiry up to 45 minutes including the 10-minute recovery
reserve. The pilot uses the normal app command path. **The 30 s timeout
is enforced by the host.** The controller receives a fixed count and
does not run the 2104 lease on an app command. On timeout the runner requests
GOODBYE to cancel and vent if authorized and connected. A lost connection
can leave a command running until completion or reset. Use the E-stop
immediately for unexpected motion, pressure or failure to stop. Do not
rely on a remote cancellation to stop the machine.

Review `timing.json`, the app report in the original roundtrip receipt,
`pressure-performance.log` and `debug-reader.stderr`. Require candidate SAFE,
the app handshake, ordered commands with acknowledgments and matching status,
orderly shutdown, a same-boot SAFE witness, three intact timing summaries,
verified released SAFE and final status. The app command uses a 1,000-step
home backoff with a 250-step endpoint. Position reports sample controller
estimates. Timer spacing and completed pair counts cannot establish fluid
delivery. Review sampling gaps, latency, memory and any unexpected resets
before proceeding. Use the existing session reconciliation and recovery
procedure on failure. Never replay an interrupted workload.

After verified restoration, the Windows timed wrapper joins the Pi app
evidence to the three recorder summaries. It runs the same Python assertions
as offline replay. The `hil` entry in `timing.json` records the plan and check
identity, app and recorder digests, stage observations and timing flags.
The app report retains its own verdict. A measurement or assertion failure
fails the campaign. A screening excursion returns exit code 2 with status
`review`. Keep the original record and resolve the finding before another
grant. Earlier captures without HIL identities remain readable offline only.
Reanalysis reads saved files and never reissues commands.

If the recorder rejects a sample before assessment, the campaign fails
even when the app completed all commands. The timed report can then lack
both `performance` and `hil`. For a complete capture with rejected samples,
`pressure_rejection` records the log digest, affected generations, counts
and maximum accepted sample gaps in port order. Replay validates the raw
log and reports the failure. An older failed report without a saved digest
cannot bind the recorder bytes and cannot become a pass. See the
[v3 diagnostics](hil_6e3d1_rejections.md). An archived v3 rejection requires
the saved digest and matching first-rejection record for replay.

[Pressure v4](hil_8e7e_recorder.md) adds shutdown context on the
independent logger. The preview build remains offline. The final v4
image remains bound to the historical app prerequisites. The decoder
checks image identity, numbered rows and observation times through CLOSED.

### Pressure v5 preparation

[HIL-9F](hil_9f_candidate.md) reserves the exact HIL-9E diagnostic
image in the contract used by the Windows supervisor and Pi worker.
[HIL-9G](hil_9g_c01.md), [HIL-9I](hil_9i_c02.md), [HIL-9K](hil_9k_c03.md),
[HIL-9M](hil_9m_c04.md) and [HIL-9O](hil_9o_d12.md) use one v5 decoder for
C01–C04 and D12 with exclusive pins. Keep all pins empty on integration.
The generic pilot, normal round trip, recovery release and inhibited pair
cannot use this image.
The [offline case reader](../tools/qualification/hil/recordings.md#pressure-v5-qualification-replay)
cannot grant admission.

### C01 on LC-001

The C01 scope permits two read-only watchdog samples, one conditional
installation of the exact reviewed [Pressure v5 build](hil_9g_c01.md), one passive suite
and v1.3.1 restoration. No intervening application reset, retry, second
suite, powered work or app launch is included. The pin starts empty.
A C01 pin cannot admit C02. An earlier paired run cannot qualify this build.

1. Review the [offline previews](pi_profiles.md#multi-candidate-safe-pilot).
   Require the exact digest and build stamp. Confirm a single untagged
   image-only commit over the reviewed integration. Only after owner
   approval may a bench-only child set `C01_PARENT` to that full stage ID
   in `tools/hil_pilot_contract.py`. Change only that line. Review the
   committed diff and repeat all previews. Only C01 may show admission.
2. After separate publication and checkout approval, publish only the
   reviewed bench branch. Reserve exclusive use of the development checkout.
   Run Status, Sync and Validate on the exact revision, then the
   [bench lock trial](#lc-001-bench-mode). Verify the released state,
   protected checkout, machine and external store, and the sole CP2102
   in `inhibited_observer` at that exact revision. A trial with the pin
   empty can check host readiness. Repeat on the approved revision.
   A failed trial or unresolved holder stops the campaign.
3. Obtain a fresh operator name and the following exact confirmation
   from the person attending through release restoration. Keep motor
   power inhibited throughout, both pressure sensors and the CP2102
   connected, sole Octopus on USB 3-1 and unchanged BOOT, RESET and UART
   wiring. Confirm clear travel, ambient pressure, released switches,
   head-free outlets, empty gripper, no reagent and safe reset and venting.
   Close Chromium, apps, updaters and viewers. Stay clear with the E-stop
   in reach and use it for unexpected operation.

   `I authorize a read-only watchdog option check and one passive C01 Production suite with motor power inhibited on LC-001`
4. Use the timed runner with `--c01-candidate` at the approved HEAD,
   the confirmed Pi host and SSH identity, a fresh run UUID, external
   evidence directory, explicit operator, confirmation, UTC expiry and
   `--execute`. The 45-minute maximum includes ten minutes for recovery.
   The owner needs at least 960 seconds of work time remaining before
   installation. The runner repeats preflight, passes the original
   released-state digest as `C01State` and checks final Status even on
   failure. Never substitute an old state, standalone service ID,
   `InhibitedPairState` or separate reader.
5. Require two matching software-start samples on the verified controller,
   pin startup, idle SAFE 30/30, 1054, 2210, 2090, the exact 1049 refusal,
   same-boot SAFE 30/30 and six complete v5 generations with zero starts.
   Match each HELLO and boot to the UART evidence. Require an EXIT
   summary with count zero, no regulator arm decisions, a matching status and observer
   inventory, 12 shutdown visits per generation, a complete reader drain
   and no rejections. Review the raw checks, timing, stacks, heap, reader
   log and diagnostics against the [assessment criteria](hil_8e7f_c01.md).
   A timing review blocks advancement. A failed check remains failed
   after successful restoration.
6. Follow the [original transaction recovery procedure](#pi-session-ownership-expiry-and-reconnect)
   for any interruption. An option refusal can require a release download.
   Lost target identity or uncertain worker cleanup blocks automatic writes.
   With no download request, require unchanged release, zero transitions,
   an empty request journal, restored access and independent Status.
   Otherwise require exact release readback, a later boot, SAFE 30/30, protected
   state, normal access and no remaining process. For C01 qualification
   require unchanged retained history through the final candidate SAFE.
   Compare the restored v1.3.1 boot to that witness using the
   [release startup checks](hil_8e5a_restoration.md). Require either a
   single pin boot with unchanged history or the fully corroborated
   two-boot software recovery. A counter increase alone is insufficient.
   Keep the original `roundtrip.json`, `timing.json`,
   Pi `c01.json` and journal. Unverified recovery blocks both applications.

### C02 on LC-001

[HIL-9I](hil_9i_c02.md) uses the [ten-pair sequence](hil_8e6_c02.md)
on the exact Pressure v5 image from HIL-9H. Preserve the original v4
[journal and review](hil_8e7g_c02.md#c02-qualification-decision).

1. Review C01 transaction `9c2beff2-4d58-450c-8a7e-6490db9ce8fd` and its
   verified v1.3.1 restoration at revision 772. Check both
   [offline previews](pi_profiles.md#multi-candidate-safe-pilot) on the clean,
   untagged image-only stage. Match the C02 prerequisite to the complete
   [reviewed record](hil_9i_c02.md#reviewed-c01). Both must be closed. Only
   after explicit approval of this stage may a bench-only child set
   `C02_PARENT` to the full stage ID in `tools/hil_pilot_contract.py`.
   Require exactly that one-line change, both passive pins empty and
   only C02 admitted. Leave the integration branch closed.
2. Obtain publication and shared checkout approval. Publish only that
   bench branch. Run Status, Sync, Validate and the
   [bench lock trial](#lc-001-bench-mode) on the approved revision.
   Verify the sole CP2102, protected checkout, store, released state
   and normal access after the trial. An intervening session, Pi reboot
   or changed C01 state stops this route. Never edit the journal.
3. Obtain a fresh operator name and the exact grant below. Confirm the
   sole Octopus on USB 3-1, unchanged BOOT, RESET and UART wiring, both
   sensors and CP2102 connected, both outlets unobstructed and open to
   air, no heads or reagent, gripper empty, pressure ambient, switches
   released, both syringes free to home and safe venting and reset.
   Close Chromium, apps, updaters and viewers. Enable both regulator
   drives only when safe after preflight. Remain present through
   restoration. Stay clear with the E-stop in reach. A lost link may
   leave motion or pressure active. Use the E-stop immediately for
   unexpected operation or failure to stop.

   `I authorize a read-only watchdog option check and one attended open-air C02 at 20 Hz on LC-001`
4. Use the timed runner with `--c02-candidate` at the approved HEAD,
   the confirmed Pi host and SSH identity, a new UUID, external output
   directory, operator, confirmation, UTC expiry and `--execute`.
   The 45-minute maximum includes ten minutes reserved for recovery.
   Allow at least 960 seconds of work time before installation. The
   grant covers two read-only watchdog samples, a conditional Pressure
   v5 install, idle SAFE, one 2149 SAFE probe and one 2149 FULL with
   both homes and ten dry print/refuel pairs at requested 20 Hz,
   1.0/0.5 psi and 1300/3000 µs. It includes debug capture and automatic
   v1.3.1 restoration with SAFE checks. Even an option refusal may
   require release recovery. No application reset, retry or app launch.
5. Inspect the [evidence checks](hil_8e6_c02.md#shared-lifecycle-and-powered-boundary),
   operator observations and final independent Status. Retain
   `timing.json`, `roundtrip.json`, the Pi's `c02.json`, raw item
   reports, recorder log, `debug-reader.stderr` and journal. The
   [C02 diagnostic check](hil_8e7a_diagnostics.md) expects both released
   home reports followed by regulator starts on ports 1 and 0. Treat
   missing, extra or malformed lines as a failure. Preserve the raw files.
   Check three v5 generations and all 36 visits using the
   [shutdown checks](hil_8e7g_c02.md#assessing-the-run). All three EXIT
   summaries must match the candidate boot and have count zero. Only
   FULL should show regulator arm decisions and dispense starts.
   Record a single verified [shutdown venting spike](hil_8e7g_c02.md#c02-shutdown-venting-note)
   in the C02 receipt under `details.vent_spike`. Retain its actual gap.
   All other rejections still fail. Independent timing flags still block a pass.
   Hold for owner review before advancing. On interruption follow the
   [original transaction procedure](#pi-session-ownership-expiry-and-reconnect).
   Unverified restoration blocks both applications.

### Four-well rehearsal boundary

[HIL-9T](hil_9t_four_wells.md) checks synthetic four-well commands,
checkpoints, Pause/Resume, queued status, history and v5 resource evidence.
Keep D04, F03 and F04 outside the live wrappers. Simulated D05 observations
cannot qualify a real task lifetime or a powered array.
[HIL-9U](hil_9u_array_fixture.md) records the proposed loaded water
fixture. [HIL-9W](hil_9w_array_integration.md) integrates both application
fixes and exercises the command and route checks in Windows simulations
only. That rehearsal starts with the head already assigned to the gripper.
[HIL-9X](hil_9x_rack_array.md) exercises pickup from position 1, printing,
park and return in Windows simulation. [HIL-9Y](hil_9y_rack_integration.md)
integrates the rack correction and verifies interruption handling offline.
[HIL-9Z](hil_9z_water_round_trip.md) rehearses the loaded Water route
on a shallow 384-well plate with history traffic and synthetic D05 scans.
Keep motion blocked and stop for Conary if clearance is uncertain. See
[Review Rack](rack_transfer_recovery.md). No Pi action or hardware
admission has been added. Verify the saved development binding, physical
orientation, clearances and loaded recovery before powered work.

[HIL-10A](hil_10a_water_geometry.md) verified the saved development
geometry read-only against the existing published checkout. The Windows
simulation checks each rounded motion endpoint and all four handoffs.
Refresh the binding and keep physical checks open. Rehearse the full
startup, shutdown and recovery sequence offline before considering a
single attended D04 session with D05 observations.

[HIL-10B](hil_10b_water_session.md) exercises one simulated owner and
one continuous app connection. The first Open precedes the confirmation
prompt. Require confirmed withdrawal and clearance before reset. A
missing shutdown reply fails the run even when the app reports a
disconnect. Physical operation and installed recovery remain outside
this Windows rehearsal.

[HIL-10C](hil_10c_attended_water.md) adds only a local
`--d04-candidate <HEAD> --dry-run` preview to the timed pilot.
The Windows mock uses the same attended work table and permission
checks as the Pi. It requires a verified return and a completed service
receipt before simulated restoration. A dry-session close cannot decide
whether a loaded head is clear. Leave D04 out of the live request schema,
the powered registry and the Pi launcher pending a reviewed recovery path.

[HIL-10D.1](hil_10d1_loaded_stop.md) adds a persistent rack hold to
the Windows rehearsal. A worker interruption can leave a head in the
gripper even after an application transfer completed. A matching release
alone cannot authorize recovery. An unresolved hold blocks another owner,
DFU and verified close. Stop for Conary if clearance is uncertain. Preserve
the original journal. No manual clearing or physical recovery is provided
by this milestone.

[HIL-10D.2](hil_10d2_rack_integration.md) binds the local D04 preview
to application source `0c3fad46`, including the HIL updater and R1.1.
Keep the v5 firmware and D03 evidence checks intact. A verified Home in
the application, even followed by a confirmed return, cannot settle an
unfinished HIL service. Do not start another session or issue a normal
disconnect to resolve an uncertain grip. Live D04 remains disabled.

[HIL-10E](hil_10e_water_application.md) rehearses the application UART
and an interrupted close with a disposable Windows journal. The app must
stop writing and its reader must exit before a simulated inspection.
The original owner records each interruption before requesting a decision.
Only an affirmative response bound to that stop, operator, session and
release allows a single simulated release restoration. Keep the failed
result and all rack and well evidence. Missing contact, an unresolved
grip, loss of the owner or incomplete restoration leaves recovery blocked.
There is no live prompt or manual journal release. Keep D04 outside the
Pi launcher and use the trained operator procedure for a physical stop.

[HIL-10F](hil_10f_development_water.md) exercises the saved-target
authorizer and persistent rack marker with a disposable development
store on Windows. A simulated session owner checks the worker and
recording before closing. Losing the worker at first Open leaves the
journal and rack hold for recovery. The simulated operator responses
cannot admit a Pi run. Rehearse with hardware disabled on an isolated
Pi copy before considering physical admission.

### HIL-10G Water rehearsal

[Water mode](hil_10g_pi_water.md) adds an offscreen simulation to the
no-hardware Launch wrapper. It reuses validation and the checkout,
environment and process checks. The private development copy must match
the complete selected inventory. The original store permits no changes,
including session files. The Pi supervisor saves separate
`labcraft.water_rehearsal` version 1 evidence with the normal replay
and a required simulated worker loss. Scripted decisions cannot approve
hardware. No firmware-state transition or actual recovery occurs.

### HIL-10H operator preparation

The [Water run sheet](hil_10h_water_run_sheet.md) specifies the
experiment-only nominal record and the four checkpoints. Water mode
accepts an optional named `-WaterReviewer` on the local Wayland desktop.
The name is bound to the simulated review and its evidence. It supplies
no attended authority. Stop, timeout, stale contact and uncertain
withdrawal leave the failed simulated session blocked. The separate
worker-loss control remains scripted. Physical D04 stays closed.

### HIL-10K application review

The [offline Resume review](hil_10k_water_resume.md) binds the D04 source
check to the application at `4853f71f`. Keep the two fresh reports for the
same completed dispense, including queue depth and both regulator activity
fields. The earlier Pi rehearsal is a historical control. The Water launcher
remains simulation only.

### HIL-10L connection and interruption

The [Windows connection rehearsal](hil_10l_water_connection.md) uses one
guarded fake UART. In the opt-in named stop simulation, the original
worker may retire its claim as `stopped` and send the fingerprint of
`d04_stop_v1` to the owner. Only a verified stop can advance to
`interrupted` and a fresh inspection for release-only recovery. The
print remains failed. A crash, missing evidence or uncertain clearance
keeps the hold. The installed helper, Pi Water launcher and D04 hardware
admission are unchanged. Never use a rehearsal receipt on LC-001.

### HIL-10M monitored Water adapter

The [offline integration](hil_10m_monitored_water.md) uses the existing
session owner, one candidate, a single D04 worker with concurrent D05
observations, and the owner's final close. A verified inspection can
allow release recovery after a deliberate stop. Uncertain clearance
keeps restoration blocked. A bad recording with a verified return
prevents print credit and still permits release recovery. Physical
admission remains closed. The Pi launcher and helper are unchanged.

### HIL-10N Water launcher and feedback rehearsal

Use the [HIL-10N procedure](hil_10n_water_launcher.md) for the v2 Water
rehearsal. It replays the four wells and five history phases, then verifies
a separate interruption. The simulation requires no installed helper update.
Physical admission stays closed.

### HIL-10O Water preflight

The [Water stage review](hil_10o_water_stage.md) applies to an unpinned
v5 stage over the reviewed application. The existing host-only lock trial
requires matching source and helper evidence, the last D03 report on this
boot, an idle reserved UART, the debug inventory and verified exit with the
D03 released state. The helper now requires a readable session journal and
resolved rack holds before returning normal access. Preserve any outstanding
hold. The rehearsal and physical admission are still separate.

### HIL-10P Water pilot

Follow the [single-session procedure](hil_10p_water_pilot.md) for the
separate Water parent and grant, Pi observations, Windows evidence and
stop rules. Keep the integration pin empty. An approved bench child must
preserve the entire staged tree except for that one pin. The D03 dry grant
cannot authorize Water. D05 runs during D04 without another installation.

At startup and after an interrupted transfer, validate the release tag
in the plan and its resolved commit in the recovery journal against the
same pinned v1.3.1 artifact. The lock trial and entry verify the
[reviewed Water history](hil_10p_water_pilot.md#after-the-hil-10r-refusal)
from D03 through both recoveries. Preserve the three failed attempts
and spent IDs. Confirm setup and attendance in the same chat grant after
preflight. Watch the Pi immediately for first Open, pickup and return.
The display and application workers must exit before releasing the
protected checkout. Verify returned access with the usual lock checks.

### Dry regulator rehearsal boundary

The [HIL-9A profiles](../tools/qualification/hil/rehearsals.md#dry-regulator-rehearsals)
are Windows simulations only. Their synthetic traces, including the shared
D01+D02 connection, cannot serve as Pi evidence, prerequisites or authority.
The installed helper and recorder image are unchanged.

[HIL-9C](../tools/qualification/hil/rehearsals.md#d03-vacuum-recovery-replay)
adds a Windows-only D03 revision. The synthetic EXIT record belongs to
the offline capture. Pressure v4 does not provide this record. The monitored
D03 action below requires Pressure v5 and cannot be appended to D12 or
credited from C03.

### Combined D01 and D02 on LC-001

[HIL-9O](hil_9o_d12.md) moves the HIL-9B dry session D12 to v5. Admission on
integration stays closed. D01 verifies syringe motion and D02 uses its final
home as the reference for positive pressure. They share a grant, one
candidate installation, one application connection, one recorder and one
restoration. There is no inter-test board reset, second attempt, dispense,
vacuum or automatic next session.

| Step | Required evidence before continuing |
| --- | --- |
| Review | Before pinning, confirm that both complete dry paths, sensors, travel and venting allow a 4.5 psi setpoint with transient margin. Hold if ratings or stop limits are unknown. Record both stop limits. [HIL-9P](hil_9o_d12.md#hil-9p-setpoints) uses onboard readings and visual motion and venting checks for functional evidence only. Retain exclusions in the [matrix](m9_qualification_matrix.csv). |
| Stage | For local review use the unchanged [Pressure v5 build](hil_9f_candidate.md) over clean integration with unchanged firmware and app sources. On a separate untagged bench branch change only the binary. Run the [five local previews](pi_profiles.md#multi-candidate-safe-pilot) and the inhibited pair before pinning. They must all refuse execution. Only after approval of that exact parent may a one-line bench child set `D12_PARENT`. Check the other pins remain empty. |
| Preflight | With separate permission to publish only the bench branch and use the shared development checkout, follow the [standalone checks](#standalone-pressure-v4-apps-on-lc-001) for Status, read-only predecessor, Sync, Validate and the host-only lock and CP2102 trial. Keep the drives inhibited. Check normal access was restored. |
| Attend | Obtain a fresh operator name, physical confirmation and the exact D12 grant below. Use the timed runner with `--d12-candidate` at the approved tip, unique session ID, external evidence folder, confirmed Pi connection, operator, confirmation, expiry and `--execute`. The PowerShell action is `Attended-D12`. |
| Install | Verify the original C04 journal and released state again under the bench lock. Require attendance and at least 1,220 seconds of work budget before installation. Read the watchdog option twice. A refusal can still require release recovery. Require verified installation and idle SAFE before any application work. |
| D01 | Home both to 250. Reset print to 500 with refuel fixed at 250. Reset refuel to 500 with print fixed at 500. Home both to 250 again. Confirm ambient and regulation off. A syringe reset is a queued absolute move. |
| D02 | Enable both without motion. Hold 1.0/0.5 psi for at least 15 s after settling. For print and then refuel, exercise 0.30, working, +0.01 trim, undo, 2, 4.5, 2 and working psi. Pause once during the upward refuel correction to 2 psi. Require the same pending sequence and three stationary paired observations with both drives inactive before Resume. Return each port to ambient and disable both. |
| Close | Confirm normal GOODBYE, the same-boot SAFE witness, drained debug capture and independent replay. Require v1.3.1 restoration, SAFE 30/30, normal device access, unchanged protected state and final independent Status. Retain the original journal, `timing.json`, `roundtrip.json`, `d12.json`, app events, diagnostics and operator observations. Resolve timing flags by review. No rejected pressure samples are accepted. |

**Physical check.** Confirm one Octopus on USB 3-1, unchanged BOOT, RESET
and UART wiring, sensors and CP2102 connected, released switches, ambient
pressure, empty gripper, no heads or reagent and clear travel for both
syringes. Confirm the approved dry path on each port, including safe
venting and reset with the drives powered. Close Chromium, apps, updaters
and viewers. Enable both regulator drives only when safe after preflight.
Stay clear through restoration with the E-stop in reach. A lost link can
leave commands running. Use the E-stop immediately for unexpected operation
or failure to stop.

The operator sentence for a future run is
`I authorize a read-only watchdog option check and one attended dry D01 and D02 session with setpoints up to 4.5 psi on LC-001`.

The session limit is 45 minutes including ten minutes reserved for recovery.
The 26 stages budget 375 seconds inside a 450-second worker. Allow 380
more seconds for the witness and collection and 390 for installation.
The exclusive reader limit is 1,260 seconds. A missed Pause window stops
the sequence. On interruption use the [original transaction](#pi-session-ownership-expiry-and-reconnect).
Unverified restoration blocks application use.

**C04 prerequisite.** The owner accepted functional evidence from v5 C04
`29aba26c-a0ea-4213-b6f4-8eba7a4f30e6` at `7dfdb112`. All 200 pairs
completed. Keep the failed journal, receipt, 88.501 and 87.945 ms status
gaps and deferred review. No separate post-run observation was recorded.
[D12_PRIOR](hil_9o_d12.md#reviewed-predecessor) binds that exact run and
restoration. Require it as the immediate closed predecessor on the same Pi
boot. A reboot, later session or changed state requires review.

The [D12 evidence notes](../tools/qualification/hil/rehearsals.md#monitored-d01-and-d02)
describe the limits of serial observations. D03 remains separate.

### D03 dry vacuum hold on LC-001

[HIL-9Q](hil_9q_d03.md) uses the same reviewed v5 image and single-app
workflow with one Recovery dialog session. The integration pin stays empty.

1. Verify the exact closed D12 review, receipt, unchanged released state
   and current Pi boot. A later session, reboot or mismatch requires review.
   Require owner approval of the binary-only parent before setting
   `D03_PARENT` in a one-line child on the dedicated bench branch.
   Keep every other pin empty. Check C01–C04, D12, D03 and inhibited-pair
   previews before and after pinning. Only the pinned D03 may admit.
2. With publication and shared checkout permission, use the same inhibited
   preflight as D12. Verify the immediate predecessor read-only, run Status,
   Sync, Validate and the host lock and CP2102 trial. Confirm normal access.
3. Confirm a fresh operator, the physical check above and the
   [dry fixture limits](hil_9q_d03.md#fixture-and-pressure-limits).
   Observe both syringes and venting. Stay through restoration. The
   operator sentence for one run is
   `I authorize a read-only watchdog option check and one attended D03 dry refuel vacuum hold at -1 psi for 60 seconds on LC-001`.
4. Use the timed runner with `--d03-candidate` on the approved tip,
   confirmed Pi connection, unique session ID, external evidence,
   operator, fresh confirmation, expiry and `--execute`. The corresponding
   PowerShell action is `Attended-D03`. The 45 minutes include ten minutes
   reserved for recovery. Verify the predecessor again under lock, two
   read-only watchdog samples, conditional installation, entry SAFE, D03,
   same-boot SAFE witness and debug drain. A refusal can require release
   recovery. Do not repeat, reset between stages or substitute another case.
5. Require v1.3.1 restoration, SAFE 30/30, restored access, unchanged
   protected state and independent Status. Retain the journal, timings,
   app UART and diagnostic bytes, v5 capture, D03 replay, release evidence
   and operator observations. Preserve timing flags for owner review.

<a id="standalone-pressure-v4-apps-on-lc-001"></a>

### Standalone Pressure apps on LC-001

[HIL-9K](hil_9k_c03.md) and [HIL-9M](hil_9m_c04.md) use the same
v5 candidate for C03 and C04. Each requires its own predecessor review.

HIL-8H reuses the monitored installation, watchdog check and verified
release from C01 and C02. The operator grant must match one action. Keep
the regulator drives inhibited for setup and preflight. The two app cases
require separate installations and restorations. The paired simulator
cannot admit a machine run.

| Case | Timed choice | Required predecessor | Only permitted work |
| --- | --- | --- | --- |
| C03 | `--c03-candidate` | [Owner-reviewed v5 C02](hil_9k_c03.md#c02-decision) | Home both, exercise independent targets, stop and restart, enter dry refuel vacuum once, return to ambient and +0.5 psi, then stop. Zero dispense starts. |
| C04 | `--c04-candidate` | [Owner-reviewed v5 C03](hil_9m_c04.md#c03-decision) | Home both, preset 1.0/0.5 psi, enable, set 1,300/3,000 µs and request 200 dry pairs at 20 Hz once. |

1. Start from a clean integration commit with all pins empty. Stage only
   the [reviewed v5 image](hil_9f_candidate.md) on a separate untagged
   bench branch. Check the [five previews](pi_profiles.md#multi-candidate-safe-pilot)
   and the inhibited pair locally. All must refuse execution.
   Keep the v5 predecessor records `C03_PRIOR`, `C04_PRIOR` and
   `D12_PRIOR` separate from historic v4 records. After explicit approval
   of the exact stage only, set its full commit ID in `C03_PARENT` or
   `C04_PARENT` as the only changed line on a bench-only child.
2. With separate publication and checkout approval, push only the bench
   branch. Check Status, the immediate predecessor in the read-only Pi
   journal, Sync, Validate and the [bench lock trial](#lc-001-bench-mode).
   Verify normal access after the trial and the same CP2102 and released
   state. The owner rechecks the last closed session under lock. A Pi
   reboot, another session or any changed predecessor requires review.
   For C03, preserve the v5 C02 failed journal, complete review receipt
   and both owner-accepted timing flags. Require the exact report and
   reconstructed receipt in [the decision record](hil_9k_c03.md#c02-decision).
   The historical v4 C02 exception with an absent receipt cannot qualify.
   For C04, require the [exact C03 failure](hil_9m_c04.md#c03-decision)
   with no receipt, the verified app evidence and restored baseline.
3. Obtain a fresh operator name and the exact grant for that case only.
   Confirm sole Octopus on USB 3-1, unchanged wiring, both sensors and
   CP2102 connected, no heads or reagent, gripper empty, ambient pressure,
   released switches, clear travel, both syringes free to home and safe
   reset and venting. C03 requires a dry path safe for -1 psi. C04 requires
   both outlets unobstructed and open to air. Close Chromium, apps,
   updaters and viewers. Enable both regulator drives only when safe.
   Stay clear and present through restoration. Keep the E-stop in reach.
   A lost link can leave a command running beyond the host deadline.
   Use the E-stop immediately for unexpected operation or failure to stop.

   - C03 · `I authorize a read-only watchdog option check and one attended C03 startup and dry refuel vacuum to -1 psi on LC-001`
   - C04 · `I authorize a read-only watchdog option check and one attended 200-pair open-air C04 at 20 Hz on LC-001`

4. Use the timed runner with the matching choice, approved HEAD, confirmed
   Pi host and SSH identity, fresh UUID, external evidence directory,
   operator, exact confirmation, UTC expiry and `--execute`. The 45-minute
   maximum includes ten minutes reserved for recovery. The owner requires
   1,110 seconds of work budget before installation. One exclusive reader
   covers the idle SAFE, the app and same-boot SAFE witness. Two read-only
   watchdog samples precede the candidate download. A refused option
   check can still require release recovery. No application reset, retry,
   second item or automatic progression is available.
5. Check restoration to v1.3.1, release SAFE 30/30, restored access,
   unchanged protected state and independent final Status. Keep the
   original journal, `timing.json`, `roundtrip.json`, `c03.json` or
   `c04.json`, app events, witness, recorder and diagnostics. Record the
   operator's observations. Review the [app checks](../tools/qualification/hil/rehearsals.md#standalone-pressure-v4-simulation)
   and any timing flags. Every rejected app sample fails. For C03 require
   the [complete monitored EXIT](hil_9k_c03.md#evidence-for-a-later-attended-run).
   For C04 check [all 400 completions](hil_9m_c04.md#c04-scope) and the
   three empty EXIT summaries. On interruption use the [original transaction](#pi-session-ownership-expiry-and-reconnect).
   Unverified restoration blocks application use.

#### C03 review for C04

See the [current v5 decision](hil_9m_c04.md#c03-decision). The following
record applies only to the earlier v4 campaign.

On 21 December 2026, Conary attended LC-001 session
`f9d6187b-47bf-4ce4-8649-67cf1365c1f0` on bench commit
`809675beceaa2df88ee0080c34e8d23c84f9fbaa`. All 15 commands and 11
checks passed. The final three readings at the −1 psi vacuum setting
were −0.880, −0.908 and −0.922 psi, within the existing 120-count
observation limit. Both channels recorded zero rejected samples and
zero dispense starts. The independent replay matched the journal
receipt and all eight original Pi files. No timing flags remained.

The Pi closed the session after restoring v1.3.1 at revision 764.
Release SAFE passed 30/30 and normal access returned. Conary reported
normal sound and no intervention and requested C04. This satisfies
the C03 prerequisite only for the same Pressure v4 image. The
[review record](../tools/hil_pilot_contract.py) binds the session,
commit, image, grant, journal, released state and replay. C04 still
requires its own image-only stage, owner-approved pin, preflight and
attended grant.

### Inhibited pair on LC-001

The [HIL-8D.2 bench review](hil_8d1_inhibited_pair.md#hil-8d2-bench-review)
covers one installation, two passive service suites, one intervening
application reset and one verified v1.3.1 restoration. This engineering
demonstration earns no C01 or M9D credit. Keep the powered workflows
separate. Never use a manual reset or a second launch to continue.

The [v2 startup policy](hil_8d1_inhibited_pair.md#hil-8d2c-startup-and-watchdog-checks)
supersedes the first trial's software restart expectation. Use only a newly
reviewed candidate and matching helper. Follow the
[HIL-8D.2e verification plan](hil_8d1_inhibited_pair.md#hil-8d2e-candidate-and-guarded-verification).
A host lock trial cannot confirm the board's watchdog option. The
[v3 plan](hil_8d1_inhibited_pair.md#hil-8d2f-read-only-watchdog-check)
requires two matching read-only F446 option uploads before the first
download. A failed check stops candidate work and can still require
release restoration. Loss of target identity blocks automated writes.
Both startups must report a pin reset without recovery. All four candidate
SAFE reports must show 4/4
live, armed, zero current status and zero new sticky events. Preserve
`baseline_evidence` with the original state and SAFE bytes. Windows
rechecks both against preflight. Any unexplained change from that recorded
history stops the test. Release restoration still uses the v1.3.1 checks.

1. Use the [local preview](pi_profiles.md#multi-candidate-safe-pilot) on
   the clean reviewed bench commit. Require `admitted: true`, the exact
   Pressure v3 digest and stamp in the review, its reviewed parent and
   the fixed order. A blank parent means admission remains closed.
2. Only with publication and Pi preflight authorization, publish that
   exact bench branch, obtain exclusive use of the development checkout,
   run Status, Sync, Validate and [the lock trial](#lc-001-bench-mode)
   from that checkout. On the pair image the lock trial automatically
   includes the [observer preflight](hil_8d1_inhibited_pair.md#hil-8d2a-observer-preflight).
   Require exit code zero, `inhibited_observer.commit` equal to the bench
   HEAD, one `inhibited_observer.adapter` and verified exit on the original
   release. A missing proof, warning or holder stops the trial. Inspect
   both the error and the exit receipt. Do not open a port to diagnose it.
   Verify the approved machine, release and external data binding before
   requesting the fresh attended grant. A separately approved rehearsal
   can also run this trial with the image staged and admission closed.
   Repeat on the final admitted commit before any attended session.
3. Require the operator's name and this exact confirmation for one run.
   `I authorize a read-only watchdog option check, two passive Production suites and one application reset with motor power inhibited on LC-001`.
   Confirm both motors stay inhibited through restoration, the sole Octopus
   remains on USB 3-1 with unchanged BOOT, RESET and UART, both sensors and
   CP2102 connected, outlets head-free, no reagent, gripper empty, switches
   released, pressure ambient and venting and reset safe. Keep apps, updaters
   and serial viewers closed, the area clear and the E-stop in reach.
   Stay at the printer and use the E-stop for unexpected operation.
4. Use the timed runner with `--inhibited-pair-candidate` and the full
   bench HEAD, a new UUID and external evidence root. Supply the confirmed
   Pi host, SSH identity, fresh operator and confirmation, UTC expiry and
   `--execute`. The 45-minute maximum includes ten minutes for recovery.
   The runner repeats preflight and passes the released-state digest as
   `InhibitedPairState`. The owner manages both readers and the single
   reset. Never start a parallel reader or supply a standalone service ID.
5. A watchdog skip, missing or extra boot, wrong cause, pressure excursion,
   lost contact or conflicting evidence stops further work. Follow the
   [session recovery procedure](#pi-session-ownership-expiry-and-reconnect)
   with the **original** transaction. For a stop before any flash request,
   check the empty journal request list, zero transitions, matching
   `unchanged_release_sha256`, bench exit and independent release status.
   The session failed and earned no SAFE result. Once a request exists,
   require verified release restoration, SAFE 30/30, normal permissions,
   unchanged protected state, no remaining
   processes and final independent status. Unresolved recovery blocks both
   applications. Retain both raw logs and reset reports, the journal,
   `roundtrip.json` and `timing.json` for review. Assess actual elapsed time
   and setup overhead separately. A restored failure still fails.

### LAB-18 attended open-air 2104

The ordinary timed pilot requires the `timer_2104=1` image marker and live probe before an open-air run. [PressureHome](#reduced-threshold-automatic-home) uses a mutually exclusive marker and grant. Earlier reports without timer evidence remain historical. Keep their original verdicts. A new candidate needs a separate review of its passive image pin before use.

Each successful start sets the next paired deadline. At 20 Hz, print and refuel starts must be at least 25,000 µs apart. Refuel preparation may start 2 ms early. The final eligibility check still requires fresh pressure, both timers idle and the full interval elapsed. A pressure wait can lengthen the train. The firmware checks the stopped one-shot and update flag, including the final pulse. The existing pressure recovery trigger remains independent of that completion check. In queued traces, `pulse_end` marks observation of completed timer operation. It cannot establish electrical edge time, physical valve motion or liquid volume.

Each queued result includes the wrapping TIM5 timestamp `start_us` and the timer completion observation `done`. The reader checks all 20 completions and 19 intervals and compares elapsed time on the two clocks. It reports `min_start_gap_us` and `completed_timers`. A full idle capture can retain raw trace frames with a failed spacing verdict. Inspect the original collector report and log. A failed train admits no repeat. A valve timer failure inhibits dispatch and resume. Clear cancels queued work and requires settled tasks and idle timers before it releases the latch. Do not replay interrupted work automatically.

The open-air version of test 2104 uses the existing interleaved production dispense queue. The pressure-regulator home routine references the print and refuel syringes and checks both home outcomes. Targets are 1.0 psi print and 0.5 psi refuel. The train requests ten alternating cycles at 20 Hz, with print and refuel pulse widths of 1,300 and 3,000 microseconds. A head-free outlet vents to atmosphere on each pulse. Fresh pressure below the target band can legitimately delay subsequent pulses.

The optional FULL firmware selector 2149 enters these operations directly. It records initial pressure settling on each channel, readiness before and after the refuel quiet delay, and the MCU timer-start tick at each pulse. The initial pilot allows up to 15 seconds for each setpoint, 15 seconds for readiness at each pulse and 90 seconds for the complete train. Each wait ends as soon as the regulator is ready. These are provisional limits for the head-free fixture. Record which limit fired if the train cannot complete. The 20 ms sample age rule applies at every start. The historical slip and pressure-recovery counts remain diagnostic observations on this fixture. On exit, the MCU cancels incomplete dispensing, pauses regulation and checks for closed regulator valves and an idle printer. The normal GOODBYE shutdown vents, disables the motors and closes the regulator valves.

Inspect a collected JSON report on Windows with `env\Scripts\python.exe tools\pressure_cadence_report.py <report.json>`. It checks the ordered result inventory, handshake, 20 successful alternating starts, per-start age and wait accounting. It reports lateness against both the current scheduled pulse and the original 25 ms spacing, so rebasing the scheduler after a slow recovery cannot hide accumulated delay. Times with fresh but unready pressure, times with a stale sample as the only observed blocker and times with overlapping or unknown conditions have distinct totals. A wholly healthy train can report zero freshness waits. Timer-start timestamps describe MCU command timing. Droplet delivery requires a separate physical measurement.

The separate `Attended-2104` entry point defaults to one train on LC-001. At entry the attending operator confirms both pressure sensors are connected, no head is fitted, the unobstructed outlets can vent safely, pressure starts at ambient, the regulator drives can home, the gripper is empty, the envelope is clear and the emergency stop is within reach. The fixed Octopus, Pi USB port 3-1, BOOT/RESET and UART connections must stay in place. Reset and vent must be safe throughout. Grant at most 45 minutes and reserve the last ten for recovery.

Prepare an untagged bench-only child of the reviewed Windows revision with only `firmware/artifacts/LabCraft_firmware.bin` changed to the verified Pressure output from that source. Compare the committed blob to the build and retain both hashes externally. Keep Production on the integration branch. Preview locally before publishing the candidate. A tagged release, an ignored file and a working-tree edit cannot substitute for a candidate. The passive and open-air grants remain separate.

Dry-run the exact untagged build with the existing Windows command:

```powershell
$candidate = git rev-parse HEAD
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --pi-host $piHost --run-id $runId --dry-run
```

For example, preview four trains on Ethernet entirely offline with

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --pressure-trains 4 --pi-host 192.168.0.78 --run-id $runId --dry-run
```

For an approved session, replace `--dry-run` with `--execute --operator $operator --expires-utc $expiresUtc --ssh-identity-file $key --output-root $evidenceRoot --attended-confirmation $confirmation`. Use the operator's current confirmation for this fixture. For one train the accepted text is `I authorize one attended open-air 2104 on LC-001`. For 2–10 trains, supply `--pressure-trains N` (wrapper `-PressureTrains N`) and replace N in `I authorize N attended open-air 2104 trains on one image on LC-001` with the exact count. The grant covers one image and workload. Changes of candidate, fixture or count require a new grant. Take expiry from the grant time. The command runs status, isolated sync and validation, writer exclusion, one candidate flash and strict SAFE, then repeats the probe, FULL train and verification. It finishes with verified v1.3.1 restoration, SAFE and final status. The v1.3.4 tag carries the same firmware bytes. Check installed identity and recovery evidence independently before activation.

The Pi consumes a fresh SQLite permit before each FULL START. Every SAFE probe must first return the expected 2104 trace capability, build stamp and retained MCU boot count. Repeats also require the live Pressure capability. The MCU emits build and boot again and waits for the first run-specific RESUME before homing. The Pi renews permission on correlated progress frames while the grant is active. A 1.5-second MCU deadline stops admission at the timer and cancels the diagnostic if renewals cease. The Windows command sends a heartbeat on the existing SSH connection. EOF or three seconds without a heartbeat requests closure. The Pi owner survives the client to perform recovery. A reset, fault, incomplete trace, failed shutdown or insufficient time ends the series. A failed train keeps its failed verdict after successful restoration.

After idle, the Pi validates the trace export before permitting another train. Windows replays it and checks hashes and unique run IDs. Both regulators operate on every train. Pressure records one detailed channel at a time, starting with refuel and alternating with print. Each train rehomes both syringes. Home results include controller start, seek and backoff steps, release time and endpoint. The report includes elapsed milliseconds to software movement and to rises of one and five raw sensor counts during initial settling. A value of `-1` means unavailable. Those counts are observations for comparison with idle noise. Pulse positions and vent GPIO state describe commands. They cannot prove mechanical motion or delivery. These trains do not stage a syringe near its limit or qualify automatic homing during dispensing.

Use the original roundtrip receipt with `-StatusOf` or `-CloseOf` for reconciliation or revocation. An emergency stop takes priority over software close. Raw probe, pressure results and any crash checkpoint are under the external Pi session's `attended-2104` directory. The Windows report includes the timing analysis and final released-state proof. The initial session qualifies only this fixture and workload. [Session capability design](hil_development_cycle_audit.md)

#### Reduced-threshold automatic home

M1B.3A uses a bench-only child carrying the exact PressureHome build pinned as `REDUCED_HOME_IMAGE`. Use the normal preflight, writer exclusion, release recovery and attended fixture rules above. Start with the separate passive service check on this candidate with motor power inhibited. Review restoration and status before enabling the two regulator drives. Keep both outlets empty and unobstructed. Never fit a head or move a syringe by hand for this test.

Preview each stage offline from the clean bench revision with a unique run ID.

```powershell
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --production-service-candidate $candidate --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --reduced-home --pressure-trains 1 --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --reduced-home --pressure-trains 2 --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
```

For attendance and recovery, use the same execution options and time bounds as the ordinary pilot. The wrapper forwards `-ReducedHome`. The open-air grants are distinct.

1. `I authorize one attended reduced-threshold refuel home during 2104 on LC-001`
2. After reviewing the first trace, operator observations and released-state proof, obtain a new grant. `I authorize two attended reduced-threshold 2104 trains, refuel then print, on LC-001`

The exact image, SAFE probe and FULL admission must agree on the mode. The live marker is `home_2104=1` with `pr_qual=1`, `trace_2104=1` and the channel bound to that train's permit (`h_port=1` refuel, then `0` print). A reboot or incorrect order blocks continuation. The ordinary timer-only grant cannot run this build. No automatic retries.

Each train uses the normal two reference homes, pressure targets, widths and ten alternating pairs. During setup and before the automatic trip, controller positions are limited to 12,750 print and 7,400 refuel. The selected first pulse must be inside 11,000–12,200 print or 5,800–6,800 refuel. The diagnostic observes one early crossing 120 steps above that position after two to eight completed pairs. It checks that both selected limit inputs and the vent are inactive before invoking the existing step-limit path. The normal home routine owns the return stroke. There is no write to the 100,000-step limit, real position counter or switch inputs. A missing crossing stops the trial before pair nine. The queued train has a 12-second deadline. This limit is specific to the bench workload.

Only after the refuel trigger, the revised PressureHome build allows print to reach 13,150 steps for the remainder of that trial. Refuel stays capped at 7,400. When testing a print home the print cap remains 12,750. The summary reports the resulting print limit as `pcap`. The offline reader uses the original bounds before the trip and for historical captures without this field. See [the first hardware observations](tmc2208_production_reliability_plan.md#1b3a--early-step-limit-home).

The first seven pulse results carry the automatic home observations as `h_*` metrics. The offline reader reports completed pairs, milliseconds from trip to closure and closure to fresh readiness, delay to the next selected start, and whether the partner resumed first. Both starts are forbidden until the home closes the vent. The unaffected print channel can then run on its own readiness while refuel recovers. Require a fresh selected sample after closure within the default target band and before its next start. The detailed recorder samples every other control iteration outside the blocking home. Require a pressure drop in the recovery interval, ten matching start/end event pairs on that channel, the full timer evidence on both channels and idle teardown. Treat truncated or ambiguous records as failures. On any failure stop, retain evidence, restore the released image and require SAFE 30/30 and final status. Do not proceed to full stroke or switch qualification.

**Failure evidence.** The controller latches the first guard observation while the trial is active. In a failed 2104 summary, `why` identifies the cause, `ch` is the affected port (0 print, 1 refuel), and `pos` and `cap` are controller steps. `at` is the wrapping HAL tick in milliseconds. `age`, `valid` and `live` describe the sample age in milliseconds, validity and session authority. Only interpret the age with a valid sensor. `started` and `done` are timer counts at the fault. `was` is the pre-failure phase (1 train, 2 homing, 3 recovering, 4 ready). The last timer may finish between this observation and idle teardown. Its completion cannot erase the fault.

Once the printer, valves and regulators are idle, a frozen recording can be exported with a failed verdict while authorization and safety checks remain valid. Abort, lost authority, unsafe teardown or unavailable data can prevent export. Windows preserves the raw report inside the roundtrip receipt and records the failed train separately in `failed-pressure-2104.json` under the session root. `timing.json` records the path and digest or the extraction error. The diagnostic file distinguishes a captured trace, a recorder at capacity, an absent trace and unusable chunks. The original failure remains authoritative. Do not treat these observations as a passing train or automatically repeat the trial.

### Staged automatic home

LAB-119 is an attended LC-001 **bench-only** test. The two single-channel images each require their own inhibited service check and powered grant. Use refuel first. Review that result and restored status before starting print. Each image must match its pinned SHA-256 in `tools/hil_pilot_contract.py`. The app stays closed, the gripper empty, the work area clear and the E-stop accessible. Keep both outlets head-free and unobstructed, both pressure sensors connected, both syringes free to home and the shared TMC2208 wiring unchanged. Keep the same sole Octopus on USB 3-1. Follow the [attended workflow](#lab-18-attended-open-air-2104) for operator, identity, expiry, heartbeat, recovery and evidence.

Preview locally from the corresponding clean bench branch. Set `$port` to match its image. These commands do not access the Pi.

```powershell
$port = 'refuel'
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run --production-service-candidate $candidate
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run --open-air-candidate $candidate --staged-home $port
```

1. With motor power inhibited throughout, run the approved passive suite. Leave both extent switches released. No manual switch access or timed prompt is needed. Check sample timing (1054), pressure at ambient (2210), TMC2208 initialization (2090) and rejection of 1049. Keep power inhibited through release restoration.
2. Review the passive result, verified release and final status. The Pi requires the immediately preceding session to have closed on the same boot with all four passive checks passed on the same machine, commit and image, and verified restoration. With a separate attended grant, enable both regulator drives using the normal procedure. Keep hands clear throughout. Both extent inputs must be released before either initial home. Never manually operate the switches during a powered trial.
3. The existing 2149 SAFE probe and FULL admission both require the matching `limit_2104` and `l_port` markers. Home both regulators. Keep the other regulator idle. Vent the selected channel for at least 250 ms at ambient pressure. Move from the home backoff position 100 to **absolute** position 70,000 at a requested 5,000 steps/s. Require a completed direct move with matching step counts, no contact and a stationary low STEP output within the 25-second move budget. Close the vent and allow at most 15 s for 100 ms of stable pressure. The revised print image requires the target ramp to finish and fresh readings within 2,468–2,556 counts (about 1.0 ±0.05 psi). An ordinary excursion restarts only the 100 ms interval. Refuel requires normal readiness within 2,067–2,083 counts. Early contact, stale or rejected pressure, and unsafe pressure stop the test. Stay below position 95,000 through the first pulse start.
4. Pulse only the selected outlet at a requested 20 Hz. Print uses 1.0 psi, 2,500 µs and a maximum of 1,300 starts. Refuel uses 0.5 psi, 3,000 µs and a maximum of 1,000 starts. Both have an 80 s train limit. The three required starts after recovery count toward both bounds, so at most 1,297 print or 997 refuel pulses can complete before the home in a passing run. Stop on lost progress, stale or unsafe pressure, loss of authority, failed timer, wrong input or ambiguity. Inhibit further STEP toggles on contact or at position 100,000. Require one matching natural automatic home, a pause and vent, switch release, a return to 100 within 12 s, fresh pressure recovery within 10 s and three completed continuation pulses. Never extend travel to force a switch.
5. The 2104 summary counts timer starts and completions. `after` counts completed pulses before the home. `origin` is 1 for the normal step limit and 2 for confirmed switch contact. Results 2150–2152 record the three subsequent starts plus setup, trigger and recovery data. Only the initial print `settled` observation uses ±44 counts. Every print timer start and the post-home `sample` require normal readiness within 2,508–2,516 counts. The pressure trace starts at the trip. The regulator cannot sample during its blocking home. Both readers verify the pressure drop following closure and the three resumed pairs of start/end events. Inspect the raw receipt on failure. A failed or ambiguous record cannot qualify either trigger. Controller position is an estimate. The tests do not measure physical displacement or ejected volume.
6. Stop on failure. After every session require exact release restoration, SAFE 30/30 and an independent final status. Follow the recovery procedure above if any of these is missing. Never merge either bench artifact into a release.

### Multi-candidate SAFE pilot

The [Windows wrapper and session commands](pi_profiles.md#multi-candidate-safe-pilot)
bind the target UUID, absolute expiry, operator, two commit/image pairs and tagged
release. Each candidate comes from an immutable ancestor of the pushed supervisor
revision with the reviewed SAFE handlers. Both candidates and the release must
have distinct embedded build stamps. The Pi pins the supervisor's DFU helper,
HIL shell, collector, validator, state code and images outside both checkouts.

Before requesting a physical grant, use `Pilot-Lock-Status` against the deployed
checkout. Each result includes its installed and reviewed SHA-256. The pilot
repeats that check under its exclusive lock before changing firmware state or
opening GPIO. LC-001 can also qualify the reversible host policy below. The synced
development checkout and the protected deployment have independent revisions.
Production app startup and the updater share the lock for their lifetimes.
The repository's automatic DFU, manual DFU and reset entry points take the
same lock. The owner issues one single-use permit per request, bound to
the exact staged image. It records the permit's digest before starting DFU.

On the first candidate, the wired board's BOOT/RESET sequence must produce a
single STM32 ROM device. Each download selects its serial, physical USB port,
DFU-mode VID/PID (`-d ,0483:df11`) and flash address.
See the [dfu-util device and serial selectors](https://dfu-util.sourceforge.net/dfu-util.1.html).
A restore can recover a board still in ROM at the
previously witnessed serial and port. After each download, strict SAFE 30/30,
correlated host teardown and UART result 1006 (`fw_build_info`) must agree with
the image before the worker records an installed role. The build stamp
distinguishes the approved images. Git and SHA-256 identify their full bytes.

On LC-001, the ROM reports the shared descriptor `STM32FxSTM32`. The
`Safe-Pilot -BenchMode` grant binds the LC-001 machine UUID, the attended
Octopus on Pi port `3-1`, its wired BOOT/RESET and UART, and release `v1.3.1`.
The operator keeps this fixture and cabling under observation. A physically
substituted, identically programmed board on the same wiring cannot be
distinguished by this descriptor or by matching firmware bytes.

Candidate entry requires an empty STM32 ROM inventory before the wired reset.
The worker then checks that exactly one ROM appears with the recorded port,
bus, descriptor, revision and restricted usbfs access. It reads flash starting
at `0x08000000` for the full length of the expected installed image.
The expected predecessors for A, B, A and restoration are the release, A, B
and A respectively. A crash after downloading A still permits this check.
Both the read and the write select the DFU VID/PID, port, serial and USB
device number. The worker rechecks the enumeration after readback and
revalidates the live permit immediately before download. Device numbers can
change at the next deliberate reset. A target refusal or ambiguous transfer is
recorded in the Pi journal and prevents an automatic write to a replacement,
including during closure. The stage receipt records the predecessor SHA-256
and device number. The stage log records bytes read and elapsed milliseconds.
During the earlier release-only recovery, 367,968 bytes matched v1.3.1 in
6.45 seconds. The physical pilot will measure the cost on each candidate.

The normal order is A, B, A, release. A captured in-test reset on the first A
may proceed to B if the crash checkpoint matches the run, the controller is
still identified, the physical setup remains inhibited and the worker has
verified process cleanup. The owner then restores the release and preserves
the failed A verdict. Identity loss, missing evidence or expiry ends candidate
admission. A verified target and sufficient remaining authority are required
for recovery. Otherwise the journal leaves the printer in recovery-required.

Use the per-stage DFU, collector and validation timings, lock acquisition time,
and `preflight.pilot_preparation_ms` to account for pilot overhead. The Windows
report also records the observed crash-to-corrected-SAFE interval for an eligible
retest. Record operator time, approval, first setup and sync separately for
LAB-84. The first pilot exercises the optimized leg. The matched legacy controls
and owner review are part of the later benchmark.

### LAB-84 matched legacy comparison

The optimized reference on LC-001 is session
`46a905c8-38b6-47ce-9a41-5c514cfa0f01` at supervisor `d2537f03`.
It used A `0d6cf2b6`, B `6daeddb7`, A, and release `v1.3.1`. Four
downloads passed strict SAFE 30/30. The wrapper measured 259.788 s. The
first and final host status receipts were 325.114 s apart. The three
candidate stages took 63.600, 63.607 and 63.804 s. The four wired
identity/readback checks together took 26.174 s.

The [comparison command](pi_profiles.md#lab-84-matched-legacy-comparison)
runs the legacy restoration cadence on the same protected host, wired
fixture, artifacts and SAFE inventory. Each of the three roundtrips starts
from verified release and gives up custody after restoring release. The
current host exclusion and generic-ROM readback apply in both arms, including
the two additional legacy restorations. This controls for the fixture change
since the historical unguarded timing records. The Pi verifies the archived
optimized receipt and checks the inputs against it before bench entry.

One campaign UUID and UTC deadline cover the six planned firmware downloads.
Each leg has its own deterministic receipt, permits one candidate and closes
on the release. The next leg requires the preceding successful closure on the
same Pi boot, matching grant and exact released-state hash. Revocation on any
existing leg also blocks subsequent legs. The last ten minutes remain
reserved for recovery. Failed or ambiguous identity checks retain the
existing attended recovery procedure.

After SAFE passes on the final A, the separate timed retest uses the pinned
UART collector with plain SAFE under uninterrupted custody. It opens no DFU
permit and issues no BOOT/RESET command. Acceptance requires matching
artifact and evidence hashes, fresh correlated HELLO/GOODBYE and run ID, the
same MCU boot count in result 1041, the same build stamp in 1006, all 30
SAFE results, and an unchanged Pi boot, state and permit ledger. A failed
retest keeps its failed verdict through release restoration.

Record all three roundtrip durations, median/worst, time to first verdict,
per-stage DFU/readback and collector times, bench timings, and both gross
elapsed time and elapsed time after subtracting the Pi's `retest_excluded_ms`.
Use identical first-to-final status receipt boundaries for the primary
comparison, plus wrapper-to-wrapper timings. Relative improvement is
`1 - optimized / legacy`. The 25% target needs at least 433.486 s of
matched legacy elapsed at the status boundary, or 346.384 s at the wrapper
boundary. Retain orchestration gaps, count physical confirmations and record
setup, approval and operator-active time separately when observable. The
optimized status interval omits time before the first receipt, and its
operator-active time was unmeasured. Report those limits with any speedup.
Use the original receipts for timing. A replay measures receipt retrieval.

#### Measured LC-001 result, 3 December 2026

The optimized session saved **97.33 s (23.04%)** on the primary interval.
It missed the proposed 25% target by 8.28 s of optimized elapsed time. The
wrapper saved **135.75 s (34.32%)**. Both arms used one readiness grant.

| Measurement | Legacy three roundtrips | Optimized session |
| --- | ---: | ---: |
| First to final status receipt, comparison time | 422.44 s | 325.11 s |
| Firmware wrapper, comparison time | 395.53 s | 259.79 s |
| Elapsed outside the wrapper | 26.91 s | 65.33 s |
| First status receipt to first candidate verdict | 92.02 s | 119.11 s |
| Candidate SAFE stage, median / worst | 63.52 / 63.53 s | 63.61 / 63.80 s |
| Firmware downloads / verified restorations | 6 / 3 | 4 / 1 |

The legacy A, B and A roundtrips took **131.67, 131.90 and 131.66 s**
respectively (median 131.67 s, worst 131.90 s). The gross legacy status and
wrapper intervals were 424.16 and 397.25 s. The separately timed UART retest
accounted for 1.712 s. The optimized run spent 38.42 s longer outside the
wrapper. The first status-to-Validate receipt interval alone accounted for
27.37 s optimized and 9.35 s legacy. These intervals include time between
commands. Operator-active seconds and cold first-use setup cannot be
reconstructed from either set of receipts. Both runs reused built artifacts.
Using the observed mean candidate and roundtrip times with each arm's
remaining elapsed time held fixed gives an estimated break-even at two
candidates for this returning, configured bench. Only the three-candidate
case was measured.

The retest of A produced a fresh run ID (1039656598 after 1039654889),
the same MCU boot count (22) and the same UART build stamp. It passed strict
SAFE 30/30, completed the host handshake and used zero firmware downloads.
All six flash stages also passed the same 30 checks and matched their pinned
predecessors. The three journals closed. LC-001 ended production-ready on
`v1.3.1`, state revision 225, with normal access and zero related processes.
The tested comparison supervisor was `80f73144` and the campaign UUID was
`e225d936-b3f9-40b8-9230-dc28840e62ab`. The raw evidence, timing breakdown
and owner review are in [LAB-84](https://linear.app/labcraft-workspace/issue/LAB-84/validate-optimized-hil-loop-against-baseline-coverage-and-timing).

#### Timed Windows rerun

Use the [single Windows command](pi_profiles.md#single-command-timed-rerun-on-lc-001)
on the same returning LC-001 fixture with the original prebuilt A and B.
The primary interval runs between the first and final Windows Status receipt
timestamps. The recorded net legacy interval is 422.443922851 s and a 25%
reduction requires at most 316.83294213825 s. The secondary interval uses the
firmware wrapper's own stopwatch against 395.533151851 s. The separate
UART-only retest was already subtracted from both legacy figures.

The command records elapsed time and start offset for every wrapper, including
PowerShell startup and evidence collection. It also records its own elapsed
time from argument handling through comparison and the primary interval's time
outside the firmware wrapper. The command timer includes local image checks
before the first Status receipt. Grant preparation and operator-active time
are separate. A passing hardware run can miss the timing target.

The wrappers retain their existing preflight, lock trial, wired predecessor
readback, live build check, strict SAFE 30/30 and released restoration checks.
The matched verdict requires four ordered downloads, complete host handshakes,
equal protected invariants, normal access and an independent final released
Status. A failed prerequisite stops the pilot. After a successful initial
Status the runner attempts final Status even if a later phase fails. Windows
claims the evidence directory once, and the Pi rejects a reused timed pilot ID
even when launched from another evidence directory. Inspect the original
receipt after a disconnect. Keep failed timing evidence for diagnosis.

#### Single-command result on LC-001, 3 December 2026

One attended A â†’ B â†’ A run with supervisor `c0afcd97` took **272.56 s**
between Status receipts, saving **149.88 s (35.48%)** against the recorded
legacy run. This met the 25% target. All four downloads, including the closing
restoration, passed the same strict SAFE 30/30 inventory and host handshake.

| Timing boundary | Legacy | Previous optimized pilot | Single command |
| --- | ---: | ---: | ---: |
| First to final Status receipt | 422.44 s | 325.11 s | 272.56 s |
| Firmware wrapper | 395.53 s | 259.79 s | 259.52 s |
| Time outside the firmware wrapper within the Status interval | 26.91 s | 65.33 s | 13.04 s |
| First Status receipt to first candidate verdict | 92.02 s | 119.11 s | 78.08 s |

The complete Windows command took 274.74 s. It spent 1.93 s on initial
Status, 3.88 s on Sync, 5.54 s on Validate, 1.63 s on the lock trial,
259.73 s on the SAFE pilot including PowerShell startup, and 1.76 s on
final Status. Of the 52.56 s saved against the previous optimized pilot,
52.29 s came from time outside the firmware wrapper.

The three candidate stages took 63.53, 63.55 and 63.72 s (median 63.55 s,
worst 63.72 s). Release restoration took 63.34 s. The four verified predecessor
readbacks totaled 26.18 s. The session used one physical readiness grant and
closed on production-ready `v1.3.1`, state revision 233, with normal access
and zero related processes. These timings cover one returning, configured bench
run with prebuilt images. First-use setup, build time and operator-active time
were outside this measurement. The raw evidence and verifier for session
`77c6c04f-a6d3-44ea-a898-f51018f29ab3` are in
[LAB-84](https://linear.app/labcraft-workspace/issue/LAB-84/validate-optimized-hil-loop-against-baseline-coverage-and-timing).
