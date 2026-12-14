# LC-001 gantry StallGuard wiring

For the current pressure-regulator conversion see [Six independent TMC2209 UARTs](#six-independent-tmc2209-uarts). The harnesses below document earlier stages.

For the **non-Pro BIGTREETECH Octopus v1.1, STM32F446ZE, and BTT TMC2209 V1.3 carriers**. LC-001 has a qualified Y installation and a hardware-verified dual-X free-space checkout. To convert the paired-X fixture for the first Z trial, follow [Install DRIVER0 for the Z free-space check](#install-driver0-for-the-z-free-space-check). Keep motor power off until the attended runner asks for power.

For the earlier four-driver native-socket build, see [Convert the tested Z fixture to native gantry UART](#convert-the-tested-z-fixture-to-native-gantry-uart). The four-wire X instructions and socket drawing describe the earlier external-UART harness used for the first Z check.

## Connect the four X signal wires

Use the two empty **driver sockets** as GPIO headers. Keep DRIVER6 and DRIVER7 empty of carriers. All motor cables stay in their original motor connectors. Use a snug insulated male contact at each empty female socket, a female contact at each exposed post, and secure the leads clear of the carriers and heatsinks. All signals share the board’s existing 3.3 V logic reference; the harness needs four signal leads, no breadboard and no added pull-up.

| Wire | One end | Other end | MCU |
| --- | --- | --- | --- |
| X right UART | DRIVER2 TMC2209, verified top PDN post | Empty **DRIVER7**, control-row hole **4** | **PD3**, bidirectional, address **0** |
| X left UART | DRIVER3 TMC2209, verified top PDN post | Empty **DRIVER7**, control-row hole **7** (STEP7) | **PE6**, bidirectional, address **1** |
| X right DIAG | **J18 pin 1**, DRIVER2 side | Empty **DRIVER6**, control-row hole **7** (STEP6) | **PE2**, rising EXTI2 |
| X left DIAG | **J19 pin 1**, DRIVER3 side | Empty **DRIVER6**, control-row hole **8** (DIR6) | **PE3**, rising EXTI3 |

Fit **J24C 7–8** under the empty DRIVER7 socket to connect hole 4 to PD3. The STEP and DIR holes connect directly to the MCU. Their labels identify the board traces. In the proposed firmware the two DRIVER6 holes above are **inputs**, and PE6 on DRIVER7 is a software UART. Each X driver has its own data wire and return path on that same wire. The distinct addresses also make swapped UART leads detectable.

![Top view of the two empty sockets with each signal hole and shunt labeled](lc001_gantry_stallguard_sockets.svg)

## Socket and jumper map

| Axis | Carrier and existing motor output | Carrier jumpers | Stall output | Physical home input |
| --- | --- | --- | --- | --- |
| X right / primary | DRIVER2, **M3**. LC-001 drawing marks XR at MOTOR2_1. J7 and J5 are parallel outputs of the same driver; keep the original plug in place. | **J8A/B/C/D all open**, MS1/MS2 low, address 0 | J18-1 → DRIVER6 hole 7, PE2 | X home **J27 / PG6**, shared by both X motors |
| X left / secondary | DRIVER3, **M4**, MOTOR3 / J6 | **J9A 2–3 only** (MS1 to 3V3). J9B/C/D open, MS2 low, address 1 | J19-1 → DRIVER6 hole 8, PE3 | Same J27 / PG6 |
| Y, keep as installed | DRIVER1, **M2**, MOTOR1 / J4 | **J2C 7–8 only**, PD11 UART at address 0. Top PDN post free. | Existing **J17-1 → J23-2 / PG15**, rising EXTI15. Keep J34 empty. | **J29 / PG9** |
| Z, supported free-space check | DRIVER0, **M1**, MOTOR0 / J3. The paired-X fixture has a TMC2208 here. | For the Z check, remove only its legacy PDN branch, fit **J1C 7–8 only** and install the TMC2209, PC4 UART at address 0. | **J16-1 → empty DRIVER6 hole 4**. **J25C 7–8** connects that hole to **PE1 / EXTI1**. | **J31 / PG10** |

During X bring-up, DRIVER6 stays empty of carriers and **hole 4 stays unwired**. J25C 7–8 can already be fitted or left open. It connects only PE1 to hole 4. The X DIAG wires use holes 7 and 8 directly. Leave the other J25 shunts open. At DRIVER7 fit only J24C 7–8. No bridge goes across J18 or J19. Their pin 2s lead to existing printer switch circuits (PG10 and PG11). Preserve the Y wire on J17-1 and J23-2 without bridging either header. The future Z lead uses J16-1 without a bridge across J16; J16-2 belongs to X home.

## Identify the contacts before plugging in

1. Support Z, turn off motor and logic supplies, isolate USB/Pi backfeed and verify VM and board 3V3 are both at zero. Photograph the old X carriers, shunts, connector orientations and shared PDN branches. Use resistance mode on the unpowered board.
2. On the empty sockets, count along the **eight-hole control row** from its square EN pad. Hole 4 is the fourth from EN. STEP is 7 and DIR is 8. The two small DIAG/INDEX holes next to EN are outside that row. The four-wire motor plugs J13/J12 and the opposite socket row with VM and motor phases are separate. Verify hole 4 against the center of the C jumper row before connecting any lead. On DRIVER7, leave hole 8 beside the left UART lead empty: it connects to PA14/SWCLK.
3. On each new carrier, find EN, then count **EN, MS1, MS2, UART_RX** along the eight-leg control row. UART_RX is the TMC2209’s bidirectional PDN signal: **carrier P1A-5**, which mates with **Octopus socket contact 4**. With the carrier out, verify lead-resistance continuity from the intended exposed post to that fourth leg. BTT shows the neighboring UART_TX landing separated by normally unpopulated R10. A post marked “PDN” that fails this check cannot carry this connection. Use an insulated pass-through adapter exposing the verified fourth leg if necessary. Leave R10 in its factory state.
4. Identify the buried jumper rows with the carrier removed. **A** is the row whose center (2) has continuity to socket contact 2 (MS1); its 3V3 end is pin 3. For **J9A** bridge this center to the verified 3V3 end. **C** is the row whose center (8) reaches socket contact 4. Its 3V3 end is pin 9. A **7–8** shunt connects the center to the *opposite* end. Leave 8–9 open. Use a known board 3V3 point to identify the supply end. The only loose wires at installed X drivers land on verified top posts or the separate DIAG breakout.
5. On each two-pin DIAG header, pin **1** has direct continuity to socket contact **18** (carrier DIAG). Pin 2 is on the endstop side. Verify the source with the carrier removed. Seat each new carrier with **EN aligned to EN and VM to VM**.

## Feed the remaining TMC2208s through the P socket

The proposed X candidate uses **PF2 (DRIVER4_CS)** to send one copy of the existing settings to P, R and Z. The path is **PF2 → J14C 7–8 → P carrier PDN → existing shared PDN wire → R and Z**. All three drivers receive the same writes. The two X UARTs and the Y UART are independent. No lead under the installed X carrier is needed.

1. With Z supported and all board power isolated as above, photograph the P carrier orientation, straps, shared wire and original PC6 feed for rollback. Trace the shared harness and preserve its connections between Z (DRIVER0), P/print (DRIVER4) and R/refuel (DRIVER5), including any existing series resistance. If two wires previously met at an X post, join the through-wires off the carrier. Disconnect and insulate the old PC6 feed and the branches to both X carriers. Leave J8C and J9C open.
2. Lift the **P TMC2208**. On the loose carrier, check the path from its exposed shared-PDN post to the leg that mates with **socket contact 4**, fourth from EN along the control row. TMC2208 carrier UART solder links can select different legs. If the path is open, leave the P jumper out and identify the actual carrier routing before applying power.
3. For a matching carrier, fit **J14C 7–8** under P, from the middle contact to the **PF2** side. Leave **pin 9 (3V3)** open. J14C-8 reaches socket contact 4 and J14C-7 is DRIVER4_CS. Refit the carrier in its original orientation. The existing exposed P, R and Z PDN connections distribute the signal. Check their continuity from above. PF2 must be the only MCU output connected to the shared line. Check that no Z or R jumper ties its PDN to another CS output or supply, and that the line is isolated from ground and all three TMC2209 UARTs. Preserve unrelated straps.
4. Verify the two X UARTs are isolated from each other. Each new DIAG must reach only its listed input, with no direct short to the other DIAG, the adjacent endstop pin 2 or a supply. Compare direct continuity with the shorted probe leads. On-board pull resistors can produce a finite resistance. At DRIVER3 confirm MS1-to-3V3 continuity and MS2 unstrapped.

**PE4 (R, J15C 7–8)** is an alternative feed if the R carrier passes the same contact-4 check and the candidate is built for PE4. Fit only the selected feed jumper. **PC4 (Z, J1C 7–8)** is also a possible GPIO transmitter. Reserving PC4 for the future private Z UART lets P continue feeding R when Z's shared branch is removed.

## Install DRIVER0 for the Z free-space check

The starting point is the tested dual-X/PF2 harness above. Photograph DRIVER0, its shunts and the Z/P/R shared PDN lead. Independently support the vertical load, switch off the motor and logic supplies, isolate USB backfeed, and verify VM and 3V3 are at zero before lifting a carrier or changing jumpers.

1. Lift the old Z TMC2208 from **DRIVER0 / M1**. Disconnect and insulate the **Z branch only** of the shared PDN wire. If Z was a junction, join the P and R through-wires off the carrier. Verify P and R still connect to the existing **PF2 feed via J14C 7–8**. Z must be electrically separate.
2. With DRIVER0 empty, fit **J1C pins 7–8 only**. Leave its other shunts open, including **8–9** (3V3). The center pin 8 has continuity to DRIVER0 control-row hole 4, the UART contact. Pin 7 is on the PC4 side. This selects the private **PC4 UART, address 0**.
3. Install the **BTT TMC2209 v1.3** with EN over EN and VM over VM. Leave its top PDN post free. The Z motor stays on **MOTOR0 / J3** and the physical Z home switch stays on **J31 / PG10**.
4. At empty **DRIVER6**, fit or retain **J25C pins 7–8 only**. Run **one insulated signal wire** from **J16 pin 1** (DRIVER0 DIAG) to **DRIVER6 control-row hole 4**, which the jumper connects to **PE1 / EXTI1**. Count from the square EN pad as hole 1 on the eight-hole control row. J16 pin 2 is X home (PG6). Leave the two J16 pins unbridged. An external resistor or a wire to a supply is unnecessary.
5. With power still isolated, verify J16-1 to DRIVER6 hole 4 and hole 4 to J25C-7. Check that the DIAG lead has no direct short to J16-2, X DIAG on holes 7 and 8, or a supply. Check continuity on the installed Z UART route and its isolation from the shared P/R line. Leave both X links, Y on PG15, all physical switches and SWD as installed. Leave motor power off for the attended grant.

The `ZProof` image uses TIM10 and the ordinary direct Z move. In clear space the runner commands 800 logical units away from home and 800 back at 2,000 units/s, then verifies both reported endpoints. The carriage needs free travel and a mechanical catch or counterbalance that can arrest it if torque disappears. The sensitive proof sets SGTHRS 255 while the bridge is holding and commands 800 units away from home with a 50-unit reverse already queued. A missed trip can execute both bounded moves. A physical obstacle is unnecessary. SGTHRS 255 is a diagnostic setting.

A pass requires PC4 driver identity and write counters, a PE1 DIAG after at least one STEP edge and before the endpoint, active Z enable, and retirement of the unexecuted reverse. The trip leaves STEP at its last level and EN asserted. Actual holding force, vertical displacement and direction require the attended observation. Afterward, secure Z, switch motor power off and confirm safe reset for release restoration and SAFE 30/30. For wiring rollback to the paired-X fixture, isolate all power, remove the J16-1 wire, restore the photographed DRIVER0 carrier, shunts and Z PDN branch, and check P/R continuity. Returning to powered release operation also requires the original released driver harness described below.

### LC-001 Z result

The attended check on `8ffc5835` used the external X UART wires. Session `57136e5d-1299-45dc-b52c-00473183200b` recorded control positions 800 and 0, IFCNT 0 → 6 → 8 and a PE1 DIAG at 384 of 800 commanded edges. EN stayed asserted. The MCU paused with depth 0, last completed 5, last accepted and retired 7. The reverse never dispatched. Candidate and restored `v1.3.1` both passed SAFE 30/30. This establishes the electronic stop and queue behavior. The motor has no encoder and the check does not measure holding force or select an operating threshold.

## Convert the tested Z fixture to native gantry UART

Use this layout **only with the GantryUart or GantryStallGuard candidate**. With Z supported, isolate motor and logic supplies including USB/Pi backfeed and verify zero VM and 3V3 before touching a driver. Photograph the initial jumpers and leads. Keep both drivers in their original sockets.

| Axis | Remove | Fit or retain | Private UART | DIAG |
| --- | --- | --- | --- | --- |
| Z, DRIVER0 | — | J1C 7–8 only | PC4 | J16-1 to DRIVER6 hole 4 via J25C 7–8 |
| Y, DRIVER1 | — | J2C 7–8 only | PD11 | J17-1 to J23-2, PG15 |
| X right, DRIVER2 | Top PDN wire to DRIVER7 hole 4 | J8C 7–8 only | PC6 | J18-1 to DRIVER6 hole 7 |
| X left, DRIVER3 | Top PDN wire to DRIVER7 hole 7 **and J9A 2–3** | J9C 7–8 only | PC7 | J19-1 to DRIVER6 hole 8 |

Lift the X carriers to reach their jumpers and reinstall EN to EN, VM to VM. Check the C-row center (pin 8) reaches socket control hole 4. Pin 7 is opposite the 3V3 end. Leave every 8–9 pair open. The four gantry top PDN posts must be isolated from each other and from the P/R trunk. Check each port with the board unpowered. The unused DRIVER7 J24C 7–8 shunt can be removed. Preserve DRIVER6's three DIAG connections, all motor plugs, optical switches, SWD and the existing P/R TMC2208 broadcast through PF2 and J14C 7–8.

Build with `-DiagnosticsProfile GantryUart`. Use the Windows firmware wrapper with `-Action Attended-Driver1 -DualXProof -NativeGantry`, its own fixture grant and the pinned candidate. Start with motor power off and follow the [dual-X free-space procedure](#attended-dual-x-checkout). The first prompt now requires native wiring. Both boots configure Z, Y, X right and X left in sequence at address zero with all bridges disabled. Z stays disabled, with its stall window off. The paired-X test is the only powered motion in this qualification, including X/Y homing before the second proof. A power interruption requires a fresh reset and checkout.

Each leg records checkout milliseconds, TIM11 handler cycles and interrupts, transfer count and four write-counter pairs under `native_uart`. The timer services 84 reads and 24 writes at checkout. The handler cycle sum measures time inside the handler body, excluding entry/exit and task work. Arming rechecks all counters and writes only the two X sensitivities. Between arming and the logged fault the acceptance limit is zero transfers, zero TIM11 interrupts and an idle timer. The Pi rejects incomplete records. No frame contact or threshold search is part of this check.

After recovery keep motor power off. To return to the Z-test harness, isolate all power, open J8C and J9C, restore J9A 2–3 and J24C 7–8, then restore both external X UART wires using the table above. Ordinary released operation needs the original released harness and drivers as described below.

## Six independent TMC2209 UARTs

This is the LC-001 layout for [Native2209](six_driver_consolidation.md#consolidated-builds), including the earlier `SixDriver` HIL candidate. Use six BTT TMC2209 v1.3 carriers. Both regulator motors match the 1.5 A gantry motors. Each UART has one driver at address zero. Keep the four gantry DIAG leads, the DRIVER6 routing shunt and the six motor connections unchanged.

| Socket | Motor | Private UART | Only carrier setup shunt | StallGuard |
| --- | --- | --- | --- | --- |
| DRIVER0 | Z | PC4 | J1C 7–8 | PE1, SGTHRS 16 |
| DRIVER1 | Y | PD11 | J2C 7–8 | PG15, SGTHRS 20 |
| DRIVER2 | X right | PC6 | J8C 7–8 | PE2, SGTHRS 24 |
| DRIVER3 | X left | PC7 | J9C 7–8 | PE3, SGTHRS 24 |
| DRIVER4 | P (print) | PF2 | J14C 7–8 | Off, J20 open |
| DRIVER5 | R (refuel) | PE4 | J15C 7–8 | Off, J21 open |

Support Z and isolate **all** supplies including USB/Pi backfeed before changing wiring. The six top PDN posts must be isolated, including removal of the former P–R link. Leave the regulator DIAG posts unconnected. Keep the P and R home switches on PG11 and PG12. The earlier PF2 broadcast instructions apply only to the mixed harness.

With the six-driver harness, leave motor power **OFF** through boot, flashing, SAFE and after restoration. Use the [attended procedure](../../docs/pi_development_workflow_plan.md#six-driver-qualification-on-lc-001) for power transitions. Restoring `v1.3.1` restores software only. Before running the released app, restore and verify its original TMC2208 hardware and PC6 shared wiring with all supplies isolated.

## Firmware handoff and recovery

The following sections describe archived mixed harnesses. Do not apply those instructions to the six-driver layout.

Released `v1.3.1` and the Y-only `246c37a7` send TMC2208 settings on USART6 TX / PC6. The dual-X build sends the existing four register packets on PF2 at 115200 baud, 8N1. It repeats them after motor power returns with all six enables inactive, checks the MCU pin level for each transmitted bit, and refuses motion if transmission fails. The shared TMC2208s have no individual acknowledgments. Verify the signal at a carrier before relying on powered Z, P or R. Those axes stay disabled during this X test.

### Attended dual-X checkout

Build with `-DiagnosticsProfile DualX` and use the Windows firmware wrapper with `-Action Attended-Driver1 -DualXProof`, a single candidate, the LC-001 bench grant and release `v1.3.1`. Keep motor power OFF for flashing, with the Pi and Octopus logic ON. Y stays on PD11/PG15. The X UART on PE6 leaves EXTI6 assigned to the PG6 X home switch. These connections reserve J72 for SWD.

1. Start with the gantry square near the center, both home switches clear, 50 mm or more of free travel each way, unobstructed X/Y homing, Z supported, heads and plate removed, the gripper empty and pressure at ambient. The operator stays at the independent motor cutoff and E-stop. The runner flashes once and verifies the build and SAFE. At the first Windows prompt, turn motor power ON. Selector 2751 checks both chips, address straps, register readback and six acknowledged writes to each X while the peer write counter stays unchanged. The bridges stay disabled throughout checkout.
2. Selector 2752 sets the right-hand sensitivity to 255 and the left to 0. One positive direct X move commands up to 1,200 logical units at 2,000 units/s. A short WAIT is already queued behind it. The right DIAG must interrupt the move. If checkout or the proof fails, the runner proceeds to power-off recovery.
3. After a successful right proof, turn motor power OFF at the Windows reset prompt, verify that the gantry is square and switches clear, and press RESET once with logic power on. A fresh SAFE run and boot evidence verify the reset. At the next power prompt the runner repeats checkout, homes X and Y and disables the bridges before selector 2753 sets right to 0 and left to 255. A single diagonal commands +1,200 X and +200 Y from the homed backoff with both speed caps at 2,000. A left DIAG must interrupt both axes.
4. Each pass requires the selected interrupt source, interrupted STEP counts, all three XY enable pins reading disabled, a paused empty queue and the trailing WAIT retired without execution. The receipt records the boot, source, counters and serial evidence for each leg. A reconnect can retrieve the receipt. A wrong-side trip, an uninterrupted move, a lost link or an unexpected reset ends the trial.
5. Turn motor power OFF at the final prompt. Recovery restores the exact release, verifies SAFE 30/30 and returns normal host access. Leave motor power OFF on the modified harness. These free-space settings establish DIAG routing and stop behavior. Mechanical threshold qualification and false-stop testing at operating speeds follow separately.

This choice keeps EXP1/EXP2 available for the detector and illumination harnesses, including PE14/15, PB1/PA6 and PE7/PE10. DRIVER6/7 are occupied electrically by these signal leads. The old socket-6 motor pilot drives STEP6/DIR6 as outputs and must be disconnected from the X DIAG wires before use. For rollback, inhibit motor power and follow verified release recovery. Before ordinary released motion, isolate all board power, remove the added leads and PF2 shunt, and restore the photographed carriers, jumpers and original PC6 feed. For return to the Y-only bench configuration, also restore the old X pair and PC6 feed while retaining the previously qualified Y wiring.

### Paired X threshold search

The untagged qualification build extends the Y threshold runner with an X-specific attended mode, `-Action Attended-Driver1 -XThresholdSearch`. Use one exact candidate, the LC-001 bench identity and the existing release recovery procedure. The search has a separate fixture grant from the two free-space interrupt proofs. Before power-on, the operator verifies the square gantry, both switches clear, unobstructed homing and free-space paths through (8000, 8000), and that the X home-side frame supports both sides squarely throughout the 256-edge sideways component. Keep the independent cutoff and E-stop in reach. Use the Windows operator console for power-on, one frame-contact observation and power-off before release recovery.

* Each numbered pull releases any previous contact, homes X and Y, and sets the speed caps. Both X drivers receive the same SGTHRS with the bridges disabled. Each write is acknowledged on its own wire. The report records each driver's IFCNT, both TSTEP readings, actual X edge rate and the interrupt source (right, left or both).
* Start with free travel. For contact, start at (3200, 8000) and command a diagonal toward X home. Only the admitted contact move can consume the X optical crossing. The Y switch and Y DIAG remain active. The MCU enforces crossing, debounce, speed, timeout and edge limits locally. A 50-edge positive X retreat queued behind the pull must be discarded when the bridges are inhibited.
* The owner's **6 mm** is a setup estimate. The stored shallow-384 calibration spans 10,740–10,760 logical X units over fifteen 4.5 mm intervals, giving about **160 active X edges/mm**. This is a nominal conversion. All acceptance decisions and receipts use emitted STEP edges. [Plate calibration](../../FreeRTOS-interface/Presets/Plates.json) and [firmware unit conversion](../Core/Inc/MotionUnitScale.h).
* With motor power OFF, independently check the distance from the raw optical transition to first square frame contact. This candidate accepts **928–992 active X edges** (nominally **5.8–6.2 mm** including measurement uncertainty). If the fixture falls outside those bounds or cannot be checked, decline the power prompt. The earlier 6 mm estimate and prior DIAG positions alone do not establish fixture geometry.
* Count from the first raw X optical crossing. A verified X DIAG from edge 992 through edge **1,248** meets the collision protection target of at most 320 commanded edges after earliest contact. The MCU inhibits both X drivers and Y immediately on any DIAG. The Pi records a later DIAG as **late**, with its source, edge count and timer reading. On a guard-only stop at the observation cutoff it records **miss**. A trip before edge 928 is early. A trip in the uncertain contact interval before 992 ends the search as inconclusive. The report retains the minimum and maximum possible delay after contact. The counts describe commanded motion while the carriage can be stalled.
* The local observation cutoff is **2,000 edges from the raw switch at 2,000 X edges/s** or **2,500 at 7,589 X edges/s**. These allow at most 1,072 or 1,572 commanded edges beyond earliest contact (nominally 536 or 207 ms at the requested rate). Each matched free/contact diagonal commands 6,160 major X edges and 256 minor Y edges. The free endpoint is (1840, 7744) and the nominal contact endpoint is (-2960, 7744). The MCU stops the contact move before its planner decelerates. After a scored contact, the next pull releases 3,200 X edges away from the frame and homes both axes before measurement.
* The Pi starts at **SGTHRS 24** within a range of **1–48**. Clear controls and timely contact stops at both speeds permit a lower probe. A late or absent trip at 24 requests 25 if there is no lower screened candidate. Further misses expand the search upward in steps of four. A free-space trip or an early contact-approach trip excludes that setting and higher sensitivities for the session. Once outcomes bracket a feasible interval the Pi bisects it. Empty intervals, exhausted trial budgets and uncertain evidence are reported. The Windows console asks once for observation of square frame contact on the first verified contact DIAG.
* At each new setting, run a clear control before the slow contact diagonal. A timely slow stop admits the fast screen and matched fast contact. Both X driver TSTEP readings and measured X rates are checked. The measured free and contact rates must agree within 5% of the requested rate. The control also includes 720-edge hops and 4,800-edge moves in both directions at a 40,000-edge/s ceiling.
* Reserve enough of the 20 trials to confirm a screened candidate. Qualification requires five verified hits and two clear controls per speed at the same setting. The report identifies the lowest setting verified in this session. The Pi records numbered trials, their matched free controls, driver sources, queue evidence and the fixture bounds. The session ends with motor power OFF, verified v1.3.1 and SAFE 30/30.

### Drawings and firmware references

- [Octopus schematic, sheet 1 for sockets and jumpers and sheet 5 for MCU nets](../../Documentation/Octopus_board/BIGTREETECH%20Octopus%20-%20SCH.pdf) · [Octopus v1.1 component-side pinout](../../Documentation/Octopus_board/btt_octopus_1.1_pins.png) · [LC-001 annotated motor and switch locations](../../Documentation/Octopus_board/octopus_board_annotated.svg)
- [BTT TMC2208 V3.0 manual, UART solder-link options](../../Documentation/TMC2208-V3.0%20manual.pdf) · [STM32F446 alternate function tables](https://www.st.com/resource/en/datasheet/stm32f446zc.pdf) · [Existing shared TMC2208 packet writer](../Core/Src/TMC2208Driver.cpp)
- [BTT TMC2209 V1.3 carrier schematic, P1A and R10](https://github.com/bigtreetech/BIGTREETECH-Stepper-Motor-Driver/blob/master/TMC2209/V1.3/Schematic/TMC2209%20V1.3-SCH.pdf) · [TMC2209 datasheet, §§2.2 and 4.3](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf)
- [Installed Y wiring and rollback](driver1_y_stallguard.md) · [Gantry motor assignments](../Core/Src/Stepper.cpp) · [MCU peripheral assignments](../freeRTOS_LabCraft.ioc) · [USART6 initialization](../Core/Src/main.c)
- [Detector signal allocation](https://github.com/ccmeyer/LabCraft_engineering/blob/be2a18b8fe6ece104136ae4699d0fd6e3ab0004e/hardware/droplet-detector/rev-a-m4/review-4/Harness-and-interface.md) · [Illumination signal allocation](https://github.com/ccmeyer/LabCraft_engineering/blob/be2a18b8fe6ece104136ae4699d0fd6e3ab0004e/hardware/illumination/rev-a-m2.2.2/source/assembly/Assembly_and_Harness.md)
