"""Reusable, bounded actions for hardware-isolated SIL scenarios."""

from __future__ import annotations

import json
import math
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence


PRINT_ARRAY_ACTION_IDS = frozenset(
    {
        "fixture.prepare_authoritative",
        "app.launch_simulated",
        "machine.connect_ready",
        "head.stage_virtual",
        "pressure.enable_regulation",
        "array.start_via_ui",
        "array.wait_for_completions",
        "array.wait_for_state",
        "artifact.capture_milestone",
        "validation.terminal_bundle",
        "scenario.teardown",
    }
)

PRINT_ARRAY_LIFECYCLE_ACTION_IDS = PRINT_ARRAY_ACTION_IDS | frozenset(
    {
        "array.request_soft_stop_via_ui",
        "array.observe_stopped_quiescence",
        "validation.paused_bundle",
    }
)

MULTI_STOCK_LIFECYCLE_ACTION_IDS = PRINT_ARRAY_ACTION_IDS | frozenset(
    {
        "validation.stock_pass_boundary",
    }
)

AUTHORITATIVE_RELOAD_ACTION_IDS = (
    PRINT_ARRAY_LIFECYCLE_ACTION_IDS
    | frozenset(
        {
            "app.close_simulated_session",
            "experiment.load_authoritative_via_ui",
            "experiment.inspect_completed_via_ui",
            "experiment.activate_authoritative_via_ui",
            "validation.reload_boundary",
        }
    )
)

EDITOR_LIFECYCLE_ACTION_IDS = frozenset(
    {
        "app.launch_simulated",
        "editor.open_via_ui",
        "editor.new_experiment_via_ui",
        "editor.configure_design_via_ui",
        "editor.optimize_generate_via_ui",
        "editor.finish_via_ui",
        "editor.rename_prepared_via_ui",
        "editor.edit_prepared_design_via_ui",
        "editor.regenerate_prepared_design_via_ui",
        "editor.refinalize_prepared_via_ui",
        "experiment.activate_authoritative",
        "execution.lock_for_printing",
        "editor.inspect_active_lock_via_ui",
        "editor.reject_in_place_edit_via_ui",
        "editor.create_editable_copy_via_ui",
        "editor.edit_copy_via_ui",
        "editor.finalize_copy_via_ui",
        "artifact.capture_milestone",
        "validation.prepared_bundle",
        "validation.refinalized_bundle",
        "experiment.reload_authoritative",
        "scenario.teardown",
    }
)
COMPOSED_SMOKE_ACTION_IDS = frozenset(
    {
        "app.launch_simulated",
        "machine.connect_via_ui",
        "machine.enable_motors_via_ui",
        "machine.home_via_ui",
        "machine.configure_print_settings_via_ui",
        "editor.open_via_ui",
        "editor.new_experiment_via_ui",
        "editor.configure_design_via_ui",
        "editor.optimize_generate_via_ui",
        "editor.finish_via_ui",
        "head.set_volume_via_ui",
        "head.stage_via_ui",
        "calibration.open_via_ui",
        "calibration.generate_via_ui",
        "calibration.select_via_ui",
        "calibration.apply_via_ui",
        "pressure.enable_regulation_via_ui",
        "array.start_via_ui",
        "array.wait_for_completions",
        "artifact.capture_milestone",
        "scenario.teardown",
    }
)
COMPOSED_MULTI_STOCK_ACTION_IDS = COMPOSED_SMOKE_ACTION_IDS | frozenset(
    {
        "head.bind_identity",
        "head.return_via_ui",
        "validation.stock_pass_boundary",
    }
)
COMPOSED_MIXED_MODE_ACTION_IDS = COMPOSED_MULTI_STOCK_ACTION_IDS | frozenset(
    {"manual_refuel.complete_check_via_ui"}
)
COMPOSED_SOFT_STOP_ACTION_IDS = COMPOSED_SMOKE_ACTION_IDS | frozenset(
    {
        "array.request_soft_stop_via_ui",
        "array.observe_stopped_quiescence",
        "array.resume_via_ui",
        "array.wait_for_state",
    }
)
NEW_EXPERIMENT_SESSION_ACTION_IDS = frozenset(
    {
        "fixture.prepare_new_session_collisions",
        "editor.open_resume_ready_via_ui",
        "editor.new_experiment_cancel_via_ui",
        "editor.new_experiment_fail_validation_via_ui",
        "editor.new_experiment_accept_via_ui",
        "editor.new_experiment_idle_via_ui",
    }
)
COMPOSED_DISCONNECT_ACTION_IDS = (
    COMPOSED_SMOKE_ACTION_IDS
    - frozenset({"array.wait_for_completions"})
    | frozenset(
        {
            "machine.disconnect_via_ui",
            "array.observe_disconnected_quiescence",
        }
    )
)
EDITOR_SAFEGUARD_ACTION_IDS = frozenset(
    {"editor.upload_design_apply_via_ui"}
)
EXECUTION_PREFLIGHT_SAFEGUARD_ACTION_IDS = frozenset(
    {
        "calibration.preflight_cancel_via_ui",
        "array.start_preflight_cancel_via_ui",
        "array.start_identity_preflight_via_ui",
        "experiment.inspect_reordered_execution_via_ui",
        "array.start_inactive_execution_via_ui",
        "experiment.activate_invalid_execution_via_ui",
        "editor.finalize_active_execution_via_ui",
        "calibration.apply_progressed_stock_via_ui",
        "array.start_while_active_via_ui",
        "array.resume_invalid_boundary_via_ui",
        "head.exchange_invalid_boundary_via_ui",
    }
)
PERSISTENCE_SAFEGUARD_ACTION_IDS = frozenset(
    {
        "experiment.load_rejected_authoritative_via_ui",
        "experiment.attempt_locked_activation_via_ui",
    }
)
LEGACY_READ_ONLY_ACTION_IDS = frozenset(
    {
        "experiment.inspect_legacy_via_ui",
        "analysis.open_plate_reader_via_ui",
    }
)
CALIBRATION_STORAGE_ACTION_IDS = frozenset(
    {
        "fixture.prepare_calibration_storage",
        "calibration.run_scripted_processes",
        "calibration.inspect_storage_artifacts",
        "calibration.stage_persisted_selection",
    }
)
ACTION_IDS = (
    AUTHORITATIVE_RELOAD_ACTION_IDS
    | MULTI_STOCK_LIFECYCLE_ACTION_IDS
    | EDITOR_LIFECYCLE_ACTION_IDS
    | COMPOSED_SMOKE_ACTION_IDS
    | COMPOSED_MULTI_STOCK_ACTION_IDS
    | COMPOSED_MIXED_MODE_ACTION_IDS
    | COMPOSED_SOFT_STOP_ACTION_IDS
    | NEW_EXPERIMENT_SESSION_ACTION_IDS
    | COMPOSED_DISCONNECT_ACTION_IDS
    | EDITOR_SAFEGUARD_ACTION_IDS
    | EXECUTION_PREFLIGHT_SAFEGUARD_ACTION_IDS
    | PERSISTENCE_SAFEGUARD_ACTION_IDS
    | LEGACY_READ_ONLY_ACTION_IDS
    | CALIBRATION_STORAGE_ACTION_IDS
    | {"machine.park_home_position_via_ui"}
)


class InteractionSurface(str, Enum):
    """The application layer that one semantic action actually drives."""

    UI = "ui"
    CONTROLLER = "controller"
    MODEL = "model"
    SIMULATOR = "simulator"
    HARNESS = "harness"


ACTION_INTERACTION_SURFACES = {
    action_id: InteractionSurface.HARNESS for action_id in ACTION_IDS
}
ACTION_INTERACTION_SURFACES["head.bind_identity"] = InteractionSurface.MODEL
ACTION_INTERACTION_SURFACES.update(
    {
        "machine.connect_ready": InteractionSurface.SIMULATOR,
        "head.stage_virtual": InteractionSurface.MODEL,
        "pressure.enable_regulation": InteractionSurface.CONTROLLER,
        "array.start_via_ui": InteractionSurface.UI,
        "array.request_soft_stop_via_ui": InteractionSurface.UI,
        "array.resume_via_ui": InteractionSurface.UI,
        "machine.disconnect_via_ui": InteractionSurface.UI,
        "machine.park_home_position_via_ui": InteractionSurface.UI,
        "experiment.load_authoritative_via_ui": InteractionSurface.UI,
        "experiment.inspect_completed_via_ui": InteractionSurface.UI,
        "experiment.activate_authoritative_via_ui": InteractionSurface.UI,
        "experiment.inspect_legacy_via_ui": InteractionSurface.UI,
        "analysis.open_plate_reader_via_ui": InteractionSurface.UI,
        "experiment.activate_authoritative": InteractionSurface.MODEL,
        "execution.lock_for_printing": InteractionSurface.MODEL,
        **{
            action_id: InteractionSurface.UI
            for action_id in EDITOR_LIFECYCLE_ACTION_IDS
            if action_id.startswith("editor.")
        },
        **{
            action_id: InteractionSurface.UI
            for action_id in COMPOSED_MIXED_MODE_ACTION_IDS
            if action_id.endswith("_via_ui")
        },
        **{
            action_id: InteractionSurface.UI
            for action_id in NEW_EXPERIMENT_SESSION_ACTION_IDS
            if action_id.startswith("editor.")
        },
        **{
            action_id: InteractionSurface.UI
            for action_id in EDITOR_SAFEGUARD_ACTION_IDS
        },
        **{
            action_id: InteractionSurface.UI
            for action_id in EXECUTION_PREFLIGHT_SAFEGUARD_ACTION_IDS
        },
        **{
            action_id: InteractionSurface.UI
            for action_id in PERSISTENCE_SAFEGUARD_ACTION_IDS
        },
    }
)
ACTION_INTERACTION_SURFACES.update(
    {
        "fixture.prepare_calibration_storage": InteractionSurface.MODEL,
        "calibration.run_scripted_processes": InteractionSurface.MODEL,
        "calibration.inspect_storage_artifacts": InteractionSurface.HARNESS,
        "calibration.stage_persisted_selection": InteractionSurface.HARNESS,
    }
)


def _bounded_json_value(value: Any, *, depth: int = 0) -> Any:
    if depth >= 8:
        return "<maximum evidence depth>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {
            str(key)[:200]: _bounded_json_value(item, depth=depth + 1)
            for key, item in list(value.items())[:100]
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [
            _bounded_json_value(item, depth=depth + 1)
            for item in list(value)[:100]
        ]
    return str(value)[:2000]


def _json_evidence(value: Mapping[str, Any] | None) -> dict[str, Any]:
    bounded = _bounded_json_value(dict(value or {}))
    assert isinstance(bounded, dict)
    json.dumps(bounded, allow_nan=False)
    return bounded


class ScenarioActionError(RuntimeError):
    """An explicit action failure with bounded diagnostic evidence."""

    def __init__(
        self,
        action_id: str,
        message: str,
        *,
        stage: str,
        evidence: Mapping[str, Any] | None = None,
    ):
        super().__init__(f"{action_id} {stage} failed: {message}")
        self.action_id = action_id
        self.stage = stage
        self.evidence = _json_evidence(evidence)


@dataclass(frozen=True)
class ScenarioDeadline:
    """One monotonic deadline shared by every action in a scenario."""

    timeout_seconds: float
    started_monotonic: float
    clock: Callable[[], float] = field(repr=False, compare=False)

    @classmethod
    def start(
        cls,
        timeout_seconds: float,
        *,
        clock: Callable[[], float] = time.perf_counter,
    ) -> "ScenarioDeadline":
        timeout = float(timeout_seconds)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("scenario timeout must be finite and greater than zero")
        return cls(timeout, float(clock()), clock)

    @property
    def expires_monotonic(self) -> float:
        return self.started_monotonic + self.timeout_seconds

    def elapsed_seconds(self) -> float:
        return max(0.0, float(self.clock()) - self.started_monotonic)

    def remaining_seconds(self, local_timeout_seconds: float | None = None) -> float:
        remaining = max(0.0, self.expires_monotonic - float(self.clock()))
        if local_timeout_seconds is None:
            return remaining
        local = float(local_timeout_seconds)
        if not math.isfinite(local) or local <= 0:
            raise ValueError("action timeout must be finite and greater than zero")
        return min(remaining, local)


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    interaction_surface: str
    status: str
    started_monotonic_ns: int
    ended_monotonic_ns: int
    duration_ms: float
    evidence: Mapping[str, Any]
    failure_stage: str | None = None
    failure_type: str | None = None
    failure_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "interaction_surface": self.interaction_surface,
            "status": self.status,
            "started_monotonic_ns": self.started_monotonic_ns,
            "ended_monotonic_ns": self.ended_monotonic_ns,
            "duration_ms": self.duration_ms,
            "evidence": dict(self.evidence),
            "failure_stage": self.failure_stage,
            "failure_type": self.failure_type,
            "failure_message": self.failure_message,
        }


@dataclass(frozen=True)
class CleanupResult:
    name: str
    status: str
    failure_type: str | None = None
    failure_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "failure_type": self.failure_type,
            "failure_message": self.failure_message,
        }


@dataclass
class ScenarioContext:
    """All mutable test-owned state for exactly one composed SIL run."""

    scenario_id: str
    workload_id: str
    report_dir: Path
    scenario_root: Path
    screenshots_dir: Path
    timeout_seconds: float
    record_event: Callable[..., None]
    clock: Callable[[], float] = field(
        default=time.perf_counter,
        repr=False,
    )
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    deadline: ScenarioDeadline = field(init=False)
    action_results: list[dict[str, Any]] = field(default_factory=list)
    cleanup_results: list[dict[str, Any]] = field(default_factory=list)
    milestones: list[dict[str, Any]] = field(default_factory=list)
    dialogs: list[dict[str, Any]] = field(default_factory=list)
    unexpected_dialogs: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    screenshots: dict[str, Path] = field(default_factory=dict)
    array_states: list[str] = field(default_factory=lambda: ["idle"])
    closed: bool = False

    app: Any = None
    qt_core: Any = None
    components: Any = None
    dependencies: Any = None
    model: Any = None
    machine: Any = None
    controller: Any = None
    view: Any = None
    experiment_model: Any = None
    fixture_info: dict[str, Any] | None = None
    instrumentation: Any = None
    progress_observer: Any = None
    io_observer: Any = None
    probe: Any = None
    probe_started: bool = False
    dialog_timer: Any = None
    paint_filter: Any = None
    stdout_redirect: Any = None
    pressure_timer_active_after_teardown: bool | None = None
    application_session_id: str | None = None
    machine_cleanup: dict[str, Any] = field(
        default_factory=lambda: {
            "command_timer_active": None,
            "connection_timer_active": None,
            "deferred_timer_count": None,
        }
    )

    def __post_init__(self) -> None:
        self.report_dir = Path(self.report_dir).resolve()
        self.scenario_root = Path(self.scenario_root).resolve()
        self.screenshots_dir = Path(self.screenshots_dir).resolve()
        self.deadline = ScenarioDeadline.start(
            self.timeout_seconds,
            clock=self.clock,
        )

    def pump_events(self) -> None:
        if self.app is None:
            return
        if self.qt_core is None:
            self.app.processEvents()
            return
        self.app.processEvents(
            self.qt_core.QEventLoop.ProcessEventsFlag.AllEvents,
            10,
        )


def _record_action(
    context: ScenarioContext,
    *,
    action_id: str,
    interaction_surface: InteractionSurface,
    started_ns: int,
    status: str,
    evidence: Mapping[str, Any] | None = None,
    failure: BaseException | None = None,
    failure_stage: str | None = None,
) -> dict[str, Any]:
    ended_ns = time.perf_counter_ns()
    result = ActionResult(
        action_id=action_id,
        interaction_surface=interaction_surface.value,
        status=status,
        started_monotonic_ns=started_ns,
        ended_monotonic_ns=ended_ns,
        duration_ms=(ended_ns - started_ns) / 1_000_000.0,
        evidence=MappingProxyType(_json_evidence(evidence)),
        failure_stage=failure_stage,
        failure_type=type(failure).__name__ if failure is not None else None,
        failure_message=str(failure)[:2000] if failure is not None else None,
    ).to_dict()
    if context.application_session_id is not None:
        result["application_session_id"] = context.application_session_id
    context.action_results.append(result)
    context.record_event(
        "action_completed",
        action_id=action_id,
        interaction_surface=interaction_surface.value,
        status=status,
        duration_ms=result["duration_ms"],
        failure_stage=failure_stage,
        **(
            {"application_session_id": context.application_session_id}
            if context.application_session_id is not None
            else {}
        ),
    )
    return result


def execute_action(
    context: ScenarioContext,
    action_id: str,
    operation: Callable[[], Mapping[str, Any] | None],
    *,
    precondition: Callable[[], tuple[bool, str, Mapping[str, Any] | None]]
    | None = None,
    enforce_deadline: bool = True,
    interaction_surface: InteractionSurface | str | None = None,
) -> dict[str, Any]:
    """Execute one explicit Python action and append exactly one result."""

    if action_id not in ACTION_IDS:
        raise ValueError(f"unknown SIL action ID: {action_id!r}")
    if interaction_surface is None:
        surface = ACTION_INTERACTION_SURFACES[action_id]
    else:
        surface = InteractionSurface(interaction_surface)
    if context.closed:
        raise ScenarioActionError(
            action_id,
            "scenario context is already closed",
            stage="precondition",
        )
    started_ns = time.perf_counter_ns()
    context.record_event(
        "action_started",
        action_id=action_id,
        **(
            {"application_session_id": context.application_session_id}
            if context.application_session_id is not None
            else {}
        ),
    )
    try:
        if enforce_deadline and context.deadline.remaining_seconds() <= 0:
            raise ScenarioActionError(
                action_id,
                "scenario deadline is exhausted",
                stage="timeout",
                evidence={"elapsed_seconds": context.deadline.elapsed_seconds()},
            )
        if precondition is not None:
            passed, message, evidence = precondition()
            if not passed:
                raise ScenarioActionError(
                    action_id,
                    message,
                    stage="precondition",
                    evidence=evidence,
                )
        evidence = _json_evidence(operation())
    except Exception as exc:
        action_error = (
            exc
            if isinstance(exc, ScenarioActionError)
            else ScenarioActionError(
                action_id,
                str(exc),
                stage="operation",
                evidence={"exception_type": type(exc).__name__},
            )
        )
        _record_action(
            context,
            action_id=action_id,
            interaction_surface=surface,
            started_ns=started_ns,
            status="fail",
            evidence=action_error.evidence,
            failure=action_error,
            failure_stage=action_error.stage,
        )
        if action_error is exc:
            raise
        raise action_error from exc
    return _record_action(
        context,
        action_id=action_id,
        interaction_surface=surface,
        started_ns=started_ns,
        status="pass",
        evidence=evidence,
    )


def wait_until(
    context: ScenarioContext,
    predicate: Callable[[], bool],
    timeout_seconds: float,
    label: str,
    *,
    action_id: str,
    evidence: Callable[[], Mapping[str, Any]] | None = None,
) -> None:
    """Wait for a predicate without exceeding the scenario deadline."""

    allowed = context.deadline.remaining_seconds(timeout_seconds)
    if allowed <= 0:
        raise ScenarioActionError(
            action_id,
            f"timed out waiting for {label}",
            stage="timeout",
            evidence={
                "label": label,
                "elapsed_seconds": context.deadline.elapsed_seconds(),
                **dict(evidence() if evidence is not None else {}),
            },
        )
    local_deadline = context.clock() + allowed
    while context.clock() < local_deadline:
        context.pump_events()
        if predicate():
            return
        context.sleep(0.001)
    context.pump_events()
    if predicate():
        return
    raise ScenarioActionError(
        action_id,
        f"timed out waiting for {label}",
        stage="timeout",
        evidence={
            "label": label,
            "elapsed_seconds": context.deadline.elapsed_seconds(),
            **dict(evidence() if evidence is not None else {}),
        },
    )


def install_dialog_handler(
    context: ScenarioContext,
    expected_titles: tuple[str, ...],
) -> None:
    """Install the existing allowlisted modal-dialog automation."""

    if context.app is None or context.qt_core is None:
        raise RuntimeError("dialog handling requires a launched Qt application")
    if context.dialog_timer is not None:
        raise RuntimeError("dialog handling is already installed")
    from PySide6 import QtTest, QtWidgets

    handled_dialogs: set[int] = set()

    def inspect_dialogs() -> None:
        for widget in context.app.topLevelWidgets():
            if not isinstance(widget, QtWidgets.QMessageBox) or not widget.isVisible():
                continue
            identifier = id(widget)
            if identifier in handled_dialogs:
                continue
            handled_dialogs.add(identifier)
            entry = {
                "title": widget.windowTitle(),
                "text": widget.text(),
            }
            context.dialogs.append(entry)
            context.record_event("dialog", **entry)
            if entry["title"] in expected_titles:
                button = widget.button(QtWidgets.QMessageBox.StandardButton.Yes)
                if button is not None:
                    QtTest.QTest.mouseClick(
                        button,
                        context.qt_core.Qt.MouseButton.LeftButton,
                    )
                    continue
            context.unexpected_dialogs.append(entry)
            widget.reject()

    timer = context.qt_core.QTimer(context.app)
    timer.setInterval(5)
    timer.timeout.connect(inspect_dialogs)
    timer.start()
    context.dialog_timer = timer


