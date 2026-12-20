from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Mapping


SCHEMA_NAME = "labcraft.execution_plan"
SCHEMA_VERSION = 1
BOUNDARY_SCHEMA_VERSION = 2
SEGMENT_SCHEMA_VERSION = 3
PROGRESS_REFERENCE_SCHEMA_VERSION = 1
PRINTING_MODES = frozenset({"droplet", "stream"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_WELL_ID_RE = re.compile(r"^([A-Z]+)([1-9][0-9]*)$")


class ExecutionPlanValidationError(ValueError):
    """Raised when an execution-plan document violates the v1 contract."""


class ExecutionPlanIOError(OSError):
    """Raised when an execution-plan document cannot be read or written."""


class ExecutionPlanState(str, Enum):
    PREPARED = "prepared"
    ACTIVE = "active"
    COMPLETED = "completed"
    ABORTED = "aborted"


@dataclass(frozen=True)
class ProgressExecutionReference:
    plan_id: str
    plan_revision: int

    def __post_init__(self) -> None:
        plan_id = _require_string(self.plan_id, "progress.__execution__.plan_id")
        try:
            parsed_id = uuid.UUID(plan_id)
        except ValueError as exc:
            raise _error(
                "progress.__execution__.plan_id", "must be a valid UUID"
            ) from exc
        if str(parsed_id) != plan_id:
            raise _error(
                "progress.__execution__.plan_id", "must use canonical UUID form"
            )
        _require_int(
            self.plan_revision,
            "progress.__execution__.plan_revision",
            minimum=1,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PROGRESS_REFERENCE_SCHEMA_VERSION,
            "plan_id": self.plan_id,
            "plan_revision": self.plan_revision,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "ProgressExecutionReference":
        obj = _require_fields(
            payload,
            fields={"schema_version", "plan_id", "plan_revision"},
            path="progress.__execution__",
        )
        version = _require_int(
            obj["schema_version"],
            "progress.__execution__.schema_version",
            minimum=1,
        )
        if version != PROGRESS_REFERENCE_SCHEMA_VERSION:
            raise _error(
                "progress.__execution__.schema_version",
                f"unsupported version {version}",
            )
        return cls(
            plan_id=obj["plan_id"],
            plan_revision=obj["plan_revision"],
        )


def _error(path: str, message: str) -> ExecutionPlanValidationError:
    return ExecutionPlanValidationError(f"{path}: {message}")


def _require_object(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _error(path, "must be a JSON object")
    return value


def _require_fields(
    value: Any,
    *,
    fields: set[str],
    path: str,
) -> Mapping[str, Any]:
    obj = _require_object(value, path)
    actual = set(obj)
    missing = sorted(fields - actual)
    unknown = sorted(actual - fields)
    if missing:
        raise _error(path, f"missing required field(s): {', '.join(missing)}")
    if unknown:
        raise _error(path, f"unknown field(s): {', '.join(unknown)}")
    return obj


def _require_string(value: Any, path: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise _error(path, "must be a string")
    if value != value.strip():
        raise _error(path, "must not contain leading or trailing whitespace")
    if not allow_empty and not value:
        raise _error(path, "must not be empty")
    return value


def _optional_string(value: Any, path: str) -> str | None:
    if value is None:
        return None
    return _require_string(value, path)


def _require_int(value: Any, path: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _error(path, "must be an integer")
    if minimum is not None and value < minimum:
        raise _error(path, f"must be at least {minimum}")
    return value


def _require_number(
    value: Any,
    path: str,
    *,
    minimum: float | None = None,
    exclusive_minimum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _error(path, "must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise _error(path, "must be finite")
    if minimum is not None and number < minimum:
        raise _error(path, f"must be at least {minimum:g}")
    if exclusive_minimum is not None and number <= exclusive_minimum:
        raise _error(path, f"must be greater than {exclusive_minimum:g}")
    return number


def _optional_positive_number(value: Any, path: str) -> float | None:
    if value is None:
        return None
    return _require_number(value, path, exclusive_minimum=0.0)


def _parse_utc_timestamp(value: Any, path: str) -> datetime:
    text = _require_string(value, path)
    if not text.endswith("Z"):
        raise _error(path, "must be an ISO-8601 UTC timestamp ending in 'Z'")
    try:
        parsed = datetime.fromisoformat(text[:-1] + "+00:00")
    except ValueError as exc:
        raise _error(path, "must be a valid ISO-8601 UTC timestamp") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise _error(path, "must use UTC")
    return parsed


def _row_number(row_text: str) -> int:
    value = 0
    for char in row_text:
        value = value * 26 + (ord(char) - ord("A") + 1)
    return value


def _validate_well_id(well_id: str, plate: "ExecutionPlate", path: str) -> None:
    match = _WELL_ID_RE.fullmatch(well_id)
    if match is None:
        raise _error(path, "must use plate notation such as 'A1' or 'AA12'")
    row = _row_number(match.group(1))
    column = int(match.group(2))
    if row > plate.rows or column > plate.columns:
        raise _error(path, f"is outside the declared {plate.rows}x{plate.columns} plate")


@dataclass(frozen=True)
class ExecutionPlate:
    name: str
    rows: int
    columns: int

    def __post_init__(self) -> None:
        _require_string(self.name, "plate.name")
        _require_int(self.rows, "plate.rows", minimum=1)
        _require_int(self.columns, "plate.columns", minimum=1)


@dataclass(frozen=True)
class ExecutionVolumeBasis:
    target_printed_volume_nL: float
    final_reaction_volume_nL: float
    design_optimization_tolerance_nL: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "target_printed_volume_nL",
            _require_number(
                self.target_printed_volume_nL,
                "volume_basis.target_printed_volume_nL",
                exclusive_minimum=0.0,
            ),
        )
        object.__setattr__(
            self,
            "final_reaction_volume_nL",
            _require_number(
                self.final_reaction_volume_nL,
                "volume_basis.final_reaction_volume_nL",
                exclusive_minimum=0.0,
            ),
        )
        object.__setattr__(
            self,
            "design_optimization_tolerance_nL",
            _require_number(
                self.design_optimization_tolerance_nL,
                "volume_basis.design_optimization_tolerance_nL",
                minimum=0.0,
            ),
        )


@dataclass(frozen=True)
class ExecutionStock:
    stock_id: str
    factor_name: str
    option_name: str | None
    reagent_name: str
    concentration: float
    units: str
    printing_mode: str
    intended_volume_nL: float | None
    effective_volume_nL: float
    printer_head_id: str | None
    calibration_record_key: str | None

    def __post_init__(self) -> None:
        _require_string(self.stock_id, "stock.stock_id")
        _require_string(self.factor_name, f"stocks.{self.stock_id}.factor_name")
        _optional_string(self.option_name, f"stocks.{self.stock_id}.option_name")
        _require_string(self.reagent_name, f"stocks.{self.stock_id}.reagent_name")
        object.__setattr__(
            self,
            "concentration",
            _require_number(
                self.concentration,
                f"stocks.{self.stock_id}.concentration",
                minimum=0.0,
            ),
        )
        _require_string(self.units, f"stocks.{self.stock_id}.units")
        mode = _require_string(self.printing_mode, f"stocks.{self.stock_id}.printing_mode")
        if mode not in PRINTING_MODES:
            raise _error(
                f"stocks.{self.stock_id}.printing_mode",
                f"must be one of: {', '.join(sorted(PRINTING_MODES))}",
            )
        object.__setattr__(
            self,
            "intended_volume_nL",
            _optional_positive_number(
                self.intended_volume_nL,
                f"stocks.{self.stock_id}.intended_volume_nL",
            ),
        )
        object.__setattr__(
            self,
            "effective_volume_nL",
            _require_number(
                self.effective_volume_nL,
                f"stocks.{self.stock_id}.effective_volume_nL",
                exclusive_minimum=0.0,
            ),
        )
        _optional_string(self.printer_head_id, f"stocks.{self.stock_id}.printer_head_id")
        _optional_string(
            self.calibration_record_key,
            f"stocks.{self.stock_id}.calibration_record_key",
        )


@dataclass(frozen=True)
class ExecutionDispense:
    stock_id: str
    target_dispenses: int

    def __post_init__(self) -> None:
        _require_string(self.stock_id, "dispense.stock_id")
        _require_int(self.target_dispenses, "dispense.target_dispenses", minimum=0)


@dataclass(frozen=True)
class ExecutionWell:
    well_id: str
    reaction_id: str
    dispenses: tuple[ExecutionDispense, ...]
    expected_printed_volume_nL: float

    def __post_init__(self) -> None:
        _require_string(self.well_id, "well.well_id")
        _require_string(self.reaction_id, f"wells.{self.well_id}.reaction_id")
        dispenses = tuple(self.dispenses)
        if any(not isinstance(item, ExecutionDispense) for item in dispenses):
            raise _error(f"wells.{self.well_id}.reagents", "must contain ExecutionDispense values")
        ids = [item.stock_id for item in dispenses]
        if len(ids) != len(set(ids)):
            raise _error(f"wells.{self.well_id}.reagents", "contains duplicate stock IDs")
        object.__setattr__(self, "dispenses", tuple(sorted(dispenses, key=lambda item: item.stock_id)))
        object.__setattr__(
            self,
            "expected_printed_volume_nL",
            _require_number(
                self.expected_printed_volume_nL,
                f"wells.{self.well_id}.expected_printed_volume_nL",
                minimum=0.0,
            ),
        )


@dataclass(frozen=True)
class CalibrationBoundary:
    """Cumulative completed wells at a confirmed change. The first covering entry wins."""

    revision: int
    stock_id: str
    recorded_at_utc: str
    reason: str
    previous_record_id: str | None
    previous_head_id: str
    previous_volume_nL: float
    record_id: str
    printer_head_id: str
    volume_nL: float
    completed_wells: tuple[str, ...]
    suspect_wells: tuple[str, ...]
    partial_counts: tuple[tuple[str, int], ...] = ()

    def __post_init__(self):
        _require_int(self.revision, "boundary.revision", minimum=3)
        _parse_utc_timestamp(self.recorded_at_utc, "boundary.recorded_at_utc")
        for name in ("stock_id", "reason", "previous_head_id", "record_id", "printer_head_id"):
            _require_string(getattr(self, name), f"boundary.{name}")
        _optional_string(self.previous_record_id, "boundary.previous_record_id")
        for name in ("previous_volume_nL", "volume_nL"):
            if _optional_positive_number(getattr(self, name), f"boundary.{name}") is None:
                raise _error("boundary", "missing ejection volume")
        for name in ("completed_wells", "suspect_wells"):
            wells = getattr(self, name)
            if not isinstance(wells, (tuple, list)) or not all(isinstance(w, str) for w in wells):
                raise _error("boundary", "expected a list of well IDs")
            if len(set(wells)) != len(wells):
                raise _error("boundary", "duplicate well")
            object.__setattr__(self, name, tuple(wells))
        partial = {}
        for wid, count in self.partial_counts:
            _require_string(wid, "boundary.partial_counts")
            _require_int(count, "boundary.partial_counts", minimum=1)
            if wid in partial or wid in self.completed_wells:
                raise _error("boundary", "duplicate partial allocation")
            partial[wid] = count
        object.__setattr__(self, "partial_counts", tuple(sorted(partial.items())))
        covered = set(self.completed_wells) | set(partial)
        if not covered or not set(self.suspect_wells) <= covered:
            raise _error("boundary", "invalid completed or suspect wells")

    def to_dict(self):
        data = asdict(self)
        data.pop("partial_counts")
        if self.partial_counts:
            data["partial_counts"] = [list(pair) for pair in self.partial_counts]
        return {**data, "completed_wells": list(self.completed_wells),
                "suspect_wells": list(self.suspect_wells)}


@dataclass(frozen=True)
class ExecutionPlan:
    plan_id: str
    plan_revision: int
    state: ExecutionPlanState
    design_sha256: str
    created_at_utc: str
    updated_at_utc: str
    locked_at_utc: str | None
    lock_reason: str | None
    plate: ExecutionPlate
    volume_basis: ExecutionVolumeBasis
    stocks: tuple[ExecutionStock, ...]
    wells: tuple[ExecutionWell, ...]
    calibration_boundaries: tuple[CalibrationBoundary, ...] = ()

    def dispense_segments(self, well_id, stock_id, count, volume, boundary=None):
        """Price consecutive ranges once, including repeated changes at the same count."""
        start = 0
        for event in self.calibration_boundaries + ((boundary,) if boundary else ()):
            if event.stock_id != stock_id:
                continue
            end = count if well_id in event.completed_wells else dict(event.partial_counts).get(well_id)
            if end is not None:
                if end < start or end > count:
                    raise _error("calibration_boundaries", "invalid cumulative count")
                if end > start:
                    yield end - start, event.previous_volume_nL
                start = end
                if start == count:
                    return
        if count > start:
            yield count - start, volume

    def well_volumes(self, well_id, volumes, counts=None):
        """Resolve historic estimates before using the current or proposed volumes."""
        if not self.calibration_boundaries:
            return volumes
        result = dict(volumes)
        for boundary in reversed(self.calibration_boundaries):
            if well_id in boundary.completed_wells:
                result[boundary.stock_id] = boundary.previous_volume_nL
            if well_id in dict(boundary.partial_counts):
                sid = boundary.stock_id
                if counts is None:
                    well = next(w for w in self.wells if w.well_id == well_id)
                    counts = {d.stock_id: d.target_dispenses for d in well.dispenses}
                count = counts[sid]
                result[sid] = sum(n * v for n, v in self.dispense_segments(
                    well_id, sid, count, volumes[sid])) / count
        return result

    def __post_init__(self) -> None:
        plan_id = _require_string(self.plan_id, "plan_id")
        try:
            parsed_id = uuid.UUID(plan_id)
        except ValueError as exc:
            raise _error("plan_id", "must be a valid UUID") from exc
        if str(parsed_id) != plan_id:
            raise _error("plan_id", "must use canonical UUID form")
        _require_int(self.plan_revision, "plan_revision", minimum=1)
        if not isinstance(self.state, ExecutionPlanState):
            raise _error("state", "must be an ExecutionPlanState")
        design_hash = _require_string(self.design_sha256, "design_sha256")
        if _SHA256_RE.fullmatch(design_hash) is None:
            raise _error("design_sha256", "must be a 64-character lowercase SHA-256 digest")

        created = _parse_utc_timestamp(self.created_at_utc, "created_at_utc")
        updated = _parse_utc_timestamp(self.updated_at_utc, "updated_at_utc")
        if updated < created:
            raise _error("updated_at_utc", "must not precede created_at_utc")

        locked = self.locked_at_utc
        reason = self.lock_reason
        if self.state is ExecutionPlanState.PREPARED:
            if locked is not None or reason is not None:
                raise _error("state", "prepared plans must not contain lock metadata")
        else:
            if locked is None or reason is None:
                raise _error("state", f"{self.state.value} plans require lock metadata")
            locked_dt = _parse_utc_timestamp(locked, "locked_at_utc")
            _require_string(reason, "lock_reason")
            if locked_dt < created or locked_dt > updated:
                raise _error("locked_at_utc", "must fall between created_at_utc and updated_at_utc")

        if not isinstance(self.plate, ExecutionPlate):
            raise _error("plate", "must be an ExecutionPlate")
        if not isinstance(self.volume_basis, ExecutionVolumeBasis):
            raise _error("volume_basis", "must be an ExecutionVolumeBasis")

        stocks = tuple(self.stocks)
        wells = tuple(self.wells)
        if not stocks:
            raise _error("stocks", "must contain at least one stock")
        if not wells:
            raise _error("wells", "must contain at least one well")
        if any(not isinstance(item, ExecutionStock) for item in stocks):
            raise _error("stocks", "must contain ExecutionStock values")
        if any(not isinstance(item, ExecutionWell) for item in wells):
            raise _error("wells", "must contain ExecutionWell values")

        stock_ids = [item.stock_id for item in stocks]
        well_ids = [item.well_id for item in wells]
        if len(stock_ids) != len(set(stock_ids)):
            raise _error("stocks", "contains duplicate stock IDs")
        if len(well_ids) != len(set(well_ids)):
            raise _error("wells", "contains duplicate well IDs")

        stock_lookup = {item.stock_id: item for item in stocks}
        if not isinstance(self.calibration_boundaries, (tuple, list)) or any(
                not isinstance(item, CalibrationBoundary) for item in self.calibration_boundaries):
            raise _error("calibration_boundaries", "expected calibration boundary entries")
        object.__setattr__(self, "calibration_boundaries", tuple(self.calibration_boundaries))
        previous = {}
        revision = 0
        by_well = {w.well_id: w for w in wells}
        for boundary in self.calibration_boundaries:
            sid = boundary.stock_id
            if (sid not in stock_lookup or not revision < boundary.revision <= self.plan_revision
                    or self.state is ExecutionPlanState.PREPARED):
                raise _error("calibration_boundaries", "invalid stock or revision")
            prior = previous.get(sid)
            if prior:
                if not set(prior.completed_wells) <= set(boundary.completed_wells):
                    raise _error("calibration_boundaries", "previous wells cannot be removed")
                if (prior.record_id, prior.printer_head_id, prior.volume_nL) != (
                        boundary.previous_record_id, boundary.previous_head_id, boundary.previous_volume_nL):
                    raise _error("calibration_boundaries", "discontinuous calibration history")
            partial = dict(boundary.partial_counts)
            if prior and any(partial.get(wid, 0) < n and wid not in boundary.completed_wells
                             for wid, n in prior.partial_counts):
                raise _error("calibration_boundaries", "cannot remove prior counts")
            for wid, count in boundary.partial_counts:
                if wid not in by_well or not any(d.stock_id == sid and d.target_dispenses >= count
                                                  for d in by_well[wid].dispenses):
                    raise _error("calibration_boundaries", "missing partial allocation")
            for wid in boundary.completed_wells:
                if wid not in by_well or not any(d.stock_id == sid and d.target_dispenses
                                                  for d in by_well[wid].dispenses):
                    raise _error("calibration_boundaries", "missing completed allocation")
            previous[sid] = boundary
            revision = boundary.revision
        for sid, event in previous.items():
            stock = stock_lookup[sid]
            if (event.record_id, event.printer_head_id, event.volume_nL) != (
                    stock.calibration_record_key, stock.printer_head_id, stock.effective_volume_nL):
                raise _error("calibration_boundaries", "current calibration differs from history")
        volumes = {sid: s.effective_volume_nL for sid, s in stock_lookup.items()}
        for well in wells:
            local_volumes = self.well_volumes(well.well_id, volumes)
            _validate_well_id(well.well_id, self.plate, f"wells.{well.well_id}")
            expected = 0.0
            for dispense in well.dispenses:
                stock = stock_lookup.get(dispense.stock_id)
                if stock is None:
                    raise _error(
                        f"wells.{well.well_id}.reagents.{dispense.stock_id}",
                        "references an undeclared stock",
                    )
                expected += dispense.target_dispenses * local_volumes[stock.stock_id]
            tolerance = max(1e-6, 1e-9 * max(1.0, expected))
            if not math.isclose(
                well.expected_printed_volume_nL,
                expected,
                rel_tol=0.0,
                abs_tol=tolerance,
            ):
                raise _error(
                    f"wells.{well.well_id}.expected_printed_volume_nL",
                    f"must equal the dispense total {expected:.12g} nL",
                )

        object.__setattr__(self, "stocks", tuple(sorted(stocks, key=lambda item: item.stock_id)))
        object.__setattr__(self, "wells", tuple(sorted(wells, key=lambda item: item.well_id)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_name": SCHEMA_NAME,
            "schema_version": (SEGMENT_SCHEMA_VERSION if any(b.partial_counts for b in self.calibration_boundaries)
                               else BOUNDARY_SCHEMA_VERSION if self.calibration_boundaries else SCHEMA_VERSION),
            **({"calibration_boundaries": [b.to_dict() for b in self.calibration_boundaries]}
               if self.calibration_boundaries else {}),
            "plan_id": self.plan_id,
            "plan_revision": self.plan_revision,
            "state": self.state.value,
            "design_sha256": self.design_sha256,
            "created_at_utc": self.created_at_utc,
            "updated_at_utc": self.updated_at_utc,
            "locked_at_utc": self.locked_at_utc,
            "lock_reason": self.lock_reason,
            "plate": {
                "name": self.plate.name,
                "rows": self.plate.rows,
                "columns": self.plate.columns,
            },
            "volume_basis": {
                "target_printed_volume_nL": self.volume_basis.target_printed_volume_nL,
                "final_reaction_volume_nL": self.volume_basis.final_reaction_volume_nL,
                "design_optimization_tolerance_nL": (
                    self.volume_basis.design_optimization_tolerance_nL
                ),
            },
            "stocks": {
                stock.stock_id: {
                    "factor_name": stock.factor_name,
                    "option_name": stock.option_name,
                    "reagent_name": stock.reagent_name,
                    "concentration": stock.concentration,
                    "units": stock.units,
                    "printing_mode": stock.printing_mode,
                    "intended_volume_nL": stock.intended_volume_nL,
                    "effective_volume_nL": stock.effective_volume_nL,
                    "printer_head_id": stock.printer_head_id,
                    "calibration_record_key": stock.calibration_record_key,
                }
                for stock in self.stocks
            },
            "wells": {
                well.well_id: {
                    "reaction_id": well.reaction_id,
                    "reagents": {
                        dispense.stock_id: {
                            "target_dispenses": dispense.target_dispenses,
                        }
                        for dispense in well.dispenses
                    },
                    "expected_printed_volume_nL": well.expected_printed_volume_nL,
                }
                for well in self.wells
            },
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "ExecutionPlan":
        top_fields = {
            "schema_name",
            "schema_version",
            "plan_id",
            "plan_revision",
            "state",
            "design_sha256",
            "created_at_utc",
            "updated_at_utc",
            "locked_at_utc",
            "lock_reason",
            "plate",
            "volume_basis",
            "stocks",
            "wells",
        }
        raw_obj = _require_object(payload, "execution_plan")
        if "schema_name" not in raw_obj:
            raise _error("execution_plan", "missing required field(s): schema_name")
        if raw_obj["schema_name"] != SCHEMA_NAME:
            raise _error("schema_name", f"must be {SCHEMA_NAME!r}")
        if "schema_version" not in raw_obj:
            raise _error("execution_plan", "missing required field(s): schema_version")
        version = _require_int(raw_obj["schema_version"], "schema_version", minimum=1)
        boundaries = ()
        if version in (BOUNDARY_SCHEMA_VERSION, SEGMENT_SCHEMA_VERSION) and "calibration_boundaries" in raw_obj:
            top_fields.add("calibration_boundaries")
            entries = raw_obj["calibration_boundaries"]
            if not isinstance(entries, list) or not entries:
                raise _error("calibration_boundaries", "expected nonempty history")
            fields = set(CalibrationBoundary.__annotations__) - {"partial_counts"}
            boundaries = tuple(CalibrationBoundary(**_require_fields(
                item, fields=fields | ({"partial_counts"} if version == SEGMENT_SCHEMA_VERSION
                                       and isinstance(item, Mapping) and item.get("partial_counts") else set()),
                path="calibration_boundaries"
            )) for item in entries)
            if version == SEGMENT_SCHEMA_VERSION and not any(b.partial_counts for b in boundaries):
                raise _error("calibration_boundaries", "missing partial counts")
        elif version != SCHEMA_VERSION:
            raise _error("schema_version", f"unsupported version {version}")
        obj = _require_fields(raw_obj, fields=top_fields, path="execution_plan")

        plate_obj = _require_fields(
            obj["plate"],
            fields={"name", "rows", "columns"},
            path="plate",
        )
        plate = ExecutionPlate(
            name=plate_obj["name"],
            rows=plate_obj["rows"],
            columns=plate_obj["columns"],
        )

        volume_obj = _require_fields(
            obj["volume_basis"],
            fields={
                "target_printed_volume_nL",
                "final_reaction_volume_nL",
                "design_optimization_tolerance_nL",
            },
            path="volume_basis",
        )
        volume_basis = ExecutionVolumeBasis(
            target_printed_volume_nL=volume_obj["target_printed_volume_nL"],
            final_reaction_volume_nL=volume_obj["final_reaction_volume_nL"],
            design_optimization_tolerance_nL=volume_obj[
                "design_optimization_tolerance_nL"
            ],
        )

        stocks_obj = _require_object(obj["stocks"], "stocks")
        stocks: list[ExecutionStock] = []
        stock_fields = {
            "factor_name",
            "option_name",
            "reagent_name",
            "concentration",
            "units",
            "printing_mode",
            "intended_volume_nL",
            "effective_volume_nL",
            "printer_head_id",
            "calibration_record_key",
        }
        for stock_id, raw_stock in stocks_obj.items():
            stock_id = _require_string(stock_id, "stocks key")
            stock_obj = _require_fields(
                raw_stock,
                fields=stock_fields,
                path=f"stocks.{stock_id}",
            )
            stocks.append(
                ExecutionStock(
                    stock_id=stock_id,
                    factor_name=stock_obj["factor_name"],
                    option_name=stock_obj["option_name"],
                    reagent_name=stock_obj["reagent_name"],
                    concentration=stock_obj["concentration"],
                    units=stock_obj["units"],
                    printing_mode=stock_obj["printing_mode"],
                    intended_volume_nL=stock_obj["intended_volume_nL"],
                    effective_volume_nL=stock_obj["effective_volume_nL"],
                    printer_head_id=stock_obj["printer_head_id"],
                    calibration_record_key=stock_obj["calibration_record_key"],
                )
            )

        wells_obj = _require_object(obj["wells"], "wells")
        wells: list[ExecutionWell] = []
        for well_id, raw_well in wells_obj.items():
            well_id = _require_string(well_id, "wells key")
            well_obj = _require_fields(
                raw_well,
                fields={"reaction_id", "reagents", "expected_printed_volume_nL"},
                path=f"wells.{well_id}",
            )
            reagents_obj = _require_object(well_obj["reagents"], f"wells.{well_id}.reagents")
            dispenses: list[ExecutionDispense] = []
            for stock_id, raw_dispense in reagents_obj.items():
                stock_id = _require_string(stock_id, f"wells.{well_id}.reagents key")
                dispense_obj = _require_fields(
                    raw_dispense,
                    fields={"target_dispenses"},
                    path=f"wells.{well_id}.reagents.{stock_id}",
                )
                dispenses.append(
                    ExecutionDispense(
                        stock_id=stock_id,
                        target_dispenses=dispense_obj["target_dispenses"],
                    )
                )
            wells.append(
                ExecutionWell(
                    well_id=well_id,
                    reaction_id=well_obj["reaction_id"],
                    dispenses=tuple(dispenses),
                    expected_printed_volume_nL=well_obj["expected_printed_volume_nL"],
                )
            )

        state_text = _require_string(obj["state"], "state")
        try:
            state = ExecutionPlanState(state_text)
        except ValueError as exc:
            allowed = ", ".join(state.value for state in ExecutionPlanState)
            raise _error("state", f"must be one of: {allowed}") from exc

        return cls(
            plan_id=obj["plan_id"],
            plan_revision=obj["plan_revision"],
            state=state,
            design_sha256=obj["design_sha256"],
            created_at_utc=obj["created_at_utc"],
            updated_at_utc=obj["updated_at_utc"],
            locked_at_utc=obj["locked_at_utc"],
            lock_reason=obj["lock_reason"],
            plate=plate,
            volume_basis=volume_basis,
            stocks=tuple(stocks),
            wells=tuple(wells),
            calibration_boundaries=boundaries,
        )


def new_plan_id() -> str:
    return str(uuid.uuid4())


def canonical_sha256(payload: Any) -> str:
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExecutionPlanValidationError(
            f"design payload cannot be canonically serialized: {exc}"
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ExecutionPlanValidationError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def load_execution_plan(path: str | os.PathLike[str]) -> ExecutionPlan:
    plan_path = Path(path)
    try:
        with plan_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle, object_pairs_hook=_reject_duplicate_keys)
    except ExecutionPlanValidationError:
        raise
    except json.JSONDecodeError as exc:
        raise ExecutionPlanValidationError(
            f"invalid execution-plan JSON in {plan_path}: {exc}"
        ) from exc
    except OSError as exc:
        raise ExecutionPlanIOError(f"could not read execution plan {plan_path}: {exc}") from exc
    return ExecutionPlan.from_dict(payload)


def save_execution_plan(
    path: str | os.PathLike[str],
    plan: ExecutionPlan,
) -> None:
    if not isinstance(plan, ExecutionPlan):
        raise ExecutionPlanValidationError("plan must be an ExecutionPlan")
    payload = plan.to_dict()
    ExecutionPlan.from_dict(payload)

    plan_path = Path(path)
    parent = plan_path.parent
    if not parent.is_dir():
        raise ExecutionPlanIOError(
            f"execution-plan parent directory does not exist: {parent}"
        )

    fd: int | None = None
    tmp_path: str | None = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="._tmp_", suffix=".json", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
                sort_keys=True,
            )
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, plan_path)
        tmp_path = None
    except OSError as exc:
        raise ExecutionPlanIOError(f"could not write execution plan {plan_path}: {exc}") from exc
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except FileNotFoundError:
                pass
            except OSError:
                pass
