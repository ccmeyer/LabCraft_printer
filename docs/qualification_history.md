# Qualification history and legacy commands

**Historical reference only.** These commands may upload files, flash or actuate hardware.
Use the [current guarded workflows](pi_development.md) for development. Do not run legacy launchers for autonomous qualification.

## Older prompt handling

The raw self-test and legacy HIL pass-throughs use the same explicit option:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --preauthorize-confirmation-prompts --out hil_reports/selftest.json
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_hil_windows.ps1 -PiHost 192.168.0.29 -Profile FULL -PreauthorizeConfirmationPrompts
```

## Shallow-angle legacy launcher

Run the focused shallow-angle flash/HIL workflow only on the designated,
operator-attended LC-001 machine after confirming non-dispensing heads and a
clear motion envelope:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_hil_windows.ps1 `
  -PiHost 192.168.0.33 `
  -Profile FULL `
  -CoordinatedXyShallowEdgeSuite
```

## Firmware HIL + Camera Benchmark

Run full firmware checks + Pi flash + selftest + optional camera benchmark:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_hil_windows.ps1 `
  -PiHost 192.168.0.29 `
  -Profile FULL `
  -CameraBenchmark `
  -CameraBenchmarkCycles 100 `
  -CameraBenchmarkExposureUs 20000 `
  -CameraBenchmarkFlashDelayUs 5000 `
  -CameraBenchmarkFlashWidthUs 1000 `
  -CameraBenchmarkNumDroplets 1 `
  -CameraBenchmarkAttemptTimeoutMs 250 `
  -CameraBenchmarkMaxNewFrames 6
```

Outputs in `hil_reports/`:

- `selftest_<timestamp>.json`
- `selftest_<timestamp>_camera_benchmark.json` (when benchmark enabled)

### Production-path gripper refresh FULL HIL

Milestone 4 adds an operator-gated two-layer qualification for deferred gripper
refresh. It first runs the ordinary FULL flash/self-test lane, then exercises the
public production command sequence (safe 1 psi print-pressure setup/readiness,
`CLOSE_GRIPPER`, print profile `p1=1`, real print-only dispense boundaries,
profile disable, and calibration profile `p1=0`) before selector `2599` runs
firmware rows `2510`-`2513`.

Prerequisites are Windows OpenSSH (`ssh`/`scp`), the Pi checkout and virtualenv,
an existing `local/machine_identity.json` on the Pi, the dummy blocked head,
the evaporation plate, and an operator present for the complete run. Start it
from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/run_gripper_refresh_hil_windows.ps1 `
  -PiHost 192.168.0.33
```

The wrapper requires an explicit `RUN` confirmation before flashing. It uploads
the exact qualification Python/JSON files, uses an interactive SSH terminal for
fixture and support prompts, and downloads the selected run under
`hil_reports/m4_gripper_refresh_<timestamp>/` even when qualification fails.
That directory contains `production_path.json`, `raw_selftest.json`,
`report.json`, `summary.csv`, and exported trace/plot artifacts.

The production-wire check requires a fast pre-expiry dispense, a host-observed
`3000..7000 ms` delay between the dispense that claims a pending refresh and the
next dispense, and two fast dispenses after a 31-second `p1=0` window. Its
setup uses existing production commands to regulate print pressure to 1 psi and
requires fresh status showing the regulator active and within the firmware
ready band before dispense timing begins. Its failure path disables the profile,
deregulates print pressure, and falls back to `CLEAR`; it never releases, turns
off, or shuts down the gripper before the operator support prompt. If SSH
cannot allocate an interactive terminal, rerun from a normal PowerShell console.
If the Pi identity is missing, restore the machine's existing identity rather
than creating an ad-hoc value for a qualification run.
For key-based SSH, add `-IdentityFile path\to\pi_key`; the option is passed
through to both the ordinary FULL runner and the selected qualification.
The upload loop is compatible with the Windows PowerShell 5.1 included with
Windows; no PowerShell 7-only path APIs are required.