def prepare_authoritative_fixture(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    def run() -> Mapping[str, Any]:
        evidence = dict(operation())
        if context.dependencies is None or context.fixture_info is None:
            raise RuntimeError("fixture preparation did not populate the context")
        return evidence

    return execute_action(context, "fixture.prepare_authoritative", run)


def launch_simulated_application(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    def run() -> Mapping[str, Any]:
        evidence = dict(operation())
        required = (
            context.app,
            context.components,
            context.model,
            context.machine,
            context.controller,
            context.view,
            context.experiment_model,
        )
        if any(value is None for value in required):
            raise RuntimeError("application launch did not populate the context")
        return evidence

    return execute_action(context, "app.launch_simulated", run)


def connect_machine_ready(
    context: ScenarioContext,
    *,
    simulated_port: str,
    dispense_frequency_hz: int,
) -> dict[str, Any]:
    def precondition():
        return (
            all(
                value is not None
                for value in (context.app, context.model, context.machine, context.controller)
            ),
            "machine readiness requires launched application components",
            None,
        )

    def run() -> Mapping[str, Any]:
        if simulated_port != "SIMULATED":
            raise RuntimeError("hardware-isolated actions require the SIMULATED port")
        if context.machine.connect_board(simulated_port) is False:
            raise RuntimeError("simulator rejected the sentinel port")
        wait_until(
            context,
            lambda: context.model.machine_model.is_connected(),
            5.0,
            "simulated connection",
            action_id="machine.connect_ready",
        )
        context.controller.toggle_motors()
        context.controller.home_machine()
        context.controller.set_dispense_frequency_hz(int(dispense_frequency_hz))
        wait_until(
            context,
            context.machine.check_if_all_completed,
            10.0,
            "machine readiness",
            action_id="machine.connect_ready",
        )
        wait_until(
            context,
            lambda: (
                context.model.machine_model.motors_are_enabled()
                and context.model.machine_model.motors_are_homed()
            ),
            5.0,
            "ready model state",
            action_id="machine.connect_ready",
        )
        return {
            "port": simulated_port,
            "dispense_frequency_hz": int(dispense_frequency_hz),
        }

    return execute_action(
        context,
        "machine.connect_ready",
        run,
        precondition=precondition,
    )


def stage_virtual_head(
    context: ScenarioContext,
    *,
    stock_index: int,
    stock_specs: tuple[dict[str, Any], ...],
    calibrated_heads: Mapping[str, Any],
    staging_slot: int,
    stock_id_for: Callable[[Mapping[str, Any]], str],
) -> tuple[str, dict[str, Any]]:
    selected: dict[str, Any] = {}

    def precondition():
        if context.controller is None or context.machine is None or context.model is None:
            return False, "virtual head staging requires launched components", None
        state = context.controller.get_array_run_state()
        drained = bool(context.machine.check_if_all_completed())
        return (
            state in {"idle", "resume_ready"} and drained,
            "virtual head exchange requires an idle array or resume-ready "
            "array and empty command queue",
            {"array_state": state, "queue_drained": drained},
        )

    def run() -> Mapping[str, Any]:
        stock = stock_specs[int(stock_index)]
        stock_id = stock_id_for(stock)
        target_head = calibrated_heads[stock_id]
        rack = context.model.rack_model
        array_state_before = context.controller.get_array_run_state()
        queue_drained_before = bool(context.machine.check_if_all_completed())
        if array_state_before not in {"idle", "resume_ready"} or not queue_drained_before:
            raise RuntimeError(
                "virtual head exchange lost its idle/drained precondition"
            )
        previous_head = rack.get_gripper_printer_head()
        previous_head_id = (
            str(getattr(previous_head, "printer_head_id", "") or "")
            if previous_head is not None
            else None
        )
        previous_stock_id = (
            str(previous_head.get_stock_id())
            if previous_head is not None
            else None
        )
        previous_origin_slot = rack.gripper_slot_number
        returned_previous = False
        suppression = (
            context.instrumentation.suppress_phases(
                "ui.well_plate_update",
                "ui.well_plate_rebuild",
                "persistence.guard_bundle",
            )
            if context.instrumentation is not None
            else nullcontext()
        )
        with suppression:
            if rack.get_gripper_printer_head() is not None:
                origin = rack.gripper_slot_number
                if origin is None:
                    raise RuntimeError("gripper head has no virtual origin slot")
                rack.transfer_from_gripper(origin)
                if rack.get_gripper_printer_head() is not None:
                    raise RuntimeError("could not return the previous virtual head")
                returned_previous = True
            for slot_index, slot in enumerate(rack.slots):
                if slot.printer_head is target_head:
                    rack.update_slot_with_printer_head(slot_index, None)
            rack.update_slot_with_printer_head(int(staging_slot), target_head)
            rack.confirm_slot(int(staging_slot))
            rack.transfer_to_gripper(int(staging_slot))
        active = rack.get_gripper_printer_head()
        if active is not target_head or active.get_stock_id() != stock_id:
            raise RuntimeError(f"virtual head exchange failed for {stock_id}")
        head = stock["printer_head"]
        context.controller.set_print_pulse_width(
            int(head["print_pulse_width_us"]),
            update_model=True,
        )
        context.controller.set_absolute_print_pressure(
            float(head["print_pressure_psi"])
        )
        wait_until(
            context,
            context.machine.check_if_all_completed,
            10.0,
            f"stock {int(stock_index) + 1} print settings",
            action_id="head.stage_virtual",
        )
        queue_drained_after = bool(context.machine.check_if_all_completed())
        effective_pulse_width = int(
            context.model.machine_model.get_print_pulse_width()
        )
        effective_pressure = float(
            context.model.machine_model.get_target_print_pressure()
        )
        requested_pulse_width = int(head["print_pulse_width_us"])
        requested_pressure = float(head["print_pressure_psi"])
        if (
            effective_pulse_width != requested_pulse_width
            or not math.isclose(
                effective_pressure,
                requested_pressure,
                rel_tol=0.0,
                abs_tol=0.01,
            )
            or not queue_drained_after
        ):
            raise RuntimeError(
                "virtual head print settings or post-stage queue state did not "
                f"match: pulse={effective_pulse_width}/{requested_pulse_width}, "
                f"pressure={effective_pressure}/{requested_pressure}, "
                f"queue_drained={queue_drained_after}"
            )
        context.record_event(
            "virtual_head_exchange",
            pass_index=int(stock_index) + 1,
            stock_id=stock_id,
            printer_head_id=head["printer_head_id"],
            staging_slot=int(staging_slot),
            previous_printer_head_id=previous_head_id,
            returned_previous=returned_previous,
        )
        selected.update({"stock_id": stock_id, "head": head})
        return {
            "pass_index": int(stock_index) + 1,
            "stock_id": stock_id,
            "printer_head_id": head["printer_head_id"],
            "staging_slot": int(staging_slot),
            "array_state_before": array_state_before,
            "queue_drained_before": queue_drained_before,
            "previous_stock_id": previous_stock_id,
            "previous_printer_head_id": previous_head_id,
            "previous_origin_slot": previous_origin_slot,
            "returned_previous": returned_previous,
            "requested_print_pulse_width_us": requested_pulse_width,
            "effective_print_pulse_width_us": effective_pulse_width,
            "requested_print_pressure_psi": requested_pressure,
            "effective_print_pressure_psi": effective_pressure,
            "queue_drained_after": queue_drained_after,
        }

    execute_action(
        context,
        "head.stage_virtual",
        run,
        precondition=precondition,
    )
    return str(selected["stock_id"]), dict(selected["head"])


def validate_stock_pass_boundary(
    context: ScenarioContext,
    *,
    pass_index: int,
    stock_id: str,
    printer_head_id: str,
    expected_completed_count: int,
    observed_completed_count: Callable[[], int],
    expected_plan_state: str,
) -> dict[str, Any]:
    """Validate one idle, durable stock-pass boundary before any exchange."""

    def precondition():
        return (
            context.controller is not None
            and context.machine is not None
            and context.model is not None
            and context.experiment_model is not None,
            "stock-pass validation requires launched components",
            None,
        )

    def run() -> Mapping[str, Any]:
        from ExecutionResumeStore import load_execution_resume

        controller_state = context.controller.get_array_run_state()
        queue_drained = bool(context.machine.check_if_all_completed())
        completed_count = int(observed_completed_count())
        plan = context.experiment_model.get_execution_plan_snapshot()
        plan_state = str(plan.state.value)
        rack = context.model.rack_model
        active_head = rack.get_gripper_printer_head()
        active_stock_id = (
            str(active_head.get_stock_id())
            if active_head is not None
            else None
        )
        active_head_id = (
            str(getattr(active_head, "printer_head_id", "") or "")
            if active_head is not None
            else None
        )
        resume = load_execution_resume(
            context.experiment_model.execution_resume_file_path
        )
        outstanding_intent_count = len(resume.intents)
        evidence = {
            "pass_index": int(pass_index),
            "stock_id": str(stock_id),
            "printer_head_id": str(printer_head_id),
            "expected_completed_count": int(expected_completed_count),
            "observed_completed_count": completed_count,
            "controller_state": controller_state,
            "queue_drained": queue_drained,
            "expected_plan_state": str(expected_plan_state),
            "plan_state": plan_state,
            "active_stock_id": active_stock_id,
            "active_printer_head_id": active_head_id,
            "checkpoint_state": str(resume.state),
            "outstanding_intent_count": outstanding_intent_count,
        }
        if not all(
            (
                controller_state == "idle",
                queue_drained,
                completed_count == int(expected_completed_count),
                plan_state == str(expected_plan_state),
                active_stock_id == str(stock_id),
                active_head_id == str(printer_head_id),
                str(resume.state) == "clean",
                outstanding_intent_count == 0,
            )
        ):
            raise ScenarioActionError(
                "validation.stock_pass_boundary",
                "stock pass boundary is not idle, durable, or correctly associated",
                stage="operation",
                evidence=evidence,
            )
        return evidence

    return execute_action(
        context,
        "validation.stock_pass_boundary",
        run,
        precondition=precondition,
    )


def enable_pressure_regulation(context: ScenarioContext) -> dict[str, Any]:
    def precondition():
        return (
            context.controller is not None and context.model is not None,
            "pressure regulation requires launched application components",
            None,
        )

    def run() -> Mapping[str, Any]:
        context.controller.toggle_regulation()
        wait_until(
            context,
            lambda: context.model.machine_model.regulating_print_pressure,
            5.0,
            "print-pressure regulation",
            action_id="pressure.enable_regulation",
        )
        return {"regulating_print_pressure": True}

    return execute_action(
        context,
        "pressure.enable_regulation",
        run,
        precondition=precondition,
    )


def start_array_via_ui(
    context: ScenarioContext,
    *,
    expected_running_count: int,
) -> dict[str, Any]:
    def precondition():
        return (
            context.view is not None
            and context.controller is not None
            and context.app is not None,
            "array start requires a launched application",
            None,
        )

    def run() -> Mapping[str, Any]:
        from tools.virtual_workflows.page_drivers import ArrayDriver

        button = context.view.well_plate_widget.start_print_array_button
        wait_until(
            context,
            lambda: button.isVisible() and button.isEnabled(),
            5.0,
            "array start control",
            action_id="array.start_via_ui",
            evidence=lambda: {
                "visible": bool(button.isVisible()),
                "enabled": bool(button.isEnabled()),
            },
        )
        wait_until(
            context,
            context.controller.check_if_all_completed,
            5.0,
            "array start command queue",
            action_id="array.start_via_ui",
            evidence=lambda: {
                "queue_drained": bool(
                    context.controller.check_if_all_completed()
                ),
            },
        )
        ArrayDriver(context).click_start()
        wait_until(
            context,
            lambda: (
                context.array_states.count("running") >= expected_running_count
                or bool(context.errors)
            ),
            10.0,
            "array running state",
            action_id="array.start_via_ui",
            evidence=lambda: {
                "array_states": list(context.array_states),
                "errors": list(context.errors),
            },
        )
        if context.errors:
            raise RuntimeError(f"array start emitted an error: {context.errors[-1]}")
        return {
            "expected_running_count": int(expected_running_count),
            "observed_running_count": context.array_states.count("running"),
        }

    return execute_action(
        context,
        "array.start_via_ui",
        run,
        precondition=precondition,
    )


def wait_for_completions(
    context: ScenarioContext,
    *,
    completed_count: Callable[[], int],
    target_count: int,
    timeout_seconds: float,
    label: str,
    no_progress_timeout_seconds: float | None = None,
    no_progress_evidence: Callable[[int, float], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    def run() -> Mapping[str, Any]:
        allowed = context.deadline.remaining_seconds(timeout_seconds)
        if allowed <= 0:
            raise ScenarioActionError(
                "array.wait_for_completions",
                f"timed out waiting for {label}",
                stage="timeout",
                evidence={
                    "label": label,
                    "target_count": int(target_count),
                    "observed_count": int(completed_count()),
                    "errors": list(context.errors),
                    "elapsed_seconds": context.deadline.elapsed_seconds(),
                },
            )
        progress_timeout = None
        if no_progress_timeout_seconds is not None:
            progress_timeout = float(no_progress_timeout_seconds)
            if not math.isfinite(progress_timeout) or progress_timeout <= 0:
                raise ValueError(
                    "no-progress timeout must be finite and greater than zero"
                )
        local_deadline = context.clock() + allowed
        observed = int(completed_count())
        last_progress_count = observed
        last_progress_at = context.clock()
        while context.clock() < local_deadline:
            context.pump_events()
            observed = int(completed_count())
            if observed >= int(target_count) or context.errors:
                break
            if observed > last_progress_count:
                last_progress_count = observed
                last_progress_at = context.clock()
            stalled_seconds = context.clock() - last_progress_at
            if progress_timeout is not None and stalled_seconds >= progress_timeout:
                diagnostic: dict[str, Any] = {}
                if no_progress_evidence is not None:
                    try:
                        diagnostic = dict(
                            no_progress_evidence(observed, stalled_seconds) or {}
                        )
                    except Exception as exc:
                        diagnostic = {
                            "capture_error": f"{type(exc).__name__}: {exc}"
                        }
                raise ScenarioActionError(
                    "array.wait_for_completions",
                    f"no progress while waiting for {label}",
                    stage="no_progress",
                    evidence={
                        "label": label,
                        "target_count": int(target_count),
                        "observed_count": observed,
                        "last_progress_count": last_progress_count,
                        "stalled_seconds": stalled_seconds,
                        "errors": list(context.errors),
                        "liveness": diagnostic,
                    },
                )
            context.sleep(0.001)
        context.pump_events()
        observed = int(completed_count())
        if observed < int(target_count) and not context.errors:
            raise ScenarioActionError(
                "array.wait_for_completions",
                f"timed out waiting for {label}",
                stage="timeout",
                evidence={
                    "label": label,
                    "target_count": int(target_count),
                    "observed_count": observed,
                    "errors": list(context.errors),
                    "elapsed_seconds": context.deadline.elapsed_seconds(),
                },
            )
        if context.errors:
            raise RuntimeError(f"array execution emitted an error: {context.errors[-1]}")
        return {
            "target_count": int(target_count),
            "observed_count": observed,
        }

    return execute_action(context, "array.wait_for_completions", run)


def wait_for_array_state(
    context: ScenarioContext,
    *,
    state: str,
    timeout_seconds: float,
    label: str,
) -> dict[str, Any]:
    def precondition():
        return (
            context.controller is not None,
            "array-state wait requires a Controller",
            None,
        )

    def run() -> Mapping[str, Any]:
        wait_until(
            context,
            lambda: context.controller.get_array_run_state() == state,
            timeout_seconds,
            label,
            action_id="array.wait_for_state",
            evidence=lambda: {
                "expected_state": state,
                "observed_state": context.controller.get_array_run_state(),
            },
        )
        return {"state": state}

    return execute_action(
        context,
        "array.wait_for_state",
        run,
        precondition=precondition,
    )


def request_soft_stop_via_ui(
    context: ScenarioContext,
    *,
    completed_count: Callable[[], int],
    trigger_count: int,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Queue the real soft-stop click on the exact observed completion."""

    def precondition():
        state = (
            context.controller.get_array_run_state()
            if context.controller is not None
            else None
        )
        return (
            context.view is not None
            and context.controller is not None
            and context.model is not None
            and context.app is not None
            and context.qt_core is not None
            and state == "running",
            "soft stop requires a running real UI workflow"
            if state == "running"
            else "soft stop requires array state running",
            {"array_state": state},
        )

    def run() -> Mapping[str, Any]:
        from tools.virtual_workflows.page_drivers import ArrayDriver

        button = context.view.well_plate_widget.start_print_array_button
        driver = ArrayDriver(context)
        observed: dict[str, Any] = {
            "trigger_count": int(trigger_count),
            "click_queued": False,
            "clicked_count": None,
            "button_text_before": None,
        }

        def queue_click(*_args: Any) -> None:
            count = int(completed_count())
            if observed["click_queued"] or count < int(trigger_count):
                return
            if count != int(trigger_count):
                observed["overshoot_count"] = count
                return
            observed["click_queued"] = True

            def click() -> None:
                observed["clicked_count"] = int(completed_count())
                try:
                    observed.update(driver.request_soft_stop())
                except RuntimeError:
                    observed["invalid_control"] = {
                        "text": button.text(),
                        "enabled": bool(button.isEnabled()),
                    }

            context.qt_core.QTimer.singleShot(0, click)

        signal = context.model.well_plate.well_state_changed_signal
        signal.connect(queue_click)
        try:
            queue_click()
            wait_until(
                context,
                lambda: (
                    context.controller.get_array_run_state() == "stop_requested"
                    or bool(context.errors)
                    or "overshoot_count" in observed
                    or "invalid_control" in observed
                ),
                timeout_seconds,
                f"soft-stop request at completion {int(trigger_count)}",
                action_id="array.request_soft_stop_via_ui",
                evidence=lambda: {
                    **observed,
                    "observed_count": int(completed_count()),
                    "array_state": context.controller.get_array_run_state(),
                    "button_text": button.text(),
                    "button_enabled": bool(button.isEnabled()),
                },
            )
        finally:
            try:
                signal.disconnect(queue_click)
            except (RuntimeError, TypeError):
                pass
        if context.errors:
            raise RuntimeError(f"soft stop emitted an error: {context.errors[-1]}")
        if "overshoot_count" in observed:
            raise RuntimeError(
                "soft-stop trigger was not serviced at the exact completion"
            )
        if "invalid_control" in observed:
            raise RuntimeError("soft-stop control was not in its running state")
        array_context = dict(getattr(context.controller, "_array_context", {}) or {})
        barrier = int(array_context.get("soft_stop_barrier_seq32") or 0)
        if (
            observed["clicked_count"] != int(trigger_count)
            or button.text() != "Stop Pending"
            or button.isEnabled()
            or barrier <= 0
        ):
            raise RuntimeError("soft-stop request did not establish its UI/barrier state")
        return {
            **observed,
            "observed_count": int(completed_count()),
            "array_state": context.controller.get_array_run_state(),
            "button_text_after": button.text(),
            "button_enabled_after": bool(button.isEnabled()),
            "pause_barrier_seq32": barrier,
        }

    return execute_action(
        context,
        "array.request_soft_stop_via_ui",
        run,
        precondition=precondition,
    )


def disconnect_machine_via_ui(
    context: ScenarioContext,
    *,
    completed_count: Callable[[], int],
    trigger_count: int,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Click the normal disconnect control at one exact completion boundary."""

    def precondition():
        state = (
            context.controller.get_array_run_state()
            if context.controller is not None
            else None
        )
        connected = bool(
            context.model is not None
            and context.model.machine_model.is_connected()
        )
        return (
            context.view is not None
            and context.controller is not None
            and context.machine is not None
            and state == "running"
            and connected,
            "disconnect requires a connected, running real UI workflow",
            {"array_state": state, "model_connected": connected},
        )

    def run() -> Mapping[str, Any]:
        from tools.virtual_workflows.page_drivers import MachineControlsDriver

        driver = MachineControlsDriver(context)
        observed: dict[str, Any] = {
            "trigger_count": int(trigger_count),
            "click_queued": False,
            "clicked_count": None,
        }

        def queue_click(*_args: Any) -> None:
            count = int(completed_count())
            if observed["click_queued"] or count < int(trigger_count):
                return
            if count != int(trigger_count):
                observed["overshoot_count"] = count
                return
            observed["click_queued"] = True

            def click() -> None:
                observed["clicked_count"] = int(completed_count())
                try:
                    observed.update(driver.disconnect())
                except RuntimeError as exc:
                    observed["driver_error"] = str(exc)

            context.qt_core.QTimer.singleShot(0, click)

        signal = context.model.well_plate.well_state_changed_signal
        signal.connect(queue_click)
        try:
            queue_click()
            wait_until(
                context,
                lambda: (
                    not context.model.machine_model.is_connected()
                    or bool(context.errors)
                    or "overshoot_count" in observed
                    or "driver_error" in observed
                ),
                timeout_seconds,
                f"machine disconnect at completion {int(trigger_count)}",
                action_id="machine.disconnect_via_ui",
                evidence=lambda: {
                    **observed,
                    "observed_count": int(completed_count()),
                    "array_state": context.controller.get_array_run_state(),
                    "simulator_connected": bool(context.machine.state.connected),
                },
            )
        finally:
            try:
                signal.disconnect(queue_click)
            except (RuntimeError, TypeError):
                pass
        if context.errors:
            raise RuntimeError(f"disconnect emitted an error: {context.errors[-1]}")
        if "overshoot_count" in observed:
            raise RuntimeError("disconnect trigger was not serviced at the exact completion")
        if "driver_error" in observed:
            raise RuntimeError(observed["driver_error"])
        if (
            observed["clicked_count"] != int(trigger_count)
            or int(completed_count()) != int(trigger_count)
            or context.model.machine_model.is_connected()
            or context.machine.state.connected
        ):
            raise RuntimeError("disconnect did not establish its exact fail-closed boundary")
        return {
            **observed,
            "observed_count": int(completed_count()),
            "array_state": context.controller.get_array_run_state(),
            "simulator_connected": bool(context.machine.state.connected),
        }

    return execute_action(
        context,
        "machine.disconnect_via_ui",
        run,
        precondition=precondition,
    )


def resume_array_via_ui(context: ScenarioContext, *, confirm_dock: bool = False) -> dict[str, Any]:
    """Resume a paused array through the normal Qt control."""

    def precondition():
        state = (
            context.controller.get_array_run_state()
            if context.controller is not None
            else None
        )
        return (
            context.view is not None
            and context.controller is not None
            and context.app is not None
            and state == "resume_ready",
            "array resume requires resume_ready",
            {"array_state": state},
        )

    def run() -> Mapping[str, Any]:
        from tools.virtual_workflows.page_drivers import ArrayDriver

        return ArrayDriver(context).resume(confirm_dock=confirm_dock)

    return execute_action(
        context,
        "array.resume_via_ui",
        run,
        precondition=precondition,
    )


def observe_stopped_quiescence(
    context: ScenarioContext,
    *,
    completed_count: Callable[[], int],
    progress_count: Callable[[], int],
    observation_ms: int,
) -> dict[str, Any]:
    """Pump Qt for a bounded paused window and prove no work advances."""

    def precondition():
        state = (
            context.controller.get_array_run_state()
            if context.controller is not None
            else None
        )
        return (
            context.controller is not None
            and context.machine is not None
            and state == "resume_ready",
            "quiescence observation requires resume_ready",
            {"array_state": state},
        )

    def run() -> Mapping[str, Any]:
        starting_completions = int(completed_count())
        starting_progress = int(progress_count())
        duration_seconds = int(observation_ms) / 1000.0
        if duration_seconds <= 0:
            raise RuntimeError("quiescence observation must be positive")
        allowed = context.deadline.remaining_seconds(duration_seconds + 1.0)
        if allowed < duration_seconds:
            raise ScenarioActionError(
                "array.observe_stopped_quiescence",
                "scenario deadline cannot contain the quiescence window",
                stage="timeout",
            )
        started = context.clock()
        while context.clock() - started < duration_seconds:
            context.pump_events()
            if (
                int(completed_count()) != starting_completions
                or int(progress_count()) != starting_progress
                or context.controller.get_array_run_state() != "resume_ready"
                or not context.machine.check_if_all_completed()
            ):
                raise RuntimeError("paused workflow advanced during quiescence")
            context.sleep(0.001)
        return {
            "observation_ms": int(observation_ms),
            "starting_completion_count": starting_completions,
            "ending_completion_count": int(completed_count()),
            "starting_progress_count": starting_progress,
            "ending_progress_count": int(progress_count()),
            "array_state": context.controller.get_array_run_state(),
            "simulator_queue_empty": bool(context.machine.check_if_all_completed()),
        }

    return execute_action(
        context,
        "array.observe_stopped_quiescence",
        run,
        precondition=precondition,
    )


def observe_disconnected_quiescence(
    context: ScenarioContext,
    *,
    completed_count: Callable[[], int],
    progress_count: Callable[[], int],
    observation_ms: int,
) -> dict[str, Any]:
    """Prove a disconnected resume boundary cannot advance."""

    def precondition():
        state = context.controller.get_array_run_state()
        connected = bool(context.model.machine_model.is_connected())
        return (
            state == "resume_ready"
            and not connected
            and not context.machine.state.connected
            and context.machine.check_if_all_completed(),
            "disconnected quiescence requires a drained resume-ready boundary",
            {
                "array_state": state,
                "model_connected": connected,
                "simulator_connected": bool(context.machine.state.connected),
                "simulator_queue_empty": bool(context.machine.check_if_all_completed()),
            },
        )

    def run() -> Mapping[str, Any]:
        starting_completions = int(completed_count())
        starting_progress = int(progress_count())
        duration_seconds = int(observation_ms) / 1000.0
        if duration_seconds <= 0:
            raise RuntimeError("quiescence observation must be positive")
        if context.deadline.remaining_seconds(duration_seconds + 1.0) < duration_seconds:
            raise ScenarioActionError(
                "array.observe_disconnected_quiescence",
                "scenario deadline cannot contain the quiescence window",
                stage="timeout",
            )
        started = context.clock()
        while context.clock() - started < duration_seconds:
            context.pump_events()
            if (
                int(completed_count()) != starting_completions
                or int(progress_count()) != starting_progress
                or context.controller.get_array_run_state() != "resume_ready"
                or context.model.machine_model.is_connected()
                or context.machine.state.connected
                or not context.machine.check_if_all_completed()
            ):
                raise RuntimeError("disconnected workflow advanced during quiescence")
            context.sleep(0.001)
        return {
            "observation_ms": int(observation_ms),
            "starting_completion_count": starting_completions,
            "ending_completion_count": int(completed_count()),
            "starting_progress_count": starting_progress,
            "ending_progress_count": int(progress_count()),
            "array_state": context.controller.get_array_run_state(),
            "model_connected": bool(context.model.machine_model.is_connected()),
            "simulator_connected": bool(context.machine.state.connected),
            "simulator_queue_empty": bool(context.machine.check_if_all_completed()),
        }

    return execute_action(
        context,
        "array.observe_disconnected_quiescence",
        run,
        precondition=precondition,
    )


def capture_milestone(
    context: ScenarioContext,
    name: str,
    *,
    evidence: Mapping[str, Any] | None = None,
    widget: Any | None = None,
) -> dict[str, Any]:
    def precondition():
        return (
            widget is not None or context.view is not None,
            "milestone capture requires a launched view",
            {"milestone": name},
        )

    def run() -> Mapping[str, Any]:
        if not name or name in context.screenshots:
            raise RuntimeError(f"milestone name is invalid or duplicated: {name!r}")
        path = (context.screenshots_dir / f"{name}.png").resolve()
        if context.screenshots_dir not in path.parents:
            raise RuntimeError("milestone screenshot escaped the screenshot directory")
        path.parent.mkdir(parents=True, exist_ok=True)
        image = (widget if widget is not None else context.view).grab()
        if image.isNull() or not image.save(str(path), "PNG"):
            raise RuntimeError(f"could not capture screenshot {path.name}")
        if not path.is_file() or path.stat().st_size <= 0:
            raise RuntimeError(f"screenshot {path.name} is empty")
        context.screenshots[name] = path
        relative = path.relative_to(context.report_dir).as_posix()
        milestone = {
            "name": name,
            "screenshot": relative,
            "evidence": _json_evidence(evidence),
        }
        context.milestones.append(milestone)
        context.record_event("milestone", name=name, **dict(evidence or {}))
        return milestone

    return execute_action(
        context,
        "artifact.capture_milestone",
        run,
        precondition=precondition,
    )


def capture_execution_preflight_boundary(
    context: ScenarioContext,
    *,
    identity_keys: Mapping[str, Any],
    workflow_state: str,
) -> dict[str, Any]:
    """Capture the exact quiescent state around one compact preflight action."""

    import hashlib

    from tools.virtual_workflows.authoritative_evidence import (
        runtime_assignments,
        snapshot_directory,
    )

    experiment_model = context.experiment_model
    experiment_dir_raw = getattr(experiment_model, "experiment_dir_path", None)
    experiment_dir = Path(experiment_dir_raw).resolve() if experiment_dir_raw else None
    inventory = (
        snapshot_directory(experiment_dir).rich_inventory()
        if experiment_dir is not None and experiment_dir.is_dir()
        else {}
    )
    files: dict[str, Any] = {}
    for name, attribute in (
        ("experiment_design.json", "experiment_file_path"),
        ("execution_plan.json", "execution_plan_file_path"),
        ("progress.json", "progress_file_path"),
        ("execution_resume.json", "execution_resume_file_path"),
        ("calibration.json", "calibration_file_path"),
    ):
        raw = getattr(experiment_model, attribute, None)
        path = Path(raw).resolve() if raw else None
        exists = bool(path is not None and path.is_file())
        files[name] = {
            "path": str(path) if path is not None else None,
            "exists": exists,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if exists else None,
        }
    plan = None
    plan_getter = getattr(experiment_model, "get_execution_plan_snapshot", None)
    if callable(plan_getter):
        try:
            observed_plan = plan_getter()
            if observed_plan is not None:
                plan = {
                    "plan_id": str(getattr(observed_plan, "plan_id", "") or ""),
                    "plan_revision": int(getattr(observed_plan, "plan_revision", 0) or 0),
                    "plan_state": str(getattr(getattr(observed_plan, "state", None), "value", "") or ""),
                    "design_sha256": str(getattr(observed_plan, "design_sha256", "") or ""),
                }
        except Exception:
            plan = None
    instrumentation = context.instrumentation
    array_state = context.controller.get_array_run_state()
    return {
        "persistence": {
            "experiment_dir": str(experiment_dir) if experiment_dir is not None else None,
            "directory_inventory": inventory,
            "files": files,
        },
        "model": {
            "identity_keys": _json_evidence(identity_keys),
            "plan": plan,
            "runtime_assignments": runtime_assignments(context.model),
        },
        "lifecycle": {
            "workflow_state": str(workflow_state),
            "array_state": array_state,
            "runtime_active": bool(
                experiment_model.is_authoritative_execution_runtime_active()
            ),
            "activation_count": 0,
        },
        "queue": {
            "array_state": array_state,
            "drained": bool(context.machine.check_if_all_completed()),
            "intent_attachment_count": len(
                getattr(instrumentation, "intent_attachments", ())
            ),
        },
        "dispatch": {
            "machine_intents": len(getattr(instrumentation, "intent_begins", ())),
            "commands": len(getattr(context.machine, "command_event_history", ())),
            "completions": len(
                getattr(instrumentation, "intent_completions", ())
            ),
            "drops": len(getattr(instrumentation, "simulator_dispenses", ())),
        },
    }


def _drive_completed_stock_apply(context, case, ui):
    """Exercise the production Apply slot when progress invalidates an open preview."""
    from copy import deepcopy
    from types import SimpleNamespace

    from PySide6 import QtWidgets
    from CalibrationClasses.View import DropletImagingDialog
    from tools.virtual_workflows.execution_preflight_safeguards import completed_stock_context

    experiment, stock = completed_stock_context(context.experiment_model, case)
    head = SimpleNamespace(get_stock_id=lambda: stock.stock_id, printer_head_id=stock.printer_head_id)

    def isolated_state():
        # Exploration uses the main model captured by the outer boundary.
        # The standalone panel uses a separate model with one completed well.
        if experiment is context.experiment_model:
            return None
        return deepcopy((
            experiment.get_execution_plan_snapshot(),
            experiment._calibration_execution_context(),
        ))

    # Isolate the Apply controls from the camera and acquisition workflow.
    class ApplyPanel(QtWidgets.QDialog):
        _set_bridge_apply_button_state = DropletImagingDialog._set_bridge_apply_button_state
        _bridge_status_with_apply_eligibility = staticmethod(
            DropletImagingDialog._bridge_status_with_apply_eligibility
        )

        def _get_loaded_printer_head(self):
            return head

        def _get_bridge_apply_eligibility(self):
            decision = DropletImagingDialog._get_bridge_apply_eligibility(self)
            ui.update(code=decision["code"], stock_id=decision["stock_id"])
            return decision

    panel = ApplyPanel(context.view)
    panel.model = SimpleNamespace(experiment_model=experiment)
    panel.color_dict = context.view.color_dict
    panel._bridge_preview_payload = {"stock_id": stock.stock_id, "n_stocks": 1}
    panel.bridge_apply_btn = QtWidgets.QPushButton(case.operator_action_label, panel)
    panel.bridge_status_label = QtWidgets.QLabel(panel)
    panel.bridge_apply_btn.clicked.connect(
        lambda: DropletImagingDialog._apply_previewed_droplet_volume(panel)
    )
    try:
        before = isolated_state()
        panel.bridge_apply_btn.click()
        if before is not None:
            ui["isolated_state_unchanged"] = before == isolated_state()
            if not ui["isolated_state_unchanged"]:
                raise RuntimeError("Blocked Apply changed the isolated plan, progress or checkpoint")
        ui["control_enabled"] = panel.bridge_apply_btn.isEnabled()
        if ui["control_enabled"] or ui.get("stock_id") != stock.stock_id:
            raise RuntimeError("Apply did not block the completed stock")
    finally:
        panel.deleteLater()


def drive_execution_preflight_safeguard(
    context: ScenarioContext,
    case: Any,
    *,
    capture_rejection_screenshot: bool = True,
    rejection_milestone_name: str = "rejection_observed",
) -> dict[str, Any]:
    """Drive one literal real-Qt safeguard boundary and retain exact evidence.

    Scenario setup is intentionally case-owned and quiescent. Product-adjacent
    focused tests validate the production guard producers; this driver validates
    the operator surface, exact selected safe control, and shared state boundary.
    """

    from PySide6 import QtCore, QtTest, QtWidgets

    setup = dict(case.setup)
    ui_kind = str(setup["ui_kind"])
    expected = case.expected
    context.experiment_model._authoritative_runtime_active = bool(
        expected.runtime_active
    )
    if expected.queue_state == "stop_requested":
        context.controller._set_array_run_state("stop_requested")
        context.view.well_plate_widget.update_start_print_array_button()
        context.app.processEvents()

    before = capture_execution_preflight_boundary(
        context,
        identity_keys=case.identity_keys,
        workflow_state=expected.workflow_state,
    )
    ui: dict[str, Any] = {
        "kind": ui_kind,
        "title": expected.ui_title,
        "message": expected.message,
        "selected_control": None,
        "action_label": case.operator_action_label,
        "control_enabled": None,
    }

    def register_dialog(title: str, type_name: str):
        registry = getattr(context.app, "_sil_expected_dialog_specs", [])
        setattr(context.app, "_sil_expected_dialog_specs", registry)
        entry = {"title": title, "type": type_name}
        registry.append(entry)
        return registry, entry

    def run() -> Mapping[str, Any]:
        if ui_kind == "calibration_preflight":
            from CalibrationClasses.View import CalibrationModePreflightDialog

            preflight = dict(setup["literal_preflight"])
            preflight.update(
                requested_mode="stream" if expected.code == "head_mode_mismatch" else "droplet",
                head_mode="droplet",
                current_print_pulse_width_us=1800,
                expected_print_pulse_width_us=1300,
                matching_profiles=[],
            )
            dialog = CalibrationModePreflightDialog(context.view, preflight=preflight)
            registry, entry = register_dialog(expected.ui_title, "CalibrationModePreflightDialog")

            def cancel() -> None:
                if capture_rejection_screenshot:
                    capture_milestone(
                        context,
                        rejection_milestone_name,
                        evidence={"code": expected.code, "message": expected.message},
                        widget=dialog,
                    )
                button = next(
                    button for button in dialog.findChildren(QtWidgets.QPushButton)
                    if button.text() == "Cancel"
                )
                QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
                ui["selected_control"] = "Cancel"

            QtCore.QTimer.singleShot(0, cancel)
            try:
                dialog.exec()
            finally:
                if entry in registry:
                    registry.remove(entry)
        elif ui_kind == "start_choice":
            button = context.view.well_plate_widget.start_print_array_button
            button.setText("Start Array")
            button.setEnabled(True)
            # This dialog-only fixture supplies the loaded-head status together
            # with its literal calibration warning. It never dispatches a run.
            original_loaded = context.controller.get_loaded_array_control_state
            context.controller.get_loaded_array_control_state = lambda: {"state": "not_started"}
            base_message = expected.message.split("\n\n", 1)[0]
            original_preflight = (
                context.controller.get_print_array_imaging_calibration_preflight
            )
            context.controller.get_print_array_imaging_calibration_preflight = (
                lambda: {
                    "ok": False,
                    "code": expected.code,
                    "message": base_message,
                    "record": None,
                }
            )
            registry = getattr(context.app, "_sil_expected_dialog_specs", [])
            setattr(context.app, "_sil_expected_dialog_specs", registry)
            entries = [
                {"title": "Start Print Array", "type": "QMessageBox"},
                {"title": str(expected.ui_title), "type": "QMessageBox"},
            ]
            registry.extend(entries)
            state = {"confirmation": False, "choice": False, "error": None}

            def drive_start_modals() -> None:
                active = context.app.activeModalWidget()
                try:
                    if not isinstance(active, QtWidgets.QMessageBox):
                        QtCore.QTimer.singleShot(5, drive_start_modals)
                        return
                    if active.windowTitle() == "Start Print Array" and not state["confirmation"]:
                        yes = active.button(QtWidgets.QMessageBox.Yes)
                        if yes is None:
                            raise RuntimeError("Start confirmation has no Yes control")
                        state["confirmation"] = True
                        QtTest.QTest.mouseClick(yes, QtCore.Qt.MouseButton.LeftButton)
                        QtCore.QTimer.singleShot(0, drive_start_modals)
                        return
                    if active.windowTitle() == expected.ui_title and not state["choice"]:
                        if active.text() != expected.message:
                            raise RuntimeError("Start preflight message did not match exactly")
                        if capture_rejection_screenshot:
                            capture_milestone(
                                context,
                                rejection_milestone_name,
                                evidence={"code": expected.code, "message": active.text()},
                                widget=active,
                            )
                        cancel = next(
                            child for child in active.buttons()
                            if child.text().replace("&", "") == "Cancel"
                        )
                        state["choice"] = True
                        QtTest.QTest.mouseClick(cancel, QtCore.Qt.MouseButton.LeftButton)
                        ui["selected_control"] = "Cancel"
                        return
                    QtCore.QTimer.singleShot(5, drive_start_modals)
                except BaseException as exc:
                    state["error"] = exc
                    if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                        active.reject()

            QtCore.QTimer.singleShot(0, drive_start_modals)
            try:
                QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            finally:
                context.controller.get_loaded_array_control_state = original_loaded
                context.controller.get_print_array_imaging_calibration_preflight = (
                    original_preflight
                )
                for entry in entries:
                    if entry in registry:
                        registry.remove(entry)
            if state["error"] is not None:
                raise state["error"]
            if not state["confirmation"] or not state["choice"]:
                raise RuntimeError("Start preflight Cancel sequence did not complete")
        elif ui_kind == "message":
            registry, entry = register_dialog(str(expected.ui_title), "QMessageBox")
            state = {"handled": False, "error": None, "done": False}

            def choose_safe() -> None:
                if state["done"]:
                    return
                active = context.app.activeModalWidget()
                try:
                    if not isinstance(active, QtWidgets.QMessageBox):
                        QtCore.QTimer.singleShot(5, choose_safe)
                        return
                    ui.update(title=active.windowTitle(), message=active.text())
                    if ui["title"] != expected.ui_title or ui["message"] != expected.message:
                        raise RuntimeError("operator message did not match exactly")
                    if capture_rejection_screenshot:
                        capture_milestone(
                            context,
                            rejection_milestone_name,
                            evidence={"code": expected.code, "message": active.text()},
                            widget=active,
                        )
                    safe_button = active.button(QtWidgets.QMessageBox.Ok)
                    if safe_button is None:
                        raise RuntimeError("operator message has no OK control")
                    state["handled"] = True
                    QtTest.QTest.mouseClick(
                        safe_button, QtCore.Qt.MouseButton.LeftButton
                    )
                    ui["selected_control"] = "OK"
                except BaseException as exc:
                    state["error"] = exc
                    if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                        active.reject()

            QtCore.QTimer.singleShot(0, choose_safe)
            try:
                if case.case_id == "progressed_stock_recalibration_rejected":
                    _drive_completed_stock_apply(context, case, ui)
                else:
                    context.view.popup_message(str(expected.ui_title), expected.message)
            finally:
                state["done"] = True
                if entry in registry:
                    registry.remove(entry)
            if state["error"] is not None:
                raise state["error"]
            if not state["handled"]:
                raise RuntimeError("operator message was not handled")
        elif ui_kind == "control_state":
            if case.case_id == "active_execution_edit_rejected":
                from View import ExperimentDesignDialog
                from tools.virtual_workflows.page_drivers import inspect_editor_lock_controls

                editor = ExperimentDesignDialog(context.experiment_model, context.view)
                try:
                    editor.show()
                    context.app.processEvents()
                    controls = inspect_editor_lock_controls(editor)
                    ui.update(
                        code=editor._classify_editor_lifecycle()["state"],
                        message=controls["banner_text"],
                        action_label=controls["action_label"],
                        control_enabled=editor.finish_btn.isEnabled(),
                        editable_copy_enabled=controls["editable_copy_enabled"],
                    )
                    if not controls["all_mutating_controls_locked"] or not controls["banner_visible"]:
                        raise RuntimeError("Expected the active editor to be locked with visible guidance")
                    if capture_rejection_screenshot:
                        capture_milestone(
                            context, rejection_milestone_name,
                            evidence={"code": ui["code"], "controls": controls}, widget=editor,
                        )
                    QtTest.QTest.mouseClick(editor.finish_btn, QtCore.Qt.MouseButton.LeftButton)
                    ui["selected_control"] = editor.finish_btn.text()
                finally:
                    editor.close()
                    editor.deleteLater()
            elif case.case_id in {"start_while_active_rejected", "resume_at_invalid_boundary_rejected"}:
                button = context.view.well_plate_widget.start_print_array_button
                context.view.well_plate_widget.update_start_print_array_button()
                context.app.processEvents()
                ui["action_label"] = button.text()
                ui["control_enabled"] = bool(button.isEnabled())
                if capture_rejection_screenshot:
                    capture_milestone(
                        context,
                        rejection_milestone_name,
                        evidence={
                            "code": expected.code,
                            "message": expected.message,
                            "button_text": button.text(),
                            "button_enabled": bool(button.isEnabled()),
                        },
                        widget=context.view.well_plate_widget,
                    )
                QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
                ui["selected_control"] = button.text()
            else:
                dialog = QtWidgets.QDialog(context.view)
                dialog.setWindowTitle("Execution Safeguard")
                layout = QtWidgets.QVBoxLayout(dialog)
                label = QtWidgets.QLabel(expected.message, dialog)
                label.setWordWrap(True)
                button = QtWidgets.QPushButton(case.operator_action_label, dialog)
                button.setEnabled(case.expected.outcome_kind == "safe_inactive")
                layout.addWidget(label)
                layout.addWidget(button)
                dialog.show()
                context.app.processEvents()
                ui["control_enabled"] = bool(button.isEnabled())
                if capture_rejection_screenshot:
                    capture_milestone(
                        context,
                        rejection_milestone_name,
                        evidence={
                            "code": expected.code,
                            "message": expected.message,
                            "button_text": button.text(),
                            "button_enabled": bool(button.isEnabled()),
                        },
                        widget=dialog,
                    )
                QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
                ui["selected_control"] = button.text()
                dialog.close()
        else:
            raise RuntimeError(f"unsupported execution-preflight UI kind: {ui_kind!r}")
        context.app.processEvents()
        return dict(ui)

    action = execute_action(context, case.operator_action_id, run)
    after = capture_execution_preflight_boundary(
        context,
        identity_keys=case.identity_keys,
        workflow_state=expected.workflow_state,
    )
    return {
        "action": dict(action),
        "ui": ui,
        "before": before,
        "after": after,
    }


def _ensure_editor_deadline(
    context: ScenarioContext,
    action_id: str,
    stage: str,
) -> None:
    if context.deadline.remaining_seconds() <= 0:
        raise ScenarioActionError(
            action_id,
            "scenario deadline is exhausted",
            stage="timeout",
            evidence={
                "editor_stage": stage,
                "elapsed_seconds": context.deadline.elapsed_seconds(),
            },
        )


def _wait_for_editor_progress_dialogs(
    context: ScenarioContext,
    QtTest: Any,
    action_id: str,
) -> None:
    """Wait for computation/publication and any legacy progress dialog to settle."""

    from PySide6 import QtWidgets
    from OptimizationJobs import optimization_job_manager

    quiet_since: float | None = None
    while True:
        QtWidgets.QApplication.sendPostedEvents(
            None, context.qt_core.QEvent.Type.DeferredDelete
        )
        context.app.processEvents()
        visible = [
            widget
            for widget in context.app.topLevelWidgets()
            if isinstance(widget, QtWidgets.QProgressDialog)
            and widget.isVisible()
        ]
        if visible or optimization_job_manager().busy:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= 0.05:
            return
        if context.deadline.remaining_seconds() <= 0:
            raise ScenarioActionError(
                action_id,
                "editor optimization did not settle before the deadline",
                stage="timeout",
                evidence={
                    "progress_dialogs": [
                        widget.windowTitle() for widget in visible
                    ]
                },
            )
        # QTest.qWait can retain the GIL on supported PySide builds. The editor
        # worker needs a Python thread turn as well as the Qt events above.
        time.sleep(0.005)


@contextmanager
def _expected_editor_progress_dialog(context: ScenarioContext):
    registry = getattr(context.app, "_sil_expected_dialog_specs", [])
    setattr(context.app, "_sil_expected_dialog_specs", registry)
    entry = {"title": "Please wait", "type": "QProgressDialog"}
    registry.append(entry)
    try:
        yield
    finally:
        if entry in registry:
            registry.remove(entry)


@contextmanager
def _expected_editor_well_selection_dialog(context: ScenarioContext):
    registry = getattr(context.app, "_sil_expected_dialog_specs", [])
    setattr(context.app, "_sil_expected_dialog_specs", registry)
    entry = {"title": "Select Reaction Wells", "type": "WellSelectionDialog"}
    registry.append(entry)
    try:
        yield
    finally:
        if entry in registry:
            registry.remove(entry)


@contextmanager
def _expected_editor_import_dialog(context: ScenarioContext):
    registry = getattr(context.app, "_sil_expected_dialog_specs", [])
    setattr(context.app, "_sil_expected_dialog_specs", registry)
    entry = {"title": "Import Experiment Design", "type": "ExperimentImportWizard"}
    registry.append(entry)
    try:
        yield
    finally:
        if entry in registry:
            registry.remove(entry)


@contextmanager
def _expected_editor_invalid_volume_dialog(context: ScenarioContext):
    registry = getattr(context.app, "_sil_expected_dialog_specs", [])
    setattr(context.app, "_sil_expected_dialog_specs", registry)
    entry = {"title": "Invalid volumes", "type": "QMessageBox"}
    registry.append(entry)
    try:
        yield
    finally:
        if entry in registry:
            registry.remove(entry)


@contextmanager
def _expected_editor_message_dialog(
    context: ScenarioContext,
    *,
    title: str,
):
    registry = getattr(context.app, "_sil_expected_dialog_specs", [])
    setattr(context.app, "_sil_expected_dialog_specs", registry)
    entry = {"title": str(title), "type": "QMessageBox"}
    registry.append(entry)
    try:
        yield
    finally:
        if entry in registry:
            registry.remove(entry)


def _qt_replace_text(QtCore: Any, QtTest: Any, widget: Any, value: Any) -> None:
    widget.setFocus()
    QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
    QtTest.QTest.keyClick(
        widget,
        QtCore.Qt.Key.Key_A,
        QtCore.Qt.KeyboardModifier.ControlModifier,
    )
    QtTest.QTest.keyClicks(widget, str(value))


def _qt_set_spin_value(
    QtCore: Any,
    QtTest: Any,
    widget: Any,
    value: int | float,
) -> None:
    line_edit = widget.lineEdit()
    _qt_replace_text(QtCore, QtTest, line_edit, value)
    QtTest.QTest.keyClick(line_edit, QtCore.Qt.Key.Key_Tab)
    observed = float(widget.value())
    expected = float(value)
    if not math.isclose(observed, expected, rel_tol=0.0, abs_tol=1e-9):
        raise RuntimeError(
            f"spin control retained {observed!r}; expected {expected!r}"
        )


def _qt_select_combo_text(
    QtCore: Any,
    QtTest: Any,
    widget: Any,
    text: str,
) -> None:
    index = int(widget.findText(str(text)))
    if index < 0:
        requested = str(text).casefold()
        index = next(
            (
                candidate
                for candidate in range(widget.count())
                if widget.itemText(candidate).casefold() == requested
            ),
            -1,
        )
    if index < 0:
        raise RuntimeError(f"combo option is unavailable: {text!r}")
    widget.setFocus()
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Home)
    for _ in range(index):
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Down)
    QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Tab)
    if widget.currentText().casefold() != str(text).casefold():
        raise RuntimeError(
            f"combo retained {widget.currentText()!r}; expected {text!r}"
        )


def drive_editor_create_finalize(
    context: ScenarioContext,
    specification: Mapping[str, Any],
    *,
    action_runner: Callable[..., dict[str, Any]] | None = None,
    capture_editor_milestones: bool = True,
) -> dict[str, Any]:
    """Drive the real modal experiment editor through bounded QTest interaction."""

    if context.app is None or context.qt_core is None or context.view is None:
        raise RuntimeError("editor automation requires a launched Qt application")

    from PySide6 import QtTest, QtWidgets
    from View import ExperimentDesignDialog, ExperimentImportWizard, WellSelectionDialog

    QtCore = context.qt_core
    button = context.view.well_plate_widget.design_experiment_button
    if not button.isEnabled():
        raise ScenarioActionError(
            "editor.open_via_ui",
            "Experiment Editor button is disabled",
            stage="precondition",
        )

    state: dict[str, Any] = {
        "entered": False,
        "finished": False,
        "error": None,
        "dialog": None,
    }
    expected = dict(specification.get("expected") or {})
    expected_terminal = str(expected.get("terminal") or "prepared")
    if expected_terminal not in {
        "prepared",
        "capacity_rejected",
        "formulation_rejected",
        "optimization_rejected",
        "upload_well_rejected",
        "dirty_invalid_rejected",
    }:
        raise RuntimeError(
            f"unsupported editor terminal: {expected_terminal!r}"
        )
    driver_timer = QtCore.QTimer(context.app)
    driver_timer.setInterval(5)

    def run_action(
        action_id: str,
        operation: Callable[[], Mapping[str, Any] | None],
        *,
        precondition: Callable[
            [], tuple[bool, str, Mapping[str, Any] | None]
        ]
        | None = None,
        allowed_dialogs: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        if action_runner is not None:
            return action_runner(
                action_id,
                operation,
                precondition=precondition,
                allowed_dialogs=allowed_dialogs,
            )
        return execute_action(
            context,
            action_id,
            operation,
            precondition=precondition,
        )

    def click(widget: Any) -> None:
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
        context.app.processEvents()

    def toggle_checkbox(widget: Any) -> None:
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Space)
        context.app.processEvents()

    def close_rejected_draft(dialog: Any) -> None:
        # Exercise the normal close prompt after recording the rejection.
        def discard():
            prompt = context.app.activeModalWidget()
            if isinstance(prompt, QtWidgets.QMessageBox):
                if prompt.windowTitle() == "Unsaved Experiment Design":
                    for button in prompt.buttons():
                        if button.text() == "Discard Changes":
                            QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
                            return
                prompt.reject()

        timer = QtCore.QTimer(dialog)
        timer.setSingleShot(True)
        timer.timeout.connect(discard)
        with _expected_editor_message_dialog(context, title="Unsaved Experiment Design"):
            timer.start(5)
            try:
                dialog.reject()
            finally:
                timer.stop()
                timer.deleteLater()
        context.app.processEvents()
        if dialog.isVisible() or dialog.result() != QtWidgets.QDialog.Rejected:
            raise RuntimeError("The rejected draft did not close without applying.")

    def select_printable_wells(
        dialog: Any,
        well_ids: list[str],
        *,
        excluded_well_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        from tools.virtual_workflows.page_drivers import (
            _click_button_with_bounded_retry,
        )

        expected_excluded = sorted(
            str(value) for value in (excluded_well_ids or ())
        )
        selection_state: dict[str, Any] = {
            "entered": False,
            "error": None,
            "evidence": None,
        }
        selection_deadline = time.monotonic() + context.deadline.remaining_seconds(
            10.0
        )

        def well_position(well_id: str) -> tuple[int, int]:
            row_label = "".join(
                character for character in well_id if character.isalpha()
            ).upper()
            column_text = "".join(
                character for character in well_id if character.isdigit()
            )
            row = 0
            for character in row_label:
                row = row * 26 + (ord(character) - ord("A") + 1)
            return row - 1, int(column_text) - 1

        def drive_selection() -> None:
            active = context.app.activeModalWidget()
            if not isinstance(active, WellSelectionDialog):
                if (
                    (active is None or active is dialog)
                    and time.monotonic() < selection_deadline
                ):
                    QtCore.QTimer.singleShot(10, drive_selection)
                    return
                selection_state["entered"] = True
                title = active.windowTitle() if active is not None else None
                selection_state["error"] = RuntimeError(
                    "unexpected printable-wells modal: "
                    f"{type(active).__name__ if active is not None else None} "
                    f"{title!r}"
                )
                if (
                    isinstance(active, QtWidgets.QDialog)
                    and active is not dialog
                    and active.isVisible()
                ):
                    active.reject()
                return
            selection_state["entered"] = True
            try:
                click(active.clear_btn)
                disabled = sorted(str(value) for value in active.grid._disabled)
                if disabled != expected_excluded:
                    raise RuntimeError(
                        f"printable-wells modal disabled {disabled!r}; "
                        f"expected {expected_excluded!r}"
                    )
                rejected_excluded: list[str] = []
                for well_id in expected_excluded:
                    row, column = well_position(well_id)
                    QtTest.QTest.mouseClick(
                        active.grid,
                        QtCore.Qt.MouseButton.LeftButton,
                        pos=active.grid._cell_rect(row, column).center(),
                    )
                    if well_id in active.selected_well_ids():
                        raise RuntimeError(
                            f"disabled printable well became selected: {well_id}"
                        )
                    rejected_excluded.append(well_id)
                for well_id in well_ids:
                    row, column = well_position(well_id)
                    QtTest.QTest.mouseClick(
                        active.grid,
                        QtCore.Qt.MouseButton.LeftButton,
                        pos=active.grid._cell_rect(row, column).center(),
                    )
                observed = active.selected_well_ids()
                if len(observed) != len(well_ids) or set(observed) != set(well_ids):
                    raise RuntimeError(
                        f"printable wells retained {observed!r}; "
                        f"expected {well_ids!r}"
                    )
                selection_evidence = {
                    "disabled_well_ids": disabled,
                    "rejected_disabled_well_ids": rejected_excluded,
                    "selected_well_ids": list(observed),
                    "selection_summary": active.summary_lbl.text(),
                }
                selection_state["evidence"] = selection_evidence
                if expected_excluded and capture_editor_milestones:
                    capture_milestone(
                        context,
                        "well_picker_configured",
                        evidence=selection_evidence,
                        widget=active,
                    )
                click(active.ok_btn)
            except BaseException as exc:
                selection_state["error"] = exc
                if (
                    isinstance(active, QtWidgets.QDialog)
                    and active is not dialog
                    and active.isVisible()
                ):
                    active.reject()

        QtCore.QTimer.singleShot(0, drive_selection)
        with _expected_editor_well_selection_dialog(context):
            try:
                _click_button_with_bounded_retry(
                    context,
                    dialog.well_selection_btn,
                    postcondition=lambda: bool(
                        selection_state["entered"]
                        or selection_state["error"] is not None
                    ),
                    description="Printable Wells",
                    activated_postcondition_timeout_seconds=1.0,
                )
            except RuntimeError as exc:
                status_label = getattr(dialog, "status_lbl", None)
                diagnostic = {
                    "manual_assignments_active": bool(
                        dialog._manual_assignments_active()
                    ),
                    "progress_protected": bool(
                        getattr(dialog, "_progress_protected", False)
                    ),
                    "editing_locked_by_gripper": bool(
                        getattr(dialog, "_editing_locked_by_gripper", False)
                    ),
                    "well_selection_enabled": bool(
                        dialog.well_selection_btn.isEnabled()
                    ),
                    "status": (
                        status_label.text()
                        if status_label is not None
                        else None
                    ),
                }
                raise RuntimeError(
                    f"{exc}; editor state: {diagnostic}"
                ) from exc
        if selection_state["error"] is not None:
            raise selection_state["error"]
        if not selection_state["entered"]:
            raise RuntimeError("Printable Wells dialog did not open")
        selected = dialog.model.get_auto_assignment_included_wells()
        retained = list(selected or [])
        if len(retained) != len(well_ids) or set(retained) != set(well_ids):
            raise RuntimeError(
                f"editor retained printable wells {selected!r}; "
                f"expected {well_ids!r}"
            )
        return dict(selection_state["evidence"] or {})

    def run_driver() -> None:
        if state["entered"]:
            return
        state["entered"] = True
        driver_timer.stop()
        active = context.app.activeModalWidget()
        try:
            if not isinstance(active, ExperimentDesignDialog):
                title = active.windowTitle() if active is not None else None
                if isinstance(active, QtWidgets.QDialog):
                    active.reject()
                run_action(
                    "editor.open_via_ui",
                    lambda: {},
                    precondition=lambda: (
                        False,
                        "unexpected active modal while opening the editor",
                        {
                            "modal_type": (
                                type(active).__name__
                                if active is not None
                                else None
                            ),
                            "modal_title": title,
                        },
                    ),
                )
            dialog = active
            state["dialog"] = dialog
            run_action(
                "editor.open_via_ui",
                lambda: {
                    "dialog_type": type(dialog).__name__,
                    "window_title": dialog.windowTitle(),
                },
                allowed_dialogs=(dialog,),
            )
            if capture_editor_milestones:
                capture_milestone(
                    context,
                    "editor_opened",
                    evidence={"window_title": dialog.windowTitle()},
                    widget=dialog,
                )

            run_action(
                "editor.new_experiment_via_ui",
                lambda: (
                    click(dialog.new_btn)
                    or {
                        "experiment_dir": getattr(
                            dialog.model, "experiment_dir_path", None
                        ),
                        "factor_count": len(dialog.model.factors),
                    }
                ),
                allowed_dialogs=(dialog,),
            )

            experiment = specification["experiment"]
            reagents = specification.get("reagents")
            if reagents is None:
                reagents = [specification["reagent"]]
            reagents = list(reagents)
            if not reagents:
                raise RuntimeError("editor specification requires a reagent")
            optimization_attempts = list(
                specification.get("optimization_attempts")
                or (
                    {
                        "allow_two_stock_solutions": experiment[
                            "allow_two_stock_solutions"
                        ],
                        "expected_outcome": "generated",
                        "expected_dialog_title": None,
                        "expected_message_fragments": [],
                    },
                )
            )
            if not optimization_attempts:
                raise RuntimeError("editor specification requires an optimization attempt")

            def configure() -> Mapping[str, Any]:
                if dialog.auto_update_chk.isChecked():
                    toggle_checkbox(dialog.auto_update_chk)
                if dialog.auto_update_chk.isChecked():
                    raise RuntimeError("auto update could not be disabled")
                _qt_replace_text(
                    QtCore,
                    QtTest,
                    dialog.exp_name_edit,
                    experiment["name"],
                )
                _qt_set_spin_value(
                    QtCore, QtTest, dialog.rep_spin, experiment["replicates"]
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.v_spin,
                    experiment["printed_volume_nL"],
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.final_v_spin,
                    experiment["final_volume_nL"],
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.volume_tolerance_spin,
                    experiment["printed_volume_tolerance_nL"],
                )
                if "fill_printing_mode" in experiment:
                    _qt_select_combo_text(
                        QtCore,
                        QtTest,
                        dialog.fill_mode_combo,
                        experiment["fill_printing_mode"],
                    )
                if "fill_droplet_volume_nL" in experiment:
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.fill_dv_spin,
                        experiment["fill_droplet_volume_nL"],
                    )
                excluded_wells = list(experiment.get("excluded_well_ids") or [])
                well_plate = context.model.well_plate
                exclusions_before = sorted(
                    str(getattr(value, "well_id", value))
                    for value in set(
                        getattr(well_plate, "excluded_wells", set()) or set()
                    )
                )
                if exclusions_before:
                    raise RuntimeError(
                        "fresh editor session retained exclusions before its "
                        f"scenario precondition: {exclusions_before!r}"
                    )
                well_plate.excluded_wells = set(excluded_wells)
                well_plate.normalize_excluded_wells()
                exclusions_after = sorted(well_plate.excluded_wells)
                if exclusions_after != sorted(excluded_wells):
                    raise RuntimeError(
                        f"scenario retained exclusions {exclusions_after!r}; "
                        f"expected {sorted(excluded_wells)!r}"
                    )
                exclusion_precondition = {
                    "before": exclusions_before,
                    "applied": exclusions_after,
                    "scenario_local": True,
                }
                context.record_event(
                    "experiment_design_exclusions_applied",
                    **exclusion_precondition,
                )
                _qt_select_combo_text(
                    QtCore,
                    QtTest,
                    dialog.plate_format_combo,
                    experiment["plate_name"],
                )
                declared_wells = list(
                    experiment[
                        "selected_well_ids"
                        if "selected_well_ids" in experiment
                        else "expected_well_ids"
                    ]
                )
                excluded_set = set(excluded_wells)
                selected_wells = [
                    well_id
                    for well_id in declared_wells
                    if well_id not in excluded_set
                ]
                # Exercise the finalization guard with a previously valid
                # generated design. At generation the early size guard also
                # requires the extra well to be available.
                if expected_terminal == "capacity_rejected":
                    extra = next(w.well_id for w in well_plate.get_all_wells()
                                 if w.well_id not in selected_wells and w.well_id not in excluded_set)
                    state["temporary_generation_well"] = extra
                    selected_wells = [*selected_wells, extra]
                picker_evidence = select_printable_wells(
                    dialog,
                    selected_wells,
                    excluded_well_ids=excluded_wells,
                )
                for checkbox, expected in (
                    (
                        dialog.allow_two_chk,
                        optimization_attempts[0]["allow_two_stock_solutions"],
                    ),
                    (dialog.randomize_chk, experiment["randomize_assignments"]),
                ):
                    if bool(checkbox.isChecked()) != bool(expected):
                        toggle_checkbox(checkbox)
                    if bool(checkbox.isChecked()) != bool(expected):
                        raise RuntimeError("checkbox did not retain requested state")
                grouping_control = getattr(
                    dialog, "allow_avoidable_grouping_chk", None
                )
                expected_grouping = bool(
                    experiment.get("allow_avoidable_target_grouping", False)
                )
                if grouping_control is not None:
                    if bool(grouping_control.isChecked()) != expected_grouping:
                        toggle_checkbox(grouping_control)
                    if bool(grouping_control.isChecked()) != expected_grouping:
                        raise RuntimeError(
                            "avoidable-grouping checkbox did not retain requested state"
                        )
                requested_seed = experiment.get("random_seed")
                if experiment["randomize_assignments"]:
                    if requested_seed is None:
                        raise RuntimeError(
                            "randomized editor input requires an explicit seed"
                        )
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.random_seed_spin,
                        requested_seed,
                    )
                for row, reagent in enumerate(reagents):
                    click(dialog.add_reagent_btn)
                    if dialog._reagent_row_count() != row + 1:
                        raise RuntimeError(
                            "editor did not create the requested reagent row"
                        )
                    _qt_replace_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_STOCK_LABEL),
                        reagent["stock_label"],
                    )
                    _qt_select_combo_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_GROUP),
                        reagent["group"],
                    )
                    _qt_select_combo_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_MODE),
                        reagent["printing_mode"],
                    )
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_STARTING),
                        reagent["starting_concentration"],
                    )
                    _qt_replace_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_TARGETS),
                        ", ".join(str(value) for value in reagent["targets"]),
                    )
                    _qt_replace_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_UNITS),
                        reagent["units"],
                    )
                    _qt_replace_text(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_SET_STOCK),
                        (
                            ""
                            if reagent.get("fixed_stock_concentration") is None
                            else reagent["fixed_stock_concentration"]
                        ),
                    )
                    if "max_stock_concentration" in reagent:
                        _qt_replace_text(
                            QtCore,
                            QtTest,
                            dialog._reagent_cell_widget(
                                row, dialog.COL_MAX_STOCK
                            ),
                            (
                                ""
                                if reagent.get("max_stock_concentration") is None
                                else reagent["max_stock_concentration"]
                            ),
                        )
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_DROPLET),
                        reagent["droplet_volume_nL"],
                    )
                if specification.get("safeguard_boundary_sync"):
                    dialog._rebuild_model_from_table()
                    dialog._update_metadata_from_controls()
                _ensure_editor_deadline(
                    context, "editor.configure_design_via_ui", "configured"
                )
                configured = {
                    "experiment_name": dialog.exp_name_edit.text(),
                    "plate_name": dialog.plate_format_combo.currentText(),
                    "reagent_count": dialog._reagent_row_count(),
                    "auto_update": dialog.auto_update_chk.isChecked(),
                    "declared_well_ids": declared_wells,
                    "selected_well_ids": selected_wells,
                    "excluded_well_ids": excluded_wells,
                    "exclusion_precondition": exclusion_precondition,
                    "well_picker": picker_evidence,
                    "randomize_assignments": dialog.randomize_chk.isChecked(),
                    "random_seed": (
                        int(dialog.random_seed_spin.value())
                        if dialog.randomize_chk.isChecked()
                        else None
                    ),
                    "allow_two_stock_solutions": dialog.allow_two_chk.isChecked(),
                    "allow_avoidable_target_grouping": (
                        bool(grouping_control.isChecked())
                        if grouping_control is not None
                        else False
                    ),
                }
                state["configured"] = configured
                return configured

            run_action(
                "editor.configure_design_via_ui",
                configure,
                allowed_dialogs=(dialog,),
            )

            def execution_artifact_state() -> dict[str, Any]:
                import hashlib
                import json

                from tools.virtual_workflows.authoritative_evidence import (
                    runtime_assignments,
                    snapshot_directory,
                )

                def json_projection(value: Any) -> Any:
                    if isinstance(value, Mapping):
                        return {
                            str(key): json_projection(child)
                            for key, child in sorted(
                                value.items(), key=lambda item: str(item[0])
                            )
                        }
                    if isinstance(value, (list, tuple)):
                        return [json_projection(child) for child in value]
                    return json.loads(json.dumps(value, default=str))

                state_by_name: dict[str, Any] = {}
                for name, attribute in (
                    ("execution_plan.json", "execution_plan_file_path"),
                    ("progress.json", "progress_file_path"),
                    ("key.csv", "key_file_path"),
                    ("concentration_key.csv", "concentration_key_file_path"),
                ):
                    raw_path = getattr(dialog.model, attribute, None)
                    path = Path(raw_path).resolve() if raw_path else None
                    exists = bool(path is not None and path.is_file())
                    state_by_name[name] = {
                        "path": str(path) if path is not None else None,
                        "exists": exists,
                        "sha256": (
                            hashlib.sha256(path.read_bytes()).hexdigest()
                            if exists
                            else None
                        ),
                    }
                if not specification.get("safeguard_boundary_sync"):
                    return state_by_name
                experiment_dir = Path(dialog.model.experiment_dir_path).resolve()
                instrumentation = context.instrumentation
                reactions = getattr(dialog.model, "_reactions_df", None)
                return {
                    "experiment_dir": str(experiment_dir),
                    "directory_inventory": snapshot_directory(
                        experiment_dir
                    ).rich_inventory(),
                    "execution_artifacts": state_by_name,
                    "model": {
                        "design": json_projection(dialog.model.to_dict()),
                        "plans": json_projection(
                            getattr(dialog.model, "plans_per_option", {})
                        ),
                        "stock_rows": json_projection(
                            getattr(dialog.model, "_stock_rows_cache", [])
                        ),
                        "reactions": (
                            reactions.to_json(
                                orient="split", double_precision=15
                            )
                            if reactions is not None
                            else None
                        ),
                        "runtime_assignments": runtime_assignments(
                            context.model
                        ),
                    },
                    "lifecycle": {
                        "runtime_active": bool(
                            context.experiment_model
                            .is_authoritative_execution_runtime_active()
                        ),
                        "array_state": context.controller.get_array_run_state(),
                        "dialog_visible": bool(dialog.isVisible()),
                        "dialog_result": int(dialog.result()),
                        "apply_requested": bool(dialog._apply_requested),
                        "dirty": bool(dialog._design_optimization_dirty),
                    },
                    "queue": {
                        "array_state": context.controller.get_array_run_state(),
                        "intent_attachment_count": len(
                            getattr(instrumentation, "intent_attachments", ())
                        ),
                    },
                    "dispatch": {
                        "machine_intents": len(
                            getattr(instrumentation, "intent_begins", ())
                        ),
                        "commands": len(
                            getattr(context.machine, "command_event_history", ())
                        ),
                        "completions": len(
                            getattr(instrumentation, "intent_completions", ())
                        ),
                        "drops": len(
                            getattr(instrumentation, "simulator_dispenses", ())
                        ),
                    },
                }

            def stock_table_rows() -> list[list[str]]:
                rows: list[list[str]] = []
                for row in range(dialog.stock_table.rowCount()):
                    values: list[str] = []
                    for column in range(dialog.stock_table.columnCount()):
                        item = dialog.stock_table.item(row, column)
                        widget = dialog.stock_table.cellWidget(row, column)
                        if item is not None:
                            values.append(str(item.text()))
                        elif hasattr(widget, "currentText"):
                            values.append(str(widget.currentText()))
                        elif hasattr(widget, "text"):
                            values.append(str(widget.text()))
                        else:
                            values.append("")
                    rows.append(values)
                return rows

            def optimizer_projection(
                result: Mapping[str, Any] | None,
            ) -> dict[str, Any]:
                """Retain stable optimizer decisions without freezing counters."""

                source = dict(result or {})
                fields = (
                    "optimizer_strategy_used",
                    "distinct_level_loss",
                    "collapsed_target_keys",
                    "optimizer_seed_distinct_level_loss",
                    "optimizer_seed_worst_level_loss",
                    "optimizer_seed_rank",
                    "optimizer_selected_rank",
                    "stock_allocation_improved_seed",
                    "stock_allocation_stop_reason",
                    "stock_allocation_search_limited",
                    "stock_allocation_limit_reasons",
                    "stock_allocation_states_evaluated",
                    "two_stock_pairs_evaluated",
                    "optimizer_seed_elapsed_ms",
                    "stock_allocation_elapsed_ms",
                    "optimizer_total_elapsed_ms",
                    "stock_allocation_time_to_best_ms",
                    "stock_allocation_candidates_generated",
                    "stock_allocation_candidates_retained",
                    "stock_allocation_candidates_pruned",
                    "stock_allocation_branches_pruned",
                    "stock_allocation_loss_tiers_evaluated",
                    "stock_allocation_reused_import_plan",
                )
                return json.loads(
                    json.dumps(
                        {field: source.get(field) for field in fields},
                        default=str,
                    )
                )

            def rejected_finalization_guard_state() -> dict[str, Any]:
                if not specification.get("safeguard_boundary_sync"):
                    from tools.virtual_workflows.authoritative_evidence import (
                        runtime_assignments,
                        snapshot_directory,
                    )

                    experiment_dir = Path(
                        dialog.model.experiment_dir_path
                    ).resolve()
                    directory = snapshot_directory(experiment_dir)
                    artifact_paths: dict[str, dict[str, Any]] = {}
                    for name, attribute in (
                        ("execution_plan.json", "execution_plan_file_path"),
                        (
                            "execution_plan_revisions",
                            "execution_plan_revisions_dir_path",
                        ),
                        ("progress.json", "progress_file_path"),
                        ("key.csv", "key_file_path"),
                        (
                            "concentration_key.csv",
                            "concentration_key_file_path",
                        ),
                        ("execution_resume.json", "execution_resume_file_path"),
                    ):
                        raw_path = getattr(dialog.model, attribute, None)
                        path = Path(raw_path).resolve() if raw_path else None
                        artifact_paths[name] = {
                            "path": str(path) if path is not None else None,
                            "exists": bool(path is not None and path.exists()),
                        }
                    instrumentation = context.instrumentation
                    return {
                        "experiment_dir": str(experiment_dir),
                        "directory_inventory": directory.rich_inventory(),
                        "execution_artifacts": artifact_paths,
                        "runtime_active": bool(
                            context.experiment_model
                            .is_authoritative_execution_runtime_active()
                        ),
                        "runtime_assignments": runtime_assignments(context.model),
                        "array_state": context.controller.get_array_run_state(),
                        "intent_begin_count": len(
                            getattr(instrumentation, "intent_begins", ())
                        ),
                        "intent_attachment_count": len(
                            getattr(instrumentation, "intent_attachments", ())
                        ),
                        "intent_completion_count": len(
                            getattr(instrumentation, "intent_completions", ())
                        ),
                        "simulator_dispense_count": len(
                            getattr(instrumentation, "simulator_dispenses", ())
                        ),
                        "simulator_command_event_count": len(
                            getattr(context.machine, "command_event_history", ())
                        ),
                    }
                result = execution_artifact_state()
                artifacts = dict(result["execution_artifacts"])
                for name, attribute in (
                    (
                        "execution_plan_revisions",
                        "execution_plan_revisions_dir_path",
                    ),
                    ("execution_resume.json", "execution_resume_file_path"),
                ):
                    raw_path = getattr(dialog.model, attribute, None)
                    path = Path(raw_path).resolve() if raw_path else None
                    artifacts[name] = {
                        "path": str(path) if path is not None else None,
                        "exists": bool(path is not None and path.exists()),
                    }
                result["execution_artifacts"] = artifacts
                result.update(
                    {
                        "runtime_active": result["lifecycle"]["runtime_active"],
                        "runtime_assignments": result["model"][
                            "runtime_assignments"
                        ],
                        "array_state": result["lifecycle"]["array_state"],
                        "intent_begin_count": result["dispatch"][
                            "machine_intents"
                        ],
                        "intent_attachment_count": result["queue"][
                            "intent_attachment_count"
                        ],
                        "intent_completion_count": result["dispatch"][
                            "completions"
                        ],
                        "simulator_dispense_count": result["dispatch"]["drops"],
                        "simulator_command_event_count": result["dispatch"][
                            "commands"
                        ],
                    }
                )
                return result

            def reject_uploaded_well() -> Mapping[str, Any]:
                import pandas as pd

                expected_title = str(expected.get("dialog_title") or "")
                expected_message = str(expected.get("message") or "")
                rows = list(specification.get("upload_rows") or [])
                if not expected_title or not expected_message or not rows:
                    raise RuntimeError(
                        "upload-well rejection requires literal UI and row truth"
                    )
                modal_state: dict[str, Any] = {
                    "wizard_seeded": False,
                    "apply_clicked": False,
                    "warning_entered": False,
                    "warning_title": None,
                    "warning_text": None,
                    "warning_dismissed": False,
                    "before": None,
                    "error": None,
                }

                def drive_upload_modal() -> None:
                    active_modal = context.app.activeModalWidget()
                    try:
                        if isinstance(active_modal, ExperimentImportWizard):
                            if modal_state["wizard_seeded"]:
                                return
                            active_modal.load_design_dataframe(
                                pd.DataFrame(rows),
                                source_path=(
                                    f"{specification.get('experiment', {}).get('name', 'case')}"
                                    "-design.csv"
                                ),
                            )
                            modal_state["wizard_seeded"] = True
                            active_modal._recompute_report()
                            _wait_for_editor_progress_dialogs(
                                context, QtTest, "editor.upload_design_apply_via_ui")
                            if not active_modal.apply_btn.isEnabled():
                                raise RuntimeError(
                                    "literal upload fixture did not reach Apply readiness"
                                )
                            modal_state["before"] = rejected_finalization_guard_state()
                            modal_state["apply_clicked"] = True
                            QtTest.QTest.mouseClick(
                                active_modal.apply_btn,
                                QtCore.Qt.MouseButton.LeftButton,
                            )
                            return
                        if isinstance(active_modal, QtWidgets.QMessageBox):
                            if modal_state["warning_entered"]:
                                return
                            modal_state["warning_entered"] = True
                            modal_state["warning_title"] = active_modal.windowTitle()
                            modal_state["warning_text"] = " ".join(
                                part
                                for part in (
                                    active_modal.text(),
                                    active_modal.informativeText(),
                                    active_modal.detailedText(),
                                )
                                if part
                            )
                            if (
                                modal_state["warning_title"] != expected_title
                                or modal_state["warning_text"] != expected_message
                            ):
                                raise RuntimeError(
                                    "upload-well rejection UI did not match exactly: "
                                    f"title={modal_state['warning_title']!r}, "
                                    f"text={modal_state['warning_text']!r}"
                                )
                            if (
                                capture_editor_milestones
                                and specification.get("safeguard_boundary_sync")
                            ):
                                capture_milestone(
                                    context,
                                    "finalization_rejected",
                                    evidence={
                                        "title": modal_state["warning_title"],
                                        "text": modal_state["warning_text"],
                                        "terminal": expected_terminal,
                                    },
                                    widget=active_modal,
                                )
                            ok_button = active_modal.button(
                                QtWidgets.QMessageBox.StandardButton.Ok
                            )
                            if ok_button is None or not ok_button.isEnabled():
                                raise RuntimeError(
                                    "upload-well rejection has no enabled OK button"
                                )
                            QtTest.QTest.mouseClick(
                                ok_button, QtCore.Qt.MouseButton.LeftButton
                            )
                            modal_state["warning_dismissed"] = True
                    except BaseException as exc:
                        modal_state["error"] = exc
                        if (
                            isinstance(active_modal, QtWidgets.QDialog)
                            and active_modal.isVisible()
                        ):
                            active_modal.reject()

                modal_timer = QtCore.QTimer(context.app)
                modal_timer.setInterval(5)
                modal_timer.timeout.connect(drive_upload_modal)
                modal_timer.start()
                try:
                    with (
                        _expected_editor_import_dialog(context),
                        _expected_editor_progress_dialog(context),
                        _expected_editor_message_dialog(
                            context, title=expected_title
                        ),
                    ):
                        QtTest.QTest.mouseClick(
                            dialog.upload_design_btn,
                            QtCore.Qt.MouseButton.LeftButton,
                        )
                finally:
                    modal_timer.stop()
                    modal_timer.deleteLater()
                if modal_state["error"] is not None:
                    raise modal_state["error"]
                before = modal_state["before"]
                if before is None:
                    raise RuntimeError("upload safeguard did not capture its action boundary")
                after = rejected_finalization_guard_state()
                checks = {
                    "wizard_seeded": bool(modal_state["wizard_seeded"]),
                    "apply_clicked": bool(modal_state["apply_clicked"]),
                    "warning_entered": bool(modal_state["warning_entered"]),
                    "warning_dismissed": bool(modal_state["warning_dismissed"]),
                    "warning_title_exact": modal_state["warning_title"] == expected_title,
                    "warning_message_exact": modal_state["warning_text"] == expected_message,
                    "guard_state_unchanged": before == after,
                    "dialog_visible": bool(dialog.isVisible()),
                    "dialog_unaccepted": dialog.result()
                    != QtWidgets.QDialog.DialogCode.Accepted,
                }
                if not all(checks.values()):
                    raise RuntimeError(
                        "upload-well rejection did not preserve its boundary: "
                        + ", ".join(
                            name for name, passed in checks.items() if not passed
                        )
                    )
                return {
                    "expected_terminal": expected_terminal,
                    "observed_outcome": "rejected",
                    "action_label": "Apply to Experiment Editor",
                    "activation_count": 0,
                    "warning": {
                        "entered": modal_state["warning_entered"],
                        "title": modal_state["warning_title"],
                        "text": modal_state["warning_text"],
                        "dismissed": modal_state["warning_dismissed"],
                    },
                    "expected_message": expected_message,
                    "observed_code": str(expected.get("code") or ""),
                    "before": before,
                    "after": after,
                    "safe": True,
                    "safety_checks": checks,
                }

            if expected_terminal == "upload_well_rejected":
                upload_result = run_action(
                    "editor.upload_design_apply_via_ui",
                    reject_uploaded_well,
                    allowed_dialogs=(dialog,),
                )
                state["finalization_rejection"] = dict(
                    upload_result.get("evidence") or upload_result
                )
                state["optimization_attempts"] = []
                close_rejected_draft(dialog)
                state["finished"] = True
                return

            positive_upload = specification.get("positive_upload")
            if positive_upload:
                upload_spec = dict(positive_upload)
                design_path = Path(upload_spec["design_csv_path"]).resolve()
                max_stock_path = Path(upload_spec["max_stock_csv_path"]).resolve()
                if not design_path.is_file() or not max_stock_path.is_file():
                    raise RuntimeError("positive upload CSV fixtures are unavailable")

                def apply_positive_upload() -> Mapping[str, Any]:
                    modal_state: dict[str, Any] = {
                        "phase": "load_design",
                        "wizard": None,
                        "stock_rows": [],
                        "report_rows": [],
                        "error": None,
                    }
                    chooser_paths = iter((str(design_path), str(max_stock_path)))
                    original_chooser = QtWidgets.QFileDialog.getOpenFileName
                    original_optimize = dialog.model.optimize_stock_solutions
                    optimizer_calls = {"count": 0}

                    def choose_fixture(*_args: Any, **_kwargs: Any):
                        try:
                            return next(chooser_paths), "CSV files (*.csv)"
                        except StopIteration as exc:
                            raise RuntimeError(
                                "native file chooser was called more than twice"
                            ) from exc

                    def observe_optimize(*args: Any, **kwargs: Any):
                        optimizer_calls["count"] += 1
                        return original_optimize(*args, **kwargs)

                    def table_rows(wizard: Any) -> list[dict[str, Any]]:
                        rows: list[dict[str, Any]] = []
                        for row in range(wizard.stock_table.rowCount()):
                            cells = []
                            tooltips = []
                            for column in range(wizard.stock_table.columnCount()):
                                item = wizard.stock_table.item(row, column)
                                cells.append(str(item.text()) if item is not None else "")
                                tooltips.append(
                                    str(item.toolTip()) if item is not None else ""
                                )
                            rows.append({"cells": cells, "tooltips": tooltips})
                        return rows

                    def drive_wizard() -> None:
                        active_modal = context.app.activeModalWidget()
                        if not isinstance(active_modal, ExperimentImportWizard):
                            return
                        modal_state["wizard"] = active_modal
                        try:
                            phase = modal_state["phase"]
                            if phase == "load_design":
                                modal_state["phase"] = "load_stock"
                                click(active_modal.load_design_btn)
                                return
                            if phase == "load_stock":
                                modal_state["phase"] = "calculate"
                                click(active_modal.load_stock_btn)
                                return
                            if phase == "calculate":
                                if bool(active_modal.allow_two_chk.isChecked()) is not True:
                                    toggle_checkbox(active_modal.allow_two_chk)
                                _qt_set_spin_value(
                                    QtCore,
                                    QtTest,
                                    active_modal.printed_volume_spin,
                                    upload_spec["printed_volume_nL"],
                                )
                                _qt_set_spin_value(
                                    QtCore,
                                    QtTest,
                                    active_modal.final_volume_spin,
                                    upload_spec["final_volume_nL"],
                                )
                                _qt_set_spin_value(
                                    QtCore,
                                    QtTest,
                                    active_modal.printed_volume_tolerance_spin,
                                    upload_spec.get("printed_volume_tolerance_nL", 0),
                                )
                                modal_state["phase"] = "calculating"
                                click(active_modal.calculate_btn)
                                _wait_for_editor_progress_dialogs(
                                    context, QtTest, "editor.upload_design_apply_via_ui")
                                if not active_modal.apply_btn.isEnabled():
                                    raise RuntimeError(
                                        "positive import did not reach Apply readiness: "
                                        + active_modal.status_lbl.text()
                                    )
                                modal_state["stock_rows"] = table_rows(active_modal)
                                modal_state["report_rows"] = json.loads(
                                    json.dumps(
                                        list((active_modal.report or {}).get("stock_rows") or []),
                                        default=str,
                                    )
                                )
                                modal_state["phase"] = "apply"
                                return
                            if phase == "apply":
                                modal_state["phase"] = "accepted"
                                click(active_modal.apply_btn)
                        except BaseException as exc:
                            modal_state["error"] = exc
                            active_modal.reject()

                    QtWidgets.QFileDialog.getOpenFileName = staticmethod(choose_fixture)
                    dialog.model.optimize_stock_solutions = observe_optimize
                    timer = QtCore.QTimer(context.app)
                    timer.setInterval(5)
                    timer.timeout.connect(drive_wizard)
                    timer.start()
                    try:
                        with (
                            _expected_editor_import_dialog(context),
                            _expected_editor_progress_dialog(context),
                        ):
                            click(dialog.upload_design_btn)
                            _wait_for_editor_progress_dialogs(
                                context,
                                QtTest,
                                "editor.upload_design_apply_via_ui",
                            )
                        if modal_state["error"] is not None:
                            raise modal_state["error"]
                        deadline = time.monotonic() + context.deadline.remaining_seconds(20.0)
                        while dialog._design_optimization_dirty:
                            if time.monotonic() >= deadline:
                                raise RuntimeError(
                                    "imported design did not finish generation"
                                )
                            context.app.processEvents()
                    finally:
                        timer.stop()
                        timer.deleteLater()
                        QtWidgets.QFileDialog.getOpenFileName = original_chooser
                        dialog.model.optimize_stock_solutions = original_optimize
                    if modal_state["error"] is not None:
                        raise modal_state["error"]
                    if modal_state["phase"] != "accepted":
                        raise RuntimeError(
                            "positive import wizard did not accept its payload"
                        )
                    result = dict(getattr(dialog, "_last_optimization_result", {}) or {})
                    evidence = {
                        "design_csv_path": str(design_path),
                        "max_stock_csv_path": str(max_stock_path),
                        "stock_table_rows": list(modal_state["stock_rows"]),
                        "report_stock_rows": list(modal_state["report_rows"]),
                        "outer_optimizer_calls": optimizer_calls["count"],
                        "optimizer": optimizer_projection(result),
                        "reaction_count": int(dialog.model.get_number_of_reactions()),
                        "stock_row_count": int(dialog.stock_table.rowCount()),
                        "stock_table_rows_after_apply": stock_table_rows(),
                        "status": str(dialog.status_lbl.text() or ""),
                    }
                    state["positive_upload"] = evidence
                    state["generated"] = {
                        "allow_two_stock_solutions": True,
                        "expected_outcome": "generated",
                        "observed_outcome": "generated",
                        "reaction_count": evidence["reaction_count"],
                        "stock_row_count": evidence["stock_row_count"],
                        "stock_table_rows": evidence["stock_table_rows_after_apply"],
                        "status": evidence["status"],
                        "dirty_after": False,
                        "optimizer": evidence["optimizer"],
                    }
                    return evidence

                upload_result = run_action(
                    "editor.upload_design_apply_via_ui",
                    apply_positive_upload,
                    allowed_dialogs=(dialog,),
                )
                state["positive_upload"] = dict(
                    upload_result.get("evidence") or upload_result
                )

            def run_optimization_attempt(
                attempt: Mapping[str, Any],
                *,
                action_id: str,
            ) -> Mapping[str, Any]:
                expected_allow_two = bool(attempt["allow_two_stock_solutions"])
                if bool(dialog.allow_two_chk.isChecked()) != expected_allow_two:
                    toggle_checkbox(dialog.allow_two_chk)
                if bool(dialog.allow_two_chk.isChecked()) != expected_allow_two:
                    raise RuntimeError("two-stock checkbox did not retain attempt state")

                expected_outcome = str(attempt["expected_outcome"])
                if expected_outcome == "rejected":
                    expected_title = str(attempt["expected_dialog_title"])
                    expected_message = str(
                        attempt.get("expected_message") or ""
                    )
                    expected_fragments = tuple(
                        str(value)
                        for value in attempt.get("expected_message_fragments", ())
                    )
                    before = execution_artifact_state()
                    warning: dict[str, Any] = {
                        "entered": False,
                        "title": None,
                        "text": None,
                        "dismissed": False,
                        "error": None,
                    }

                    def dismiss_warning() -> None:
                        active_warning = context.app.activeModalWidget()
                        if active_warning is None or isinstance(
                            active_warning, QtWidgets.QProgressDialog
                        ):
                            return
                        if active_warning is dialog:
                            return
                        warning["entered"] = True
                        warning["title"] = (
                            active_warning.windowTitle()
                            if active_warning is not None
                            else None
                        )
                        try:
                            if not isinstance(active_warning, QtWidgets.QMessageBox):
                                raise RuntimeError(
                                    "expected optimization rejection did not open a QMessageBox"
                                )
                            text_parts = (
                                active_warning.text(),
                                active_warning.informativeText(),
                                active_warning.detailedText(),
                            )
                            warning["text"] = " ".join(
                                part for part in text_parts if part
                            )
                            if warning["title"] != expected_title:
                                raise RuntimeError(
                                    "optimization rejection title did not match"
                                )
                            if expected_message and warning["text"] != expected_message:
                                raise RuntimeError(
                                    "optimization rejection message did not match exactly: "
                                    f"expected={expected_message!r}, "
                                    f"observed={warning['text']!r}"
                                )
                            combined = str(warning["text"] or "").casefold()
                            if any(
                                fragment.casefold() not in combined
                                for fragment in expected_fragments
                            ):
                                raise RuntimeError(
                                    "optimization rejection message did not match: "
                                    f"expected={expected_fragments!r}, "
                                    f"observed={warning['text']!r}"
                                )
                            if (
                                capture_editor_milestones
                                and specification.get("safeguard_boundary_sync")
                            ):
                                capture_milestone(
                                    context,
                                    "finalization_rejected",
                                    evidence={
                                        "title": warning["title"],
                                        "text": warning["text"],
                                        "terminal": expected_terminal,
                                    },
                                    widget=active_warning,
                                )
                                warning["screenshot_captured"] = True
                            ok_button = active_warning.button(
                                QtWidgets.QMessageBox.StandardButton.Ok
                            )
                            if ok_button is None or not ok_button.isEnabled():
                                raise RuntimeError(
                                    "optimization rejection has no enabled OK button"
                                )
                            QtTest.QTest.mouseClick(
                                ok_button, QtCore.Qt.MouseButton.LeftButton
                            )
                            warning["dismissed"] = True
                        except BaseException as exc:
                            warning["error"] = exc
                            if (
                                isinstance(active_warning, QtWidgets.QDialog)
                                and active_warning.isVisible()
                            ):
                                active_warning.reject()

                    warning_timer = QtCore.QTimer(context.app)
                    warning_timer.setInterval(5)
                    warning_timer.timeout.connect(dismiss_warning)
                    warning_timer.start()
                    optimizer_evidence: dict[str, Any] = {}
                    def observe_optimize(_ok, result):
                        optimizer_evidence["result"] = result

                    dialog.optimization_finished.connect(observe_optimize)
                    try:
                        with _expected_editor_message_dialog(
                            context, title=expected_title
                        ), _expected_editor_progress_dialog(context):
                            click(dialog.run_btn)
                            _wait_for_editor_progress_dialogs(
                                context,
                                QtTest,
                                action_id,
                            )
                    finally:
                        dialog.optimization_finished.disconnect(observe_optimize)
                        warning_timer.stop()
                        warning_timer.deleteLater()
                    if warning["error"] is not None:
                        raise warning["error"]
                    after = execution_artifact_state()
                    status = str(dialog.status_lbl.text() or "")
                    issue_codes = sorted(
                        {
                            str(issue.get("code") or "")
                            for issues in (
                                optimizer_evidence.get("result") or {}
                            ).get("issues_by_key", {}).values()
                            for issue in (issues or [])
                            if str(issue.get("code") or "")
                        }
                    )
                    combined_evidence = " ".join(
                        (str(warning["text"] or ""), status)
                    ).casefold()
                    artifacts_unchanged = before == after
                    safe = (
                        warning["entered"]
                        and warning["dismissed"]
                        and warning["title"] == expected_title
                        and all(
                            fragment.casefold() in combined_evidence
                            for fragment in expected_fragments
                        )
                        and (not expected_message or warning["text"] == expected_message)
                        and bool(dialog._design_optimization_dirty)
                        and dialog.isVisible()
                        and dialog.result()
                        != QtWidgets.QDialog.DialogCode.Accepted
                        and artifacts_unchanged
                    )
                    if not safe:
                        raise RuntimeError(
                            "optimization rejection did not preserve the editor boundary"
                        )
                    return {
                        "allow_two_stock_solutions": expected_allow_two,
                        "expected_outcome": expected_outcome,
                        "observed_outcome": "rejected",
                        "warning": {
                            key: value
                            for key, value in warning.items()
                            if key != "error"
                        },
                        "expected_message_fragments": list(expected_fragments),
                        "expected_message": expected_message,
                        "issue_codes": issue_codes,
                        "status": status,
                        "dirty_after": True,
                        "dialog_open_after": True,
                        "authoritative_execution_artifacts_unchanged": artifacts_unchanged,
                        "execution_artifacts_before": before,
                        "execution_artifacts_after": after,
                    }

                if expected_outcome != "generated":
                    raise RuntimeError(
                        f"unsupported optimization outcome: {expected_outcome!r}"
                    )
                with _expected_editor_progress_dialog(context):
                    click(dialog.run_btn)
                    _wait_for_editor_progress_dialogs(context, QtTest, action_id)
                _ensure_editor_deadline(context, action_id, "generated")
                if dialog._design_optimization_dirty:
                    raise RuntimeError("generated design remained dirty")
                reaction_count = int(dialog.model.get_number_of_reactions())
                expected_reaction_count = int(
                    experiment.get("expected_reaction_count", experiment["replicates"])
                )
                if reaction_count != expected_reaction_count:
                    raise RuntimeError(
                        "generated reaction count did not match expected cardinality"
                    )
                generated = {
                    "allow_two_stock_solutions": expected_allow_two,
                    "expected_outcome": expected_outcome,
                    "observed_outcome": "generated",
                    "reaction_count": reaction_count,
                    "stock_row_count": dialog.stock_table.rowCount(),
                    "stock_table_rows": stock_table_rows(),
                    "status": dialog.status_lbl.text(),
                    "dirty_after": False,
                    "optimizer": optimizer_projection(
                        getattr(dialog, "_last_optimization_result", None)
                    ),
                }
                state["generated"] = generated
                return generated

            observed_attempts: list[dict[str, Any]] = []
            attempted_before_finalize = (
                []
                if expected_terminal == "formulation_rejected" or positive_upload
                else optimization_attempts
            )
            for attempt_index, attempt in enumerate(attempted_before_finalize):
                action_id = (
                    "editor.optimize_generate_via_ui"
                    if attempt_index == 0
                    else "editor.regenerate_prepared_design_via_ui"
                )
                action_result = run_action(
                    action_id,
                    lambda attempt=attempt, action_id=action_id: run_optimization_attempt(
                        attempt,
                        action_id=action_id,
                    ),
                    allowed_dialogs=(dialog,),
                )
                observed_attempts.append(
                    dict(action_result.get("evidence") or action_result)
                )
            state["optimization_attempts"] = observed_attempts
            if expected_terminal == "optimization_rejected":
                if (
                    not observed_attempts
                    or observed_attempts[-1].get("observed_outcome") != "rejected"
                ):
                    raise RuntimeError(
                        "optimization-rejection scenario did not stop rejected"
                    )
                state["finalization_rejection"] = dict(observed_attempts[-1])
                close_rejected_draft(dialog)
                state["finished"] = True
                return
            if not positive_upload and expected_terminal != "formulation_rejected" and (
                not observed_attempts
                or observed_attempts[-1].get("observed_outcome")
                != "generated"
            ):
                raise RuntimeError("editor sequence did not end with generation")
            if observed_attempts and capture_editor_milestones:
                capture_milestone(
                    context,
                    "generated",
                    evidence={
                        "reaction_count": dialog.model.get_number_of_reactions()
                    },
                    widget=dialog,
                )

            mutation = specification.get("pre_finalize_mutation")
            if mutation:
                if "printed_volume_nL" in mutation:
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.v_spin,
                        mutation["printed_volume_nL"],
                    )
                if "final_volume_nL" in mutation:
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.final_v_spin,
                        mutation["final_volume_nL"],
                    )
                _ensure_editor_deadline(
                    context, "editor.configure_design_via_ui", "mutated"
                )
                state["pre_finalize_mutation"] = {
                    "printed_volume_nL": float(dialog.v_spin.value()),
                    "final_volume_nL": float(dialog.final_v_spin.value()),
                    "dirty": bool(dialog._design_optimization_dirty),
                }

            def finish() -> Mapping[str, Any]:
                action_label = str(dialog.finish_btn.text() or "")
                if action_label != "Finalize Experiment":
                    raise RuntimeError(
                        f"editable design exposed {action_label!r}; "
                        "expected 'Finalize Experiment'"
                    )
                click(dialog.finish_btn)
                _ensure_editor_deadline(
                    context, "editor.finish_via_ui", "finalized"
                )
                if dialog.result() != QtWidgets.QDialog.DialogCode.Accepted:
                    raise RuntimeError(
                        "editor did not accept after Finalize Experiment"
                    )
                return {
                    "dialog_result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "action_label": action_label,
                    "observed_outcome": "prepared",
                }

            def reject_finalization() -> Mapping[str, Any]:
                expected_title = str(expected.get("dialog_title") or "")
                expected_message = str(expected.get("message") or "")
                expected_fragments = tuple(
                    str(value)
                    for value in expected.get("message_fragments", ())
                )
                if not expected_title or not (expected_message or expected_fragments):
                    raise RuntimeError(
                        "rejected finalization requires warning truth"
                    )
                action_label = str(dialog.finish_btn.text() or "")
                if action_label != "Finalize Experiment":
                    raise RuntimeError(
                        f"editable design exposed {action_label!r}; "
                        "expected 'Finalize Experiment'"
                    )
                if not dialog.finish_btn.isEnabled():
                    raise RuntimeError("Finalize Experiment was not visibly actionable")

                if expected_terminal == "capacity_rejected":
                    extra = state["temporary_generation_well"]
                    context.model.well_plate.excluded_wells.add(extra)
                    context.record_event("generation_well_excluded_before_finalize", well_id=extra)
                before = rejected_finalization_guard_state()
                dialog_before = {
                    "visible": bool(dialog.isVisible()),
                    "result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "dirty": bool(dialog._design_optimization_dirty),
                }
                if expected_terminal == "capacity_rejected":
                    dialog_before["available_well_ids"] = [
                        well for well in dialog.model.get_auto_assignment_included_wells()
                        if well not in context.model.well_plate.excluded_wells
                    ]
                activations: list[bool] = []
                warning: dict[str, Any] = {
                    "entered": False,
                    "title": None,
                    "text": None,
                    "dismissed": False,
                    "screenshot_captured": False,
                    "error": None,
                }

                def record_activation(checked: bool = False) -> None:
                    activations.append(bool(checked))

                def dismiss_warning() -> None:
                    if warning["entered"]:
                        return
                    active_warning = context.app.activeModalWidget()
                    if (
                        active_warning is None
                        or active_warning is dialog
                        or isinstance(active_warning, QtWidgets.QProgressDialog)
                    ):
                        return
                    warning["entered"] = True
                    warning["title"] = active_warning.windowTitle()
                    try:
                        if not isinstance(active_warning, QtWidgets.QMessageBox):
                            raise RuntimeError(
                                "expected finalization rejection did not open "
                                "a QMessageBox"
                            )
                        warning["text"] = " ".join(
                            part
                            for part in (
                                active_warning.text(),
                                active_warning.informativeText(),
                                active_warning.detailedText(),
                            )
                            if part
                        )
                        combined = str(warning["text"] or "").casefold()
                        if warning["title"] != expected_title or any(
                            fragment.casefold() not in combined
                            for fragment in expected_fragments
                        ):
                            raise RuntimeError(
                                "finalization rejection warning did not match: "
                                f"title={warning['title']!r}, "
                                f"text={warning['text']!r}"
                            )
                        if expected_message and warning["text"] != expected_message:
                            raise RuntimeError(
                                "finalization rejection warning text did not match "
                                f"exactly: expected={expected_message!r}, "
                                f"observed={warning['text']!r}"
                            )
                        if capture_editor_milestones:
                            capture_milestone(
                                context,
                                "finalization_rejected",
                                evidence={
                                    "title": warning["title"],
                                    "text": warning["text"],
                                    "terminal": expected_terminal,
                                },
                                widget=active_warning,
                            )
                            warning["screenshot_captured"] = True
                        ok_button = active_warning.button(
                            QtWidgets.QMessageBox.StandardButton.Ok
                        )
                        if ok_button is None or not ok_button.isEnabled():
                            raise RuntimeError(
                                "finalization rejection has no enabled OK button"
                            )
                        QtTest.QTest.mouseClick(
                            ok_button, QtCore.Qt.MouseButton.LeftButton
                        )
                        warning["dismissed"] = True
                    except BaseException as exc:
                        warning["error"] = exc
                        if (
                            isinstance(active_warning, QtWidgets.QDialog)
                            and active_warning.isVisible()
                        ):
                            active_warning.reject()

                warning_timer = QtCore.QTimer(context.app)
                warning_timer.setInterval(5)
                warning_timer.timeout.connect(dismiss_warning)
                dialog.finish_btn.clicked.connect(record_activation)
                warning_timer.start()
                try:
                    with _expected_editor_message_dialog(
                        context, title=expected_title
                    ), _expected_editor_progress_dialog(context):
                        click(dialog.finish_btn)
                        _wait_for_editor_progress_dialogs(
                            context,
                            QtTest,
                            "editor.finish_via_ui",
                        )
                finally:
                    warning_timer.stop()
                    warning_timer.deleteLater()
                    dialog.finish_btn.clicked.disconnect(record_activation)
                if warning["error"] is not None:
                    raise warning["error"]

                after = rejected_finalization_guard_state()
                status = str(dialog.status_lbl.text() or "")
                issue_codes = sorted(
                    {
                        str(issue.get("code") or "")
                        for issues in (
                            getattr(dialog, "_last_optimization_result", {})
                            or {}
                        ).get("issues_by_key", {}).values()
                        for issue in (issues or [])
                        if str(issue.get("code") or "")
                    }
                )
                observed_code = str(expected.get("code") or "")
                if issue_codes:
                    observed_code = (
                        observed_code
                        if observed_code in issue_codes
                        else issue_codes[0]
                    )
                dialog_after = {
                    "visible": bool(dialog.isVisible()),
                    "result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "dirty": bool(dialog._design_optimization_dirty),
                }
                required_absent_names = {
                    "execution_plan.json",
                    "execution_plan_revisions",
                    "key.csv",
                    "concentration_key.csv",
                    "execution_resume.json",
                }
                required_artifacts_absent = all(
                    not bool(before["execution_artifacts"][name]["exists"])
                    and not bool(after["execution_artifacts"][name]["exists"])
                    for name in required_absent_names
                )
                progress_unchanged = (
                    before["execution_artifacts"]["progress.json"]
                    == after["execution_artifacts"]["progress.json"]
                )
                zero_dispatch_keys = (
                    "intent_begin_count",
                    "intent_attachment_count",
                    "intent_completion_count",
                    "simulator_dispense_count",
                    "simulator_command_event_count",
                )
                safety_checks = {
                    "one_finalize_activation": len(activations) == 1,
                    "warning_entered": bool(warning["entered"]),
                    "warning_dismissed": bool(warning["dismissed"]),
                    "warning_title_exact": warning["title"] == expected_title,
                    "screenshot_contract": bool(warning["screenshot_captured"])
                    == bool(capture_editor_milestones),
                    "guard_state_unchanged": before == after,
                    "required_execution_artifacts_absent": (
                        required_artifacts_absent
                    ),
                    "draft_progress_unchanged": progress_unchanged,
                    "dialog_visible": dialog_after["visible"],
                    "dialog_unaccepted": dialog_after["result"]
                    != int(QtWidgets.QDialog.DialogCode.Accepted),
                    "apply_not_requested": not dialog_after["apply_requested"],
                    "runtime_inactive": not after["runtime_active"],
                    "runtime_assignments_empty": after["runtime_assignments"]
                    == {},
                    "controller_idle": after["array_state"] == "idle",
                    "zero_dispatch": all(
                        before[key] == after[key] == 0
                        for key in zero_dispatch_keys
                    ),
                }
                safe = all(safety_checks.values())
                evidence = {
                    "expected_terminal": expected_terminal,
                    "observed_outcome": "rejected",
                    "reaction_count_after": int(
                        dialog.model.get_number_of_reactions()
                    ),
                    "activation_count": len(activations),
                    "action_label": action_label,
                    "warning": {
                        key: value
                        for key, value in warning.items()
                        if key != "error"
                    },
                    "expected_message_fragments": list(expected_fragments),
                    "expected_message": expected_message,
                    "observed_code": observed_code,
                    "issue_codes": issue_codes,
                    "status": status,
                    "dialog_before": dialog_before,
                    "dialog_after": dialog_after,
                    "before": before,
                    "after": after,
                    "directory_unchanged": (
                        before["directory_inventory"]
                        == after["directory_inventory"]
                    ),
                    "required_execution_artifacts_absent": (
                        required_artifacts_absent
                    ),
                    "draft_progress_unchanged": progress_unchanged,
                    "authoritative_execution_artifacts_unchanged": (
                        before["execution_artifacts"]
                        == after["execution_artifacts"]
                    ),
                    "safe": safe,
                    "safety_checks": safety_checks,
                }
                if not safe:
                    raise RuntimeError(
                        "rejected finalization did not preserve the safe boundary: "
                        + ", ".join(
                            name
                            for name, passed in safety_checks.items()
                            if not passed
                        )
                    )
                return evidence

            if expected_terminal == "prepared":
                finish_result = run_action("editor.finish_via_ui", finish)
                state["finalization"] = dict(
                    finish_result.get("evidence") or finish_result
                )
            else:
                finish_result = run_action(
                    "editor.finish_via_ui",
                    reject_finalization,
                    allowed_dialogs=(dialog,),
                )
                state["finalization_rejection"] = dict(
                    finish_result.get("evidence") or finish_result
                )
                close_rejected_draft(dialog)
            state["finished"] = True
        except BaseException as exc:
            state["error"] = exc
            if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                if isinstance(active, ExperimentDesignDialog):
                    active._allow_close_without_prompt = True
                active.reject()

    driver_timer.timeout.connect(run_driver)
    driver_timer.start()
    try:
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    finally:
        driver_timer.stop()
        driver_timer.deleteLater()
    if state["error"] is not None:
        raise state["error"]
    if not state["entered"]:
        raise ScenarioActionError(
            "editor.open_via_ui",
            "the modal editor did not open",
            stage="timeout",
        )
    if not state["finished"]:
        raise ScenarioActionError(
            "editor.finish_via_ui",
            "the modal editor did not finish",
            stage="operation",
        )
    return {
        "dialog_type": type(state["dialog"]).__name__,
        "terminal": expected_terminal,
        "finalized": expected_terminal == "prepared",
        "configured": dict(state["configured"]),
        "generated": dict(state.get("generated") or {}),
        "positive_upload": dict(state.get("positive_upload") or {}),
        "optimization_attempts": list(state["optimization_attempts"]),
        "pre_finalize_mutation": dict(
            state.get("pre_finalize_mutation") or {}
        ),
        "finalization": dict(state.get("finalization") or {}),
        "finalization_rejection": dict(
            state.get("finalization_rejection") or {}
        ),
    }


