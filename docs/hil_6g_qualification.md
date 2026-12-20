# HIL-6G | LC-001 pressure qualification handoff

**C04 ran twice and remains open.** Both 200-pair commands completed. Pressure
v2 rejected a print sample. Pressure v3 had no rejections and exceeded three
interval limits. Retain both outcomes. Every session restored v1.3.1 and
passed 30/30 release SAFE checks. Restoration and workload acceptance are
separate decisions.

This is an offline consolidation of seven existing HIL-6E.3 sessions for
the reliability owner. The M9C criteria are in `docs/m9_qualification_plan.md`
and `docs/m9_qualification_matrix.csv` at reliability `dee47a29`. The C01–C05 rows
and timing criteria are unchanged at `4ba2d0f8`. That revision holds B08 for
independent verification of M9B.4 before integration or advancing M9C.
No new run, hardware acceptance, limit change or regulator work is implied.

## Decisions to carry forward

| Case | Evidence on the tested pair | Treatment when selecting a candidate |
| --- | --- | --- |
| C01 passive | The original v2 session needs timing review. Its v2 repeat passed and the owner accepted it. The v3 passive session passed. | Preserve the two original first-SAFE flags. Passive results cover idle paths only. |
| C02 short train | The owner accepted the active ten-pair 2104 diagnostic. The whole session remains under review for its first SAFE. | Preserve both startup flags. Ordinary status traffic was suspended during the diagnostic. |
| C03 startup | v2 passed 11 stages and 15 commands with the shared startup. | Credit one dry transition on this pair. No steady vacuum or delivery claim. |
| C04 sustained | v2 failed on sample quality. v3 needs review for long gaps despite passing the mean-rate screen. | Replace the pending-measurement description in the next matrix revision with both results. Preserve the failure and all three review flags. |
| C05 electrical | No independent electrical trace. | Deferred by owner. Controller timer events cannot confirm physical valve edges, motion or liquid volume. |

## Session register

All sessions ran on LC-001 on 2026-12-20 UTC. The collector revisions below
are bench commits. Boot is the candidate controller boot count. The session
prefix resolves to a full ID and archive path in the external index.

| HIL-6E session | Case | Session ID prefix | Bench | Image | Boot | Summaries | Original timing result |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| .3 | C01 | `40029337` | `21bc18a8` | v2 | 140 | 6 | Review |
| .3a | C01 | `0b358d73` | `f2e06f8d` | v2 | 144 | 6 | Passed |
| .3b | C02 | `1ff11347` | `f2e06f8d` | v2 | 148 | 3 | Review |
| .3c | C03 | `37cb8b71` | `20cd872e` | v2 | 152 | 3 | Passed |
| .3d | C04 | `d28d0a11` | `20cd872e` | v2 | 156 | 3 | Failed |
| .3d.2 passive | C01 | `1fcc5f12` | `fd395a83` | v3 | 160 | 6 | Passed |
| .3d.2 powered | C04 | `c707983a` | `fd395a83` | v3 | 164 | 3 | Review |

| Firmware | Live build stamp | SHA-256 |
| --- | --- | --- |
| Pressure v2 | Dec 19 2026 20:17:16 | `147be650f9ad5ed2511495b4069f6f548db5942a52b36e1b573d407af5080e79` |
| Pressure v3 | Dec 20 2026 01:08:49 | `243197a4cbf303c88d5d31838c65ea4828a4053cac856cde8686acc5780ad71e` |
| Released v1.3.1 | Oct 16 2026 13:41:34 | `ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45` |

Each candidate binary matched the archived flash digest and its bench Git
object. The four bench commits share the application tree of `38d94231`.
Compared with `f8f66ddd`, the tested app differs in `Controller.py`,
`Machine_FreeRTOS.py`, `Model.py` and `View.py`. The v2 and v3 controller
trees differ in PressureProbe, PressureRejection and PressureSensor.
Review app and image equivalence explicitly before transferring any credit.
Neither sustained train exercised tracked allocations, restart or approval.

## Startup and commands

The idle wait precedes the initial SAFE. It belongs to collector setup.
The [shared startup audit](hil_6e3b1_audit.md) explains why the .3a change
did not cover .3b at the same bench commit. The two earlier handshakes
observed 128 UART bytes each. Each synchronized handshake observed 18.
The difference is associated with the timing change. Causality is open.

