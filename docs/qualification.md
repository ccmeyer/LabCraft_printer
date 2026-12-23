# Machine qualification campaigns

**Attended physical qualification.** Use the [shared Pi procedure](pi_development.md) for development.
Confirm the actual machine, fixture, revision and granted operations. Example hosts,
commands and prior approvals confer no authority. Simulation cannot certify hardware.
Run command examples from the repository root.

For software-only work use the [Python HIL guide](../tools/qualification/hil/README.md).
For release coverage use the [release procedure](release_process.md#release-test-coverage).
Historical [XY development results](qualification_history.md) are separate from current acceptance.

## Qualification Campaign CLI

The qualification campaign runner executes multiple existing qualification manifests in sequence and writes a parent campaign report while preserving each suite's normal report folder.

Dry-run the default production rigorous campaign:

```bash
python tools/run_qualification_campaign.py --campaign machine_full_qualification_v1 --operator-prompts --dry-run
```

Run the campaign on the Pi serial port:

```bash
python tools/run_qualification_campaign.py --campaign machine_full_qualification_v1 --operator-prompts --port /dev/ttyAMA0
```

After the attending operator has given fresh authorization for the exact
campaign, known confirmation-only gates can be consumed without pausing for
another terminal response:

```bash
python tools/run_qualification_campaign.py --campaign machine_full_qualification_v1 --operator-prompts --preauthorize-confirmation-prompts --port /dev/ttyAMA0
python tools/run_qualification.py --manifest coordinated_xy_production_mres3_v7 --operator-prompts --preauthorize-confirmation-prompts --fixture coordinated_xy_production_mres3_envelope_clear --port /dev/ttyAMA0
```

`--preauthorize-confirmation-prompts` is opt-in and requires
`--operator-prompts`. It auto-resumes only the runner's explicit allowlist of
confirmation-only stages, including the coordinated XY envelope and bounded
crossing readiness gates. Every automatic response is retained in the raw and
normalized reports with `mode=preauthorized`. Prompts that require a physical
action remain interactive; these include evaporation-plate placement, manual
X/Y switch press/release, and gripper load/support/removal. An unrecognized
future operator gate is never automatically resumed and therefore fails closed
if the host has not been updated to classify it.
The option is not unattended authority and does not replace the fresh attended
confirmation, FULL-profile authorization, fixture checks, emergency-stop
access, or final firmware restoration required by the development workflow.

Interactive prompt time is excluded from the self-test hard deadline, and the
progress/activity watchdog timestamps are rebased when an operator responds so
a valid long pause cannot cause an immediate stale-progress failure.

Run the dedicated refuel-vacuum pressure-sensor qualification suite:

```bash
python tools/run_qualification.py --manifest refuel_vacuum_v1 --operator-prompts --fixture refuel_vacuum_dry_back_v1 --port /dev/ttyAMA0
```

Run the Milestone 1 legacy X/Y ISR timing suite only after confirming the full
gantry envelope is clear. It homes Z and XY, requires a passing 6 kHz safety
probe, and then executes the five 40 kHz measurement vectors:

```bash
python tools/run_qualification.py --manifest motion_timing_v1 --operator-prompts --fixture motion_clear_envelope_v1 --port /dev/ttyAMA0
```

Run the Milestone 2 normalized-cosine benchmark independently of motion with:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile SAFE --profile-lut-benchmark --out hil_reports/profile_lut_benchmark.json
python3 tools/run_qualification.py --manifest profile_lut_benchmark_v1 --machine-id LC-001 --raw-report hil_reports/profile_lut_benchmark.json
```

`--profile-lut-benchmark` explicitly selects P3 value `2039` and returns only
SAFE performance result `2030 profile_lut_cycle_benchmark_safe`. It is not
part of ordinary SAFE. The diagnostic performs no Stepper, Gantry, GPIO,
pressure, valve, or homing operation. It reports LUT and legacy cycle maxima
and means, speedup, short/long preparation cost, ARR error, interrupt-state
restoration, and a deterministic checksum. The manifest enforces the 180 MHz,
225-cycle maximum, 4x speedup, 1,800-cycle preparation, two-tick error, and
interrupt-restoration gates.

### Coordinated XY production closeout

Milestone 7 makes one coordinated-XY implementation permanent. Normal
`ABSOLUTE_XY` commands use the fixed-point TIM2 executor with MRES=3,
DEDGE enabled, multistep filtering disabled, one interrupt per active STEP
transition, and the 1,125-tick conditional late-rearm guard. Because DEDGE
makes both rising and falling transitions advance the driver, each transition
is one historical logical coordinate unit. `MotionUnitScale`
keeps application commands, stored positions, status, home distances, rates,
and acceleration in the historical MRES=2 logical units. The coordinated
planner therefore consumes logical active-edge counts and the unchanged
40 kHz / 140 kHz/s limits directly; no native complete-cycle conversion is
applied to this path. Ordinary cosine
profile X/Y/Z moves use the normalized LUT; homes, limit soft stops, P/R, and
alternate direct profiles retain their specialized paths.

The former complete-pulse scheduler placed a minor-axis rise/fall pair close
together and then left a long inactive gap. That shape was most visible on
the incident shallow vectors `(17100,4470)`, `(17100,2054)`, and
`(100,19574)`. The active-edge DDA now distributes every selected transition
over the master timeline: minor-axis gaps are respectively 3-4, 8-9, and
195-196 callbacks, including signed and axis-swapped forms, with no more than
one edge of cross-track error. At 40 kHz with the 90 MHz timer clock, ARR
remains 2249; callback load and nominal move duration do not increase.

X and Y retain independent STEP phases initialized from the output GPIOs.
Pause stops immediately when both STEP pins are low. If either pin is high,
the next valid timer interval emits and accounts the required cleanup falling
edge before entering the paused state, so no STEP output is held high during a
pause. Resume discards the old profile cursor and plans only the remaining
distance to the retained endpoint, starting at no more than 3 kHz and
accelerating under the original move's cruise and acceleration limits. Direct
X/Y/Z resume uses the same remaining-endpoint rule. Ordinary unpaused starts
retain their existing profile. Cancel, confirmed limits, and post-edge
scheduling faults continue to use the bounded STEP-low terminal path.

X and Y use an edge-aware, hardware-timed 15 ms confirmation path. Both edges
on PG6/PG9 feed EXTI; the first asserted edge masks only that line and arms its
independent TIM5 compare channel on the continuously running 1 MHz counter.
Any intervening edge is retained in hardware/software evidence and rejects the
old window. An input that ends high must then serve a complete new 15 ms
window; an input that ends low is safely unmasked. TIM5 publishes only a
confirmed axis, and the next direct-axis or coordinated motion interrupt uses
the existing STEP-low abort path. Motion-timer level samples cannot create or
advance an X/Y assertion candidate. If TIM5 initialization or arming is not
valid, an asserted candidate confirms immediately as the fail-safe behavior.
TIM5 channel 3 is reserved for the non-actuating 15,000-16,000 us diagnostic
timing check. Z/P/R retain their existing EXTI/software-timer and direct-step
sampling path, including Z's active-high/no-pull electrical configuration.
The pressure-regulator PG13/PG14 inner switches retain their independent 15 ms
deferred notification.

The production timing contract uses a 2,600-core-cycle active-handler
regression budget and a 3,500-cycle post-motion terminal-handler budget. The
active budget is the 2,134-cycle worst case measured after the active-edge
migration plus approximately 20% margin, rounded up. It is not the physical
40 kHz deadline: a 25 us active-edge interval is 4,500 core cycles at 180 MHz,
so the regression budget retains 1,900 core cycles of raw interval margin.
Zero deadline misses, at least 450 timer ticks of measured slack, the
1,125-tick conditional-rearm guard, and zero pending-at-rearm observations
remain the scheduling-safety gates. Terminal work occurs once after the final
STEP edge while TIM2 is stopping. Pre-handler and full-IRQ timing remain
diagnostic evidence rather than independent acceptance limits.

The supported coordinated-motion selectors are now:

```bash
python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-production-mres3-suite --timeout-ms 300000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_production_mres3_v7.json
python3 tools/run_qualification.py --manifest coordinated_xy_production_mres3_v7 --operator-prompts --fixture coordinated_xy_production_mres3_envelope_clear --fixture coordinated_xy_production_mres3_limit_crossings_ready --machine-id LC-001 --raw-report hil_reports/coordinated_xy_production_mres3_v7.json

python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --motion-pause-resume-suite --timeout-ms 180000 --status-only-timeout-ms 120000 --out hil_reports/motion_pause_resume_v1.json
python3 tools/run_qualification.py --manifest motion_pause_resume_v1 --operator-prompts --fixture motion_pause_resume_envelope_clear --machine-id LC-001 --raw-report hil_reports/motion_pause_resume_v1.json

python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-shallow-edge-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_shallow_edge_v4.json
python3 tools/run_qualification.py --manifest coordinated_xy_shallow_edge_v4 --operator-prompts --fixture coordinated_xy_shallow_edge_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_shallow_edge_v4.json

python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --direct-xyz-lut-suite --timeout-ms 240000 --status-only-timeout-ms 120000 --out hil_reports/direct_xyz_lut.json
python3 tools/run_qualification.py --manifest direct_xyz_lut_v1 --operator-prompts --fixture direct_xyz_lut_envelope_clear --machine-id LC-001 --raw-report hil_reports/direct_xyz_lut.json

python3 tools/run_selftest.py --port /dev/ttyAMA0 --profile FULL --coordinated-xy-camera-transition-suite --timeout-ms 180000 --status-only-timeout-ms 120000 --out hil_reports/coordinated_xy_camera_transition_v4.json
python3 tools/run_qualification.py --manifest coordinated_xy_camera_transition_v4 --operator-prompts --fixture coordinated_xy_camera_transition_envelope_clear --machine-id LC-001 --raw-report hil_reports/coordinated_xy_camera_transition_v4.json
```

Production selector `2097` now emits results
`[2087,2088,2089,2090,2098,2106,2107,2105]`. Result `2098` proves TIM5 is running at
1 MHz, channel 3 services a 15 ms deadline within 15,000-16,000 us, the timing
infrastructure has no failures, and ten clean production moves produce no X/Y
confirmations. Results `2106` and `2107` run six two-second pause/resume cases
each at the application maxima (40 kHz coordinated XY and 30 kHz direct Z),
require STEP-low stable holds, exact 3 kHz fresh-plan starts, endpoints, enabled
outputs, exactly one bounded TMC ENN rearm plus a 130 ms powered settle per
resume, and at most 25 logical units of post-run home drift. Each axis first
performs an unmeasured settling home so the measured
reference and post-run homes share the same calibrated coordinate frame.
Status telemetry is enabled only across the XY and Z motion windows so the
focused run also provides a real cadence gate. Operator-gated result `2105`
then performs one bounded physical
crossing per axis at 3 kHz. Each axis starts at the normal 100-step home
backoff, receives only a 200-step command toward the optical trigger, must
report the correct terminal axis with both STEP outputs low and no more than
50 post-edge steps, and must release/home successfully before the next axis.

The completed Z speed-ladder experiment selected the existing 30 kHz logical
rate and 140,000 logical steps/s^2 acceleration for production. Its firmware
selector (`2199`), TIM10 diagnostic hooks, and report code have been removed.
Manifests `z_speed_ladder_v1` through `v3` and catalog rows `2190` through
`2197` remain archived for raw normalization of retained historical reports;
they cannot launch hardware and consume no MCU flash.

Only the normal `Debug` firmware image is built and versioned. The former
`MRES3_Diagnostic` configuration and its separate binary were removed. The
headless build script exits before copying an artifact when compilation fails,
so `firmware/artifacts/LabCraft_firmware.bin` cannot be silently replaced by a
stale failed-build output.

Before loaded-rack use, run the shallow-edge suite with non-dispensing test
heads and a clear envelope. Then perform 20 attended rack operations: five
pause-to-Slot-1 unloads, five pause-to-Slot-2 unloads, five Slot-1-retreat to
Slot-4-approach transfers, and five reverse Slot-4-to-Slot-1 transfers. Home
XY after each five-operation block and require no more than 25 logical units
of drift on either axis. Finally run one attended four-head experiment and
apply the same drift gate. Stop immediately for collision, loss of holding
torque, abnormal sound, or visible gantry skew; do not return the printer to
unattended operation until all automated and physical gates pass.

Result `2099` includes `mf`, the bitwise OR of the exact per-move failure
masks, plus `am`, `tm`, `de`, `sg`, and `wd` timing/status maxima. A passing
run requires `mf=0`. The Windows HIL wrapper downloads and summarizes the JSON
report even when the remote self-test exits nonzero, so first-failure evidence
is retained locally instead of remaining only on the Pi.

Camera-transition result `2071` retains `fs` as its overall stage code and now
adds `mf`, the exact OR of measured coordinated-move failure bits, `ab=2600`,
and the observed active/terminal handler maxima `am`/`tm`. Thus a positioning
or home failure can report a nonzero `fs` with `mf=0`, while an active-handler
overrun reports bit 18 (`mf=262144`) without hiding the safe STEP/ownership or
home evidence. These fields are emitted by a bounded, host-tested formatter
and fit the existing result frame; result ID, name, and protocol layout do not
change.

Shallow-edge manifest v4 also expects result `2100`,
`coord_xy_terminal_timing`. Terminal-budget-only failures remain acceptance
failures but may continue because they occur after the final accounted edge
while TIM2 is stopping; every other failure remains fail-fast. The suite thus
collects 12 terminal samples at 10 kHz and 12 at 40 kHz whenever bit 19 is the
only anomaly. Metrics `tl*`, `ta*`, `tm*`, and `ob*` are the per-tier minimum,
integer mean, maximum, and over-budget count. For the same worst handler
sample, `cm`, `sm`, and `im` split common edge/schedule work,
timer/axis/event shutdown, and instrumentation; `pm` and `fm` report
pre-handler and full-IRQ time. `av` must remain zero so the three handler
stages exactly account for the terminal total. High `cm`, `sm`, or `im`
localizes handler work, while normal handler stages with high `pm`/`fm`
indicates IRQ/HAL or preemption latency. Manifest v1 remains archived.

The 40 kHz shallow tier is a requested active-edge cap, not a promise that a
finite move reaches that rate. With the production acceleration, the 17,100
master-edge vectors use a 36,986 Hz triangular peak (`ARR=2432`, start
`ARR=12160`) and the 19,574-edge vectors use 39,571 Hz (`ARR=2273`, start
`ARR=11365`). At 10 kHz both lengths reach the cap (`ARR=8999`, start
`ARR=44995`). These fixed expectations are independent of sign and axis swap;
an unknown tier/vector combination fails closed before its measured move.
Manifests v1 through v3 remain archived for historical normalization.

With `-CoordinatedXyShallowEdgeSuite`, the Windows wrapper defaults to a
240,000 ms self-test timeout and a 120,000 ms status-only timeout. Explicit
timeout parameters still override those suite defaults.

The recorded rollback baseline is source commit
`00be6ddf633e01f4d757725844af57ee8aa1eb3e` with firmware SHA-256
`02D74A4B24FFC40DEC07A4932B9A2B34D037B518DABFE2DBDB9FC4ABE68613D9`.
If any gate fails, stop rack testing and restore that source and its matching
binary together. Never combine firmware built from one revision with source
from another.

The active-handler rebaseline used shallow-edge maximum 1,964 cycles and two
production observations of 2,134 and 2,122 cycles. The retained production
rerun recorded zero deadline misses and 692 timer ticks of minimum slack in
`coordinated_xy_production_mres3_v4_20260817_145357.json`, SHA-256
`8DE50A087AC493E784607D835D8586FDD919B001BBD95068065B6615A4BD17A3`.
Its immediate rollback artifact is 332,760 bytes with SHA-256
`9A6A8A712AE6732D02D8F29BB172C10327474E4BC053C9F874F5C2F998A06127`;
the matching pre-rebaseline dirty source state is identified by binary-diff
fingerprint `824956a4cbfa79af0e80a5553d1303f9eb9108c8` over commit
`00be6ddf633e01f4d757725844af57ee8aa1eb3e`.

Superseded coordinated-XY manifests are marked `archived`. They remain usable
with `--raw-report` to normalize retained evidence, but are hidden from the
qualification UI, rejected by campaigns, and cannot launch hardware. Their
old self-test selector flags are no longer accepted. The command `feedHz`
parameter remains intentionally ignored by the current normal XY route; making
it authoritative is a separate follow-up because it changes motion behavior.