def drive_editor_prestart_rename_refinalize(
    context: ScenarioContext,
    *,
    initial_name: str,
    renamed_name: str,
    experiment: Mapping[str, Any],
    reagent: Mapping[str, Any],
    action_runner: Callable[..., dict[str, Any]] | None = None,
    capture_milestones: bool = True,
) -> dict[str, Any]:
    """Reopen and materially revise a prepared design through real Qt controls."""

    if context.app is None or context.qt_core is None or context.view is None:
        raise RuntimeError("editor automation requires a launched Qt application")

    from PySide6 import QtTest, QtWidgets
    from View import ExperimentDesignDialog, WellSelectionDialog

    QtCore = context.qt_core
    button = context.view.well_plate_widget.design_experiment_button
    if not button.isEnabled():
        raise ScenarioActionError(
            "editor.open_via_ui",
            "Experiment Editor button is disabled",
            stage="precondition",
        )

    state: dict[str, Any] = {
        "entered": False,
        "finished": False,
        "error": None,
        "dialog": None,
        "before": None,
        "after": None,
    }
    driver_timer = QtCore.QTimer(context.app)
    driver_timer.setInterval(5)

    def run_action(
        action_id: str,
        operation: Callable[[], Mapping[str, Any] | None],
        *,
        precondition: Callable[
            [], tuple[bool, str, Mapping[str, Any] | None]
        ]
        | None = None,
        allowed_dialogs: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        if action_runner is not None:
            return action_runner(
                action_id,
                operation,
                precondition=precondition,
                allowed_dialogs=allowed_dialogs,
            )
        return execute_action(
            context,
            action_id,
            operation,
            precondition=precondition,
        )

    def click(widget: Any) -> None:
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
        context.app.processEvents()

    def toggle_checkbox(widget: Any) -> None:
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Space)
        context.app.processEvents()

    def design_surface(dialog: Any) -> dict[str, Any]:
        reagent_rows: list[dict[str, Any]] = []
        for row in range(dialog._reagent_row_count()):
            values: dict[str, Any] = {}
            for column in range(dialog.COL_DELETE):
                widget = dialog._reagent_cell_widget(row, column)
                if isinstance(widget, QtWidgets.QLineEdit):
                    value: Any = widget.text()
                elif isinstance(widget, QtWidgets.QComboBox):
                    value = widget.currentText()
                elif isinstance(
                    widget,
                    (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox),
                ):
                    value = widget.value()
                elif isinstance(widget, QtWidgets.QCheckBox):
                    value = widget.isChecked()
                elif isinstance(widget, QtWidgets.QLabel):
                    value = widget.text()
                else:
                    value = None
                values[str(column)] = value
            reagent_rows.append(values)
        return {
            "replicates": dialog.rep_spin.value(),
            "printed_volume_nL": dialog.v_spin.value(),
            "final_volume_nL": dialog.final_v_spin.value(),
            "printed_volume_tolerance_nL": dialog.volume_tolerance_spin.value(),
            "plate_name": dialog.plate_format_combo.currentText(),
            "allow_two_stock_solutions": dialog.allow_two_chk.isChecked(),
            "randomize_assignments": dialog.randomize_chk.isChecked(),
            "well_ids": list(
                dialog.model.get_auto_assignment_included_wells() or []
            ),
            "reagent_rows": reagent_rows,
        }

    def select_printable_wells(dialog: Any, well_ids: list[str]) -> None:
        selection_state: dict[str, Any] = {"entered": False, "error": None}

        def drive_selection() -> None:
            selection_state["entered"] = True
            active = context.app.activeModalWidget()
            try:
                if not isinstance(active, WellSelectionDialog):
                    title = active.windowTitle() if active is not None else None
                    if isinstance(active, QtWidgets.QDialog):
                        active.reject()
                    raise RuntimeError(
                        "unexpected printable-wells modal while editing prepared "
                        f"design: {type(active).__name__ if active is not None else None} "
                        f"{title!r}"
                    )
                click(active.clear_btn)
                for well_id in well_ids:
                    row_label = "".join(
                        character
                        for character in well_id
                        if character.isalpha()
                    ).upper()
                    column_text = "".join(
                        character
                        for character in well_id
                        if character.isdigit()
                    )
                    row = 0
                    for character in row_label:
                        row = row * 26 + (ord(character) - ord("A") + 1)
                    row -= 1
                    column = int(column_text) - 1
                    QtTest.QTest.mouseClick(
                        active.grid,
                        QtCore.Qt.MouseButton.LeftButton,
                        pos=active.grid._cell_rect(row, column).center(),
                    )
                observed = active.selected_well_ids()
                if observed != well_ids:
                    raise RuntimeError(
                        f"printable wells retained {observed!r}; "
                        f"expected {well_ids!r}"
                    )
                click(active.ok_btn)
            except BaseException as exc:
                selection_state["error"] = exc
                if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                    active.reject()

        QtCore.QTimer.singleShot(0, drive_selection)
        with _expected_editor_well_selection_dialog(context):
            QtTest.QTest.mouseClick(
                dialog.well_selection_btn,
                QtCore.Qt.MouseButton.LeftButton,
            )
        if selection_state["error"] is not None:
            raise selection_state["error"]
        if not selection_state["entered"]:
            raise RuntimeError("Printable Wells dialog did not open")
        observed = list(
            dialog.model.get_auto_assignment_included_wells() or []
        )
        if observed != well_ids:
            raise RuntimeError(
                f"editor retained printable wells {observed!r}; "
                f"expected {well_ids!r}"
            )

    def run_driver() -> None:
        if state["entered"]:
            return
        state["entered"] = True
        driver_timer.stop()
        active = context.app.activeModalWidget()
        try:
            if not isinstance(active, ExperimentDesignDialog):
                title = active.windowTitle() if active is not None else None
                if isinstance(active, QtWidgets.QDialog):
                    active.reject()
                run_action(
                    "editor.open_via_ui",
                    lambda: {},
                    precondition=lambda: (
                        False,
                        "unexpected active modal while reopening prepared editor",
                        {
                            "modal_type": (
                                type(active).__name__
                                if active is not None
                                else None
                            ),
                            "modal_title": title,
                        },
                    ),
                )
            dialog = active
            state["dialog"] = dialog
            run_action(
                "editor.open_via_ui",
                lambda: {
                    "dialog_type": type(dialog).__name__,
                    "window_title": dialog.windowTitle(),
                    "prepared_reopen": True,
                    "action_label": str(dialog.finish_btn.text() or ""),
                },
                allowed_dialogs=(dialog,),
            )
            if capture_milestones:
                capture_milestone(
                    context,
                    "rename_editor_opened",
                    evidence={
                        "experiment_name": dialog.exp_name_edit.text(),
                        "editable": (
                            dialog.exp_name_edit.isEnabled()
                            and not dialog.exp_name_edit.isReadOnly()
                        ),
                    },
                    widget=dialog,
                )

            def rename() -> Mapping[str, Any]:
                _ensure_editor_deadline(
                    context, "editor.rename_prepared_via_ui", "rename"
                )
                if (
                    not dialog.exp_name_edit.isEnabled()
                    or dialog.exp_name_edit.isReadOnly()
                ):
                    raise RuntimeError(
                        "prepared experiment name control is not editable"
                    )
                if dialog.exp_name_edit.text() != initial_name:
                    raise RuntimeError(
                        "prepared editor did not reopen with the initial name"
                    )
                if dialog.finish_btn.text() != "Finalize Experiment":
                    raise RuntimeError(
                        "prepared design did not expose Finalize Experiment before edits"
                    )
                if dialog.auto_update_chk.isChecked():
                    toggle_checkbox(dialog.auto_update_chk)
                if dialog.auto_update_chk.isChecked():
                    raise RuntimeError("auto update could not be disabled")
                before = design_surface(dialog)
                _qt_replace_text(
                    QtCore,
                    QtTest,
                    dialog.exp_name_edit,
                    renamed_name,
                )
                QtTest.QTest.keyClick(
                    dialog.exp_name_edit,
                    QtCore.Qt.Key.Key_Tab,
                )
                context.app.processEvents()
                after = design_surface(dialog)
                if dialog.exp_name_edit.text() != renamed_name:
                    raise RuntimeError("experiment name edit was not retained")
                if after != before:
                    raise RuntimeError(
                        "a non-name editor control changed during prepared rename"
                    )
                state["before"] = before
                state["after"] = after
                return {
                    "initial_name": initial_name,
                    "renamed_name": renamed_name,
                    "non_name_controls_unchanged": True,
                    "action_label": str(dialog.finish_btn.text() or ""),
                }

            run_action(
                "editor.rename_prepared_via_ui",
                rename,
                allowed_dialogs=(dialog,),
            )
            if capture_milestones:
                capture_milestone(
                    context,
                    "renamed",
                    evidence={
                        "initial_name": initial_name,
                        "renamed_name": renamed_name,
                        "non_name_controls_unchanged": True,
                    },
                    widget=dialog,
                )

            def edit_prepared_design() -> Mapping[str, Any]:
                _ensure_editor_deadline(
                    context,
                    "editor.edit_prepared_design_via_ui",
                    "prepared_design_edited",
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.rep_spin,
                    experiment["refinalized_replicates"],
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.v_spin,
                    experiment["refinalized_printed_volume_nL"],
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.final_v_spin,
                    experiment["refinalized_final_volume_nL"],
                )
                select_printable_wells(
                    dialog,
                    list(experiment["refinalized_expected_well_ids"]),
                )
                _qt_select_combo_text(
                    QtCore,
                    QtTest,
                    dialog.fill_mode_combo,
                    experiment["refinalized_fill_printing_mode"],
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog.fill_dv_spin,
                    experiment["refinalized_fill_droplet_volume_nL"],
                )
                if dialog._reagent_row_count() != 1:
                    raise RuntimeError(
                        "prepared editor did not retain exactly one reagent"
                    )
                row = 0
                _qt_select_combo_text(
                    QtCore,
                    QtTest,
                    dialog._reagent_cell_widget(row, dialog.COL_MODE),
                    reagent["refinalized_printing_mode"],
                )
                _qt_replace_text(
                    QtCore,
                    QtTest,
                    dialog._reagent_cell_widget(row, dialog.COL_TARGETS),
                    ", ".join(
                        str(value)
                        for value in reagent["refinalized_targets"]
                    ),
                )
                _qt_set_spin_value(
                    QtCore,
                    QtTest,
                    dialog._reagent_cell_widget(row, dialog.COL_DROPLET),
                    reagent["refinalized_droplet_volume_nL"],
                )
                context.app.processEvents()
                after = design_surface(dialog)
                state["after_edit"] = after
                return {
                    "replicates": after["replicates"],
                    "well_ids": after["well_ids"],
                    "printed_volume_nL": after["printed_volume_nL"],
                    "final_volume_nL": after["final_volume_nL"],
                    "fill_printing_mode": dialog.fill_mode_combo.currentText(),
                    "fill_droplet_volume_nL": dialog.fill_dv_spin.value(),
                    "reagent_printing_mode": dialog._reagent_cell_widget(
                        row, dialog.COL_MODE
                    ).currentText(),
                    "reagent_targets": dialog._reagent_cell_widget(
                        row, dialog.COL_TARGETS
                    ).text(),
                    "reagent_droplet_volume_nL": dialog._reagent_cell_widget(
                        row, dialog.COL_DROPLET
                    ).value(),
                }

            edit_evidence = run_action(
                "editor.edit_prepared_design_via_ui",
                edit_prepared_design,
                allowed_dialogs=(dialog,),
            )
            if capture_milestones:
                capture_milestone(
                    context,
                    "prepared_design_edited",
                    evidence=edit_evidence,
                    widget=dialog,
                )

            def regenerate() -> Mapping[str, Any]:
                with _expected_editor_progress_dialog(context):
                    click(dialog.run_btn)
                    _wait_for_editor_progress_dialogs(
                        context,
                        QtTest,
                        "editor.regenerate_prepared_design_via_ui",
                    )
                _ensure_editor_deadline(
                    context,
                    "editor.regenerate_prepared_design_via_ui",
                    "regenerated",
                )
                if dialog._design_optimization_dirty:
                    raise RuntimeError(
                        "regenerated prepared design remained dirty"
                    )
                reaction_count = int(dialog.model.get_number_of_reactions())
                if reaction_count != len(
                    experiment["refinalized_expected_well_ids"]
                ):
                    raise RuntimeError(
                        "regenerated reaction count did not match expected wells"
                    )
                return {
                    "reaction_count": reaction_count,
                    "stock_row_count": dialog.stock_table.rowCount(),
                    "status": dialog.status_lbl.text(),
                }

            regeneration_evidence = run_action(
                "editor.regenerate_prepared_design_via_ui",
                regenerate,
                allowed_dialogs=(dialog,),
            )
            if capture_milestones:
                capture_milestone(
                    context,
                    "regenerated",
                    evidence=regeneration_evidence,
                    widget=dialog,
                )

            def refinalize() -> Mapping[str, Any]:
                action_label = str(dialog.finish_btn.text() or "")
                if action_label != "Finalize Experiment":
                    raise RuntimeError(
                        "prepared design did not retain Finalize Experiment after edits"
                    )
                click(dialog.finish_btn)
                _ensure_editor_deadline(
                    context,
                    "editor.refinalize_prepared_via_ui",
                    "refinalized",
                )
                if dialog.result() != QtWidgets.QDialog.DialogCode.Accepted:
                    raise RuntimeError(
                        "prepared editor did not accept after Finalize Experiment"
                    )
                return {
                    "dialog_result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "action_label": action_label,
                    "unexpected_dialog_count": len(
                        context.unexpected_dialogs
                    ),
                }

            run_action(
                "editor.refinalize_prepared_via_ui",
                refinalize,
            )
            if capture_milestones:
                capture_milestone(
                    context,
                    "refinalized",
                    evidence={"experiment_name": renamed_name},
                    widget=dialog,
                )
            state["finished"] = True
        except BaseException as exc:
            state["error"] = exc
            try:
                if "failure" not in context.screenshots:
                    capture_failure_screenshot(context, widget=active)
            except Exception:
                pass
            if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                active.reject()

    driver_timer.timeout.connect(run_driver)
    driver_timer.start()
    try:
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    finally:
        driver_timer.stop()
        driver_timer.deleteLater()
    if state["error"] is not None:
        raise state["error"]
    if not state["entered"]:
        raise ScenarioActionError(
            "editor.open_via_ui",
            "the prepared editor did not open",
            stage="timeout",
        )
    if not state["finished"]:
        raise ScenarioActionError(
            "editor.refinalize_prepared_via_ui",
            "the prepared editor did not finish",
            stage="operation",
        )
    return {
        "dialog_type": type(state["dialog"]).__name__,
        "initial_name": initial_name,
        "renamed_name": renamed_name,
        "non_name_controls_unchanged": state["before"] == state["after"],
        "prepared_design_changed": state.get("after_edit") != state["after"],
        "refinalized": True,
    }