| Session | Idle wait ms | First SAFE print gap ms | Dispatch ms | MCU ACK wait ms |
| --- | ---: | ---: | ---: | ---: |
| .3 | Absent | **22.858** | **13.245** | 39.515 |
| .3a | 84.932 | 11.000 | 1.384 | 21.297 |
| .3b | Absent | **22.852** | **13.240** | 39.371 |
| .3c | 84.948 | 11.000 | 1.385 | 23.937 |
| .3d | 84.918 | 11.000 | 1.382 | 23.720 |
| .3d.2 passive | 84.943 | 11.000 | 1.386 | 25.672 |
| .3d.2 powered | 84.934 | 11.000 | 1.385 | 25.120 |
| SAFE review limit | — | 20 | 12 | 60 |

- **C01.** Each session passed sample timing (1054), ambient pressure (2210),
  driver configuration (2090) and the expected refusal of 1049. All 18
  passive summaries show zero valve starts and zero rejected samples.
- **C02.** The 2104 report passed 24/24. The 2149 export reproduced all
  20 alternating starts and completions, five peak records and three zero
  exceedance counts. The 19 adjacent gaps ranged from 25.225 to 53.371 ms.
  Nine print gaps ranged from 52.744 to 80.000 ms and nine refuel gaps
  from 51.960 to 101.294 ms. Both sensors advanced 94 samples during export.
  Maximum start ages were 7 ms print and 8 ms refuel. Home, print and refuel setup
  took 1.292, 1.943 and 1.428 s. The 19 intervals spanned 626.562 ms versus
  the five-train median of 619.914 ms, a 1.06% rate loss.
- **C03.** Both channels enabled, reached independent 1.0/0.5 psi targets,
  stopped and restarted with a 0.75 psi print preset. The dry refuel path
  entered vacuum, returned to ambient and restored +0.5 psi. The −1 psi
  stage met the ±120-count observation tolerance. The lowest captured
  refuel reading was −0.9247 psi during the ambient stage. The app took
  23.049 s with no pulses. Home, print, refuel and restart took 3.254,
  2.270, 1.728 and 0.923 s. Vacuum, ambient and recovery took 6.405,
  1.735 and 3.585 s.
- **C04.** Each session sent the same ten commands, including one untracked
  `DISPENSE(200, 20, 0)` at 1.0/0.5 psi with 1,300/3,000 µs widths. Both
  passed six app stages. Home and enable took 3.115/1.860 s on v2 and
  3.586/1.931 s on v3. No recorded setup time crossed the 25% review
  threshold against the corresponding reference. Starting travel still
  matters when interpreting setup costs.

## Sustained train evidence

The 20 Hz request sets the nominal cadence. The mean-rate screen uses the
matched 30.852 ms reference between adjacent starts. Estimated pairs/s is
500 divided by the mean gap in ms. The 30 s host deadline includes final
confirmation. The rate comparison excludes setup and confirmation.

| Measure | C04 v2 | C04 v3 | Criterion |
| --- | ---: | ---: | --- |
| Progress reports, final completed / remaining | 97, 200 / 0 | 96, 200 / 0 | Monotone, sum 200 |
| App dispense stage | 12.956 s | 12.829 s | Within 30 s |
| Print / refuel starts, timers completed | 200 / 200, 400 | 200 / 200, 400 | Complete |
| Mean adjacent gap, estimated pairs/s | 31.712 ms, 15.77 | 31.371 ms, 15.94 | Review above 5% rate loss |
| Rate loss, 1 − reference / measured duration | 2.71% | 1.65% | First integer mean alert 32,476 µs |
| Adjacent min–max, over limit / 399 | 25.058–73.977 ms, 0 | 25.057–**93.290** ms, 6 | Minimum 25 ms, review above 75 ms |
| Print min–max, over limit / 199 | 50.346–100.000 ms, 0 | 51.007–**120.011** ms, 4 | Minimum 50 ms, review above 110 ms |
| Refuel min–max, over limit / 199 | 51.016–101.000 ms, 0 | 50.983–**122.681** ms, 5 | Minimum 50 ms, review above 110 ms |
| Print / refuel rejected samples | **1** / 0 | 0 / 0 | Any rejection fails |
| Operator observation in original record | No unexpected behavior or intervention | Unrecorded | Keep observations specific to each run |

**v2.** Generation 2 recorded one rejected print sample and a 20.000 ms
gap between accepted readings. The original runner stopped before publishing the
performance digest. HIL-6G matched the supplied log to the archived
review hash and reproduced the [failure](hil_6e3d1_rejections.md).
The original digest binding is still absent. The record cannot identify the
rejection cause or place it at a specific pulse. The v3 repeat cannot clear it.

**v3.** The 93.290 ms peak ended at start 94, a refuel pulse. Its sample
was 3 ms old. The recorder assigned 68 ms to waiting for pressure readiness
with fresh measurements and 2 ms to other time. The next 26.721 ms interval
completes the longest print interval. The longest refuel interval spans
starts 56–58 and includes 39 and 31 ms of readiness waits. These windows
overlap. Do not add the exceedance counts. None of the five retained
records showed stale or mixed waits. They cannot establish the condition
at every pulse or measure air loss. The owner deferred regulator diagnosis
and tuning. The timing limits and review remain in effect.

