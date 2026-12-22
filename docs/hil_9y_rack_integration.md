# HIL-9Y · Rack pickup and return integration

> Historical application behavior. [HIL-10D.2](hil_10d2_rack_integration.md)
> now requires verified Home after inspection. Use the current
> [operator procedure](rack_transfer_recovery.md).

The HIL branch takes the application change from `ed58cf10` as
`b22a9356`. The [39 rack cases](hil_9x_rack_array.md) are mandatory.
They run with a temporary metadata directory and a fake serial port.
The physical D04/D05 run remains open.

## What changed

| Event | Required result |
| --- | --- |
| A step is refused while planning | Discard the whole route before sending the first command. Preserve the original queue number, head assignment and experiment. |
| Pickup or return starts | Save the interruption record before transmitting. The slot and head remain bound to the same request. |
| The gripper command completes | Update the displayed inventory once. Keep the record until withdrawal and the final position are verified. |
| The transfer is interrupted after transmission may have begun | Stop dependent work. Keep Home, printing and new transfers blocked even after Clear or restart. |
| Review Rack is cancelled | Leave the record and block in place. |
| A verified operator review is completed | Reconcile the rack, send no commands and require fresh Home and slot confirmation. Preserve all well credits. |

[Controller](../FreeRTOS-interface/Controller.py) checks entry and owns
the review decision. [RackTransfer](../FreeRTOS-interface/RackTransfer.py)
stages the route and binds the callbacks. [Machine](../FreeRTOS-interface/Machine_FreeRTOS.py)
owns transport, the reader boundary and queue. A successful Load or Unload
request means the app accepted work. It does not establish mechanical
capture. Neither button resumes a paused transport.

## Reproduce on Windows

Use the [isolated worktree environment](windows_worktrees.md).
These tests require no machine data, device or Pi access.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q', '--runxfail', '--tb=short',
    'tests/test_hil_rack_array.py', 'tests/test_hil_rack_interruptions.py',
    'tests/test_rack_transfers.py'
)
```

- The [round trip](../tests/test_hil_rack_array.py) compares the full
  outgoing sequence from an empty gripper and Water head in slot 1
  through four ten-pair wells, park and return. The test confirms the
  pending record survives the final command until fresh status arrives.
- The [interruption cases](../tests/test_hil_rack_interruptions.py)
  cover pickup and return. They vary completion before Clear, first
  reported after the acknowledgment, and cancellation. Each test tries
  Home, another transfer and Print Array before simulated review.
  Reopening the experiment must show the same saved state, including
  all four credits when the interruption occurred during return.
- The [application tests](../tests/test_rack_transfers.py) cover the
  queued imager, calibration chip, partial writes, dialog handling,
  changed identity, restart and split reader bursts. A partial next
  frame must keep the transfer pending even at the final endpoint.

## Offline result

All 1,454 tests across 66 Windows test files passed with no skips,
including the 39 HIL rack cases and 91 application transfer cases.
All 28 original failures now pass without expected-failure marks.

A separate process test exited immediately before or after the pickup
Close callback and before or after the return Open callback. Each new
process blocked Home, Load, the queued sequence and Print Array. Cancelling
review preserved the block. Confirming the simulated review sent zero
frames and required fresh Home and slot confirmation. Reopening the
original experiment showed zero pairs at pickup and ten per well after
printing, unchanged in all four cases.

## Before powered work

Agree on the LC-001 procedure for a head that may be engaged or only
partly withdrawn. Follow the [rack recovery procedure](rack_transfer_recovery.md).
The software cannot sense possession. An idle queue, a completed pulse
and an operator dialog cannot establish physical clearance.

The [water fixture](hil_9u_array_fixture.md), actual rack and plate
route, handling, and [D04/D05 collection](hil_9s_tracked_resources.md)
still require review. This change provides no new admission, Pi wrapper
or permission for motion, flashing or printing.

## Rollback

Revert the HIL-9Y test and documentation commit with its matching
Production build, then `b22a9356`, to return to `b461b3de`. Never roll a
machine back to an app unaware of an unresolved transfer. Preserve
the record and follow the recovery procedure first. The offline
integration changes no installed firmware.