The camera benchmark supports `flash_only`, `print_then_flash`, and
`coordinated_flash` modes. `flash_only` defaults to one warm-up trigger cycle
before counted qualification cycles. Use
`--camera-benchmark-min-trigger-period-ms N` to enforce a minimum trigger
start-to-start period during rate characterization. `coordinated_flash`
defaults to a 5000 ms gripper refresh period with a 500 ms pump pulse; use
`--camera-benchmark-coordinated-gripper-refresh-ms 10000` for a softer overlap
test. The benchmark artifact includes a `classification` block separating
firmware missed flashes from camera detection misses, and aborts early after 5
consecutive edge timeouts by default. Run the coordinated flash lane directly
on the Pi when you want to exercise flash capture while pressure regulation,
valve actuation, and gripper refresh are active:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --camera-benchmark \
  --camera-benchmark-mode coordinated_flash --camera-benchmark-order post_selftest \
  --camera-benchmark-cycles 20 --camera-benchmark-min-trigger-period-ms 100 \
  --camera-benchmark-coordinated-gripper-refresh-ms 5000 \
  --camera-benchmark-coordinated-gripper-pulse-ms 500 \
  --out hil_reports/camera_capture_coordinated_flash.json
```

### Archived coordinated-XY development record

The Milestone 4 through Milestone 6 material below is retained as the design
and HIL history. Its diagnostic build commands and retired selector commands
describe historical artifacts and must not be used to launch current firmware.

The Milestone 4 gated coordinated-executor suite completed its corrected 3 kHz
qualification. It remains an explicit regression suite and still requires a
clear motion envelope plus manual verification of both limit inputs:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-executor-suite --out hil_reports/coordinated_xy_executor.json
python3 tools/run_qualification.py --manifest coordinated_xy_executor_v1 --operator-prompts --fixture motion_clear_envelope_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_executor.json
```

`--coordinated-xy-executor-suite` explicitly selects P3 value `2049`. Before
any motion, it disables both XY motors and requires manual press/release
verification of each physical limit input. A failed input check aborts the
suite. After hands are removed, it homes Z and homes X/Y sequentially at a
reduced 3 kHz/1 kHz rate, moves to `(5000,5000)`, and runs short X-only,
Y-only, equal, asymmetric, pause/resume, cancel, and injected-limit cases at
3 kHz. The operator must keep the entire motion envelope clear, stop
immediately on unexpected contact, and report whether the equal and asymmetric
ramping paths appear straight.

The Milestone 5 candidate enables normal `ABSOLUTE_XY` routing through the
coordinated TIM2 executor while retaining the compile-time legacy override.
It is a 3 kHz integration candidate only; do not use it for production-speed
motion before Milestone 6. Run the operator-gated normal-route suite with:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --normal-xy-route-suite --out hil_reports/normal_xy_route.json
python3 tools/run_qualification.py --manifest normal_xy_route_v1 --operator-prompts --fixture coordinated_xy_physical_limit_v1 --machine-id LC-001 --raw-report hil_reports/normal_xy_route.json
```

`--normal-xy-route-suite` selects P3 value `2059` and emits results `2050`-
`2057`. The suite disables XY before manual X/Y pressed/released checks, homes
Z and then X/Y at reduced rates, temporarily caps normal XY motion at 3 kHz,
and exercises normal-route completion, status cadence, pause/cancel recovery,
legacy direct-axis paths, and bounded physical X/Y limit crossings. Each
physical-limit move starts at `+100` and cannot command past `-100`. Stop the
suite immediately for aggressive contact, travel beyond that 200-step window,
abnormal sound, or reset.

Pressure is qualified separately after removing the motion fixture and
installing the approved closed-loop fixture:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --pressure-regulator-suite --timeout-ms 240000 --out hil_reports/pressure_regulator.json
python3 tools/run_qualification.py --manifest pressure_regulator_v1 --operator-prompts --fixture pressure_closed_loop_v1 --machine-id LC-001 --raw-report hil_reports/pressure_regulator.json
```

The ten-test pressure suite takes longer than the generic 90-second FULL
window; retain the explicit 240-second host timeout so settling progress is not
mistaken for a stalled diagnostic.

