# DRIVER1 Y on LC-001

> Archived experiment at `6ae9437e`. The firmware selectors and fixture are retired. See the [consolidation inventory](six_driver_consolidation.md) for the current hardware and test matrix.

This qualification image moves the previously tested BTT TMC2209 V1.3 and Y motor from DRIVER6 back to the printer's ordinary Y socket. The only custom signal wire on the new driver is DIAG. The Octopus routes its UART, STEP, DIR and EN through the socket. The mechanical home switch remains independently usable on J29.

For the proposed X pair and later Z conversion, see the [four-driver wiring and jumper map](lc001_gantry_stallguard_wiring.md). It retains this Y connection on PG15.

## Change the wiring

1. Support Z and park the carriage. Shut down, isolate motor and board power, and disconnect any USB or Pi backfeed to the Octopus. Verify that VM and board 3V3 both read zero before metering continuity, moving a carrier or unplugging a motor. Photograph DRIVER1's existing jumpers, carrier orientation and shared PDN connection so they can be restored.
2. Find **DRIVER1**, the second driver from DRIVER0, next to **MOTOR1 / J4**. Remove its TMC2208 and save it. Disconnect **only its branch** from the shared 2208 PDN wire. Insulate the loose end. If two wires meet at Y to feed the other drivers, join those two wires to each other in an insulated removable connector, clear of DRIVER1. Leave the common UART feed to the other 2208s intact. The drawing describes the board traces. Use the meter checks below to identify LC-001's custom harness.
3. With the sockets exposed, move the small shunt from **J25C 7–8** under DRIVER6 to **J2C 7–8** under DRIVER1. It occupies the same relative position in the two sockets. At DRIVER1 leave **J2A, J2B, J2D and J2C pin 9** open. J2C is the three-contact row whose center reaches DRIVER1 socket contact 4. Contact 9 on the 3V3 side stays exposed. Fit the shunt from the center contact to the opposite outer contact. This joins **PD11** to the carrier's factory UART landing. Leave the exposed top PDN pin free. The software drives the idle-high preamble and releases PD11 for the reply. There is no added resistor, breadboard, 3V3 lead or connection to the shared bus.
4. Move the same TMC2209 from DRIVER6 into DRIVER1 after checking the straps. Match **EN to EN** and **VM to VM** at the socket and check that both header rows are fully seated. Keep the carrier's factory R10 configuration. Move the **entire keyed Y motor plug** from **J13 / MOTOR6** to **J4 / MOTOR1**, with its existing phase order. DRIVER6 and J13 are now empty.
5. Move just one end of the old DIAG wire. **Unplug it from J22 pin 1 and plug it into J17 pin 1. Leave the other end at J23 pin 2.** J17 is the DRIVER1 two-pin DIAG jumper, second in the row of eight beside the board's mounting hole. J23 is the last of those eight. Leave J17, J22 and J23 without bridging shunts. J17 pin 2 belongs to the physical Y home input, J22 pin 2 to the regulator-limit circuit. Leave the existing **Y home switch on J29**, **J34 empty**, and **J72/SWD** untouched.

| Connection | Finished path |
| --- | --- |
| Y driver settings | MCU PD11 → J2C 7–8 → M2 contact 4 → carrier PDN/UART, address 0 |
| Y motor | DRIVER1/M2 → J4 → existing four-wire Y motor cable |
| Stall indication | M2 contact 18 → J17 pin 1 → plain wire → J23 pin 2 → MCU PG15 |
| Mechanical home | Existing Y switch → J29 signal → R23 → PG9, independent of PG15 |
| Other drivers | Existing shared 2208 PDN wiring, excluding DRIVER1 |

### Identify the contacts with power off

Use resistance mode on the bare socket and compare a direct connection to your shorted-probe reading. Do these checks before inserting the TMC2209.

| Probe locations | Expected result |
| --- | --- |
| J2C center to M2 contact 4 (fourth contact along the control row counting EN as 1) | Direct connection. Before fitting the shunt, identify the outer J2C contact that is directly on board 3V3. That is **9**. Fit the shunt to the other side, **7–8**. |
| J2C 7 to M2 contact 4 with shunt fitted | Direct connection. Check that contact 4 has **no direct connection** to 3V3 or a known PDN point on a remaining 2208. Other drivers' PDN branches should still have their original continuity to the shared feed. |
| J17 pin 1 to M2 contact 18, marked DIAG | Direct connection. With the new wire fitted, J23 pin 2 also has direct continuity to contact 18. |
| J23 pin 2 to J34 **signal** (pin 3) | About **100 Ω** through board resistor R32. Avoid the supply contact. |
| J17 pin 2 to J29 **signal** (pin 3), with switch open or disconnected for measurement | About **100 Ω** through R23. J17 pins 1 and 2 must have no direct jumper continuity. Reconnect J29 if removed for metering. |

