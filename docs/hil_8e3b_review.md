# HIL-8E.3b | Recovery application integrated, firmware on hold

**Follow-up.** [HIL-8E.3b.1](hil_8e3b1_integration.md) reproduces the
finding below and integrates the corrected firmware. The two preview
builds in this earlier review remain excluded.

**Decision.** Keep C01 through C04 and D03 closed. The application changes
from M9C.8 and M9C.9 passed independent review. The M9C.10 preview passed
the original vacuum checks. A separate test found that a stop can still
be followed by a new regulator home worker. The HIL branch retains its
prior firmware. Neither preview build is eligible for installation.

## Application

The [Recovery dialog](../FreeRTOS-interface/CalibrationClasses/View.py)
and [Controller](../FreeRTOS-interface/Controller.py) match reliability
`227015c3`. Entry requires a live imager, idle queue, consistent command
counters and a ready transport. Follow-up actions require the original
dialog to own the operation and the preceding command to complete.
Closing the imager invalidates pending callbacks. A request that already
reached the controller can continue after the window closes.

The controller reads [model state](../FreeRTOS-interface/Model.py) and
uses the [machine queue](../FreeRTOS-interface/Machine_FreeRTOS.py) for
UART requests. Home Regulators sends `HOME_PR_BOTH(10000,1000,1000)`.
The controller board owns the command after acceptance. Stopping the
dialog cannot cancel a home worker. The model, queue implementation,
protocol, development updater protections and data paths are unchanged.

- [Recovery tests](../tests/test_printer_head_recovery.py) and
  [imager tests](../tests/test_droplet_imaging_refuel_panel.py) also
  match `227015c3`. The combined application, SIL and HIL selection passed
  743 tests with 21 Qt deprecation warnings.
- The [independent exercise](hil_8e3a_qualification.md#independent-application-review)
  passed on this worktree with an offscreen window, actual queue pump and
  simulated writes. All 12 close and callback orderings withheld late
  pressure requests. Reopening required retirement and a fresh click.
  Deliberate Restore/Close while still owned worked.

## What passed in the disposable firmware preview

The preview applied the firmware changes from `f04a8a54..be37de62` to
HIL `52f29ea0` outside Git. It retained the HIL printer instrumentation,
host coverage, watchdog checks and 2,048 B main stack. The three relevant
source files for the new finding matched M9C.10 byte for byte.

All 668 existing host tests passed. An additional 238 simulated transition
cases covered ENTER, target edits, direct return from Refill and EXIT
with several targets, including each of the 50 settling waits. A stop
before timer admission prevented the vented move. During an admitted move
the controller finished the monitored travel and withheld pressure restart,
dispense release and completion. Once publication won, the deferred Pause
observed a completed command. This resolves the previously reproduced
vacuum transition behavior in the preview.

## Blocking finding during the required fresh home

After a Pause during vented travel, the preview correctly requires Clear
and a fresh refuel home. The test completed Clear, selected a new normal
home and delivered a control at a known point. Each cell below shows how
many workers were newly notified **after** the control took effect.

| Control arrives | Pause | Clear | GOODBYE |
| --- | ---: | ---: | ---: |
| After dequeue, before taking ownership of HOME_REFUEL | 1 | 0 | 0 |
| After taking ownership, before starting HOME_REFUEL | 1 | 1 | 1 |
| After taking ownership, before either HOME_PR_BOTH worker | 2 | 2 | 2 |
| Between the print and refuel workers in HOME_PR_BOTH | 1 | 1 | 1 |

Ten of the twelve deliberately injected schedules admitted new work.
These counts do not estimate field frequency. In all affected schedules
the simulated vent opened, the worker reached the stepper home call and
the timer admission condition allowed a start under the modeled inputs.
The previous success counter stayed at 7. The home requirement stayed set.
No actual motor, valve, pressure or latency was measured.

At `be37de62` in `firmware/Core/Src` the relevant paths are as follows.

1. `Orchestrator.cpp` lines 397, 411 and 447 accept GOODBYE, Pause and
   Clear. The ownership check near 2037 blocks pending Clear and shutdown.
   A Pause can pass that check.
2. The ordinary home cases near 2400 and 2433 suppress dispense release
   while recovery is pending. They leave the separate `vacuumHome`
   argument false. The final check at 3181 covers the ENTER worker only.
   The ordinary path clears cancellation, marks the worker active and
   notifies it. The home workers run at priority 3 and Orch at 2.
3. The worker at 3103 calls `PressureRegulator.cpp` which checks the
   cancellation token, opens the vent at 1046 and calls home at 1085.
   The stepper's ordinary home motion uses `vacuumMove=false`.
   `Stepper.cpp` lines 582–587 allow admission with an unchanged stop
   generation, clear token and healthy regulator. The next task-level
   cancellation can come later.

The ordinary home path predates M9C.10. It matters here because this
recovery sequence now explicitly relies on it. The test ran the actual
control cases, command selection logic, worker admission, home-with-valve
logic and timer predicate. Task scheduling, worker handoff, motor behavior,
peripherals and completion events were simulated. Two runs with the app's
home parameters agreed with the earlier alternate-parameter run. Successful
recovery, interruption during an existing home and ENTER worker rejection
were separate controls.

## Build compatibility and next steps

| Disposable Debug profile | Flash bytes | Linked RAM bytes | Main stack bytes |
| --- | ---: | ---: | ---: |
| Production | 332,544 | 102,344 | 2,048 |
| Pressure v3 | 345,808 | 104,072 | 2,048 |

Both profiles matched their ELF extractions and expected recorder markers.
Three existing compiler warnings remain. The Production resource screen
passed. These were isolated compatibility builds. The tracked binary,
admission pins and Pi were untouched.

Before integration, check each refuel and paired home handoff under stops,
including the second worker, cancellation of a worker already admitted,
immediate Resume, reconnect, pending Clear, fault precedence and successful
recovery. Simply setting `vacuumHome=true` would cause the outstanding home
requirement to block the very home needed to satisfy it. Preserve ordered
command cancellation and verify that no success, pressure release or
automatic follow-up slips through.

Recheck the corrected firmware independently. Only then integrate it, run
the combined Debug gate and build a fresh Pressure v3 image for the
[qualification sequence](hil_8e1_powered_session.md#qualification-order).
No publication, live grant or physical qualification follows from this review.

Evidence is under `LabCraft-verification/HIL-8E3b-52f29ea0` on the
workstation. See `report.json`, `app-parameters.log`, `app-parameters-repeat.log`,
`preview.log`, `app-replay.log` and `pytest.log`. To roll back the local
application change, revert its commit together with its tests. This would
restore the prior Recovery behavior. There is no device rollback.
