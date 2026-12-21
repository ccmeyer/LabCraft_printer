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


def headroom(raw):
    raw = raw.replace("heap=2200 minimum=2048", "heap=15200 minimum=14000")
    for name, words in (("Orch", 1500), ("PRegP", 300), ("PRegR", 300),
                        *((task, 200) for task in log.HOME_TASKS)):
        raw = raw.replace(f"stack {name} words=150", f"stack {name} words={words}")
    return raw


def app_fixture(ids, events, *, startup):
    """Use the same synthetic workload and observed status totals in either session layout."""
    sent = [sum(e["kind"] == "status" and field in e for e in events) for field in ("cmd_depth", "P")]
    return peak_fixture(ids, startup=startup, sent=sent, nominal=True)


def peak_fixture(ids, *, startup=False, sent=(1, 1), nominal=False):
    """One possible overlap of the three HIL-4 maxima. All per-pulse data is invented."""
    from itertools import accumulate

    gaps = [0] + [25000] * 399
    gaps[199:202] = [26019, 64000 if nominal else 94981, 30019]
    starts = [(2**32 - 5000001 + t) % 2**32 for t in accumulate(gaps)]
    pulses = [dict(start_us=start, ch=i % 2, done=1, fresh=1, start_age=3,
                   mask=3 if i == 200 else 1, reg_ms=60 if i == 200 else 0,
                   stale_ms=0, mixed_ms=0, other_ms=2 if i % 2 else 0)
              for i, start in enumerate(starts)]

    # Emit from the full arrays, independently of the streaming Python analyzer.
    def part(i):
        count = 200 if i == 1 and not startup else 0
        tasks = log.TASKS | (log.HOME_TASKS if i else set())
        raw = session(ids[i], i + 1, tasks).replace("begin v=1", "begin v=2")
        raw = headroom(raw).replace("starts=0", f"starts={count}").replace("ms=100 ", "ms=16000 ")
        if i == 1:
            totals = ",".join(map(str, sent))
            raw = raw.replace("attempts=1,1 sent=1,1", f"attempts={totals} sent={totals}")
            for key, n in (("statusTx", sum(sent)), ("statusGap", sum(sent) - 1)):
                raw = raw.replace(f"{key} n=1 us=3,3,3 bins=1,", f"{key} n={n} us=3,3,3 bins={n},")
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
                    ("1,1,1" if count and not nominal else "0,0,0"))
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


def diagnostic_log(ids, *, passive=False):
    def part(run, gen, extra=()):
        train = not passive and gen >= 3 and gen % 2 == 1
        tasks = log.TASKS | log.HOME_TASKS if not passive and gen >= 3 else log.TASKS
        split = 3 if train else 0
        raw = session(run, gen, tasks, extra[:split], peaks=extra[split:]).replace("begin v=1", "begin v=2")
        if not train:
            for metric in ("phase", "pulseP", "pulseR"):
                raw = raw.replace(f"{metric} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                  f"{metric} n=0 us=0,0,0 bins=0,0,0,0,0,0")
        if train:
            raw = raw.replace("starts=0", "starts=10").replace("admission n=0", "admission n=20")
            for metric, count, span in (("phase", 19, 25000), ("pulseP", 9, 50000), ("pulseR", 9, 50000)):
                raw = raw.replace(f"{metric} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                  f"{metric} n={count} us={span},{span},{span} bins=0,0,0,0,{count},0")
            for key in ("freshP", "freshR"):
                raw = raw.replace(f"{key} n=1 us=3,3,3 bins=1,", f"{key} n=3 us=3,3,3 bins=3,")
        return headroom(raw)

    idle = ["peaks pairs=0 done=0 over=0,0,0"]
    extra = [f"export {i} ms={30+i} n={i+1},{i+1} gap_us=3,3 rejects=0,0 valid=1 loop_ms=6 select=0 read=0 recover=0 hal=0"
             for i in range(3)]
    extra += ["peaks pairs=10 done=20 over=0,0,0"]
    for i, n in enumerate((2, 2, 3, 3, 4)):
        extra.append(f"peak {i} id={ids[2]} generation=3 pulse={n} start_us={25000*(n-1)-12000} "
                     "gap_us=25000 ms=12,0,0,2 age=5 mask=3")
    raw = "CP2102 /dev/ttyUSB0 55\nREADY\n"
    for gen, run in enumerate(ids, 1):
        block = extra if gen >= 3 and gen % 2 == 1 and not passive else idle
        rows = [line.replace(f"id={ids[2]} generation=3", f"id={run} generation={gen}") for line in block]
        raw += part(run, gen, rows)
    return raw + "CLOSED\n"
