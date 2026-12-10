# LC-001 gantry StallGuard wiring

For the **non-Pro BIGTREETECH Octopus v1.1, STM32F446ZE, and BTT TMC2209 V1.3 carriers**. Y is the measured DRIVER1 installation. X is the next conversion. Z is shown so its pins can be reserved. The published `246c37a7` image supports the Y installation only. Keep motor power off with the proposed X/Z harness until a matching candidate is ready for attended checkout.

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
| Z, future conversion | DRIVER0, **M1**, MOTOR0 / J3. Keep the current TMC2208 and its wiring during X qualification. | When converting Z, remove only its legacy PDN branch and fit **J1C 7–8 only**, PC4 UART at address 0. | Future wire **J16-1 → empty DRIVER6 hole 4**. Fit **J25C 7–8** then to route it to **PE1 / EXTI1**. | **J31 / PG10** |

During X bring-up leave J25A/B/C/D open at DRIVER6 and only J24C 7–8 fitted at DRIVER7. No bridge goes across J18 or J19. Their pin 2s lead to existing printer switch circuits (PG10 and PG11). Preserve the Y wire on J17-1 and J23-2 without bridging either header. The future Z lead uses J16-1 without a bridge across J16; J16-2 belongs to X home.

## Identify the contacts before plugging in

1. Support Z, turn off motor and logic supplies, isolate USB/Pi backfeed and verify VM and board 3V3 are both at zero. Photograph the old X carriers, shunts, connector orientations and shared PDN branches. Use resistance mode on the unpowered board.
2. On the empty sockets, count along the **eight-hole control row** from its square EN pad. Hole 4 is the fourth from EN. STEP is 7 and DIR is 8. The two small DIAG/INDEX holes next to EN are outside that row. The four-wire motor plugs J13/J12 and the opposite socket row with VM and motor phases are separate. Verify hole 4 against the center of the C jumper row before connecting any lead. On DRIVER7, leave hole 8 beside the left UART lead empty: it connects to PA14/SWCLK.
3. On each new carrier, find EN, then count **EN, MS1, MS2, UART_RX** along the eight-leg control row. UART_RX is the TMC2209’s bidirectional PDN signal: **carrier P1A-5**, which mates with **Octopus socket contact 4**. With the carrier out, verify lead-resistance continuity from the intended exposed post to that fourth leg. BTT shows the neighboring UART_TX landing separated by normally unpopulated R10. A post marked “PDN” that fails this check cannot carry this connection. Use an insulated pass-through adapter exposing the verified fourth leg if necessary. Leave R10 in its factory state.
4. Identify the buried jumper rows with the carrier removed. **A** is the row whose center (2) has continuity to socket contact 2 (MS1); its 3V3 end is pin 3. For **J9A** bridge this center to the verified 3V3 end. **C** is the row whose center (8) reaches socket contact 4. Its 3V3 end is pin 9. A **7–8** shunt connects the center to the *opposite* end. Leave 8–9 open. Use a known board 3V3 point to identify the supply end. The only loose wires at installed X drivers land on verified top posts or the separate DIAG breakout.
5. On each two-pin DIAG header, pin **1** has direct continuity to socket contact **18** (carrier DIAG). Pin 2 is on the endstop side. Verify the source with the carrier removed. Seat each new carrier with **EN aligned to EN and VM to VM**.

## Preserve the existing TMC2208 feed

USART6 **PC6 is the existing transmit line**. The board also routes PC6 to J8C-7 and PC7 to J9C-7. Leave the X socket C rows open. The remaining TMC2208s still need their original shared connection after both X branches are removed.

