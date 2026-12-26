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
| [Execution plans and saved data](../FreeRTOS-interface/ExecutionPlan.py) | Test the rule directly, e.g. [execution plans](../tests/test_execution_plan.py). For writes, use a temporary store and check a failed write or [reopen after migration](../tests/test_legacy_execution_migration.py). |
| [Design size and refusals](../FreeRTOS-interface/DesignSize.py) | Start with the [size guard tests](../tests/test_experiment_design_size_guard.py). For editor or CSV behavior, use the [two mapped workflows](application_restructuring.md#design-size-and-limits). |
| [Reaction well selection](../FreeRTOS-interface/well_selection.py) | Check [selection rules](../tests/test_well_selection_model.py) or [drag, exclusions and cancel](../tests/test_experiment_design_well_selection_ui.py), then [editor integration](application_restructuring.md#reaction-well-selection) if the accepted layout changes. |
| Two-stock calibration | Check [partial progress](../tests/test_execution_two_stock_workflow.py) or [preview and counts](application_restructuring.md#two-stock-calibration). |
| [Stock optimization](../FreeRTOS-interface/StockPlanScoring.py) | Check [rankings and ties](../tests/test_experiment_forced_stock_preview.py) before choosing an [editor or CSV scenario](application_restructuring.md#stock-scoring-and-editor-feedback). |
| [Experiment import](../FreeRTOS-interface/ExperimentImport.py) | Check [parsing and errors](../tests/test_experiment_import.py) before the [CSV scenario](application_restructuring.md#experiment-import). For [test_water96_import_and_calibration](../tests/test_import_apply_transaction.py) use `--run-sil-lifecycle`. |
| [Water96](application_restructuring.md#water96-evidence-m41) | Use the [offline scenarios](application_restructuring.md#offline-water96-scenarios) for continuous printing, selected pauses and Stop After Well. Use `--run-sil-lifecycle` for [test_water96_print_pause_and_return](../tests/test_import_apply_transaction.py) through Qt or [test_water96_serial_credits](../tests/test_hil_rack_array.py) for the command and receipt comparison. Replay altered evidence with [test_verify_pass_credits](../tests/test_hil_tracked_array.py). |
| Water96 recording and launch | [Replay a saved print](execution_plan_v1.md#checking-a-complete-pass-offline) first. Use [test_interrupted_capture_cannot_confirm_print](../tests/test_hil_rack_array.py) for an interruption, [test_capture_does_not_change_paused_print_or_return](../tests/test_pass_capture.py) for recording errors or [test_water96_preview_and_execution_refuse_mismatches_before_ssh](../tests/test_operator_print.py) for launcher checks. |
| [Printing modes](../FreeRTOS-interface/PrintingModes.py) | Check stream and droplet defaults in [test_import_stock_aliases_and_defaults_survive_skipped_or_invalid_rows](../tests/test_experiment_import.py). |
| [Import wizard](../FreeRTOS-interface/experiment_import_wizard.py) and [background jobs](../FreeRTOS-interface/optimization_ui.py) | Check [test_import_wizard_retains_previous_report_when_job_invalidated](../tests/test_optimization_jobs.py) during [preview](application_restructuring.md#import-wizard-and-shared-jobs). |
| [Printed volume input](../FreeRTOS-interface/experiment_design_inputs.py) | Run [test_printed_volume_above_final_volume_is_rejected_and_styled](../tests/test_experiment_design_stock_input_validation.py). |
| [Stock preview feedback](../FreeRTOS-interface/experiment_optimization_results.py) | Check [target tooltips](../tests/test_experiment_design_target_preview_tooltip.py) for automatic and forced stocks. |
| [Stock planning inputs](../FreeRTOS-interface/StockPlanningInputs.py) | Check [plan reuse](application_restructuring.md#stock-planning-inputs) when [applying an import](../tests/test_import_apply_transaction.py). |
| [Workflow guide and operator prompts](../FreeRTOS-interface/experiment_task_list.py) | Use [widget tests](../tests/test_experiment_task_list_widget.py) for [current stock progress, manual refuel and recovery](application_restructuring.md#workflow-guide-and-interventions). Use the mixed run for the guide through final head return. |
| [Manual refuel](../FreeRTOS-interface/CalibrationClasses/ManualRefuelCheck.py) | Check [trial refusal and operator choices](../tests/test_manual_refuel_check_dialog.py). |
| [Printer head recovery](../FreeRTOS-interface/CalibrationClasses/PrinterHeadRecovery.py) | Check [interrupted restoration and stale callbacks](../tests/test_printer_head_recovery.py). |
| [Experiment dialogs](../FreeRTOS-interface/experiment_design_dialogs.py) | Check [additional conditions](../tests/test_experiment_design_additional_conditions_ui.py) or [reaction previews](../tests/test_experiment_reaction_preview_export.py) through Qt. |
| [Additional conditions](../FreeRTOS-interface/AdditionalConditions.py) | Check [round trips](../tests/test_experiment_additional_conditions.py) and [recalculation](application_restructuring.md#additional-conditions) when generated rows change. |
| [Stock preparation](../FreeRTOS-interface/stock_prep_dialog.py) | Check [save failure choices](../tests/test_stock_prep_dialog.py) in the [dialog](application_restructuring.md#experiment-dialogs). |
| [Configuration confirmation](../FreeRTOS-interface/configuration_review_dialogs.py) | Check [preview choices](../tests/test_configuration_change_preview.py) and [guarded writes](../tests/test_configuration_guarded_workflows.py) [separately](application_restructuring.md#configuration-review). |
| [Nozzle position checklist](../FreeRTOS-interface/CalibrationClasses/NozzlePositionChecklist.py) | Check [session counts and failed writes](../tests/test_nozzle_position_checklist_store.py) and the [manifest](../tests/test_nozzle_position_checklist_manifest.py) with [temporary data](application_restructuring.md#nozzle-position-checklist). |
| [Calibration JSON encoding](../FreeRTOS-interface/CalibrationClasses/JsonEncoding.py) | Verify saved NumPy values in [test_store_writes_capture_records_with_selected_label_and_unknown_reagent](../tests/test_nozzle_position_checklist_store.py). |
| [Calibration verdicts](../FreeRTOS-interface/CalibrationClasses/CalibrationVerdict.py) | Check [Save, Skip and stale results](../tests/test_calibration_verdict_dialog.py). |
| [Printer head cleaning](../FreeRTOS-interface/CalibrationClasses/PrinterHeadCleaning.py) | Run [test_imager_head_cleaning_sil_recovers_from_interrupted_move](../tests/test_sil_normal_ui_convergence.py) or check [dialog cancellation](application_restructuring.md#calibration-prompts). |
| [Stock solutions](../FreeRTOS-interface/StockSolutions.py) | Check [stock identity](../tests/test_stock_solutions.py) before a [mixed-mode print](application_restructuring.md#stocks-and-reactions). |
| [Reactions](../FreeRTOS-interface/Reactions.py) | Check [assignments and progress](../tests/test_reaction_collection.py). |
| [Stream weighing](../FreeRTOS-interface/CalibrationClasses/StreamWeighing.py) | Check [balance connection and manual entry](../tests/test_stream_gravimetric_balance_integration.py) or [capture and reopening](../tests/test_stream_gravimetric_capture.py) for [the imaging dialog](application_restructuring.md#stream-weighing). |
| [Capture timing reports](../FreeRTOS-interface/CaptureDiagnostics.py) | Check [diagnostics snapshots](../tests/test_droplet_capture_performance_diagnostics.py) and [trace cleanup](application_restructuring.md#capture-diagnostics). |
| [Calibration settings](../FreeRTOS-interface/CalibrationClasses/CalibrationModePreflight.py) | Check [profile and action choices](../tests/test_online_stream_ui_integration.py) and the [two cancellation cases](application_restructuring.md#calibration-settings-check). |
| [Audit timeline](../FreeRTOS-interface/audit_timeline.py) | Run [test_simulated_main_window_audit_workflow](../tests/test_experiment_audit_window.py) directly. It exercises Qt note entry, refresh, export, cancellation, write failure and reopening in a disposable experiment. |
| [Calibration selection](../FreeRTOS-interface/CalibrationClasses/CharacterizationResults.py) | Use [table and history tests](../tests/test_droplet_imaging_summary_table.py) for sorting, filtering and refresh with identical measurements. See [calibration results](application_restructuring.md#calibration-results) for rechecks and retries. |
| Calibration candidates | [CalibrationCandidate.py](../FreeRTOS-interface/CalibrationCandidate.py) validates synthetic result data. Start with [candidate tests](../tests/test_sil_calibration_ui.py). See [application and reload](application_restructuring.md#calibration-candidates) for saved results. |
| [USB port classification](../FreeRTOS-interface/PortClassification.py) | Use [synthetic port metadata](../tests/test_controller_port_classification.py) for wrong-device refusals, conflicting IDs and balance discovery. The simulated printer bypasses [USB classification](application_restructuring.md#usb-port-classification). |
| [Movement controls](../FreeRTOS-interface/movement_box.py) | Check that the [position marker](../tests/test_movement_box.py) follows machine updates. |
| [Board status](../FreeRTOS-interface/board_status_box.py) | Check [reset and fault displays](../tests/test_board_status_reset_banner.py). |
| [Pause dialog](../FreeRTOS-interface/recovery_dialogs.py) | Check [button choices](../tests/test_view_pause_actions.py). |
| [Operator pause feedback and dispatch](../FreeRTOS-interface/OperatorPause.py) | Use [mock serial](../tests/test_array_pause_dispatch.py) for delayed replies and the next outgoing command. |
| [XY recovery](../FreeRTOS-interface/recovery_dialogs.py) | Check [dialog choices](../tests/test_xy_motion_recovery_dialog.py). |
| Rack calibration | Exercise the [calibration controls](../tests/test_rack_calibration_ui_workflow.py). |
| [Start or resume eligibility](../FreeRTOS-interface/ArrayControlState.py) | Check [dispatch guards](../tests/test_controller_print_guards.py) and the [Qt controls and Resume Print confirmation](../tests/test_view_array_controls.py). A completed stock can allow another head. A completed plan blocks all printing. |
| [Print head preflight](../FreeRTOS-interface/PrintHeadPreflight.py) | Check [test_print_array_blocks_settings_mismatch_without_override](../tests/test_controller_print_guards.py) and [operator choices](application_restructuring.md#print-head-preflight) as needed. |
| [Stop After Well](../FreeRTOS-interface/ArrayStop.py) | Check [credit and Resume on the serial link](../tests/test_array_pause_dispatch.py) and [test_confirmed_soft_stop_clear_retires_only_lookahead_execution_intents](../tests/test_controller_print_guards.py) before the [composed stop workflow](application_restructuring.md#pause-and-the-next-dispense). |
| Rack and print recovery | Choose the [focused test for the interruption](#rack-and-print-recovery) before scheduling a larger workflow. |
| Operator workflow | Explore the [interactive app](simulation.md#interactive-hardware-isolated-simulator) or repeat a [Qt workflow](sil_virtual_workflow_operator_runbook.md) with the simulated machine. The [two-stock run](../tests/system/test_virtual_workflow_multi_stock_composed.py) uses the actual rack controls. |
| [Gantry recovery](../FreeRTOS-interface/recovery_dialogs.py) | Check [Clear, Home and position feedback](../tests/test_gantry_recovery_workflow.py) through Qt with the [memory-only port](application_restructuring.md#gantry-and-regulator-recovery). |
| [Regulator recovery](../FreeRTOS-interface/regulator_recovery_bar.py) | Check [operator choices, bytes and final app state](../tests/test_regulator_recovery_workflow.py). |
| Recovery replies | Use [reader tests](../tests/test_recovery_reader_boundaries.py) for additional frame variants. |
| Device behavior | Start with [firmware host tests](../firmware/AGENTS.md) or [recorded HIL evidence](../tools/qualification/hil/README.md). Use the [guarded Pi procedure](pi_development.md) for actual motion, pressure response or stack headroom. |
| Release | Reconcile the [release inventory](release_process.md#release-test-coverage) against the exact application and firmware candidate. |

For example, run all four regulator cases offline from the repository root.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @('-q', 'tests/test_regulator_recovery_workflow.py')
```

The component owner runs the same behavior checks before and after a move.
Preserve assertions when changing an import, patch target or source inventory.
Use [changed-path suggestions](sil_virtual_workflow_operator_runbook.md#find-a-focused-test)
as leads. For shared files use `--focus` with the changed behavior.
The selector reads these tables under **Choose an existing test**.
Link the application module and its direct `tests/test_*.py` file on the
same row. To point to one function, use its exact `test_...` name as the
link label. When a registered workflow moves, update its
[source areas](../tools/virtual_workflows/manifests/capability_coverage_v1.json).
Coordinate edits to shared drivers and fixtures with one owner. Share setup
once two real workflows need it. Recheck interactions when integrating.

### Rack and print recovery

Choose by operator action and what must be observed. Use `--focus disconnect`
for all four disconnect cases or `--focus "water disconnect"` for the simulator alone.
The links in the first column give the commands and expected outcomes.

| Behavior under change | Start here | What to vary |
| --- | --- | --- |
| [Rack recovery after Load (Review Rack)](application_restructuring.md#rack-recovery) | [test_no_hardware_application_roundtrip](../tests/test_rack_transfers.py) | Interrupt [pickup](../FreeRTOS-interface/rack_box.py) or supply a [saved hold](../FreeRTOS-interface/RackTransfer.py). Choose In slot or Securely held. |
| [Keep Paused → Resume Entire Array](application_restructuring.md#pause-and-the-next-dispense) | [test_water_pause_in_application](../tests/test_hil_rack_array.py) | Change the tuple of wells to pause during. |
| [Print recovery after disconnect → Resume Print](application_restructuring.md#interrupted-dispense-recovery) | [test_water_disconnect_in_application](../tests/test_hil_rack_array.py) | Change the interrupted well after prior credit. Only the simulator can confirm cancellation here. |
| [Partial dispense after disconnect](application_restructuring.md#interrupted-dispense-recovery) | [test_review_second_well_after_reconnect](../tests/test_dispense_operator_workflow.py) | Check the first outgoing dispense after [review](../FreeRTOS-interface/ExecutionRecovery.py). |
| [Conflicting dispense receipts after disconnect](application_restructuring.md#interrupted-dispense-recovery) | [test_conflicting_second_well_after_reconnect](../tests/test_dispense_operator_workflow.py) | Verify that [review](../FreeRTOS-interface/ExecutionRecovery.py) and printing stay blocked. |

For raw frames and the order of printer feedback, use the
[serial Water rehearsal](../tools/qualification/hil/rehearsals.md#four-well-rehearsal).
For physical delivery, motion or timing, use the relevant hardware procedure.
