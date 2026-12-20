"""Review an already-started stock. No hardware commands are issued here."""
import math

from PySide6 import QtCore, QtWidgets

from ExecutionPlan import canonical_sha256
from ExecutionRecalibration import RecalibrationApproval, measurement_signature


def _live_setup(dialog, experiment, head, measurement):
    controller = dialog.controller
    machine = dialog.model.machine_model
    if (dialog.model.experiment_model is not experiment
            or dialog._get_loaded_printer_head() is not head
            or controller.get_array_run_state() not in {"idle", "resume_ready"}
            or getattr(controller, "_array_context", None) is not None
            or controller.get_queue_clear_state()["state"] != "idle"
            or not controller.check_if_all_completed()
            or not machine.is_connected() or machine.is_busy()
            or getattr(machine, "transport_paused", False)):
        raise RuntimeError("Stop printing and reconcile the connected printer's queue before recalibrating.")
    _, selected = dialog._selected_summary_row()
    valid = dialog._validate_selected_characterization_candidate(selected, require_idle=True)
    row = valid.get("row") or selected
    if (not valid.get("ok") or not row
            or dialog._summary_row_fingerprint(row) != measurement["source_row_fingerprint"]
            or row.get("stock_id") not in (None, "", head.get_stock_id())
            or row.get("printer_head_id") not in (None, "", head.printer_head_id)
            or dialog._bridge_result_mode_pair(row) != (
                measurement["original_printing_mode"], measurement["applied_printing_mode"])
            or any(row.get(key) != measurement.get(key)
                   for key in ("result_id", "result_sha256", "pw_us", "pressure_psi"))
            or row.get("mean_nL") != measurement["measured_volume_nL"]):
        raise RuntimeError("The selected measurement changed. Refresh the preview.")
    width, pressure = machine.get_print_pulse_width(), machine.get_target_print_pressure()
    if not all(isinstance(n, (float, int)) and not isinstance(n, bool) and math.isfinite(n)
               for n in (width, pressure)):
        raise RuntimeError("Wait for valid print settings before recalibrating.")
    return (head.printer_head_id, head.get_stock_id(), head.get_printing_mode(), width, pressure,
            row.get("result_id"), row.get("result_sha256"), row.get("pw_us"), row.get("pressure_psi"))


class RecalibrationDialog(QtWidgets.QDialog):
    def __init__(self, parent, stock, head_id, measurement, completed, rows, budget, partial=()):
        super().__init__(parent)
        self.setWindowTitle("Review remaining wells")
        self.resize(860, 580)
        layout = QtWidgets.QVBoxLayout(self)
        self.completed = completed
        self.printed = (*completed, *partial)
        self.replacement = head_id != stock.printer_head_id
        summary = QtWidgets.QLabel(
            f"{stock.stock_id}   •   {stock.effective_volume_nL:g} → {measurement['measured_volume_nL']:g} nL "
            f"per ejection   •   {measurement['applied_printing_mode']}   •   "
            f"{measurement['pw_us']} µs at {measurement['pressure_psi']} psi\n"
            f"Head {stock.printer_head_id} → {head_id}   •   {len(completed)} completed wells kept\n"
            f"Printed volume budget {budget:g} nL. Rounding can change concentrations across the plate. "
            "Review the projected totals and changes below. Counts do not prove liquid delivery.")
        summary.setTextFormat(QtCore.Qt.PlainText)
        summary.setWordWrap(True)
        layout.addWidget(summary)
        table = QtWidgets.QTableWidget(len(rows), 5)
        table.setHorizontalHeaderLabels(["Well", "Selected stock", "Counts before → after",
                                         "Total nL / budget", "Concentration changes"])
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.verticalHeader().hide()
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                table.setItem(i, j, QtWidgets.QTableWidgetItem(text))
        table.resizeColumnsToContents()
        table.resizeRowsToContents()
        layout.addWidget(table)
        self.reason = QtWidgets.QLineEdit()
        self.reason.setPlaceholderText("Reason for recalibration (required)")
        self.reason.setMaxLength(500)
        layout.addWidget(self.reason)
        self.dry = QtWidgets.QCheckBox("Delivery may be incomplete, for example because the head ran dry")
        self.suspect = QtWidgets.QLineEdit()
        self.suspect.setPlaceholderText("Suspect printed well IDs, comma separated. Leave blank to flag all printed wells.")
        self.suspect.setEnabled(False)
        self.dry.toggled.connect(self.suspect.setEnabled)
        layout.addWidget(self.dry)
        layout.addWidget(self.suspect)
        self.ack = QtWidgets.QCheckBox("I confirm the replacement head and measurement" if self.replacement
                                      else "I confirm this measurement for the remaining wells")
        layout.addWidget(self.ack)
        self.error = QtWidgets.QLabel()
        layout.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        apply = buttons.addButton("Apply to remaining wells", QtWidgets.QDialogButtonBox.AcceptRole)
        apply.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        if not self.reason.text().strip() or not self.ack.isChecked():
            self.error.setText("Enter a reason and check the confirmation box.")
            return
        self.flagged = ()
        if self.dry.isChecked():
            requested = {v.strip().upper() for v in self.suspect.text().split(",") if v.strip()}
            if requested - set(self.printed):
                self.error.setText("Only completed wells or reviewed partial wells for this stock may be flagged.")
                return
            self.flagged = tuple(sorted(requested or self.printed))
        super().accept()