Milestone 6 qualifies the normal coordinated route at production speed while
the approved closed-loop pressure fixture is installed. The suite uses P3
selector `2069`, emits results `2060`-`2068` plus focused investigation result
`2070`, stops before every later row after
the first failure, and retains the configured 40 kHz X/Y cap:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-performance-suite --timeout-ms 900000 --out hil_reports/coordinated_xy_performance.json
python3 tools/run_qualification.py --manifest coordinated_xy_performance_v1 --operator-prompts --fixture pressure_closed_loop_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_performance.json
```

After a failed post-40 kHz home reference, run the focused direction-isolation
gate before rerunning the full suite:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-x-direction-suite --timeout-ms 300000 --out hil_reports/coordinated_xy_x_direction.json
python3 tools/run_qualification.py --manifest coordinated_xy_x_direction_v1 --operator-prompts --fixture pressure_closed_loop_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_x_direction.json
```

This selector emits only result `2070`; it cannot continue into the ordinary
40 kHz geometry, raster, camera-repeat, or pressure-stress rows.

To distinguish a cold camera-vector/ownership transition from cumulative
driver loading, run the shorter camera/home transition selector:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-camera-transition-suite --timeout-ms 180000 --out hil_reports/coordinated_xy_camera_transition.json
python3 tools/run_qualification.py --manifest coordinated_xy_camera_transition_v1 --operator-prompts --fixture motion_clear_envelope_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_camera_transition.json
```

Selector `2078` emits only result `2071`. It homes Z and then X/Y, uses the
qualified 5 kHz route to position at `(8916,30500)`, executes exactly one
40 kHz camera-ratio round trip through `(500,500)`, and immediately starts the
bounded legacy X home. The result records exact coordinated pulse/callback
totals, both X enable-output states, STEP-low/ownership state, the raw X limit
state, bounded-home phase/outcome/accounting, and final legacy TIM2 evidence.
It does not actuate pressure or continue into any other Milestone 6 row.

To isolate the complete 40 kHz geometry row from all preceding speed tiers and
the focused X-direction workload, run:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-40khz-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_entry_lateness.json
python3 tools/run_qualification.py --manifest coordinated_xy_40khz_v1 --operator-prompts --fixture motion_clear_envelope_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_entry_lateness.json
```

Selector `2077` emits the existing result `2064` plus timing-evidence results
`2072` and `2073`. It performs the normal
Z and sequential X/Y reference homes, runs the exact ten-move 40 kHz geometry
row, performs the existing bounded post-row X/Y homes, restores the production
rate caps, and exits. It does not run the 5-30 kHz tiers, result `2070`, raster,
camera-repeat, or pressure cases. Result `2072` correlates each TIM2 callback's
earliest user-code IRQ timestamp, Gantry-handler entry, pending-update state,
and the timestamp immediately after `HAL_TIM_IRQHandler()` returns. Metrics
include callback/sample counts (`i2`/`s`), missing correlations (`mi`),
pre-handler maximum/mean (`ph`/`pa`), full software IRQ maximum/mean
(`fm`/`fa`), non-terminal full-path maximum (`ax`), terminal full-path maximum
(`tf`), pending-correlated pre/full maxima (`pp`/`pf`), pending count/streak
(`pu`/`ps`), and saturation (`sf`).
This timing begins at the first TIM2 user-code instruction; it does not include
hardware exception-entry latency before the C handler starts or exception
return after the final timestamp.

The coordinated profile applies its cosine to velocity squared and transforms
the result into the fixed-point timer-period LUT. With the default 140,000
steps/s2 setting, the 40 kHz ramp is 10,000 master steps and its calculated
smooth-envelope peak is approximately 131,100 steps/s2. Each 20,000-step
selector-2077 leg still reaches the exact 40 kHz target at the phase join; this
corrects the former ARR-cosine profile's approximately 443,900 steps/s2 peak
without silently lowering the focused test rate.

