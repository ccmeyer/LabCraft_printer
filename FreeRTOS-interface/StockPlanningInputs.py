"""Normalize stock targets and build the v1 input document used for plan reuse."""

import hashlib
import json
import math
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from FixedStock import fixed_stock_concentrations
from PrintingModes import normalize_printing_mode


def normalize_target_key(value: float) -> float:
    value = float(value)
    if abs(value) <= 1e-12:
        return 0.0
    return float(f"{value:.12g}")


def additional_targets_by_key(conditions) -> Dict[Tuple[str, Optional[str]], List[float]]:
    targets_by_key: Dict[Tuple[str, Optional[str]], Set[float]] = {}
    for condition in conditions:
        for key, target in (condition.targets or {}).items():
            targets_by_key.setdefault(key, set()).add(float(target))
    return {
        key: sorted(values)
        for key, values in targets_by_key.items()
    }


def effective_targets(
    option,
    additional_targets: Iterable[float],
    *,
    checkpoint: Callable[[], None] | None = None,
) -> List[float]:
    values = {
        normalize_target_key(float(target))
        for target in (getattr(option, "targets", []) or [])
    }
    for target in additional_targets:
        if checkpoint is not None:
            checkpoint()
        values.add(normalize_target_key(float(target)))
    return sorted(values)


def stock_fingerprint_number(value: Any) -> Any:
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        return str(number)
    return number


def canonical_payload_sha256(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def stock_allocation_input_document(
    *,
    factors,
    metadata: Mapping[str, Any],
    uploaded_reactions,
    additional_conditions,
    get_resolution_policy: Callable[[], Mapping[str, object]],
    checkpoint: Callable[[], None],
) -> Dict[str, Any]:
    """Project the design without storing mutable options or layout metadata."""
    number = stock_fingerprint_number
    factor_rows: List[Dict[str, Any]] = []
    for factor in factors:
        options = []
        for option in factor.options:
            key = (
                str(factor.name),
                None if factor.kind == "additive" else str(option.name),
            )
            # With no options, the first condition is read only after its checkpoint.
            extra = additional_targets_by_key(additional_conditions).get(key, ())
            options.append({
                "key": [key[0], key[1]],
                "targets": [
                    number(target)
                    for target in effective_targets(option, extra)
                ],
                "units": str(getattr(option, "units", "") or ""),
                "droplet_nL": number(getattr(option, "droplet_nL", 0.0)),
                "printing_mode": normalize_printing_mode(
                    getattr(option, "printing_mode", None)
                ),
                "starting_conc": number(
                    getattr(option, "starting_conc", 0.0) or 0.0
                ),
                "forced_stock_conc": number(
                    getattr(option, "forced_stock_conc", None)
                ),
                **({"forced_stock_concs": list(fixed_stock_concentrations(option))}
                   if getattr(option, "forced_stock_concs", None) is not None else {}),
                "max_stock_conc": number(
                    getattr(option, "max_stock_conc", None)
                ),
            })
        factor_rows.append({
            "name": str(factor.name),
            "kind": str(factor.kind),
            "options": options,
        })

    def _reaction_document(reaction: Mapping[Any, Any]) -> List[Dict[str, Any]]:
        # Check cancellation before allocating the next row of a large upload.
        checkpoint()
        return [
            {
                "key": [str(key[0]), key[1]],
                "target": number(target),
            }
            for key, target in sorted(
                (reaction or {}).items(), key=lambda item: str(item[0])
            )
        ]

    return {
        "schema": "labcraft.stock_allocation_inputs.v1",
        "metadata": {
            "target_reaction_volume_nL": number(
                metadata.get("target_reaction_volume_nL", 2000.0)
            ),
            "printed_volume_tolerance_nL": number(
                metadata.get("printed_volume_tolerance_nL", 50.0)
            ),
            "final_reaction_volume_nL": number(
                metadata.get(
                    "final_reaction_volume_nL",
                    metadata.get("target_reaction_volume_nL", 2000.0),
                )
            ),
            "allow_two_stock_solutions": bool(
                metadata.get("allow_two_stock_solutions", False)
            ),
            "allow_avoidable_target_grouping": bool(
                get_resolution_policy()["allow_avoidable_target_grouping"]
            ),
        },
        "factors": factor_rows,
        "uploaded_reactions": [
            _reaction_document(reaction)
            for reaction in (uploaded_reactions or [])
        ],
        "additional_condition_rows": [
            _reaction_document(condition.targets)
            for condition in additional_conditions
        ],
    }
