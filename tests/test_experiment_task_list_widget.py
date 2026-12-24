from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6 import QtCore, QtTest

from View import ExperimentTaskListWidget


class SignalStub:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for callback in list(self.callbacks):
            callback(*args)


class HeadStub:
    def __init__(self, stock_id, name, *, calibrated=False, calibration_chip=False, printing_mode="droplet"):
        self.stock_id = stock_id
        self.name = name
        self.calibrated = bool(calibrated)
        self.calibration_chip = bool(calibration_chip)
        self.printing_mode = printing_mode

    def get_stock_id(self):
        return self.stock_id

    def get_display_stock_name(self, new_line=False):
        return self.name.replace(" ", "\n") if new_line else self.name

    def get_printing_mode(self):
        return self.printing_mode

    def check_calibration_complete(self):
        return self.calibrated

    def is_calibration_chip(self):
        return self.calibration_chip


class ReactionStub:
    def __init__(self, stock_id, target):
        self.stock_id = stock_id
        self.target = int(target)

    def get_target_droplets_for_stock(self, stock_id):
        return self.target if stock_id == self.stock_id else 0


class WellStub:
    def __init__(self, stock_id, *, target=1, remaining=1):
        self.assigned_reaction = ReactionStub(stock_id, target)
        self._remaining_by_stock = {stock_id: int(remaining)}

    def get_remaining_droplets(self, stock_id):
        return self._remaining_by_stock.get(stock_id, 0)


class ExperimentModelStub:
    def __init__(self, applied_stock_ids=(), manual_refuel_by_stock=None):
        self.experiment_dir_path = "experiment-dir"
        self._applied_stock_ids = set(applied_stock_ids)
        self._manual_refuel_by_stock = dict(manual_refuel_by_stock or {})
        self.applied_imaging_calibration_changed = SignalStub()
        self.manual_refuel_check_changed = SignalStub()

    def get_applied_imaging_calibration(self, *, printer_head=None, **_kwargs):
        stock_id = printer_head.get_stock_id() if printer_head is not None else None
        if stock_id in self._applied_stock_ids:
            return {
                "run_id": f"run-{stock_id}",
                "stock_id": stock_id,
                "printing_mode": printer_head.get_printing_mode(),
            }
        return None

    def validate_manual_refuel_check_for_print(self, *, printer_head=None, machine_model=None, **_kwargs):
        stock_id = printer_head.get_stock_id() if printer_head is not None else None
        result = self._manual_refuel_by_stock.get(stock_id)
        if isinstance(result, dict):
            return dict(result)
        return {"ok": True, "code": "not_required", "message": ""}


class MachineModelStub:
    machine_state_updated = SignalStub()
    motor_state_changed = SignalStub()
    home_status_signal = SignalStub()
    regulation_state_changed = SignalStub()

    def __init__(self, *, connected=True, enabled=True, homed=True, pressure=True):
        self.machine_state_updated = SignalStub()
        self.motor_state_changed = SignalStub()
        self.home_status_signal = SignalStub()
        self.regulation_state_changed = SignalStub()
        self.connected = bool(connected)
        self.enabled = bool(enabled)
        self.homed = bool(homed)
        self.regulating_print_pressure = bool(pressure)

    def is_connected(self):
        return self.connected

    def motors_are_enabled(self):
        return self.enabled

    def motors_are_homed(self):
        return self.homed


