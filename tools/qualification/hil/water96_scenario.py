"""Offline interruption requests in completed Water96 credits."""

from dataclasses import dataclass
from pathlib import Path

from .batch import require
from .water96_replay import _WELLS, _check_threshold, _experiment


def well_threshold(well: str) -> int:
    """Return the completed-credit threshold for a nonterminal serpentine well."""
    threshold = _WELLS.index(well) + 1
    _check_threshold(threshold)
    return threshold


@dataclass(frozen=True)
class Water96Scenario:
    pauses: tuple[int, ...] = ()
    stop_after: int | None = None

    def __post_init__(self):
        if type(self.pauses) is not tuple:
            raise ValueError("Water96 pauses must be a tuple")
        previous = 0
        for threshold in self.pauses:
            _check_threshold(threshold)
            if threshold <= previous:
                raise ValueError("Water96 pauses must increase strictly")
            previous = threshold
        if self.stop_after is not None:
            _check_threshold(self.stop_after)
            if self.pauses:
                raise ValueError("Choose Water96 pauses or Stop After Well")


def _check_boundaries(scenario, printed):
    pauses = printed.get("pauses")
    require(type(pauses) is list and len(pauses) == len(scenario.pauses)
            and "stop_after" in printed and (printed["stop_after"] is None) == (scenario.stop_after is None),
            "Missing or extra Water96 interruption")
    boundaries = zip(scenario.pauses, pauses)
    if scenario.stop_after is not None:
        boundaries = [(scenario.stop_after, printed["stop_after"])]
    previous = 0
    for threshold, observed in boundaries:
        require(type(observed) is dict and set(observed) == {"requested", "actual"}
                and type(observed["requested"]) is int and observed["requested"] == threshold
                and type(observed["actual"]) is int and previous < threshold <= observed["actual"] < 96,
                "Unexpected Water96 interruption boundary")
        previous = observed["actual"]
    require(type(printed.get("final_credits")) is int and printed["final_credits"] == 96,
            "Incomplete Water96 credit report")


def verify_scenario(scenario, printed, directory):
    """Check reported simulation boundaries and saved credits, without certifying wire actions."""
    _check_boundaries(scenario, printed)
    plan, record, reopened, _ = _experiment(Path(directory))
    require(printed.get("plan_id") == plan.plan_id and printed.get("head_id") == record.printer_head_id,
            "Water96 simulation plan or head mismatch")
    _, doc, progress = reopened.decode()
    require(doc.state == "clean" and not (doc.reviews or doc.intents or doc.last_dispense
                                          or doc.active_stock_id or doc.printer_head_id),
            "Unsettled Water96 completion")
    require(set(progress) == set(_WELLS) and all(
        progress[w.well_id]["reagents"][record.stock_id]["added_droplets"] == w.dispenses[0].target_dispenses
        for w in plan.wells), "Incorrect saved Water96 credits")