- **Before removal**, identify the harness feed and record its resistance to the Z, print and refuel TMC2208 PDN points (DRIVER0/4/5). If two shared wires meet on an old X post, label upstream and downstream. Join those wires to one another in an insulated removable connector off the carrier. Insulate each unused X branch individually.
- **Check the source as well as the trunk.** Removing the old DRIVER2 carrier or its J8C shunt could remove the *only* PC6 feed even if the other three PDN posts still have continuity to each other. Verify the PC6-side path at **J8C-7** (underside pad or accessible breakout) to each retained PDN point before and after the swap. Preserve any existing series resistance. If the old X assembly supplied that feed, it needs a separate insulated **J8C-7/PC6 → original trunk input** pickup preserving that path and clearing the seated carrier. Keep J8C-8 isolated. If the pickup or original path cannot be verified, restore the photographed arrangement before applying power.
- With the new harness fitted, repeat those measurements. Each new UART lead must reach only its intended carrier PDN among the drivers. Verify there is no direct short to the other X PDN, Y PDN, the old trunk, ground or 3V3. Each new DIAG must reach only its listed input, with no direct short to the other DIAG, the adjacent endstop pin 2 or a supply. Compare direct continuity with the shorted probe leads. On-board pull resistors can produce a finite resistance. At DRIVER3 confirm MS1-to-3V3 continuity and MS2 unstrapped.

## Firmware handoff and recovery

The X candidate must use PD3 and PE6 as private half-duplex GPIOs, release each line for the reply, and retain the existing USART6 transmission for the TMC2208s. The first attended check should keep all bridges disabled, verify chip ID, address straps and register readback on each X, and show that a reversible write increments only the addressed driver’s IFCNT. Prove each physical DIAG path separately and retain the source in the fault record. Either X trip must stop both X drives and any coordinated Y move, invalidate position and retire queued motion before rehoming. SWD (J72, PA13/PA14) stays reserved. PE6 is used as GPIO for UART; EXTI6 remains routed to the PG6 X switch.

This choice keeps EXP1/EXP2 available for the detector and illumination harnesses, including PE14/15, PB1/PA6 and PE7/PE10. DRIVER6/7 are occupied electrically by these signal leads. The old socket-6 motor pilot drives STEP6/DIR6 as outputs and must be disconnected from the X DIAG wires before use. For rollback, inhibit power, follow verified release recovery, then isolate all board power, remove the added leads/shunts and restore the photographed carriers, jumpers and PDN feed before ordinary released motion. For return to the Y-only bench configuration, restore the old X pair and keep the previously qualified Y wiring. A release flash alone cannot restore a harness.

### Drawings and firmware references

- [Octopus schematic, sheet 1 for sockets and jumpers and sheet 5 for MCU nets](../../Documentation/Octopus_board/BIGTREETECH%20Octopus%20-%20SCH.pdf) · [Octopus v1.1 component-side pinout](../../Documentation/Octopus_board/btt_octopus_1.1_pins.png) · [LC-001 annotated motor and switch locations](../../Documentation/Octopus_board/octopus_board_annotated.svg)
- [BTT TMC2209 V1.3 carrier schematic, P1A and R10](https://github.com/bigtreetech/BIGTREETECH-Stepper-Motor-Driver/blob/master/TMC2209/V1.3/Schematic/TMC2209%20V1.3-SCH.pdf) · [TMC2209 datasheet, §§2.2 and 4.3](https://www.analog.com/media/en/technical-documentation/data-sheets/TMC2209_datasheet_rev1.09.pdf)
- [Installed Y wiring and rollback](driver1_y_stallguard.md) · [Gantry motor assignments](../Core/Src/Stepper.cpp) · [MCU peripheral assignments](../freeRTOS_LabCraft.ioc) · [USART6 initialization](../Core/Src/main.c)
- [Detector signal allocation](https://github.com/ccmeyer/LabCraft_engineering/blob/be2a18b8fe6ece104136ae4699d0fd6e3ab0004e/hardware/droplet-detector/rev-a-m4/review-4/Harness-and-interface.md) · [Illumination signal allocation](https://github.com/ccmeyer/LabCraft_engineering/blob/be2a18b8fe6ece104136ae4699d0fd6e3ab0004e/hardware/illumination/rev-a-m2.2.2/source/assembly/Assembly_and_Harness.md)
