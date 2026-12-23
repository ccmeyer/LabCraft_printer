"""Deterministic D05 history workload, separate from the active experiment and machine data."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from .batch import require


def prepare(session):
    """Create the workload in a new private sibling of the Water experiment."""
    from .d04_development import _external
    root = _external(session) / "history"
    root.mkdir(mode=0o700)
    model = make_model(root)
    stream = populate(model, 0, 96)
    store = model.calibration_memory_store
    require(Path(store.root_dir).resolve(strict=True) == root / "CalibrationMemory"
            and Path(model.experiment_model.experiment_dir_path).resolve(strict=True) == root / "experiment",
            "Redirected D05 history")
    return store, stream


class _DummyStockSolution:
    def __init__(self):
        self.reagent_id = "water"
        self.display_name = "Water"
        self.reagent_family = "aqueous"
        self.glycerol_percent = 0.0
        self.tags = ["baseline"]
        self.notes = ""

    def get_stock_id(self):
        return "Water_0.00_--"

    def get_reagent_name(self):
        return "Water"

    def get_stock_concentration(self):
        return "0.00"


class _DummyPrinterHead:
    def __init__(self, stock_solution):
        self._stock_solution = stock_solution
        self.serial = "PH-001"
        self.printer_head_id = "nozzle_100um_h03"
        self.head_type_id = "nozzle_100um"
        self.display_name = "100 um H03"
        self.nominal_nozzle_diameter_um = 100.0
        self.identity_tags = ["baseline"]
        self.identity_notes = ""
        self.color = "Blue"
        self.calibration_chip = False

    def get_stock_solution(self):
        return self._stock_solution


def make_model(tmp_path, signal=None):
    from CalibrationMemoryStore import CalibrationMemoryStore

    experiment_dir = tmp_path / "experiment"
    experiment_dir.mkdir()
    calibration_path = experiment_dir / "calibration.json"

    stock = _DummyStockSolution()
    printer_head = _DummyPrinterHead(stock)
    rack_model = SimpleNamespace(
        get_gripper_printer_head=lambda: printer_head,
        gripper_slot_number=2,
    )
    experiment_model = SimpleNamespace(
        experiment_dir_path=str(experiment_dir),
        calibration_file_path=str(calibration_path),
        get_calibration_file_path=lambda: str(calibration_path),
    )
    droplet_camera_model = SimpleNamespace(
        get_image_metadata=lambda: (1, 1000, 4300, 1, 30000),
        get_save_root_directory=lambda: str(tmp_path / "droplet_imager_captures"),
        get_active_save_directory=lambda: str(tmp_path / "droplet_imager_captures" / "run_a"),
    )
    machine_model = SimpleNamespace(
        get_current_position_dict=lambda: {"X": 10, "Y": 20, "Z": 30},
        get_print_pulse_width=lambda: 1500,
        get_refuel_pulse_width=lambda: 0,
        get_current_print_pressure=lambda: 1.61,
        get_current_refuel_pressure=lambda: 0.0,
    )
    model = SimpleNamespace(
        machine_state_updated=signal,
        rack_model=rack_model,
        experiment_model=experiment_model,
        droplet_camera_model=droplet_camera_model,
        machine_model=machine_model,
        profile=SimpleNamespace(name="test-profile"),
    )
    model.calibration_memory_store = CalibrationMemoryStore(
        model=model,
        root_dir=str(tmp_path / "CalibrationMemory"),
    )
    return model


def write_online_stream_summary_run(
    store,
    *,
    run_id: str,
    context: dict,
    pressure: float = 1.61,
    pulse_width_us: int = 1500,
    applied_flow_start_offset_us: int = 700,
    learned_flow_start_offset_us: int | None = None,
    applied_tail_start_offset_us: int = 3950,
    learned_tail_start_offset_us: int | None = None,
):
    if learned_flow_start_offset_us is None:
        learned_flow_start_offset_us = int(applied_flow_start_offset_us)
    if learned_tail_start_offset_us is None:
        learned_tail_start_offset_us = int(applied_tail_start_offset_us)
    paths = store.create_run(run_id, context=context, notes=f"online-stream {run_id}")
    result = {
        "condition": {
            "print_pressure_psi": float(pressure),
            "print_pulse_width_us": int(pulse_width_us),
            "emergence_time_us": 3200,
            "stock_solution": "Water",
            "printer_head_id": "PH-001",
        },
        "priors": {
            "source": "default",
            "condition_match": "none",
            "applied_flow_start_offset_us": int(applied_flow_start_offset_us),
            "applied_flow_step_us": 57,
            "applied_flow_delay_count": 15,
            "applied_tail_start_offset_us": int(applied_tail_start_offset_us),
            "applied_tail_coarse_step_us": 100,
            "fallback_reason": "no_prior",
            "warnings": [],
        },
        "flow_phase": {
            "status": "captured",
            "plan": {
                "delay_offsets_from_emergence_us": [
                    700,
                    757,
                    814,
                    871,
                    928,
                    985,
                    1042,
                    1099,
                    1156,
                    1213,
                    1270,
                    1327,
                    1384,
                    1441,
                    1498,
                ],
                "point_count": 15,
            },
            "fit_status": "ok",
            "flow_rate_nl_per_us": 0.0187,
            "flow_fit_delay_start_from_emergence_us": int(learned_flow_start_offset_us),
        },
        "tail_phase": {
            "status": "captured",
            "plan": {
                "coarse_start_offset_us": int(applied_tail_start_offset_us),
                "coarse_step_us": 100,
            },
            "tail_start_delay_from_emergence_us": int(learned_tail_start_offset_us),
        },
        "predicted_stream_duration_us": int(learned_tail_start_offset_us),
        "predicted_volume_nl": 72.6,
        "learned_flow_start_offset_us": int(learned_flow_start_offset_us),
        "learned_tail_start_offset_us": int(learned_tail_start_offset_us),
    }
    summary = {
        "context": context,
        "run_status": "completed",
        "run_timing": {
            "started_at_utc": "2026-04-01T10:00:00Z",
            "ended_at_utc": "2026-04-01T10:05:00Z",
        },
        "notes": f"online-stream {run_id}",
        "phase_counts": {
            "online_stream_calibration": 1,
        },
        "process_results": {
            "online_stream_calibration": {
                "step_count": 1,
                "latest_settings": {"print_width": int(pulse_width_us), "print_pressure": float(pressure)},
                "latest_result": result,
            }
        },
        "artifact_refs": {},
        "source_refs": paths,
        "authoritative_refs": {},
        "last_updated_at_utc": "2026-04-01T10:05:00Z",
    }
    summary["derived_metrics"] = store.aggregator.extract_run_features(summary)
    store.write_run_summary(run_id, summary)


def populate(model, start, end):
    from CalibrationRecordingStore import CalibrationRecordingStore

    store = model.calibration_memory_store
    store.ensure_initialized()
    path = model.experiment_model.calibration_file_path
    context = store.context_builder.build(model=model, calibration_file_path=path)
    recording = CalibrationRecordingStore(Path(path).parent)
    for index in range(start, end):
        session = f"session_{index:04d}"
        write_online_stream_summary_run(store, run_id=session, context=context,
                                         learned_flow_start_offset_us=700 + index)
        summary_path = Path(store.get_run_paths(session)["run_summary_path"])
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        phase = "online_stream_calibration"
        run = recording.start_run(calibration_session_id=session, process_run_id="process_" + session,
                                  process_name="OnlineStreamCalibrationProcess", phase_name=phase,
                                  result_kind="calibration", identity=context)
        data = summary["process_results"][phase]
        recording.append_update(run, {"settings": data["latest_settings"], "result": data["latest_result"]})
        commit = recording.finalize_run(run, outcome="completed")
        summary["authoritative_refs"] = {
            "schema_name": "labcraft.calibration_memory.canonical_session_ref", "schema_version": 1,
            "experiment_dir": str(recording.experiment_dir), "calibration_session_id": session,
            "process_results": [{"result_id": commit.result.result_id,
                                 "result_sha256": commit.result.document["result_sha256"]}],
        }
        store.write_run_summary(session, summary)
    return dict(context=context, target_pulse_width_us=1500, target_print_pressure_psi=1.61)
