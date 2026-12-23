"""Immutable characterization candidates and their registration checks."""

import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping


def _freeze_candidate_value(value):
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_candidate_value(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_candidate_value(item) for item in value)
    return value


def _thaw_candidate_value(value):
    if isinstance(value, Mapping):
        return {
            str(key): _thaw_candidate_value(item) for key, item in value.items()
        }
    if isinstance(value, tuple):
        return [_thaw_candidate_value(item) for item in value]
    return value


@dataclass(frozen=True)
class TransientCharacterizationCandidate:
    """In-memory characterization candidate presented by an external source."""

    candidate_id: str
    source_kind: str
    summary_row: Mapping[str, Any]
    request_fingerprint: str
    result_fingerprint: str
    printer_head_id: str
    stock_id: str
    factor_name: str
    option_name: str | None
    is_fill: bool
    printing_mode: str
    requested_printing_mode: str | None = None
    application_allowed: bool = True
    application_block_reason: str | None = None
    application_record_state: str = "pending_apply"

    def __post_init__(self):
        if not isinstance(self.application_allowed, bool):
            raise TypeError("application_allowed must be boolean")
        if self.application_block_reason is not None and not str(
            self.application_block_reason
        ).strip():
            raise ValueError("application_block_reason must be nonempty when provided")
        record_state = str(self.application_record_state or "").strip().lower()
        if record_state not in {
            "pending_apply",
            "generated_unapplied",
            "applied_history",
        }:
            raise ValueError("application_record_state is invalid")
        object.__setattr__(self, "application_record_state", record_state)
        object.__setattr__(
            self,
            "summary_row",
            _freeze_candidate_value(dict(self.summary_row or {})),
        )


def normalized_candidate_identity(payload):
    payload = dict(payload or {})
    return {
        "printer_head_id": str(payload.get("printer_head_id") or ""),
        "stock_id": str(payload.get("stock_id") or ""),
        "factor_name": str(payload.get("factor_name") or ""),
        "option_name": str(payload.get("option_name") or ""),
        "is_fill": bool(payload.get("is_fill")),
        "printing_mode": str(payload.get("printing_mode") or "").strip().lower(),
    }


def candidate_row_fingerprint(row):
    row = dict(row or {})

    def _normalize(value):
        if value is None:
            return None
        if isinstance(value, bool):
            return bool(value)
        if isinstance(value, (int, float)):
            return round(float(value), 9)
        return str(value)

    return tuple(
        _normalize(row.get(key))
        for key in (
            "run_id",
            "phase",
            "timestamp",
            "pw_us",
            "pressure_psi",
            "mean_nL",
        )
    )


def build_characterization_candidate_entry(candidate, *, identity_field):
    if not isinstance(candidate, TransientCharacterizationCandidate):
        raise TypeError(
            "candidate must be a TransientCharacterizationCandidate"
        )
    required_strings = {
        "candidate_id": candidate.candidate_id,
        "source_kind": candidate.source_kind,
        "request_fingerprint": candidate.request_fingerprint,
        "result_fingerprint": candidate.result_fingerprint,
        "printer_head_id": candidate.printer_head_id,
        "stock_id": candidate.stock_id,
        "factor_name": candidate.factor_name,
    }
    missing = [name for name, value in required_strings.items() if not str(value or "").strip()]
    if missing:
        raise ValueError(
            "transient candidate is missing: " + ", ".join(sorted(missing))
        )
    if candidate.candidate_id != candidate.result_fingerprint:
        raise ValueError("transient candidate ID must equal its result fingerprint")
    applied_mode = str(candidate.printing_mode or "").strip().lower()
    requested_mode = str(
        candidate.requested_printing_mode or applied_mode
    ).strip().lower()
    if applied_mode not in {"droplet", "stream"}:
        raise ValueError("transient candidate applied mode is invalid")
    if requested_mode not in {"droplet", "stream"}:
        raise ValueError("transient candidate requested mode is invalid")

    row = _thaw_candidate_value(candidate.summary_row)
    if row.get("synthetic") is not True:
        raise ValueError("transient candidate must be explicitly synthetic")
    if row.get("synthetic_request_fingerprint") != candidate.request_fingerprint:
        raise ValueError("transient candidate request fingerprint does not match")
    if row.get("synthetic_result_fingerprint") != candidate.result_fingerprint:
        raise ValueError("transient candidate result fingerprint does not match")
    source_fingerprint = row.get("source_row_fingerprint")
    if not isinstance(source_fingerprint, (list, tuple)) or len(source_fingerprint) != 6:
        raise ValueError("transient candidate source-row fingerprint is invalid")
    if tuple(source_fingerprint) != candidate_row_fingerprint(row):
        raise ValueError("transient candidate source-row fingerprint does not match")
    row_mode = str(row.get("printing_mode") or "").strip().lower()
    row_requested_mode = str(
        row.get("original_printing_mode") or requested_mode
    ).strip().lower()
    row_applied_mode = str(
        row.get("applied_printing_mode") or row_mode
    ).strip().lower()
    if (
        row_mode != applied_mode
        or row_requested_mode != requested_mode
        or row_applied_mode != applied_mode
    ):
        raise ValueError("transient candidate mode identity does not match")
    try:
        mean_nl = float(row.get("mean_nL"))
        pressure = float(row.get("pressure_psi"))
        pulse_width = int(round(float(row.get("pw_us"))))
    except (TypeError, ValueError) as exc:
        raise ValueError("transient candidate contains unusable values") from exc
    volume_valid = (
        1.0 <= mean_nl < 40.0
        if applied_mode == "droplet"
        else 40.0 <= mean_nl <= 250.0
    )
    if not (
        math.isfinite(mean_nl)
        and math.isfinite(pressure)
        and volume_valid
        and pulse_width > 0
    ):
        raise ValueError(
            f"transient candidate values are outside {applied_mode} bounds"
        )

    row.update(
        {
            str(identity_field): candidate.candidate_id,
            "original_printing_mode": requested_mode,
            "applied_printing_mode": applied_mode,
            "application_record_state": candidate.application_record_state,
            "source_filter_key": "synthetic",
            "phase_label": "Synthetic",
        }
    )
    return {
        "candidate": candidate,
        "row": row,
    }