Result `2073` captures TIM2 `CNT` and `ARR` beside that first DWT timestamp,
before HAL dispatch and without calling HAL or FreeRTOS. It reports callbacks
(`i2`), valid/missing entry samples (`s`/`mi`), maximum/mean entry counter
(`cm`/`ca`, in 90 MHz timer ticks), pending-correlated maximum (`pm`), entries
at or above the diagnostic 128-tick threshold (`lc`), maximum positive
inter-entry schedule overrun (`dm`, in 180 MHz core cycles), status
synchronization mode (`sm=0` for the production critical section), saturation
(`sf`), status-synchronization lock failures (`lf`), and timeout (`to`). It also
retains the first failed movement leg as failure-valid (`fv`), terminal reason
(`tr`: 0 none, 1 completed, 2 canceled, 3 X limit, 4 Y limit, 5 planner fault),
coordinated limit-abort request count (`la`), and raw limit observation count
(`ra`). Successful rows report all four failure fields as zero. The evidence
result passes when coverage is complete and unsaturated; it does not weaken
result `2064`'s zero-pending gate.

Selector `2076` provides the diagnostic-only status-synchronization arm:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-status-sync-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_status_sync.json
python3 tools/run_qualification.py --manifest coordinated_xy_status_sync_v1 --operator-prompts --fixture motion_clear_envelope_v1 --machine-id LC-001 --raw-report hil_reports/coordinated_xy_status_sync.json
```

It runs the exact selector-`2077` geometry and homes but protects only the
status-metric reset/update/snapshot body with a dedicated statically allocated
FreeRTOS task mutex. Interrupts remain enabled during those calculations; the
mutex wait is bounded to 5 ms and any lock failure fails closed through `lf`.
Boot, selector `2077`, and all normal operation remain on the existing critical
section. An exit guard restores critical-section mode on every selector-`2076`
return path. This is an A/B diagnostic, not approval to make the mutex the
production default.

Selector `2075` is now retired and fails closed with
`gate=single_irq_superseded` before the fixture prompt or motion. The
one-interrupt software pulse combined DEDGE's two physical edges into one
planner event, so it was not a sound basis for validating TMC2208 operation.

The replacement diagnostic keeps the production two-edge executor and tests
the driver-supported reduction in microstep resolution. Build the distinct
MRES=3 image without overwriting the production artifact:

```powershell
powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config MRES3_Diagnostic -ArtifactFileName LabCraft_firmware_mres3_diagnostic.bin
```

After flashing exactly
`firmware/artifacts/LabCraft_firmware_mres3_diagnostic.bin`, run only selector
`2085` while an operator watches the clear gantry:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-mres3-20khz-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_mres3_20khz.json
python3 tools/run_qualification.py --manifest coordinated_xy_mres3_20khz_v2 --operator-prompts --fixture coordinated_xy_mres3_20khz_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_mres3_20khz.json
```

MRES=3 selects 1/32 microsteps instead of 1/64. Commands, configuration, and
status remain in the original MRES=2 logical units. The firmware converts at
the motor boundary: one complete high/low DEDGE cycle represents two logical
units, so native pulse-cycle count, rate, and acceleration are divided by two.
An odd signed displacement is truncated toward zero to the nearest reachable
coordinate; status reports that actual logical coordinate rather than the
unreachable request. The original ten-move coordinates, 40 kHz logical rate,
and 140,000 logical-units/s2 therefore preserve physical travel, speed, and
acceleration while producing 110,000 native cycles and 220,000 rise/fall TIM2
callbacks. Results `2080`-`2083` verify exact motion, complete IRQ/entry
coverage, 219,990 nonterminal deadline samples, and the intended TMC
configuration (`MRES=3`, `DEDGE=1`, `multistep_filt=0`). P/R positions must not
change.

The MRES=3 diagnostic image still rejects ordinary queued commands with all
motors disabled, rejects ordinary FULL requests before motion, and accepts
only SAFE plus selectors `2085`, `2084`, and `2086`. Its boot schedule remains
`FreeRunning`; selector guards restore the prior mode on every exit.