def review_recalibration(dialog, experiment, preview, measurement, stock_id):
    context = preview.get("execution_context")
    if not context:
        raise RuntimeError("Refresh the preview for the active execution.")
    experiment.validate_calibration_execution_context(context)
    plan = experiment.get_execution_plan_snapshot()
    stock = next(s for s in plan.stocks if s.stock_id == stock_id)
    completed = experiment._completed_calibration_wells(plan, stock_id, context)
    partial = experiment._reviewed_partial_counts(stock_id, context)
    head = measurement["printer_head"]
    live = _live_setup(dialog, experiment, head, measurement)
    head_id = live[0]
    if (not head_id or live[1] != stock_id or measurement.get("stock_id", stock_id) != stock_id
            or preview.get("stock_id", stock_id) != stock_id):
        raise RuntimeError("The loaded head does not match this stock.")
    measurement["stock_id"] = stock_id
    signature = measurement_signature(measurement)
    counts = preview["target_counts_by_well"]
    digest = canonical_sha256(counts)
    old = experiment._execution_concentration_details(plan)
    new = experiment._execution_concentration_details(
        plan, counts, {stock_id: measurement["measured_volume_nL"]})
    budget = plan.volume_basis.target_printed_volume_nL + plan.volume_basis.design_optimization_tolerance_nL
    suspect = {wid for event in plan.calibration_boundaries if event.stock_id == stock_id
               for wid in event.suspect_wells}
    rows = []
    for well in plan.wells:
        wid = well.well_id
        prior = {d.stock_id: d.target_dispenses for d in well.dispenses}
        after = counts[wid]
        changes = [f"{sid}  {prior.get(sid, 0)} → {after.get(sid, 0)}"
                   for sid in sorted(set(prior) | set(after))
                   if sid == stock_id or prior.get(sid, 0) != after.get(sid, 0)]
        before, now = old[wid]["concentrations"], new[wid]["concentrations"]
        concentrations = [f"{key}  {before.get(key, 0):.6g} → {now.get(key, 0):.6g}"
                          for key in sorted(set(before) | set(now))
                          if abs(before.get(key, 0) - now.get(key, 0)) > 1e-10]
        total = new[wid]["total_volume_nL"]
        status = "Kept" if wid in completed else "Remaining" if prior.get(stock_id) or after.get(stock_id) else "—"
        if wid in partial:
            fixed = experiment._partial_volume(plan, wid, stock, partial[wid])
            status = f"Keep {partial[wid]} ({fixed:g} nL), add {after[stock_id] - partial[wid]}"
        if wid in suspect:
            status += " • delivery uncertain"
        rows.append((wid, status, "\n".join(changes),
                     f"{old[wid]['total_volume_nL']:.4g} → {total:.4g}" + (" OVER" if total > budget + 1e-9 else ""),
                     "\n".join(concentrations) or "Unchanged"))
    review = RecalibrationDialog(dialog, stock, head_id, measurement, completed, rows, budget, partial)
    try:
        if review.exec() != QtWidgets.QDialog.Accepted:
            return False
        reviewed = dict(measurement)
        measurement["midrun_approval"] = RecalibrationApproval(
            stock_id, head_id, signature, digest, review.reason.text().strip(),
            review.flagged, review.replacement and review.ack.isChecked(),
            lambda: _live_setup(dialog, experiment, head, reviewed) == live,
        )
        return True
    finally:
        review.deleteLater()