If a point marked isolated shows a copper-like short, leave the board off and trace the harness before seating or powering the carrier. Semiconductor and pull-up paths can show finite resistance. The isolation check looks for a direct copper connection.

The official drawing labels the original Y carrier **M2**, jumper **J2C** and DIAG breakout **J17** on sheet 1. Sheet 2 shows J29, J34 and the series resistors. [Octopus schematic](../../Documentation/Octopus_board/BIGTREETECH%20Octopus%20-%20SCH.pdf) · [Octopus v1.1 board pinout](../../Documentation/Octopus_board/btt_octopus_1.1_pins.png) · [Previous DRIVER6 fixture](socket6_tmc2209_pilot.md)

## Firmware behavior and offline checks

Build with `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile Driver1Y`. The local candidate is `firmware/artifacts/developer/LabCraft_firmware_driver1_y.bin`. The default Production build still targets the original driver wiring.

The first ordinary X/Y move, X/Y home or motor-enable command waits in the command queue while the MCU verifies the isolated driver on PD11. It checks chip identity, address zero, ENN asserted high, STEP/DIAG idle, register readback, per-write IFCNT and driver health. It applies 32 microsteps, double-edge STEP, StealthChop, VSENSE=1, IRUN=31, IHOLD=8, IHOLDDELAY=8, SGTHRS=20 and TCOOLTHRS=1000. The reference is internal with external sense resistors. The speed threshold limits the region in which the chip can signal a stall. SGTHRS 20 is the Y candidate from the DRIVER6 trials. Its reliability in the installed socket still needs measurement. The target logs the setup outcome, the UART failure reason and the register operation. [TMC2209 register reference](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf)

A PG15 rising edge inhibits the Y bridge and both X bridges and latches the fault. TIM7 terminates direct Y and TIM2 terminates coordinated XY. With double-edge STEP, a pin already high returns low behind the disabled bridges. Commanded position becomes untrustworthy. The queue rejects new normal commands, discards accepted pending commands and also guards dispatch after dequeue. CLEAR, RESUME and a new HELLO cannot re-arm motion. The existing diagnostic log identifies PG15 DIAG separately from a physical home-switch event. Reset clears the volatile latch. The operator must remove the obstruction and re-home before relying on position again.

Run the normal firmware gate and `tests/test_driver1_y_bindings.py`. The C++ regressions inject DIAG at each edge boundary of a 40-edge direct move and through both signs of a coordinated move, exercise queue retirement and inject failure at every configuration transaction. The Python checks verify that the tested logic is connected to the target IRQ, timers, queue and control-command paths. These tests establish software behavior. They do not measure interrupt latency, carriage coasting, holding torque or the physical threshold on LC-001.

The first DRIVER1 qualification image was 321,320 bytes, SHA-256 `5d4fba42abad949531dd15b7c8b56a87a21f3b1896bce3db46294f539999992d`. Its offline qualification passed 570 firmware host tests and 13 target-binding and SAFE-contract tests.

### Shared X drivers after motor power comes on

The two X drivers receive the normal TMC2208 settings on the existing shared wire. The ordinary initialization transmits them at MCU boot, when this fixture has the motor rail off. The DRIVER1 qualification build sends the same four cached register values again on the first X-capable command after the private Y handshake. A Y-only move does not trigger the broadcast. Each populated bridge must have its enable output and input high before every write and after the last write. The stepper enable path is inhibited during transmission. A failed transmission, active enable or DIAG blocks motion until reset. A completed broadcast proves MCU transmission. The shared bus cannot acknowledge each receiver independently. Keep VM on for the entire powered trial.

The shared-driver setup image was 322,864 bytes, SHA-256 `50def7c8a8c4afdecdef17bf705d219bd57772db1ccc9987354f0ec408c28b8c`. Both Debug profiles built. The firmware gate passed 572 host tests and the focused Python run passed 17 checks covering target bindings, offline evidence and the SAFE contract. Rebuilds embed a new build time.

