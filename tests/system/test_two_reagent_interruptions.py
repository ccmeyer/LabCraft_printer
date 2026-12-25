"""Exercise interrupted head exchange through the same isolated Qt journey."""

import pytest

from tools.virtual_workflows import journeys
from tools.virtual_workflows.matrices import (
    CALIBRATION_REQUANTIZATION_MATRIX_ID, TWO_REAGENT_ISOLATION_CASE, TWO_REAGENT_STOCK_IDS,
)
from tools.virtual_workflows.report import validate_report_v1


pytestmark = pytest.mark.sil_lifecycle


def run_case(tmp_path, *, resume=False):
    report = journeys.run_matrix_case(
        journeys.JourneyRunConfig(scenario_id=journeys.MULTI_STOCK_WORKLOAD_ID, output_root=tmp_path,
                                  speed_multiplier=1000, timeout_seconds=90),
        matrix_id=CALIBRATION_REQUANTIZATION_MATRIX_ID, case_id=TWO_REAGENT_ISOLATION_CASE.case_id,
        resume_second_pass=resume,
    )
    validate_report_v1(report)
    return report


def test_resume_second_reagent(qapp, tmp_path):
    a, b = TWO_REAGENT_STOCK_IDS
    report = run_case(tmp_path, resume=True)
    workflow = report["metrics"]["workflow"]["values"]
    assert report["classification"]["status"] == "pass", (report["classification"], workflow["errors"])
    assert "--resume-second-pass" in report["run"]["replay_command"]
    assert workflow["array_complete_count"] == 2
    values = report["metrics"]["persistence"]["values"]
    handoff = values["two_reagent_handoff"]
    first, before, after, final = handoff["checkpoints"]
    pause = handoff["pause"]
    assert pause["resume_state"] == "paused" and not pause["outstanding_intents"]
    assert pause["plan_id"] == final["plan_id"] and pause["plan_revision"] == after["plan_revision"]
    assert pause["credits"][a] == first["credits"][a] == before["credits"][a] == after["credits"][a] == final["credits"][a]
    assert after["calibrations"] == final["calibrations"]
    assert set(pause["credits"][b].values()) == {0, 2}
    durability, = [row["evidence"] for row in workflow["assertion_results"]
                   if row["assertion_id"] == "execution.intent_durability_exact"]
    proof = durability["second_pass_reissue"]
    assert durability["begin_count"] == 49 and durability["completion_count"] == 48
    assert proof["canceled"]["status"] == "Canceled" and proof["reissued"]["status"] == "Completed"
    assert proof["intent"]["stock_id"] == b and pause["credits"][b][proof["intent"]["well_id"]] == 0
    joined = values["dispense_count_evidence"]["command_join"]["joined_commands"]
    assert len(joined) == len({(cmd["stock_id"], cmd["well_id"]) for cmd in joined}) == 48
    assert sum(cmd["simulator_droplets"] for cmd in joined) == 72


def test_misplaced_paused_credit_blocks_resume(qapp, tmp_path, monkeypatch):
    original = journeys.capture_count_snapshot
    _, b = TWO_REAGENT_STOCK_IDS
    swapped = []

    def swap_credit(context, **kwargs):
        counts = original(context, **kwargs)
        if context.controller.get_array_run_state() == "resume_ready":
            batch, = context.instrumentation.lifecycle_snapshot()["discard_batches"]
            canceled, = batch["intents"]
            rows = {r["well_id"]: r for r in counts["progress_added"] if r["stock_id"] == b}
            source = next(r for r in rows.values() if r["droplets"] == 2)
            target = rows[canceled["well_id"]]
            assert target["droplets"] == 0
            source["droplets"], target["droplets"] = 0, 2
            swapped.append((source["well_id"], target["well_id"]))
        return counts

    monkeypatch.setattr(journeys, "capture_count_snapshot", swap_credit)
    report = run_case(tmp_path, resume=True)
    assert swapped and report["classification"]["status"] == "fail"
    assert "Paused credits disagree" in str(report["classification"])
    actions = [r["action_id"] for r in report["metrics"]["workflow"]["values"]["action_results"]]
    assert "array.resume_via_ui" not in actions and "machine.park_home_position_via_ui" not in actions
    assert actions.count("head.return_via_ui") == 1


