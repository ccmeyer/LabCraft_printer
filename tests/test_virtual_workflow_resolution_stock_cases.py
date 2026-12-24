from __future__ import annotations

import json
from decimal import Decimal
from itertools import product

from tools.virtual_workflows.experiment_design_cases import frozen_text_sha256
from tools.virtual_workflows.journeys import get_journey_definition
from tools.virtual_workflows.registry import get_registered_scenario
from tools.virtual_workflows.resolution_stock_cases import (
    EXPECTED_CASE_SHA256,
    EXPECTED_FIXTURE_SHA256,
    IMPORT_CASE_ID,
    PROGRESS_GUARD_CASE_ID,
    SINGLE_CASE,
    SINGLE_CASE_ID,
    SINGLE_FIXTURE_PATH,
    TWO_STOCK_CASE,
    TWO_STOCK_CASE_ID,
    TWO_STOCK_FIXTURE_PATH,
    load_auxiliary_fixture,
)


def test_resolution_stock_fixtures_and_normalized_hashes_are_frozen():
    for case, path in (
        (SINGLE_CASE, SINGLE_FIXTURE_PATH),
        (TWO_STOCK_CASE, TWO_STOCK_FIXTURE_PATH),
    ):
        assert frozen_text_sha256(path) == EXPECTED_FIXTURE_SHA256[case.case_id]
        assert case.sha256() == EXPECTED_CASE_SHA256[case.case_id]
        assert len(case.count_oracle_sha256()) == 64
        assert case.optimizer_expectations.seed_rank.total_distinct_level_loss == 1
        assert case.optimizer_expectations.selected_rank.total_distinct_level_loss == 0
        assert len({stock.stock_id for stock in case.stocks}) == len(case.stocks)
        assert sum(
            row.expected_intents for row in case.execution_passes
        ) == case.terminal.expected_intents
        assert sum(
            row.expected_droplets for row in case.execution_passes
        ) == case.terminal.expected_droplets


def test_resolution_stock_literal_counts_and_revisions_are_exact():
    single = {
        (row.stock_id, row.well_id): row.target_droplets
        for row in SINGLE_CASE.oracle("all_stocks_calibrated").rows
    }
    assert [single[("R_322.58_mM", f"A{index}")] for index in range(1, 5)] == [
        1,
        2,
        8,
        31,
    ]
    assert [single.get(("Water_1.00_--", f"A{index}"), 0) for index in range(1, 5)] == [
        30,
        29,
        23,
        0,
    ]
    assert [
        (row.expected_intents, row.expected_droplets, row.cumulative_completion)
        for row in TWO_STOCK_CASE.execution_passes
    ] == [(2, 5, 2), (4, 46, 6), (4, 39, 10)]
    assert (
        TWO_STOCK_CASE.terminal.expected_intents,
        TWO_STOCK_CASE.terminal.expected_droplets,
        TWO_STOCK_CASE.terminal.expected_completed_wells,
    ) == (10, 90, 10)
    assert [row.output_revision for row in SINGLE_CASE.calibrations] == [3, 4, 5]
    assert [row.output_revision for row in TWO_STOCK_CASE.calibrations] == [3, 4, 5]
    assert SINGLE_CASE.terminal.terminal_revision == 6
    assert TWO_STOCK_CASE.terminal.terminal_revision == 6


def test_paired_counts_follow_the_volume_budget_at_each_calibration():
    """Exhaust the small example independently of the application's stock solver."""
    case = TWO_STOCK_CASE
    high, low, fill = case.stocks
    budget = Decimal(case.editor.printed_volume_nL)
    targets = case.design_case.reagents[0].targets
    volumes = {stock.stock_id: Decimal("10") for stock in case.stocks}
    previous = case.oracle("prepared").keyed()
    checkpoints = ("high_calibrated", "fill_calibrated", "all_stocks_calibrated")
    for name, calibration in zip(checkpoints, case.calibrations, strict=True):
        volumes[calibration.stock_id] = Decimal(calibration.droplet_volume_nL)
        current = case.oracle(name).keyed()
        for well, target in zip(case.editor.selected_well_ids, targets, strict=True):
            amount = Decimal(target) * Decimal(case.editor.final_volume_nL)
            old = (previous.get((high.stock_id, well), 0), previous.get((low.stock_id, well), 0))
            choices = []
            for h, l in product(range(25), repeat=2):  # 240 nL at 10 nL or more per drop
                vh, vl = h * volumes[high.stock_id], l * volumes[low.stock_id]
                if vh + vl <= budget:
                    error = abs(Decimal(high.concentration) * vh + Decimal(low.concentration) * vl - amount)
                    choices.append((error, vh + vl, abs(h - old[0]) + abs(l - old[1]), h, l))
            _, used, _, h, l = min(choices)
            assert (current.get((high.stock_id, well), 0), current[(low.stock_id, well)]) == (h, l)
            # Default fill fits the budget. Measured fill uses the nearest integer count.
            remaining = (budget - used) / volumes[fill.stock_id]
            assert current[(fill.stock_id, well)] == (
                int(remaining) if name == "high_calibrated" else round(remaining)
            )
        previous = current


def test_resolution_stock_auxiliary_fixtures_and_registration_are_consistent():
    for case_id in (PROGRESS_GUARD_CASE_ID, IMPORT_CASE_ID):
        payload, path = load_auxiliary_fixture(case_id)
        assert payload["fixture_id"] == case_id
        assert frozen_text_sha256(path) == EXPECTED_FIXTURE_SHA256[case_id]
        if case_id == PROGRESS_GUARD_CASE_ID:
            first_pass = TWO_STOCK_CASE.execution_passes[0]
            assert payload["workload"]["completion_count"] == first_pass.expected_intents
            assert payload["expected"]["printed_droplets"] == first_pass.expected_droplets
    for case_id in (
        SINGLE_CASE_ID,
        TWO_STOCK_CASE_ID,
        PROGRESS_GUARD_CASE_ID,
        IMPORT_CASE_ID,
    ):
        registered = get_registered_scenario(case_id)
        journey = get_journey_definition(case_id)
        assert registered.registry_id == journey.registry_id == case_id
        assert registered.workload_id == journey.workload_id == case_id
        assert registered.fixture_path.resolve() == journey.fixture_loader()[1].resolve()


def test_two_stock_import_csv_truth_is_literal_and_parseable():
    fixture, path = load_auxiliary_fixture(IMPORT_CASE_ID)
    root = path.parent
    design = (root / fixture["design_csv"]).read_text(encoding="utf-8")
    maximum = (root / fixture["max_stock_csv"]).read_text(encoding="utf-8")
    assert design.replace("\r\n", "\n") == "Well,R mM\nA1,0.1\nA2,0.2\n"
    assert maximum.replace("\r\n", "\n") == "reagent,stock_conc,units\nR,10,mM\n"
    assert json.loads(json.dumps(fixture["expected_target_mappings"])) == {
        "R_10.00_mM": {"0.1": 0, "0.2": 1},
        "R_5.00_mM": {"0.1": 1, "0.2": 0},
    }
