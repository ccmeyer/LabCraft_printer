"""Shared Qt controls and guarded publication for optimization jobs."""

from __future__ import annotations

import copy
import time

from PySide6 import QtWidgets
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QTableWidget, QWidget,
)
from shiboken6 import isValid

from OptimizationJobs import (
    OptimizationOutcome, OptimizationRequest, input_fingerprint, optimization_job_manager,
)


class _OptimizationProgress(QWidget):
    """Inline job feedback; never creates or activates a separate window."""

    def __init__(self, owner):
        super().__init__(owner)
        self.setObjectName("optimization_progress")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        self.label = QLabel("Ready.", self)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(False)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.label, 1)
        self.bar = QtWidgets.QProgressBar(self)
        self.bar.setRange(0, 1)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(180)
        self.bar.setFixedHeight(self.label.fontMetrics().lineSpacing())
        layout.addWidget(self.bar)
        self.cancel_button = QPushButton("Cancel calculation", self)
        self.cancel_button.setAutoDefault(False)
        layout.addWidget(self.cancel_button)
        owner._optimization_progress_layout.addWidget(self)
        self.setFixedHeight(self.sizeHint().height())
        self.reset()

    def set_status(self, text):
        self.label.setText(text.replace("\n", " · "))
        self.label.setToolTip(text)

    def reset(self):
        self.set_status("Changes pending." if getattr(self.parent(), "_design_optimization_dirty", False)
                        else "Ready.")
        self.stop_activity()
        self.cancel_button.setEnabled(False)

    def start(self):
        self.stop_activity()
        self.set_status("Updating…")
        self.cancel_button.setEnabled(True)

    def show_activity(self):
        if self.bar.maximum() != 0:
            self.bar.setRange(0, 0)
            self.label.setStyleSheet("color:#1e64b4;")

    def stop_activity(self):
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.label.setStyleSheet("")


class _AsyncOptimizationUi:
    """Nonblocking busy state shared by the editor and import wizard."""
    def __init__(self, owner, widgets, status, restore, completed, *, editable=False):
        self.owner = owner
        self.status = status
        self.restore = restore
        self.completed = completed
        self.close_after = None
        self.canceling = False
        self.finished = False
        self.editable = editable
        self.superseded = False
        self.started = time.monotonic()
        self.phase_text = "Updating…"
        inputs = owner.findChildren(QtWidgets.QWidget)
        editable_types = (QtWidgets.QAbstractButton, QtWidgets.QAbstractSpinBox,
                          QLineEdit, QComboBox, QTableWidget)
        if editable:
            # Keep text, numeric and selection inputs usable during automatic
            # work. Lifecycle/structural actions still wait for the worker.
            keep_enabled = [getattr(owner, name, None) for name in (
                "randomization_options_row", "subset_design_options_row", "auto_update_chk",
            )]
            controls = [w for w in widgets if w not in keep_enabled]
        else:
            controls = list(widgets) + [w for w in inputs if isinstance(w, editable_types)]
        progress = owner._optimization_progress
        controls = [w for w in controls if w is not None and w is not progress
                    and not progress.isAncestorOf(w)]
        close_button = getattr(owner, "cancel_btn", None)
        controls = list(dict.fromkeys(w for w in controls if w is not None and w is not close_button))
        control_set = set(controls)
        def covered_by_parent(widget):
            parent = widget.parentWidget()
            while parent is not None:
                if parent in control_set:
                    return True
                parent = parent.parentWidget()
            return False
        # Disabling a table already disables its cell editors. Changing every
        # child separately triggers redundant style/layout work on the Pi.
        self.states = [(w, w.isEnabled()) for w in controls if not covered_by_parent(w)]
        self.previous_suspend = getattr(owner, "_auto_update_suspended", False)
        owner._auto_update_suspended = self.previous_suspend or not editable
        owner._optimization_ui = self
        timer = getattr(owner, "_auto_timer", None)
        if timer is not None:
            timer.stop()
        for widget, _ in self.states:
            widget.setEnabled(False)
        self.progress = progress
        self.progress.cancel_button.clicked.connect(self.cancel)
        self.progress.start()
        self.timer = QTimer(owner)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def phase(self, text):
        if not self.canceling and not self.finished:
            self.phase_text = text

    def refresh(self):
        if self.finished or not isValid(self.progress):
            return
        if self.canceling:
            self.progress.stop_activity()
            self.progress.set_status("Canceling…")
            return
        text = self.phase_text
        elapsed = time.monotonic() - self.started
        # Fast updates remain quiet. This gates presentation only; the worker,
        # Cancel and action interlocks have all been active since submission.
        if elapsed < 0.5:
            return
        self.progress.show_activity()
        if elapsed >= 1.0:
            seconds = int(elapsed)
            detail = f"{seconds:,} {'second' if seconds == 1 else 'seconds'} elapsed"
            activity = optimization_job_manager().activity_snapshot(self.owner)
            if activity and activity[0] == self.phase_text:
                _, label, count, total = activity
                counts = f"{count:,}" if total is None else f"{count:,} of {total:,}"
                detail = f"{counts} {label} · {detail}"
            text += "\n" + detail
        self.progress.set_status(text)

    def cancel(self):
        self.superseded = False
        self.progress.cancel_button.setEnabled(False)
        edit_guard = getattr(self.owner, "_auto_edit_guard", None)
        if edit_guard is not None:
            edit_guard.consume()
        self._cancel()

    def supersede(self):
        if self.editable and not self.finished:
            self.superseded = True
            self._cancel()

    def _cancel(self):
        if self.finished or self.canceling:
            return
        self.canceling = True
        optimization_job_manager().cancel(self.owner)
        self.status("Canceling optimization…")
        self.progress.cancel_button.setEnabled(self.superseded)
        self.refresh()

    def close_when_finished(self, callback):
        self.close_after = callback
        self.cancel()

    def finish(self, outcome):
        self.finished = True
        self.timer.stop()
        self.timer.deleteLater()
        self.progress.stop_activity()
        self.progress.cancel_button.setEnabled(False)
        self.progress.set_status("Finishing display update…")
        manager = optimization_job_manager()
        manager.begin_publication()
        try:
            result = self.completed(outcome)
        except Exception as exc:
            result = (False, {"reason": str(exc), "status": "failed"})
            error_status = getattr(self.owner, "_set_status", None)
            if error_status is not None:
                error_status(str(exc), severity="error")
            else:
                self.status(str(exc))
        # Let Qt paint the completed table before enabling its child controls.
        # Combining both style/layout passes can exceed one UI frame on the Pi.
        QTimer.singleShot(1, lambda: self._restore_after_publication(result, manager))

    def _restore_after_publication(self, result, manager):
        try:
            if not isValid(self.owner):
                return
            self.progress.cancel_button.clicked.disconnect(self.cancel)
            self.progress.reset()
            for widget, enabled in self.states:
                if isValid(widget):
                    widget.setEnabled(enabled)
            self.owner._optimization_ui = None
            self.owner._auto_update_suspended = self.previous_suspend
            self.restore()
            if result is not None:
                self.owner.optimization_finished.emit(*result)
            if self.close_after:
                QTimer.singleShot(0, self.close_after)
        finally:
            manager.finish_publication()


