"""Complete v4 records for decoder tests and the simulated Pi reader."""
import re

from tests.fakes.pressure_log import diagnostic_log


ORIGIN = 2**32 - 1100000  # The first post-open print stamp is exactly zero.


def pulse_stamp(start_us):
    return (ORIGIN + 50000 + start_us) % 2**32


def window(identity, spike, *, origin=ORIGIN, first=0, ambient=False):
    # The first post-open print visit can land on either side of TIM5 wrap.
    opened = (first - 5000) % 2**32
    gap = "0,19992" if spike else f"{origin},{origin+10000}"
    yield (f"vent {identity} origin_us={origin} end_us={first+500000} open_us={opened},{opened+10} "
           f"close_us={first+495000},{first+495010} gap_us={gap}")
    for port in range(2):
        values = ([2075, 2075, 1700, 1640, 1640, 1640] if port else
                  [2512, 2512, 2022, 2287 if spike else 1950, 1900, 1710])
        if ambient:
            values = [1638] * 6
        previous = values[0]
        for slot, word in enumerate(values):
            time = first + (slot-2)*10000 + 4000*port
            if spike and not port and slot == 4:
                time -= 8
            reason = 3 if spike and port == 0 and slot == 3 else 0
            committed = previous if reason else word
            yield (f"visit {identity} port={port} slot={slot} us={time % 2**32} "
                   f"raw={word},{previous},{committed} reason={reason} pin={2 if slot >= 2 else 0}")
            previous = committed


def app_windows(data, *, duration_ms=16000):
    """Add v4 shutdown rows to the three synthetic app recorder generations."""
    rows = []
    for line in data.decode("ascii").splitlines():
        if not line.startswith("[Perf] "):
            rows.append(line)
            continue
        body = line.split(" ", 2)[2]
        if body.startswith("begin "):
            identity = " ".join(body.split()[2:4])
            body = f"begin v=4 {identity} ms={duration_ms} flags=0"
            number = 0
        if body.startswith(("freshP ", "freshR ")):
            n = duration_ms // 10 - 1
            body = body.split()[0] + f" n={n} us=10000,10000,10000 bins=0,0,{n},0,0,0"
        if body.startswith("critical sample "):
            body = f"critical sample n={duration_ms // 5} us=4,4,6"
        if body.startswith("updates "):
            # The synthetic 400-pulse train starts 1 s after origin and wraps once.
            for entry in window(identity, False, origin=2**32-6000001, first=(duration_ms * 1000 - 6500001) % 2**32,
                                ambient=not identity.endswith("generation=2")):
                rows.append(f"[Perf] {number} {entry}")
                number += 1
        rows.append(f"[Perf] {number} {body}")
        number += 1
    return ("\n".join(rows) + "\n").encode()


def shutdown_log(ids, *, spike=False, passive=False):
    raw = diagnostic_log(ids, passive=passive)
    rows = []
    for line in raw.splitlines():
        if not line.startswith("[Perf] "):
            rows.append(line)
            continue
        _, _, body = line.split(" ", 2)
        if body.startswith("begin "):
            identity = " ".join(body.split()[2:4])
            body = f"begin v=4 {identity} ms=1600 flags=0"
            failed = spike and identity == f"id={ids[2]} generation=3"
            number = 0
        if body.startswith(("freshP ", "freshR ")):
            body = body.split()[0]
            if failed and body == "freshP":
                body += " n=158 us=10000,10063,19992 bins=0,0,156,2,0,0"
            else:
                body += " n=159 us=10000,10000,10000 bins=0,0,159,0,0,0"
        if body.startswith("critical sample "):
            body = "critical sample n=320 us=4,4,6"
        if body.startswith("export "):
            ms = [800, 900, 990][int(body.split()[1])]
            n = ms // 10 - 1
            body = re.sub(r"ms=\d+ n=\d+,\d+ gap_us=3,3", f"ms={ms} n={n},{n} gap_us=10000,10000", body)
        if body.startswith("peak "):
            body = re.sub(r"start_us=(\d+)", lambda m: f"start_us={pulse_stamp(int(m[1]))}", body)
        if failed and body.startswith("port=0 "):
            body = body.replace("rejects=0", "rejects=1")
        if body.startswith("updates "):
            for entry in window(identity, failed):
                rows.append(f"[Perf] {number} {entry}")
                number += 1
        rows.append(f"[Perf] {number} {body}")
        number += 1
        if failed and body.startswith("port=1 "):
            rows.append(f"[Perf] {number} reject {identity} port=0 reason=3 ms=1110 timer_us=10000 "
                        "raw=2287,2022 select=0 hal=0,0 active=0 starts=" + ("0,0" if passive else "10,10"))
            number += 1
    return ("\n".join(rows) + "\n").encode()
