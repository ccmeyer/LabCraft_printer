from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from tools.virtual_workflows.execution_preflight_safeguards import (
    EXECUTION_PREFLIGHT_CATALOG_PATH,
    EXECUTION_PREFLIGHT_MATRIX_ID,
    EXPECTED_CASE_IDS,
    build_execution_preflight_fixture,
    completed_stock_context,
    execution_preflight_catalog,
    get_execution_preflight_case,
)
from tools.virtual_workflows.safeguards import SafeguardContractError


EXPECTED_SOURCE_CATALOG_SHA256 = (
    "6a954874220ed9b78561633722141aeabe8bbb701068fd6da3a6ae758ff9917c"
)
EXPECTED_MATRIX_CATALOG_SHA256 = (
    "2b86197e8530936e8b56b3d786d327443a5c9bef41ecda67a0b63193cfceb7de"
)
EXPECTED_CATALOG_FILE_SHA256 = (
    "f78232f82edd0ade6c6f0b0599c05b3217f9ea2efdcefc6131042a70cd74ab08"
)


def test_execution_preflight_catalog_is_literal_ordered_and_durable_keyed():
    catalog = execution_preflight_catalog()
    assert tuple(case.case_id for case in catalog.cases) == EXPECTED_CASE_IDS
    assert catalog.contract_sha256 == EXPECTED_SOURCE_CATALOG_SHA256
    assert len(catalog.cases) == 17
    assert {case.family for case in catalog.cases} == {
        "calibration",
        "identity",
        "lifecycle",
    }
    assert all(case.direct_required for case in catalog.cases)
    assert all(case.manifest_required for case in catalog.cases)
    assert all(case.fresh_process_required for case in catalog.cases)
    assert all(
        set(case.identity_keys)
        >= {"design_id", "plan_id", "progress_id", "stock_ids", "printer_head_ids", "calibration_ids"}
        for case in catalog.cases
    )


def test_execution_preflight_catalog_file_and_matrix_hashes_are_frozen():
    from tools.virtual_workflows.matrices import catalog_sha256

    assert hashlib.sha256(
        EXECUTION_PREFLIGHT_CATALOG_PATH.read_bytes()
    ).hexdigest() == EXPECTED_CATALOG_FILE_SHA256
    assert catalog_sha256(EXECUTION_PREFLIGHT_MATRIX_ID) == (
        EXPECTED_MATRIX_CATALOG_SHA256
    )


@pytest.mark.parametrize("case_id", EXPECTED_CASE_IDS)
def test_execution_preflight_fixture_round_trip_is_case_owned(case_id):
    case = get_execution_preflight_case(case_id)
    fixture, source = build_execution_preflight_fixture(case)
    assert source == EXECUTION_PREFLIGHT_CATALOG_PATH
    assert fixture["lifecycle"]["case"] == case.to_dict()
    assert fixture["lifecycle"]["case_sha256"] == case.contract_sha256
    assert fixture["lifecycle"]["catalog_sha256"] == (
        EXPECTED_SOURCE_CATALOG_SHA256
    )
    assert fixture["workload"]["completion_count"] == 0


def test_unknown_execution_preflight_case_fails_closed():
    with pytest.raises(SafeguardContractError, match="unsupported"):
        get_execution_preflight_case("unknown")


def test_partial_progress_gets_a_different_refusal_with_the_same_expected_message(tmp_path):
    from Model import ExperimentModel

    case = get_execution_preflight_case("progressed_stock_recalibration_rejected")
    partial = dict(case.setup["completed_well"], added_droplets=1)
    changed = replace(case, setup=dict(case.setup, completed_well=partial))
    experiment, stock = completed_stock_context(ExperimentModel(experiments_root=tmp_path), changed)
    decision = experiment.get_calibration_application_eligibility(
        stock_id=stock.stock_id, allow_recalibration=True
    )
    assert not decision["ok"] and decision["code"] == "printed_progress"
    assert "partially printed" in decision["message"]
    assert decision["message"] != case.expected.message
