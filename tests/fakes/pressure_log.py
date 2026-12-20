"""Synthetic three-session recording for offline comparisons only."""

from tools import pressure_performance_log as log


def session(run, generation, tasks=log.TASKS, extra=()):
    identity = f"id={run} generation={generation}"
    lines = [
        f"begin v=1 {identity} ms=100 flags=0",
        f"memory heap=2200 minimum=2048 scan_us=210 tasks={len(tasks)} flash_n=0 flash_words=0",
        *[f"stack {task} words=150" for task in sorted(tasks)],
        "status attempts=1,1 sent=1,1 pending=0",
        *[f"port={port} rejects=0 starts=0 holds=0,0,0,0,0,0,0" for port in (0, 1)],
        *[f"{name} n=1 us=3,3,3 bins=1,0,0,0,0,0" for name in log.INTERVALS],
        *[f"critical {name} n=0 us=0,0,0" for name in log.SECTIONS],
        *extra,
        "updates n=200 us=0,0.125,1", f"end {identity} flags=0",
    ]
    return "".join(f"[Perf] {i} {line}\n" for i, line in enumerate(lines))


def perf_data(ids, pairs):
    def part(i, count):
        result = session(ids[i], i + 1, log.TASKS | (log.HOME_TASKS if i else set()))
        result = result.replace("starts=0", f"starts={count}")
        for name in ("pulseP", "pulseR", "phase"):
            n = max(0, (2 if name == "phase" else 1) * count - 1)
            gap = (25000 if name == "phase" else 50000) if n else 0
            result = result.replace(f"{name} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                    f"{name} n={n} us={gap},{gap},{gap} bins=0,0,0,0,{n},0")
        return result
    return "CP2102 /dev/ttyUSB0 55\nREADY\n" + part(0, 0) + part(1, pairs) + part(2, 0) + "CLOSED\n"
