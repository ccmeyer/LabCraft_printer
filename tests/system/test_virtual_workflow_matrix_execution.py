from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.virtual_workflows.matrices import (
    CALIBRATION_REQUANTIZATION_MATRIX_ID,
    MIXED_MODE_MATRIX_ID,
    REQUANTIZATION_WELL_IDS,
    TWO_REAGENT_ISOLATION_CASE,
    TWO_REAGENT_STOCK_IDS,
)
from tools.virtual_workflows.report import validate_report_v1


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "tools" / "run_virtual_workflow.py"


def _run_case(
    tmp_path: Path,
    case_id: str,
    matrix_id: str = MIXED_MODE_MATRIX_ID,
) -> dict:
    output_root = tmp_path / case_id
    environment = dict(os.environ)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    process = subprocess.run(
        [
            sys.executable,
            str(RUNNER),
            "--matrix",
            matrix_id,
            "--case",
            case_id,
            "--output-root",
            str(output_root),
            "--seed",
            "1",
            "--speed-multiplier",
            "1000",
            "--timeout-seconds",
            "90",
        ],
        cwd=REPO_ROOT,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
        check=False,
    )
    assert process.returncode == 0, process.stderr or process.stdout
    reports = tuple(output_root.rglob("report.json"))
    assert len(reports) == 1
    payload = json.loads(reports[0].read_text(encoding="utf-8"))
    validate_report_v1(payload)
    return payload


@pytest.mark.sil_lifecycle
def test_matrix_cases_reuse_one_journey_for_positive_and_safe_blocks(tmp_path):
    positive = _run_case(tmp_path, "mixed_ab_baseline_pass")
    late_block = _run_case(tmp_path, "stream_pair_ba_alternate_second_rise")
    blocked = _run_case(tmp_path, "mixed_ba_baseline_unclear")

    assert positive["classification"]["status"] == "pass"
    assert positive["workload"]["workload_id"] == MIXED_MODE_MATRIX_ID
    positive_case = positive["metrics"]["persistence"]["values"]["matrix_case"]
    assert positive_case["case"]["expected_completion_count"] == 48
    assert positive_case["outcome"]["observed_completion_count"] == 48
    assert positive_case["outcome"]["expected_terminal"] == "completed"

    assert late_block["classification"]["status"] == "pass"
    late_case = late_block["metrics"]["persistence"]["values"]["matrix_case"]
    assert late_case["outcome"]["observed_completion_count"] == 24
    assert late_case["outcome"]["block"]["completion_count_before"] == 24
    assert late_case["outcome"]["block"]["completion_count_after"] == 24
    blocked_head = late_case["outcome"]["block"]["printer_head_id"]
    matching = [
        row
        for row in late_case["outcome"]["persisted_manual_refuel_checks"]
        if row["printer_head_id"] == blocked_head
    ]
    assert len(matching) == 1
    assert matching[0]["status"] == "failed"
    assert matching[0]["operator_judgment"] == "level_rose"

    assert blocked["classification"]["status"] == "pass"
    blocked_case = blocked["metrics"]["persistence"]["values"]["matrix_case"]
    assert blocked_case["case"]["expected_completion_count"] == 0
    outcome = blocked_case["outcome"]
    for case in (positive_case, late_case, blocked_case):
        terminal = case["outcome"]
        assert terminal["checkpoint_present"] and terminal["clean_checkpoint"]
        assert terminal["checkpoint_plan_id"] == terminal["plan_id"]
        assert terminal["checkpoint_plan_revision"] == terminal["plan_revision"]
        assert terminal["checkpoint_intent_count"] == 0
    assert outcome["observed_completion_count"] == 0
    assert outcome["expected_terminal"] == "manual_refuel_cancelled"
    assert outcome["block"]["completion_count_before"] == 0
    assert outcome["block"]["completion_count_after"] == 0
    assert outcome["block"]["queue_drained"] is True
    assert [row["title"] for row in outcome["block"]["dialogs"]] == [
        "Start Print Array",
        "Manual Refuel Check Required",
    ]


