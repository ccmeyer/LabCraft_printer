"""Offline replay of a version 2 two-pass app capture and saved experiment."""

from hashlib import sha256
import json
from pathlib import Path
import sys

from .batch import require
from .evidence import _unique
from .tracked import Snapshot, _clean_checkpoint, _valid_pass_transport, _verify_dispatches, check_completion
from .water96_replay import _FIELDS, _read_pass_events, _snapshot, _trace_rows


_PASS_FIELDS = {
    **_FIELDS,
    "initial": _FIELDS["initial"] | {"calibrations"},
    "boundary": {"snapshot", "calibrations"},
}


def _read_trace(raw):
    rows = _trace_rows(raw, _PASS_FIELDS, "two-pass")
    starts = [i for i, row in enumerate(rows) if row["kind"] == "initial"]
    require(len(starts) == 2 and starts[0] == 0 and rows[-1]["kind"] == "end",
            "Incomplete two-pass capture")
    split = starts[1]
    first, second = rows[0], rows[split]
    require(all(type(row["version"]) is int and row["version"] == 2
                and _valid_pass_transport(row["session"], row["frequency_hz"]) for row in (first, second))
            and first["session"] == second["session"], "Invalid version, dispense rate or regulator session")
    require(rows[split - 1]["kind"] == "boundary", "Incomplete pass boundary")
    receipts = set()
    passes = []
    for header, events, terminal in ((first, rows[1:split], "boundary"),
                                     (second, rows[split + 1:-1], "completed")):
        dispatches, settled, controls = _read_pass_events(events, terminal, receipts)
        require(settled is not None, "Unresolved or incomplete array pass")
        require(len(dispatches) == 24 and not controls, "Expected 24 dispatches and no queue controls per pass")
        passes.append((header, dispatches, settled))
    return passes, rows[split - 1]


def _calibrations(row):
    from ExecutionCalibrationStore import ExecutionCalibrationDocument

    return ExecutionCalibrationDocument.from_dict(json.loads(row["calibrations"], object_pairs_hook=_unique))


def _read_reopened(directory):
    from AuthoritativeExecutionLoad import inspect_authoritative_execution

    files = ("experiment_design.json", "execution_plan.json", "execution_resume.json",
             "progress.json", "execution_calibrations.json")
    require(not directory.is_symlink() and all(not (directory / name).is_symlink() for name in files),
            "Linked two-pass experiment evidence")
    design, plan, resume, progress, calibrations = [(directory / name).read_bytes() for name in files]
    bundle = inspect_authoritative_execution(directory, json.loads(design, object_pairs_hook=_unique))
    require(bundle.valid and bundle.calibrations and bundle.resume and bundle.plan.state.value == "completed",
            "Invalid or incomplete reopened experiment")
    saved = Snapshot(plan, resume, progress)
    require(saved.decode() == (bundle.plan, bundle.resume, bundle.progress_wells)
            and _calibrations({"calibrations": calibrations}) == bundle.calibrations,
            "Experiment changed while reopening")
    return saved, bundle


def _targets(plan):
    return {w.well_id: {d.stock_id: d.target_dispenses for d in w.dispenses} for w in plan.wells}


def _added(progress):
    return {well: {stock: value["added_droplets"] for stock, value in row["reagents"].items()}
            for well, row in progress.items()}


def _selected(plan, dispatches, calibrations):
    _, doc, _ = dispatches[0][1].before.decode()
    stock, = (stock for stock in plan.stocks if stock.stock_id == doc.active_stock_id)
    record = calibrations.records.get(stock.calibration_record_key)
    require(calibrations.plan_id == plan.plan_id and record and not record.is_fill
            and (record.stock_id, record.printer_head_id, record.printing_mode, record.effective_volume_nL,
                 record.factor_name, record.option_name)
            == (stock.stock_id, stock.printer_head_id, "droplet", stock.effective_volume_nL,
                stock.factor_name, stock.option_name),
            "Missing or misattributed applied calibration record")
    return stock


def _check_boundary(settled, second_start, stock, first_calibrations, second_calibrations):
    from ExecutionPlanRevision import build_calibrated_revision
    from ExecutionResumeStore import synchronize_checkpoint

    before, checkpoint, progress = settled.decode()
    after, next_checkpoint, next_progress = second_start.decode()
    # A revision clears the live last_dispense slot. A's verified receipt stays
    # in the boundary snapshot while the synchronized checkpoint advances.
    expected_checkpoint = synchronize_checkpoint(
        checkpoint, plan_revision=after.plan_revision, progress_wells=next_progress,
        timestamp_utc=next_checkpoint.updated_at_utc)
    require(_added(progress) == _added(next_progress) and next_checkpoint == expected_checkpoint,
            "Pass boundary changed saved credits, last dispense or session")
    expected = before
    records = dict(first_calibrations.records)
    if before != after:
        previous_targets = _targets(before)
        next_targets = _targets(after)
        require(previous_targets.keys() == next_targets.keys() and all(
            {sid: n for sid, n in counts.items() if sid != stock.stock_id}
            == {sid: n for sid, n in previous_targets[well].items() if sid != stock.stock_id}
            for well, counts in next_targets.items()), "Calibration changed another stock's allocation")
        require(stock.calibration_record_key not in records, "Expected a new calibration for the second stock")
        records[stock.calibration_record_key] = second_calibrations.records[stock.calibration_record_key]
        expected = build_calibrated_revision(
            before, stock_id=stock.stock_id, effective_volume_nL=stock.effective_volume_nL,
            printing_mode=stock.printing_mode, printer_head_id=stock.printer_head_id,
            calibration_record_key=stock.calibration_record_key,
            target_counts_by_well=next_targets, added_counts_by_well=_added(progress),
            timestamp_utc=after.updated_at_utc)
    require(after == expected and second_calibrations.records == records,
            "Changed plan or calibration evidence across passes")


