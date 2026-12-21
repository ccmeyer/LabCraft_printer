"""Synthetic evidence for two independent C01 and C02 rehearsals. No hardware."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from uuid import uuid4

from tools import pressure_cadence_report as cadence, run_selftest as uart
from tools.qualification import production_service as service
from tools.qualification.hil import qualification as q
from tools.qualification.hil.batch import digest, RELEASE
from tests.test_run_selftest_trace import _selftest_result_trace
from .hil_batch import service_event
from .powered_pair import collect, inventory
from .pressure_log import diagnostic_log

# Byte-for-byte routed startup messages from the LC-001 HIL-8E.7 C02 recording.
C02_DIAGNOSTICS = (
    b"LC-DIAG [Home 3] lim pin=2048 activeHigh=1 initial_raw=released initial_stable=released stable_cycles=0 timebase=1\n"
    b"LC-DIAG [Home 4] lim pin=4096 activeHigh=1 initial_raw=released initial_stable=released stable_cycles=0 timebase=1\n"
    b"LC-DIAG [PReg] START port=1 handle=0x20014778\n"
    b"LC-DIAG [PReg] START port=0 handle=0x20013650\n"
)


def _safe(role, run, boot):
    # The actual SAFE collector exchanges frames with a private in-memory peer.
    with TemporaryDirectory(prefix="hil-diagnostic-") as folder:
        raw, _ = collect(Path(folder), role, boot, run, 1, lambda: None,
                         stamp=q.STAMP if role != "release" else q.batch_evidence.RELEASE_STAMP)
        return raw


def _trace(run):
    for kind, fmt, stream in (
        (uart.TRACE_KIND_SAMPLES, uart.TRACE_FORMAT_SAMPLE_V1,
         b"".join(struct.pack("<H18x", i) for i in range(9))),
        (uart.TRACE_KIND_EVENTS, uart.TRACE_FORMAT_EVENT_V1,
         b"".join(struct.pack("<H6x", i) for i in range(11))),
    ):
        chunks = [stream[i:i + 80] for i in range(0, len(stream), 80)]
        for i, chunk in enumerate(chunks):
            frame = _selftest_result_trace(uart, 2104, cadence.TRACE_NAME, kind, fmt, i, len(chunks), chunk, run)
            yield frame[2:-2].hex()


def _pressure(run, boot, probe):
    def row(number, name, **metrics):
        return {"test_id": number, "name": name, "pass": True, "metrics": metrics}

    meta = inventory(run, boot, q.STAMP)["results"]
    rows = [next(r for r in meta if r["test_id"] == n) for n in (1006, 1041)]
    rows[0]["metrics"].update(attended_2104=1, trace_2104=1, timer_2104=1, pr_qual=1,
                               motion_2002=0, service_2019=1)
    if probe:
        rows.append(row(2149, "pressure_session_probe", selector=2149, actuated=0))
    else:
        rows.append(row(2148, "pressure_home", channels=2, home_ms=1120, trace_ch=1,
                        p_pos=1200, p_seek=1400, p_rel=400, p_ms=175, p_end=100,
                        r_pos=1100, r_seek=1250, r_rel=800, r_ms=302, r_end=100))
        rows.append(row(2104, cadence.TRACE_NAME[:32], idle=1, count=20, complete=1, limit="none",
                        p_setup=1380, r_setup=730, pm=5, p1=18, p5=75, rm=7, r1=19, r5=38, sc=9, ec=11))
        # Match the existing independent recorder fixture, including the microsecond wrap.
        for i in range(20):
            due = 25 * i
            rows.append(row(2150 + i, "queued_pulse", ch=i % 2, due=due, first=due, age=3, valid=1,
                            start=due + 14, start_age=5, fresh=1, mask=3, pos=2100 + 100 * i, vent=0,
                            start_us=(25000 * i - 12000) % 2**32, done=1, other_ms=2, reg_ms=12,
                            stale_ms=0, mixed_ms=0))
    details = {key: dict(run_id=run) for key in ("hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done")}
    details["selftest_start_ack"].update(transport_mode="queue_ack", reason="ok", ack_result="accepted",
                                         seq32=1, observed_seq32=1)
    details["goodbye_done"].update(observed_seq32=run)
    return dict(profile="SAFE" if probe else "FULL", aborted=False, results=rows, run_id=run,
                summary=dict(total=len(rows), passed=len(rows), failed=0),
                host_checks=[{"name": k, "pass": True, "details": v} for k, v in details.items()],
                trace_frames_hex=[] if probe else list(_trace(run)))


def installation(bound):
    block = bytes.fromhex("efaa1055efaa1055ff7f0080ff7f0080")
    target = "synthetic LC-001 USB 3-1"
    option = dict(samples=[block.hex()] * 2, sha256=sha256(block).hexdigest(), wdg_sw=1,
                  binding=digest([bound, "before install", target]))
    return dict(authorization=digest(bound), previous=RELEASE[1], target=target,
                reader_ready=True, exclusive=True, option=option)


def observe(bound, entry, work, runs):
    data = diagnostic_log(runs, passive="cases" in work).replace("begin v=2", "begin v=3")
    data = data.replace("ms=100 flags=0", "ms=12000 flags=0")
    diagnostics = "" if "cases" in work else C02_DIAGNOSTICS.decode("ascii")
    return dict(log=data, closed=True, drain_ms=1100, elapsed_ms=98000, diagnostics=diagnostics,
                binding=q.reader_binding(bound, entry, work, data.encode("ascii"), diagnostics.encode("ascii")))


def restore(bound, run, boot):
    return dict(authorization=digest(bound), readback=RELEASE[1], safe=_safe("release", run, boot),
                independent_status=dict(access="released", protected="unchanged", processes=0, image=RELEASE[1]))


def _exercise(trial, bound, baseline, runs, boot):
    q.authorize_step(bound, trial, "option reads")
    trial["installation"] = installation(bound)
    q.authorize_step(bound, trial, "install")
    trial["installation"]["readback"] = q.IMAGE
    q.authorize_step(bound, trial, "SAFE")
    trial["entry"] = _safe("entry", runs[0], boot)
    entry = q.check_entry(trial["entry"], baseline, runs[0])
    work = trial["work"] = {}
    if bound["plan"]["stage"] == "C01":
        work["cases"] = []
        for case, run in zip(service.CASES, runs[1:-1], strict=True):
            q.authorize_step(bound, trial, service.EXPECTED[case][0])
            event = service_event(case, run)
            work["cases"].append(event)
            q.check_service(event, run)
            check = service.validate_case(case, event["raw"], event["exit_code"])
            if case == "ambient-pressure":
                q.check_ambient(check["details"])
        q.authorize_step(bound, trial, "SAFE")
        work["witness"] = _safe("closing", runs[-1], boot)
    else:
        q.authorize_step(bound, trial, "2149 SAFE")
        work["probe"] = _pressure(runs[1], boot, True)
        q.check_pressure(work["probe"], entry, runs[1], probe=True)
        work["confirmed"] = digest([entry, work["probe"], runs[2], "one 2149 FULL"])
        q.authorize_step(bound, trial, "2149 FULL")
        work["train"] = _pressure(runs[2], boot, False)
    trial["reader"] = observe(bound, entry, work, runs)


def simulate(folder):
    raw = _safe("release", 900, 50)
    doc = dict(source=q.SOURCE, plan=q.preview(), campaign=str(uuid4()), baseline=raw, trials=[])
    previous = None
    for i in range(2):
        bound = q.binding(doc["campaign"], i, raw, previous)
        baseline = q.released(raw)
        runs = q.run_ids(bound)
        boot = baseline["boot"] + 1
        trial = dict(authorization=deepcopy(bound), operations=[])
        doc["trials"].append(trial)
        try:
            _exercise(trial, bound, baseline, runs[:-1], boot)
        except Exception as exc:
            trial["stop"] = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                trial["restoration"] = restore(bound, runs[-1], boot + 1)
            except Exception as exc:
                trial["recovery_stop"] = f"{type(exc).__name__}: {exc}"
        previous = q.assess(bound, trial, baseline)
        if previous["status"] != "passed":
            break
        raw = trial["restoration"]["safe"]
    with (folder / "qualification.json").open("x", encoding="utf8") as stream:
        json.dump(doc, stream, allow_nan=False, sort_keys=True)
    return q.replay(folder)
