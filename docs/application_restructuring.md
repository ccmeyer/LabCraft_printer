# Application restructuring

Separate the audit window from the experiment editor and make design sizing
testable without constructing a Qt model. Keep both changes independent of
the reliability release. The [code map](repo_map.md) describes current behavior.

## M9 assignments

Both workers start from the same reviewed M8 tip in separate
[Windows worktrees](windows_worktrees.md). Record the actual base SHA at
assignment. Each worker owns a single source file, its new module and the
listed tests. Paths below are relative to `FreeRTOS-interface/` unless
they start with `tests/`. The two changes can land in either order.
At the M8 code baseline `7904c078`, all 20 audit tests and 43 design tests
below passed on Windows. Reproduce the relevant behavior in each new
worktree. These counts describe that run, not a minimum for future changes.

### A. Audit timeline

**UI worker.** Move `AuditTimelineTableModel`, `AuditTimelineWindow` and
`AUDIT_TIMELINE_ROW_ROLE` from [View.py](../FreeRTOS-interface/View.py) into
`audit_timeline.py`. Keep the existing imports available through `View`.
Leave window creation, reuse and Ctrl+Shift+A in
`MainWindow.show_experiment_audit` and its shortcut registration. Keep
`ExperimentAuditReader`, Markdown generation and the model's append-only
note operation with their current owners.

- Run `tests/test_experiment_audit_window.py` and
  `tests/test_experiment_audit_notes.py` before and after. Keep the window
  patch at its construction site. Check export failure at the actual write.
- Drive Audit Timeline from the simulated main window. Add a note to a
  disposable experiment, refresh, and export to a temporary directory.
  Verify the note appears once, existing rows survive, cancelling or failing
  export changes no audit data, and reopening reuses the window.
- Keep the existing audit format and model API. Pass a window dependency
  explicitly if needed to avoid importing `View` from the new module.

### B. Design size and limits

**Model worker.** Extract the counting rules and validation from
[Model.py](../FreeRTOS-interface/Model.py) to a standard-library-only
`DesignSize.py`. Move `DesignSizeEstimate` and `DesignSizeLimitError` with
the rules and re-export the same types. Keep the public
`ExperimentModel.estimate_design_size` and `validate_design_size` calls.
The model still reads factor choices, legacy replicate metadata, uploaded
rows and additional conditions. Pass those values and configured limits
explicitly. Keep the distinction between zero uploaded rows and no upload.

- Run `tests/test_experiment_design_size_guard.py`,
  `tests/test_experiment_design_capacity_guard.py` and
  `tests/test_experiment_additional_conditions.py` before and after. Check
  small estimates against actual generated rows and import the extracted
  module without Qt, OpenCV or the optimizer.
- Preserve uploaded row counts, subset partition counts, zero-replicate
  limits and error details. Check 10,000 accepted and 10,001 refused with
  the existing defaults. Reject oversized work before Cartesian product
  or subset generation. Keep validation of actual rows in the enumerator.
- Leave plate capacity prompts, optimizer jobs, enumeration, persistence
  and recovery in place. A change to their behavior would need its own test.

### Integration and review

The coordinator owns the shared [workflow source map](../tools/virtual_workflows/manifests/capability_coverage_v1.json),
its selection and manifest tests, shared drivers and documentation. Workers
report any missing reusable action with the failing example. Update a path
only if that workflow exercises the changed behavior. An empty scenario
recommendation can still require direct tests.

One independent review per batch checks the diff, dependency direction,
test changes and evidence. Return a reproducible regression or an untested
consequential path to its owner. Record unrelated cleanup for later.
Each handoff includes the base and final commits, tests and outcomes,
elapsed time, changed expectations and unresolved risks. The coordinator
integrates one reviewed commit group at a time and reruns the affected
checks together. Preserve independent reverts. No release, firmware, shared
printer or live data changes belong to these assignments.

## Remaining responsibilities

M8 snapshot after the Controller extraction. Counts use source lines and
top-level Python class declarations. This is an ownership inventory of the
six large application modules. Each class appears once below. Treat sizes
as orientation, not work estimates.

