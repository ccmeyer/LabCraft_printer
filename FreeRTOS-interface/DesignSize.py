"""Count and validate experiment designs without enumerating reaction rows."""

import math
from dataclasses import dataclass
from typing import Iterable, Tuple


@dataclass(frozen=True)
class DesignSizeLimits:
    max_generated_reactions: int
    max_subset_source_combinations: int
    max_subset_intermediate_rows: int


@dataclass(frozen=True)
class DesignSizeEstimate:
    """Allocation-free summary of the reaction space for the current design."""

    mode: str
    factor_level_counts: Tuple[Tuple[str, int], ...]
    unreduced_factorial_count: int
    base_reaction_count: int
    replicate_count: int
    additional_condition_count: int
    total_runs: int
    subset_intermediate_rows: int = 0

    @property
    def base_reactions(self) -> int:
        return self.base_reaction_count

    @property
    def additional_condition_runs(self) -> int:
        return self.additional_condition_count


class DesignSizeLimitError(ValueError):
    """Raised before an unsafe or invalid reaction design is materialized."""

    def __init__(
        self,
        message: str,
        *,
        estimate: DesignSizeEstimate | None = None,
        code: str = "design_too_large",
        limit: int | None = None,
    ):
        super().__init__(message)
        self.estimate = estimate
        self.code = str(code)
        self.limit = limit


def _subset_intermediate_row_count(dimension_count: int, reduction: int) -> int:
    if dimension_count <= 0 or reduction <= 1:
        return 0
    # pyDOE3 constructs every complementary orthogonal array, plus an r x r
    # Latin square, before returning the first requested design.
    return int(max(reduction ** dimension_count, reduction ** 2))


def _subset_partition_size(level_count: int, partition: int, reduction: int) -> int:
    if partition < 0 or partition >= level_count:
        return 0
    return 1 + ((level_count - 1 - partition) // reduction)


def _estimate_subset_base_reactions(
    level_counts: list[int],
    reduction: int,
    *,
    unreduced_count: int,
    intermediate_rows: int,
    limits: DesignSizeLimits,
) -> int:
    if not level_counts:
        return 1
    if unreduced_count <= 0:
        return 0
    if (
        unreduced_count > limits.max_subset_source_combinations
        or intermediate_rows > limits.max_subset_intermediate_rows
    ):
        # This estimate will only be used in a rejection message. Avoid even
        # enumerating the small orthogonal-array index space until validated.
        return int(math.ceil(unreduced_count / reduction))

    if len(level_counts) == 1:
        return _subset_partition_size(level_counts[0], 0, reduction)

    # For the first GSD returned by pyDOE3, the first d-1 partition indices
    # vary freely and the final index is their sum modulo the reduction.
    # Counting partition sizes yields the exact row count without building
    # factor combinations or reaction dictionaries.
    def _count_partition_rows(
        factor_index: int,
        partition_sum: int,
        partial_count: int,
    ) -> int:
        if factor_index == len(level_counts) - 1:
            final_partition = partition_sum % reduction
            return partial_count * _subset_partition_size(
                level_counts[-1], final_partition, reduction
            )

        subtotal = 0
        for partition in range(reduction):
            partition_size = _subset_partition_size(
                level_counts[factor_index], partition, reduction
            )
            if partition_size:
                subtotal += _count_partition_rows(
                    factor_index + 1,
                    partition_sum + partition,
                    partial_count * partition_size,
                )
        return subtotal

    return int(_count_partition_rows(0, 0, 1))


def estimate_design_size(
    *,
    factor_level_counts: Tuple[Tuple[str, int], ...],
    has_factors: bool,
    uploaded_row_count: int | None,
    reduction: int,
    replicate_count: int,
    additional_replicates: Iterable[int],
    limits: DesignSizeLimits,
) -> DesignSizeEstimate:
    """Count explicit rows or manual levels, then apply the authored replicates."""
    additional_count = 0
    for value in additional_replicates:
        try:
            condition_replicates = int(value)
        except Exception:
            condition_replicates = 1
        additional_count += max(1, condition_replicates)

    intermediate_rows = 0
    if uploaded_row_count is not None:
        mode = "uploaded"
        unreduced_count = base_count = uploaded_row_count
    elif not has_factors:
        mode = "empty"
        unreduced_count = base_count = 0
    else:
        level_counts = [count for _name, count in factor_level_counts]
        # A configured all-zero choice group contributes one empty base row.
        unreduced_count = math.prod(level_counts) if all(n > 0 for n in level_counts) else 0
        if reduction > 1:
            mode = "subset"
            intermediate_rows = _subset_intermediate_row_count(len(level_counts), reduction)
            base_count = _estimate_subset_base_reactions(
                level_counts,
                reduction,
                unreduced_count=unreduced_count,
                intermediate_rows=intermediate_rows,
                limits=limits,
            )
        else:
            mode = "full_factorial"
            base_count = unreduced_count

    return DesignSizeEstimate(
        mode=mode,
        factor_level_counts=factor_level_counts,
        unreduced_factorial_count=unreduced_count,
        base_reaction_count=base_count,
        replicate_count=replicate_count,
        additional_condition_count=additional_count,
        total_runs=base_count * replicate_count + additional_count,
        subset_intermediate_rows=intermediate_rows,
    )


def validate_design_size(
    estimate: DesignSizeEstimate,
    *,
    limits: DesignSizeLimits,
    reject_empty: bool = True,
) -> DesignSizeEstimate:
    if (
        estimate.mode == "subset"
        and estimate.unreduced_factorial_count > limits.max_subset_source_combinations
    ):
        raise DesignSizeLimitError(
            "This subset design starts from "
            f"{estimate.unreduced_factorial_count:,} source combinations. "
            f"The safe limit is {limits.max_subset_source_combinations:,}. "
            "Use an explicit row-based CSV for a large reduced design. No reactions were generated.",
            estimate=estimate,
            code="subset_source_too_large",
            limit=limits.max_subset_source_combinations,
        )
    if (
        estimate.mode == "subset"
        and estimate.subset_intermediate_rows > limits.max_subset_intermediate_rows
    ):
        raise DesignSizeLimitError(
            "This subset design would require approximately "
            f"{estimate.subset_intermediate_rows:,} intermediate rows. "
            f"The safe limit is {limits.max_subset_intermediate_rows:,}. "
            "Use an explicit row-based CSV instead. No reactions were generated.",
            estimate=estimate,
            code="subset_intermediate_too_large",
            limit=limits.max_subset_intermediate_rows,
        )
    if estimate.total_runs > limits.max_generated_reactions:
        raise DesignSizeLimitError(
            f"This design would generate {estimate.total_runs:,} reactions. "
            f"The model limit is {limits.max_generated_reactions:,}. "
            "No reactions were generated.",
            estimate=estimate,
            code="design_too_large",
            limit=limits.max_generated_reactions,
        )
    if estimate.base_reaction_count > limits.max_generated_reactions:
        raise DesignSizeLimitError(
            f"This design would enumerate {estimate.base_reaction_count:,} base reactions. "
            f"The model limit is {limits.max_generated_reactions:,}. "
            "No reactions were generated.",
            estimate=estimate,
            code="design_too_large",
            limit=limits.max_generated_reactions,
        )
    if reject_empty and (estimate.mode == "empty" or estimate.total_runs <= 0):
        raise DesignSizeLimitError(
            "Add at least one reagent or import a reaction design.",
            estimate=estimate,
            code="empty_design",
        )
    return estimate
