# LabCraft code map

Use the symbols below to trace the changed behavior. For test selection start
with the [root decision table](../AGENTS.md#choose-tests-by-consequence).

## Startup

- [App.py](../FreeRTOS-interface/App.py) enters `main()` and `run_application()`.
  Startup checks the instance lock and machine data before constructing the
  main window. See [startup and recovery](application.md#application-startup).
- [ApplicationComposition.py](../FreeRTOS-interface/ApplicationComposition.py)
  provides `production_dependencies`, `development_dependencies`,
  `simulation_dependencies` and `build_application_components`. Start
  [interactive simulation](simulation.md#interactive-hardware-isolated-simulator)
  to use Qt with isolated dependencies. `Presets/` contains starter templates
  and assets. Live machine data belongs in the authorized external store.
- [main.c](../firmware/Core/Src/main.c) calls `MX_ORCH_Init()` and starts
  `MX_COMM_Init(&huart2)` from the default task. See the
  [firmware map](../firmware/docs/repo_map.md) for module responsibilities.

## Trace a user action

| Action | [View.py](../FreeRTOS-interface/View.py) | [Controller.py](../FreeRTOS-interface/Controller.py) and machine behavior |
| --- | --- | --- |
| Connect | `request_machine_connect_change` emits `connect_machine_requested` | `connect_machine` selects the connection for the active composition. |
| Home | `request_homing` and `home_requested` | `home_machine` checks rack, regulator and motion recovery. `home_motors` handles `HOME_Z`, `HOME_XY` and `HOME_PR_BOTH`. Command submission alone cannot establish a new position. |
| Print | `start_print_array` checks the current run state and eligibility | `print_array` begins the workflow. Follow each well to its durable result. |
| Stop After Well | On a running array, `start_print_array` calls `request_array_soft_stop` | Trace the soft-stop barrier before the next well. The [Qt driver](../tools/virtual_workflows/page_drivers.py) uses this control. |
| Pause and resume | `pause_machine` presents the machine controls | `pause_commands` and `resume_commands` may act during a well. [Water feedback](../tools/qualification/hil/d04_feedback.py) exercises this boundary. See [pause and recovery](print_recovery.md#print-array-pause-and-queue-clear-safety). |

## Follow a command and its feedback

1. [Machine_FreeRTOS.py](../FreeRTOS-interface/Machine_FreeRTOS.py) owns
   `add_command_to_queue`, `CommandQueue.add_command`, sequence numbers,
   framing and dispatch. Follow `send_next_command`, `send_command_to_board`
   and `_write_frame` to distinguish queuing from transmission.
2. [Comm.cpp](../firmware/Core/Src/Comm.cpp) starts communication in
   `Comm::begin`. Follow `HAL_UART_RxCpltCallback` and `Comm::handlePacket`
   through frame validation and command decoding.
3. [Orchestrator.cpp](../firmware/Core/Src/Orchestrator.cpp) handles receipt
   in `enqueueFromISR`. Check immediate control paths separately from queued
   commands dispatched by `executeCommand`. Inspect the applicable motion,
   pressure, gripper or printing module for physical effects.
4. Follow `Comm::sendAckWithSeq32` and status reports back through
   `Machine.update_status` and `Controller.handle_status_update` to
   [Model.update_state](../FreeRTOS-interface/Model.py). Distinguish an ACK,
   a completed operation and a saved credit. See [reader diagnostics](application.md#mcu-receive-diagnostics).

## Choose an existing test

Use [Qt workflows](sil_virtual_workflow_operator_runbook.md) for visible
behavior, [Python HIL](../tools/qualification/hil/README.md) for sequences and
recorded evidence, [host tests](../firmware/AGENTS.md) for device logic and
[guarded Pi procedures](pi_development.md) for physical observations.
