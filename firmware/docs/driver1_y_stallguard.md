# DRIVER1 Y on LC-001

This qualification image moves the previously tested BTT TMC2209 V1.3 and Y motor from DRIVER6 back to the printer's ordinary Y socket. The only custom signal wire on the new driver is DIAG. The Octopus routes its UART, STEP, DIR and EN through the socket. The mechanical home switch remains independently usable on J29.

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

## First attended check and rollback

Keep motor power off through flash and the non-actuating SAFE checks. With the fully isolated connections verified, qualify the actual home switch and DIAG separately, then use bounded Y-only and coordinated XY commands with a second move already queued. Capture the DRIVER1 setup log, the PG15 fault, the execution frontier, actual motion and whether any follow-on command starts. Each fault terminates that trial. A controlled reset and re-home are required between trips. Keep the powered motion interval continuous. Loss of driver VM can erase volatile register settings and requires fresh setup before any further motion.

### Running the two padded-stop trials

Use the secured pad near the far Y end. The operator reports that the area back to both home switches is clear and the pad spans 2 mm of sideways X travel. With motor power off, mark **both X and Y** at a point **1-2 mm before first contact** and verify **at least 15 mm to rigid hardware**. Measure both distances from the starting mark. If the pad face is still only 10 mm from the rigid end, moving the carriage closer alone cannot provide the required 15 mm clearance. Bring the compliant face farther forward and secure it with motor power off. Check the nearest rigid backing or mount along both pull paths. The released shallow-384 geometry gives about 160 logical units/mm on Y, while an earlier socket 6 observation suggested about 100. The 1,200-unit Y target corresponds to about 7.5–12 mm over that range. A missed contact or an early trip ends the comparison. Each trial has one 50-unit retreat queued behind the primary as a witness to queue retirement.

1. Use the existing Windows firmware wrapper with `-Action Attended-Driver1`, a fresh `-AttendedDriver1Id`, the exact pushed `-CandidateCommit`, `-BenchMode`, LC-001's `-PilotMachineUuid`, explicit `-ReleasedTag v1.3.1` and the attended UTC expiry. Use `-DryRun` for an offline preview. An executing session also requires the granted operator phrase and `-Execute`. The local reset-diagnostics image is 323,584 bytes, SHA-256 `60aa654cd18b73907d91d92d8ea28fcba1bd68fd21c7d6e5547d5e33d301df06`.
2. Open the Windows operator terminal for this session. It uses interactive SSH to run `python3 -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>` on the Pi. Answer each displayed prompt with Y or N and Enter. Keep the motor rail off through candidate SAFE and until each explicit power-on prompt. Keep hands clear whenever the rail is on. Cut power for unexpected travel, a missed stop or loss of control.
3. For direct Y, press MCU RESET once at the reset prompt. Wait for the separate switch prompt before pressing and releasing Y home on J29. Once fresh SAFE, released switch and independent DIAG witnesses pass, the power-on confirmation admits one outward pull at 2,000 logical units/s. Cut motor power at the observation prompt.
4. With the rail off, release the load and return both axes to the original marks. At the second reset prompt reset the MCU once. Verify X and Y home switches in that order. After power-on the normal command path sets up private Y and resends the four shared driver registers with the bridges disabled. X and Y home sequentially at 3,000/1,000 logical units/s. Each coarse search is bounded at 65,000 logical units. The firmware reports the starting position, the position at the fine switch and the final 250-unit backoff. The Pi computes the original mark in that new coordinate system separately for each axis. Inspect the clear path before confirming the return at 2,000 units/s. Visually confirm both marks and the 1-2 mm gap after the return.
5. The coordinated pull adds 64 X and 1,200 Y logical units to that verified mark at a feed of 2,000 units/s. Report whether both axes stopped at the pad and stayed stopped. Cut motor power, then confirm isolation before release restoration. A declined prompt, missing switch transition, lost MCU status, incorrect boot/build, or missing PG15/queue evidence ends new work. Reconnecting Windows reads the original session. It cannot submit another pull.

The Pi retains the SAFE reports, command frames, raw USART1 boot logs, ordered native queue status and operator receipts under the session directory. Passing needs a PG15 timer stop partway through the selected command, the accepted successor visibly queued and retired without execution, and the operator's physical confirmation. The electrical counts cannot establish mechanical stop distance. Release restoration includes SAFE 30/30 and return of normal host access. **Keep motor power off after recovery until the original wiring is restored.**

For rollback, inhibit motor power before reset or DFU, restore and verify released firmware and SAFE. Isolate all Octopus power and backfeeds again before touching wiring. For normal released operation reinstall the original DRIVER1 TMC2208, restore its photographed jumper layout and original shared PDN connection, remove the test DIAG wire and keep Y on J4 and the home switch on J29. The previous socket 6 experimental configuration is documented separately. A successful release flash alone does not restore the wiring.

### First attended result, December 9, 2026

Candidate `0075ec91` passed SAFE 30/30. After the operator pressed RESET, the independent debug log and the command-link SAFE report showed boot 6, software reset, watchdog initialization recovery active, and zero fault or watchdog resets. The previous boot was 4. The runner expected boot 5 and stopped before offering motor power or writing a motion command. Release restoration passed SAFE 30/30 and bench access returned to normal. The Windows session receipt is `c150380d-f6d3-41bf-8f56-582e5a3384a6`.

During early startup, a sticky watchdog configuration can require one deliberate software reset before the logger starts. The DRIVER1 diagnostic records the originating boot number and raw RCC reset flags immediately before that deliberate reset. The Pi checks the independent log against the SAFE boot and run ID and unchanged fault/watchdog counters. It accepts a direct pin reset or a pin reset followed immediately by that one documented software reset. A counter increment of two alone is insufficient. The original image lacks the origin record, so its failed trial stays unqualified.

Candidate `22a939fe` subsequently passed the controlled reset and Y switch checks. At the original 5 mm gap the Y command completed, the short retreat started and the operator saw Y stop short of the pad. No loaded stop was observed and XY was withheld. Release recovery passed SAFE 30/30. Session `633a5043-f137-489b-9252-8942833c7ad9` provides the control for the closer-gap retry using the same image, threshold and motion commands.