Selector `2084` runs the same scaled MRES=3 row but temporarily changes TIM2
from free-running scheduling to rearm-from-actual-edge scheduling:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-mres3-rearm-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_mres3_rearm.json
python3 tools/run_qualification.py --manifest coordinated_xy_mres3_rearm_v1 --operator-prompts --fixture coordinated_xy_mres3_rearm_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_mres3_rearm.json
```

For each nonterminal rise or fall, it installs the following ARR, emits the
STEP edge, stops TIM2, records any already-pending update, resets `CNT`, clears
the peripheral and NVIC pending state, and restarts the timer. This stretches a
late interval instead of compressing the next one. Result `2082` adds `rm`
(mode), `rc` (rearm count), `rp` (pending at rearm), and `rd` (maximum
edge-to-restart core cycles). Acceptance requires `rm=1`, `rc=219990`, `rp=0`,
complete deadline coverage, no missed deadline, and at least 450 timer ticks
of post-handler slack. Entry lateness (`cm`, `lc`, and `dm`) remains visible but
is diagnostic rather than a failure: rearming is intended to tolerate it.
Selector `2085` and diagnostic boot remain free-running.

Selector `2086` is the conditional late-only rearm diagnostic. It runs the same
MRES=3 ten-move row and leaves TIM2 free-running whenever a nonterminal physical
edge has more than 1,125 timer ticks (12.5 us) before the next update. If the
remaining margin is 1,125 ticks or less, UIF is already set, or CNT exceeds ARR,
it rebases the timer from the actual edge. Each measured move injects one bounded
late rising edge at a target 900 ticks of slack: the first cruise rise when a
cruise plateau exists, or the first deceleration rise at the peak when cruise
length is zero. This exercises the recovery branch ten times without altering
unmeasured positioning or homes. Result `2086`
reports decision, rearm, injection, slack, wait, timeout, and saturation evidence.
The intentional wait remains in raw IRQ and wall-duration telemetry but is
excluded only from the executor-body phase-cost gate.

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-mres3-conditional-rearm-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_mres3_conditional_rearm.json
python3 tools/run_qualification.py --manifest coordinated_xy_mres3_conditional_rearm_v3 --operator-prompts --fixture coordinated_xy_mres3_conditional_rearm_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_mres3_conditional_rearm.json
```

This selector is diagnostic-only. It restores the diagnostic image's
`FreeRunning` mode on every exit.

The v3 conditional manifest adds the zero-cruise peak fallback while preserving
the v2 result schema and strict gates. The v2 MRES3 manifests correspond to the
first isolated diagnostic implementation.
TIM2 modes 0/1 use a nonconditional ISR specialization with no mode-2 timer
sample, injection, decision, or intentional-wait bookkeeping. Mode 2 retains
all of those diagnostics. Selectors `2085` and `2086` continue through the
reverse leg and remaining pairs after a completed, internally consistent move
that fails only a timing/qualification gate. The result still fails strictly:
`2080` reports the failing-move count/mask as `qf`/`qm`, and `2082` reports the
first hard-stop mask as `hm` alongside `fv/tr/la/ra`. Timeouts, cancellation,
limit/planner termination, count/endpoint/checksum/state mismatches, incomplete
coverage, saturation, watchdog evidence, and communication/operator aborts
still stop immediately. Selector `2084` retains its original fail-stop policy.
The v1 and v2 conditional manifests remain available to normalize earlier
reports.