def _make_widget(
    qapp,
    *,
    assigned=True,
    connected=True,
    enabled=True,
    homed=True,
    pressure=True,
    plate_calibrated=True,
    queue_idle=True,
    active_stock=None,
    calibrated_stock_ids=(),
    applied_stock_ids=(),
    progress_by_stock=None,
    preflight=None,
    refuel_preflight=None,
    array_state="idle",
    calibration_summary_rows=None,
    printing_modes=None,
    manual_refuel_by_stock=None,
    completed_view=False,
):
    if progress_by_stock is None:
        progress_by_stock = {"stock-a": [1, 1], "stock-b": [1]}
    if preflight is None:
        preflight = {"ok": True}
    if refuel_preflight is None:
        refuel_preflight = {"ok": True, "code": "not_required", "message": ""}
    printing_modes = dict(printing_modes or {})

    heads = {
        "stock-a": HeadStub(
            "stock-a",
            "Reagent A",
            calibrated="stock-a" in calibrated_stock_ids,
            printing_mode=printing_modes.get("stock-a", "droplet"),
        ),
        "stock-b": HeadStub(
            "stock-b",
            "Reagent B",
            calibrated="stock-b" in calibrated_stock_ids,
            printing_mode=printing_modes.get("stock-b", "droplet"),
        ),
    }
    active_head = heads.get(active_stock)
    wells = []
    if assigned:
        for stock_id, remaining_values in progress_by_stock.items():
            for remaining in remaining_values:
                wells.append(WellStub(stock_id, target=1, remaining=remaining))

    model = SimpleNamespace()
    model.is_completed_execution_view_active = lambda: bool(completed_view)
    model.get_completed_execution_display_heads = lambda: tuple(heads.values())
    model.experiment_model = ExperimentModelStub(
        applied_stock_ids,
        manual_refuel_by_stock=manual_refuel_by_stock,
    )
    model.machine_model = MachineModelStub(
        connected=connected,
        enabled=enabled,
        homed=homed,
        pressure=pressure,
    )
    model.reaction_collection = SimpleNamespace(is_empty=lambda: not assigned)
    model.well_plate = SimpleNamespace(
        get_all_wells=lambda: list(wells),
        check_calibration_applied=lambda: bool(plate_calibrated),
        well_state_changed_signal=SignalStub(),
        clear_all_wells_signal=SignalStub(),
        plate_format_changed_signal=SignalStub(),
    )
    model.rack_model = SimpleNamespace(
        get_gripper_printer_head=lambda: active_head,
        gripper_printer_head=active_head,
        slots=[],
        gripper_updated=SignalStub(),
        slot_updated=SignalStub(),
    )
    model.printer_head_manager = SimpleNamespace(
        printer_heads=list(heads.values()),
        get_unassigned_printer_heads=lambda: [],
    )
    model.experiment_loaded = SignalStub()
    calibration_manager = SimpleNamespace(
        calibrationCompleted=SignalStub(),
        calibrationStageChanged=SignalStub(),
        characterizationSummaryUpdated=SignalStub(),
    )
    calibration_manager.summary_rows = list(calibration_summary_rows or [])
    calibration_manager.get_characterization_summary_rows = lambda: list(calibration_manager.summary_rows)
    model.calibration_manager = calibration_manager

    command_queue = SimpleNamespace(
        queue_updated=SignalStub(),
        commands_completed=SignalStub(),
    )
    controller = SimpleNamespace(
        check_if_all_completed=Mock(return_value=queue_idle),
        get_array_run_state=Mock(return_value=array_state),
        get_print_array_imaging_calibration_preflight=Mock(return_value=preflight),
        get_print_array_refuel_check_preflight=Mock(return_value=refuel_preflight),
        array_state_changed=SignalStub(),
        array_complete=SignalStub(),
        machine=SimpleNamespace(command_queue=command_queue),
        print_array=Mock(),
        pick_up_printer_head=Mock(),
        drop_off_printer_head=Mock(),
    )
    main_window = SimpleNamespace(
        color_dict={
            "darker_gray": "#111111",
            "dark_gray": "#333333",
            "light_gray": "#cccccc",
        }
    )

    widget = ExperimentTaskListWidget(main_window, model, controller)
    qapp.processEvents()
    return widget, model, controller, heads


def _wait_for_debounced_refresh(qapp):
    QtTest.QTest.qWait(ExperimentTaskListWidget.REFRESH_DEBOUNCE_MS + 50)
    qapp.processEvents()


def _count_layout_clears(widget):
    clear_calls = []
    original_clear_layout = widget._clear_layout

    def counted_clear_layout(layout):
        clear_calls.append("clear")
        return original_clear_layout(layout)

    widget._clear_layout = counted_clear_layout
    return clear_calls


def _spy_method(widget, name):
    calls = []
    original = getattr(widget, name)

    def wrapper(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    setattr(widget, name, wrapper)
    return calls


def _summary_row(**overrides):
    row = {
        "run_id": "run-1",
        "source_run_id": "run-1",
        "source_phase_key": "droplet_search",
        "source_step_index": 0,
        "source_pressure_index": None,
        "phase": "search",
        "pw_us": 2500,
        "pressure_psi": 0.75,
        "delay_us": 5000,
        "printing_mode": "droplet",
        "valid": True,
    }
    row.update(overrides)
    return row


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({"assigned": False}, "Next: Load or create an experiment"),
        ({"connected": False}, "Next: Connect to the machine"),
        ({"enabled": False}, "Next: Enable motors"),
        ({"homed": False}, "Next: Home motors"),
        ({"pressure": False}, "Next: Start pressure regulation"),
        ({"plate_calibrated": False}, "Next: Apply plate calibration"),
    ],
)
def test_global_readiness_selects_first_missing_step(qapp, kwargs, expected):
    widget, _model, _controller, _heads = _make_widget(qapp, **kwargs)

    assert widget.next_label.text() == expected
    assert widget._sections["global"]["button"].isChecked() is True


