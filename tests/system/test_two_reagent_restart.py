"""Qt SIL recovery of a canceled B dispense across an application restart."""

from dataclasses import replace
import json
from pathlib import Path

import pytest

from tools.virtual_workflows.actions import InteractionSurface, capture_milestone, resume_array_via_ui
from tools.virtual_workflows.authoritative_evidence import (
    authoritative_loaded_boundary, capture_authoritative_bundle, compare_directories,
    snapshot_directory,
)
from tools.virtual_workflows.composition import JourneyRuntime
from tools.virtual_workflows.dispense_counts import capture_count_snapshot, intent_and_simulator_counts
from tools.virtual_workflows.execution_observer import ExecutionObserver
from tools.virtual_workflows.harness import AutomationHarness, AutomationHarnessConfig
from tools.virtual_workflows.journey_phases import (
    EditorPreparationSpec, _verify_withdrawal, complete_two_reagent_session, machine_startup_steps,
    prepare_persisted_head_for_resume, run_editor_preparation, run_stock_passes,
)
from tools.virtual_workflows.journeys import (
    MULTI_STOCK_DEFINITION, _connect_execution_signals, _editor_specification,
    _install_fixture_print_profiles, _multi_passes,
)
from tools.virtual_workflows.matrices import (
    CALIBRATION_REQUANTIZATION_MATRIX_ID, REQUANTIZATION_WELL_IDS,
    TWO_REAGENT_ISOLATION_CASE, TWO_REAGENT_STOCK_IDS, build_case_fixture,
)
from tools.virtual_workflows.page_drivers import ArrayDriver, ExperimentLoaderDriver, MachineControlsDriver, RackDriver


def _counts(rows):
    return {(row["stock_id"], row["well_id"]): row["droplets"] for row in rows}


def _completed_commands(lifecycle, *, canceled_sequences=()):
    completed = set(lifecycle["completions"])
    assert len(completed) == len(lifecycle["completions"])
    attaches = [row for row in lifecycle["attachments"] if row["intent_id"] in completed]
    sequences = {row["command_seq32"] for row in attaches}
    canceled = set(canceled_sequences)
    assert not sequences & canceled
    assert {row["command_seq32"] for row in lifecycle["simulator_dispenses"]} == sequences | canceled
    assert all(row["status"] == "Canceled" for row in lifecycle["simulator_dispenses"]
               if row["command_seq32"] in canceled)
    assert {row["command_seq32"] for row in lifecycle["attachments"]} == sequences | canceled
    assert {row["intent_id"] for row in lifecycle["begins"]} == {
        row["intent_id"] for row in lifecycle["attachments"]
    }
    projected = {
        **lifecycle,
        "begins": [row for row in lifecycle["begins"] if row["intent_id"] in completed],
        "attachments": attaches,
        "simulator_dispenses": [row for row in lifecycle["simulator_dispenses"] if row["command_seq32"] in sequences],
    }
    intents, actual, joined = intent_and_simulator_counts(projected)
    assert intents == actual and len(actual) == len(completed) and not joined["unattached_dispenses"]
    return {(row.stock_id, row.well_id): row.droplets for row in actual}, joined


