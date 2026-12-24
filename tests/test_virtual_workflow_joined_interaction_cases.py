from __future__ import annotations

import json
import ast
from dataclasses import replace

import pytest

from tools.virtual_workflows.joined_interaction_cases import (
    DESIGN_A_STOCK_ID,
    DESIGN_B_STOCK_ID,
    EXPECTED_STOCK_IDS,
    EXPECTED_WELL_IDS,
    JOINED_INTERACTION_CASE,
    JOINED_INTERACTION_CASE_ID,
    JOINED_INTERACTION_FIXTURE_PATH,
    WATER_STOCK_ID,
    JoinedInteractionCaseError,
    joined_fixture_sha256,
    load_joined_interaction_case,
    validate_joined_interaction_case,
    validate_source_compatibility,
)
from tools.virtual_workflows.registry import registered_scenario_ids


EXPECTED_CASE_SHA256 = (
    "4a9e3d83ba9ba2c4c893e4abf371462e7ed1fc0766d85c2fe496956368861e43"
)
EXPECTED_FIXTURE_SHA256 = (
    "76c8ce11c8df4adbb155d9ea37cf7ec2516d54970971405d930290a9809577f1"
)
EXPECTED_COUNT_ORACLE_SHA256 = (
    "468d78216fd52f326898c5b5625f6ae591995c642118a72ddb1cdf0cb5790814"
)


def test_singleton_fixture_and_normalized_hashes_are_exact():
    loaded = load_joined_interaction_case()

    assert loaded == JOINED_INTERACTION_CASE
    assert loaded.case_id == JOINED_INTERACTION_CASE_ID
    assert loaded.sha256() == EXPECTED_CASE_SHA256
    assert joined_fixture_sha256() == EXPECTED_FIXTURE_SHA256
    assert loaded.count_oracle_sha256() == EXPECTED_COUNT_ORACLE_SHA256
    assert json.loads(JOINED_INTERACTION_FIXTURE_PATH.read_text(encoding="utf-8")) == (
        loaded.normalized()
    )


def test_joined_oracle_has_no_production_application_import_boundary():
    source = (
        JOINED_INTERACTION_FIXTURE_PATH.parent.parent / "joined_interaction_cases.py"
    ).read_text(encoding="utf-8")
    imported = {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        str(node.module)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom)
    }

    assert not any(
        name.startswith(("FreeRTOS-interface", "Model", "Controller", "View"))
        for name in imported
    )
    assert "normalize_stock_well_counts" not in source


def test_source_hashes_assignment_and_prepared_counts_join_qualified_truth():
    audit = validate_source_compatibility(JOINED_INTERACTION_CASE)

    assert audit["complete"] is True
    assert JOINED_INTERACTION_CASE.editor.random_seed == 4321
    assert [(row.well_id, row.reaction_id) for row in JOINED_INTERACTION_CASE.assignments] == [
        ("A1", "R8"), ("A2", "R6"), ("A3", "R3"), ("A4", "R2"),
        ("A5", "R7"), ("A6", "R4"), ("A7", "R1"), ("A8", "R5"),
    ]
    assert set(JOINED_INTERACTION_CASE.oracle("prepared").keyed()) == {
        (stock_id, well_id)
        for stock_id in EXPECTED_STOCK_IDS
        for well_id in EXPECTED_WELL_IDS
    }


def test_calibration_revision_head_and_fresh_session_identity_joins_are_literal():
    case = JOINED_INTERACTION_CASE

    assert [row.stock_id for row in case.calibrations] == [
        DESIGN_A_STOCK_ID, WATER_STOCK_ID, DESIGN_B_STOCK_ID
    ]
    assert [(row.input_revision, row.output_revision) for row in case.calibrations] == [
        (2, 3), (3, 4), (4, 5)
    ]
    assert [row.printer_head_id for row in case.calibrations] == [
        "virtual-head-m11-design-a-v1",
        "virtual-head-m11-water-v1",
        "virtual-head-m11-design-b-v1",
    ]
    assert [row.session for row in case.checkpoints] == [1, 1, 1, 2, 2, 2, 2, 2, 3]
    prepared, locked, calibrated, loaded, activated = case.checkpoints[:5]
    assert prepared.resume_reference_revision is None
    assert locked.resume_reference_revision == locked.plan_revision == 2
    for boundary in (calibrated, loaded, activated):
        assert boundary.resume_reference_revision == boundary.plan_revision == 3
    assert loaded.eligibility == "ready_to_start"
    assert activated.eligibility == "active"