def _submit_optimization_ui_job(owner, kind, options, widgets, status, restore, completed, guard):
    """The testable boundary between UI preparation and isolated computation."""
    manager = optimization_job_manager()
    if manager.busy:
        return False, {"pending": True}
    source_model = owner.model
    def session_identity():
        return (
            getattr(source_model, "experiment_file_path", None),
            getattr(source_model, "experiment_dir_path", None),
            id(getattr(source_model, "_execution_plan_snapshot", None)),
        )
    source_session = session_identity()
    if kind == "duplicate":
        # A copy computes from its serialized source, not the current editor.
        snapshot = {"legacy_mode": source_model.legacy_mode}
        fingerprint = source_model.optimization_inputs_fingerprint()
    else:
        snapshot = source_model.capture_optimization_inputs()
        fingerprint = input_fingerprint(snapshot)
    editor_revision = getattr(owner, "_editor_input_revision", 0)
    raw_signature = owner._optimization_input_signature() if kind == "design" else None
    request = OptimizationRequest(snapshot, kind=kind, options=copy.deepcopy(options))

    def publish(outcome):
        if ui.canceling:
            outcome = OptimizationOutcome(request.job_id, "superseded" if ui.superseded else "cancelled")
        if outcome.status == "succeeded":
            try:
                if owner.model is not source_model or session_identity() != source_session or not guard():
                    raise ValueError("The experiment is no longer available for this update.")
                current_fingerprint = (source_model.optimization_inputs_fingerprint() if kind == "duplicate"
                                       else input_fingerprint(source_model.capture_optimization_inputs()))
                if current_fingerprint != fingerprint:
                    raise ValueError("The experiment changed during optimization.")
                if kind == "design" and (
                    getattr(owner, "_editor_input_revision", 0) != editor_revision
                    or owner._optimization_input_signature() != raw_signature
                ):
                    raise ValueError("The editor inputs changed during optimization.")
                owner._installing_job_result = True
                if outcome.result.get("best"):
                    if kind in {"design", "load"}:
                        source_model.install_optimization_outputs(outcome.computed, fingerprint)
                    elif kind == "import_apply":
                        available, _ = owner._available_wells_for_selected_plate(
                            imported_well_ids=outcome.computed["_uploaded_well_ids"] or [],
                        )
                        if available is not None and len(outcome.computed["_reactions_df"]) > available:
                            raise ValueError("The imported design exceeds the available wells.")
                        source_model.install_import_application(outcome.computed, fingerprint)
            except Exception as exc:
                outcome = OptimizationOutcome(request.job_id, "failed", error=str(exc))
            finally:
                owner._installing_job_result = False
        return completed(outcome)

    ui = _AsyncOptimizationUi(owner, widgets, status, restore, publish,
                              editable=bool(kind == "design" and options.get("editable")))
    def slow_optimizer():
        if (kind == "design" and options.get("automatic")
                and owner.model is source_model and session_identity() == source_session
                and guard()
                and getattr(owner, "_editor_input_revision", 0) == editor_revision
                and owner._optimization_input_signature() == raw_signature
                and input_fingerprint(source_model.capture_optimization_inputs()) == fingerprint):
            owner._pause_slow_auto_update()
    try:
        accepted = manager.submit(owner, request, ui.finish, ui.phase, slow_optimizer)
    except Exception as exc:
        ui.finish(OptimizationOutcome(request.job_id, "failed", error=str(exc)))
        return False, {"reason": str(exc)}
    if not accepted:
        message = "Optimization is unavailable while another job or shutdown is active."
        ui.finish(OptimizationOutcome(request.job_id, "failed", error=message))
        return False, {"reason": message}
    return False, {"pending": True, "job_id": request.job_id}