@pytest.mark.sil_lifecycle
def test_calibration_requantization_matrix_executes_exact_catalog_counts(tmp_path):
    expected = {
        "droplet_idempotent_10_to_10": (10, 10),
        "droplet_volume_increase_10_to_9": (10, 9),
        "droplet_volume_decrease_10_to_11": (10, 11),
    }
    for case_id, (prepared, requantized) in expected.items():
        report = _run_case(
            tmp_path,
            case_id,
            CALIBRATION_REQUANTIZATION_MATRIX_ID,
        )
        assert report["classification"]["status"] == "pass"
        assert report["workload"]["workload_id"] == (
            CALIBRATION_REQUANTIZATION_MATRIX_ID
        )
        values = report["metrics"]["persistence"]["values"]
        evidence = values["dispense_count_evidence"]
        assert evidence["oracle_scope"] == (
            "calibration_requantization_v1_catalog_oracle"
        )
        assert evidence["count_oracle"]["prepared_count"] == prepared
        assert evidence["count_oracle"]["requantized_count"] == requantized
        assert evidence["reconciliation"]["passed"] is True
        assert len(evidence["command_join"]["joined_commands"]) == 24
        assert values["matrix_case"]["outcome"][
            "observed_completion_count"
        ] == 24


@pytest.mark.sil_lifecycle
@pytest.mark.parametrize(
    ("case_id", "completion_count", "preview_counts", "fill_total", "reload"),
    [
        pytest.param(
            "droplet_multi_target_10_to_9_and_1_to_1",
            36,
            [1, 9],
            96,
            False,
            id="droplet_multi_target_10_to_9_and_1_to_1",
        ),
        pytest.param(
            "stream_to_droplet_40_to_10_8",
            48,
            [15],
            2904,
            True,
            id="stream_to_droplet_40_to_10_8",
        ),
        pytest.param(
            "fill_volume_decrease_4_to_5",
            48,
            [6],
            120,
            False,
            id="fill_volume_decrease_4_to_5",
        ),
    ],
)
def test_grouped_requantization_cases_execute_exact_catalog_counts(
    tmp_path,
    case_id,
    completion_count,
    preview_counts,
    fill_total,
    reload,
):
    report = _run_case(
        tmp_path,
        case_id,
        CALIBRATION_REQUANTIZATION_MATRIX_ID,
    )
    assert report["classification"]["status"] == "pass"
    values = report["metrics"]["persistence"]["values"]
    evidence = values["dispense_count_evidence"]
    oracle = evidence["count_oracle"]
    assert oracle["schema_version"] == 2
    assert oracle["positive_intent_count"] == completion_count
    assert len(evidence["command_join"]["joined_commands"]) == completion_count
    assert evidence["reconciliation"]["passed"] is True
    transitions = evidence["calibration_transitions"]
    table = transitions[0]["preview"]["visible_table"]
    assert len(table["rows"]) == len(set(table["row_labels"])) == 24
    assert sorted(int(row[3]) for row in table["rows"]) == sorted(
        preview_counts * (24 // len(preview_counts))
    )
    assert int(
        transitions[1]["preview"]["visible_table"]["rows"][0][3]
    ) == fill_total
    assert values["matrix_case"]["outcome"][
        "observed_completion_count"
    ] == completion_count
    assertions = {
        item["assertion_id"]: item
        for item in report["metrics"]["workflow"]["values"]["assertion_results"]
    }
    assert (
        "execution.completed_terminal_reload_exact" in assertions
    ) is reload
    if reload:
        assert assertions["execution.completed_terminal_reload_exact"][
            "decision"
        ] == "pass"
        assert "terminal_reloaded" in report["artifacts"]["screenshots"]


@pytest.mark.sil_lifecycle
def test_missing_fill_decline_then_apply_reports_shortfall_without_dispatch(tmp_path):
    report = _run_case(
        tmp_path,
        "zero_fill_missing_fill_rejected",
        CALIBRATION_REQUANTIZATION_MATRIX_ID,
    )
    assert report["classification"]["status"] == "pass"
    values = report["metrics"]["persistence"]["values"]
    evidence = values["calibration_shortfall_evidence"]
    assert evidence["checks"]["authoritative_bundle_byte_identical"] is True
    assert evidence["checks"]["zero_execution_dispatch"] is True
    assert evidence["dispatch_counts"] == {
        "begins": 0,
        "attachments": 0,
        "completions": 0,
        "simulator_dispenses": 0,
    }
    assert evidence["handled_dialogs"] == [
        "Apply calibration as mode switch?",
        "Manual Refuel Check Required",
    ]
    assert evidence["declined_dialogs"] == ["Apply calibration as mode switch?"]
    assert evidence["checks"]["applied_zero_targets_without_fill"]
    assert evidence["checks"]["shortfall_visible"]
    assert "calibration_switch_declined" in report["artifacts"]["screenshots"]
    outcome = values["matrix_case"]["outcome"]
    assert outcome["expected_terminal"] == "shortfall_refuel_deferred"
    assert outcome["clean_checkpoint"]
    assert [row["status"] for row in outcome["persisted_manual_refuel_checks"]] == ["deferred"]
    assert outcome["observed_completion_count"] == 0


@pytest.mark.sil_lifecycle
def test_two_reagent_requantization_isolates_completed_first_stock(tmp_path):
    report = _run_case(
        tmp_path,
        "two_reagent_second_1_to_2_isolated",
        CALIBRATION_REQUANTIZATION_MATRIX_ID,
    )
    assert report["classification"]["status"] == "pass"
    values = report["metrics"]["persistence"]["values"]
    isolation = values["two_reagent_isolation"]
    assert isolation["checks"]["support_progress_preserved"] is True
    assert isolation["checks"]["primary_alone_retargeted"] is True
    assert isolation["checks"]["execution_exact_once"] is True
    assert isolation["total_commanded_droplets"] == 72
    handoff = values["two_reagent_handoff"]
    assert handoff["schema_version"] == 1
    first, before, after, final = handoff["checkpoints"]
    assert [row["stage"] for row in handoff["checkpoints"]] == [
        "first_pass", "before_apply", "after_apply", "second_pass"
    ]
    a, b = TWO_REAGENT_STOCK_IDS
    for row in (first, before, after, final):
        assert row["plan_id"] == first["plan_id"]
        assert row["assignments"] == first["assignments"]
        assert set(row["assignments"]) == set(REQUANTIZATION_WELL_IDS)
        assert row["plan_state"] == ("completed" if row is final else "active")
        assert row["resume_state"] == "clean" and row["outstanding_intents"] == 0
        assert row["calibrations"][a] == first["calibrations"][a]
        assert row["credits"][a] == dict.fromkeys(REQUANTIZATION_WELL_IDS, 1)
        assert row["credits"][b] == dict.fromkeys(REQUANTIZATION_WELL_IDS, 2 if row is final else 0)
        assert set(row["sha256"]) == {
            "execution_plan.json", "execution_resume.json", "progress.json", "execution_calibrations.json"
        }
    assert first["calibrations"] == before["calibrations"]
    assert set(first["calibrations"]) == {a}
    assert set(after["calibrations"]) == {a, b}
    assert after["calibrations"] == final["calibrations"]
    assert after["calibrations"][b]["head_id"] != first["calibrations"][a]["head_id"]
    assert before["plan_revision"] == first["plan_revision"] == after["plan_revision"] - 1
    session = Path(report["safety"]["scenario_root"])
    events = [
        event["payload"]
        for path in session.glob("artifacts/state/*/events.jsonl")
        for event in map(json.loads, path.read_text(encoding="utf-8").splitlines())
        if event["event_kind"] == "two_reagent_checkpoint"
    ]
    assert events == handoff["checkpoints"]
    counts = values["dispense_count_evidence"]
    assert counts["reconciliation"]["passed"] is True
    assert len(counts["command_join"]["joined_commands"]) == 48
    assert values["matrix_case"]["outcome"][
        "observed_completion_count"
    ] == 48
    workflow = report["metrics"]["workflow"]["values"]
    boundaries = {
        "machine.connect_via_ui", "machine.home_via_ui", "head.set_volume_via_ui",
        "head.stage_via_ui", "calibration.apply_via_ui", "array.start_via_ui",
        "validation.stock_pass_boundary", "head.return_via_ui",
        "machine.park_home_position_via_ui", "machine.disconnect_via_ui",
    }
    actions = [row for row in workflow["action_results"] if row["action_id"] in boundaries]
    assert [row["action_id"] for row in actions] == [
        "machine.connect_via_ui", "machine.home_via_ui",
        "head.set_volume_via_ui", "head.stage_via_ui", "calibration.apply_via_ui",
        "array.start_via_ui", "validation.stock_pass_boundary", "head.return_via_ui",
        "head.set_volume_via_ui", "head.stage_via_ui", "calibration.apply_via_ui",
        "array.start_via_ui", "validation.stock_pass_boundary", "head.return_via_ui",
        "machine.park_home_position_via_ui", "machine.disconnect_via_ui",
    ]
    slots = set()
    for stock, offset in ((a, 2), (b, 8)):
        volume, stage, apply, _, boundary, returned = [
            row["evidence"] for row in actions[offset:offset + 6]
        ]
        slot = stage["slot"]
        slots.add(slot)
        assert volume["stock_id"] == stage["stock_id"] == returned["stock_id"] == stock
        assert volume["volume_uL"] == stage["rack_after"]["volume_uL"] == 1000.0
        assert stage["rack_after"]["state"] == "loaded"
        assert stage["rack_after"]["slot"] == slot + 1
        expected_head = final["calibrations"][stock]["head_id"]
        assert volume["printer_head_id"] == stage["printer_head_id"] == expected_head
        assert apply["verified_calibration"]["head_id"] == expected_head
        assert boundary["active_printer_head_id"] == returned["printer_head_id"] == expected_head
        assert returned["slot"] == slot and returned["rack_after"] == {"state": "empty"}
        assert boundary["verified_completed_commands"] == (24 if stock == a else 48)
        for evidence in (stage, boundary, returned):
            withdrawal = evidence["withdrawal"]
            assert withdrawal["model"] == withdrawal["simulator"] == withdrawal["target"]
    assert len(slots) == 2
    park, disconnect = [row["evidence"] for row in actions[-2:]]
    assert park["control"] == "Home Position"
    assert park["position_after"] == park["simulator_position_after"] == park["target"]
    assert park["position_before"] != park["target"]
    assert disconnect["model_connected_after"] is False
    assert disconnect["simulator_connected_after"] is False



def _run_two_reagent_case(tmp_path):
    from tools.virtual_workflows.journeys import JourneyRunConfig, MULTI_STOCK_WORKLOAD_ID, run_matrix_case

    report = run_matrix_case(
        JourneyRunConfig(
            scenario_id=MULTI_STOCK_WORKLOAD_ID, output_root=tmp_path, speed_multiplier=1000,
            timeout_seconds=90,
        ),
        matrix_id=CALIBRATION_REQUANTIZATION_MATRIX_ID,
        case_id=TWO_REAGENT_ISOLATION_CASE.case_id,
    )
    validate_report_v1(report)
    return report


@pytest.mark.sil_lifecycle
def test_misattributed_credit_after_second_calibration_stops_before_print(qapp, tmp_path, monkeypatch):
    from tools.virtual_workflows import journey_phases

    # Keep the total correct but inject one wrong stock into the read-only
    # observation after B's real Apply. Never edit a saved checkpoint.
    original = journey_phases.capture_count_snapshot
    a, b = TWO_REAGENT_STOCK_IDS
    injected = []

    def misattribute(context, **kwargs):
        counts = original(context, **kwargs)
        plan = context.experiment_model.get_execution_plan_snapshot()
        if (
            not injected and counts["plan_state"] == "active"
            and all(stock.calibration_record_key for stock in plan.stocks)
        ):
            for row in counts["progress_added"]:
                if row["well_id"] == "A1":
                    row["droplets"] = {a: 0, b: 1}[row["stock_id"]]
                    injected.append(row["stock_id"])
        return counts

    monkeypatch.setattr(journey_phases, "capture_count_snapshot", misattribute)
    report = _run_two_reagent_case(tmp_path)
    assert set(injected) == {a, b}
    assert report["classification"]["status"] == "fail"
    workflow = report["metrics"]["workflow"]["values"]
    assert workflow["completed_stock_well_count"] == 24
    assert sum(row["action_id"] == "array.start_via_ui" for row in workflow["action_results"]) == 1
    failed = [row for row in workflow["action_results"] if row["status"] == "fail"]
    assert failed[-1]["action_id"] == "calibration.apply_via_ui"
    assert "stock/well credits" in failed[-1]["failure_message"]
    stages = report["metrics"]["persistence"]["values"]["two_reagent_handoff"]["checkpoints"]
    assert [row["stage"] for row in stages] == ["first_pass", "before_apply"]


@pytest.mark.sil_lifecycle
def test_soft_stop_on_second_reagent_keeps_first_credits_and_calibration(qapp, tmp_path, monkeypatch):
    from tools.virtual_workflows import journeys
    from tools.virtual_workflows.actions import request_soft_stop_via_ui, wait_for_array_state
    from tools.virtual_workflows.authoritative_evidence import capture_authoritative_bundle
    from tools.virtual_workflows.dispense_counts import capture_count_snapshot

    original = journeys.run_stock_passes
    a, b = TWO_REAGENT_STOCK_IDS
    paused = {}

    def stop_on_b(runtime, spec):
        if spec.stock_id != b:
            return
        context = runtime.context
        request_soft_stop_via_ui(
            context, completed_count=lambda: len(runtime.observations["completed_wells"]),
            trigger_count=30, timeout_seconds=20,
        )
        wait_for_array_state(context, state="resume_ready", timeout_seconds=20, label="second pass stopped")
        paused.update(bundle=capture_authoritative_bundle(context), counts=capture_count_snapshot(context))
        # End this disposable SIL run at the real stop without resuming B.
        raise RuntimeError("Interrupted during second stock pass")

    def run_interrupted(*args, **kwargs):
        return original(*args, active_phase=stop_on_b, **kwargs)

    monkeypatch.setattr(journeys, "run_stock_passes", run_interrupted)
    report = _run_two_reagent_case(tmp_path)
    assert report["classification"]["status"] == "fail"
    trace = Path(report["safety"]["report_dir"]) / "failure_traceback.txt"
    assert "Interrupted during second stock pass" in trace.read_text(encoding="utf-8")
    workflow = report["metrics"]["workflow"]["values"]
    assert paused, (report["classification"], workflow["errors"])
    assert workflow["array_complete_count"] == 1
    first, before, after = report["metrics"]["persistence"]["values"]["two_reagent_handoff"]["checkpoints"]
    bundle = paused["bundle"]
    assert bundle.bundle_valid and bundle.eligibility_status == "ready_to_resume"
    assert bundle.plan_id == first["plan_id"] == before["plan_id"] == after["plan_id"]
    assert bundle.plan_state == "active" and bundle.resume_state == "paused" and not bundle.resume_intent_count
    assert bundle.expected_assignments == first["assignments"]
    assert first["calibrations"][a] == after["calibrations"][a]
    assert bundle.directory.hashes["execution_calibrations.json"] == after["sha256"]["execution_calibrations.json"]
    rows = paused["counts"]["progress_added"]
    assert {r["well_id"]: r["droplets"] for r in rows if r["stock_id"] == a} == first["credits"][a]
    second = [r["droplets"] for r in rows if r["stock_id"] == b]
    assert len(second) == 24 and set(second) == {0, 2}
    assert 24 + second.count(2) == workflow["completed_stock_well_count"]
