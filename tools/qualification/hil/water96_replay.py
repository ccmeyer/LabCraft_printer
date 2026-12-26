"""Read a Water96 trace and its independently retained experiment without opening a port."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys

from .array_observer import snapshot
from .batch import require
from .evidence import _unique
from .tracked import Dispatch, Snapshot, expected_frame, verify_pass_credits


_FIELDS = {
    "initial": {"version", "session", "frequency_hz", "snapshot"},
    "send": {"frame", "snapshot"},
    "control": {"frame"},
    "receipt": {"raw", "counters"},
    "credit": {"well", "stock", "count", "snapshot"},
    "completed": {"snapshot"},
    "end": set(),
}


# The app prints alternating rows from A1 across columns 1–6.
_WELLS = tuple(f"{row}{col}" for i, row in enumerate("ABCDEFGHIJKLMNOP")
               for col in (range(6, 0, -1) if i % 2 else range(1, 7)))


def _check_threshold(value):
    require(type(value) is int and 1 <= value < len(_WELLS), "Expected 1 to 95 completed Water96 credits")


def _checkpoint(experiment, active_plan, *, completed, minimum_credits=48, stopped=False):
    _check_threshold(minimum_credits)
    saved = snapshot(experiment)
    plan, doc, progress = saved.decode()
    if stopped:
        require(not doc.intents and doc.state in ("paused", "clean")
                and not doc.active_stock_id and not doc.printer_head_id, "Pending Water96 dispense after stop")
    require(not doc.reviews and (stopped or doc.state == ("printing" if doc.intents else "clean")),
            "Unsettled Water96 checkpoint")
    expected = active_plan
    if completed:
        require(plan.state.value == "completed" and not doc.last_dispense and not doc.intents
                and doc.state == "clean" and not doc.active_stock_id and not doc.printer_head_id,
                "Missing Water96 completion")
        expected = replace(active_plan, plan_revision=active_plan.plan_revision + 1,
                           state=plan.state, updated_at_utc=plan.updated_at_utc)
    require(active_plan.state.value == "active" and plan == expected and len(plan.stocks) == 1
            and set(progress) == set(_WELLS), "Changed Water96 plan")
    stock, = plan.stocks
    drops = round(1 / (stock.effective_volume_nL / 90))
    counts = [progress[w]["reagents"][stock.stock_id]["added_droplets"] for w in _WELLS]
    credited = counts.count(drops)
    require(drops > 0 and counts == [drops] * credited + [0] * (96 - credited)
            and (credited == 96 if completed else minimum_credits <= credited < 96),
            "Unexpected Water96 credits")
    if doc.intents:
        require(doc.active_stock_id == stock.stock_id
                and doc.printer_head_id == stock.printer_head_id
                and tuple(i.well_id for i in doc.intents) == _WELLS[credited:credited + len(doc.intents)]
                and all(i.stock_id == stock.stock_id and i.status == "pending"
                        and i.commanded_droplets == drops and i.baseline_added == 0
                        and (not i.dispense or (not i.dispense.result and not i.dispense.observations
                             and i.dispense.printer_head_id == stock.printer_head_id
                             and i.dispense.calibration_record_key == stock.calibration_record_key
                             and i.dispense.effective_volume_nL == stock.effective_volume_nL))
                        for i in doc.intents), "Unexpected queued Water96 dispense")
    return saved, plan, credited


def verified_pause(experiment, active_plan, minimum_credits=48):
    """Compare two settled snapshots across the pause before allowing Resume."""
    saved, _, count = _checkpoint(experiment, active_plan, completed=False, minimum_credits=minimum_credits)
    return saved, count


def verified_stop(experiment, active_plan, minimum_credits):
    """A stopped array must have cleared all queued dispense intents."""
    saved, _, count = _checkpoint(experiment, active_plan, completed=False,
                                  minimum_credits=minimum_credits, stopped=True)
    return saved, count


def verified_complete(experiment, active_plan):
    """Return the one permitted completed revision after all 96 credits."""
    return _checkpoint(experiment, active_plan, completed=True)[1]


def _snapshot(row):
    data = row["snapshot"]
    require(set(data) == {"plan", "resume", "progress"}, "Incomplete experiment snapshot")
    return Snapshot(**{name: value.encode("utf-8") for name, value in data.items()})


def _trace_rows(raw, fields, label):
    require(raw.endswith(b"\n"), f"Truncated {label} trace")
    rows = [json.loads(line, object_pairs_hook=_unique) for line in raw.splitlines()]
    for index, row in enumerate(rows):
        kind = row["kind"]
        require(type(row["index"]) is int and row["index"] == index and kind in fields
                and set(row) == fields[kind] | {"index", "kind"}, f"Invalid {label} event {index}")
    return rows


def _read_trace(raw):
    rows = _trace_rows(raw, _FIELDS, "Water96")
    header = rows[0]
    require(header["kind"] == "initial" and type(header["version"]) is int and header["version"] == 1
            and rows[-1]["kind"] == "end", "Missing initial state, supported version or end of capture")

    dispatches, completed, controls = _read_pass_events(rows[1:-1], "completed", set())
    require(completed is not None, "Interrupted or incomplete Water96 pass")
    return header, dispatches, completed, controls


def _read_pass_events(rows, terminal, credited):
    from DispenseResult import DispenseResult

    controls = {expected_frame(name): name for name in ("PAUSE", "RESUME")}
    observed_controls = []
    dispatches = []
    pending = completed = None
    for row in rows:
        kind = row["kind"]
        if kind == "send":
            require(pending is None and completed is None, "Unresolved or extra dispense")
            pending = row
            receipts = []
            retired = False
        elif kind == "control":
            frame = bytes.fromhex(row["frame"])
            require(completed is None and frame in controls, "Unexpected pause or resume frame")
            observed_controls.append((controls[frame], len(dispatches), pending is not None))
        elif kind == "receipt":
            receipt = bytes.fromhex(row["raw"])
            result = DispenseResult.decode(receipt)
            counters = row["counters"]
            require(result and len(counters) == 4 and all(type(n) is int and 0 <= n < 2**32 for n in counters),
                    "Invalid result or missing retirement counters")
            # Either status chunk can repeat the same result after the callback or a later send.
            if receipt in credited:
                continue
            require(pending is not None, "Unexpected or conflicting late receipt")
            receipts.append(receipt)
            retired |= counters == [result.sequence] * 4
        elif kind == "credit":
            require(pending is not None and retired and type(row["count"]) is int,
                    "Credit without matching dispense retirement")
            credit = (row["well"], row["stock"], row["count"])
            dispatch = Dispatch(_snapshot(pending), _snapshot(row), tuple(receipts), (credit,), 0)
            dispatches.append((bytes.fromhex(pending["frame"]), dispatch))
            credited.update(receipts)
            pending = None
        elif kind == terminal:
            require(pending is None and completed is None, "Unresolved dispense or repeated completion")
            completed = _snapshot(row)
        else:
            raise ValueError(f"Unexpected event {kind} at index {row['index']}")
    return dispatches, completed, observed_controls


def _water96_bundle(directory):
    from AuthoritativeExecutionLoad import inspect_authoritative_execution

    names = ("experiment_design.json", "execution_plan.json", "execution_calibrations.json",
             "progress.json", "execution_resume.json")
    require(not directory.is_symlink() and all(not (directory / name).is_symlink() for name in names),
            "Linked experiment evidence")
    files = {name: (directory / name).read_bytes() for name in names}
    design = json.loads(files["experiment_design.json"], object_pairs_hook=_unique)
    bundle = inspect_authoritative_execution(directory, design)
    require(bundle.valid, "Invalid saved experiment. " + " ".join(issue.message for issue in bundle.issues))
    require(bundle.resume and bundle.plan.state.value == "completed", "Incomplete saved experiment")
    plan = bundle.plan
    wells = set(_WELLS)
    uploaded = design["uploaded_design"]
    basis = plan.volume_basis
    require((plan.plate.name, plan.plate.rows, plan.plate.columns) == ("shallow-384_well_plate", 16, 24)
            and (basis.target_printed_volume_nL, basis.final_reaction_volume_nL,
                 basis.design_optimization_tolerance_nL) == (90, 90, 0)
            and len(plan.wells) == len(uploaded["well_ids"]) == len(uploaded["reactions"]) == 96
            and {w.well_id for w in plan.wells} == set(uploaded["well_ids"]) == wells
            and all(len(row) == 1 and row[0]["factor"] == "Water" and row[0]["target"] == 1
                    for row in uploaded["reactions"]) and len(plan.stocks) == 1,
            "Expected the Water96 import on the shallow 384-well plate")
    stock, = plan.stocks
    record = bundle.calibrations and bundle.calibrations.records.get(stock.calibration_record_key)
    require((stock.factor_name, stock.concentration, stock.units, stock.printing_mode) == ("Water", 1, "x", "droplet")
            and record and record.measured_volume_nL and not record.is_fill and record.factor_name == "Water"
            and record.printer_head_id == stock.printer_head_id and record.stock_id == stock.stock_id
            and record.effective_volume_nL == stock.effective_volume_nL, "No matching measured Water calibration")
    return bundle, record, files


def _experiment(directory):
    bundle, record, files = _water96_bundle(directory)
    plan = bundle.plan
    stock, = plan.stocks
    basis = plan.volume_basis
    # Each uploaded 1x target uses one 1x stock. Use the application's nearest whole-drop rule.
    drops = round(1 / (stock.effective_volume_nL / basis.final_reaction_volume_nL))
    require(drops > 0 and all(len(w.dispenses) == 1 and w.dispenses[0].target_dispenses == drops for w in plan.wells),
            "Water96 targets differ from the applied calibration")
    reopened = Snapshot(files["execution_plan.json"], files["execution_resume.json"], files["progress.json"])
    return plan, record, reopened, {name: sha256(data).hexdigest() for name, data in files.items()}


def replay_water96(trace, directory, *, measured=None):
    """Verify recorded command credits only. No claim about physical delivery or transport continuity."""
    interface = str(Path(__file__).resolve().parents[3] / "FreeRTOS-interface")
    if interface not in sys.path:
        sys.path.insert(0, interface)
    trace, directory = Path(trace), Path(directory)
    try:
        require(not trace.is_symlink(), "Linked Water96 trace")
        raw = trace.read_bytes()
        header, dispatches, completed, controls = _read_trace(raw)
        plan, record, reopened, hashes = _experiment(directory)
        require(completed == reopened, "Final capture differs from the reopened experiment")
        initial = _snapshot(header)
        if measured is not None:
            require(sha256(initial.plan).hexdigest() == measured["plan_sha256"]
                    and plan.plan_id == measured["plan_id"]
                    and record.record_id == measured["calibration_id"]
                    and record.stock_id == measured["stock_id"]
                    and record.printer_head_id == measured["head_id"]
                    and record.measured_volume_nL == measured["measured_nl"]
                    and record.effective_volume_nL == measured["effective_nl"]
                    and record.phase == "sweep" and measured["simulated"] is False,
                    "Water96 pass does not match the admitted imager calibration")
            # One in-flight dispense may settle during Pause or after Resume.
            # In either case the number of transmitted dispenses cannot change.
            require(len(controls) == 2 and [c[0] for c in controls] == ["PAUSE", "RESUME"],
                    "Expected one Water96 Pause then Resume")
            _, count, pending = controls[0]
            _, paused, still_pending = controls[1]
            require(48 <= paused < 96 and count + int(pending) == paused + int(still_pending),
                    "Unexpected Water96 dispatch while paused")
            require(tuple(d.credits[0][0] for _, d in dispatches) == _WELLS,
                    "Unexpected Water96 well order")
        observed = verify_pass_credits(initial, dispatches, reopened, session=header["session"],
                                       frequency_hz=header["frequency_hz"], truncated=False)
    except (AttributeError, KeyError, TypeError, OSError, IndexError, StopIteration, ArithmeticError) as exc:
        raise ValueError(f"Invalid Water96 evidence: {exc}") from exc
    counts = {w.well_id: w.added for w in observed}
    names = [c[0] for c in controls]
    extra = {}
    if measured is not None:
        require(len(counts) == 96 and set(counts.values()) == {measured["drops_per_well"]},
                "Water96 counts differ from the applied drop count")
        extra["paused_credits"] = paused
    return dict(status="passed", check="water96-array-v1" if measured is not None else "water96-credits-v1",
                experiment=directory.name,
                plan_id=plan.plan_id, planned_wells=len(plan.wells), credits=len(observed),
                calibration_records=[record.record_id], measured_nL=record.measured_volume_nL,
                head=record.printer_head_id, droplets=counts, total_droplets=sum(counts.values()),
                session=header["session"], frequency_hz=header["frequency_hz"],
                pauses=names.count("PAUSE"), resumes=names.count("RESUME"), **extra,
                sha256=hashes, trace_sha256=sha256(raw).hexdigest())
