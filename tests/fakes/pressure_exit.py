"""Recorder-only fakes. No application inputs or permits."""
from tests.fakes.pressure_log import peak_fixture
from tests.fakes.pressure_shutdown import app_windows, shutdown_log


IMAGE = b"test only\0Dec 21 2026 18:37:59\0"
IDS = (11, 23, 12)


def terminal(identity, case):
    seq, prior = (9, 764) if case == "D03" else (13, 1638)
    yield f"request {identity} session=101 seq={seq} ms=60500 fence=4294967294 prior={prior} saved=2075 continuity=3 rejects=2"
    for i, (serial, start, raw) in enumerate([(4294967295, 5, 1634), (0, 15, 1638),
                                               (1, 25, 1639), (154, 1555, 1640)]):
        yield (f"read {identity} slot={i} serial={serial} ms={start},{start+1} raw={raw} "
               f"vacuum={int(i < 2)} reason=0")
    yield f"reset {identity} switch=18 handoff=0 open=28 high=1 arm=30 from=20000 rate=40000 timeout=4488"
    yield (f"settle {identity} observed=550 target=500 end=500 edges=19500,19500 reason=0 close=560 "
           "fence=54 low=1 waits=50 ticks=1000 ok=1")
    yield (f"outcome {identity} stage=9 stop=0 fault=0 interrupted_travel=0 finished=1 "
           "decision=1561 latest=154 restored=2075 retired=1")


def capture(case="D03", *, spike=False, emit=terminal, ids=None, sent=(3, 3), duration_ms=None, boot=75):
    if ids is None:
        ids = list(range(1, 7)) if case == "C01" else IDS
    if case in ("C01", "C02"):
        raw = shutdown_log(ids, passive=case == "C01", spike=spike)
    else:
        base, _ = peak_fixture(ids, startup=case != "C04", sent=sent, nominal=True)
        raw = app_windows(base.encode(), duration_ms=duration_ms or (16000 if case == "C04" else 80000))
    result = []
    for line in raw.decode("ascii").splitlines():
        if not line.startswith("[Perf] "):
            result.append(line)
            continue
        body = line.split(" ", 2)[2].replace("begin v=4 ", "begin v=5 ")
        if body.startswith("begin "):
            identity = " ".join(body.split()[2:4])
            number = 0
        if body.startswith("statusTx n=1 "):
            body = "statusTx n=2 us=3,3,3 bins=2,0,0,0,0,0"
        if body.startswith("critical arm ") and (case != "C01" and identity.endswith(
                "generation=3" if case == "C02" else "generation=2")):
            body = "critical arm n=2 us=3,3,3"
        if body.startswith("updates "):
            body = "updates n=50000 us=0,0.125,1"
            count = int(case in ("C03", "D03") and identity.endswith("generation=2"))
            result.append(f"[Perf] {number} exit {identity} boot={boot} count={count}")
            number += 1
            if count:
                for message in emit(identity, case):
                    result.append(f"[Perf] {number} {message}")
                    number += 1
        result.append(f"[Perf] {number} {body}")
        number += 1
    return ("\n".join(result) + "\n").encode()
