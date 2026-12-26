"""Synthetic, numbered v5 rows only. No reader or firmware identity."""

from tests.fakes.pressure_exit import capture as pressure_capture
from tools.pressure_performance_log import TASKS


def capture(*, run=23, boot=75, generation=2, sent=(6, 6), home=True, starts=(40, 40), trains=4):
    raw = pressure_capture("D04", boot=boot)
    app = raw.split(b"[Perf] 0 ")[2].decode("ascii").splitlines()
    rows = []
    counts = {"pulseP": max(0, starts[0] - trains), "pulseR": max(0, starts[1] - trains),
              "phase": max(0, sum(starts) - trains)}
    for line in app:
        body = line.split(" ", 2)[2] if line.startswith("[Perf]") else line
        body = body.replace("id=23 generation=2", f"id={run} generation={generation}")
        key = body.split()[0]
        if not home:
            if body.startswith("stack Home"):
                continue
            body = body.replace("tasks=18", f"tasks={len(TASKS)}").replace("arm n=2 us=3,3,3", "arm n=0 us=0,0,0")
        if key.startswith("port="):
            body = body.replace("starts=0", f"starts={starts[int(key[-1])]}")
        if key == "status":
            chunks = ",".join(map(str, sent))
            body = f"status attempts={chunks} sent={chunks} pending=0"
        if key in ("statusTx", "statusGap"):
            n = max(0, sum(sent) - int(key == "statusGap"))
            us = 3 if n else 0
            body = f"{key} n={n} us={us},{us},{us} bins={n},0,0,0,0,0"
        if key in counts and (n := counts[key]):
            us = 25000 if key == "phase" else 50000
            body = f"{key} n={n} us={us},{us},{us} bins=0,0,0,0,{n},0"
        if body.startswith("critical admission ") and sum(starts):
            body = f"critical admission n={sum(starts)} us=3,3,3"
        rows.append(f"[Perf] {len(rows)} {body}\n")
    return "".join(rows).encode("ascii")
