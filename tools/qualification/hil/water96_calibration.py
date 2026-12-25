"""One measured droplet calibration at the imager in the attended Water96 app."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_saved(directory, plan_id, head_id, volume_ul, *, selected=None, require_sweep=False):
    """Reopen the application's execution files in the UI and in the independent owner."""
    from AuthoritativeExecutionLoad import inspect_authoritative_execution

    root = Path(directory)
    _require(not root.is_symlink() and all(not (root / name).is_symlink() for name in (
        "experiment_design.json", "execution_plan.json", "execution_calibrations.json",
        "execution_resume.json", "progress.json")), "Linked Water96 evidence")
    bundle = inspect_authoritative_execution(root, json.loads((root / "experiment_design.json").read_bytes()))
    plan = bundle.plan
    _require(bundle.valid and plan and plan.plan_id == plan_id and plan.state.value == "active"
             and bundle.resume and not bundle.resume.intents and not bundle.resume.reviews
             and len(plan.stocks) == 1 and plan.plate.name == "shallow-384_well_plate"
             and plan.volume_basis.final_reaction_volume_nL == 90
             and plan.volume_basis.target_printed_volume_nL == 90
             and len(plan.wells) == 96 and {w.well_id for w in plan.wells} == {
                 f"{r}{c}" for r in "ABCDEFGHIJKLMNOP" for c in range(1, 7)},
             "Invalid or changed Water96 experiment")
    stock, = plan.stocks
    record = bundle.calibrations and bundle.calibrations.records.get(stock.calibration_record_key)
    _require((stock.factor_name, stock.concentration, stock.printing_mode) == ("Water", 1, "droplet")
             and record and record.measured_volume_nL and record.factor_name == "Water" and not record.is_fill
             and record.printer_head_id == head_id == stock.printer_head_id
             and record.stock_id == stock.stock_id and record.effective_volume_nL == stock.effective_volume_nL,
             "Missing Water measurement for this head")
    if require_sweep:
        _require(record.phase == "sweep" and record.run_id and record.pressure_psi and record.pw_us
                 and bundle.resume.state == "clean" and not bundle.resume.last_dispense
                 and all(w["reagents"][stock.stock_id]["added_droplets"] == 0
                         for w in bundle.progress_wells.values()), "Expected a fresh Water96 sweep before print")
    if selected is not None:
        _require(all(getattr(record, field) == selected.get(field) for field in (
            "pw_us", "pressure_psi", "run_id", "phase", "result_id", "result_sha256")),
            "Saved calibration differs from selected sweep")
    drops = round(1 / (stock.effective_volume_nL / 90))
    _require(drops > 0 and all(len(w.dispenses) == 1 and w.dispenses[0].stock_id == stock.stock_id
                               and w.dispenses[0].target_dispenses == drops for w in plan.wells),
             "Water96 target counts differ from the applied calibration")
    _require(volume_ul == 200 and 96 * drops * stock.effective_volume_nL <= volume_ul * 1000,
             "Insufficient or changed Water96 fixture volume")
    return dict(stock_id=stock.stock_id, calibration_id=record.record_id,
                measured_nl=record.measured_volume_nL, effective_nl=stock.effective_volume_nL,
                drops_per_well=drops, plan_sha256=sha256((root / "execution_plan.json").read_bytes()).hexdigest())


def _fresh_row(dialog, before, simulated, run_id, *, frames=None):
    """Select the least whole-drop error and CV, or prove this whole sweep was invalid."""
    proxy = dialog.summary_table_proxy_model
    choices = []
    for index in range(proxy.rowCount()):
        source = proxy.mapToSource(proxy.index(index, 0))
        row = dialog.summary_table_model.raw_row_at(source.row())
        if dialog._summary_row_fingerprint(row) in before or bool(row.get("synthetic")) != simulated:
            continue
        if not simulated and (not run_id or row.get("run_id") != run_id or row.get("phase") != "sweep"):
            continue
        volume = row.get("mean_nL")
        if (row.get("valid") is not True or row.get("printing_mode") != "droplet"
                or row.get("row_state") == "in_progress" or row.get("invalid_reason")
                or not volume or not math.isfinite(volume) or volume <= 0
                or not dialog._validate_selected_characterization_candidate(row, require_idle=True).get("ok")):
            continue
        error = abs(round(90 / volume) * volume - 90)
        cv = row.get("cv_pct")
        choices.append((error, cv if cv is not None else math.inf, index, row))
    if choices:
        return min(choices)[2:]

    # The unfiltered table must explain every captured pressure exactly once.
    missing = "No fresh applicable Water96 droplet measurement"
    _require(frames and not simulated and isinstance(run_id, str) and run_id.strip(), missing)
    invalid = {}
    for row in dialog.summary_table_model.rows_snapshot():
        previous = dialog._summary_row_fingerprint(row) in before
        if previous and row.get("run_id") != run_id:
            continue  # Unrelated history visible before the sweep.
        pressure, reason = row.get("pressure_psi"), row.get("invalid_reason")
        _require(not previous and row.get("run_id") == run_id and row.get("phase") == "sweep"
                 and not row.get("synthetic") and row.get("printing_mode") == "droplet"
                 and row.get("row_state") != "in_progress" and row.get("valid") is False
                 and isinstance(reason, str) and reason.strip()
                 and type(pressure) in (int, float) and math.isfinite(pressure) and pressure > 0
                 and pressure not in invalid and (run_id, pressure) in frames, missing)
        invalid[pressure] = reason
    _require(len(invalid) == len(frames), missing)
    return dict(run_id=run_id, invalid=[dict(pressure_psi=p, invalid_reason=invalid[p]) for p in sorted(invalid)])


