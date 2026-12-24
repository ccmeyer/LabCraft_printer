"""Stock plan scoring for accuracy refinement and target resolution.

The optimizer supplies evaluated rows and feasible plans. Accuracy compares
values with a tolerance. Resolution uses exact lexicographic ranks.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from StockPlanningInputs import normalize_target_key

if TYPE_CHECKING:
    from Model import SingleStockPlan, TwoStockPlan


@dataclass(frozen=True)
class PlanAccuracyScore:
    worst_abs_error: float
    mean_abs_error: float
    concentration_burden: float
    max_volume_nL: float


@dataclass(frozen=True)
class PlanResolutionScore:
    lost_levels: int
    n_stocks: int
    worst_abs_error: float
    mean_abs_error: float
    error_sum: float
    target_count: int
    concentration_burden: float
    max_volume_nL: float


def summarize_target_resolution_rows(
    rows: Iterable[Mapping[str, Any]],
) -> Dict[str, Any]:
    requested_rows: Dict[float, Dict[str, Any]] = {}
    for raw_row in rows or []:
        row = dict(raw_row or {})
        requested = normalize_target_key(
            float(row.get("requested_final", 0.0) or 0.0)
        )
        requested_rows.setdefault(requested, row)

    achieved_groups: Dict[float, List[Tuple[float, Dict[str, Any]]]] = {}
    for requested, row in requested_rows.items():
        achieved = normalize_target_key(
            float(row.get("achieved_final", 0.0) or 0.0)
        )
        achieved_groups.setdefault(achieved, []).append((requested, row))

    collapsed_groups: List[Dict[str, Any]] = []
    for achieved, entries in sorted(achieved_groups.items()):
        if len(entries) <= 1:
            continue
        ordered = sorted(entries, key=lambda item: item[0])
        collapsed_groups.append({
            "achieved_final": float(achieved),
            "requested_targets": [float(requested) for requested, _row in ordered],
            "droplet_assignments": [
                copy.deepcopy(row.get("droplets", 0))
                for _requested, row in ordered
            ],
        })

    requested_count = len(requested_rows)
    achieved_count = len(achieved_groups)
    return {
        "requested_level_count": int(requested_count),
        "achieved_level_count": int(achieved_count),
        "lost_level_count": int(max(0, requested_count - achieved_count)),
        "collapsed_groups": collapsed_groups,
    }


def _absolute_errors(rows: Iterable[Mapping[str, Any]]) -> List[float]:
    return [abs(float(row.get("abs_error", 0.0) or 0.0)) for row in rows]


def score_resolution_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    lost_levels: int,
    n_stocks: int,
    concentration_burden: float,
    max_volume_nL: float,
) -> PlanResolutionScore:
    errors = _absolute_errors(rows)
    error_sum = float(sum(errors))
    return PlanResolutionScore(
        lost_levels=int(lost_levels),
        n_stocks=int(n_stocks),
        worst_abs_error=float(max(errors, default=0.0)),
        mean_abs_error=float(error_sum / len(errors)) if errors else 0.0,
        error_sum=error_sum,
        target_count=len(errors),
        concentration_burden=concentration_burden,
        max_volume_nL=float(max_volume_nL),
    )


def summarize_plan_accuracy_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    concentration_burden: float,
    max_volume_nL: float,
) -> PlanAccuracyScore:
    errors = _absolute_errors(rows)
    return PlanAccuracyScore(
        worst_abs_error=float(max(errors, default=0.0)),
        mean_abs_error=float(sum(errors) / len(errors)) if errors else 0.0,
        concentration_burden=float(concentration_burden),
        max_volume_nL=float(max_volume_nL),
    )


def accuracy_score_is_better(
    candidate: PlanAccuracyScore,
    incumbent: PlanAccuracyScore,
    *,
    tol: float = 1e-12,
) -> bool:
    candidate_values = (
        float(candidate.worst_abs_error),
        float(candidate.mean_abs_error),
        float(candidate.concentration_burden),
        float(candidate.max_volume_nL),
    )
    incumbent_values = (
        float(incumbent.worst_abs_error),
        float(incumbent.mean_abs_error),
        float(incumbent.concentration_burden),
        float(incumbent.max_volume_nL),
    )
    for cand_value, inc_value in zip(candidate_values, incumbent_values):
        if cand_value < inc_value - tol:
            return True
        if cand_value > inc_value + tol:
            return False
    return False


def compare_accuracy_candidates(
    left: Tuple[int, PlanAccuracyScore],
    right: Tuple[int, PlanAccuracyScore],
) -> int:
    if accuracy_score_is_better(left[1], right[1]):
        return -1
    if accuracy_score_is_better(right[1], left[1]):
        return 1
    return (left[0] > right[0]) - (left[0] < right[0])


def two_stock_accuracy_values(plan: TwoStockPlan) -> Tuple[float, float, float, float]:
    return (
        float(plan.worst_abs_error),
        float(plan.mean_abs_error),
        float(plan.conc_sum),
        float(plan.max_volume_nL),
    )


def two_stock_candidate_rank(plan: TwoStockPlan, *, resolution_first: bool) -> Tuple[Any, ...]:
    """Rank duplicate mappings and candidates retained at an early stop."""
    loss = (int(plan.lost_levels),) if resolution_first else ()
    return (
        not bool(plan.fits_nominal_volume),
        *loss,
        *two_stock_accuracy_values(plan),
        tuple(float(value) for value in plan.deltas),
    )


def two_stock_frontier_rank(plan: TwoStockPlan) -> Tuple[bool, float, float]:
    return (not bool(plan.fits_nominal_volume), plan.conc_sum, plan.max_volume_nL)


def resolution_criteria(score: PlanResolutionScore) -> Tuple[Any, ...]:
    """Common criteria for local ordering and dominance comparison."""
    return (
        int(score.lost_levels),
        int(score.n_stocks),
        float(score.worst_abs_error),
        float(score.error_sum),
        float(score.concentration_burden),
        float(score.max_volume_nL),
    )


def resolution_search_order(entry: Mapping[str, Any]) -> Tuple[Any, ...]:
    """For traversal, prefer lower volume immediately after level loss."""
    score = entry["score"]
    return (
        int(score.lost_levels),
        float(score.max_volume_nL),
        int(score.n_stocks),
        float(score.worst_abs_error),
        float(score.error_sum),
        float(score.concentration_burden),
        entry["semantic_signature"],
    )


def canonical_resolution_key(
    key: Tuple[str, Optional[str]],
) -> Tuple[str, str, str, str]:
    factor = str(key[0])
    option = "" if key[1] in (None, "") else str(key[1])
    return (factor.casefold(), factor, option.casefold(), option)


def selection_tie_break(
    evaluations: Mapping[Tuple[str, Optional[str]], Mapping[str, Any]],
    plan_signature: Callable[[SingleStockPlan | TwoStockPlan], Tuple[Any, ...]],
) -> Tuple[Any, ...]:
    return tuple(
        (
            canonical_resolution_key(key),
            plan_signature(evaluations[key]["plan"]),
        )
        for key in sorted(evaluations, key=canonical_resolution_key)
    )


def resolution_details_order(
    details: Mapping[str, Any],
) -> Tuple[Any, ...]:
    return (
        tuple(details["rank"]),
        tuple(details.get("tie_break") or ()),
    )


def resolution_rank(
    *,
    total_loss: int,
    worst_loss: int,
    extra_stocks: int,
    worst_error: float,
    error_sum: float,
    target_count: int,
    concentration_burden: float,
    volume_nL: float,
) -> Tuple[Any, ...]:
    """Use the same ordering for seeds, full selections and pruning bounds."""
    return (
        int(total_loss),
        int(worst_loss),
        int(extra_stocks),
        float(worst_error),
        float(error_sum / target_count) if target_count else 0.0,
        float(concentration_burden),
        float(volume_nL),
    )


def resolution_rank_payload(
    details: Optional[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not details:
        return None
    quality = tuple(details.get("quality") or details.get("rank") or ())
    if len(quality) != 7:
        raise ValueError("Resolution rank must contain seven components.")
    evaluation_count = len(details.get("evaluations", {}))
    return {
        "total_distinct_level_loss": int(quality[0]),
        "worst_reagent_level_loss": int(quality[1]),
        "stock_solution_count": int(evaluation_count + int(quality[2])),
        "worst_abs_error": float(quality[3]),
        "mean_abs_error": float(quality[4]),
        "concentration_burden": float(quality[5]),
        "printed_volume_nL": float(quality[6]),
    }
