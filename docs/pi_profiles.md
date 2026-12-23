# Pi qualification profiles and SAFE pilot

**These profiles are revision-specific.** Use the [shared Pi procedure](pi_development.md) for development.
Confirm the actual machine, fixture, revision and granted operations. Example hosts,
commands and prior approvals confer no authority. Simulation cannot certify hardware.
Run command examples from the repository root.

For a normal single SAFE round trip use [firmware and recovery](pi_firmware.md).
For Water use the [one-attempt procedure](hil_10p_water_pilot.md). The history
below gives the limits of each tested revision. Earlier authorizations, expiry
times and observations cannot be applied to another session.

## Multi-candidate SAFE pilot

For a specific bench profile, jump to [device previews](#app-and-device-previews-by-profile),
[Pressure and Water](#pressure-and-water-cases) or [inhibited tests](#admission-and-inhibited-tests).
Their admission criteria are distinct from this SAFE pilot.

For the A/B/A pilot, one owner grant covers LC-001, two reviewed commits, at most three candidate
flashes (A, B, A) and one verified release restoration. Confirm the inhibited
motor supply, depressurized fixture, clear envelope and reachable emergency stop
once at entry. On LC-001 also confirm the Octopus is the only STM32 target and
its USB cable on Pi port `3-1` and its BOOT/RESET and UART wiring will stay in
place throughout the session. Use the actual grant deadline, at most 45 minutes from approval.
The Pi reserves the last ten minutes for closure.

Preview the images locally. Check the installed app, updater, standalone DFU
helper and lock provider over SSH before requesting the physical session.

```powershell
$pilot = @{
  PiHost = '192.168.0.51'
  SshIdentityFile = 'C:\Users\conar\source\LabCraft_printer\verification_reports\pi_sil_codex_network_ed25519'
}
$grant = @{
  PilotMachineUuid = '29e9ecec-9fed-48e4-be7d-69d8e40bdea7'
  CandidateCommit = @('0d6cf2b69f127335e6826bfbcc06efcf6a654ea1','6daeddb761e4931aec8d5ba5d56e7d7e616f1fa1')
  ReleasedTag = 'v1.3.1'
}
.\tools\run_pi_development_firmware.ps1 @pilot @grant -Action Safe-Pilot -BenchMode -DryRun
.\tools\run_pi_development_firmware.ps1 @pilot -Action Pilot-Lock-Status
```

The installed-file check exits 0 for four matches, 2 for a missing or different
file and 1 for an unsuccessful inspection. On the dedicated LC-001 bench, use
the alternative host access policy for untagged development commits. Qualify
the installed policy at the synced revision using the following command.

```powershell
.\tools\run_pi_development_firmware.ps1 @pilot -Action Pilot-Lock-Status -BenchMode
```

This host-only check briefly reserves the printer, exercises standard and bench
credentials on the actual paths and restores access. It reports entry, contention
and exit times. The LC-001 pilot uses this policy and checks the full expected
firmware image on the wired target before each transfer.
See the [LC-001 provisioning and recovery procedure](pi_development_workflow_plan.md#lc-001-bench-mode).
For an attended, pre-download identity stop on the confirmed LC-001 port, use
the original report and a fresh recovery-only deadline:

```powershell
.\tools\run_pi_development_firmware.ps1 @pilot -Action Restore-Released -BenchMode -RecoveryOf $originalReport -ReleasedTag v1.3.1 -PilotExpiresUtc $recoveryExpiry -Operator $operator -Execute
```

After an explicit pilot authorization, run the documented development Status, Sync
and Validate workflow at the exact pushed supervisor commit. Set `$expiresUtc`
to the absolute UTC deadline agreed at authorization and `$operator` to the
attending operator. Start once from the same Windows worktree.

```powershell
.\tools\run_pi_development_firmware.ps1 @pilot @grant -Action Safe-Pilot -BenchMode -Operator $operator -PilotExpiresUtc $expiresUtc -Execute
```

Use `-StatusOf` or `-CloseOf` with the original Windows report to inspect or
close the session. On unresolved recovery, preserve the report and journal
and re-establish physical custody before starting a separate recovery.
See the [pilot identity and recovery contract](pi_development_workflow_plan.md#multi-candidate-safe-pilot).

## App and device previews by profile

For LAB-18, the [attended LC-001 pressure freshness diagnostic](pi_development_workflow_plan.md#attended-lc-001-pressure-freshness-diagnostic) uses one reviewed firmware revision, an additional UART-only sensor test and verified release restoration.

The [attended open-air 2104 pilot](pi_development_workflow_plan.md#lab-18-attended-open-air-2104) uses `--open-air-candidate` to home both pressure regulators and measure one queued print/refuel train by default. A Pressure build supports `--pressure-trains N` (1–10) under one attended, count-specific grant on one exact image. Each train homes both regulators. The first failure ends the series and starts recovery. Read the reports offline with `tools/pressure_cadence_report.py`.

The [early automatic home check](pi_development_workflow_plan.md#reduced-threshold-automatic-home) uses a separately pinned PressureHome image and `--reduced-home`. Only the attended refuel trial or the separately approved refuel-then-print pair may use this mode. There is no near-limit staging.

If the MCU rejects this test, review `timing.json` and the original roundtrip receipt. When a correlated 2104 failure is available, the timed runner saves `failed-pressure-2104.json` beside them with the first guard observation, available pulse records and any safely exported trace. A failed session still stops the series and requires verified released restoration.

The [attended head-free motion check](pi_development_workflow_plan.md#lab-94-head-free-motion-2002) uses `--motion-candidate` to qualify coordinated XY completion on LC-001. Selected 2002 homes Z, X and Y and checks three short moves with one rejected completion post.

The [app-to-MCU transport suite](pi_development_workflow_plan.md#app-to-mcu-transport-qualification)
uses the same session owner to run desktop reconnect and Clear Queue checks on
the combined firmware and app candidate. Preview it from the feature worktree:

```powershell
$run = [guid]::NewGuid().ToString()
$candidate = git rev-parse HEAD
$evidence = Join-Path $env:LOCALAPPDATA 'LabCraft\qualification\app-mcu'
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --app-mcu-candidate $candidate --output-root $evidence --dry-run
```

The preview is offline. The attended command, fixture conditions, evidence
fields, and extension procedure are in the linked workflow. If an attended
session closes early, inspect `windows_attendance` and
`remote_roundtrip.attendance` in its `roundtrip.json`, together with the
release SAFE and final status receipts.

To preview the [passive Production checks](pi_development_workflow_plan.md#passive-production-checks)
on the same inhibited fixture, use a pinned Production or Pressure candidate and this offline command.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --production-service-candidate $candidate --output-root $evidence --dry-run
```

For HIL-6E Pressure v2 and v3 passive service, standard 2104, app startup and
app sustained, the timed preview must show `candidate_waits_for_idle_status: true`.
Only the first candidate SAFE waits for idle queue status after HELLO.
See the [shared startup contract](pi_development_workflow_plan.md#shared-pressure-v2-startup)
and [framework audit](hil_6e3b1_audit.md).

For the M4.5C and HIL-6E Pressure images, `cp2102_capture: true` means the attended run
also needs the separate USART1 debug cable connected to the Pi. Confirm the
[debug adapter and evidence requirements](pi_development_workflow_plan.md#pressure-performance-capture)
before granting a passive session or a separate open-air 2104 session.
Inspect `debug-reader.stderr` for controller fault messages even if the run aborts.
The M4.5C recorder build keeps one timing summary when the collector repeats
its initial HELLO for the same run. Continue to reject missing generations
or nonzero flags. The passive and powered grants remain separate.

The [HIL-6D timing example](../tools/qualification/hil/README.md#replay-a-delayed-pulse)
uses synthetic data. The [HIL-6E.3d.2 bench candidate](pi_development_workflow_plan.md#pressure-performance-capture)
requires `recorder_version` 3 and `cp2102_capture` true in its dry run.
Version 2 remains pinned for the earlier HIL-6E image. The M4.5C recorder
uses version 1. Keep Production on the integration branch. An offline
preview grants no permission to flash or operate the printer.

## Pressure and Water cases

The [attended app pressure checks](pi_development_workflow_plan.md#attended-app-pressure-checks)
reuse the recorder image and isolated app runner. Use `--startup-candidate`
for one dry vacuum transition and `--sustained-candidate` for one 200-pair
open-air command. Each needs its own fixture confirmation and grant. The
dispense timeout runs on the host. Read the loss-of-link procedure before use.

Both actions use the [reviewed Python pressure cases](../tools/qualification/hil/README.md#attended-pressure-cases).
Check the expanded `hil_pressure` plan in the timed wrapper's dry run. Review
`timing.json` after restoration. A `review` outcome requires investigation
before qualification sign-off. The offline simulator and replay CLI have no live mode.
The [two-test session simulator](../tools/qualification/hil/rehearsals.md#two-test-sessions-in-simulation)
exercises a verified restart with one simulated installation and restoration.
[HIL-8E.2](hil_8e2_simulation.md) adds the offline `powered-v1` profile
with the SAFE collector, simulated post-vent evidence and reset refusal checks.
[HIL-8F](../tools/qualification/hil/rehearsals.md#c03-and-c04-with-pressure-v4)
uses `powered-v2` to rehearse the same two app tests with Pressure v4.
Both profiles run locally with simulated devices.
[HIL-8G](../tools/qualification/hil/rehearsals.md#standalone-pressure-v4-simulation)
adds separate `simulate startup --pressure-v4` and `simulate sustained --pressure-v4`
runs with the same application checks. Hardware admission remains closed.
[HIL-8E.3a](hil_8e3a_qualification.md) adds a local rehearsal of
the separate C01 and C02 campaigns. See the [offline commands](../tools/qualification/hil/rehearsals.md#rehearse-c01-and-c02).

[HIL-9G](hil_9g_c01.md) prepares one motor-inhibited C01 on the
[HIL-9F candidate](hil_9f_candidate.md). All six cases still support
[offline preview and replay](../tools/qualification/hil/recordings.md#pressure-v5-qualification-replay).
[HIL-9I](hil_9i_c02.md) binds the open-air C02 to the verified
v5 C01 run and its restoration. [HIL-9K](hil_9k_c03.md) binds C03
startup and dry vacuum to the owner-reviewed v5 C02 receipt and release.
[HIL-9M](hil_9m_c04.md) binds the sustained C04 to the exact reviewed
v5 C03 journal and restored baseline. [HIL-9O](hil_9o_d12.md) binds
one combined D01+D02 session to the reviewed v5 C04 and its restoration.

From the clean image-only bench branch, preview the committed bytes locally with

```powershell
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --c01-candidate $candidate --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --c02-candidate $candidate --dry-run
```

[HIL-9T](hil_9t_four_wells.md) rehearses four tracked wells and
history lookup on Windows. It provides no Pi command or physical grant.
[HIL-9U](hil_9u_array_fixture.md) extends the offline rehearsal to
Print Array startup and parking with the proposed water fixture.
[HIL-9W](hil_9w_array_integration.md) integrates the Pause and
positioning fixes and tests the complete four-well sequence offline.
[HIL-9X](hil_9x_rack_array.md) starts with a simulated Water head
in rack position 1 and checks pickup, printing, park and return.
[HIL-9Y](hil_9y_rack_integration.md) integrates the rack correction
and checks that interrupted transfers stay blocked until review.
[HIL-9Z](hil_9z_water_round_trip.md) combines simulated slot 1 pickup,
four wells, history traffic, park, return and D05 resource review. If
clearance is uncertain, stop for Conary. Physical qualification stays open.
[HIL-10A](hil_10a_water_geometry.md) verified LC-001's saved rack
and shallow plate calibration and replayed that route on Windows.
The collector has no live device connection.
[HIL-10B](hil_10b_water_session.md) rehearses one connection from
Home through printing and shutdown, with simulated release recovery.
[HIL-10C](hil_10c_attended_water.md) adds a local D04 preview
and exercises the attended permission checks with a simulated printer.
D05 observations share that session. D04 execution remains disabled.
[HIL-10D.1](hil_10d1_loaded_stop.md) keeps an interrupted Water
session blocked across a restart until the head and withdrawal are resolved.
[HIL-10D.2](hil_10d2_rack_integration.md) integrates inspected Home
and a separately confirmed return when the liquid is unverified. The
application review cannot release an interrupted HIL session.
[HIL-10E](hil_10e_water_application.md) exercises the application's
threaded serial reader with a simulated printer. If a transfer is interrupted,
stop for Conary. The original owner can rehearse a release-only close after
a separate inspection confirms an empty gripper, the head back in slot 1
and safe clearance. The interrupted test remains failed. Live D04 stays closed.
[HIL-10F](hil_10f_development_water.md) runs the Water route in a
separate Qt worker with an isolated development store and four scripted
observations in one session. Losing the worker leaves recovery blocked.
[HIL-10K](hil_10k_water_resume.md) verifies that the Water array
waits for fresh queue and regulator reports after Resume before moving
to the next well. [HIL-10L](hil_10l_water_connection.md) rehearses
one guarded connection and a separate inspection after the original
worker stops. [HIL-10M](hil_10m_monitored_water.md) exercises the
same route with the Pi session journal, recorder checks and release
verification offline. A failed print stays failed after recovery.
[HIL-10N](hil_10n_water_launcher.md) connects the Pi launcher and
rehearses the four Water wells and synthetic history searches using the
simulated reader. [HIL-10O](hil_10o_water_stage.md) verifies a
binary-only Water stage and adds UART, predecessor and recovery checks
for a separately approved bench trial. [HIL-10P](hil_10p_water_pilot.md)
connects the timed supervisor and Windows replay for a single D04 session
including D05 observations. The local stage leaves admission closed.
[HIL-10R.7](hil_10p_water_pilot.md#attended-procedure) uses one chat
reply for readiness and the attended grant. Watch the Pi as soon as you
reply. The three Pi prompts cover first Open, pickup and return. Each
allows 29 seconds. The display process exits before access cleanup.

For Windows-only D01–D03 simulations, see the
[dry regulator rehearsals](../tools/qualification/hil/rehearsals.md#dry-regulator-rehearsals).
They use a synthetic peer and have no Pi action. [HIL-9C](../tools/qualification/hil/rehearsals.md#d03-vacuum-recovery-replay)
rehearses a proposed return to ambient during D03. Even successful
simulations stay on review pending firmware and hardware evidence.

[One monitored D01+D02 session](pi_development_workflow_plan.md#combined-d01-and-d02-on-lc-001)
shares the installation, connection, authorization and restoration. Preview
D12 with `--d12-candidate`. D03 has its own [monitored vacuum hold](hil_9q_d03.md). [HIL-9P](hil_9o_d12.md#hil-9p-setpoints) tests
up to 4.5 psi on each port. Review fixture margin and stop limits first.

HIL-8H adds the [separate C03 and C04 app qualifications](pi_development_workflow_plan.md#standalone-pressure-v4-apps-on-lc-001).
Preview C03 startup, C04 sustained dispensing, D12 dry regulators or D03 dry recovery below.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --c03-candidate $candidate --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --c04-candidate $candidate --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --d12-candidate $candidate --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --d03-candidate $candidate --dry-run
```

On the unpinned v5 stage, C01 through C04 and D12 should show `reviewed_image: true`.
All five should show `admitted: false`. Production on integration remains
ineligible. A separately approved bench child may pin exactly one case.
The other v5 cases must refuse that child as an image-only stage.
See the [C01 procedure](pi_development_workflow_plan.md#c01-on-lc-001)
before requesting any access. [HIL-8E.5a](hil_8e5a_restoration.md)
checks candidate history through the last SAFE and verifies v1.3.1
startup separately. The original failed C01 remains closed to C02.

[HIL-8E.6](hil_8e6_c02.md) defines the ten-pair C02 check.
The first C02 remains failed. [HIL-8E.7a](hil_8e7a_diagnostics.md)
corrected the startup diagnostic check. [HIL-8E.7c](hil_8e7c_c02.md)
bound the v3 repeat to the passive C01 restoration at revision 748.
That repeat failed on a rejected pressure sample. The
[C02 procedure](pi_development_workflow_plan.md#c02-on-lc-001)
requires the reviewed v5 C01 predecessor and a fresh attended grant.
The [shutdown venting rule](hil_8e7g_c02.md#c02-shutdown-venting-note)
records a single verified print rebound as a note. The v4 capture passes
offline under this rule. The spike investigation is closed. The original
failed sessions stay on record.

## Admission and inhibited tests

The single-action pressure procedure covers one action per grant.
The [simulation](hil_8c_session_review.md) and [inhibited demonstration](hil_8e1_powered_session.md#what-the-demonstration-proved)
have different evidence. The measured reset in the latter applies only to
that image, fixture and procedure.

[HIL-8D.2](hil_8d1_inhibited_pair.md#hil-8d2-bench-review) stages two
motor-inhibited passive suites with one intervening reset. Review the
[attended procedure](pi_development_workflow_plan.md#inhibited-pair-on-lc-001)
separately. The preview reads only local Git objects.
For [HIL-8D.2a](hil_8d1_inhibited_pair.md#hil-8d2a-observer-preflight),
the bench lock trial includes the CP2102 check under the same identity
as the paired reader. Require the matching commit and adapter in
`inhibited_observer` before requesting attendance.
The [HIL-8D.2b investigation](hil_8d2b_gpio_cleanup.md) explains
the separate reset and bench exit failures, the local GPIO fix and the
required helper update before another trial.
[HIL-8D.2c](hil_8d1_inhibited_pair.md#hil-8d2c-startup-and-watchdog-checks)
requires pin resets on both candidate startups, unchanged watchdog history
and four live tasks at every SAFE check on that candidate. The v3 plan
uses the [HIL-8D.2e candidate](hil_8d1_inhibited_pair.md#hil-8d2e-candidate-and-guarded-verification).
The [HIL-8D.2f check](hil_8d1_inhibited_pair.md#hil-8d2f-read-only-watchdog-check)
requires two matching reads of the software-start watchdog setting during
the initial release readback. It adds no reset. Host preflight cannot verify
the board setting. The fresh attended grant must include this read.
The integration branch keeps admission closed.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host offline.invalid --run-id ([guid]::NewGuid().ToString()) --inhibited-pair-candidate (git rev-parse HEAD) --dry-run
```

Expect `admitted: false` on the Production integration branch. Only the
separately reviewed bench revision can match both the image and parent
pins. Even `admitted: true` grants no permission to publish, access the
Pi, flash, reset or run a test.

Both heartbeat receipts list gaps over 1.5 seconds. Each valid Pi read must
finish within three seconds of the last accepted heartbeat. A late batch closes
the session and starts recovery. For slow reads, the [heartbeat margin investigation](pi_development_workflow_plan.md#heartbeat-margin-on-lc-001)
explains how to check when the SSH input became readable.

## LAB-84 matched legacy comparison

Use the LC-001 `$pilot` and `$grant` values above. Choose one campaign UUID
while preparing the grant and retain it for reconciliation. Preview all three
legs locally. After a single attended comparison grant, run Status, Sync,
Validate and the same host lock check. Run the comparison once and finish
with read-only Status. Keep evidence in the external output directory.

```powershell
$comparisonId = [guid]::NewGuid().ToString()  # save this value with the grant
.\tools\run_pi_development_firmware.ps1 @pilot @grant -Action Safe-Pilot -BenchMode -LegacyComparisonId $comparisonId -DryRun
# Within the authorized time window
.\tools\run_pi_development_firmware.ps1 @pilot @grant -Action Safe-Pilot -BenchMode -LegacyComparisonId $comparisonId -Operator $operator -PilotExpiresUtc $expiresUtc -Execute
```

Each leg performs its own Windows/Pi preflight, flash, SAFE, exact release
restoration, SAFE, postflight and bench exit. The third leg also runs the
pinned SAFE UART collector on A under its existing lease. A repeat request
uses the original leg receipt. `-CloseOf` with any existing leg report
revokes the remaining campaign. Inspect a disconnected leg with `-StatusOf`
and preserve the original timing evidence. See the
[measurement boundaries and acceptance criteria](pi_development_workflow_plan.md#lab-84-matched-legacy-comparison).

#### Single-command timed rerun on LC-001

Use the recorded 422.44 s legacy baseline. Save a fresh run ID with the grant
and preview the pinned images and steps offline from the Windows worktree.

```powershell
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host $pilot.PiHost --run-id $runId --dry-run
```

After one attended SAFE grant, use its operator and absolute UTC deadline
(at most 45 minutes from approval, including the ten-minute recovery reserve).
Reuse the previewed ID for this single command.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host $pilot.PiHost --ssh-identity-file $pilot.SshIdentityFile --run-id $runId --operator $operator --expires-utc $expiresUtc --execute
```

The command runs Status, Sync, Validate, the installed lock trial, A → B → A
with one verified release restoration, and final Status. It prints the external
evidence directory and writes `timing.json` with each phase, the complete
command duration, and both matched comparisons. Use `--output-root` to choose
an absolute evidence directory outside Git. On interruption, inspect that
directory and use the original firmware receipt with `-StatusOf`. A run ID
can start the physical pilot only once.

Exercise the single-grant crash-to-retest sequence offline from the worktree root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q','tests/test_hil_safe_pilot.py','tests/test_pi_hil_session.py','tests/test_hil_crash_retest.py')
```

The offline suite uses fake transport for all DFU and serial calls. See the
[timing fields and pilot readiness criteria](pi_development_workflow_plan.md#lab-83-timing-and-offline-crash-retest).
