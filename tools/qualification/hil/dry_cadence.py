"""D02 and D03 hold status timing. No recorder, file or transport imports."""
from .batch import require

# Status messages alternate pressure and position. Each stream has two
# transmission slots. The 85 ms combined-stream review remains in replay.
STATUS_SLOT_NS = 85_000_000


class WorkingHoldCadence:
    """Check alternating arrival order and both same-stream gaps, online or in replay."""

    def __init__(self):
        self.previous = None
        self.last = {}
        self.max_gap_ns = {}

    def observe(self, row):
        pressure, position = "cmd_depth" in row, "P" in row
        require(pressure != position, "Ambiguous working hold status")
        stream = "pressure" if pressure else "position"
        require(stream != self.previous, "Missing alternating working hold status")
        now = row["at_ns"]
        if self.previous is not None:
            require(now > self.last[self.previous], "Nonmonotonic working hold status")
        if stream in self.last:
            gap = now - self.last[stream]
            require(gap <= 2 * STATUS_SLOT_NS, "Stale working hold status")
            self.max_gap_ns[stream] = max(self.max_gap_ns.get(stream, 0), gap)
        self.previous = stream
        self.last[stream] = now
