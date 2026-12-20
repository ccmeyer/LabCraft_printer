# HIL-6E.3d.1 | First pressure rejection

**The original sustained run still fails.** The application on LC-001
completed its 200 pairs. The Pressure v2 recorder counted one rejected
print conversion during the app session. The maximum print gap between
accepted readings reached 20,000 µs, above the 15,000 µs review threshold.
M9C C04 remains open. This work was offline and leaves the approved v2
bench revision and the shared Pi unchanged.

## What the original run can establish

Run `d28d0a11-ffc8-42b8-8dc1-85f332b9cffc` used bench `20cd872e`.
The first SAFE and same-boot witness recorded no rejections. The timed
runner refused the generation 2 log. Restoration passed. All six
app stages and all ten commands passed. The sample gap is consistent with
one missed 10 ms update. Neither its location nor a causal link to the
rejection or a specific valve start is known.

The sensor task [selects a port and reads the sensor](../firmware/Core/Src/PressureSensor.cpp).
Either transaction can fail. For a received word, [PressureChannel](../firmware/Core/Inc/PressureChannel.h)
checks the two sensor status bits and applies the current pressure envelope
and step limit. A commanded vent can admit a fast fall under the existing
conditions. A rejected sample breaks readiness continuity. The [response
policy](../firmware/Core/Inc/PressureResponsePolicy.h) can recover from
a brief invalid reading before reporting a persistent fault. A successful
command therefore cannot certify zero rejections. The separate SAFE
watchdog window starts afresh and cannot settle the cause either.

## Failure replay

From the HIL integration worktree, set `$archive` to the directory
containing the original timing report, raw recorder log and attended
receipt. Use a prepared worktree environment with assertions enabled.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil replay sustained $archive
```

Expect exit 1 for the failed capture. A rejection can occur before either
`hil` or `performance` is available. [Replay](../tools/qualification/hil/evidence.py)
rechecks plan, receipt, startup, witness, restoration and app commands,
then checks the numbered logger stream through CLOSED. The original app
verdict is separate from the campaign failure. A different passing log
cannot clear that failure. Malformed or incomplete captures remain failed.

The original v2 timed receipt lacks a recorder digest. The independently
saved .3d review and fresh replay agree on SHA-256
`a16a32af3b9d4c631fd82707be364f2520a72691629fe5f59aaa9acda53e30da`.
The new replay still reports `recorder_digest_bound=false` and
`first_rejection=null`. Future complete rejection reports retain the
digest and per-session diagnostic fields in `pressure_rejection`.
An inconsistent saved rejection or a changed log fails verification.

| Saved campaign | Outcome after replay |
| --- | --- |
| HIL-4 startup | Passed |
| HIL-4 sustained | Review, retained 94.981, 121 and 125 ms peaks |
| HIL-6E.3c startup | Passed |
| HIL-6E.3d sustained | Failed, one print rejection with 20.000/12.245 ms print/refuel maxima |

## Pressure v3 recorder

Only Pressure qualification builds include the [snapshot](../firmware/Core/Inc/PressureRejection.h).
The MCU retains one first rejection across both ports in each generation.
All rejections increment the existing counters. An adjacent matching
HELLO retry preserves the record. A new session clears it. Each valid
conversion follows the existing timing path. The rejection path uses a
fixed record within the existing critical section. No additional acquisition,
logging, allocation or waiting occurs there.

[Shutdown](../firmware/Core/Src/PressureProbe.cpp) emits a numbered
`[Perf]` line after the two port summaries only if a rejection occurred.
The reader requires the exact version, sequence, run and generation.
This example is synthetic.

```text
[Perf] 23 reject id=23 generation=2 port=0 reason=3 ms=1510 timer_us=4294967295 raw=2240,1700 select=0 hal=0,0 active=1 starts=28,27
```

| Field | Interpretation |
| --- | --- |
| port and reason | 0 print or 1 refuel. Reasons 1 low rail, 2 high rail, 3 spike, 4 acquisition, 5 sensor status. |
| ms and timer_us | Session-relative milliseconds and raw wrapping TIM5 microseconds at observation. TIM5 shares the pulse clock. |
| raw | Incoming word and previous committed reading. A status rejection retains the status bits. Failed acquisitions have no incoming word, represented as zero on the logger and null in Python. |
| select and hal | 1 for failed multiplexer selection, 0 for the sensor read. HAL return status and error flags before recovery. Successful transactions record zeros. |
| active and starts | Whether this port's regulator was active and the cumulative print/refuel timer **starts** at observation. A pulse can still be in progress. |

The [decoder](../tools/pressure_performance_log.py) checks consistency
before returning rejection details. The session always fails qualification
on any rejection. A malformed record, invalid counts or unfinished
shutdown also prevents acceptance. A missing shutdown can prevent export
entirely. No command, wire protocol, sensor threshold or grant changed.

## Offline build verification

| Debug image | Flash bytes | Free flash | Linked RAM including reservations |
| --- | ---: | ---: | ---: |
| Production | 330,352 | 62,864 | 101,320 |
| Pinned Pressure v2 | 342,888 | 50,328 | 103,024 |
| Offline Pressure v3 | 343,616 | 49,600 | 103,056 |

Production differs from `56e9985b` only in three build-time bytes at
zero-based offsets 325817, 325820 and 325823. Pressure v3 adds 728 flash
bytes and 32 linked RAM bytes. All 18 modeled task margins match v2 with
208 bytes reserved for context. Pressure retains 288 bytes, PRNT 416
and MotorInit the minimum 160. The assertion and indirect-call exclusions
of the repository model still apply.

Both combined Debug gates passed 615 host tests each with zero ignored.
The two existing language extension warnings and unused crash test remain.
The linked listing shows no logging, transfer, allocation or delay calls
in the new snapshot and sample recording helpers. The update counter
includes the snapshot copy. Timing excludes some caller and critical
section overhead. Static checks cannot establish live latency or stack
headroom.

- Production, Dec 20 2026 01:19:33, SHA-256
  `0cbec01f518554f4bd0c87fa38c14761c9ffaaf9e940f649b6aadcaff7bf5172`.
- Pressure v3, Dec 20 2026 01:08:49, SHA-256
  `243197a4cbf303c88d5d31838c65ea4828a4053cac856cde8686acc5780ad71e`.
- Windows evidence directory `C:\Users\conar\LabCraft-verification\HIL-6E3d1-56e9985b`.
  See `resources-final.json`, `archive-replays-final.json`, `pressure-2.log`
  and `production-final.log`.

## Next decision and rollback

At the end of HIL-6E.3d.1 the v3 build was local and excluded from
attended use. [HIL-6E.3d.2](pi_development_workflow_plan.md#pressure-performance-capture)
subsequently pinned this exact image for separate qualification. Before any new
bench campaign, review the exact build, bind version and stamp, retain
shared startup checks and require the normal separate grants. Begin
with inhibited passive qualification. Measure update cost, critical
sections, sensor intervals, status traffic, stack and heap. Keep the
5 µs update, 25 µs critical body and 5 ms scan screens. Any further
powered trial requires its own review and authorization. A clean repeat
alone would leave the original rejection unexplained.

To roll back, revert this milestone with its matching Production image.
Retain all original captures and the prior v2 bench pin. No device
recovery is needed for the offline work.
