"""Terminal evidence for one paired DISPENSE. Timer counts do not measure liquid."""

from dataclasses import asdict, dataclass
import struct


# Keep the app's existing command range independent of the 16-bit wire fields.
MAX_ARRAY_PAIRS = 1000


def observe_telemetry(machine, kind, fields):
    """An optional passive observer cannot affect the command or progress path."""
    recorder = getattr(machine, "_telemetry_capture", None)
    if recorder is not None:
        try:
            recorder.record(kind, fields)
        except Exception:
            pass


def observe_dispense(machine, kind, *args):
    """Optional operator evidence never controls the command or progress transaction."""
    observer = getattr(machine, "_dispense_capture", None)
    if observer is not None and observer.error is None:
        try:
            observer.record(kind, *args)
        except Exception as exc:
            observer.error = type(exc).__name__
    if kind == "credit" and len(args) == 3 and getattr(machine, "_telemetry_capture", None) is not None:
        well, stock, count = args
        observe_telemetry(machine, "credit", {
            "well": well, "stock": stock, "count": count, "epoch": getattr(machine, "_transport_epoch", 0),
        })


@dataclass(frozen=True)
class DispenseResult:
    session: int
    sequence: int
    requested: int
    print_starts: int
    print_completed: int
    refuel_starts: int
    refuel_completed: int
    phase: str
    reason: str

    WIRE = struct.Struct("<II5HBB")
    # Phase describes the last verified boundary or the unverified timer.
    PHASES = ("boundary", "print_unverified", "between_valves", "refuel_unverified")
    REASONS = ("complete", "cancelled", "regulator", "timer", "gate", "rejected")

    def __post_init__(self):
        counts = (self.print_starts, self.print_completed, self.refuel_starts, self.refuel_completed)
        if (any(type(x) is not int or not 0 < x <= 0xFFFFFFFF for x in (self.session, self.sequence))
                or type(self.requested) is not int or not 1 <= self.requested <= 65535
                or any(type(x) is not int or not 0 <= x <= self.requested for x in counts)
                or self.phase not in self.PHASES or self.reason not in self.REASONS):
            raise ValueError("Invalid dispense identity, count or outcome")
        # At most one incomplete pair. Every half has a unique possible phase.
        base = self.refuel_completed
        index = self.PHASES.index(self.phase)
        if (counts != tuple(base + int(n < index) for n in range(4))
                or (self.success and base != self.requested)
                or (self.reason in ("gate", "rejected") and self.print_starts)):
            raise ValueError("Contradictory dispense counts and outcome")

    @property
    def success(self):
        return self.reason == "complete"

    def summary(self):
        text = (f"Command {self.sequence} requested {self.requested} pairs. "
                f"The controller verified {self.print_completed} print and "
                f"{self.refuel_completed} refuel timer completions.")
        if self.phase == "print_unverified":
            return text + f" Print pulse {self.print_starts} started but completion is unverified."
        if self.phase == "refuel_unverified":
            return text + f" Refuel pulse {self.refuel_starts} started but completion is unverified."
        if self.phase == "between_valves":
            return text + " The last print pulse had no matching refuel start."
        return text

    def to_dict(self):
        return asdict(self)

    @classmethod
    def decode(cls, raw):
        if len(raw) != cls.WIRE.size:
            return None
        *values, phase, reason = cls.WIRE.unpack(raw)
        if not 0x10 <= phase <= 0x13 or not 1 <= reason <= len(cls.REASONS):
            return None
        try:
            return cls(*values, cls.PHASES[phase - 0x10], cls.REASONS[reason - 1])
        except ValueError:
            return None
