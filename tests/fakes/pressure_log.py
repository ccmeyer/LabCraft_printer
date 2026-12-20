"""Synthetic three-session recording for offline comparisons only."""

from tools import pressure_performance_log as log


def session(run, generation, tasks=log.TASKS, extra=(), *, peaks=()):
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
        "updates n=200 us=0,0.125,1", *peaks, f"end {identity} flags=0",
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


def peak_fixture(ids):
    """One possible overlap of the three HIL-4 maxima. All per-pulse data is invented."""
    from itertools import accumulate

    gaps = [0] + [25000] * 399
    gaps[199:202] = [26019, 94981, 30019]
    starts = [(2**32 - 5000001 + t) % 2**32 for t in accumulate(gaps)]
    pulses = [dict(start_us=start, ch=i % 2, done=1, fresh=1, start_age=3,
                   mask=3 if i == 200 else 1, reg_ms=60 if i == 200 else 0,
                   stale_ms=0, mixed_ms=0, other_ms=2 if i % 2 else 0)
              for i, start in enumerate(starts)]

    # Emit from the full arrays, independently of the streaming Python analyzer.
    def part(i):
        count = 200 if i == 1 else 0
        tasks = log.TASKS | (log.HOME_TASKS if i else set())
        raw = session(ids[i], i + 1, tasks).replace("begin v=1", "begin v=2")
        raw = raw.replace("starts=0", f"starts={count}").replace("ms=100 ", "ms=16000 ")
        if count:
            raw = raw.replace("admission n=0", "admission n=400")
        for key, stride, first in (("phase", 1, 1), ("pulseP", 2, 2), ("pulseR", 2, 3)):
            values = [sum(gaps[j-stride+1:j+1]) for j in range(first, 2*count, stride)]
            lo = min(values, default=0)
            hi = max(values, default=0)
            n = len(values)
            mean = sum(values) // max(1, n)
            tail = sum(g > 50000 for g in values)
            raw = raw.replace(f"{key} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                              f"{key} n={n} us={lo},{mean},{hi} bins=0,0,0,0,{n-tail},{tail}")
        rows = raw.splitlines()
        ending = rows.pop().split(" ", 2)[2]
        rows.append(f"[Perf] {len(rows)} peaks pairs={count} done={count*2} over=" +
                    ("1,1,1" if count else "0,0,0"))
        if count:
            for slot, j in enumerate((200, 199, 200, 200, 201)):
                p = pulses[j]
                rows.append(f"[Perf] {len(rows)} peak {slot} id={ids[i]} generation=2 pulse={j+1} "
                            f"start_us={starts[j]} gap_us={gaps[j]} ms={p['reg_ms']},0,0,{p['other_ms']} "
                            f"age=3 mask={p['mask']}")
        rows.append(f"[Perf] {len(rows)} {ending}")
        return "\n".join(rows) + "\n"

    raw = "CP2102 /dev/ttyUSB0 55\nREADY\n" + "".join(part(i) for i in range(3)) + "CLOSED\n"
    return raw, dict(run_id=ids[1], generation=2, pulses=pulses)