def test_every_count_is_stock_well_keyed_and_design_b_is_unchanged():
    case = JOINED_INTERACTION_CASE
    prepared = case.oracle("prepared").keyed()
    design_a = case.oracle("calibrated_zero_progress").keyed()
    final = case.oracle("all_stocks_calibrated").keyed()
    expected_b = {"A1": 3, "A2": 3, "A3": 1, "A4": 3, "A5": 1, "A6": 3, "A7": 1, "A8": 1}

    assert all(len(oracle.rows) == 24 for oracle in case.count_oracles)
    assert {
        well_id: prepared[(DESIGN_B_STOCK_ID, well_id)] for well_id in EXPECTED_WELL_IDS
    } == expected_b
    assert all(
        prepared[(DESIGN_B_STOCK_ID, well_id)]
        == design_a[(DESIGN_B_STOCK_ID, well_id)]
        == final[(DESIGN_B_STOCK_ID, well_id)]
        for well_id in EXPECTED_WELL_IDS
    )
    assert {(row.stock_id, row.expected_intents, row.expected_droplets) for row in case.execution_passes} == {
        (DESIGN_A_STOCK_ID, 8, 8),
        (DESIGN_B_STOCK_ID, 8, 16),
        (WATER_STOCK_ID, 8, 56),
    }
    assert (case.terminal.expected_intents, case.terminal.expected_droplets) == (24, 80)


def test_qualification_contract_is_exact_and_scenario_is_registered_complete():
    qualification = JOINED_INTERACTION_CASE.qualification

    assert (qualification.cli_seed, qualification.action_cap) == (1, 96)
    assert (
        qualification.offscreen_timeout_seconds,
        qualification.visible_timeout_seconds,
        qualification.visible_speed,
    ) == (180, 240, 20)
    assert qualification.required_screenshots == (
        "design_generated", "prepared_randomized", "calibrated_zero_progress",
        "fresh_loaded", "fresh_activated", "remaining_stocks_calibrated",
        "design_a_pass_complete", "design_b_pass_complete",
        "water_pass_complete", "completed", "terminal_reloaded",
    )
    assert JOINED_INTERACTION_CASE_ID in registered_scenario_ids()


@pytest.mark.parametrize(
    "changed",
    [
        replace(JOINED_INTERACTION_CASE, editor=replace(JOINED_INTERACTION_CASE.editor, random_seed=1234)),
        replace(JOINED_INTERACTION_CASE, source=replace(JOINED_INTERACTION_CASE.source, assignment_sha256="0" * 64)),
        replace(JOINED_INTERACTION_CASE, assignments=(replace(JOINED_INTERACTION_CASE.assignments[0], reaction_id="R1"),) + JOINED_INTERACTION_CASE.assignments[1:]),
        replace(JOINED_INTERACTION_CASE, calibrations=(replace(JOINED_INTERACTION_CASE.calibrations[0], printer_head_id="wrong-head"),) + JOINED_INTERACTION_CASE.calibrations[1:]),
        replace(JOINED_INTERACTION_CASE, checkpoints=JOINED_INTERACTION_CASE.checkpoints[:5] + (replace(JOINED_INTERACTION_CASE.checkpoints[5], plan_revision=5, progress_reference_revision=5, resume_reference_revision=5),) + JOINED_INTERACTION_CASE.checkpoints[6:]),
        replace(JOINED_INTERACTION_CASE, execution_passes=(JOINED_INTERACTION_CASE.execution_passes[1], JOINED_INTERACTION_CASE.execution_passes[0], JOINED_INTERACTION_CASE.execution_passes[2])),
        replace(JOINED_INTERACTION_CASE, qualification=replace(JOINED_INTERACTION_CASE.qualification, action_cap=95)),
        replace(JOINED_INTERACTION_CASE, terminal=replace(JOINED_INTERACTION_CASE.terminal, expected_droplets=79)),
    ],
)
def test_identity_seed_mapping_revision_head_pass_limit_and_terminal_drift_fail_closed(changed):
    with pytest.raises(JoinedInteractionCaseError):
        validate_joined_interaction_case(changed)


def test_duplicate_stock_well_and_changed_design_b_count_fail_closed():
    case = JOINED_INTERACTION_CASE
    prepared = case.count_oracles[0]
    changed_b = replace(
        prepared,
        rows=tuple(
            replace(row, target_droplets=2)
            if (row.stock_id, row.well_id) == (DESIGN_B_STOCK_ID, "A3")
            else row
            for row in prepared.rows
        ),
    )

    with pytest.raises(JoinedInteractionCaseError, match="unique"):
        replace(prepared, rows=(prepared.rows[0], prepared.rows[0]) + prepared.rows[2:])
    with pytest.raises(JoinedInteractionCaseError, match="Design B"):
        validate_joined_interaction_case(replace(case, count_oracles=(changed_b,) + case.count_oracles[1:]))


def test_fixture_loader_rejects_missing_and_extra_contract_fields(tmp_path):
    payload = JOINED_INTERACTION_CASE.normalized()
    payload["unexpected"] = True
    extra_path = tmp_path / "extra.json"
    extra_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(JoinedInteractionCaseError, match="extra"):
        load_joined_interaction_case(extra_path)

    del payload["unexpected"]
    del payload["source"]["case_sha256"]
    missing_path = tmp_path / "missing.json"
    missing_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(JoinedInteractionCaseError, match="missing"):
        load_joined_interaction_case(missing_path)