def test_global_readiness_does_not_show_command_queue_idle(qapp):
    widget, _model, _controller, _heads = _make_widget(qapp, queue_idle=False)

    global_tasks = widget._global_tasks()

    assert "queue_idle" not in {task["key"] for task in global_tasks}
    assert widget.next_label.text() == "Next: Load printer head for Reagent A"


def test_refresh_debounce_interval_is_500_ms(qapp):
    widget, _model, _controller, _heads = _make_widget(qapp)

    assert widget.REFRESH_DEBOUNCE_MS == 500
    assert widget._refresh_timer.interval() == 500


def test_active_head_auto_expands_and_inactive_manual_expansion_persists(qapp):
    widget, _model, _controller, _heads = _make_widget(qapp, active_stock="stock-a")

    assert widget._sections["head:stock-a"]["button"].isChecked() is True
    assert widget._sections["head:stock-b"]["button"].isChecked() is False

    widget._sections["head:stock-b"]["button"].setChecked(True)
    widget._sections["head:stock-a"]["button"].setChecked(False)
    widget.refresh()

    assert widget._sections["head:stock-a"]["button"].isChecked() is True
    assert widget._sections["head:stock-b"]["button"].isChecked() is True


def test_head_header_shows_task_and_well_progress(qapp):
    widget, _model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [0, 1], "stock-b": [1]},
    )

    header = widget._sections["head:stock-a"]["button"].text()

    assert "Reagent A" in header
    assert "3/5" in header
    assert "1/2 wells" in header
    assert "Loaded" in header


def test_printed_well_progress_updates_only_loaded_head_header(qapp):
    widget, model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1, 1], "stock-b": [1]},
        array_state="running",
    )
    full_rebuild_calls = _spy_method(widget, "_full_rebuild")
    section_update_calls = _spy_method(widget, "_update_head_section")
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")
    clear_calls = _count_layout_clears(widget)

    for well in model.well_plate.get_all_wells():
        if "stock-a" in well._remaining_by_stock:
            well._remaining_by_stock["stock-a"] = 0
            break

    model.well_plate.well_state_changed_signal.emit("A1")
    _wait_for_debounced_refresh(qapp)

    assert full_rebuild_calls == []
    assert section_update_calls == []
    assert clear_calls == []
    assert [call[0]["key"] for call in progress_update_calls] == ["stock-a"]
    assert "1/2 wells" in widget._sections["head:stock-a"]["button"].text()


def test_progress_for_one_head_does_not_retitle_other_head(qapp):
    widget, model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1, 1], "stock-b": [1]},
    )
    stock_b_header = widget._sections["head:stock-b"]["button"].text()
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")

    for well in model.well_plate.get_all_wells():
        if "stock-a" in well._remaining_by_stock:
            well._remaining_by_stock["stock-a"] = 0
            break

    widget.refresh()

    assert [call[0]["key"] for call in progress_update_calls] == ["stock-a"]
    assert widget._sections["head:stock-b"]["button"].text() == stock_b_header


def test_missing_calibration_highlights_calibration_as_next_head_task(qapp):
    widget, _model, _controller, heads = _make_widget(qapp, active_stock="stock-a")

    context = widget._head_context(heads["stock-a"])

    assert widget.next_label.text() == "Next: Calibrate printer head for Reagent A"
    assert context["current_task"]["key"] == "calibrate"
    assert context["current_task"]["state"] == "current"


def test_applied_calibration_with_remaining_wells_highlights_print(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [0, 1]},
    )

    context = widget._head_context(heads["stock-a"])

    assert widget.next_label.text() == "Next: Print array for Reagent A"
    assert context["current_task"]["key"] == "print"
    assert context["current_task"]["state"] == "current"


@pytest.fixture
def calibrated_guide(qapp, experiment_model_factory):
    from test_execution_two_stock_workflow import _apply
    from test_initial_execution_plan_integration import _configure_choice_two_stock_execution

    runtime = experiment_model_factory()
    experiment = _configure_choice_two_stock_execution(runtime)
    experiment.ensure_execution_resume_checkpoint()
    low, high = sorted(
        (s for s in experiment.get_execution_plan_snapshot().stocks if s.option_name == "Signal A"),
        key=lambda stock: stock.concentration,
    )
    _apply(experiment, high, 40.0)
    _apply(experiment, low, 140.0, mode="stream")
    widget, model, controller, heads = _make_widget(qapp, active_stock="stock-a")
    model.experiment_model = experiment
    model.well_plate.get_all_wells = runtime.well_plate.get_all_wells
    for head, stock in zip(heads.values(), (high, low)):
        head.stock_id = stock.stock_id
        head.printer_head_id = "head-" + stock.stock_id
    heads["stock-b"].printing_mode = "stream"
    return widget, experiment, controller