### Evidence for each native motion trial

LC-001's command port is `/dev/ttyAMA0`. The Pi also enumerated its CP2102 log adapter as `/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0`. For each trial, capture the Octopus USART1 log at 115200 from before the witnessed boot and keep the ordered command-port status frames from that same trial. The timer that takes the PG15 stop saves the command sequence and its emitted X and Y edge counts. The command task prints them. Compare the operator's observation of the carriage with those counts. The counts measure electrical commands and cannot measure coast or skipped motor steps.

The offline reviewer reads a raw boot log and decoded status JSONL with receive sequence (`rx`) and reader `generation`. Supply the primary move's sequence and its authorized X and Y edge counts. The X count is zero for direct Y.

```text
python -m tools.qualification.driver1_y_report MOVE_SEQ X_EDGES Y_EDGES BOOT_LOG QUEUE_STATUS_JSONL
```

Require successful Y setup, the shared broadcast for XY, primary dispatch, a matching PG15 timer stop partway through the intended move and no successor dispatch. The MCU status must show the successor waiting while the first command runs, then an empty paused queue with both commands retired and the last successful command still preceding the pair. A generic planner fault, a switch event, a stale boot log or an observation that the carriage stopped cannot qualify the trial alone.

## Home-side frame-stop trial

On this qualification branch the existing DRIVER1 action runs one coordinated move toward the fixed frame on the home side of LC-001's Y axis. Socket 6 selector 2750 and the Production firmware are unchanged. The previously observed direct-Y trip at 962 of 1,200 edges and its blocked retreat are recorded in session `845a92a7-e558-4f16-a762-819997f7d84e`. The diagonal in that session completed without DIAG. It used the default XY planner limits despite the feed in the command.

### Fixture commissioning

The original single-pull trials on LC-001 used an estimate of **about 8 mm** between optical activation and the home-side load-bearing Y frame. The same Y drive train on socket 6 moved about 10 mm for 1,000 active STEP edges with the same microstep and double-edge settings. Those trials used **800 active edges** for expected contact. The gap is approximate and its repeatability has not been quantified. The MCU records the debounced optical crossing. Step counts after it measure commanded motion. Recheck the gap and scale if the fixture or drive settings change.

The timer allows at most **1,000 additional active Y edges after expected contact**, equivalent to about 10 mm of commanded travel. With the 800-edge fixture, PG15 always stops both axes. A trip from edge 800 through 1,799 after the crossing qualifies if the queue and diagonal evidence also pass. A trip before edge 800 is recorded as early. At 1,800 edges without a trip the MCU inhibits the bridges, discards the retreat and fails the trial. The report excludes STEP cleanup behind disabled bridges and records the trip count relative to both the switch and expected contact. Check that the flag clears the optical assembly and the load-bearing frame supports the full diagonal.

Use the existing Windows firmware wrapper with `-Action Attended-Driver1`, `-AttendedDriver1Id <fresh-uuid>`, `-Driver1FrameGapEdges <measured-even-edges>`, candidate commit, wired LC-001 machine UUID, `-BenchMode` and released tag `v1.3.1`. The wrapper and Pi reject missing geometry and values outside 800–1,800 active edges. The requested gap is bound to the session. Add `-DryRun` for an offline preview. The attended confirmation names this home-side trial. The previous padded-stop grant cannot start it.

### Operator and automated sequence

The initial fixture has motor power OFF, Pi and MCU logic ON, both optical inputs clear, heads and plate removed, supported Z, a squared gantry, clear X/Y home and approach paths, and an independent cutoff and E-stop within reach. Open the Windows operator terminal for this session. The candidate flash and SAFE inventory run with power off. The Pi checks a fresh HELLO nonce on the command port against the debug UART's nonce, boot count and idle input state. This ties the trial to the candidate SAFE boot without a separate RESET press. At the fixture prompt, stand clear, turn motor power ON and confirm once.

