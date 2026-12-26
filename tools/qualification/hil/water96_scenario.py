"""Offline interruption requests in completed Water96 credits."""

from dataclasses import dataclass

from .water96_replay import _WELLS, _check_threshold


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