The production migration candidate uses the same logical-unit conversion,
programs all shared-UART TMC2208 drivers as MRES=3/DEDGE=1/multistep_filt=0,
and boots coordinated XY in `ConditionalLateRearm`. Synthetic late-edge
injection and its intentional-wait path are compiled only into the diagnostic
image. Selector `2097` exercises the production path without injection and
emits `[2087,2088,2089,2090]`:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-production-mres3-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_production_mres3.json
python3 tools/run_qualification.py --manifest coordinated_xy_production_mres3_v1 --operator-prompts --fixture coordinated_xy_production_mres3_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_production_mres3.json
```

Production acceptance requires exact native totals and callback coverage, zero
pending/deadline/reset/watchdog evidence, at least 450 timer ticks of deadline
slack, consistent conditional decisions, successful bounded homes, and normal
operator observation. Conditional rearm need not occur in a clean row; if it
does occur, pending-at-rearm must remain zero. Because synthetic injection is
compiled out, selector `2097` requires all injection counters to remain zero.
The terminal cleanup callback runs after the final physical STEP edge, so its
cycle cost is retained as candidate telemetry rather than a blocking
production gate; active callbacks and every real edge deadline remain strict.
The corrected production artifact is 351,856 bytes with SHA-256
`7EB588C49258F215046BB77C5E5A5518D4BCAAB550F1AFA32CB62E45E2A1A2C6`;
the matching diagnostic artifact is 354,272 bytes with SHA-256
`FBF650E6C6B309885FD4205C79C0613C2F129F822A6222ED7C12A418AD47B15B`.

Rollback before production HIL is the commit-`8a1cd3c4` production artifact:
351,832 bytes, SHA-256
`A0D40FD82EED36B8CECFF2A2B5E56499C95CF9B962029CB8D2A52F618F165A12`.
The production MRES=3/conditional-rearm checkpoint passed watched
SAFE/`2097`/SAFE with exact counts, zero X/Y drift, one clean natural rearm,
unchanged reset/watchdog counters, and a warning-free normalized report. The
single-axis X/Y/Z LUT migration is therefore authorized as a separate commit,
artifact, rollback point, and watched HIL checkpoint.

Checkpoint B now routes ordinary direct X/Y/Z moves using the cosine profile
through the same fixed-point normalized LUT as coordinated XY. The boundary is
deliberately narrow: direct homing and limit soft-stop moves, P/R motion,
coordinated XY, and the linear/min-jerk profile choices retain their existing
paths. App commands, opcodes, positions, targets, speeds, and acceleration stay
in legacy logical units. Invalid cursor preparation fails before motor enable;
an inconsistent runtime cursor stops the affected direct move without emitting
another untrusted edge.

Production selector `2096` provides the independent Checkpoint B HIL gate:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL \
  --direct-xyz-lut-suite --timeout-ms 240000 \
  --status-only-timeout-ms 120000 \
  --out hil_reports/direct_xyz_lut.json
python3 tools/run_qualification.py --manifest direct_xyz_lut_v1 \
  --operator-prompts --fixture direct_xyz_lut_envelope_clear \
  --machine-id LC-001 --raw-report hil_reports/direct_xyz_lut.json
```

The selector homes Z and XY, runs a 14,000-logical-unit cruise-capable move on
X and Y at 40 kHz and Z at 30 kHz, plus a 2,000-unit triangular X move at 40 kHz,
then homes again. Results `2091`-`2094` require exact MRES=3 native pulse and
LUT cursor coverage; `2095` requires both home sets to remain on the legacy
path, no P/R displacement, and the production MRES=3/DEDGE/filter settings.
This is a watched FULL motion selector and requires both switches released and
the complete direct X/Y/Z envelope clear.

The pre-HIL Checkpoint B production candidate is 356,824 bytes with SHA-256
`954B39FC4F0F01A0A3FFAB7E639EE48127FFC2034E1C946F732AB9B7E38ABC44`;
the matching diagnostic artifact is 359,224 bytes with SHA-256
`7D61C356EAC3A73EA369A2C1CAF5923D2F6A3184FC43C956BCC3466C5C5007B4`.
Targeted qualification tests pass 160/160 and the complete firmware gate passes
425/425 host tests plus both linked builds. Generated stack-use evidence reports
128 bytes for `Stepper::_stepTick()` and 24 bytes for the fixed-point sample
helper, within the existing 1,024-byte interrupt-stack reservation.