1. Home X and Y normally, verify their successful fine seeks and 250-unit backoffs, then set both axis ceilings to 2,000 active edges/s. The qualification MCU also checks the actual coordinated plan before starting its timer.
2. Move to X=8,000, Y=3,200 in homed logical units. Require fresh matching position and idle queue evidence. Send one coordinated move to X=7,744 and a negative Y target, followed by an already queued 50-unit Y retreat away from home. The signed wire coordinates and commands use the existing native protocol.
3. Only the once-per-boot qualified sequence can consume the debounced Y crossing during that diagonal. X limit, early/missing Y crossing, elapsed time of 4 s at a timer update, or the local post-crossing edge cutoff stops the trial. The predicted crossing is Y edge 3,200 ±96. The negative command endpoint includes a further 64 edges beyond the latest possible cutoff so both axes still have planned movement at the cutoff. A detected DIAG or a failed bound inhibits the three bridges and blocks the successor. A reconnect cannot repeat the test.
4. A pass requires the optical reference, PG15 stop on the correct command inside the measured contact window, X/Y counts consistent with the diagonal, and an accepted successor retired without dispatch. A trip before the window or a missed DIAG fails. Keep clear and cut power for unexpected motion. At recovery confirm the rail is OFF and Z supported. The runner restores the released image and verifies SAFE 30/30. Re-home before using position after a stall.

Keep the release and its compatible wiring together for normal use. To independently score a new capture, use move sequence 6, 256 commanded X edges and `4360 + measured gap` commanded Y edges (5,160 for LC-001), the boot log and status JSONL, plus `--frame-gap-edges`, `--hello` and `--boot` from the grant and boot receipt. The offline reader also supports earlier padded trials and the 256-edge frame recipe, using its original command length and log format.

### Offline footprint

The two-speed DRIVER1 search binary is 333,664 bytes, 160 bytes larger than the 333,504-byte candidate at `ad89ad91`. Its SHA-256 is `c00266a5e9569549116f8978bec90da3886d2372d13ee9124f86198b039135ac`. The default Production build is 312,736 bytes.

| Debug profile | Previous image | Frame-stop image | Previous static RAM | Frame-stop static RAM |
| --- | ---: | ---: | ---: | ---: |
| Production | 312,736 B | 312,736 B | 97,200 B | 97,200 B |
| DRIVER1 qualification | 323,584 B | 325,768 B | 97,280 B | 97,304 B |

Static RAM is linked data plus BSS. The table records the first frame-stop build. With the 1,000-edge allowance the DRIVER1 binary is 325,776 bytes, SHA-256 `dfe1e99b6a7b44dd722ec541ab29c55c39e18436c8faea8ac511e4c76797fe80`. The default Production image remains 312,736 bytes. Firmware build stamps vary on rebuild.

For rollback, inhibit motor power before reset or DFU, restore and verify released firmware and SAFE. Isolate all Octopus power and backfeeds again before touching wiring. For normal released operation reinstall the original DRIVER1 TMC2208, restore its photographed jumper layout and original shared PDN connection, remove the test DIAG wire and keep Y on J4 and the home switch on J29. The previous socket 6 experimental configuration is documented separately. A successful release flash alone does not restore the wiring.

### First attended result, December 9, 2026

Candidate `0075ec91` passed SAFE 30/30. After the operator pressed RESET, the independent debug log and the command-link SAFE report showed boot 6, software reset, watchdog initialization recovery active, and zero fault or watchdog resets. The previous boot was 4. The runner expected boot 5 and stopped before offering motor power or writing a motion command. Release restoration passed SAFE 30/30 and bench access returned to normal. The Windows session receipt is `c150380d-f6d3-41bf-8f56-582e5a3384a6`.

During early startup, a sticky watchdog configuration can require one deliberate software reset before the logger starts. The DRIVER1 diagnostic records the originating boot number and raw RCC reset flags immediately before that deliberate reset. The Pi checks the independent log against the SAFE boot and run ID and unchanged fault/watchdog counters. It accepts a direct pin reset or a pin reset followed immediately by that one documented software reset. A counter increment of two alone is insufficient. The original image lacks the origin record, so its failed trial stays unqualified.

Candidate `22a939fe` subsequently passed the controlled reset and Y switch checks. At the original 5 mm gap the Y command completed, the short retreat started and the operator saw Y stop short of the pad. No loaded stop was observed and XY was withheld. Release recovery passed SAFE 30/30. Session `633a5043-f137-489b-9252-8942833c7ad9` provides the control for the closer-gap retry using the same image, threshold and motion commands.

### Automatic DRIVER1 threshold search