def test_guide_shares_one_validated_read_across_heads_and_stream_checks(calibrated_guide, monkeypatch):
    import Model

    widget, _experiment, controller = calibrated_guide
    expected = [widget._head_context(head) for head in widget._discover_heads()]
    controller.get_print_array_imaging_calibration_preflight.reset_mock()
    controller.get_print_array_refuel_check_preflight.reset_mock()
    loader = Mock(wraps=Model.load_execution_calibrations)
    monkeypatch.setattr(Model, "load_execution_calibrations", loader)
    snapshot = widget._build_guide_snapshot()
    assert snapshot["head_contexts"] == expected
    assert [row["applied"] for row in snapshot["head_contexts"]] == [True, True]
    stream = snapshot["head_contexts"][1]
    task = next(row for row in stream["tasks"] if row["key"] == "manual_refuel")
    assert task["preflight_code"] == "required_refuel_check"
    controller.get_print_array_imaging_calibration_preflight.assert_called_once()
    controller.get_print_array_refuel_check_preflight.assert_called_once()
    assert loader.call_count == 1
    assert widget._build_guide_snapshot() == snapshot
    assert loader.call_count == 2


def test_active_head_preflight_rechecks_the_file_during_a_guide_snapshot(calibrated_guide):
    from ExecutionCalibrationStore import ExecutionCalibrationDocument, save_execution_calibrations
    from PrintHeadPreflight import check_imaging_calibration

    widget, experiment, controller = calibrated_guide
    observed = []

    def replace_then_check():
        save_execution_calibrations(
            experiment.execution_calibrations_file_path,
            ExecutionCalibrationDocument(plan_id=experiment.get_execution_plan_snapshot().plan_id),
        )
        result = check_imaging_calibration(widget.model)
        observed.append(result)
        return result

    controller.get_print_array_imaging_calibration_preflight.side_effect = replace_then_check
    snapshot = widget._build_guide_snapshot()
    assert [row["applied"] for row in snapshot["head_contexts"]] == [True, True]
    assert [result["code"] for result in observed] == ["missing_record"]
    assert snapshot["blocking_text"] == observed[0]["message"]
    widget.refresh()
    assert widget.next_label.text() == "Next: Calibrate printer head for Reagent A"


def test_print_blocks_if_calibration_becomes_unreadable_between_heads(calibrated_guide, monkeypatch):
    import Model
    from PrintHeadPreflight import check_imaging_calibration

    widget, experiment, controller = calibrated_guide
    widget.model.printer_head_manager.printer_heads.reverse()
    path = Path(experiment.execution_calibrations_file_path)
    malformed = path.with_suffix(".invalid")
    malformed.write_text("{", encoding="utf-8")
    load = Model.load_execution_calibrations

    def read_then_replace(source):
        document = load(source)
        if malformed.exists():
            malformed.replace(path)
        return document

    loader = Mock(side_effect=read_then_replace)
    monkeypatch.setattr(Model, "load_execution_calibrations", loader)
    controller.get_print_array_imaging_calibration_preflight.side_effect = (
        lambda: check_imaging_calibration(widget.model)
    )
    snapshot = widget._build_guide_snapshot()
    inactive, active = snapshot["head_contexts"]
    assert not inactive["is_active"] and active["is_active"]
    assert inactive["applied"] and active["applied"]
    assert loader.call_count == 2
    task = active["current_task"]
    assert task["key"] == "print" and task["state"] == "blocked"
    assert "calibration is unavailable" in task["blocking"].lower()
    assert snapshot["blocking_text"] == task["blocking"]