@pytest.mark.parametrize("fault", ["wrong head", "pickup", "calibration", "return"])
def test_second_reagent_fault_preserves_credits_and_stops(qapp, tmp_path, monkeypatch, fault):
    from simulation import SimulationFaultPlan
    from tools.virtual_workflows.authoritative_evidence import capture_authoritative_bundle
    from tools.virtual_workflows.dispense_counts import capture_count_snapshot
    from tools.virtual_workflows.page_drivers import RackDriver

    a, b = TWO_REAGENT_STOCK_IDS
    original = journeys.run_stock_passes
    observed = {}
    failures = []

    def interrupted(runtime, specs, **kwargs):
        context = runtime.context
        machine = context.machine
        machine.simulation_faulted.connect(failures.append)
        rack = context.model.rack_model
        experiment = context.experiment_model
        apply_volume = experiment.apply_droplet_volume_for_option

        def reject_b(*args, **kw):
            if rack.gripper_printer_head.get_stock_id() == b:
                observed["injected"] = True
                raise ValueError("Injected second calibration refusal")
            return apply_volume(*args, **kw)

        def set_volume(driver, index, volume):
            original_volume(driver, index, volume)
            head = rack.slots[index].printer_head
            if head.get_stock_id() == b:
                observed["injected"] = True
                head.printer_head_id = "unexpected head"

        def interrupt_transfer(driver, index):
            head = rack.gripper_printer_head if fault == "return" else rack.slots[index].printer_head
            if head.get_stock_id() == b:
                number = machine.command_queue.command_number + 1
                assert machine.configure_faults(SimulationFaultPlan(fail_command_numbers={number}))
                observed["injected"] = number
            transfer(driver, index)

        if fault == "calibration":
            monkeypatch.setattr(experiment, "apply_droplet_volume_for_option", reject_b)
        elif fault == "wrong head":
            original_volume = RackDriver.set_slot_volume
            monkeypatch.setattr(RackDriver, "set_slot_volume", set_volume)
        else:
            operation = "unload" if fault == "return" else "confirm_and_load"
            transfer = getattr(RackDriver, operation)
            monkeypatch.setattr(RackDriver, operation, interrupt_transfer)
        try:
            return original(runtime, specs, **kwargs)
        finally:
            observed.update(
                status=context.controller.get_rack_status(), hold=context.controller.rack_recovery_required(),
                bundle=capture_authoritative_bundle(context),
                counts=capture_count_snapshot(context, include_runtime=False),
            )

    monkeypatch.setattr(journeys, "run_stock_passes", interrupted)
    report = run_case(tmp_path)
    assert observed.get("injected"), report["classification"]
    assert report["classification"]["status"] == "fail"
    workflow = report["metrics"]["workflow"]["values"]
    values = report["metrics"]["persistence"]["values"]
    first = values["two_reagent_handoff"]["checkpoints"][0]
    bundle = observed["bundle"]
    assert bundle.bundle_valid and bundle.plan_id == first["plan_id"] and not bundle.resume_intent_count
    assert bundle.plan_state == ("completed" if fault == "return" else "active")
    rows = observed["counts"]["progress_added"]
    assert {r["well_id"]: r["droplets"] for r in rows if r["stock_id"] == a} == first["credits"][a]
    assert {r["well_id"]: r["droplets"] for r in rows if r["stock_id"] == b} == dict.fromkeys(
        first["credits"][b], 2 if fault == "return" else 0)
    actions = workflow["action_results"]
    ids = [row["action_id"] for row in actions]
    assert "machine.park_home_position_via_ui" not in ids
    assert ids.count("head.return_via_ui") == ids.count("array.start_via_ui") == (2 if fault == "return" else 1)
    assert workflow["completed_stock_well_count"] == (48 if fault == "return" else 24)
    failed, = [row for row in actions if row["status"] == "fail"]
    if fault in ("pickup", "return"):
        assert [e["command_number"] for e in failures] == [observed["injected"]]
        assert observed["hold"] and observed["status"]["state"] == "inspection_required"
        assert {entry["title"] for entry in workflow["unexpected_dialogs"]} == {
            "Error Occurred", "Head Transfer Blocked",
        }
        assert "Rack transfer requires recovery" in failed["failure_message"]
    elif fault == "wrong head":
        assert ids.count("head.stage_via_ui") == 1
        assert "Unexpected two-reagent rack assignment" in failed["failure_message"]
    else:
        assert observed["status"]["state"] == "loaded"
        assert failed["action_id"] == "calibration.apply_via_ui"
        assert bundle.directory.hashes["execution_calibrations.json"] == first["sha256"]["execution_calibrations.json"]