On LC-001 the previous candidate `0680fc98` ran the home-side diagonal at 2,000 Y edges/s. SGTHRS 24 tripped once, 7 commanded edges after expected contact. SGTHRS 22 tripped once at +36 and missed five times. The operator heard one or two clicks on the first two pulls and about five on the others. Those observations motivate testing higher sensitivity and measuring how promptly the bridges are inhibited at two approach speeds.

On candidate `0c9ac42b`, the operator saw Y reach the frame and stop without an audible stall. The timer recorded raw optical edge 3,181, debounced edge 3,211 and PG15 stop edge 3,889. Use **708 active Y edges from the raw crossing** (approximately 7.08 mm), consistent with the operator’s close-up measurement of about 7 mm. This pull establishes the reference. Both speeds still require fresh timed repetitions under that reference.

Use `-Action Attended-Driver1 -AttendedDriver1Id <fresh-uuid> -Driver1FrameGapEdges 708 -Driver1ThresholdSearch` with the machine, bench, candidate and released-recovery arguments. Add `-DryRun` for an offline preview. Start with motor power OFF, both optical switches clear, and the X/Y homing and clear-space paths through (8,000, 8,000) unobstructed. The fixed frame must accept repeated home-side contact across this diagonal at the higher speed. Remain at the independent cutoff and E-stop. The first Windows prompt admits motor power. The final prompt confirms power OFF before release restoration and SAFE 30/30.

1. Each trial starts on the same candidate boot with an acknowledged threshold update, fresh Y/X homing and verified positions. Setup uses neutral thresholds. After contact, the MCU admits one positive 2,400-edge Y release at 1,000 edges/s before homing. A verified free-space trip invalidates position and requires fresh homing before another setting. A partial trial cannot be replayed on reconnect.
2. Start each setting with a clear-space control. Run the same diagonal translated along Y from (8,000, 8,000) to (7,744, 2,840), reposition, then run 720-edge hops and 4,800-edge moves in both Y directions using normal acceleration and a 40,000-edge/s ceiling. The contact diagonal starts at (8,000, 3,200). Its 256 X and 5,160 Y commanded edges keep the planner at approach speed through the local cutoff. At both locations the driver must report in-band TSTEP and StealthChop. The MCU independently times 100 active Y edges immediately before the expected switch window.
3. The first raw optical crossing must be within Y edges 3,104–3,296 and pass the existing debounce. The MCU times from that raw edge to avoid counting debounce travel twice at higher speed. Expected contact is 708 active edges later. The no-trip cutoff is 836 edges from that raw crossing. A verified PG15 stop **688 through 728 edges** after the raw crossing is accurate (708 ±20 edges, or ±0.2 mm of commanded Y travel). These stops count toward the five repeats. Before edge 708 the scorer checks elapsed time from the raw crossing against the emitted edges and leaves contact-to-stop time empty. From edge 708 onward it also checks the recorded contact timestamp. Stops from 729 through 772 can still count as prompt under the existing time limit of 32 ms at 2,000 edges/s or 8.44 ms at 7,589, and are reported outside the accuracy band. A later DIAG before +128 is late. With no trip at +128 the local MCU guard cuts both axes and records a miss. Every contact requires proof that its queued 50-edge retreat was discarded. Movement of the carriage and the exact instant of physical contact cannot be measured from STEP alone.
4. Begin at SGTHRS 30. A late trip or miss advances to 40. If 40 trips early or stops in free space after 30 missed or was late, test 35. At each speed a candidate needs five prompt contacts and two clear controls, the second control after the first two contacts. Advance from 2,000 to 7,589 edges/s only when the same setting passes the slower band. Longer, faster production moves run in clear space only. Exhaustion of 20 numbered trials, expiry or contradictory evidence leaves the result unresolved. The result applies to the tested Y settings and fixture.

Inspect `xy/search.json` for counts grouped by threshold, speed and fixture, candidate and final status. `xy/search.jsonl` contains each completed score, with raw and debounced crossing edges, measured approach speed, and distance and elapsed time to bridge inhibition relative to the crossing and expected contact. The same directory keeps the raw boot, queue and command logs. A missing witness, unrelated fault or lost MCU link ends motion and retains the completed results and pending trial. The operator does not reposition the machine, reset the board, or grade pulls. Recovery and return to normal wiring follow the procedure above.
