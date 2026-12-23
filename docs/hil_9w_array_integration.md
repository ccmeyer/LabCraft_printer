# HIL-9W · Integrate Pause and Print Array positioning

The HIL branch now includes the application corrections independently
reviewed in HIL-9V. This milestone covers Windows simulation. The head
starts in the simulated gripper. Rack pickup, rack return, Pi operation
and approval of the [water fixture](hil_9u_array_fixture.md) remain open.

| Behavior | Reliability revision | Local HIL revision |
| --- | --- | --- |
| Hold new array work through Pause and verified Resume | `81ce95d8` | `1db7339a` |
| Stop launch at a refused plate approach | `d2d3ac5e` | `397d854e` |

The integration starts at `8411b8be`. Only the two reviewed corrections
were selected. The status helper was already identical. The application
versions of [View](../FreeRTOS-interface/View.py),
[Controller](../FreeRTOS-interface/Controller.py) and
[Machine](../FreeRTOS-interface/Machine_FreeRTOS.py) match the reviewed
reliability commit. No MCU protocol, firmware source, deployment or
hardware admission changed.

## Rehearse locally

Use the [isolated Windows environment](windows_worktrees.md).

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--runxfail',
    'tests/test_array_pause_dispatch.py',
    'tests/test_array_positioning.py',
    'tests/test_hil_array_fixture.py',
    'tests/test_hil_four_wells.py',
    'tests/test_hil_array_integration.py'
)
```

The four previous expected failures now run as ordinary assertions.

- **Transport Pause.** The app can receive completion after the user
  requests Pause. It saves the completed well exactly once and holds
  further planning and transmission. Resume needs a fresh unpaused status
  from the current session and a drained reader. The
  [four-well peer](../tests/test_hil_four_wells.py) exercises separate
  reads and a split burst. It also injects the former early C1 move into
  replay to check that the validator still rejects it.
- **Physical waypoint.** Print Array uses the saved location named
  `pause` to approach the plate. A failed approach must end the launch
  before profile enable or any well command. The
  [fixture test](../tests/test_hil_array_fixture.py) rejects a missing
  or incomplete waypoint and each of five motion requests independently.
  It checks the accepted prefix and reopens the experiment to verify
  zero credit on a fresh plate. The
  [positioning tests](../tests/test_array_positioning.py) also cover
  gripper confirmation, Clear, motion trust and retry of a partial plate.
  An already saved A1 remains saved and only B1 is eligible on retry.
- **Complete array.** The [combined test](../tests/test_hil_array_integration.py)
  runs the entry sequence, four ten-pair allocations and parking through
  the application queue. It pauses when B1 or D1 completes. The next XY
  move or final profile disable must wait for release. The saved plan
  stays active until park completion, then reopens with exactly ten
  credits per well. A separate refusal during descent checks pending,
  timed out, refused and exceptional Clear requests. No implicit retry
  or gripper opening is allowed.

## Simulator corrections

The original release simulation supplied only status chunk zero before
the next well supplied another zero. The corrected peer delivers both
chunks in order. In [the history sequence](../tools/qualification/hil/array_observer.py)
the peer now acknowledges B1 once before waiting for the busy lookup.
This keeps the simulated device responsive while the Pi-side worker
finishes. The mock still has to demonstrate actual lookup overlap with
printing and status delivery. The queue retry and serial silence limits,
[replay checks](../tools/qualification/hil/array_replay.py) and recorder
rules are unchanged.

## Limits and rollback

The tests use synthetic machine status and disposable files. They cannot
verify actual travel, grip, liquid delivery, memory usage on the device
or electrical timing. D04/D05 require separate physical evidence. See the
[batching assessment](hil_9s_tracked_resources.md) and
[operator recovery notes](print_recovery.md#print-array-pause-and-queue-clear-safety).

To undo the entire local integration, revert the HIL-9W rehearsal commit
including its matching Production artifact, then `397d854e` and
`1db7339a` in reverse order. That would restore both defects. Keep
powered array work on hold in that case. No printer rollback is needed.