def test_guide_does_not_reuse_a_prior_refresh_after_file_changes(calibrated_guide, monkeypatch):
    import Model
    from ExecutionCalibrationStore import ExecutionCalibrationDocument, save_execution_calibrations

    widget, experiment, _controller = calibrated_guide
    path = Path(experiment.execution_calibrations_file_path)
    valid = Model.load_execution_calibrations(path)
    loader = Mock(wraps=Model.load_execution_calibrations)
    monkeypatch.setattr(Model, "load_execution_calibrations", loader)

    def refresh(applied, reads=1):
        loader.reset_mock()
        rows = widget._build_guide_snapshot()["head_contexts"]
        assert [row["applied"] for row in rows] == [applied, applied]
        assert loader.call_count == reads

    refresh(True)
    path.write_text("{}", encoding="utf-8")
    refresh(False)
    path.rename(path.with_suffix(".missing"))
    refresh(False, reads=0)
    save_execution_calibrations(
        path, ExecutionCalibrationDocument(plan_id="fa0f6de3-e731-40a5-9102-b53f0fd85762")
    )
    refresh(False)
    assert "different plan ID" in experiment.get_execution_plan_sync_error()
    save_execution_calibrations(path, ExecutionCalibrationDocument(plan_id=valid.plan_id))
    refresh(False)
    assert "Missing execution calibration record" in experiment.get_execution_plan_sync_error()
    save_execution_calibrations(path, valid)
    refresh(True)


def test_print_preflight_message_is_contextual_blocking_text(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        preflight={"ok": False, "message": "Print pressure does not match the applied calibration."},
    )

    context = widget._head_context(heads["stock-a"])

    assert context["current_task"]["key"] == "print"
    assert context["current_task"]["state"] == "blocked"
    assert widget.blocking_label.text() == "Print pressure does not match the applied calibration."


@pytest.mark.parametrize(
    "code",
    [
        "required_refuel_check",
        "deferred_refuel_check",
        "missing_refuel_check",
        "stale_refuel_check",
    ],
)
def test_stream_refuel_preflight_blocks_before_print(qapp, code):
    message = f"{code} message"
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        printing_modes={"stock-a": "stream"},
        refuel_preflight={"ok": False, "code": code, "message": message},
    )

    context = widget._head_context(heads["stock-a"])
    task_keys = [task["key"] for task in context["tasks"]]

    assert task_keys.index("manual_refuel") < task_keys.index("print")
    assert context["current_task"]["key"] == "manual_refuel"
    assert context["current_task"]["state"] == "blocked"
    assert widget.next_label.text() == "Next: Manual refuel check for Reagent A"
    assert widget.blocking_label.text() == message


def test_passed_stream_refuel_check_marks_task_done_and_allows_print(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        printing_modes={"stock-a": "stream"},
        refuel_preflight={"ok": True, "code": "passed_refuel_check", "message": "Manual refuel passed."},
    )

    context = widget._head_context(heads["stock-a"])
    tasks_by_key = {task["key"]: task for task in context["tasks"]}

    assert tasks_by_key["manual_refuel"]["state"] == "done"
    assert context["current_task"]["key"] == "print"
    assert widget.next_label.text() == "Next: Print array for Reagent A"


@pytest.mark.parametrize(
    "printing_mode, refuel_preflight",
    [
        ("droplet", {"ok": True, "code": "not_required", "message": ""}),
        ("stream", {"ok": True, "code": "not_required", "message": ""}),
    ],
)
def test_not_required_refuel_preflight_does_not_add_manual_task(qapp, printing_mode, refuel_preflight):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        printing_modes={"stock-a": printing_mode},
        refuel_preflight=refuel_preflight,
    )

    context = widget._head_context(heads["stock-a"])

    assert "manual_refuel" not in {task["key"] for task in context["tasks"]}
    assert context["current_task"]["key"] == "print"


def test_manual_refuel_check_signal_refreshes_active_head_section(qapp):
    widget, model, controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        printing_modes={"stock-a": "stream"},
        refuel_preflight={
            "ok": False,
            "code": "required_refuel_check",
            "message": "Manual refuel check is required.",
        },
    )
    assert widget._head_context(heads["stock-a"])["current_task"]["key"] == "manual_refuel"

    full_rebuild_calls = _spy_method(widget, "_full_rebuild")
    global_update_calls = _spy_method(widget, "_update_global_section")
    head_update_calls = _spy_method(widget, "_update_head_section")
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")
    controller.get_print_array_refuel_check_preflight.return_value = {
        "ok": True,
        "code": "passed_refuel_check",
        "message": "Manual refuel passed.",
    }

    model.experiment_model.manual_refuel_check_changed.emit({"stock_id": "stock-a"})
    _wait_for_debounced_refresh(qapp)

    assert full_rebuild_calls == []
    assert global_update_calls == []
    assert progress_update_calls == []
    assert [call[0]["key"] for call in head_update_calls] == ["stock-a"]
    assert widget._head_context(heads["stock-a"])["current_task"]["key"] == "print"
    assert widget.next_label.text() == "Next: Print array for Reagent A"