The first watched `2096` row on commit `c96338fd` completed 5/5 firmware
results with exact endpoints, pulses, cursor coverage, zero pending updates,
and normal operator-observed moves and homes. Its host cadence check failed
because the selector reset and paused status metrics around each sub-second
move; no individual window happened to contain a status frame. One aggregate
RAII-guarded window removed those per-move resets, but a second row showed that
the shared self-test result/progress emitter also reasserted the status pause
after every frame. The final selector-scoped correction resumes status after
each such emission only while the `2096` evidence window is active. Aggregate
result `2095` gates cadence and the host requires both progress-watchdog and
status-cadence checks. Its status-period limit is 125 ms because the nominal
50 ms status task can legitimately miss one slot while a measured result frame
holds the UART for up to 26 ms; watchdog age remains limited to 100 ms. These
were evidence-path defects; no motion code,
geometry, rate, or acceleration changed. The final production candidate is
357,224 bytes with SHA-256
`09A00B221816B73390666BB1A084EE7009DF9555072965E1F7C659B9683DF2FB`;
the matching diagnostic image is 359,640 bytes with SHA-256
`71CF16AF562D80C1B7E0801B33A80DFBF6A6BBCEF414F292704A6A80CDB4CE57`.

Checkpoint B is accepted on commit `5750b3ca`. Its final watched
SAFE/`2096`/SAFE bracket passed both SAFE inventories 30/30 and the focused
row 5/5. The row recorded exact endpoints, native pulses, and normalized cursor
coverage; zero pending, runtime/profile, abort, saturation, timeout, reset, or
new watchdog evidence; 82 status frames; a 114 ms maximum status period; and a
36 ms maximum status-watchdog age. Boot/fault/watchdog counters remained
`162/4/6`, P/R positions were unchanged, and the operator confirmed that every
move and home looked and sounded normal. `direct_xyz_lut_v1` normalized the
report as PASS with zero warnings or blockers. The normalized evidence is
`hil_reports/qualification/LC-001/20260813T200635Z/report.json`, SHA-256
`F5366BE042C76AA3EAAC6F73B76DDF8D7A29B43BDF185F88979D9DD04808AA34`.

The production MRES=3, conditional late-rearm, and direct X/Y/Z LUT migration
is complete. The remaining coordinated-motion work is the separately scoped
Milestone 7 cleanup and full regression/closeout—not another migration change.

The approved comparison is three SAFE-bracketed pairs in order `A-B`, `B-A`,
`A-B`, where A is selector `2077`/manifest `coordinated_xy_40khz_v1` and B is
selector `2076`/manifest `coordinated_xy_status_sync_v1`. Every B run requires
`sm=1`, `lf=0`, `pu=ps=0`, complete 440,000-callback coverage, `lc=0`,
`cm<128`, `dm<256`, and `fv=tr=la=ra=0`, plus clean cadence, watchdog, reset,
and home evidence.

First confirm that the `pressure_closed_loop_v1` fixture is installed and safe
at 1-2 psi and that the complete XY/Z envelope is clear. Both performance
selectors have exactly this one live confirmation. The manual X/Y switch
preflight and low-rate homing regression already passed after the bounded-home
diagnostic change, and no subsequent code affects switch reading or homing.
It automatically homes Z, then homes X and Y sequentially at 3 kHz/1 kHz before
the 5, 10, 20, 30, and 40 kHz ladder. Before the ordinary 40 kHz row, result
`2070` independently qualifies positive and negative X motion at 30/35/40 kHz,
including a 24,000-step reduced-acceleration 40 kHz case long enough to reach a
real cruise plateau, with bounded home-reference checks after every measured
leg. The other direction-isolation legs remain 20,000 steps.
It also covers the Milestone 1 vectors, the Z-up 16x24 raster, repeated
camera/home-ratio moves, and a final 40 kHz move while both pressure regulators
are active. Stop immediately for unexpected contact, abnormal sound, pressure
leakage, reset, or motion outside the documented envelope.

Outputs:

- Suite reports: `hil_reports/qualification/<machine_id>/<timestamp>/`
- Campaign report: `hil_reports/qualification_campaigns/<machine_id>/<timestamp>/campaign_report.json`
- Campaign CSV: `hil_reports/qualification_campaigns/<machine_id>/<timestamp>/campaign_summary.csv`
