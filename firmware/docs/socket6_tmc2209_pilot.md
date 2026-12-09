# LC-001 socket 6 TMC2209 checkout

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

## Offline builds and limits

The default firmware gate builds Production. The separate build command is `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -DiagnosticsProfile Socket6Pilot`. Its artifact is `firmware/artifacts/developer/LabCraft_firmware_socket6.bin`. The local qualification branch places the measured pilot bytes at the existing tracked candidate path so both ends of the session can verify them. The implementation branch retains the default Production artifact. Each build embeds a timestamp and a rebuild needs its own identity check before hardware use.

The host tests exercise the target UART algorithm with a simulated carrier, including a LOW turnaround, a HIGH preamble, clock offset and drift, missing or malformed replies, and timed release after transmission or a missed deadline. They also check register change/restore and counter wrap. The simulated LC-001 tests cover candidate and release flash custody, corrupt results and closure. Electrical levels, handoff timing on the actual board and driver replies remain physical measurements. A software interrupt and an idle DIAG reading do not establish a StallGuard trip. The next motor experiment needs the motor's rated phase current and an agreed, bounded load and speed. It can then measure SG_RESULT, observe a real rising DIAG edge and compare stop latency with a physical reference.
