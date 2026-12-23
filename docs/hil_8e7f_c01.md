# HIL-8E.7f — Measure Pressure v4 on an inhibited C01

The [shutdown recorder](hil_8e7e_recorder.md) adds evidence for the
open-air sample rejection. C01 checks that the reader can collect this
evidence and that the recorder stays within the existing passive timing
and memory budgets. A passive pass cannot explain the powered rejection
or isolate the recorder's incremental cost from run-to-run variation.

## Candidate and scope

Use the retained ELF export from source `8f375cf7`. Its 347,872 bytes
have SHA-256 `ebd9c4cb7843f95cfdb830293a56b75007e95c509adffe3018a8456fbbaee397`
and stamp `Dec 21 2026 12:40:07`. Rebuilding can change this identity.
The integration branch retains Production and has no parent pin. The
bench stage changes only `firmware/artifacts/LabCraft_firmware.bin`.
Require both [dry runs](pi_profiles.md#multi-candidate-safe-pilot) and
follow the [C01 procedure](pi_development_workflow_plan.md#c01-on-lc-001)
for approvals, preflight, attendance and recovery.

The preview, retired v3 image and final v4 image stay out of standalone
and application pilots. The v3 C01 predecessor remains bound to its old
image. Even a C02 pin cannot enable v4. Hold C02, C03 and C04. Preserve
the earlier failure and review the inhibited result before considering
any powered changes.

## Assessment criteria

- Match both watchdog reads, installation, idle SAFE, all four service
  checks and the final same-boot SAFE. Require zero valve starts and
  six distinct runs. No intermediate reset or automatic retry.
- Replay all six generations with the exact v4 digest and stamp. Require
  both vent edges and six visits on each port in every generation.
  Preserve raw logs and reader diagnostics. A rejection, missing record,
  downgrade or incomplete drain fails qualification.
- Review the replay receipt's `recorder` section alongside the reader
  log. It reports bytes, the host drain interval, per-run visits, sample,
  dispatch and ACK maxima, update and critical-section times, stack
  scans, free stack words and minimum heap. The host drain interval
  includes a fixed wait of at least 1.1 seconds. It does not measure
  when the last UART byte left the board.
- Keep the existing screens of 20 ms for each sensor, 12 ms dispatch,
  60 ms ACK wait, 5 µs update, 25 µs critical body and 5 ms stack scan.
  Require at least 25% free task stack and 12,000 bytes minimum heap.
  Any review flag blocks progression. Compare with the earlier v3
  passive capture by generation and record differences.
- Verify v1.3.1 restoration, SAFE 30/30, independent Status and normal
  access. Keep recovery and qualification outcomes separate.

## Local verification and withdrawal

The Debug firmware gate ran 683 host tests. The Production artifact
matched the ELF export and changed only in its stamp. All 49 files
from the prior archive matched. The simulated reader exercises v4
through the Pi supervisor, journal and host replay. The older C02
supervisor tests use a separate synthetic v3 predecessor. Local evidence
is in `LabCraft-verification/HIL-8E7f-8f375cf7` under the Windows profile.

To withdraw before use, leave the bench branch unpublished and unpinned.
Never merge its image or pin into integration. For an interrupted run
follow the original session's recovery procedure. Preserve the evidence
and keep access blocked until recovery is verified.
