"""Offline evidence for a stopped Water96 pass with one reviewed recalibration."""

import csv
from pathlib import Path

from .batch import require
from .water96_replay import _WELLS, _water96_bundle


def _rows(directory, name):
    path = directory / name
    require(path.is_file() and not path.is_symlink(), f"Missing or linked {name}")
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                f"Invalid columns in {name}")
        return list(reader)


def _verify_exports(directory, plan, record, event, counts):
    history = event.to_dict()
    history.update(completed_wells=" ".join(event.completed_wells), suspect_wells="",
                   plan_id=plan.plan_id, pw_us=record.pw_us, pressure_psi=record.pressure_psi,
                   printing_mode=record.printing_mode, run_id=record.run_id, result_id=record.result_id)
    expected = {key: str(value) if value is not None else "" for key, value in history.items()}
    require(_rows(directory, "calibration_boundaries.csv") == [expected],
            "Water96 calibration history export changed")

    stock, = plan.stocks
    old = f"{stock.stock_id}_{float(event.previous_volume_nL)}nL"
    new = f"{stock.stock_id}_{float(event.volume_nL)}nL"
    # A single 1x stock without diluent must remain 1x on both sides of the change.
    keys = [{"Well ID": well, old: str(count if well in event.completed_wells else 0),
             new: str(0 if well in event.completed_wells else count)} for well, count in counts.items()]
    concentrations = [{"Well ID": well, f"{stock.reagent_name}_{stock.units}": "1.0"} for well in counts]
    for name, wanted in (("key.csv", keys), ("concentration_key.csv", concentrations)):
        observed = _rows(directory, name)
        require(len(observed) == len(wanted) and
                {row.get("Well ID"): row for row in observed} == {row["Well ID"]: row for row in wanted},
                f"Water96 {name} differs from the two calibrated segments")


def verify_recalibration(directory, stopped_snapshot, reason, *, replacement=False):
    """Reconcile a completed simulation against its actual pre-exchange checkpoint."""
    directory = Path(directory)
    before, checkpoint, starting = stopped_snapshot.decode()
    require(before.state.value == "active" and not before.calibration_boundaries and set(starting) == set(_WELLS)
            and checkpoint.state in ("clean", "paused") and not checkpoint.intents
            and not checkpoint.reviews and not checkpoint.active_stock_id and not checkpoint.printer_head_id,
            "Expected a stopped Water96 checkpoint")
    bundle, record, _ = _water96_bundle(directory)
    plan, end = bundle.plan, bundle.resume
    require(len(bundle.history) >= 3 and bundle.history[-3] == before
            and len(plan.calibration_boundaries) == 1 and end.state == "clean"
            and not (end.reviews or end.intents or end.last_dispense or end.active_stock_id or end.printer_head_id),
            "Water96 checkpoint or revision history changed")
    old, = before.stocks
    event, = plan.calibration_boundaries
    require(event.revision == before.plan_revision + 1 and event.reason == reason
            and not event.suspect_wells and not event.partial_counts
            and event.previous_record_id == old.calibration_record_key
            and event.previous_head_id == old.printer_head_id
            and event.previous_volume_nL == old.effective_volume_nL
            and event.record_id == record.record_id and event.record_id != event.previous_record_id
            and (event.previous_head_id != event.printer_head_id) == replacement,
            "Water96 calibration or head change mismatch")

    volume = plan.volume_basis.final_reaction_volume_nL
    first, second = (round(1 / (v / volume)) for v in (event.previous_volume_nL, event.volume_nL))
    completed = set(event.completed_wells)
    require(0 < len(completed) < 96 and completed == set(_WELLS[:len(completed)])
            and first != second and min(first, second) > 0,
            "Expected different Water96 targets at a completed well boundary")
    counts = {w: first if w in completed else second for w in _WELLS}
    for wid, count in counts.items():
        prior = starting[wid]["reagents"][old.stock_id]["added_droplets"]
        final = bundle.progress_wells[wid]["reagents"][old.stock_id]["added_droplets"]
        require(prior == (first if wid in completed else 0) and final == count,
                f"Water96 progress mismatch at {wid}")
    for revision in (before, bundle.history[-2], plan):
        require(all(len(w.dispenses) == 1 and w.dispenses[0].stock_id == old.stock_id
                    and w.dispenses[0].target_dispenses == (first if revision is before else counts[w.well_id])
                    for w in revision.wells), "Water96 revised allocation mismatch")
    _verify_exports(directory, plan, record, event, counts)
    return dict(plan_id=plan.plan_id, previous_head=old.printer_head_id, head=event.printer_head_id,
                previous_nl=event.previous_volume_nL, effective_nl=event.volume_nL,
                before_count=len(completed), remaining_count=96 - len(completed),
                previous_drops_per_well=first, drops_per_well=second, credited_drops=sum(counts.values()),
                revision=event.revision, final_revision=plan.plan_revision)