def _capture_sweep(manager, frames):
    """Keep one fresh droplet frame per sweep pressure until a result is selected."""
    process = manager.activeCalibration
    # Background captures emit the same signal with the previous droplet still attached.
    if (getattr(process, "phase_name", None) != "pressure_sweep_characterization"
            or not process.state_capture.active()):
        return
    frame = getattr(process, "droplet_image", None)
    if frame is not None and frame.size and manager._run_id and process.cur_pressure is not None:
        frames[manager._run_id, process.cur_pressure] = frame.copy()


def _save_image(frames, row):
    import cv2

    frame = frames.get((row["run_id"], row["pressure_psi"]))
    _require(frame is not None, "No droplet image for the selected pressure")
    ok, data = cv2.imencode(".png", frame)
    _require(ok, "Droplet image encoding failed")
    folder = Path(os.environ["LABCRAFT_DEVELOPMENT_HARDWARE_AUTHORIZATION"]).parent
    with (folder / "droplet.png").open("xb") as stream:
        stream.write(data)
    return sha256(data).hexdigest()


def _configure(session, box):
    """Set droplet mode width through the pressure control and enable regulation once."""
    model = session.model
    _require(not model.regulating_print_pressure and not model.regulating_refuel_pressure,
             "Unexpected initial pressure regulation")
    machine = session.machine
    width = session.controller.expected_calibration_print_pulse_width_us("droplet")
    controls = ((box.print_pulse_width_spinbox, width),
                (box.refuel_pulse_width_spinbox, 3000),
                (box.target_print_pressure_spinbox, 0.6),
                (box.target_refuel_pressure_spinbox, 0.3))
    for spin, value in controls:
        session.check()
        _require(spin.isVisible() and spin.isEnabled(), "Droplet settings unavailable")
        if spin.value() != value:
            spin.setValue(value)
            spin.editingFinished.emit()

    def confirmed():
        return (session.idle() and model.get_print_pulse_width() == width
                and model.get_refuel_pulse_width() == 3000
                and machine.convert_to_raw_pressure(model.get_target_print_pressure())
                == machine.convert_to_raw_pressure(0.6)
                and machine.convert_to_raw_pressure(model.get_target_refuel_pressure())
                == machine.convert_to_raw_pressure(0.3))

    yield from session.wait(confirmed, "droplet calibration settings")
    session.click(box.pressure_regulation_button, "Regulate Pressure")
    yield from session.wait(lambda: model.regulating_print_pressure and model.regulating_refuel_pressure
                            and session.idle(), "regulated print and refuel channels")


