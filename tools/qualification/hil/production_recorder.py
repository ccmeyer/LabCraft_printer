"""One ordinary Production v5 export. Caller binds image, reader and workload."""

import re

from tools import pressure_performance_log as perf
from .peaks import STACK_WORDS


def _interval(name, row, duration):
    """Check attainable integer means given extrema and recorder bin edges."""
    n, low, mean, high = (row[k] for k in ("n", "min_us", "mean_us", "max_us"))
    bins = row["bins"].copy()
    if not n:
        if high:
            raise ValueError(f"Nonempty {name} timing without samples")
        return
    edges = (1000, 5000, 10000, 20000, 50000, 0xffffffff)
    least = most = 0
    for value in ([low, high] if n > 1 else [low]):
        bins[next(i for i, edge in enumerate(edges) if value <= edge)] -= 1
        least += value
        most += value
    start = 0
    for count, end in zip(bins, edges):
        if count < 0 or (count and (low > end or high < start)):
            raise ValueError(f"Impossible {name} histogram")
        least += count * max(low, start)
        most += count * min(high, end)
        start = end + 1
    # Queued commands can wait concurrently. Only consecutive gaps
    # must also fit in the session when added together.
    if ((n == 1 and low != high) or not least // n <= mean <= most // n or high > duration
            or (name not in ("dispatch", "ackwait") and max(least, n * mean) > duration)):
        raise ValueError(f"Impossible {name} timing")


def _check(session):
    stack = session["stack_words"]
    # Home workers are allocated together and persist. FlashMon can retire.
    regular = set(stack) - {"FlashMon"}
    if regular not in (perf.TASKS, perf.TASKS | perf.HOME_TASKS):
        raise ValueError("Unexpected Production task inventory")
    session["missing_tasks"] = sorted(perf.HOME_TASKS - regular)
    allocated = STACK_WORDS | {"FlashMon": 512}
    if (any(words > allocated[name] for name, words in stack.items())
            or session["flash_words"] > allocated["FlashMon"] or session["heap_bytes"] > 54272
            or not session["scan_us"]):
        raise ValueError("Impossible Production memory evidence")
    gaps = session["intervals"]
    duration = session["elapsed_ms"] * 1000 + 2000
    for name, row in gaps.items():
        _interval(name, row, duration)
    # newTrain clears both port anchors and the shared phase anchor.
    # Nonempty trains form the union of trains observed on each port.
    starts = session["starts"]
    per_port = [count - gaps[name]["n"] for count, name in zip(starts, ("pulseP", "pulseR"))]
    trains = sum(starts) - gaps["phase"]["n"]
    if (any(n < int(bool(count)) for n, count in zip(per_port, starts))
            or not max(per_port) <= trains <= sum(per_port)
            or session["critical_counts"]["admission"] < sum(starts)):
        raise ValueError("Inconsistent Production start counts")


def decode(data: bytes, *, run: int, boot: int, generation: int = 2) -> dict:
    """Read only complete numbered logger lines. No pressure train or vacuum exit."""
    if any(type(x) is not int or not 0 < x < 2**32 for x in (run, boot, generation)):
        raise ValueError("Invalid Production session identity")
    if (type(data) is not bytes or len(data) > 1024 * 1024 or not data.endswith(b"\n")
            or not re.fullmatch(rb"(?:[ -~]{1,1024}\r?\n)+", data)):
        raise ValueError("Invalid Production recorder framing")
    if any(len(v) > 10 or int(v) >= 2**32 for v in re.findall(rb"\d+", data)):
        raise ValueError("Production counter outside uint32")

    def no_exit(take, identity, generation, shutdown, fresh):
        take(f"exit {identity} boot={boot} count=0")

    try:
        record = perf._decode(data, (run,), recorder_version=5, recorder_build=(None, None),
                              exit_reader=no_exit, production_generation=generation,
                              app_pairs=None, open_air=False, export_points=False)
    except perf.RejectedSamples as error:
        _check(error.summaries[0])
        raise
    session = record["sessions"][0]
    _check(session)
    return dict(session, boot=boot, sha256=record["sha256"])