| Module | Lines | Classes | Next decision |
| --- | ---: | ---: | --- |
| [View.py](../FreeRTOS-interface/View.py) | 18,890 | 38 | Move the timeline first. Keep application wiring here. |
| [Controller.py](../FreeRTOS-interface/Controller.py) | 16,222 | 5 | Extract independent rules. Keep command and state transitions together. |
| [Model.py](../FreeRTOS-interface/Model.py) | 26,815 | 31 | Separate count arithmetic first. Preserve data and execution identities. |
| [Machine_FreeRTOS.py](../FreeRTOS-interface/Machine_FreeRTOS.py) | 10,466 | 13 | Characterize transport and camera lifetimes before splitting them. |
| [CalibrationClasses/View.py](../FreeRTOS-interface/CalibrationClasses/View.py) | 18,274 | 15 | Consider result presentation after A. |
| [CalibrationClasses/Model.py](../FreeRTOS-interface/CalibrationClasses/Model.py) | 41,509 | 23 | Keep process orchestration separate from storage and analysis work. |

**Move** means existing behavior can follow its dependencies into a module.
**Inspect** means prove the named boundary first. **Keep** means changing
ownership needs a separate design decision and failure-path evidence.

### View

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Audit | `AuditTimelineTableModel`, `AuditTimelineWindow` | Move in A. |
| Window, controls and connections | `MainWindow`, `ConnectionWidget`, `MotorPositionWidget`, `SimplePositionWidget`, `CommandQueueWidget`, `KeyboardShortcutsDialog`, `ShortcutTableWidget`, `OptionsDialog`, `RefreshingComboBox`, `CustomSpinBox` | Inspect signal wiring, connection guards and shutdown. Move self-contained controls as a group when needed. |
| Configuration review | `ConfigurationHistoryWindow`, `ConfigurationChangePreviewDialog`, `ControlledCalibrationPromotionDialog`, `LocationVerificationDialog` | Inspect proposal identity, rejection and transaction boundaries. |
| Calibration and motion | `BaseCalibrationDialog`, `PlateCalibrationDialog`, `RackCalibrationDialog`, `OpticsCalibrationApproachWizardDialog`, `PressurePlotBox`, `SpeedProfilesTab`, `PreprogrammedSequencesTab` | Keep session ownership and movement interlocks. Check cancellation and camera cleanup before a split. |
| Plate and selection | `WellPlateWidget`, `WellSelectionGridWidget`, `WellSelectionDialog` | Inspect selection independently. The plate widget owns a tracked calibration write site. |
| Experiment editing and optimization | `ExperimentDesignDialog`, `ExperimentTaskListWidget`, `ExperimentImportWizard`, `AdditionalConditionsDialog`, `StockPrepDialog`, `ReactionPreviewDialog`, `EditableCopyNameDialog`, `_AsyncOptimizationUi`, `_OptimizationProgress`, `_DesignEditGuard`, `_BusyUiContext`, `_NoElideTableItemDelegate` | Keep asynchronous jobs, edit locks and save/reload together until cancellation and stale results are covered. |

### Controller

The 660 methods of `Controller` span connection and updates, balance,
pressure, homing, configuration, rack and plate calibration, printing,
capture and recovery. [ArrayControlState.py](../FreeRTOS-interface/ArrayControlState.py)
now reads plan termination and loaded-stock progress independently.
A finished stock can permit a head exchange while a finished experiment
blocks printing. The controller still owns the order of checks and dispatch.
Use [print guards](../tests/test_controller_print_guards.py) to check the
decision, [Qt controls](../tests/test_view_array_controls.py) to check what
the operator sees, and the smoke and two-stock workflows for integration.

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Application decisions | `Controller` | Inspect USB classification next with `tests/test_controller_port_classification.py`. Keep enumeration, active printer identity, permission checks, command order, pause, resume and credit ownership here. |
| Balance and capture diagnostics | `ExperimentalBalancePort`, `DropletCapturePerformanceDiagnostics` | Inspect metadata and reporting separately from live service and capture callbacks. |
| Update checks | `AppUpdateCheckWorker`, `AppRollbackCheckWorker` | Keep until launch, thread teardown, error and rollback behavior are covered together. |

