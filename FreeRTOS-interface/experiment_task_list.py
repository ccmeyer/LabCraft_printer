"""Read-only experiment readiness and per-head progress in the main window."""

from __future__ import annotations

from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame, QGroupBox, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)


class ExperimentTaskListWidget(QGroupBox):
    """Read-only experiment workflow guide for global readiness and per-head tasks."""

    REFRESH_DEBOUNCE_MS = 500
    STATE_LABELS = {
        "done": "Done",
        "current": "Current",
        "waiting": "Waiting",
        "blocked": "Blocked",
        "optional": "Optional",
        "in_progress": "In progress",
        "stopping": "Stopping",
    }
    STATE_COLORS = {
        "done": "#2f855a",
        "current": "#2b6cb0",
        "waiting": "#666666",
        "blocked": "#9b2c2c",
        "optional": "#805ad5",
        "in_progress": "#2b6cb0",
        "stopping": "#996515",
    }
    MANUAL_REFUEL_CHECK_STATUS_LABELS = {
        "passed_refuel_check": "Passed",
        "not_required": "Not required",
        "missing_refuel_check": "Required",
        "required_refuel_check": "Required",
        "deferred_refuel_check": "Deferred",
        "failed_refuel_check": "Failed",
        "unclear_refuel_check": "Unclear",
        "bypassed_refuel_check": "Bypassed",
        "stale_refuel_check": "Stale",
        "settings_unavailable": "Settings changed",
        "print_pulse_width_mismatch": "Settings changed",
        "refuel_pulse_width_mismatch": "Settings changed",
        "print_pressure_mismatch": "Settings changed",
        "refuel_pressure_mismatch": "Settings changed",
        "context_unavailable": "Status unavailable",
        "validation_unavailable": "Status unavailable",
    }

    def __init__(self, main_window, model, controller):
        super().__init__("EXPERIMENT GUIDE")
        self.main_window = main_window
        self.model = model
        self.controller = controller
        self.color_dict = getattr(main_window, "color_dict", {}) or {}
        self._sections = {}
        self._manual_section_states = {}
        self._connected_signals = []
        self._last_experiment_identity = None
        self._last_render_signature = None
        self._last_guide_snapshot_signatures = None
        self._last_calibration_summary_signature = None
        self._empty_label = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(self.REFRESH_DEBOUNCE_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        self._init_ui()
        self._connect_refresh_signals()
        self.refresh()
        self._last_calibration_summary_signature = self._calibration_summary_signature()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.next_label = QLabel("Next: Load or create an experiment")
        self.next_label.setWordWrap(True)
        self.next_label.setStyleSheet("color: white; font-weight: bold;")
        layout.addWidget(self.next_label)

        self.blocking_label = QLabel("")
        self.blocking_label.setWordWrap(True)
        self.blocking_label.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')};")
        layout.addWidget(self.blocking_label)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setFocusPolicy(Qt.NoFocus)
        self.scroll_widget = QWidget()
        self.sections_layout = QVBoxLayout(self.scroll_widget)
        self.sections_layout.setContentsMargins(0, 0, 0, 0)
        self.sections_layout.setSpacing(6)
        self.sections_layout.addStretch(1)
        self.scroll_area.setWidget(self.scroll_widget)
        layout.addWidget(self.scroll_area, stretch=1)

    def _safe_connect(self, signal, callback):
        connector = getattr(signal, "connect", None)
        if not callable(connector):
            return
        try:
            connector(callback)
            self._connected_signals.append(signal)
        except Exception:
            pass

    def _connect_refresh_signals(self):
        self._safe_connect(getattr(self.model, "experiment_loaded", None), self._on_experiment_loaded)
        rack = getattr(self.model, "rack_model", None)
        well_plate = getattr(self.model, "well_plate", None)
        machine_model = getattr(self.model, "machine_model", None)
        calibration_manager = getattr(self.model, "calibration_manager", None)
        experiment_model = getattr(self.model, "experiment_model", None)

        self._safe_connect(getattr(rack, "gripper_updated", None), self.request_refresh)
        self._safe_connect(getattr(rack, "slot_updated", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "well_state_changed_signal", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "clear_all_wells_signal", None), self.request_refresh)
        self._safe_connect(getattr(well_plate, "plate_format_changed_signal", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "machine_state_updated", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "motor_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "home_status_signal", None), self.request_refresh)
        self._safe_connect(getattr(machine_model, "regulation_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(self.controller, "array_state_changed", None), self.request_refresh)
        self._safe_connect(getattr(self.controller, "array_complete", None), self.request_refresh)
        self._safe_connect(
            getattr(calibration_manager, "characterizationSummaryUpdated", None),
            self._on_calibration_summary_updated,
        )
        self._safe_connect(getattr(experiment_model, "applied_imaging_calibration_changed", None), self.request_refresh)
        self._safe_connect(getattr(experiment_model, "manual_refuel_check_changed", None), self.request_refresh)

    def _on_experiment_loaded(self, *_args):
        self._manual_section_states.clear()
        self._last_render_signature = None
        self._last_guide_snapshot_signatures = None
        self._last_calibration_summary_signature = None
        self.refresh()
        self._last_calibration_summary_signature = self._calibration_summary_signature()

    def request_refresh(self, *_args):
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _on_calibration_summary_updated(self, *_args):
        signature = self._calibration_summary_signature()
        if signature == self._last_calibration_summary_signature:
            return
        self._last_calibration_summary_signature = signature
        self.request_refresh()

    @staticmethod
    def _call_bool(obj, name, default=False):
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return bool(default)
        return bool(getattr(obj, name, default))

    @staticmethod
    def _call_value(obj, name, default=None, *args, **kwargs):
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return fn(*args, **kwargs)
            except Exception:
                return default
        return getattr(obj, name, default)

    def _experiment_identity(self):
        em = getattr(self.model, "experiment_model", None)
        for attr in ("experiment_file_path", "experiment_dir_path"):
            value = getattr(em, attr, None)
            if value:
                return str(value)
        return id(em)

    def _all_wells(self):
        well_plate = getattr(self.model, "well_plate", None)
        getter = getattr(well_plate, "get_all_wells", None)
        if callable(getter):
            try:
                return list(getter() or [])
            except Exception:
                return []
        return list(getattr(well_plate, "wells", []) or [])

    def _well_assigned_reaction(self, well):
        return getattr(well, "assigned_reaction", getattr(well, "assigned_reaction", None))

    def _experiment_ready(self):
        reaction_collection = getattr(self.model, "reaction_collection", None)
        is_empty = getattr(reaction_collection, "is_empty", None)
        if callable(is_empty):
            try:
                if bool(is_empty()):
                    return False
            except Exception:
                pass

        return any(self._well_assigned_reaction(well) is not None for well in self._all_wells())

    def _read_only_experiment_view_active(self):
        getter = getattr(self.model, "is_read_only_experiment_view_active", None)
        if not callable(getter):
            getter = getattr(self.model, "is_completed_execution_view_active", None)
        return bool(callable(getter) and getter())

    def _completed_execution_view_active(self):
        getter = getattr(self.model, "is_completed_execution_view_active", None)
        return bool(callable(getter) and getter())

    def _queue_idle(self):
        checker = getattr(self.controller, "check_if_all_completed", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        return True

    def _global_tasks(self):
        if self._read_only_experiment_view_active():
            completed = self._completed_execution_view_active()
            return [
                {
                    "key": "experiment",
                    "label": (
                        "Completed experiment loaded read-only"
                        if completed
                        else "Older experiment loaded read-only"
                    ),
                    "done": self._experiment_ready(),
                    "next": (
                        "Load the completed experiment"
                        if completed
                        else "Load the older experiment"
                    ),
                    "blocking": "The saved experiment could not be displayed.",
                }
            ]
        machine_model = getattr(self.model, "machine_model", None)
        well_plate = getattr(self.model, "well_plate", None)
        return [
            {
                "key": "experiment",
                "label": "Experiment loaded",
                "done": self._experiment_ready(),
                "next": "Load or create an experiment",
                "blocking": "Open Experiment Editor and generate a print array.",
            },
            {
                "key": "connected",
                "label": "Machine connected",
                "done": self._call_bool(machine_model, "is_connected", False),
                "next": "Connect to the machine",
                "blocking": "Use the connection controls before preparing the run.",
            },
            {
                "key": "motors_enabled",
                "label": "Motors enabled",
                "done": self._call_bool(machine_model, "motors_are_enabled", False),
                "next": "Enable motors",
                "blocking": "Motors must be enabled before head handling or printing.",
            },
            {
                "key": "motors_homed",
                "label": "Motors homed",
                "done": self._call_bool(machine_model, "motors_are_homed", False),
                "next": "Home motors",
                "blocking": "Home the motors before moving to rack, camera, or plate positions.",
            },
            {
                "key": "pressure",
                "label": "Pressure regulation running",
                "done": bool(getattr(machine_model, "regulating_print_pressure", False)),
                "next": "Start pressure regulation",
                "blocking": "Pressure regulation is required before calibration or array printing.",
            },
            {
                "key": "plate_calibration",
                "label": "Plate calibration applied",
                "done": self._call_bool(well_plate, "check_calibration_applied", False),
                "next": "Apply plate calibration",
                "blocking": "Calibrate the plate before starting a print array.",
            },
        ]

    def _first_incomplete_global_task(self):
        for task in self._global_tasks():
            if not task["done"]:
                return task
        return None

    def _active_head(self):
        if self._read_only_experiment_view_active():
            return None
        rack = getattr(self.model, "rack_model", None)
        getter = getattr(rack, "get_gripper_printer_head", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                return None
        return getattr(rack, "gripper_printer_head", None)

    def _head_stock_id(self, head):
        value = self._call_value(head, "get_stock_id", None)
        if value is not None:
            return str(value)
        stock = getattr(head, "stock_solution", None)
        value = self._call_value(stock, "get_stock_id", None)
        return None if value is None else str(value)

    def _head_key(self, head):
        stock_id = self._head_stock_id(head)
        if stock_id:
            return stock_id
        return str(id(head))

    def _is_calibration_chip(self, head):
        return self._call_bool(head, "is_calibration_chip", False)

    def _discover_heads(self):
        if self._read_only_experiment_view_active():
            getter = getattr(
                self.model, "get_read_only_experiment_display_heads", None
            )
            if not callable(getter):
                getter = getattr(
                    self.model, "get_completed_execution_display_heads", None
                )
            if not self._completed_execution_view_active():
                return []
            return list(getter() or ()) if callable(getter) else []

        heads = []
        manager = getattr(self.model, "printer_head_manager", None)
        heads.extend(list(getattr(manager, "printer_heads", []) or []))

        active = self._active_head()
        if active is not None:
            heads.append(active)

        rack = getattr(self.model, "rack_model", None)
        for slot in list(getattr(rack, "slots", []) or []):
            head = getattr(slot, "printer_head", None)
            if head is not None:
                heads.append(head)

        getter = getattr(manager, "get_unassigned_printer_heads", None)
        if callable(getter):
            try:
                heads.extend(list(getter() or []))
            except Exception:
                pass

        deduped = []
        seen = set()
        for head in heads:
            if head is None or self._is_calibration_chip(head):
                continue
            key = self._head_key(head)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(head)
        return deduped

    def _display_head_name(self, head):
        for args in ((False,), tuple()):
            fn = getattr(head, "get_display_stock_name", None)
            if callable(fn):
                try:
                    value = fn(*args)
                    if value:
                        return str(value).replace("\n", " ")
                except Exception:
                    pass
        stock_id = self._head_stock_id(head)
        if stock_id:
            stock_manager = getattr(self.model, "stock_solutions", None)
            formatter = getattr(stock_manager, "get_formatted_from_stock_id", None)
            if callable(formatter):
                try:
                    return str(formatter(stock_id))
                except Exception:
                    pass
            return stock_id
        return "Printer head"

    @staticmethod
    def _applied_calibration_record(head, calibration_reader):
        getter = getattr(calibration_reader, "get_applied_imaging_calibration", None)
        if callable(getter):
            try:
                record = getter(printer_head=head)
                return record if isinstance(record, dict) else None
            except Exception:
                return None
        return None

    def _calibration_summary_rows(self):
        calibration_manager = getattr(self.model, "calibration_manager", None)
        getter = getattr(calibration_manager, "get_characterization_summary_rows", None)
        if not callable(getter):
            return []
        try:
            return list(getter() or [])
        except Exception:
            return []

    @staticmethod
    def _summary_value(row, key):
        if isinstance(row, dict):
            return row.get(key)
        return getattr(row, key, None)

    def _calibration_summary_row_signature(self, row):
        keys = (
            "run_id",
            "source_run_id",
            "source_phase_key",
            "source_step_index",
            "source_pressure_index",
            "phase",
            "pw_us",
            "pressure_psi",
            "delay_us",
            "printing_mode",
            "valid",
        )
        return tuple(str(self._summary_value(row, key)) for key in keys)

    def _calibration_summary_signature(self):
        return tuple(
            self._calibration_summary_row_signature(row)
            for row in self._calibration_summary_rows()
        )

    def _head_has_calibration_summary_row(self, head):
        rows = self._calibration_summary_rows()
        if not rows:
            return False

        head_stock_id = self._head_stock_id(head)
        head_name = self._display_head_name(head)
        active = self._active_head()
        is_active = active is head or (
            active is not None and self._head_key(active) == self._head_key(head)
        )

        for row in rows:
            valid = self._summary_value(row, "valid")
            if valid is False:
                continue

            row_tokens = [
                self._summary_value(row, key)
                for key in (
                    "stock_id",
                    "stock_solution",
                    "reagent_id",
                    "reagent_name",
                    "stock_name",
                    "stock_label",
                )
            ]
            normalized_tokens = {str(token) for token in row_tokens if token is not None}
            if head_stock_id and head_stock_id in normalized_tokens:
                return True
            if head_name and head_name in normalized_tokens:
                return True
            if not normalized_tokens and is_active:
                return True
        return False

    def _reaction_target_for_stock(self, reaction, stock_id):
        getter = getattr(reaction, "get_target_droplets_for_stock", None)
        if callable(getter):
            try:
                value = getter(stock_id)
                return int(value or 0)
            except Exception:
                return 0
        reagents = getattr(reaction, "reagents", None)
        reagent = reagents.get(stock_id) if isinstance(reagents, dict) else None
        return int(getattr(reagent, "target_droplets", 0) or 0)

    def _well_remaining_for_stock(self, well, stock_id):
        getter = getattr(well, "get_remaining_droplets", None)
        if callable(getter):
            try:
                return int(getter(stock_id) or 0)
            except Exception:
                pass
        reaction = self._well_assigned_reaction(well)
        getter = getattr(reaction, "get_remaining_droplets_for_stock", None)
        if callable(getter):
            try:
                return int(getter(stock_id) or 0)
            except Exception:
                return 0
        target = self._reaction_target_for_stock(reaction, stock_id)
        added = 0
        reagents = getattr(reaction, "reagents", None)
        reagent = reagents.get(stock_id) if isinstance(reagents, dict) else None
        if reagent is not None:
            added = int(getattr(reagent, "added_droplets", 0) or 0)
        return max(0, target - added)

    def _head_print_progress(self, head):
        stock_id = self._head_stock_id(head)
        total = 0
        printed = 0
        remaining_droplets = 0
        if not stock_id:
            return {"stock_id": stock_id, "total_wells": 0, "printed_wells": 0, "remaining_droplets": 0}

        for well in self._all_wells():
            reaction = self._well_assigned_reaction(well)
            if reaction is None:
                continue
            target = self._reaction_target_for_stock(reaction, stock_id)
            if target <= 0:
                continue
            total += 1
            remaining = self._well_remaining_for_stock(well, stock_id)
            remaining_droplets += remaining
            if remaining <= 0:
                printed += 1

        return {
            "stock_id": stock_id,
            "total_wells": total,
            "printed_wells": printed,
            "remaining_droplets": remaining_droplets,
        }

    def _preflight_blocking_message(self):
        getter = getattr(self.controller, "get_print_array_imaging_calibration_preflight", None)
        if not callable(getter):
            return ""
        try:
            result = getter() or {}
        except Exception:
            return "Printing is blocked because the imaging calibration is unavailable."
        if bool(result.get("ok", True)):
            return ""
        return str(result.get("message") or "")

    def _manual_refuel_preflight_for_head(self, head, calibration_reader, *, is_active=False):
        if head is None:
            return {"ok": True, "code": "not_required", "message": ""}

        if is_active:
            getter = getattr(self.controller, "get_print_array_refuel_check_preflight", None)
            if callable(getter):
                try:
                    result = getter() or {}
                except Exception as exc:
                    result = {
                        "ok": False,
                        "code": "validation_unavailable",
                        "message": f"Manual refuel check status could not be read: {exc}",
                    }
                if isinstance(result, dict):
                    return result

        validator = getattr(calibration_reader, "validate_manual_refuel_check_for_print", None)
        if callable(validator):
            try:
                result = validator(
                    printer_head=head,
                    machine_model=getattr(self.model, "machine_model", None),
                )
            except Exception as exc:
                result = {
                    "ok": False,
                    "code": "validation_unavailable",
                    "message": f"Manual refuel check status could not be read: {exc}",
                }
            if isinstance(result, dict):
                return result

        return {"ok": True, "code": "not_required", "message": ""}

    def _manual_refuel_task_for_head(self, head, calibration_reader, *, is_active=False):
        result = self._manual_refuel_preflight_for_head(head, calibration_reader, is_active=is_active)
        if not isinstance(result, dict):
            return None

        ok = bool(result.get("ok", False))
        code = str(result.get("code") or ("passed_refuel_check" if ok else "required_refuel_check"))
        if ok and code == "not_required":
            return None

        message = str(result.get("message") or "").strip()
        if not ok and not message:
            status = self.MANUAL_REFUEL_CHECK_STATUS_LABELS.get(code, "Required")
            message = f"Manual refuel check status: {status}."
        return {
            "key": "manual_refuel",
            "label": "Manual refuel check",
            "done": ok,
            "blocking": "" if ok else message,
            "preflight_code": code,
        }

    def _head_context(self, head, calibration_reader=None):
        active = self._active_head()
        is_active = active is head or (
            active is not None and self._head_key(active) == self._head_key(head)
        )
        completed_view = self._completed_execution_view_active()
        if calibration_reader is None:
            calibration_reader = getattr(self.model, "experiment_model", None)
        applied = completed_view or self._applied_calibration_record(head, calibration_reader) is not None
        calibrated = (
            applied
            or self._call_bool(head, "check_calibration_complete", False)
            or self._head_has_calibration_summary_row(head)
        )
        progress = self._head_print_progress(head)
        has_work = progress["total_wells"] > 0
        printed = has_work and progress["remaining_droplets"] <= 0
        dropped_off = printed and not is_active
        load_done = is_active or dropped_off
        queue_idle = self._queue_idle()
        array_state_getter = getattr(self.controller, "get_array_run_state", None)
        array_state = array_state_getter() if callable(array_state_getter) else "idle"

        load_task = {"key": "load", "label": "Load printer head", "done": load_done, "blocking": ""}
        calibrate_task = {
            "key": "calibrate",
            "label": "Calibrate printer head",
            "done": calibrated,
            "blocking": "" if is_active else "Load this printer head before calibrating.",
        }
        apply_task = {
            "key": "apply",
            "label": "Apply calibration to experiment",
            "done": applied,
            "blocking": "" if calibrated else "Complete or select a calibration result first.",
        }
        manual_refuel_task = (
            None
            if completed_view
            else self._manual_refuel_task_for_head(head, calibration_reader, is_active=is_active)
        )
        print_task = {
            "key": "print",
            "label": "Print array",
            "done": printed,
            "blocking": "",
        }
        recheck_task = {
            "key": "recheck",
            "label": "Bookend recheck",
            "done": False,
            "optional": True,
            "blocking": "Optional until this workflow saves recheck results.",
        }
        dropoff_task = {
            "key": "dropoff",
            "label": "Drop off printer head",
            "done": dropped_off,
            "blocking": "" if printed else "Print this head's assigned wells first.",
        }
        tasks = [load_task, calibrate_task, apply_task]
        if manual_refuel_task is not None:
            tasks.append(manual_refuel_task)
        tasks.extend([print_task, recheck_task, dropoff_task])

        if is_active and applied:
            preflight_message = self._preflight_blocking_message()
        else:
            preflight_message = ""

        for task in tasks:
            task["state"] = "done" if task.get("done") else "waiting"

        current = None
        if dropped_off:
            current = None
        elif not is_active:
            current = load_task
        elif not calibrated:
            current = calibrate_task
        elif not applied:
            current = apply_task
        elif manual_refuel_task is not None and not manual_refuel_task.get("done"):
            current = manual_refuel_task
        elif has_work and not printed:
            current = print_task
        elif printed and is_active:
            current = dropoff_task

        if current is not None:
            current["state"] = "current"

        if current is load_task and not queue_idle:
            current["state"] = "blocked"
            current["blocking"] = "The command queue must finish before loading this printer head."
        elif current is dropoff_task and not queue_idle:
            current["state"] = "blocked"
            current["blocking"] = "The command queue must finish before dropping off this printer head."

        if current is print_task:
            if array_state == "running":
                current["state"] = "in_progress"
                current["blocking"] = "Array printing is in progress."
            elif array_state == "stop_requested":
                current["state"] = "stopping"
                current["blocking"] = "The array will stop after the current well."
            elif not queue_idle:
                current["state"] = "blocked"
                current["blocking"] = "The command queue must finish before printing."
            elif preflight_message:
                current["state"] = "blocked"
                current["blocking"] = preflight_message
        elif manual_refuel_task is not None and current is manual_refuel_task:
            current["state"] = "blocked" if current.get("blocking") else "current"
        elif current is calibrate_task and not is_active:
            current["state"] = "blocked"
        elif current is apply_task and not calibrated:
            current["state"] = "blocked"
        elif current is dropoff_task and not printed:
            current["state"] = "blocked"

        recheck_task["state"] = "optional"

        done_count = sum(1 for task in tasks if task.get("done") and not task.get("optional"))
        total_count = sum(1 for task in tasks if not task.get("optional"))
        return {
            "head": head,
            "key": self._head_key(head),
            "name": self._display_head_name(head),
            "is_active": is_active,
            "applied": applied,
            "calibrated": calibrated,
            "printed": printed,
            "progress": progress,
            "tasks": tasks,
            "current_task": current,
            "done_count": done_count,
            "total_count": total_count,
        }

    def _choose_next(self, head_contexts):
        global_task = self._first_incomplete_global_task()
        if global_task is not None:
            return f"Next: {global_task['next']}", global_task.get("blocking", "")

        if self._read_only_experiment_view_active():
            return (
                ("Next: Experiment complete", "")
                if self._completed_execution_view_active()
                else ("Next: Read-only experiment", "")
            )

        for context in head_contexts:
            if context["is_active"] and context["current_task"] is not None:
                task = context["current_task"]
                if task.get("key") == "print" and task.get("state") == "in_progress":
                    return f"Next: Printing array for {context['name']}", task.get("blocking", "")
                if task.get("key") == "print" and task.get("state") == "stopping":
                    return f"Next: Stopping after current well for {context['name']}", task.get("blocking", "")
                return f"Next: {task['label']} for {context['name']}", task.get("blocking", "")

        for context in head_contexts:
            if context["current_task"] is not None:
                task = context["current_task"]
                return f"Next: {task['label']} for {context['name']}", task.get("blocking", "")

        if head_contexts:
            return "Next: Experiment complete", ""
        return "Next: Add printer heads to the experiment", "Create or load an experiment with reagent assignments."

    def _row_style(self, state):
        color = self.STATE_COLORS.get(state, "#666666")
        if state in {"current", "in_progress", "stopping"}:
            return f"color: white; background-color: {color}; padding: 2px 4px; border-radius: 2px;"
        if state == "blocked":
            return f"color: white; background-color: {color}; padding: 2px 4px; border-radius: 2px;"
        return f"color: {color};"

    def _style_color(self, name, fallback):
        value = str(self.color_dict.get(name) or fallback)
        return value if QtGui.QColor(value).isValid() else fallback

    def _make_task_row(self, task):
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)

        line = QWidget()
        line_layout = QHBoxLayout(line)
        line_layout.setContentsMargins(0, 0, 0, 0)
        line_layout.setSpacing(6)
        label = QLabel(str(task.get("label", "")))
        label.setWordWrap(True)
        label.setStyleSheet("color: white;")
        state = str(task.get("state") or ("done" if task.get("done") else "waiting"))
        state_label = QLabel(self.STATE_LABELS.get(state, state.title()))
        state_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        state_label.setStyleSheet(self._row_style(state))
        line_layout.addWidget(label, stretch=1)
        line_layout.addWidget(state_label)
        layout.addWidget(line)

        blocking = str(task.get("blocking") or "")
        if blocking and state in {"blocked", "current", "optional"}:
            detail = QLabel(blocking)
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')}; font-size: 10px;")
            layout.addWidget(detail)
        return row

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _make_section(self, key, title, expanded=False):
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)

        button = QtWidgets.QToolButton()
        button.setText(title)
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        button.setCheckable(True)
        button.setChecked(bool(expanded))
        header_bg = self._style_color("dark_gray", "#444444")
        button.setStyleSheet(
            f"color: #ffffff; background-color: {header_bg}; "
            "border: none; padding: 5px; font-weight: bold;"
        )
        outer.addWidget(button)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(8, 4, 4, 6)
        body_layout.setSpacing(4)
        body.setVisible(bool(expanded))
        outer.addWidget(body)

        def _toggle(checked):
            body.setVisible(bool(checked))
            button.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
            self._manual_section_states[key] = bool(checked)

        button.toggled.connect(_toggle)
        return {"container": container, "button": button, "body": body, "layout": body_layout}

    def _section_expanded(self, key, default=False):
        if key in self._manual_section_states:
            return bool(self._manual_section_states[key])
        return bool(default)

    def _add_section(self, key, title, rows, expanded=False):
        section = self._make_section(key, title, expanded=expanded)
        for row in rows:
            section["layout"].addWidget(row)
        insert_index = max(0, self.sections_layout.count() - 1)
        self.sections_layout.insertWidget(insert_index, section["container"])
        self._sections[key] = section
        return section

    def _replace_section_rows(self, section, rows):
        layout = section.get("layout") if isinstance(section, dict) else None
        if layout is None:
            return False
        self._clear_layout(layout)
        for row in rows:
            layout.addWidget(row)
        return True

    def _global_task_rows(self, tasks=None):
        tasks = list(tasks if tasks is not None else self._global_tasks())
        first_incomplete = next((task for task in tasks if not task["done"]), None)
        current_key = None if first_incomplete is None else first_incomplete.get("key")
        rows = []
        for task in tasks:
            state = "done" if task["done"] else ("current" if task.get("key") == current_key else "waiting")
            rows.append({"label": task["label"], "state": state, "blocking": task.get("blocking", "")})
        return rows

    def _render_global_section(self, snapshot=None):
        row_payloads = list(snapshot.get("global_rows", [])) if isinstance(snapshot, dict) else self._global_task_rows()
        rows = [self._make_task_row(row) for row in row_payloads]
        expanded = self._section_expanded(
            "global",
            default=any(row.get("state") == "current" for row in row_payloads),
        )
        self._add_section("global", "Run Readiness", rows, expanded=expanded)

    def _head_section_title(self, context):
        progress = context["progress"]
        printed = progress["printed_wells"]
        total = progress["total_wells"]
        title = (
            f"{context['name']} | {context['done_count']}/{context['total_count']} | "
            f"{printed}/{total} wells"
        )
        if context["is_active"]:
            title += " | Loaded"
        elif context["current_task"] is None:
            title += " | Complete"
        return title

    def _render_head_section(self, context):
        title = self._head_section_title(context)
        section_key = f"head:{context['key']}"
        rows = [self._make_task_row(task) for task in context["tasks"]]
        expanded = True if context["is_active"] else self._section_expanded(section_key, default=False)
        self._add_section(section_key, title, rows, expanded=expanded)

    def _render_empty_message(self):
        empty = QLabel("No printer heads found for the current experiment.")
        empty.setWordWrap(True)
        empty.setStyleSheet(f"color: {self.color_dict.get('light_gray', '#cccccc')};")
        self.sections_layout.insertWidget(max(0, self.sections_layout.count() - 1), empty)
        self._empty_label = empty

    @staticmethod
    def _global_section_signature(row_payloads):
        return tuple(
            (
                str(row.get("label")),
                str(row.get("state")),
                str(row.get("blocking") or ""),
            )
            for row in row_payloads
        )

    @staticmethod
    def _head_section_signature(context):
        current = context.get("current_task")
        task_signature = tuple(
            (
                str(task.get("key")),
                str(task.get("state")),
                bool(task.get("done")),
                str(task.get("blocking") or ""),
            )
            for task in context["tasks"]
        )
        return (
            str(context["key"]),
            str(context["name"]),
            bool(context["is_active"]),
            bool(context["applied"]),
            bool(context["calibrated"]),
            bool(context["printed"]),
            None if current is None else str(current.get("key")),
            int(context["done_count"]),
            int(context["total_count"]),
            task_signature,
        )

    @staticmethod
    def _head_progress_signature(context):
        progress = context["progress"]
        return (
            int(progress.get("printed_wells", 0)),
            int(progress.get("total_wells", 0)),
        )

    def _build_guide_snapshot(self, current_identity=None):
        current_identity = self._experiment_identity() if current_identity is None else current_identity
        experiment = getattr(self.model, "experiment_model", None)
        get_reader = getattr(experiment, "get_guide_calibration_reader", None)
        reader = get_reader() if callable(get_reader) else experiment
        head_contexts = [self._head_context(head, reader) for head in self._discover_heads()]
        next_text, blocking_text = self._choose_next(head_contexts)
        global_rows = self._global_task_rows()
        active_key = next((str(context["key"]) for context in head_contexts if context["is_active"]), "")
        head_keys = tuple(str(context["key"]) for context in head_contexts)
        return {
            "identity": current_identity,
            "head_contexts": head_contexts,
            "next_text": next_text,
            "blocking_text": blocking_text,
            "global_rows": global_rows,
            "structure_signature": (
                str(current_identity),
                head_keys,
                active_key,
                bool(head_contexts),
            ),
            "next_signature": (str(next_text), str(blocking_text)),
            "global_section_signature": self._global_section_signature(global_rows),
            "head_section_signatures": {
                str(context["key"]): self._head_section_signature(context)
                for context in head_contexts
            },
            "head_progress_signatures": {
                str(context["key"]): self._head_progress_signature(context)
                for context in head_contexts
            },
        }

    @staticmethod
    def _snapshot_signatures(snapshot):
        return {
            "structure_signature": snapshot["structure_signature"],
            "next_signature": snapshot["next_signature"],
            "global_section_signature": snapshot["global_section_signature"],
            "head_section_signatures": dict(snapshot["head_section_signatures"]),
            "head_progress_signatures": dict(snapshot["head_progress_signatures"]),
        }

    def _needs_full_rebuild(self, snapshot):
        previous = self._last_guide_snapshot_signatures
        if previous is None:
            return True
        if snapshot["structure_signature"] != previous.get("structure_signature"):
            return True
        if "global" not in self._sections:
            return True
        for context in snapshot["head_contexts"]:
            if f"head:{context['key']}" not in self._sections:
                return True
        if not snapshot["head_contexts"] and self._empty_label is None:
            return True
        return False

    def _update_next_labels(self, next_text, blocking_text):
        self.next_label.setText(next_text)
        self.blocking_label.setText(blocking_text)
        self.blocking_label.setVisible(bool(blocking_text))

    def _update_global_section(self, snapshot):
        section = self._sections.get("global")
        if section is None:
            return False
        rows = [self._make_task_row(row) for row in snapshot["global_rows"]]
        return self._replace_section_rows(section, rows)

    def _update_head_section(self, context):
        section = self._sections.get(f"head:{context['key']}")
        if section is None:
            return False
        button = section.get("button")
        if button is not None:
            button.setText(self._head_section_title(context))
            if context["is_active"] and not button.isChecked():
                button.setChecked(True)
        rows = [self._make_task_row(task) for task in context["tasks"]]
        return self._replace_section_rows(section, rows)

    def _update_head_progress_header(self, context):
        section = self._sections.get(f"head:{context['key']}")
        button = section.get("button") if isinstance(section, dict) else None
        if button is None:
            return False
        button.setText(self._head_section_title(context))
        return True

    def _ensure_active_section_expanded(self, snapshot):
        for context in snapshot["head_contexts"]:
            if not context["is_active"]:
                continue
            section = self._sections.get(f"head:{context['key']}")
            button = section.get("button") if isinstance(section, dict) else None
            if button is not None and not button.isChecked():
                button.setChecked(True)

    def _full_rebuild(self, snapshot):
        self._clear_layout(self.sections_layout)
        self._sections.clear()
        self._empty_label = None
        self.sections_layout.addStretch(1)

        self._update_next_labels(snapshot["next_text"], snapshot["blocking_text"])
        self._render_global_section(snapshot)
        if snapshot["head_contexts"]:
            for context in snapshot["head_contexts"]:
                self._render_head_section(context)
        else:
            self._render_empty_message()

    def _apply_snapshot(self, snapshot):
        if self._needs_full_rebuild(snapshot):
            self._full_rebuild(snapshot)
            self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
            self._last_render_signature = self._last_guide_snapshot_signatures
            return

        previous = self._last_guide_snapshot_signatures or {}
        if snapshot["next_signature"] != previous.get("next_signature"):
            self._update_next_labels(snapshot["next_text"], snapshot["blocking_text"])
        if snapshot["global_section_signature"] != previous.get("global_section_signature"):
            if not self._update_global_section(snapshot):
                self._full_rebuild(snapshot)
                self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                self._last_render_signature = self._last_guide_snapshot_signatures
                return

        old_head_sections = previous.get("head_section_signatures", {})
        old_head_progress = previous.get("head_progress_signatures", {})
        for context in snapshot["head_contexts"]:
            key = str(context["key"])
            section_signature = snapshot["head_section_signatures"][key]
            progress_signature = snapshot["head_progress_signatures"][key]
            if section_signature != old_head_sections.get(key):
                if not self._update_head_section(context):
                    self._full_rebuild(snapshot)
                    self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                    self._last_render_signature = self._last_guide_snapshot_signatures
                    return
            elif progress_signature != old_head_progress.get(key):
                if not self._update_head_progress_header(context):
                    self._full_rebuild(snapshot)
                    self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
                    self._last_render_signature = self._last_guide_snapshot_signatures
                    return

        self._ensure_active_section_expanded(snapshot)
        self._last_guide_snapshot_signatures = self._snapshot_signatures(snapshot)
        self._last_render_signature = self._last_guide_snapshot_signatures

    def refresh(self, *_args):
        if self._refresh_timer.isActive():
            self._refresh_timer.stop()

        current_identity = self._experiment_identity()
        if self._last_experiment_identity is None:
            self._last_experiment_identity = current_identity
        elif current_identity != self._last_experiment_identity:
            self._last_experiment_identity = current_identity
            self._manual_section_states.clear()
            self._last_render_signature = None
            self._last_guide_snapshot_signatures = None

        snapshot = self._build_guide_snapshot(current_identity=current_identity)
        self._apply_snapshot(snapshot)
        self._last_calibration_summary_signature = self._calibration_summary_signature()