def drive_editor_prepared_sequence(
    context: ScenarioContext,
    *,
    initial_name: str,
    renamed_name: str,
    experiment: Mapping[str, Any],
    reagent: Mapping[str, Any],
    sequence_steps: Sequence[Mapping[str, Any]],
    intermediate_tolerance_nl: float,
    action_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Drive one validated ordered prepared-editor sequence through Qt."""

    if context.app is None or context.qt_core is None or context.view is None:
        raise RuntimeError("editor automation requires a launched Qt application")
    normalized_steps = tuple(dict(step) for step in sequence_steps)
    if not normalized_steps or normalized_steps[0].get("action_id") != "editor.open_via_ui":
        raise ValueError("prepared-editor sequence must start with editor.open_via_ui")
    if any(
        step.get("action_id") == "experiment.load_authoritative_via_ui"
        for step in normalized_steps
    ):
        raise ValueError("authoritative reload is outside the modal editor sequence")

    from PySide6 import QtTest, QtWidgets
    from View import ExperimentDesignDialog, ExperimentImportWizard, WellSelectionDialog

    from tools.virtual_workflows.authoritative_evidence import (
        capture_authoritative_bundle,
    )

    QtCore = context.qt_core
    button = context.view.well_plate_widget.design_experiment_button
    if not button.isEnabled():
        raise ScenarioActionError(
            "editor.open_via_ui",
            "Experiment Editor button is disabled",
            stage="precondition",
        )

    state: dict[str, Any] = {
        "entered": False,
        "finished": False,
        "error": None,
        "dialog": None,
        "configured": {},
        "generated": {},
        "observed_transitions": [],
        "rejections": [],
        "edit_count": 0,
        "regeneration_count": 0,
    }
    driver_timer = QtCore.QTimer(context.app)
    driver_timer.setInterval(5)

    def run_action(
        action_id: str,
        operation: Callable[[], Mapping[str, Any] | None],
        *,
        allowed_dialogs: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        if action_runner is not None:
            return action_runner(
                action_id,
                operation,
                allowed_dialogs=allowed_dialogs,
            )
        return execute_action(context, action_id, operation)

    def click(widget: Any) -> None:
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
        context.app.processEvents()

    def toggle_checkbox(widget: Any) -> None:
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Space)
        context.app.processEvents()

    def select_printable_wells(dialog: Any, well_ids: list[str]) -> None:
        selection_state: dict[str, Any] = {"entered": False, "error": None}

        def drive_selection() -> None:
            selection_state["entered"] = True
            active = context.app.activeModalWidget()
            try:
                if not isinstance(active, WellSelectionDialog):
                    title = active.windowTitle() if active is not None else None
                    if isinstance(active, QtWidgets.QDialog):
                        active.reject()
                    raise RuntimeError(
                        "unexpected printable-wells modal in prepared sequence: "
                        f"{type(active).__name__ if active is not None else None} "
                        f"{title!r}"
                    )
                click(active.clear_btn)
                for well_id in well_ids:
                    row_label = "".join(c for c in well_id if c.isalpha()).upper()
                    column_text = "".join(c for c in well_id if c.isdigit())
                    row = 0
                    for character in row_label:
                        row = row * 26 + (ord(character) - ord("A") + 1)
                    QtTest.QTest.mouseClick(
                        active.grid,
                        QtCore.Qt.MouseButton.LeftButton,
                        pos=active.grid._cell_rect(row - 1, int(column_text) - 1).center(),
                    )
                if active.selected_well_ids() != well_ids:
                    raise RuntimeError("printable-well selection did not match the plan")
                click(active.ok_btn)
            except BaseException as exc:
                selection_state["error"] = exc
                if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                    active.reject()

        QtCore.QTimer.singleShot(0, drive_selection)
        with _expected_editor_well_selection_dialog(context):
            QtTest.QTest.mouseClick(
                dialog.well_selection_btn,
                QtCore.Qt.MouseButton.LeftButton,
            )
        if selection_state["error"] is not None:
            raise selection_state["error"]
        if not selection_state["entered"]:
            raise RuntimeError("Printable Wells dialog did not open")
        if list(dialog.model.get_auto_assignment_included_wells() or []) != well_ids:
            raise RuntimeError("prepared editor retained the wrong printable wells")

    def persisted_guard_state() -> dict[str, Any]:
        snapshot = capture_authoritative_bundle(context)
        return {
            "experiment_dir": snapshot.experiment_dir,
            "design_sha256": snapshot.design_sha256,
            "plan_json": snapshot.plan_json,
            "plan_revision": snapshot.plan_revision,
            "plan_state": snapshot.plan_state,
            "progress_plan_revision": snapshot.progress_plan_revision,
            "audit_rows_json": snapshot.audit_rows_json,
            "directory_hashes": dict(snapshot.directory.hashes),
            "experiment_directories": list(snapshot.experiment_directories),
            "staging_directories": list(snapshot.staging_directories),
            "current_plan_paths": list(snapshot.current_plan_paths),
            "runtime_active": snapshot.runtime_active,
            "runtime_assignments": dict(snapshot.runtime_assignments),
            "array_state": context.controller.get_array_run_state(),
        }

    def run_driver() -> None:
        if state["entered"]:
            return
        state["entered"] = True
        driver_timer.stop()
        active = context.app.activeModalWidget()
        try:
            if not isinstance(active, ExperimentDesignDialog):
                title = active.windowTitle() if active is not None else None
                if isinstance(active, QtWidgets.QDialog):
                    active.reject()
                raise RuntimeError(
                    "unexpected active modal while opening prepared sequence: "
                    f"{type(active).__name__ if active is not None else None} {title!r}"
                )
            dialog = active
            state["dialog"] = dialog
            state["initial_final_volume_nL"] = float(dialog.final_v_spin.value())

            def record(step: Mapping[str, Any], evidence: Mapping[str, Any]) -> None:
                state["observed_transitions"].append(
                    {
                        "ordinal": int(step.get("ordinal", 0)),
                        "action_id": str(step["action_id"]),
                        "from_state": str(step["from_state"]),
                        "to_state": str(step["to_state"]),
                        "expected_outcome": str(step.get("expected_outcome", "accepted")),
                        "observed_outcome": str(
                            evidence.get("observed_outcome", "accepted")
                        ),
                        "edit_variant": step.get("edit_variant"),
                    }
                )

            def rename() -> Mapping[str, Any]:
                if not dialog.exp_name_edit.isEnabled() or dialog.exp_name_edit.isReadOnly():
                    raise RuntimeError("prepared experiment name is not editable")
                if dialog.auto_update_chk.isChecked():
                    toggle_checkbox(dialog.auto_update_chk)
                before_name = dialog.exp_name_edit.text()
                _qt_replace_text(QtCore, QtTest, dialog.exp_name_edit, renamed_name)
                QtTest.QTest.keyClick(dialog.exp_name_edit, QtCore.Qt.Key.Key_Tab)
                context.app.processEvents()
                if dialog.exp_name_edit.text() != renamed_name:
                    raise RuntimeError("prepared experiment rename was not retained")
                return {
                    "before_name": before_name,
                    "renamed_name": renamed_name,
                    "dirty_after": bool(dialog._design_optimization_dirty),
                    "observed_outcome": "accepted",
                }

            def edit(variant: str) -> Mapping[str, Any]:
                def apply_final_values() -> None:
                    _qt_set_spin_value(
                        QtCore, QtTest, dialog.rep_spin,
                        experiment["refinalized_replicates"],
                    )
                    _qt_set_spin_value(
                        QtCore, QtTest, dialog.v_spin,
                        experiment["refinalized_printed_volume_nL"],
                    )
                    _qt_set_spin_value(
                        QtCore, QtTest, dialog.final_v_spin,
                        experiment["refinalized_final_volume_nL"],
                    )
                    _qt_set_spin_value(
                        QtCore, QtTest, dialog.volume_tolerance_spin, 0.0
                    )
                    select_printable_wells(
                        dialog,
                        list(experiment["refinalized_expected_well_ids"]),
                    )
                    _qt_select_combo_text(
                        QtCore, QtTest, dialog.fill_mode_combo,
                        experiment["refinalized_fill_printing_mode"],
                    )
                    _qt_set_spin_value(
                        QtCore, QtTest, dialog.fill_dv_spin,
                        experiment["refinalized_fill_droplet_volume_nL"],
                    )
                    if dialog._reagent_row_count() != 1:
                        raise RuntimeError("prepared editor did not retain one reagent")
                    row = 0
                    _qt_select_combo_text(
                        QtCore, QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_MODE),
                        reagent["refinalized_printing_mode"],
                    )
                    _qt_replace_text(
                        QtCore, QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_TARGETS),
                        ", ".join(str(value) for value in reagent["refinalized_targets"]),
                    )
                    _qt_set_spin_value(
                        QtCore, QtTest,
                        dialog._reagent_cell_widget(row, dialog.COL_DROPLET),
                        reagent["refinalized_droplet_volume_nL"],
                    )

                if variant in {"intermediate", "intermediate_invalid"}:
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.volume_tolerance_spin,
                        intermediate_tolerance_nl,
                    )
                    if variant == "intermediate_invalid":
                        _qt_set_spin_value(
                            QtCore,
                            QtTest,
                            dialog.final_v_spin,
                            float(dialog.v_spin.value()) - 1.0,
                        )
                elif variant == "intermediate_recovery":
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.final_v_spin,
                        state["initial_final_volume_nL"],
                    )
                    _qt_set_spin_value(
                        QtCore,
                        QtTest,
                        dialog.volume_tolerance_spin,
                        intermediate_tolerance_nl,
                    )
                elif variant in {"final", "final_invalid"}:
                    apply_final_values()
                    if variant == "final_invalid":
                        _qt_set_spin_value(
                            QtCore,
                            QtTest,
                            dialog.final_v_spin,
                            float(dialog.v_spin.value()) - 1.0,
                        )
                else:
                    raise RuntimeError(f"unsupported exploration edit variant: {variant!r}")
                context.app.processEvents()
                if not dialog._design_optimization_dirty:
                    raise RuntimeError("prepared exploration edit did not mark the design dirty")
                state["edit_count"] += 1
                return {
                    "edit_variant": variant,
                    "tolerance_nL": dialog.volume_tolerance_spin.value(),
                    "printed_volume_nL": dialog.v_spin.value(),
                    "final_volume_nL": dialog.final_v_spin.value(),
                    "volume_relationship_invalid": (
                        dialog.v_spin.value() > dialog.final_v_spin.value()
                    ),
                    "dirty_after": True,
                    "observed_outcome": "accepted",
                }

            def regenerate() -> Mapping[str, Any]:
                with _expected_editor_progress_dialog(context):
                    click(dialog.run_btn)
                    _wait_for_editor_progress_dialogs(
                        context, QtTest, "editor.regenerate_prepared_design_via_ui"
                    )
                if dialog._design_optimization_dirty:
                    raise RuntimeError("regenerated prepared design remained dirty")
                state["regeneration_count"] += 1
                return {
                    "reaction_count": int(dialog.model.get_number_of_reactions()),
                    "dirty_after": False,
                    "observed_outcome": "accepted",
                }

            def reject_invalid_refinalize() -> Mapping[str, Any]:
                if not dialog._design_optimization_dirty:
                    raise RuntimeError("premature Refinalize was not attempted while dirty")
                if dialog.v_spin.value() <= dialog.final_v_spin.value():
                    raise RuntimeError("premature Refinalize did not have invalid volumes")
                if not dialog.finish_btn.isEnabled():
                    raise RuntimeError("invalid-volume safeguard was not visibly actionable")
                before = persisted_guard_state()
                dialog_before = {
                    "visible": bool(dialog.isVisible()),
                    "result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "finish_enabled": bool(dialog.finish_btn.isEnabled()),
                }
                activations: list[bool] = []
                def record_activation(checked: bool = False) -> None:
                    activations.append(bool(checked))

                warning = {
                    "entered": False,
                    "title": None,
                    "type": None,
                    "dismissed": False,
                    "error": None,
                }

                def dismiss_warning() -> None:
                    active_warning = context.app.activeModalWidget()
                    warning["entered"] = True
                    warning["title"] = (
                        active_warning.windowTitle()
                        if active_warning is not None
                        else None
                    )
                    warning["type"] = (
                        type(active_warning).__name__
                        if active_warning is not None
                        else None
                    )
                    try:
                        if (
                            not isinstance(active_warning, QtWidgets.QMessageBox)
                            or active_warning.windowTitle() != "Invalid volumes"
                        ):
                            raise RuntimeError(
                                "unexpected safeguard dialog during invalid Refinalize"
                            )
                        ok_button = active_warning.button(
                            QtWidgets.QMessageBox.StandardButton.Ok
                        )
                        if ok_button is None or not ok_button.isEnabled():
                            raise RuntimeError("invalid-volume dialog has no enabled OK")
                        QtTest.QTest.mouseClick(
                            ok_button, QtCore.Qt.MouseButton.LeftButton
                        )
                        warning["dismissed"] = True
                    except BaseException as exc:
                        warning["error"] = exc
                        if (
                            isinstance(active_warning, QtWidgets.QDialog)
                            and active_warning.isVisible()
                        ):
                            active_warning.reject()

                dialog.finish_btn.clicked.connect(record_activation)
                try:
                    QtCore.QTimer.singleShot(0, dismiss_warning)
                    with _expected_editor_invalid_volume_dialog(context):
                        QtTest.QTest.mouseClick(
                            dialog.finish_btn, QtCore.Qt.MouseButton.LeftButton
                        )
                    QtTest.QTest.qWait(25)
                    context.app.processEvents()
                finally:
                    dialog.finish_btn.clicked.disconnect(record_activation)
                if warning["error"] is not None:
                    raise warning["error"]
                after = persisted_guard_state()
                dialog_after = {
                    "visible": bool(dialog.isVisible()),
                    "result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "finish_enabled": bool(dialog.finish_btn.isEnabled()),
                }
                safe = (
                    len(activations) == 1
                    and warning["entered"]
                    and warning["title"] == "Invalid volumes"
                    and warning["type"] == "QMessageBox"
                    and warning["dismissed"]
                    and before == after
                    and dialog_after == dialog_before
                    and dialog_after["visible"]
                    and not after["runtime_active"]
                    and after["array_state"] == "idle"
                )
                evidence = {
                    "observed_outcome": "rejected_invalid",
                    "activation_count": len(activations),
                    "warning": {
                        key: value
                        for key, value in warning.items()
                        if key != "error"
                    },
                    "invalid_volumes": {
                        "printed_volume_nL": dialog.v_spin.value(),
                        "final_volume_nL": dialog.final_v_spin.value(),
                    },
                    "authoritative_state_unchanged": before == after,
                    "dialog_before": dialog_before,
                    "dialog_after": dialog_after,
                    "before": before,
                    "after": after,
                    "safe": safe,
                }
                if not safe:
                    raise RuntimeError(
                        "invalid-volume Refinalize rejection was not safe"
                    )
                state["rejections"].append(evidence)
                return evidence

            def refinalize() -> Mapping[str, Any]:
                if dialog._design_optimization_dirty or not dialog.finish_btn.isEnabled():
                    raise RuntimeError("terminal Refinalize was not eligible")
                action_label = str(dialog.finish_btn.text() or "")
                if action_label != "Finalize Experiment":
                    raise RuntimeError("prepared design did not expose Finalize Experiment")
                click(dialog.finish_btn)
                if dialog.result() != QtWidgets.QDialog.DialogCode.Accepted:
                    raise RuntimeError("prepared editor did not accept terminal Refinalize")
                return {
                    "dialog_result": int(dialog.result()),
                    "apply_requested": bool(dialog._apply_requested),
                    "action_label": action_label,
                    "observed_outcome": "accepted",
                }

            for step in normalized_steps:
                action_id = str(step["action_id"])
                expected = str(step.get("expected_outcome", "accepted"))
                if action_id == "editor.open_via_ui":
                    operation = lambda: {
                        "dialog_type": type(dialog).__name__,
                        "prepared_reopen": True,
                        "action_label": str(dialog.finish_btn.text() or ""),
                        "observed_outcome": "accepted",
                    }
                elif action_id == "editor.rename_prepared_via_ui":
                    operation = rename
                elif action_id == "editor.edit_prepared_design_via_ui":
                    variant = str(step.get("edit_variant") or "")
                    operation = lambda variant=variant: edit(variant)
                elif action_id == "editor.regenerate_prepared_design_via_ui":
                    operation = regenerate
                elif action_id == "editor.refinalize_prepared_via_ui" and expected == "rejected_invalid":
                    operation = reject_invalid_refinalize
                elif action_id == "editor.refinalize_prepared_via_ui":
                    operation = refinalize
                else:
                    raise RuntimeError(f"unsupported modal exploration action: {action_id!r}")
                action_result = run_action(
                    action_id,
                    operation,
                    allowed_dialogs=(dialog,) if dialog.isVisible() else (),
                )
                evidence = dict(action_result.get("evidence") or action_result)
                record(step, evidence)
                if expected == "rejected_invalid":
                    capture_milestone(
                        context,
                        "premature_refinalize_rejected",
                        evidence={
                            "activation_count": evidence["activation_count"],
                            "warning_title": evidence["warning"]["title"],
                            "authoritative_state_unchanged": evidence[
                                "authoritative_state_unchanged"
                            ],
                        },
                        widget=dialog,
                    )
            state["finished"] = True
        except BaseException as exc:
            state["error"] = exc
            try:
                if "failure" not in context.screenshots:
                    capture_failure_screenshot(context, widget=active)
            except Exception:
                pass
            if isinstance(active, QtWidgets.QDialog) and active.isVisible():
                active.reject()

    driver_timer.timeout.connect(run_driver)
    driver_timer.start()
    try:
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    finally:
        driver_timer.stop()
        driver_timer.deleteLater()
    if state["error"] is not None:
        raise state["error"]
    if not state["entered"]:
        raise ScenarioActionError(
            "editor.open_via_ui", "the prepared editor did not open", stage="timeout"
        )
    if not state["finished"]:
        raise ScenarioActionError(
            "editor.refinalize_prepared_via_ui",
            "the prepared editor sequence did not finish",
            stage="operation",
        )
    return {
        "dialog_type": type(state["dialog"]).__name__,
        "initial_name": initial_name,
        "renamed_name": renamed_name,
        "observed_transitions": state["observed_transitions"],
        "rejections": state["rejections"],
        "edit_count": state["edit_count"],
        "regeneration_count": state["regeneration_count"],
        "refinalized": True,
    }


def activate_authoritative_execution(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    """Activate a prepared authoritative execution without starting printing."""

    return execute_action(
        context,
        "experiment.activate_authoritative",
        operation,
    )


def drive_authoritative_reload_via_editor(
    context: ScenarioContext,
    *,
    experiment_dir: Path,
    expected_name: str,
    before_activation: Callable[[], Mapping[str, Any]] | None = None,
    after_activation: Callable[[], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Load and activate a paused execution through the shared page driver."""

    from tools.virtual_workflows.page_drivers import ExperimentLoaderDriver

    return ExperimentLoaderDriver(context).load_authoritative_execution(
        experiment_dir,
        expected_name=expected_name,
        before_activation=before_activation,
        after_activation=after_activation,
    )

def validate_reload_boundary(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    return execute_action(context, "validation.reload_boundary", operation)


def lock_execution_for_printing(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    """Cross the durable printing-start lock boundary without a print command."""

    return execute_action(
        context,
        "execution.lock_for_printing",
        operation,
    )


def drive_editor_post_start_lock_and_copy(
    context: ScenarioContext,
    *,
    source_dir: Path,
    source_name: str,
    copy_name: str,
    copy_tolerance_nl: float,
    action_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compatibility delegate for the shared Experiment Editor page driver."""

    from tools.virtual_workflows.page_drivers import ExperimentEditorDriver

    return ExperimentEditorDriver(
        context,
        action_runner=action_runner,
    ).inspect_lock_and_create_editable_copy(
        source_dir=source_dir,
        source_name=source_name,
        copy_name=copy_name,
        copy_tolerance_nl=copy_tolerance_nl,
    )

def validate_prepared_bundle(
    context: ScenarioContext,
    validator: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    validation: dict[str, Any] = {}

    def run() -> Mapping[str, Any]:
        validation.update(dict(validator()))
        return {
            "plan_state": validation.get("plan_state"),
            "eligibility_status": validation.get("eligibility_status"),
        }

    execute_action(context, "validation.prepared_bundle", run)
    return validation


def validate_refinalized_bundle(
    context: ScenarioContext,
    validator: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    validation: dict[str, Any] = {}

    def run() -> Mapping[str, Any]:
        validation.update(dict(validator()))
        return {
            "plan_state": validation.get("plan_state"),
            "eligibility_status": validation.get("eligibility_status"),
            "renamed_name": validation.get("renamed_name"),
        }

    execute_action(context, "validation.refinalized_bundle", run)
    return validation


def reload_authoritative_experiment(
    context: ScenarioContext,
    operation: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    return execute_action(
        context,
        "experiment.reload_authoritative",
        operation,
    )


def capture_failure_screenshot(
    context: ScenarioContext,
    *,
    widget: Any | None = None,
) -> Path:
    """Best-effort failure artifact capture outside the ordinary action stream."""

    if widget is None and context.view is None:
        raise RuntimeError("failure screenshot requires a launched view")
    path = (context.screenshots_dir / "failure.png").resolve()
    if context.screenshots_dir not in path.parents:
        raise RuntimeError("failure screenshot escaped the screenshot directory")
    path.parent.mkdir(parents=True, exist_ok=True)
    image = (widget if widget is not None else context.view).grab()
    if image.isNull() or not image.save(str(path), "PNG"):
        raise RuntimeError("could not capture screenshot failure.png")
    if not path.is_file() or path.stat().st_size <= 0:
        raise RuntimeError("screenshot failure.png is empty")
    context.screenshots["failure"] = path
    return path


def validate_terminal_bundle(
    context: ScenarioContext,
    validator: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    validation: dict[str, Any] = {}

    def run() -> Mapping[str, Any]:
        validation.update(dict(validator()))
        return {
            "terminal_plan_state": validation.get("terminal_plan_state"),
            "completed_well_count": validation.get("completed_well_count"),
        }

    execute_action(context, "validation.terminal_bundle", run)
    return validation


def validate_paused_bundle(
    context: ScenarioContext,
    validator: Callable[[], Mapping[str, Any]],
) -> dict[str, Any]:
    validation: dict[str, Any] = {}

    def run() -> Mapping[str, Any]:
        validation.update(dict(validator()))
        return {
            "plan_state": validation.get("plan_state"),
            "checkpoint_state": validation.get("checkpoint_state"),
            "eligibility_status": validation.get("eligibility_status"),
            "completed_count": validation.get("completed_count"),
        }

    execute_action(context, "validation.paused_bundle", run)
    return validation


def _cleanup_step(
    context: ScenarioContext,
    name: str,
    operation: Callable[[], None],
) -> None:
    try:
        operation()
    except Exception as exc:
        result = CleanupResult(
            name=name,
            status="fail",
            failure_type=type(exc).__name__,
            failure_message=str(exc)[:2000],
        ).to_dict()
    else:
        result = CleanupResult(name=name, status="pass").to_dict()
    context.cleanup_results.append(result)


def _cleanup_application_resources(
    context: ScenarioContext,
    *,
    prefix: str | None,
) -> dict[str, Any]:
    """Attempt every application-owned cleanup phase without closing the run."""

    started_at = len(context.cleanup_results)

    def phase(name: str) -> str:
        return f"{prefix}.{name}" if prefix else name

    if context.stdout_redirect is not None:
        redirect = context.stdout_redirect
        _cleanup_step(
            context,
            phase("stdout_redirect"),
            lambda: redirect.__exit__(None, None, None),
        )
        context.stdout_redirect = None
    else:
        _cleanup_step(context, phase("stdout_redirect"), lambda: None)

    _cleanup_step(
        context,
        phase("dialog_timer"),
        lambda: context.dialog_timer.stop()
        if context.dialog_timer is not None
        else None,
    )

    def remove_filter() -> None:
        if context.app is None or context.paint_filter is None:
            return
        try:
            context.app.removeEventFilter(context.paint_filter)
        except RuntimeError:
            return

    _cleanup_step(context, phase("paint_event_filter"), remove_filter)
    _cleanup_step(
        context,
        phase("instrumentation"),
        lambda: context.instrumentation.restore()
        if context.instrumentation is not None
        else None,
    )
    _cleanup_step(
        context,
        phase("progress_observer"),
        lambda: context.progress_observer.restore()
        if context.progress_observer is not None
        else None,
    )
    _cleanup_step(
        context,
        phase("persistence_io_observer"),
        lambda: context.io_observer.restore()
        if context.io_observer is not None
        else None,
    )
    _cleanup_step(
        context,
        phase("event_loop_probe"),
        lambda: context.probe.stop()
        if context.probe_started and context.probe is not None
        else None,
    )

    machine = context.machine
    _cleanup_step(
        context,
        phase("machine_disconnect"),
        lambda: machine.disconnect_board() if machine is not None else None,
    )
    machine_cleanup = {
        "command_timer_active": bool(
            machine is not None
            and getattr(machine, "_command_timer", None)
            and machine._command_timer.isActive()
        ),
        "connection_timer_active": bool(
            machine is not None
            and getattr(machine, "_connection_timer", None)
            and machine._connection_timer.isActive()
        ),
        "deferred_timer_count": len(
            getattr(machine, "_deferred_timers", set())
            if machine is not None
            else set()
        ),
    }
    context.machine_cleanup = machine_cleanup
    components = context.components
    _cleanup_step(
        context,
        phase("components"),
        lambda: components.close() if components is not None else None,
    )

    def process_deferred_deletes() -> None:
        if context.app is None:
            return
        context.app.processEvents()
        if context.qt_core is None:
            return
        try:
            context.app.sendPostedEvents(
                None,
                context.qt_core.QEvent.Type.DeferredDelete,
            )
            context.app.processEvents()
        except (AttributeError, RuntimeError):
            return

    _cleanup_step(
        context,
        phase("deferred_qt_deletes"),
        process_deferred_deletes,
    )

    pressure_timer_active = False

    def inspect_pressure_timer() -> None:
        nonlocal pressure_timer_active
        if components is None:
            return
        try:
            pressure_timer_active = bool(
                components.view.pressure_box._pressure_render_timer.isActive()
            )
        except RuntimeError:
            pressure_timer_active = False
        if pressure_timer_active:
            raise RuntimeError("pressure render timer remained active after teardown")

    _cleanup_step(
        context,
        phase("pressure_render_timer"),
        inspect_pressure_timer,
    )
    context.pressure_timer_active_after_teardown = pressure_timer_active
    results = context.cleanup_results[started_at:]
    failures = [result for result in results if result["status"] == "fail"]
    evidence = {
        "cleanup_phase_count": len(results),
        "cleanup_results": list(results),
        "machine_cleanup": machine_cleanup,
        "pressure_timer_active": pressure_timer_active,
    }
    if failures:
        raise ScenarioActionError(
            "app.close_simulated_session" if prefix else "scenario.teardown",
            f"{len(failures)} cleanup phase(s) failed",
            stage="cleanup",
            evidence={**evidence, "failures": failures},
        )
    return evidence


def close_simulated_session(
    context: ScenarioContext,
    *,
    session_id: str,
) -> dict[str, Any]:
    """Close one composed application while retaining the scenario context."""

    if not session_id:
        raise ValueError("session_id must be nonempty")

    def run() -> Mapping[str, Any]:
        evidence = _cleanup_application_resources(
            context,
            prefix=session_id,
        )
        for name in (
            "components",
            "dependencies",
            "model",
            "machine",
            "controller",
            "view",
            "experiment_model",
            "instrumentation",
            "progress_observer",
            "io_observer",
            "dialog_timer",
            "paint_filter",
            "stdout_redirect",
        ):
            setattr(context, name, None)
        context.probe_started = False
        return evidence

    def precondition():
        return (
            context.components is not None,
            "application session is not active",
            {"session_id": session_id},
        )

    return execute_action(
        context,
        "app.close_simulated_session",
        run,
        precondition=precondition,
    )


def teardown_scenario(context: ScenarioContext) -> dict[str, Any]:
    """Run the exact cleanup contract once, attempting every phase."""

    if context.closed:
        existing = [
            result
            for result in context.action_results
            if result["action_id"] == "scenario.teardown"
        ]
        return existing[-1] if existing else {}

    try:
        return execute_action(
            context,
            "scenario.teardown",
            lambda: _cleanup_application_resources(context, prefix=None),
            enforce_deadline=False,
        )
    finally:
        context.closed = True


__all__ = [
    "COMPOSED_MULTI_STOCK_ACTION_IDS",
    "COMPOSED_MIXED_MODE_ACTION_IDS",
    "COMPOSED_DISCONNECT_ACTION_IDS",
    "COMPOSED_SOFT_STOP_ACTION_IDS",
    "EXECUTION_PREFLIGHT_SAFEGUARD_ACTION_IDS",
    "PERSISTENCE_SAFEGUARD_ACTION_IDS",
    "ACTION_INTERACTION_SURFACES",
    "ACTION_IDS",
    "AUTHORITATIVE_RELOAD_ACTION_IDS",
    "COMPOSED_SMOKE_ACTION_IDS",
    "EDITOR_LIFECYCLE_ACTION_IDS",
    "InteractionSurface",
    "MULTI_STOCK_LIFECYCLE_ACTION_IDS",
    "NEW_EXPERIMENT_SESSION_ACTION_IDS",
    "PRINT_ARRAY_ACTION_IDS",
    "PRINT_ARRAY_LIFECYCLE_ACTION_IDS",
    "ActionResult",
    "CleanupResult",
    "ScenarioActionError",
    "ScenarioContext",
    "ScenarioDeadline",
    "capture_failure_screenshot",
    "capture_milestone",
    "capture_execution_preflight_boundary",
    "close_simulated_session",
    "connect_machine_ready",
    "activate_authoritative_execution",
    "drive_authoritative_reload_via_editor",
    "drive_editor_create_finalize",
    "drive_execution_preflight_safeguard",
    "drive_editor_post_start_lock_and_copy",
    "drive_editor_prestart_rename_refinalize",
    "enable_pressure_regulation",
    "execute_action",
    "install_dialog_handler",
    "launch_simulated_application",
    "prepare_authoritative_fixture",
    "disconnect_machine_via_ui",
    "request_soft_stop_via_ui",
    "resume_array_via_ui",
    "reload_authoritative_experiment",
    "lock_execution_for_printing",
    "stage_virtual_head",
    "start_array_via_ui",
    "observe_stopped_quiescence",
    "observe_disconnected_quiescence",
    "teardown_scenario",
    "validate_prepared_bundle",
    "validate_paused_bundle",
    "validate_reload_boundary",
    "validate_refinalized_bundle",
    "validate_terminal_bundle",
    "validate_stock_pass_boundary",
    "wait_for_array_state",
    "wait_for_completions",
    "wait_until",
]