### Model

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Sizing | `DesignSizeEstimate`, `DesignSizeLimitError` | Move with counting rules in B. |
| Design and planning | `ExperimentModel`, `FactorSpec`, `OptionSpec`, `AdditionalConditionSpec`, `SingleStockPlan`, `TwoStockPlan`, `_PlanResolutionScore`, `_PlanAccuracyScore`, `_StockAllocationDeadlineReached`, `_StockAllocationWorkLimitReached` | Inspect solver inputs and results separately. Keep deadlines, normalization and actual enumeration with their callers. |
| Execution | `_AuthoritativeFileIdentity`, `_AuthoritativeRuntimeProjection`, `_SameSessionRackSnapshot`, `_ActiveAuthoritativeExecutionSession`, `_AuthoritativePrintPreflight` | Keep authoritative identity, saved progress, restart and interruption reconciliation together. |
| Composition, machine and locations | `Model`, `MachineModel`, `LocationModel` | Keep signal routing and verified configuration writes intact. |
| Inventory and plate | `RackModel`, `Slot`, `PrinterHead`, `PrinterHeadManager`, `WellPlate`, `Well`, `Reagent`, `StockSolution`, `StockSolutionManager`, `ReactionCollection`, `ReactionComposition` | Inspect object identity and copy isolation before separating value objects from mutable inventory. |

### Machine and transport

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Session, commands and recovery | `Machine`, `Command`, `CommandQueue`, `_OperatorPause`, `_DispenseReview` | Keep handshake, ACK, retirement, credits, timeout and reconnect transitions together. Require stale and duplicate reply tests before splitting. |
| Receive and logs | `_SerialFrameBuffer`, `SerialReader`, `LogReader` | Inspect framing separately using split and malformed frames. Preserve reader thread lifetime, ordering, protocol and diagnostics. |
| Cameras | `DropletCamera`, `RefuelCamera`, `_DropletCaptureBackend`, `_OwnerCaptureBackendAdapter`, `StaleCaptureBackend` | Keep backend ownership, cancellation and cleanup until interrupted captures and stale callbacks are reproducible. |

### Calibration view

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Results | `CharacterizationSummaryTableModel`, `CharacterizationSummaryProxyModel`, `CharacterizationHistoryDialog` | Inspect next after A. Keep row identity and sort/filter selection. Test with `tests/test_droplet_imaging_summary_table.py` and `tests/system/test_calibration_result_set_rechecks.py`. |
| Prompts and interventions | `PrinterHeadRecoveryDialog`, `ManualRefuelCheckDialog`, `PrinterHeadCleaningDialog`, `CalibrationModePreflightDialog`, `RackCalibrationFixDialog`, `CalibrationVerdictDialog` | Inspect refusal paths and session ownership. Preserve the rack writer inventory. |
| Imaging, weighing and exports | `DropletImagingDialog`, `RefuelCameraWindow`, `NozzlePositionDatasetCaptureWindow`, `StreamCaptureMassEntryDialog`, `ExperimentalBalanceConnectionGroup`, `_CalibrationRecordExportWorker` | Keep device and worker lifetimes intact. Separate display from applying results before moving controls. |

### Calibration model

| Responsibility | Classes | Disposition |
| --- | --- | --- |
| Candidate records | `TransientCharacterizationCandidate` | Inspect freeze/thaw, identity checks and fingerprint rejection as a small follow-up. Preserve identical types for existing imports. |
| History and storage | `CalibrationManager`, `CalibrationProcessRecorder`, `RefuelDatasetCaptureStore`, `NozzlePositionChecklistStore` | Keep publication, persistence, shadow comparison and rollback with the current owners. |
| Cameras and analysis | `DropletCameraModel`, `RefuelCameraModel`, `ImageAnalysisThread` | Inspect pure image analysis on recorded inputs separately from acquisition and thread shutdown. |
| Pressure and characterization | `BaseCalibrationProcess`, `PressureCalibrationProcess`, `PressureBandCalibrationProcess`, `PressureSweepCharacterizationProcess`, `PressureTrajectoryCalibrationProcess`, `OnlineStreamCalibrationProcess`, `TrajectoryCalibrationProcess` | Keep shared cancellation, safe stop and state transitions in place. |
| Head setup and imaging workflows | `HeadPrimeCalibrationProcess`, `NozzleFocusCalibrationProcess`, `NozzlePositionCalibrationProcess`, `PreBreakupDatasetAcquisitionProcess`, `PreBreakupMorphologyCalibrationProcess`, `DropletSearchCalibrationProcess`, `DropletEmergenceCalibrationProcess`, `DropletTimecourseProcess` | Inspect one process at a time. Changes to image processing can use stored frames. Physical claims still require appropriate equipment. |
