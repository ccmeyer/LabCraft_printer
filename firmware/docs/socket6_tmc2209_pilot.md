# LC-001 socket 6 TMC2209 checkout

> Archived experiment at `6ae9437e`. The firmware selectors and fixture are retired. See the [consolidation inventory](six_driver_consolidation.md) for the current hardware and test matrix.

The first attended checkout establishes whether the Octopus can identify, configure and read back one BTT TMC2209 V1.3 on its own UART, and whether the firmware can service the PG15 interrupt while preserving the PG14 regulator limit. Leave MOTOR6 disconnected. An unloaded motor, a StallGuard threshold and a printer axis are three later qualifications.

## Wire the Octopus v1.1 with all power off

Isolate motor power and all board/USB backfeeds before fitting the carrier, changing jumpers or checking continuity. Use the board connector designators and meter the contacts before seating the carrier. Socket numbers in this guide are the **DRIVER** silkscreen numbers, which start at zero. DRIVER6 is next to **MOTOR6 / J13**.

| Connection | Exact setting for this fixture |
| --- | --- |
| BTT TMC2209 V1.3 | Seat it in **DRIVER6**. Align carrier EN with socket contact 1 (PD4) and VM with socket contact 16. Check GND and VIO against the board drawing. The module DIAG leg must be present and make contact with socket contact 18. |
| Private UART on PE1 | Fit the single UART link **J25C 7–8**. Contact 7 is DRIVER6_CS/PE1 and 8 reaches socket contact 4, the carrier's factory UART_RX/PDN contact (fourth along the control row counting EN). Leave carrier R10 in its factory open state. |
| UART wiring | The small **J25C 7–8 shunt** is the entire UART connection. Leave pin 9 and the exposed PDN pin free. No external pull-up, 3.3 V wire or breadboard is needed. |
| Address | Leave **J25A, J25B and J25D** open. Address 0 uses MS1=LOW and MS2=LOW. Leave the existing shared TMC2208 PDN harness isolated from PE1. |
| StallGuard DIAG to PG15 | With both **J22 and J23 unshunted**, run one plain jumper wire from **J22 pin 1** (DRIVER6_DIAG) to **J23 pin 2** (DIAG7/PG15). Leave **J34** empty. The board already has R32 (100 Ω) between this PG15 net and the J34 signal/filter. This connection uses the MCU side of R32 and needs no added series resistor. |
| Mechanical limit | J22 pin 2 leads to the existing PG14 regulator-limit circuit. Leave that limit switch and the connectors for drivers 0–5 as found. |
| Motor and debug | Leave **J13** empty and DRIVER7 empty. J13 contact order for a later motor checkout is 1=A1, 2=A2, 3=B2, 4=B1. Identify winding pairs by resistance with power off. Keep **J72** free. The pilot reserves PA13/SWDIO and PA14/SWCLK. The released firmware uses PA13 for its work LED. |

