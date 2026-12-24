# LabCraft code map

Use the symbols below to trace the changed behavior. For test selection start
with the [root decision table](../AGENTS.md#choose-tests-by-consequence).
See the [application module boundaries and inventory](application_restructuring.md)
before splitting a shared file.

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

| Action | UI entry point in [View.py](../FreeRTOS-interface/View.py) or linked widget | [Controller.py](../FreeRTOS-interface/Controller.py), model and machine behavior |
| --- | --- | --- |
| Connect | `request_machine_connect_change` emits `connect_machine_requested` | `connect_machine` uses the simulated port in simulation. Physical connections use [USB metadata](../FreeRTOS-interface/PortClassification.py) to detect wrong device types. The controller retains connection checks and dispatch. |
| Review calibration results | `DropletImagingDialog` opens the [results table and history](../FreeRTOS-interface/CalibrationClasses/CharacterizationResults.py). | [CalibrationClasses/View.py](../FreeRTOS-interface/CalibrationClasses/View.py) restores the selection on refresh and handles loading and applying results. History is browse-only. |
| Check design size | Follow the experiment editor or CSV import into `ExperimentModel.estimate_design_size` and `validate_design_size`. | [Model.py](../FreeRTOS-interface/Model.py) reads the design. [DesignSize.py](../FreeRTOS-interface/DesignSize.py) counts runs and checks limits before generation. The model checks actual rows too. |
| Review experiment history | `MainWindow.show_experiment_audit` opens or reuses the [audit timeline](../FreeRTOS-interface/audit_timeline.py). | The model appends notes through `record_experiment_audit_event`. [ExperimentAuditReader.py](../FreeRTOS-interface/ExperimentAuditReader.py) reads events and builds Markdown. |
| Home | `request_homing` and `home_requested` | `home_machine` checks rack, regulator and motion recovery. `home_motors` handles `HOME_Z`, `HOME_XY` and `HOME_PR_BOTH`. Command submission alone cannot establish a new position. |
| Recover a regulator | The [recovery bar](../FreeRTOS-interface/regulator_recovery_bar.py) shows the fault and asks before each action. | `confirm_regulator_recovery` rechecks the snapshot. The machine owns the fault, queue-clear receipt and homing result. |
| Return an interrupted load | [RackBox](../FreeRTOS-interface/rack_box.py) offers Review Rack. A held head with unverified contents needs a separate return after Home. | `review_rack_transfer` and `return_reviewed_head` use the [transfer record](../FreeRTOS-interface/RackTransfer.py). Check the hold and inventory after cancellation and after return. |
| Print | `start_print_array` checks the current run state and eligibility | [ArrayControlState](../FreeRTOS-interface/ArrayControlState.py) reads terminal plan status and loaded-stock progress. `print_array` rechecks [head readiness](application_restructuring.md#print-head-preflight) and owns dispatch. Follow each well to its durable result. |
| Stop After Well | On a running array, `start_print_array` calls `request_array_soft_stop` | [ArrayStop.py](../FreeRTOS-interface/ArrayStop.py) selects the stop boundary. The controller waits for credits and confirmed clear before discarding later intents. Check [both Qt stop paths](../tests/system/test_virtual_workflow_soft_stop_composed.py). |
| Review an interrupted dispense | Experiment Design → Recovery and History | [ExecutionRecovery.py](../FreeRTOS-interface/ExecutionRecovery.py) checks whether the saved receipt can be reviewed. The model verifies and saves the decision. Check [reload and first dispatch](application_restructuring.md#interrupted-dispense-recovery) separately. |
| Pause and resume | `pause_machine` presents the machine controls | `pause_commands` holds dispatch. After `resume_commands`, [OperatorPause.py](../FreeRTOS-interface/OperatorPause.py) checks feedback. The controller owns [the next dispense](application_restructuring.md#pause-and-the-next-dispense). Check [mock serial](../tests/test_array_pause_dispatch.py) for delayed replies. [Water feedback](../tools/qualification/hil/d04_feedback.py) exercises this boundary. See [pause and recovery](print_recovery.md#print-array-pause-and-queue-clear-safety). |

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

Start with the outcome a change could break. Pick the cheapest row that can
show that outcome. Add another check only for a different risk.
For a control that opens one synchronous Qt dialog, reuse
[`drive_modal`](../tests/fakes/fake_qt.py) to interact with it and report
assertion failures back to the test.

| What needs to work? | Where to start |
| --- | --- |
| Calculations, state and saved data | Test the rule directly, e.g. [execution plans](../tests/test_execution_plan.py). For writes, use a temporary store and check a failed write or [reopen after migration](../tests/test_legacy_execution_migration.py). |
| Design counts and refusals | Start with the [size guard tests](../tests/test_experiment_design_size_guard.py). For editor or CSV behavior, use the [two mapped workflows](application_restructuring.md#design-size-and-limits). |
| Reaction wells | Check [drag, exclusions and cancel](../tests/test_experiment_design_well_selection_ui.py), then [editor integration](application_restructuring.md#reaction-well-selection) if the accepted layout changes. |
| Two-stock calibration | Check [bounded counts, preview and preserved progress](application_restructuring.md#two-stock-calibration). |
| Stock optimization | Check [rankings, ties and result presentation](application_restructuring.md#stock-scoring-and-editor-feedback) before choosing an editor or CSV scenario. |
| Experiment import | Check [table parsing](application_restructuring.md#experiment-import), [wizard interruptions](application_restructuring.md#import-wizard-and-shared-jobs) or [stock plan reuse](application_restructuring.md#stock-planning-inputs) according to the change. |
| Workflow guide and operator prompts | Check [current stock progress, manual refuel and recovery](application_restructuring.md#workflow-guide-and-interventions). Use the mixed run for the guide through final head return. |
| Experiment dialogs | Use [direct Qt tests](application_restructuring.md#experiment-dialogs) for extra conditions, reaction previews and stock preparation. Check [additional conditions through recalculation](application_restructuring.md#additional-conditions) when generated rows change. |
| Configuration confirmation | Check [preview choices and guarded writes](application_restructuring.md#configuration-review) separately. |
| Nozzle checklist | Check [session counts, manifest and failed writes](application_restructuring.md#nozzle-position-checklist) with temporary data. |
| Calibration verdicts and cleaning | Use [prompt tests and the simulated cleaning workflow](application_restructuring.md#calibration-prompts) for operator choices and interrupted moves. |
| Stocks and reactions | Check [identity, printing mode and progress](application_restructuring.md#stocks-and-reactions) before selecting a simulated print. |
| Stream weighing | Use [balance and mass entry tests](application_restructuring.md#stream-weighing) for connection, cancellation and manual entry. |
| Capture timing reports | Check [diagnostics snapshots](../tests/test_droplet_capture_performance_diagnostics.py) and [trace cleanup](application_restructuring.md#capture-diagnostics). |
| Calibration settings | Check [profile and action choices](../tests/test_online_stream_ui_integration.py) and the [two cancellation cases](application_restructuring.md#calibration-settings-check). |
| Audit Timeline | Run [test_simulated_main_window_audit_workflow](../tests/test_experiment_audit_window.py) directly. It exercises Qt note entry, refresh, export, cancellation, write failure and reopening in a disposable experiment. |
| Calibration selection | Use [table and history tests](../tests/test_droplet_imaging_summary_table.py) for sorting, filtering and refresh with identical measurements. See [calibration results](application_restructuring.md#calibration-results) for rechecks and retries. |
| Calibration candidates | [CalibrationCandidate.py](../FreeRTOS-interface/CalibrationCandidate.py) validates synthetic result data. Start with [candidate tests](../tests/test_sil_calibration_ui.py). See [application and reload](application_restructuring.md#calibration-candidates) for saved results. |
| USB device type | Use [synthetic port metadata](../tests/test_controller_port_classification.py) for wrong-device refusals, conflicting IDs and balance discovery. The simulated printer bypasses [USB classification](application_restructuring.md#usb-port-classification). |
| One Qt control | Exercise its input or signal and observe the result. See [movement](../tests/test_movement_box.py), [board status](../tests/test_board_status_reset_banner.py), [pause](../tests/test_view_pause_actions.py), [XY recovery](../tests/test_xy_motion_recovery_dialog.py) and [rack calibration](../tests/test_rack_calibration_ui_workflow.py). |
| Start or resume eligibility | Check [dispatch guards](../tests/test_controller_print_guards.py) and the [actual Qt controls](../tests/test_view_array_controls.py). A completed stock can allow another head. A completed plan blocks all printing. |
| Rack and print recovery | Choose the [focused test for the interruption](#rack-and-print-recovery) before scheduling a larger workflow. |
| Operator workflow | Explore the [interactive app](simulation.md#interactive-hardware-isolated-simulator) or repeat a [Qt workflow](sil_virtual_workflow_operator_runbook.md) with the simulated machine. The [two-stock run](../tests/system/test_virtual_workflow_multi_stock_composed.py) uses the actual rack controls. |
| Commands and replies | [Drive gantry or regulator recovery through Qt](application_restructuring.md#gantry-and-regulator-recovery) with the shared memory-only port. Check the bytes, the hold on missing feedback and the final app state. Use [reader tests](../tests/test_recovery_reader_boundaries.py) for additional frame variants. |
| Device behavior | Start with [firmware host tests](../firmware/AGENTS.md) or [recorded HIL evidence](../tools/qualification/hil/README.md). Use the [guarded Pi procedure](pi_development.md) for actual motion, pressure response or stack headroom. |
| Release | Reconcile the [release inventory](release_process.md#release-test-coverage) against the exact application and firmware candidate. |

For example, run all four regulator cases offline from the repository root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', 'tests/test_regulator_recovery_workflow.py')
```

The component owner runs the same behavior checks before and after a move.
Preserve assertions when changing an import, patch target or source inventory.
Use [changed-path suggestions](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane)
as leads. A shared file can suggest unrelated workflows, and an empty list
can still have a direct test above. When a workflow moves, update its
[source areas](../tools/virtual_workflows/manifests/capability_coverage_v1.json).
Coordinate edits to shared drivers and fixtures with one owner. Share setup
once two real workflows need it. Recheck interactions when integrating.

### Rack and print recovery

Choose by operator action and what must be observed. These focused tests
run through pytest, so the registered scenario selector can miss them.
The links in the first column give the commands and expected outcomes.

| Behavior under change | Start here | What to vary |
| --- | --- | --- |
| [Review Rack after Load](application_restructuring.md#rack-recovery) | [test_no_hardware_application_roundtrip](../tests/test_rack_transfers.py) | Interrupt pickup or supply a saved hold. Choose In slot or Securely held. |
| [Keep Paused → Resume Entire Array](application_restructuring.md#pause-and-the-next-dispense) | [test_water_pause_in_application](../tests/test_hil_rack_array.py) | Change the tuple of wells to pause during. |
| [Disconnect → Resume Print](application_restructuring.md#interrupted-dispense-recovery) | [test_water_disconnect_in_application](../tests/test_hil_rack_array.py) | Change the interrupted well after prior credit. Only the simulator can confirm cancellation here. |
| [Partial or conflicting receipts](application_restructuring.md#interrupted-dispense-recovery) | [Qt review and memory-only serial tests](../tests/test_dispense_operator_workflow.py) | Vary the receipt. Check the first outgoing dispense or prove that printing stays blocked. |

For raw frames and the order of printer feedback, use the
[serial Water rehearsal](../tools/qualification/hil/rehearsals.md#four-well-rehearsal).
For physical delivery, motion or timing, use the relevant hardware procedure.