def test_saved_manual_refuel_status_drives_workflow_guide_after_reload(qapp):
    widget, model, controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        printing_modes={"stock-a": "stream"},
        manual_refuel_by_stock={
            "stock-a": {
                "ok": False,
                "code": "stale_refuel_check",
                "message": "Saved manual refuel check is stale.",
            }
        },
    )
    controller.get_print_array_refuel_check_preflight.side_effect = (
        lambda: model.experiment_model.validate_manual_refuel_check_for_print(
            printer_head=heads["stock-a"],
            machine_model=model.machine_model,
        )
    )

    widget.refresh()
    context = widget._head_context(heads["stock-a"])

    assert context["current_task"]["key"] == "manual_refuel"
    assert context["current_task"]["state"] == "blocked"
    assert widget.blocking_label.text() == "Saved manual refuel check is stale."


def test_queue_busy_is_contextual_print_blocker_only(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        queue_idle=False,
    )

    context = widget._head_context(heads["stock-a"])

    assert widget.next_label.text() == "Next: Print array for Reagent A"
    assert context["current_task"]["key"] == "print"
    assert context["current_task"]["state"] == "blocked"
    assert widget.blocking_label.text() == "The command queue must finish before printing."


def test_commands_completed_does_not_refresh_contextual_blocker(qapp):
    widget, _model, controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        queue_idle=False,
    )
    assert widget._head_context(heads["stock-a"])["current_task"]["state"] == "blocked"
    assert widget.blocking_label.text() == "The command queue must finish before printing."

    clear_calls = _count_layout_clears(widget)
    controller.check_if_all_completed.return_value = True
    controller.machine.command_queue.commands_completed.emit()
    _wait_for_debounced_refresh(qapp)

    assert clear_calls == []
    assert widget.blocking_label.text() == "The command queue must finish before printing."


def test_applied_calibration_signal_refreshes_guide(qapp):
    widget, model, _controller, heads = _make_widget(qapp, active_stock="stock-a")
    assert widget.next_label.text() == "Next: Calibrate printer head for Reagent A"

    model.experiment_model._applied_stock_ids.add("stock-a")
    model.experiment_model.applied_imaging_calibration_changed.emit({"stock_id": "stock-a"})
    _wait_for_debounced_refresh(qapp)

    context = widget._head_context(heads["stock-a"])
    assert context["current_task"]["key"] == "print"
    assert widget.next_label.text() == "Next: Print array for Reagent A"


def test_applied_calibration_updates_only_active_head_section(qapp):
    widget, model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibrated_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1], "stock-b": [1]},
    )
    assert widget.next_label.text() == "Next: Apply calibration to experiment for Reagent A"

    full_rebuild_calls = _spy_method(widget, "_full_rebuild")
    global_update_calls = _spy_method(widget, "_update_global_section")
    head_update_calls = _spy_method(widget, "_update_head_section")
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")

    model.experiment_model._applied_stock_ids.add("stock-a")
    model.experiment_model.applied_imaging_calibration_changed.emit({"stock_id": "stock-a"})
    _wait_for_debounced_refresh(qapp)

    assert full_rebuild_calls == []
    assert global_update_calls == []
    assert progress_update_calls == []
    assert [call[0]["key"] for call in head_update_calls] == ["stock-a"]
    assert widget.next_label.text() == "Next: Print array for Reagent A"


def test_queue_updated_does_not_refresh_contextual_blocker(qapp):
    widget, _model, controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        queue_idle=False,
    )
    assert widget._head_context(heads["stock-a"])["current_task"]["state"] == "blocked"
    assert widget.blocking_label.text() == "The command queue must finish before printing."

    clear_calls = _count_layout_clears(widget)
    controller.check_if_all_completed.return_value = True
    for _ in range(10):
        controller.machine.command_queue.queue_updated.emit()

    qapp.processEvents()
    assert clear_calls == []

    _wait_for_debounced_refresh(qapp)

    assert clear_calls == []
    assert widget.blocking_label.text() == "The command queue must finish before printing."


def test_calibration_completed_does_not_refresh_guide(qapp):
    widget, model, _controller, _heads = _make_widget(qapp, active_stock="stock-a")
    clear_calls = _count_layout_clears(widget)

    model.calibration_manager.calibrationCompleted.emit()
    _wait_for_debounced_refresh(qapp)

    assert clear_calls == []