def calibrate_head(session):
    """Advance on the existing pickup timer. Hardware and SIL use the same application controls."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    session.check()
    session.inventory(True)
    assignment = session.assignment
    _require(session.calibration and assignment.volume_ul == 200 and not session.plan.stocks[0].calibration_record_key,
             "Expected an uncalibrated 200 µL Water96 fixture")
    yield from session.move_to("camera")
    box = session.view.pressure_box
    manager = session.view.model.calibration_manager
    if not session.simulation:
        session.machine.begin_pickup_calibration()
    yield from _configure(session, box)

    dialog = None
    applied = False
    starting = False
    cleanup_dialog = None
    frames = {}
    warning = None

    def observe():
        _capture_sweep(manager, frames)

    def expected(widget):
        nonlocal applied
        if widget is box._droplet_imager_dialog:
            return True
        if not dialog or not isinstance(widget, QMessageBox) or widget.parent() is not dialog:
            return False
        if (cleanup_dialog == "stop" and widget.windowTitle() == "Calibration Error"
                and widget.icon() == QMessageBox.Warning and widget.standardButtons() == QMessageBox.Ok
                and widget.text() == "Calibration interrupted by machine workflow: calibration_stop"):
            button = widget.button(QMessageBox.Ok)
        elif (cleanup_dialog == "close" and widget.windowTitle() == "Exit without applied calibration?"
              and widget.standardButtons() == (QMessageBox.Yes | QMessageBox.No)
              and widget.text() == "No calibration result has been applied to this design for the loaded "
                                   "stock/head. Exit the droplet imager anyway?"):
            button = widget.button(QMessageBox.Yes)
        elif (starting and widget.icon() == QMessageBox.Warning and widget.windowTitle() == "Start volume calibration?"
                and widget.text() == "Starting volume calibration will lock this experiment design."):
            button = next((b for b in widget.buttons() if b.text() == "Start Calibration"), None)
        elif (session.applying_calibration and widget.windowTitle() == "Applied"
              and not applied and widget.standardButtons() == QMessageBox.Ok
              and ((not warning and widget.icon() == QMessageBox.Information)
                   or (warning and widget.icon() == QMessageBox.Warning
                       and widget.text().startswith("Applied with volume warning.")))):
            print(widget.text(), flush=True)
            applied = True
            session.plan = session.experiment.get_execution_plan_snapshot()
            button = widget.button(QMessageBox.Ok)
        else:
            return False
        if not button:
            return False

        def accept():
            if not widget.isVisible():
                return
            try:
                session.check()
                _require(session.calibration_dialog is expected and session.app.activeModalWidget() is widget,
                         "Wrong calibration dialog")
                button.click()
            except Exception as exc:
                session.problem = str(exc)
                widget.reject()

        QTimer.singleShot(0, accept)
        return True

    def click_in_imager(button):
        # The lock and Apply receipts use exec(). Let the pickup timer keep
        # checking revocation and unexpected dialogs while either is open.
        finished = False

        def click():
            nonlocal finished
            if session.calibration_dialog is not expected:
                return
            try:
                session.check()
                _require(session.app.activeModalWidget() is dialog and button.isVisible()
                         and button.isEnabled(), "Calibration control unavailable")
                if cleanup_dialog == "stop":
                    _require(manager.has_open_droplet_calibration_sequence() and button.text() == "Stop Calibration",
                             "No active calibration to stop")
                if session.printing and not session.simulation and button is dialog.bridge_apply_btn:
                    session.machine.pickup_click("apply", button.click)
                else:
                    button.click()
            except Exception as exc:
                session.problem = str(exc)
            finally:
                finished = True

        QTimer.singleShot(0, click)
        yield from session.wait(lambda: finished, button.text())

    session.calibration_dialog = expected
    if not session.simulation:
        manager.captureCompleted.connect(observe)
    try:
        # Hardware opens the imager with exec(). Keep the owner's deadline and
        # fault checks running in that event loop, including during calibration.
        def launch():
            if session.calibration_dialog is not expected:
                return
            try:
                session.click(box.calibrate_pressure_button, "Calibrate Printer head")
            except Exception as exc:
                session.problem = str(exc)

        QTimer.singleShot(0, launch)
        yield from session.wait(lambda: box._droplet_imager_dialog is not None
                                and box._droplet_imager_dialog.isVisible(), "calibration dialog")
        dialog = box._droplet_imager_dialog
        _require(dialog.simulation_workflow_mode == session.simulation and not dialog.capturing,
                 "Unexpected imager mode")
        dialog.calibration_tabs.setCurrentWidget(dialog.droplet_tab)
        yield from session.wait(lambda: session.idle() and dialog.calibrate_all_button.isEnabled(),
                                "droplet calibration readiness")
        _require(manager.activeCalibration is None and not manager.has_open_droplet_calibration_sequence(),
                 "Unexpected calibration activity")
        if not session.simulation:
            # The imager defaults to the instantaneous reading at construction.
            dialog.start_pressure_spin.setValue(0.6)
            _require(manager.start_pressure == 0.6 and dialog._get_calibrate_all_pressure_scan_mode() == "band",
                     "Unexpected droplet scan settings")
        before = {dialog._summary_row_fingerprint(dialog.summary_table_model.raw_row_at(i))
                  for i in range(dialog.summary_table_model.rowCount())}
        starting = True
        session.awaiting_calibration_lock = not session.simulation
        yield from click_in_imager(dialog.calibrate_all_button)
        starting = False
        run_id = None
        if session.simulation:
            yield from session.wait(lambda: bool(manager._transient_characterization_candidate),
                                    "simulation measurement")
        else:
            _require(manager.has_open_droplet_calibration_sequence(), "Droplet sequence not started")
            while manager.has_open_droplet_calibration_sequence():
                _require(dialog.isVisible() and not dialog.capturing, "Imager interrupted")
                session.imaging = True
                yield
                session.imaging = False
                if session.recovery:
                    break
            if not session.recovery:
                state = manager.get_droplet_calibration_sequence_state()
                # The gripper preamble precedes the run. Bind selection to the captured sweep.
                runs = {run for run, pressure in frames}
                _require(not session.awaiting_calibration_lock
                         and state.get("status_message") == "Droplet calibration sequence completed."
                         and len(runs) == 1, "Droplet characterization incomplete")
                run_id, = runs
        cancel = bool(session.recovery)
        if not cancel:
            yield from session.wait(session.idle, "imaging completion")
            selection = _fresh_row(dialog, before, session.simulation, run_id,
                                   frames=frames if session.printing else None)
            if isinstance(selection, dict):
                _require(manager.is_idle() and not dialog._capture_pending_for_close()
                         and dialog.isVisible() and not dialog.capturing, "Unsettled droplet sweep")
                session.fail_before_print("invalid_measurement", sweep_rejection=selection)
        if session.recovery:
            _require(not session.awaiting_calibration_lock and not session.plan.stocks[0].calibration_record_key,
                     "Expected the unapplied calibration lock")
            yield from session.begin_cleanup()
            # Stop toggles back to Calibrate All after a normal end. Only the
            # trigger timeout leaves an active sequence to cancel.
            if cancel:
                cleanup_dialog = "stop"
                yield from click_in_imager(dialog.calibrate_all_button)
                cleanup_dialog = None
                yield from session.wait(lambda: manager.is_idle() and not dialog._capture_pending_for_close(),
                                        "calibration cancellation")
            _require(manager.is_idle() and not manager.has_open_droplet_calibration_sequence()
                     and not dialog._capture_pending_for_close(), "Unsettled imager cleanup")
            cleanup_dialog = "close"
            _require(dialog.close(), "Imager cleanup refused")
            cleanup_dialog = None
            yield from session.wait(lambda: box.calibration_session_is_idle() and session.withdrawn(True),
                                    "camera and profile shutdown")
            _require(not dialog._imager_dirty_shutdown_active(), "Unverified camera shutdown")
            return
        index, row = selection
        dialog.summary_table.selectRow(index)
        yield from session.wait(lambda: dialog.bridge_apply_btn.isEnabled(), "Apply calibration")
        preview = dialog._bridge_preview_payload
        _require(preview and preview["source_row_fingerprint"] == dialog._summary_row_fingerprint(row)
                 and preview["factor_name"] == "Water" and preview["stock_id"] == assignment.stock_id
                 and preview["applied_printing_mode"] == "droplet" and preview["n_stocks"] == 1
                 and preview["new_droplet_nL"] == row["mean_nL"],
                 "Water96 calibration preview changed or needs review")
        warning = preview.get("volume_warning")
        _require(not warning or warning["code"] == "calibration_volume_tolerance_exceeded",
                 "Unexpected Water96 calibration warning")
        image_digest = None if session.simulation else _save_image(frames, row)
        frames.clear()
        session.check()
        session.applying_calibration = True
        yield from click_in_imager(dialog.bridge_apply_btn)
        _require(applied, "Water96 calibration not applied")
        session.applying_calibration = False
        yield from session.wait(lambda: session.idle()
                                and session.model.get_print_pulse_width() == row["pw_us"]
                                and session.machine.convert_to_raw_pressure(session.model.get_target_print_pressure())
                                == session.machine.convert_to_raw_pressure(row["pressure_psi"]), "applied settings")
        result = verify_saved(session.experiment.experiment_dir_path, assignment.plan_id,
                              assignment.head_id, assignment.volume_ul, selected=row)
        _require(result["measured_nl"] == row["mean_nL"]
                 and result["effective_nl"] == session.plan.stocks[0].effective_volume_nL,
                 "Applied measurement differs from selection")
        dialog.close()
        yield from session.wait(lambda: box.calibration_session_is_idle() and session.idle(), "imager shutdown")
        session.click(box.pressure_regulation_button, "Deregulate Pressure")
        yield from session.wait(lambda: session.idle() and not session.model.regulating_print_pressure
                                and not session.model.regulating_refuel_pressure, "pressure shutdown")
        if not session.simulation:
            session.machine.end_pickup_calibration()
        return dict(result, image_sha256=image_digest, simulated=session.simulation)
    finally:
        session.imaging = False
        session.calibration_dialog = None
        session.applying_calibration = False
        if not session.simulation:
            manager.captureCompleted.disconnect(observe)
            if manager.has_open_droplet_calibration_sequence():
                session.controller.stop_calibration()