**Historical alerts.** Keep the HIL-4 maxima of 94.981 ms adjacent, 121 ms
print and 125 ms refuel separate. The later records cannot identify the
earlier cause. Each sustained image has one trial. Do not pool the images
or infer a performance trend. The M9C matched-repeat rule for unexplained
rate loss was not triggered by these means. The gap flags and rejected sample
remain independent issues.

## Communication and resource checks

Values below are maxima in ms during the workload, excluding the initial
SAFE. Each ordinary app trace has one HELLO exchange, a matching acceptance
per transmitted command, one GOODBYE and both shutdown acknowledgments.
Each status count is identical on the sender and receiver.

| Measure | C02 active | C03 | C04 v2 | C04 v3 | Review above |
| --- | ---: | ---: | ---: | ---: | --- |
| Accepted print / refuel sample gap | 13.001 / 13.000 | 12.491 / 12.635 | **20.000** / 12.245 | 11.043 / 11.001 | 15 |
| Longest regulator loop period | 5.011 | 5.062 | 5.015 | 5.040 | 6 |
| Controller dispatch | 1.375 | 1.493 | 1.398 | 1.489 | 12 diagnostic, 2 app |
| Controller ACK wait | 11.307 | 44.617 | 35.397 | 14.106 | 60 diagnostic, 50 app |
| Host queue ACK | — | 5.597 | 5.543 | 5.607 | 10 |
| Status send | — | 18.675 | 18.661 | 18.871 | 25 |
| Controller / host status interval | — | 68.269 / 70.609 | 68.242 / 70.997 | 68.866 / 71.445 | 85 |
| Status frames, chunk 0 / 1 | Suspended | 168 / 167 | 147 / 146 | 150 / 149 | Any discrepancy |

Across 30 numbered shutdown summaries, minimum free heap was 12,648 bytes
against the 12,000-byte review floor. The smallest observed stack fraction
was 197 of 512 words free on Status (38.48%). Each reported task retained
at least a quarter of its allocation. Recorder update, critical body and
stack scan maxima were 4 µs, 20 µs and 3.775 ms, within 5 µs, 25 µs
and 5 ms. The [build comparison](hil_6e3d1_rejections.md) reports 342,888
flash / 103,024 linked RAM bytes on v2 and 343,616 / 103,056 on v3.
The minimum modeled margin remained 160 bytes after the 208-byte context
allowance. No v3 rejection occurred to measure the first-rejection path.
Unexercised fault paths and changed application code remain outside this result.

## Evidence and replay

The read-only verification at HIL `9db783ea` matched all 105 primary
receipt hash entries, checked the stored preflight hashes for .3c, .3d
and the .3d.2 powered recheck, and compared the seven candidate and
release SAFE summaries with the transaction records. All candidate SAFE
checks passed 30/30. Six same-boot witnesses passed 30/30. C02 instead
used its 24-result FULL report. All protected-state fingerprints matched
within each transaction. Final status showed a valid production-ready
released state, zero related processes and no blockers. The sole warning
in each session concerned a preserved additional worktree.

The external folder on the development machine is
`C:\Users\conar\LabCraft-verification\HIL-6G-9db783ea`.

- `verified/index.json` contains full archive paths relative to
  `LabCraft-verification`, source hashes, image and plan identities, raw
  command lists, timing results, retained peaks, status totals and stacks.
  Identify records by session, boot, generation and run ID together.
  The three normal app traces reuse the same numeric generation-2 run ID.
- `verified/sessions.csv` lists campaign identities and release results.
  `verified/measurements.csv` lists the 30 summaries. Empty interval cells
  indicate no measurements. The original folders remain authoritative.
- `verify.py` rechecks the seven source archives with the HIL Python
  analyzers. It expects the recorded v2 failure and the v3 review.
  Success means the historical results were reproduced. To run without
  writing files, use the HIL worktree with the pinned analysis sources.

```powershell
$folder = 'C:\Users\conar\LabCraft-verification\HIL-6G-9db783ea'
.\env\Scripts\python.exe -B "$folder\verify.py"
```

The [HIL-6F verification](hil_6f_verification.md) and its M9B.4 follow-up
are separate from these pressure records. After B08 verification, the
reliability owner can review which results apply to the selected pair
and record the remaining decisions. Keep electrical work and regulator
optimization deferred. Reverting this handoff removes only documentation.
No original evidence, application or device state needs restoration.