def test_unchanged_calibration_summary_update_does_not_refresh_guide(qapp):
    widget, model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        calibration_summary_rows=[_summary_row()],
    )
    clear_calls = _count_layout_clears(widget)

    model.calibration_manager.characterizationSummaryUpdated.emit()
    _wait_for_debounced_refresh(qapp)

    assert clear_calls == []


def test_new_calibration_summary_row_refreshes_guide(qapp):
    widget, model, _controller, heads = _make_widget(qapp, active_stock="stock-a")
    assert widget.next_label.text() == "Next: Calibrate printer head for Reagent A"

    clear_calls = _count_layout_clears(widget)
    model.calibration_manager.summary_rows.append(_summary_row())
    model.calibration_manager.characterizationSummaryUpdated.emit()

    qapp.processEvents()
    assert clear_calls == []

    _wait_for_debounced_refresh(qapp)

    context = widget._head_context(heads["stock-a"])
    assert clear_calls == ["clear"]
    assert context["current_task"]["key"] == "apply"
    assert widget.next_label.text() == "Next: Apply calibration to experiment for Reagent A"


def test_machine_readiness_change_updates_only_run_readiness(qapp):
    widget, model, _controller, _heads = _make_widget(qapp, connected=False)
    assert widget.next_label.text() == "Next: Connect to the machine"

    full_rebuild_calls = _spy_method(widget, "_full_rebuild")
    global_update_calls = _spy_method(widget, "_update_global_section")
    head_update_calls = _spy_method(widget, "_update_head_section")
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")

    model.machine_model.connected = True
    widget.refresh()

    assert full_rebuild_calls == []
    assert len(global_update_calls) == 1
    assert head_update_calls == []
    assert progress_update_calls == []
    assert widget.next_label.text() == "Next: Load printer head for Reagent A"


def test_motor_enable_signal_refreshes_run_readiness(qapp):
    widget, model, _controller, _heads = _make_widget(qapp, enabled=False, homed=False)
    assert widget.next_label.text() == "Next: Enable motors"

    model.machine_model.enabled = True
    model.machine_model.motor_state_changed.emit(True)
    _wait_for_debounced_refresh(qapp)

    rows = {row["label"]: row["state"] for row in widget._global_task_rows()}
    assert rows["Motors enabled"] == "done"
    assert rows["Motors homed"] == "current"
    assert widget.next_label.text() == "Next: Home motors"


def test_head_list_change_full_rebuilds_and_preserves_active_auto_expansion(qapp):
    widget, model, _controller, _heads = _make_widget(qapp, active_stock="stock-a")
    full_rebuild_calls = _spy_method(widget, "_full_rebuild")

    model.printer_head_manager.printer_heads.append(HeadStub("stock-c", "Reagent C"))
    widget.refresh()

    assert len(full_rebuild_calls) == 1
    assert widget._sections["head:stock-a"]["button"].isChecked() is True
    assert "head:stock-c" in widget._sections


def test_unchanged_refresh_skips_full_layout_rebuild(qapp):
    widget, _model, _controller, _heads = _make_widget(qapp)
    clear_calls = []
    original_clear_layout = widget._clear_layout

    def counted_clear_layout(layout):
        clear_calls.append("clear")
        return original_clear_layout(layout)

    widget._clear_layout = counted_clear_layout

    widget.refresh()

    assert clear_calls == []


def test_calibration_stage_changes_do_not_refresh_guide(qapp):
    widget, model, _controller, _heads = _make_widget(qapp, active_stock="stock-a")
    clear_calls = []
    original_clear_layout = widget._clear_layout

    def counted_clear_layout(layout):
        clear_calls.append("clear")
        return original_clear_layout(layout)

    widget._clear_layout = counted_clear_layout

    model.calibration_manager.calibrationStageChanged.emit("stage")
    _wait_for_debounced_refresh(qapp)

    assert clear_calls == []


def test_running_print_array_is_in_progress_not_blocked(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        queue_idle=False,
        array_state="running",
    )

    context = widget._head_context(heads["stock-a"])

    assert widget.next_label.text() == "Next: Printing array for Reagent A"
    assert context["current_task"]["key"] == "print"
    assert context["current_task"]["state"] == "in_progress"


def test_stop_requested_print_array_shows_stopping_guidance(qapp):
    widget, _model, controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1]},
        queue_idle=False,
        array_state="running",
    )
    assert widget.next_label.text() == "Next: Printing array for Reagent A"

    controller.get_array_run_state.return_value = "stop_requested"
    controller.array_state_changed.emit("stop_requested")
    _wait_for_debounced_refresh(qapp)

    context = widget._head_context(heads["stock-a"])

    assert widget.next_label.text() == "Next: Stopping after current well for Reagent A"
    assert context["current_task"]["key"] == "print"
    assert context["current_task"]["state"] == "stopping"