@pytest.mark.sil_lifecycle
def test_two_reagent_disconnect_close_reload_resume(qapp, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    name = "two-reagent-disconnect-restart"
    fixture, fixture_path = build_case_fixture(
        CALIBRATION_REQUANTIZATION_MATRIX_ID, TWO_REAGENT_ISOLATION_CASE.case_id,
    )
    harness = AutomationHarness(AutomationHarnessConfig(
        scenario_id=name, workload_id=name, output_root=tmp_path,
        speed_multiplier=5.0, timeout_seconds=180,
    ))
    runtime = JourneyRuntime(MULTI_STOCK_DEFINITION, harness, fixture, fixture_path)
    context = runtime.context
    a, b = TWO_REAGENT_STOCK_IDS
    wells = REQUANTIZATION_WELL_IDS
    expected = {(stock, well): count for stock, count in ((a, 1), (b, 2)) for well in wells}
    evidence = {"status": "running"}
    runtime.observations.update(expected_wells=wells, expected_stock_ids=(a, b))

    def observe(session, directory):
        _connect_execution_signals(runtime, array_complete=True, machine_errors=True)
        observer = ExecutionObserver(
            context, experiment_dir=Path(directory),
            completed_count=lambda: len(runtime.observations["completed_wells"]),
            pass_context=lambda: dict(runtime.observations["current_pass"]),
        )
        runtime.register_restorable(session, observer)
        observer.install()
        return observer

    def disconnect_during_b(_runtime, spec):
        if spec.stock_id != b:
            return
        array = ArrayDriver(context)
        machine = context.machine
        rack_model = context.model.rack_model
        assert rack_model.get_gripper_printer_head().printer_head_id == spec.printer_head_id
        status = RackDriver(context).inspect_status()
        assert status["state"] == "loaded"
        evidence["session_1_b_head"] = {"slot": status["slot"], "head_id": spec.printer_head_id}
        completed = runtime.observations["completed_wells"]
        this_pass = 6

        def active_dispense():
            queue = machine.command_queue.queue
            return (len(completed) == len(wells) + this_pass and bool(queue)
                    and queue[0].command_type == "DISPENSE" and queue[0].status == "Executing")

        array.wait_until(active_dispense, "active B dispense after six B credits", timeout_seconds=35)
        active = machine.command_queue.queue[0]
        pending = {command.command_number: command for command in machine.command_queue.queue
                   if command.command_type == "DISPENSE" and command.status not in {"Completed", "Canceled"}}
        evidence["disconnect"] = harness.run_action(
            "machine.disconnect_via_ui", MachineControlsDriver(context).disconnect,
            surface=InteractionSurface.UI,
        )["evidence"]
        assert active.status == "Canceled" and all(cmd.status == "Canceled" for cmd in pending.values())
        assert not context.model.machine_model.motors_are_homed()
        assert context.controller.get_array_run_state() == "resume_ready"
        assert not context.controller.rack_recovery_required()
        dock = context.controller.get_evap_plate_dock_check_context(request_kind="resume")
        assert dock["required"] and "machine_disconnect" in dock["reasons"]
        evidence["disconnect_dock_check"] = dock
        evidence["canceled"] = {
            "active_well": active.kwargs["well_id"], "active_sequence": active.command_number,
            "canceled_sequences": sorted(pending),
        }
        capture_milestone(context, "b_dispense_canceled", evidence=evidence["canceled"])

    try:
        from ExecutionCalibrationStore import load_execution_calibrations

        harness.start()
        runtime.run_steps(machine_startup_steps())
        _install_fixture_print_profiles(context, fixture)
        run_editor_preparation(runtime, EditorPreparationSpec(_editor_specification(fixture, wells)))
        runtime.observations["prepared_count_snapshot"] = capture_count_snapshot(context)
        directory = Path(context.experiment_model.experiment_dir_path)
        first = observe("first", directory)
        spec_a, spec_b = _multi_passes(runtime)
        interrupted = replace(
            spec_b, await_terminal_boundary=False, validate_pass_boundary=False,
            return_head=False, completed_milestone=None,
        )
        run_stock_passes(runtime, (spec_a, interrupted), active_phase=disconnect_during_b)
        paused = capture_authoritative_bundle(context)
        assert paused.bundle_valid and paused.eligibility_status == "ready_to_resume"
        assert paused.resume_intent_count == 0 and paused.plan_state == "active"
        saved = _counts(capture_count_snapshot(context)["progress_added"])
        assert set(saved) == set(expected)
        assert all(saved[key] in (0, target) for key, target in expected.items())
        assert all(saved[a, well] == 1 for well in wells)
        assert sum(saved[b, well] > 0 for well in wells) == 6
        canceled = evidence["canceled"]
        assert saved[b, canceled["active_well"]] == 0
        first_lifecycle = first.snapshot()["lifecycle"]
        first_counts, evidence["session_1_commands"] = _completed_commands(
            first_lifecycle, canceled_sequences=canceled["canceled_sequences"],
        )
        assert first_counts == {pair: count for pair, count in saved.items() if count}
        attachments = {row["command_seq32"]: row["intent_id"] for row in first_lifecycle["attachments"]}
        canceled_intents = {attachments[seq] for seq in canceled["canceled_sequences"]}
        assert canceled_intents == {
            intent for batch in first_lifecycle["discard_batches"] for intent in batch["intent_ids"]
        }
        assert all(row["stock_id"] == b and saved[b, row["well_id"]] == 0
                   for row in first_lifecycle["begins"] if row["intent_id"] in canceled_intents)
        assert runtime.observations["returned_head_ids"] == [spec_a.printer_head_id]
        saved_volume = context.model.rack_model.get_gripper_printer_head().get_current_volume()
        calibration_file = directory / "execution_calibrations.json"
        calibration_key = paused.plan["stocks"][b]["calibration_record_key"]
        b_calibration = load_execution_calibrations(calibration_file).records[calibration_key]
        assert b_calibration.stock_id == b and b_calibration.printer_head_id == spec_b.printer_head_id
        evidence["paused"] = {"directory": str(directory), "hashes": paused.directory.hashes,
                              "volume_uL": saved_volume, "credit_count": len(first_counts),
                              "b_calibration": b_calibration.to_dict()}

        runtime.restore_all()
        evidence["close"] = harness.close_application_session()["evidence"]
        evidence["close_files"] = compare_directories(paused.directory, snapshot_directory(directory)).to_dict()
        assert evidence["close_files"]["checks"]["files_byte_identical"]
        evidence["reopen"] = harness.reopen_application_session()["evidence"]
        assert not context.model.machine_model.is_connected() and not context.model.machine_model.motors_are_homed()
        assert RackDriver(context).inspect_status() == {"state": "empty"}
        evidence["simulator_fixture_reset"] = {"fresh_gripper": "empty", "connected": False, "homed": False}
        runtime.observations["completed_wells"].clear()
        runtime.observations["current_pass"]["starting_count"] = 0
        second = observe("second", directory)

        def validate_loaded():
            loaded = capture_authoritative_bundle(context)
            result = authoritative_loaded_boundary(paused, loaded)
            assert not result["failed_checks"], result
            assert _counts(capture_count_snapshot(context, include_runtime=False)["progress_added"]) == saved
            return result

        def validate_activated():
            activated = capture_authoritative_bundle(context)
            assert activated.bundle_valid and activated.eligibility_status == "ready_to_resume"
            assert activated.runtime_active and activated.plan_id == paused.plan_id
            assert activated.plan_revision == paused.plan_revision
            assert activated.assignments == paused.assignments == paused.expected_assignments
            for path in ("progress.json", "execution_calibrations.json"):
                assert activated.directory.hashes[path] == paused.directory.hashes[path]
            assert _counts(capture_count_snapshot(context)["progress_added"]) == saved
            return {"plan_id": activated.plan_id, "revision": activated.plan_revision}

        evidence["reload"] = ExperimentLoaderDriver(context).load_authoritative_execution(
            directory, expected_name=fixture["fixture_id"],
            before_activation=validate_loaded, after_activation=validate_activated,
        )
        startup_dialog_offset = len(context.dialogs)
        evidence["dock_check_before_restart_startup"] = context.controller.get_evap_plate_dock_check_context(
            request_kind="resume",
        )
        evidence["restart_startup"] = runtime.run_steps(machine_startup_steps())
        evidence["restart_startup_dialogs"] = context.dialogs[startup_dialog_offset:]
        assert context.model.machine_model.is_connected() and context.machine.state.connected
        assert context.model.machine_model.motors_are_homed() and context.machine.state.homed
        rack = RackDriver(context)
        slot = rack.find_slot_for_stock(b)
        b_head = context.model.rack_model.slots[slot].printer_head
        evidence["session_2_b_head"] = {"slot": slot + 1, "restored_head_id": b_head.printer_head_id}
        assert b_head.printer_head_id == b_calibration.printer_head_id
        # The rack volume entry represents the measured remainder to 0.01 uL.
        resumed_volume = round(saved_volume, 2)
        prepared = prepare_persisted_head_for_resume(runtime, replace(spec_b, initial_volume_uL=resumed_volume))
        assert prepared["slot"] == slot
        held = context.model.rack_model.get_gripper_printer_head()
        assert held is b_head and held.printer_head_id == b_calibration.printer_head_id and held.get_stock_id() == b
        loaded_rack = rack.inspect_status()
        assert loaded_rack["state"] == "loaded" and loaded_rack["slot"] == slot + 1
        assert loaded_rack["volume_uL"] == pytest.approx(resumed_volume)
        evidence["session_2_b_head"].update(head_id=held.printer_head_id, loaded_rack=loaded_rack)
        assert _counts(capture_count_snapshot(context)["progress_added"]) == saved
        array = ArrayDriver(context)
        dock = context.controller.get_evap_plate_dock_check_context(request_kind="resume")
        evidence["reopened_dock_check"] = dock
        assert dock["required"] and "saved_execution_reload" in dock["reasons"]
        before_decline = snapshot_directory(directory)
        before_command = context.machine.command_queue.command_number
        evidence["declined_dock"] = array.click_with_message_boxes(array.control, [
            ("Resume Print Array", QMessageBox.Yes), ("Evaporation Plate Dock Check", QMessageBox.No),
        ])
        assert context.controller.get_array_run_state() == "resume_ready"
        assert context.machine.command_queue.command_number == before_command
        evidence["decline_files"] = compare_directories(before_decline, snapshot_directory(directory)).to_dict()
        assert evidence["decline_files"]["checks"]["files_byte_identical"]
        assert context.controller.get_evap_plate_dock_check_context("resume")["required"]
        evidence["resume"] = resume_array_via_ui(context, confirm_dock=True)["evidence"]
        assert not context.controller.get_evap_plate_dock_check_context("resume")["required"]
        preview = evidence["resume"]["dialogs"][0]["text"]
        assert context.model.stock_solutions.get_formatted_from_stock_id(b, distinguish=True) in preview
        assert "6 of 24 wells complete" in preview and "36 droplets remaining" in preview
        array.wait_until(lambda: context.controller.get_array_run_state() == "idle"
                         and context.machine.check_if_all_completed(), "remaining B pass", timeout_seconds=50)
        terminal = capture_count_snapshot(context, include_runtime=False)
        assert terminal["plan_state"] == "completed"
        assert _counts(terminal["progress_added"]) == _counts(terminal["plan_targets"]) == expected
        completed = capture_authoritative_bundle(context)
        assert completed.bundle_valid and completed.eligibility_status == "analysis_only"
        assert completed.resume_state == "clean" and completed.resume_intent_count == 0
        assert completed.directory.hashes["execution_calibrations.json"] == paused.directory.hashes["execution_calibrations.json"]
        second_counts, evidence["session_2_commands"] = _completed_commands(second.snapshot()["lifecycle"])
        assert second_counts == {pair: target for pair, target in expected.items() if not saved[pair]}
        assert sorted(runtime.observations["completed_wells"]) == sorted(well for _, well in second_counts)
        assert not first_counts.keys() & second_counts.keys()
        assert first_counts | second_counts == expected
        assert not context.errors, context.errors
        controls = MachineControlsDriver(context)
        pause = context.model.location_model.get_location_dict("pause")
        withdrawal = {axis: pause[axis] for axis in ("X", "Y", "Z")}
        withdrawal["Z"] -= 5000
        evidence["print_withdrawal"] = _verify_withdrawal(controls, withdrawal, location="resumed B")
        capture_milestone(context, "b_resume_completed")
        harness.run_action("head.return_via_ui", lambda: rack.unload(slot), surface=InteractionSurface.UI)
        assert rack.inspect_status() == {"state": "empty"}
        assert context.model.rack_model.slots[slot].printer_head is held
        withdrawal = dict(context.model.rack_model.get_slot_coordinates(slot))
        withdrawal["X"] += 9000
        evidence["return_withdrawal"] = _verify_withdrawal(controls, withdrawal, location="B return")
        park, disconnect = complete_two_reagent_session(runtime)
        evidence["park"] = park["evidence"]
        evidence["final_disconnect"] = disconnect["evidence"]
        assert not evidence["final_disconnect"]["model_connected_after"]
        assert not evidence["final_disconnect"]["simulator_connected_after"]
        evidence.update(terminal=terminal, total_droplets=sum(expected.values()))
    except BaseException as exc:
        harness.failure = exc
        evidence.update(status="fail", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        try:
            try:
                runtime.restore_all()
            finally:
                evidence["cleanup"] = harness.close()
            harness.write_ledgers()
            if evidence["status"] != "fail":
                assert harness.failure is None
                cleanup = evidence["cleanup"]
                assert cleanup["status"] == "pass" and cleanup["evidence"]["session_terminal_success"]
                assert not cleanup["evidence"]["session_lock_present"]
                evidence["status"] = "pass"
        except BaseException as exc:
            evidence.update(status="fail", cleanup_error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            (harness.report_dir / "two_reagent_restart.json").write_text(
                json.dumps(evidence, indent=2, default=str), encoding="utf-8",
            )
            harness.write_evidence_manifest()
