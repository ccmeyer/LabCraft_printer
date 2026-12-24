from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
import uuid

from ExecutionPlan import (
    CalibrationBoundary,
    ExecutionDispense,
    ExecutionPlan,
    ExecutionPlanState,
    ExecutionStock,
    ExecutionWell,
    load_execution_plan,
    save_execution_plan,
)


REVISION_DIRECTORY_NAME = "execution_plan_revisions"


def utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def revision_file_name(revision: int) -> str:
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ValueError("Execution-plan revisions must be positive integers.")
    return f"revision_{revision:06d}.json"


def revision_file_path(revision_dir: str | Path, revision: int) -> Path:
    return Path(revision_dir) / revision_file_name(revision)


def persist_immutable_revision(
    revision_dir: str | Path,
    plan: ExecutionPlan,
) -> str:
    directory = Path(revision_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = revision_file_path(directory, plan.plan_revision)
    if path.exists():
        existing = load_execution_plan(path)
        if existing != plan:
            raise RuntimeError(
                f"Immutable execution-plan revision {plan.plan_revision} already exists with different content."
            )
        return "reused"
    save_execution_plan(path, plan)
    return "created"


def validate_revision_history(
    revision_dir: str | Path,
    *,
    latest_plan: ExecutionPlan | None = None,
    allow_nonprepared_initial: bool = False,
    calibration_record_ids: set[str] | None = None,
) -> tuple[ExecutionPlan, ...]:
    directory = Path(revision_dir)
    if not directory.exists():
        return ()
    paths = sorted(directory.glob("revision_*.json"))
    plans = tuple(load_execution_plan(path) for path in paths)
    if not plans:
        return ()
    if plans[0].state is not ExecutionPlanState.PREPARED and not allow_nonprepared_initial:
        raise RuntimeError(
            "A non-prepared revision 1 requires a valid legacy-migration manifest."
        )
    referenced_calibrations: set[str] = {
        stock.calibration_record_key
        for stock in plans[0].stocks
        if stock.calibration_record_key is not None
    }
    validated = (plans[0],)
    for expected, (path, plan) in enumerate(zip(paths, plans), start=1):
        if path.name != revision_file_name(expected):
            raise RuntimeError(
                "Execution-plan revision history contains a malformed or noncontiguous filename."
            )
        if plan.plan_revision != expected:
            raise RuntimeError("Execution-plan revision history is not contiguous from revision 1.")
        if expected > 1:
            validated = validate_revision_successor(
                validated,
                plan,
                candidate_filename=path.name,
            )
            referenced_calibrations.update(
                stock.calibration_record_key
                for stock in plan.stocks
                if stock.calibration_record_key is not None
            )
    if calibration_record_ids is not None and referenced_calibrations - calibration_record_ids:
        raise RuntimeError("Execution-plan history references missing calibration records.")
    if latest_plan is not None and plans[-1] != latest_plan:
        raise RuntimeError("execution_plan.json does not exactly match the latest immutable revision.")
    return plans


def validate_revision_successor(
    validated_history: tuple[ExecutionPlan, ...],
    candidate: ExecutionPlan,
    *,
    candidate_filename: str | None = None,
    calibration_record_ids: set[str] | None = None,
) -> tuple[ExecutionPlan, ...]:
    """Validate one successor against an already coherent immutable history."""
    history = tuple(validated_history)
    if not history:
        raise RuntimeError("A validated execution-plan history is required.")
    if not isinstance(candidate, ExecutionPlan):
        raise RuntimeError("The execution-plan successor is invalid.")

    first = history[0]
    previous = history[-1]
    expected = len(history) + 1
    if candidate_filename is not None and candidate_filename != revision_file_name(
        expected
    ):
        raise RuntimeError(
            "Execution-plan revision history contains a malformed or noncontiguous filename."
        )
    if candidate.plan_revision != expected:
        raise RuntimeError(
            "Execution-plan revision history is not contiguous from revision 1."
        )
    if candidate.plan_id != first.plan_id:
        raise RuntimeError("Execution-plan revision history contains multiple plan IDs.")
    if candidate.design_sha256 != first.design_sha256:
        raise RuntimeError("Execution-plan revision history changes the frozen design hash.")
    if candidate.created_at_utc != first.created_at_utc:
        raise RuntimeError("Execution-plan revision history changes the creation timestamp.")
    if (
        candidate.plate != first.plate
        or candidate.volume_basis != first.volume_basis
    ):
        raise RuntimeError(
            "Execution-plan revision history changes frozen plate or volume-basis facts."
        )
    if previous.state in {
        ExecutionPlanState.COMPLETED,
        ExecutionPlanState.ABORTED,
    }:
        raise RuntimeError("Terminal execution-plan revisions cannot have successors.")
    if previous.state is ExecutionPlanState.PREPARED:
        if candidate.state is not ExecutionPlanState.ACTIVE:
            raise RuntimeError("Prepared execution plans may transition only to active.")
        if previous.stocks != candidate.stocks or previous.wells != candidate.wells or candidate.calibration_boundaries:
            raise RuntimeError(
                "The prepared-to-active lock transition changed execution facts."
            )
    elif candidate.state in {
        ExecutionPlanState.COMPLETED,
        ExecutionPlanState.ABORTED,
    }:
        if previous.state is not ExecutionPlanState.ACTIVE:
            raise RuntimeError("Only active execution plans may become terminal.")
        if (previous.stocks != candidate.stocks or previous.wells != candidate.wells
                or previous.calibration_boundaries != candidate.calibration_boundaries):
            raise RuntimeError("A terminal transition changed frozen execution facts.")
    elif (
        candidate.state is not previous.state
        or candidate.state is not ExecutionPlanState.ACTIVE
    ):
        raise RuntimeError(
            "Execution-plan history contains an unsupported lifecycle transition."
        )
    else:
        _validate_active_revision_transition(previous, candidate)
    if previous.locked_at_utc is not None and (
        candidate.locked_at_utc != previous.locked_at_utc
        or candidate.lock_reason != previous.lock_reason
    ):
        raise RuntimeError("Execution-plan lock metadata changed after the first lock.")

    referenced = {
        stock.calibration_record_key
        for stock in candidate.stocks
        if stock.calibration_record_key is not None
    }
    if calibration_record_ids is not None and referenced - calibration_record_ids:
        raise RuntimeError("Execution-plan history references missing calibration records.")
    return (*history, candidate)


def _stock_changes(previous: ExecutionPlan, current: ExecutionPlan) -> list[str]:
    old = {stock.stock_id: stock for stock in previous.stocks}
    new = {stock.stock_id: stock for stock in current.stocks}
    if set(old) != set(new):
        raise RuntimeError("An active revision changes stock identities.")
    return [stock_id for stock_id in old if old[stock_id] != new[stock_id]]


def _well_target_map(plan: ExecutionPlan) -> dict[str, dict[str, int]]:
    return {
        well.well_id: {item.stock_id: item.target_dispenses for item in well.dispenses}
        for well in plan.wells
    }


def _validate_active_revision_transition(previous: ExecutionPlan, current: ExecutionPlan) -> None:
    if len(previous.wells) != len(current.wells) or any(
        old.well_id != new.well_id or old.reaction_id != new.reaction_id
        for old, new in zip(previous.wells, current.wells)
    ):
        raise RuntimeError("An active revision changes frozen well or reaction identities.")
    changed = _stock_changes(previous, current)
    if len(changed) != 1:
        raise RuntimeError("An active revision must change exactly one stock.")
    stock_id = changed[0]
    old_stock = next(item for item in previous.stocks if item.stock_id == stock_id)
    new_stock = next(item for item in current.stocks if item.stock_id == stock_id)
    calibration_record_changed = (
        new_stock.calibration_record_key != old_stock.calibration_record_key
    )
    history = previous.calibration_boundaries
    appended = current.calibration_boundaries[len(history):]
    if current.calibration_boundaries[:len(history)] != history or len(appended) > 1:
        raise RuntimeError("A revision rewrote prior calibration boundaries.")
    if appended:
        event = appended[0]
        if (not calibration_record_changed or event.stock_id != stock_id
                or event.revision != current.plan_revision or event.recorded_at_utc != current.updated_at_utc
                or event.previous_head_id != old_stock.printer_head_id
                or event.previous_volume_nL != old_stock.effective_volume_nL
                or event.previous_record_id != old_stock.calibration_record_key
                or event.printer_head_id != new_stock.printer_head_id
                or event.volume_nL != new_stock.effective_volume_nL
                or event.record_id != new_stock.calibration_record_key):
            raise RuntimeError("Calibration boundary does not match the plan transition.")
    elif any(b.stock_id == stock_id for b in history):
        raise RuntimeError("A started stock requires a calibration boundary.")
    if previous.wells == current.wells and not calibration_record_changed:
        if replace(old_stock, printer_head_id=new_stock.printer_head_id) != new_stock:
            raise RuntimeError("A printer-head binding revision changed unsupported stock fields.")
        if old_stock.printer_head_id is not None or new_stock.printer_head_id is None:
            raise RuntimeError("A printer-head binding must bind one previously unbound stock.")
        return
    if new_stock.calibration_record_key is None:
        raise RuntimeError("A calibration revision must reference a calibration record.")
    if replace(old_stock, effective_volume_nL=new_stock.effective_volume_nL,
               printing_mode=new_stock.printing_mode,
               printer_head_id=new_stock.printer_head_id,
               calibration_record_key=new_stock.calibration_record_key) != new_stock:
        raise RuntimeError("A calibration revision changes frozen stock identity or concentration.")
    old_targets = _well_target_map(previous)
    new_targets = _well_target_map(current)
    for boundary in current.calibration_boundaries:
        for wid in boundary.completed_wells:
            sid = boundary.stock_id
            if old_targets[wid].get(sid) != new_targets[wid].get(sid):
                raise RuntimeError("A calibration revision changed a completed allocation.")
    fill_ids = {stock.stock_id for stock in current.stocks if stock.units == "--"}
    related_stocks = {
        stock.stock_id
        for stock in current.stocks
        if stock.factor_name == new_stock.factor_name
        and stock.option_name == new_stock.option_name
        and stock.units == new_stock.units
    }
    if len(related_stocks) > 2:
        raise RuntimeError(
            "A calibration revision cannot re-quantize more than two related stocks."
        )
    allowed = {*related_stocks, *fill_ids}
    for well_id in old_targets:
        changed_identities = set(old_targets[well_id]) ^ set(new_targets[well_id])
        if changed_identities - allowed:
            raise RuntimeError("A calibration revision changes unrelated well stock identities.")
        for target_stock_id in set(old_targets[well_id]) | set(new_targets[well_id]):
            if target_stock_id not in allowed and (
                old_targets[well_id].get(target_stock_id, 0)
                != new_targets[well_id].get(target_stock_id, 0)
            ):
                raise RuntimeError("A calibration revision changes an unrelated stock target.")


def build_locked_revision(
    plan: ExecutionPlan,
    *,
    reason: str,
    timestamp_utc: str | None = None,
) -> ExecutionPlan:
    if plan.state is ExecutionPlanState.ACTIVE:
        return plan
    if plan.state is not ExecutionPlanState.PREPARED:
        raise ValueError(f"Cannot lock an execution plan in state {plan.state.value!r}.")
    if reason not in {"calibration_started", "printing_started"}:
        raise ValueError("Execution-plan lock reason must be calibration_started or printing_started.")
    timestamp = timestamp_utc or utc_now_text()
    return replace(
        plan,
        plan_revision=plan.plan_revision + 1,
        state=ExecutionPlanState.ACTIVE,
        updated_at_utc=timestamp,
        locked_at_utc=timestamp,
        lock_reason=reason,
    )


def build_printer_head_binding_revision(
    plan: ExecutionPlan,
    *,
    stock_id: str,
    printer_head_id: str,
    timestamp_utc: str | None = None,
) -> ExecutionPlan:
    if plan.state is not ExecutionPlanState.ACTIVE:
        raise ValueError("Printer-head binding requires an active execution plan.")
    if not isinstance(printer_head_id, str) or not printer_head_id.strip():
        raise ValueError("Printer-head ID must be a nonempty string.")
    stock = next((item for item in plan.stocks if item.stock_id == stock_id), None)
    if stock is None:
        raise ValueError(f"Execution plan contains no stock {stock_id!r}.")
    if stock.printer_head_id == printer_head_id:
        return plan
    if stock.printer_head_id is not None:
        raise ValueError(
            f"Stock {stock_id!r} is already bound to a different printer head."
        )
    timestamp = timestamp_utc or utc_now_text()
    return replace(
        plan,
        plan_revision=plan.plan_revision + 1,
        updated_at_utc=timestamp,
        stocks=tuple(
            replace(item, printer_head_id=printer_head_id)
            if item.stock_id == stock_id
            else item
            for item in plan.stocks
        ),
    )


def build_calibrated_revision(
    plan: ExecutionPlan,
    *,
    stock_id: str,
    effective_volume_nL: float,
    printing_mode: str,
    printer_head_id: str,
    calibration_record_key: str,
    target_counts_by_well: Mapping[str, Mapping[str, int]],
    timestamp_utc: str | None = None,
    added_counts_by_well: Mapping[str, Mapping[str, int]] | None = None,
    boundary: CalibrationBoundary | None = None,
) -> ExecutionPlan:
    if plan.state is not ExecutionPlanState.ACTIVE:
        raise ValueError("Calibration revisions require an active execution plan.")
    stock_lookup = {stock.stock_id: stock for stock in plan.stocks}
    if stock_id not in stock_lookup:
        raise ValueError(f"Execution plan contains no stock {stock_id!r}.")
    try:
        parsed_record_id = uuid.UUID(calibration_record_key)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("Calibration record key must be a canonical UUID.") from exc
    if str(parsed_record_id) != calibration_record_key:
        raise ValueError("Calibration record key must be a canonical UUID.")
    timestamp = timestamp_utc or utc_now_text()
    stocks = tuple(
        replace(
            stock,
            effective_volume_nL=float(effective_volume_nL),
            printing_mode=str(printing_mode),
            printer_head_id=str(printer_head_id),
            calibration_record_key=str(calibration_record_key),
        )
        if stock.stock_id == stock_id
        else stock
        for stock in plan.stocks
    )
    revised_stock_lookup: dict[str, ExecutionStock] = {
        stock.stock_id: stock for stock in stocks
    }
    expected_wells = {well.well_id for well in plan.wells}
    if set(target_counts_by_well) != expected_wells:
        raise ValueError("Calibration target map must contain exactly the execution-plan wells.")

    if boundary is not None and added_counts_by_well is None:
        raise ValueError("A calibration boundary requires verified progress.")
    if added_counts_by_well is not None:
        if set(added_counts_by_well) != expected_wells:
            raise ValueError("Calibration progress must contain exactly the execution-plan wells.")
        related = {s.stock_id for s in plan.stocks
                   if s.factor_name == stock_lookup[stock_id].factor_name
                   and s.option_name == stock_lookup[stock_id].option_name
                   and s.units == stock_lookup[stock_id].units}
        started = set()
        for well in plan.wells:
            old = {d.stock_id: d.target_dispenses for d in well.dispenses}
            added = added_counts_by_well[well.well_id]
            if set(added) != set(old):
                raise ValueError("Calibration progress stock identities differ from the plan.")
            for sid, count in added.items():
                if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= old[sid]:
                    raise ValueError("Calibration progress count is invalid.")
                if count:
                    if boundary is not None and count != old[sid]:
                        if (sid != stock_id or dict(boundary.partial_counts).get(well.well_id) != count
                                or target_counts_by_well[well.well_id].get(sid, 0) < count):
                            raise ValueError("A partial allocation prevents mid-run recalibration.")
                        started.add(sid)
                        continue
                    started.add(sid)
                    if target_counts_by_well[well.well_id].get(sid, 0) != old[sid]:
                        raise ValueError("Calibration changes an allocation already underway.")
        if boundary is not None:
            completed = {wid for wid, added in added_counts_by_well.items() if added.get(stock_id)}
            partial = dict(boundary.partial_counts)
            if any(wid not in completed or added_counts_by_well[wid][stock_id] != n
                   for wid, n in partial.items()):
                raise ValueError("Calibration requires verified partial counts.")
            completed -= set(partial)
            if (boundary.stock_id != stock_id or completed != set(boundary.completed_wells)
                    or any(added_counts_by_well[wid][stock_id] != target_counts_by_well[wid][stock_id]
                           for wid in completed)):
                raise ValueError("Calibration requires a confirmed well boundary.")
        elif stock_id in started:
            raise ValueError("The calibrated stock has already dispensed droplets.")
        for well in plan.wells:
            old = {d.stock_id: d.target_dispenses for d in well.dispenses}
            for sid in (related & started) - {stock_id}:
                if target_counts_by_well[well.well_id].get(sid, 0) != old.get(sid, 0):
                    raise ValueError("Calibration changes the committed companion count map.")

    volumes = {s.stock_id: s.effective_volume_nL for s in stocks}
    wells = []
    for old_well in plan.wells:
        counts = target_counts_by_well[old_well.well_id]
        if set(counts) - set(revised_stock_lookup):
            raise ValueError(f"Calibration targets for {old_well.well_id} reference unknown stocks.")
        dispenses = tuple(
            ExecutionDispense(stock_id=str(target_stock_id), target_dispenses=count)
            for target_stock_id, count in counts.items()
        )
        expected = sum(n * volume for d in dispenses for n, volume in plan.dispense_segments(
            old_well.well_id, d.stock_id, d.target_dispenses, volumes[d.stock_id], boundary))
        wells.append(
            ExecutionWell(
                well_id=old_well.well_id,
                reaction_id=old_well.reaction_id,
                dispenses=dispenses,
                expected_printed_volume_nL=expected,
            )
        )

    return replace(
        plan,
        plan_revision=plan.plan_revision + 1,
        updated_at_utc=timestamp,
        stocks=stocks,
        wells=tuple(wells),
        calibration_boundaries=plan.calibration_boundaries + ((boundary,) if boundary else ()),
    )


def build_terminal_revision(
    plan: ExecutionPlan,
    *,
    state: ExecutionPlanState | str,
    added_counts_by_well: Mapping[str, Mapping[str, int]],
    has_pending_intents: bool = False,
    reason: str | None = None,
    timestamp_utc: str | None = None,
) -> ExecutionPlan:
    """Create an immutable active-to-terminal lifecycle revision."""
    terminal = state if isinstance(state, ExecutionPlanState) else ExecutionPlanState(str(state))
    if terminal not in {ExecutionPlanState.COMPLETED, ExecutionPlanState.ABORTED}:
        raise ValueError("Terminal state must be completed or aborted.")
    if plan.state in {ExecutionPlanState.COMPLETED, ExecutionPlanState.ABORTED}:
        if plan.state is terminal:
            return plan
        raise ValueError("A terminal execution plan cannot transition again.")
    if plan.state is not ExecutionPlanState.ACTIVE:
        raise ValueError("Only an active execution plan may become terminal.")
    expected_wells = {well.well_id for well in plan.wells}
    if set(added_counts_by_well) != expected_wells:
        raise ValueError("Terminal progress must contain exactly the execution-plan wells.")
    if terminal is ExecutionPlanState.COMPLETED:
        if has_pending_intents:
            raise ValueError("A completed execution cannot have pending print intents.")
        for well in plan.wells:
            expected = {item.stock_id: item.target_dispenses for item in well.dispenses}
            actual = dict(added_counts_by_well[well.well_id])
            if set(actual) != set(expected) or any(
                isinstance(value, bool) or not isinstance(value, int) or value != expected[stock_id]
                for stock_id, value in actual.items()
            ):
                raise ValueError("Every recorded dispense count must exactly equal its frozen target.")
    timestamp = timestamp_utc or utc_now_text()
    return replace(
        plan,
        plan_revision=plan.plan_revision + 1,
        state=terminal,
        updated_at_utc=timestamp,
    )