def test_printed_active_head_highlights_dropoff_and_keeps_recheck_optional(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [0, 0]},
    )

    context = widget._head_context(heads["stock-a"])
    tasks_by_key = {task["key"]: task for task in context["tasks"]}

    assert widget.next_label.text() == "Next: Drop off printer head for Reagent A"
    assert context["current_task"]["key"] == "dropoff"
    assert tasks_by_key["recheck"]["state"] == "optional"


def test_print_completion_boundary_rebuilds_only_active_head_section(qapp):
    widget, model, _controller, _heads = _make_widget(
        qapp,
        active_stock="stock-a",
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [1], "stock-b": [1]},
    )
    assert widget.next_label.text() == "Next: Print array for Reagent A"

    full_rebuild_calls = _spy_method(widget, "_full_rebuild")
    global_update_calls = _spy_method(widget, "_update_global_section")
    head_update_calls = _spy_method(widget, "_update_head_section")
    progress_update_calls = _spy_method(widget, "_update_head_progress_header")

    for well in model.well_plate.get_all_wells():
        if "stock-a" in well._remaining_by_stock:
            well._remaining_by_stock["stock-a"] = 0
            break

    widget.refresh()

    assert full_rebuild_calls == []
    assert global_update_calls == []
    assert progress_update_calls == []
    assert [call[0]["key"] for call in head_update_calls] == ["stock-a"]
    assert widget.next_label.text() == "Next: Drop off printer head for Reagent A"


def test_printed_dropped_off_head_is_complete(qapp):
    widget, _model, _controller, heads = _make_widget(
        qapp,
        active_stock=None,
        calibrated_stock_ids={"stock-a"},
        applied_stock_ids={"stock-a"},
        progress_by_stock={"stock-a": [0, 0]},
    )

    context = widget._head_context(heads["stock-a"])

    assert context["current_task"] is None
    assert context["done_count"] == context["total_count"]
    assert "Complete" in widget._sections["head:stock-a"]["button"].text()


def test_all_printed_and_dropped_off_heads_show_experiment_complete_even_if_queue_busy(qapp):
    widget, _model, _controller, _heads = _make_widget(
        qapp,
        active_stock=None,
        calibrated_stock_ids={"stock-a", "stock-b"},
        applied_stock_ids={"stock-a", "stock-b"},
        progress_by_stock={"stock-a": [0, 0], "stock-b": [0]},
        queue_idle=False,
    )

    assert widget.next_label.text() == "Next: Experiment complete"
    assert widget.blocking_label.text() == ""


def test_completed_read_only_projection_reports_complete_without_machine_readiness(qapp):
    widget, _model, controller, heads = _make_widget(
        qapp,
        connected=False,
        enabled=False,
        homed=False,
        pressure=False,
        plate_calibrated=False,
        queue_idle=False,
        active_stock="stock-a",
        progress_by_stock={"stock-a": [0, 0], "stock-b": [0]},
        completed_view=True,
    )

    contexts = [widget._head_context(head) for head in heads.values()]

    assert widget.next_label.text() == "Next: Experiment complete"
    assert widget.blocking_label.text() == ""
    assert all(context["current_task"] is None for context in contexts)
    assert all(context["done_count"] == context["total_count"] for context in contexts)
    controller.print_array.assert_not_called()
    controller.pick_up_printer_head.assert_not_called()
    controller.drop_off_printer_head.assert_not_called()


def test_refresh_does_not_trigger_hardware_actions(qapp):
    widget, _model, controller, _heads = _make_widget(qapp, active_stock="stock-a")

    widget.refresh()

    controller.print_array.assert_not_called()
    controller.pick_up_printer_head.assert_not_called()
    controller.drop_off_printer_head.assert_not_called()


def test_section_headers_do_not_emit_stylesheet_parse_warning(qapp):
    if not hasattr(QtCore, "qInstallMessageHandler"):
        pytest.skip("Qt message handler is unavailable")
    messages = []
    old_handler = QtCore.qInstallMessageHandler(
        lambda _mode, _context, message: messages.append(str(message))
    )
    try:
        _make_widget(qapp, active_stock="stock-a")
        qapp.processEvents()
    finally:
        QtCore.qInstallMessageHandler(old_handler)

    assert not any("Could not parse stylesheet" in message for message in messages)
