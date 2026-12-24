"""Additional experiment conditions and their saved design representation."""

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass
class AdditionalConditionSpec:
    label: str
    targets: Dict[Tuple[str, Optional[str]], float]
    replicates: int = 1


def copy_condition(condition: AdditionalConditionSpec) -> AdditionalConditionSpec:
    return AdditionalConditionSpec(
        label=str(condition.label),
        targets=dict(condition.targets),
        replicates=int(condition.replicates),
    )


def normalize_target_key(raw_key) -> tuple[str, Optional[str]] | None:
    if isinstance(raw_key, (tuple, list)) and len(raw_key) >= 1:
        factor = raw_key[0]
        option = raw_key[1] if len(raw_key) > 1 else None
    else:
        factor = raw_key
        option = None

    factor_name = str(factor or "").strip()
    if not factor_name:
        return None

    if option is None:
        option_name = None
    else:
        option_name = str(option).strip() or None

    return (factor_name, option_name)


def normalize_targets(raw_targets) -> Dict[Tuple[str, Optional[str]], float]:
    targets: Dict[Tuple[str, Optional[str]], float] = {}

    def _store(raw_key, raw_value):
        key = normalize_target_key(raw_key)
        if key is None:
            return
        try:
            value = float(raw_value)
        except Exception:
            value = 0.0
        if not math.isfinite(value):
            value = 0.0
        targets[key] = float(value)

    if isinstance(raw_targets, dict):
        for raw_key, raw_value in raw_targets.items():
            _store(raw_key, raw_value)
    elif isinstance(raw_targets, list):
        for item in raw_targets:
            if isinstance(item, dict):
                _store(
                    (item.get("factor"), item.get("option", None)),
                    item.get("target", 0.0),
                )
            elif isinstance(item, (tuple, list)) and len(item) >= 3:
                _store((item[0], item[1]), item[2])

    return targets


def normalize_conditions(raw_conditions) -> List[AdditionalConditionSpec]:
    if raw_conditions is None:
        return []

    if isinstance(raw_conditions, dict):
        raw_conditions = raw_conditions.get("conditions", [])

    if not isinstance(raw_conditions, list):
        return []

    normalized: List[AdditionalConditionSpec] = []
    for index, raw_condition in enumerate(raw_conditions, start=1):
        if isinstance(raw_condition, AdditionalConditionSpec):
            raw_label = raw_condition.label
            raw_targets = raw_condition.targets
            raw_replicates = raw_condition.replicates
        elif isinstance(raw_condition, dict):
            raw_label = raw_condition.get("label", "")
            raw_targets = raw_condition.get("targets", {})
            raw_replicates = raw_condition.get("replicates", 1)
        else:
            continue

        label = str(raw_label or "").strip() or f"Condition {index}"
        try:
            replicates = int(raw_replicates)
        except Exception:
            replicates = 1
        if replicates < 1:
            replicates = 1

        normalized.append(
            AdditionalConditionSpec(
                label=label,
                targets=normalize_targets(raw_targets),
                replicates=int(replicates),
            )
        )

    return normalized


def serialize_conditions(conditions: Iterable[AdditionalConditionSpec]) -> dict:
    return {
        "schema_version": 1,
        "conditions": [
            {
                "label": condition.label,
                "replicates": int(condition.replicates),
                "targets": [
                    {
                        "factor": factor,
                        "option": option,
                        "target": float(target),
                    }
                    for (factor, option), target in condition.targets.items()
                ],
            }
            for condition in conditions
        ],
    }