def _verify(first, second, boundary, reopened, bundle):
    first_header, first_dispatches, settled = first
    second_header, second_dispatches, completed = second
    first_start, second_start = _snapshot(first_header), _snapshot(second_header)
    first_plan, first_doc, initial = first_start.decode()
    second_plan, _, _ = second_start.decode()
    require(first_plan.state.value == "active" and second_plan.state.value == "active"
            and first_plan in bundle.history and second_plan in bundle.history
            and _clean_checkpoint(first_doc) and not first_doc.last_dispense
            and all(n == 0 for row in _added(initial).values() for n in row.values()),
            "Expected a fresh active two-pass experiment")
    first_calibrations, second_calibrations = _calibrations(first_header), _calibrations(second_header)
    require(first_calibrations.records == _calibrations(boundary).records
            and second_calibrations.records == bundle.calibrations.records,
            "Calibration evidence changed outside the pass boundary")
    a = _selected(first_plan, first_dispatches, first_calibrations)
    b = _selected(second_plan, second_dispatches, second_calibrations)
    require(a.stock_id != b.stock_id and a.printer_head_id != b.printer_head_id,
            "Expected two distinct stocks and printer heads")
    for plan in (first_plan, second_plan):
        targets = _targets(plan)
        require(len(targets) == 24 and all({sid for sid, n in row.items() if n} == {a.stock_id, b.stock_id}
                                          for row in targets.values()),
                "Expected the same two stocks in all 24 wells")
    session = first_header["session"]
    observed = []
    sequence = 0
    for header, stock, start, dispatches in ((first_header, a, first_start, first_dispatches),
                                            (second_header, b, second_start, second_dispatches)):
        targets = {(well, stock.stock_id): row[stock.stock_id]
                   for well, row in _targets(start.decode()[0]).items()}
        revision = start.decode()[0].plan_revision
        wells, last, sequence = _verify_dispatches(
            start, dispatches, stock, targets, session, header["frequency_hz"], sequence=sequence)
        droplets = {w.well_id: w.added for w in wells}
        require(len(set(droplets.values())) == 1, "Expected a uniform dispense count within each pass")
        observed.append(dict(stock=stock.stock_id, head=stock.printer_head_id,
                             calibration_record=stock.calibration_record_key, plan_revision=revision,
                             frequency_hz=header["frequency_hz"], credits=len(wells), droplets=droplets))
        if stock == a:
            require(last == settled, "Pass A credits differ from the settled boundary")
            _check_boundary(settled, second_start, b, first_calibrations, second_calibrations)
    require(observed[0]["droplets"].keys() == observed[1]["droplets"].keys()
            and set(observed[0]["droplets"].values()) != set(observed[1]["droplets"].values()),
            "Expected distinct dispense counts on the same wells")
    require(completed == reopened, "Final capture differs from the reopened experiment")
    check_completion(last, reopened)
    return observed


def replay_two_pass(trace, directory):
    """Verify 48 stock/well credits against a two-pass trace and the reopened disk state."""
    interface = str(Path(__file__).resolve().parents[3] / "FreeRTOS-interface")
    if interface not in sys.path:
        sys.path.insert(0, interface)
    trace = Path(trace)
    try:
        from HostBlackBoxLog import MAX_LOG_BYTES

        require(not trace.is_symlink() and trace.stat().st_size <= MAX_LOG_BYTES, "Linked or oversized trace")
        raw = trace.read_bytes()
        (first, second), boundary = _read_trace(raw)
        reopened, bundle = _read_reopened(Path(directory))
        passes = _verify(first, second, boundary, reopened, bundle)
    except (AttributeError, IndexError, KeyError, OSError, StopIteration, TypeError) as exc:
        raise ValueError(f"Invalid two-pass evidence: {exc}") from exc
    return dict(status="passed", check="two-pass-credits-v2", plan_id=bundle.plan.plan_id,
                session=first[0]["session"], credits=sum(p["credits"] for p in passes),
                total_droplets=sum(sum(p["droplets"].values()) for p in passes), passes=passes,
                trace_sha256=sha256(raw).hexdigest())