With the carrier out and power off, verify that J25C 7 and 8 are joined, that neither is shorted to 3.3 V, and that the link is isolated from the shared PDN harness. Identify J22 pin 1 by continuity to socket 6 contact 18. Identify J23 pin 2 by approximately 100 Ω to the J34 signal contact (pin 3) through R32. Check the plain wire end-to-end and confirm J22 pin 2 stays separate. [Octopus schematic, sheets 1–2](../../Documentation/Octopus_board/BIGTREETECH%20Octopus%20-%20SCH.pdf) · [Octopus v1.1 pinout](../../Documentation/Octopus_board/btt_octopus_1.1_pins.png) · [BTT carrier schematic](https://github.com/bigtreetech/BIGTREETECH-Stepper-Motor-Driver/blob/master/TMC2209/V1.3/Schematic/TMC2209%20V1.3-SCH.pdf)

The pilot leaves PE1 as an input between transactions. The carrier pulldown can take it LOW. Before each datagram the MCU leaves time for any previous reply to finish, drives a HIGH idle interval, then transmits HIGH and LOW. It returns PE1 to input after the last stop bit and searches for the driver's framed sync byte. TIM11 clocks transmit edges and samples PE1 four times per bit. The task decodes the captured reply after the interrupt handler releases the line. A missed timer deadline fails the exchange. No part of the frame requires a global interrupt mask. This checkout is for one driver on a dedicated pin with the bridge disabled. The first physical check is a valid register exchange with that wiring.

## First attended session

1. Start depressurized, with the gripper empty, the gantry stationary, Z supported and the E-stop within reach. Keep existing axes physically inhibited across reset, DFU and release recovery. The TMC2209 requires its normal VS motor supply and 3.3 V VIO for UART checkout. If the printer's inhibit removes VS from the entire board, resolve how to power the driver while keeping the other motors physically isolated **before** granting the session. A USB-only logic boot cannot establish UART failure on an unpowered driver.
2. Use the candidate checkout and the exact tracked MAIN flash image at its HEAD. Publish and sync that revision only with authorization. Follow the existing LC-001 bench preflight, lock, wired-target identification on USB port 3-1, and session expiry procedure. Allow one candidate download, plain SAFE 30/30, selector 1096 once, then one verified v1.3.1 recovery with SAFE 30/30 and bench exit. Keep ten minutes for recovery.
3. The dedicated selector checks that EXTI14 and EXTI15 still select port G, exercises EXTI15 once with a software interrupt while PG15 is LOW, and reads TMC2209 IOIN over PE1 at 19,200 baud, 8N1. It requires version 0x21, address straps LOW, ENN HIGH, STEP LOW and DIAG LOW. It reads GCONF and IFCNT, toggles only the step-input filter bit, verifies the new value and counter, restores the original and verifies both again. It records physical DIAG activity separately from the injected interrupt. A passing idle trace has zero extra edges. No code in this checkout generates socket 6 steps or enables its power stage. [TMC2209 register reference](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf)
4. In the session receipt inspect `socket6_config`, its raw rows 1006/1041/1096 and the two strict SAFE reports. A bad identity, timeout, CRC, wrong register readback, unconfirmed restore, unexpected edge, changed boot or failed teardown fails the check. Release recovery still runs under the session. If the driver's volatile GCONF restore was unconfirmed, keep J13 empty and power the carrier fully down after closure. Reflashing the MCU does not reset a still-powered carrier.

On a failed 1096 row, `why` records the first failing condition. For a UART error, `op` is the register address (128 means a GCONF write), and `pos` is the transmit bit or receive byte. `hi` and `lo` count samples while searching for the reply sync. `late` is the cycle-counter lateness at a missed deadline. The `gate` and `exit` values record ENN in bit 0 and STEP in bit 1. Both should be 1. A firmware or timing failure before a complete reply cannot establish a fault in the carrier wiring.

The local preview uses the untagged qualification branch and performs no SSH or flash:

```powershell
$checkout = @{
  Action = 'Safe-Pilot'
  PiHost = '192.168.0.51'
  BenchMode = $true
  CandidateCommit = (git rev-parse HEAD)
  ReleasedTag = 'v1.3.1'
  PilotMachineUuid = '29e9ecec-9fed-48e4-be7d-69d8e40bdea7'
  Socket6Id = [guid]::NewGuid().ToString()
}
.\tools\run_pi_development_firmware.ps1 @checkout -DryRun
```

Execution additionally requires the operator, SSH identity, actual expiry from the attended grant, the socket 6 confirmation and the wrapper's explicit execution option. The grant is exclusive to this candidate and cannot replay a download when the observer reconnects. [Session workflow](../../docs/pi_development_workflow_plan.md)

## Attended unloaded motor check (2196)

The isolated socket 6 uses the same J25C 7–8 jumper, J22 pin 1 to J23 pin 2 DIAG wire and reserved SWD pads as the register check. Connect the 1.8° bipolar motor at J13 with motor power isolated. Confirm the winding pairs, secure the motor body, leave the shaft uncoupled and clear, inhibit the other axes, support Z and keep the machine depressurized. The motor supply must switch independently of the Pi and MCU logic.

1. Start with motor power physically OFF. Use the normal Status, Sync, Validate and bench lock check for the exact untagged candidate. Preview the firmware wrapper with `-Action Attended-Socket6 -BenchMode -AttendedSocket6Id <uuid> -CandidateCommit <commit> -ReleasedTag v1.3.1 -PilotMachineUuid 29e9ecec-9fed-48e4-be7d-69d8e40bdea7 -DryRun`.
2. Use an attended grant including motor power isolation and the ten-minute recovery reserve. With the same ID, open the Pi operator terminal (`tools/service_motion.py <uuid>`). Run the same wrapper with the confirmed operator, SSH identity, external output root, UTC expiry and `-Execute`. The fixture confirmation is `Motor power is off for the unloaded socket 6 test`.
3. After candidate SAFE, the fixture prompt asks the operator to turn on motor power. Confirm with Y and Enter once the shaft is clear and the other axes are inhibited. The SAFE selector probe is passive. FULL 2196 requires a fresh correlated Pi-to-MCU lease. Only socket 6 receives STEP pulses. Watch for approximately 90° out and back. Direction depends on winding orientation.
4. The timer sends 800 pulses per leg at 1,000 pulses/s, with 16 microsteps. The bridge drops between legs. The carrier uses its external 110 mΩ sense resistors, internal reference and 180 mV sense range. These bound nominal current to 0.98 A RMS even at maximum current scale. Active current depends on the existing scale. The test reads back GCONF and CHOPCONF before moving and restores both with ENN high. It checks driver fault flags and the MSCNT half-cycle change and return. TIM11 stops on its pulse budget, a DIAG edge or level, or a missed task refresh. A lost Pi lease or cancellation stops further pulses.
5. The recovery prompt requires physically switching motor power OFF, even after an unsuccessful test. Keep Pi and MCU logic running. Confirm with Y and Enter for verified release restoration and SAFE. A declined or expired recovery gate retains bench custody. A fresh release-only grant with power confirmed off can recover the original session. The `socket6_motor` report records both pulse counts, three electrical phases and the disabled/restore witnesses. Record the operator’s observation separately. This unloaded run does not qualify a stall threshold.

## Attended unloaded SG_RESULT speed sweep (2710)

Use the same secured, uncoupled 1.8° motor at J13, with the other axes inhibited, Z supported and the independent motor-power cutoff within reach. Keep pressure at ambient. Begin with motor power OFF and keep Pi and MCU logic powered. The run uses the verified socket 6 wiring and the same driver current ceiling and microstep configuration as 2196.

| Commanded microsteps/s | Commanded shaft speed | Pulses in two seconds | SG_RESULT samples |
| ---: | ---: | ---: | ---: |
| 500 | 9.375 RPM | 1,000 | 8 |
| 1,000 | 18.75 RPM | 2,000 | 8 |
| 2,000 | 37.5 RPM | 4,000 | 8 |

The shaft runs in one direction for all three speeds, 2.1875 revolutions total. Each leg starts with 160 ms of energized standstill and ends with the bridge disabled. Sampling starts 400 ms into the constant-rate STEP train and repeats every 200 ms. Leave the shaft unloaded throughout.

TIM8 clocks STEP on its dedicated capture/compare interrupt while TIM11 clocks the driver's private UART. Each sample records the starting and ending pulse indices, actual driver status, TSTEP and raw SG_RESULT. The two indices bracket all three register reads. The runner requires consecutive windows to be separated by a full motor step, StealthChop active, standstill clear, no thermal/short flags and TSTEP within 20% of the expected internal-clock value. The MCU checks timing, pulse count and electrical phase travel. Reported RPM is commanded shaft speed. Repeated and zero SG_RESULT readings are valid observations. The test does not write SGTHRS, TCOOLTHRS or COOLCONF. [TMC2209 datasheet, StallGuard control registers and StealthChop tuning](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf)

Use the 2196 wrapper procedure with `-Action Attended-Socket6 -Socket6Sweep`, a fresh `-AttendedSocket6Id` and the exact sweep candidate. Preview with `-DryRun`. The separate execution confirmation is `I authorize the attended unloaded socket 6 speed sweep with motor power initially off`. The Pi checks the image, SAFE inventory and a passive selector probe before admitting FULL 2710. At the fixture prompt turn motor power ON, then answer Y. At the recovery prompt switch motor power OFF, then answer Y so the Pi can restore v1.3.1 and verify SAFE. Opening the session grants one sweep. Reconnecting gives access to its original result.

Inspect `remote_roundtrip.socket6_sweep.motion_validation.speeds` in the session receipt for all 24 readings, their pulse windows, TSTEP, DRV_STATUS, and per-speed minimum, median and maximum. Partial or invalid data fail the sweep and remain available in the raw collector evidence. An attended observation of smooth shaft motion complements the electrical readings. This sweep collects the unloaded reference for a later load experiment.

## Attended unloaded DIAG stop (2740)

Run two legs on the same secured, uncoupled motor at J13, in the same direction at 2,000 microsteps/s (37.5 RPM). Leave the shaft clear throughout. The previous eight unloaded SG_RESULT readings at this speed on LC-001 ranged from 144 to 176. The TMC2209 asserts its stall output when SG_RESULT is at or below twice SGTHRS in its active speed window. The two settings therefore bracket the observed unloaded range. [TMC2209 datasheet, register tables](https://www.analog.com/media/en/technical-documentation/data-sheets/tmc2209_datasheet_rev1.08.pdf)

| Leg | SGTHRS | Comparison | Expected evidence |
| --- | ---: | ---: | --- |
| Control | 32 | 64 | 4,000 STEP rising edges (1.25 turns), zero DIAG edges, then bridge off |
| Sensitive | 96 | 192 | One physical PG15 rising edge while armed, early stop, bridge off and the same pulse count after 100 ms |

The MCU checks that the bridge is disabled, the driver status has no fault or charge-pump undervoltage, and the initial 8-bit IFCNT is stable. Either value of the reset-history bit is valid. With the bridge disabled, it applies the sweep’s bounded current, 16 microsteps and StealthChop configuration, then writes TCOOLTHRS=0 followed by SGTHRS=0. Each UART write must advance IFCNT by one modulo 256. This dedicated bench test owns both write-only threshold settings for the session and leaves them at zero on verified cleanup. It restores the captured GCONF and CHOPCONF values. Each leg starts with 160 ms of settling, then at least 800 STEP pulses. Before enabling the DIAG speed window with TCOOLTHRS=500, the MCU checks for a healthy moving driver, TSTEP 300–450 and an even SG_RESULT in (64, 192]. If the readings have shifted outside this window, the run ends. Keep hands clear even if neither leg trips.

A passing summary records the initial count `ic`, the count after the four setup writes `base`, and the count after all thirteen writes `end`. For an initial count of 12, the expected values are 12, 16 and 25. The Pi verifies the same arithmetic across rollover. A missing or ambiguous write fails the run. If threshold setup has begun, the MCU disables the bridge and attempts both neutral writes on exit.

On a failed start, the summary names the check and reports its observed values. `gs` is the first GSTAT read, `ic` the initial IFCNT, `io` the IOIN snapshot, and `ch` and `cc` the initial CHOPCONF and later configuration-counter reads. An unavailable `gs`, `ic`, `ch`, `cc`, `gate`, `base` or `end` is 4294967295. Gate bits 0–5 are ENN high, STEP high, DIAG high, lease live, DIAG edge count changed, and trip latched. The admitted pattern is 9. The failure summary's `off` field samples the disabled bridge and low STEP after shutdown.

If a UART transaction fails, the summary preserves the first failure through cleanup. `op` identifies the transaction (18 is the TSTEP read). `phase` identifies the undriven quiet period (`quiet`), the first HIGH sample (`rise`), the second HIGH sample (`hold`), or the timed transaction (`frame`). Interpret `uart` as follows.

| Report | What the MCU observed |
| --- | --- |
| `line_low` | The wait completed and the PE1 input actually sampled LOW at the indicated HIGH check. |
| `wait_timeout` | A pre-frame wait reached its 25 ms limit before the check completed. |
| `motion_done`, `motion_timeout`, `motion_fixture`, `motion_off` | Motion permission ended because the train stopped, the leg deadline expired, the fixture guard failed, or ENN indicated a disabled bridge. |
| `timer_timeout`, `tx_time`, `rx_time` | The frame timer did not finish within 35 ms or missed its transmit/receive timing. |

`timer` independently records the first interrupt stop in the last attempted leg. Values are `budget` (all pulses completed), `step_timing` (TIM8 interval outside tolerance), `diag_input` (DIAG guard), `credit` (STEP watchdog), or `diag_irq` (PG15 interrupt). `none` means no interrupt stop was recorded. For a TIM8 stop, `dt` is the interval since the preceding TIM8 interrupt in MCU cycles (nominally 45,000 at 37.5 RPM). A timing or motion refusal does not establish the electrical state of PE1.

The private UART acknowledges writes through IFCNT. The MCU marks the window armed at the last stop bit of the enabling write. A DIAG edge at any point during a leg immediately cuts the STEP timer and disables the bridge. An edge before arming or in the control run fails the test. The initial software EXTI routing check runs with the bridge disabled and is excluded from both leg counts. The sensitive leg must stop within 200 pulses of the start of the enabling transaction. Each leg has a hard budget of 4,000 pulses. The first physical edge latches out further socket 6 motion until MCU reset. The existing Pi lease, 20 ms task watchdog and motor power isolation still apply.

During 2740, the motion task posts the current run ID, sequence and timestamp for the recurring `socket6_motor` progress report every 200 ms. The lower-priority status task sends the newest fresh report when the Pi UART is available. A notice expires after 200 ms, and teardown cancels any pending notice before emitting results. A matching reply from the Pi renews the 1.5 s motion lease. Only the supervising task can replenish the STEP timer’s 20 ms credit. A blocked sender can therefore coexist with a supervised driver read, while loss of the task or the Pi still stops motion.

On LC-001, candidate `0fbd7a90` reported `motion_off` at the first HIGH check of the sensitive TSTEP read, with exhausted timer credit and zero DIAG edges. The host regression injects a progress send after the 256-bit quiet wait (13.3 ms at 19,200 baud). An 8 ms blocking send reproduces the refusal. The actual send duration on LC-001 was not measured.

The receipt at `remote_roundtrip.socket6_diag_stop.motion_validation` includes the three verified IFCNT values under `write_counter`, both thresholds, SG_RESULT, TSTEP, driver status, counts at arming and stop, DIAG edges, the 100 ms hold observation, and MCU interrupt-handler entry to bridge-disable time. The 250 µs limit is for the handler. Shaft coast and electrical-edge-to-interrupt latency require independent instrumentation. This trial tests the stop path and provides no installed-axis load threshold.

Build with `-DiagnosticsProfile Socket6DiagStop`. The image at `firmware/artifacts/developer/LabCraft_firmware_socket6_diag.bin` has its own tracked candidate digest. Use the 2196 session procedure with `-Action Attended-Socket6 -Socket6DiagStop`, a fresh ID and the exact candidate. The grant phrase is `I authorize the attended hands-clear socket 6 DIAG stop test with motor power initially off`. At the first operator prompt apply motor power with hands clear and answer Y. At recovery switch motor power OFF, leave Pi and Octopus logic on and answer Y. The runner restores the release and verifies SAFE 30/30. A missing trip or bad reading ends the experiment without increasing sensitivity or requesting manual loading.

## Installed Y carriage on socket 6 (2750)

Use the qualified UART and DIAG wiring in DRIVER6. This attended selector makes one 20 mm outward command into dense foam using the already verified Y direction and scale. Remove the weighted sled. Leave the original Y drive and its shared UART harness in DRIVER1. The ordinary printer application still addresses DRIVER1 for Y.

1. With the ordinary wiring in place, park Y near mid-travel if needed. The LC-001 operator estimates about 200 mm (20,000 normal printer steps) clear on each side there. Remove the head, plate and loose fixtures, support Z independently, vent pressure and mark the start against a fixed reference. Check the moving cable and gantry are clear both ways.
2. Shut down normally, isolate motor and logic supplies including USB backfeed, and wait for the board rails to discharge. Unplug the loose bench motor from **MOTOR6/J13**. Trace the installed Y motor cable back to **MOTOR1/J4**. Move its entire keyed four-contact plug from **J4 to J13** in the matching orientation. Both headers use A1, A2, B2, B1. If the cable cannot reach freely or the actual connectors differ, resolve the harness before energizing. Leave J4 empty.
3. Keep the **physical Y home switch on J29/PG9**. Leave DRIVER6's **J25C pins 7–8** shunted and the single wire **J22 pin 1 to J23 pin 2** in place for DIAG/PG15. J22 and J23 have no ordinary shunts. J25A/B/D remain open, the exposed PDN contact and J34 remain empty, and J72 stays free for SWD. No additional resistors or connections. [Board pinout](../../Documentation/Octopus_board/btt_octopus_1.1_pins.png)
4. Bring up logic only. Keep motor power OFF, other axes inhibited and the independent cutoff within reach. Use only the dedicated HIL session while the plug is on J13. The normal app, home commands and ordinary Y coordinates assume J4. Do not drive the carriage into either end to exercise the switch.
5. **Fixture.** With motor power OFF, secure the relaxed 12 mm dense foam sheet flat against the far end of Y travel, away from J29. Position the carriage 10 mm from the front face. Measure along the contact path and confirm at least 22 mm to the first rigid obstruction. Remove the gauge. The foam reportedly compresses to about 5 mm, so roughly 7 mm of compression corresponds to 17 mm of carriage travel. The fixed 20 mm command reaches 3 mm beyond that estimate and ends nominally 2 mm short of the backing. These dimensions predict where load may rise. The trace contains commanded travel; the operator observes the carriage and foam.
6. **One pull.** At the fixture prompt, with motor power still OFF, press the physical Y home switch for one second, release it and wait one second. Observe the carriage and a visible mark on the motor pulley, ideally using side-on video and a fixed scale. Clear the moving envelope and remove all tools. Turn motor power ON and enter Y. Selector 2750 commands one outward move and disables the bridge at the last edge. Use the independent cutoff for unexpected motion, displaced foam or a shifting fixture.
7. **Observation and recovery.** Switch motor power OFF and leave logic ON. Enter S for observed motor stall against the foam before the command finished, L for lost carriage travel when motor stall could not be confirmed, Y for visible compression with continued travel, M for missed contact, F for failure to start, or N for uncertainty. The operator’s observation is recorded alongside the electrical trace. At recovery confirm power OFF and safe reset. Restore `v1.3.1`, verify SAFE 30/30 and return normal access. Keep motor power off with Y on J13. Isolate all supplies before rewiring to J4 for ordinary printer use.

The last qualified free-space control (LC-001 session `44603daf-e8d3-46a3-ad60-400cc29a794b`, candidate `a0dde3ce`) covered 1,000 active STEP edges at 18.75 RPM in 0.521 seconds. Its SG_RESULT readings spanned 72–92. The operator later reported that cushion contact on the earlier second pull was uncertain. The first samples of the new pull provide a reference at this fixture’s starting position.

The 20 mm command uses 2,000 active edges at 1/32 double-edge stepping, with a 2,000 edges/s cruise and 25 edges per ramp from the coordinated planner. TIM8 checks a 1,120 ms limit from the first STEP and a 600 ms limit for the last 1,100 edges, starting at nominal 9 mm. The 1,350 ms powered-motion guard includes the initial settle. PG9, DIAG, session and communication guards, and bridge disable remain active. TCOOLTHRS and SGTHRS are neutral for load recording.

The report contains 17 SG_RESULT windows starting at commanded edges 100, 450, 770, 850, 930, 1010, 1090, 1170, 1250, 1330, 1410, 1490, 1570, 1650, 1730, 1810 and 1890. Each window includes STEP indices and elapsed time spanning the UART transaction. A typical read covers about 70 active edges (0.7 mm commanded). The last windows cover compression around and past nominal 17 mm before deceleration. Align the physical observation with those windows before assigning a reading to an actual stall. On cutoff the runner retains the available raw rows and requests the observation if the session permits.

Build with `-DiagnosticsProfile Socket6YSweep` and preview with `-Action Attended-Socket6 -Socket6YSweep`. The new capability, grant text and digest bind the pull to its specific image. A live run needs a fresh attended grant including the ten-minute recovery reserve.

### Start with Y touching the pad

Use `-Socket6YSweep -Socket6YStartInContact` when Y starts against the secured pad on the fixed frame stop away from home. This option reuses the qualified 2750 binary from `bd682529` and the same current, ramp, 2,000 STEP edges and 17 timed SG_RESULT reads. The start-in-contact grant and Windows terminal record the zero gap. The terminal asks for the J29 switch check with power off and confirmation that the pad and frame can take the load for the full command. Secure the pad independently, clear hands and tools, and cut motor power for fixture movement or unexpected travel. A run takes about 1.021 s from first to last STEP; the MCU limits that interval to 1.120 s. The existing 600 ms guard starts at edge 900. There is also 160 ms of energized settling before stepping.

Record whether the marked pulley visibly lost advance or strained against the pad, the carriage alone stopped, travel continued, or the outcome was uncertain. A stationary mark alone cannot distinguish a blocked motor from a failed drive. All windows are collected after initial contact. The receipt's STEP counts and timing describe the command; the nominal millimetre fields do not measure carriage displacement. Compare with the previous free-travel readings at the same commanded rate. Use the regular motor-power-OFF confirmation and release recovery.

## Offline builds and limits

The default firmware gate builds Production. The separate build command is `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -DiagnosticsProfile Socket6Pilot`. Its artifact is `firmware/artifacts/developer/LabCraft_firmware_socket6.bin`. The local qualification branch places the measured pilot bytes at the existing tracked candidate path so both ends of the session can verify them. The implementation branch retains the default Production artifact. Each build embeds a timestamp and a rebuild needs its own identity check before hardware use.

The host tests exercise the target UART algorithm with a simulated carrier, including a LOW turnaround, a HIGH preamble, clock offset and drift, missing or malformed replies, and timed release after transmission or a missed deadline. They also check register change/restore and counter wrap. The simulated LC-001 tests cover candidate and release flash custody, corrupt results and closure. Electrical levels, handoff timing on the actual board and driver replies remain physical measurements. A software interrupt and an idle DIAG reading do not establish a StallGuard trip. A later loaded experiment can measure SG_RESULT, observe a real rising DIAG edge and compare stop latency with a physical reference.
## Adaptive Y threshold search

Use `-Action Attended-Socket6 -Socket6YThresholdSearch` with the existing attended wrapper, the exact candidate revision, LC-001 session UUID and expiry, bench mode, and a visible Windows operator console attached to that session. This mode has a dedicated image digest and confirmation phrase. Build it with `firmware/scripts/build_firmware_headless.ps1 -DiagnosticsProfile Socket6YSweep`. Production builds exclude the search. Each trial uses the existing self-test START selector field. The private selector is `0x9000 + (pull_number - 1) * 64 + SGTHRS`. The SAFE probe echoes it. A FULL start consumes that numbered trial on the same MCU boot. The results use diagnostic 2750.

Keep the Y cable on J13, J4 empty, the physical home switch on J29 and the socket 6 DIAG route in place. Start with motor power off and logic on. At the first Windows prompt, physically press and release the Y home switch with motor power off. For contact pulls, position Y about 10 mm before the pad secured against the fixed frame away from home. The fixture must withstand full motor load for the bounded command. For free pulls, allow clear travel beyond the whole command and coast. Switch motor power off before every reposition, clear your hands and tools, then enable power and confirm the individual pull in the terminal. There is no commanded return.

Each pull uses the production Y planner and edge convention, the existing current setting, and up to 3,000 active STEP edges at 2,000 edges/s (18.75 RPM). The 30 mm value is nominal. The timer caps the move at 1.620 seconds from its first edge, including a 1.100-second limit after edge 900, with 160 ms energized settling beforehand. The MCU checks moving TSTEP, StealthChop driver status and one pre-arm SG_RESULT. It then enables DIAG at speed. The hardware comparator sees each full-step update. A DIAG edge disables the bridge and timer immediately. The report checks that STEP stayed stopped over 100 ms and that both threshold registers returned to zero. The pre-arm SG_RESULT describes the approach. [TMC2209 datasheet, StallGuard control](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf#page=29)

After each pull, switch off motor power and report what you saw in the Windows terminal.

- **FREE mark:** Enter **F** for a smooth, complete move in clear space, **E** if it stopped short in clear space, or **U** for unexpected contact, skipping, failure to start or uncertainty.
- **PAD mark:** Enter **C** for a clean stop at the pad, **S** for clicking or skipping at the pad, **E** for an early stop, **M** for a completed command without clear contact or stall, or **U** for uncertainty.

A letter from the other fixture's menu leaves the current prompt open until its original deadline. You can correct the answer for the same pull. **U** ends the search. The Pi compares this answer with the MCU stop evidence. A clean contact and verified DIAG count as a hit. Skipping counts as a miss or a late detection. A trip before the pad counts as a false trip.

The search starts at 24 and brackets the lowest repeatable integer setting in 1–48. It allows up to 20 pulls across discovery and confirmation. At a candidate boundary, the Pi rechecks the lower neighbor when present and requests five free/contact pairs at the candidate. A contradictory response, loss of custody, partial result or entry into the recovery reserve ends the search. The Pi keeps each trial under its own evidence directory. Only a completed confirmation produces a qualified setting, specific to this fixture, direction, speed and current. The session ends with the ordinary motor-power-off confirmation, verified v1.3.1 restoration and SAFE check.

### Repeatability between SGTHRS 16 and 24

Use `-Action Attended-Socket6 -Socket6YRepeat` with the separate repeat-comparison grant. This uses the same socket 6 image, 3,000-edge outward cap and 18.75 RPM profile as the adaptive campaign. Mark two starting positions with motor power off. The **FREE** mark must leave the entire 30 mm move and coast clear of the pad and other obstructions. The **PAD** mark is about 10 mm before the pad secured against the frame away from home.

| Pulls | Start mark | SGTHRS order |
| --- | --- | --- |
| 1–5 | FREE | 16, 18, 20, 22, 24 |
| 6–10 | PAD | 24, 16, 22, 18, 20 |
| 11–15 | PAD | 18, 22, 20, 16, 24 |
| 16–20 | PAD | 20, 24, 18, 22, 16 |

At each block change the Windows terminal asks which physical mark you are using. Enter **FREE** or **PAD** with motor power still off. The usual pull-ready prompt then asks when to enable power and enter **Y**. Reposition to the same mark with motor power off before each pull. The socket 6 wiring, home-switch proof, lease, per-pull capability checks, DIAG stop and power-off recovery follow the adaptive procedure above.

The receipt records results for each threshold under `counts`, split by fixture. On contact, `hit` means a verified DIAG stop and an observed clean stop at the pad. `late` means the operator observed skipping and DIAG eventually stopped the drive. `miss` means skipping with no DIAG before the command ended. An `early` trip occurs before the target. A smooth completed free move without DIAG is `clear`. An uncertain or contradictory observation ends the comparison and preserves the completed pulls. One free control and three contact trials per setting screen for repeatability. The runner produces no qualified operating threshold from this comparison.

## SGTHRS 20 during normal Y motion

Use `-Action Attended-Socket6 -Socket6YFree` with the exact bound candidate, single-use session, expiry, bench mode, released tag and visible Windows operator terminal. The Pi checks capability `s6free` and sends private selector `0x8fff` through the existing START field. SAFE probes it without movement. One FULL start admits the entire fixed sequence once per boot.

With motor power OFF, leave Y on J13, J4 empty and the physical switch on J29. Remove the pad, sled, heads and plate. Put Y at a visible center mark with at least 100 mm of unobstructed travel each way, including the cable. Keep Z supported, other axes inhibited, pressure at ambient and the independent cutoff in reach. At the Windows fixture prompt hold J29 for one second and release for one second, then enable motor power and enter Y. The first leg goes away from home. Cut power if the carriage approaches an obstruction, moves unexpectedly or misses its return. There is no repositioning between moves.

| Each of four cycles | Active edges per leg | Approximate travel per leg on LC-001 | Planner peak | Planned time from first to last edge |
| --- | ---: | ---: | ---: | ---: |
| Well hop out and back | 720 | 7.2 mm | 7,589 edges/s | 181.5 ms |
| Longer move out and back | 4,800 | 48 mm | 19,595 edges/s | 470.1 ms |

The coordinated planner uses the default Y ceiling of 40,000 active edges/s, acceleration of 140,000 edges/s² and normal 1/32 double-edge stepping. Both profiles are distance limited. The pilot reproduces their intervals on TIM8 to within two 90 MHz gantry timer ticks. Each leg includes a separate 160 ms bridge settling period. The current setting and driver are those of socket 6. Ordinary printing can also have coupled XY motion, payload and different dwell times.

Before the first move the MCU verifies the SGTHRS 20 and TCOOLTHRS 1000 writes using IFCNT. PG15 stays monitored from the first bridge enable through reversals. The driver gates StallGuard output by speed. Each successful leg requires a moving TSTEP inside the window and healthy StealthChop status. [TMC2209 datasheet, StallGuard control registers](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf#page=29)

In `remote_roundtrip.socket6_y_free.motion_report`, each leg records direction, active edges, elapsed and planned cycles, moving TSTEP and driver status, phase endpoints, DIAG count and stop stage. After a DIAG edge, `gs` and `ds` are the available post-stop GSTAT and DRV_STATUS; 4294967295 means unavailable. DIAG or another guard stop ends the sequence before any further leg. A clean electrical result requires 16 complete legs, zero trips, speed and phase checks, neutral thresholds, disabled bridge and restored driver configuration. The operator separately confirms smooth motion and return to the mark. At recovery turn motor power OFF, leave logic on and confirm safe reset for the verified `v1.3.1` restoration and SAFE 30/30. Keep motor power off while Y is on J13 outside the session.
