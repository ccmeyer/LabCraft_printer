"""Read-only qualification inputs from private UART peers and labelled recorder fixtures."""
import base64
from copy import deepcopy
import json

from tools import hil_pilot_contract as contract, pressure_cadence_report as cadence
from tools.qualification import production_service as service
from tools.qualification.hil import candidate, powered, simulation
from tools.qualification.hil.batch import digest
from . import diagnostic_qualification as diagnostic
from .hil_batch import service_event
from .powered_pair import inventory
from .pressure_exit import capture, terminal
from .pressure_shutdown import pulse_stamp


def _diagnostics(case):
    p, r, start_r, start_p = diagnostic.C02_DIAGNOSTICS.splitlines(keepends=True)
    if case == "C01":
        return b""
    if case == "C02":
        return diagnostic.C02_DIAGNOSTICS
    if case == "D01+D02":
        return b"".join([p, r, r, p, start_p, start_r, start_p, start_r])
    lines = [p, r, start_p, start_r]
    if case == "C03":
        lines.extend([start_p, start_r])
    if case in ("C03", "D03"):
        lines.extend([r, start_r, b"LC-DIAG [PReg] Vacuum mode active target=764 prep=20000\n",
                      start_r, b"LC-DIAG [PReg] Vacuum mode exited restore=2075\n"])
    return b"".join(lines)


def _simulate(case, folder):
    if case.startswith("D"):
        simulation.simulate_dry(case, folder)
        return json.loads((folder / "dry.json").read_bytes())["events"]
    events = simulation.run_peer(candidate._trial(case).plan, folder)
    if case == "C04":
        return model_sustained(events)
    return model_startup_reset(events)


def model_sustained(events):
    """Give the instant UART peer a 13 s simulated 200-pair dispense."""
    first = next(i for i, e in enumerate(events) if e["case"] == "dispense" and e.get("drop_total") == 75)
    pressure = events[first]
    position = next(e for e in events[first:] if "P" in e)
    frames = []
    seq = pressure["Current_command"]
    for pair in range(1, 200):
        frame = dict(pressure if pair % 2 else position, at_ns=pressure["at_ns"] + pair * 65_000_000,
                     Last_retired=seq-1, Last_completed=seq-1)
        if "drop_total" in frame:
            frame.update(drop_total=pair, drop_remain=200-pair)
        frames.append(frame)
    for e in events[first+1:]:
        e["at_ns"] += 13_000_000_000
    events[first:first+1] = frames
    return reindex(events)


def model_startup_reset(events):
    # The legacy peer retires C03 instantly. Model both status halves during
    # the monitored reset, preserving the writer's actual command order.
    first = next(i for i, e in enumerate(events) if e["case"] == "restore" and e["kind"] == "status")
    frames = []
    for i in range(40):
        for j, row in enumerate(events[first:first+2]):
            frame = deepcopy(row)
            frame.update(at_ns=events[first]["at_ns"] + (25 + 40*i + j) * 10**6,
                         Last_retired=12, Last_completed=12)
            if "cmd_depth" in frame:
                frame.update(Tar_refuel=1638, Pressure_R=1638)
            else:
                frame.update(refuel_active=0, R=max(500, 20000 - i * 1700))
            frames.append(frame)
    for e in events[first:]:
        e["at_ns"] += 1600 * 10**6
    events[first:first] = frames
    return reindex(events)


def reindex(events):
    rx = 0
    for e in events:
        if not e["kind"].startswith("tx"):
            rx += 1
            if "rx" in e:
                e["rx"] = rx
    return events


def _baseline():
    raw = powered.sealed(inventory(900, 74, contract.INHIBITED_RELEASE_STAMP))
    state = powered.sealed(dict(role="released", source_commit=contract.INHIBITED_TAG_COMMIT,
                                artifact_sha256=contract.INHIBITED_RELEASE, safe_evidence_sha256=raw["sha256"]))
    return dict(sha256=state["sha256"], evidence=dict(state=state["raw"], safe=raw["raw"]))


def _safe(role, run):
    raw = diagnostic._safe(role, run, 75)
    build, = [r for r in raw["results"] if r["test_id"] == 1006]
    build["metrics"]["build_epoch"] = candidate.v5.BUILD[1]
    return powered.sealed(raw)


def observations(case, folder, *, spike=False):
    baseline = _baseline()
    ids = list(range(1, 7)) if case == "C01" else [11, 23, 12]
    item = dict(entry=_safe("entry", ids[0]), started=1, drain_s=1.2)
    if case != "C02":
        item.update(witness=_safe("closing", ids[-1]))
    if case == "C01":
        work = dict(cases=[service_event(name, run) for name, run in zip(service.CASES, ids[1:-1], strict=True)])
    elif case == "C02":
        entry = candidate.proof.verify_entry(item, powered.safe_policy(candidate.v5.BUILD[1]),
                                             candidate.proof.verify_baseline(baseline["evidence"], baseline["sha256"]), None)
        probe, train = (diagnostic._pressure(run, 75, run == 23) for run in ids[1:])
        for raw in (probe, train):
            raw["results"][0]["metrics"]["build_epoch"] = candidate.v5.BUILD[1]
        for row in train["results"][4:]:
            m = row["metrics"]
            m["start_us"] = pulse_stamp(m["start_us"])
        work = dict(probe=probe, train=train, confirmed=digest([entry, probe, ids[-1], "one 2149 FULL"]),
                    trace_sha256=candidate.sha256(cadence.trace_bytes(cadence.decode_export(train))).hexdigest())
    else:
        events = _simulate(case, folder)
        # There is no physical 500 ms vent wait on the private peer.
        events[-1]["at_ns"] += 550_000_000
        work = dict(events=events)
        ids[1] = events[0]["seq"]

    log = (capture(case, spike=spike, ids=ids) if case in ("C01", "C02")
           else app_capture(case, events, ids))
    item["observer"] = dict(started=0, ready=0.1, closed=400, pid=123,
                            holder=dict(adapter=log.splitlines()[0].decode(), sole_reader=123),
                            log=base64.b64encode(log).decode(), diagnostics=base64.b64encode(_diagnostics(case)).decode())
    return dict(case=case, item=item, baseline=baseline, work=work)


def app_capture(case, events, ids, *, boot=75):
    bye, = [e for e in events if e["kind"] == "tx_GOODBYE"]
    duration_ms = ((bye["at_ns"] - events[0]["at_ns"]) // 10_000_000 + 52) * 10
    sent = [sum(e["kind"] == "status" and field in e for e in events) for field in ("cmd_depth", "P")]

    def emit(identity, name):
        tx, = [e for e in events if e["kind"] == "tx" and e["command"][0] == "REFUEL_VACUUM_EXIT"]
        request = (tx["at_ns"] - events[0]["at_ns"]) // 10**6
        if name == "D03":
            # The dialog peer takes 540 ms to approach and 2 s to move.
            yield (f"request {identity} session={events[0]['session']} seq=9 ms={request} fence=0 "
                   "prior=764 saved=2075 continuity=3 rejects=2")
            for i, serial in enumerate((53, 54, 55, 356)):
                yield (f"read {identity} slot={i} serial={serial} ms={10*serial-1},{10*serial} raw=1638 "
                       f"vacuum={int(i < 2)} reason=0")
            yield f"reset {identity} switch=540 handoff=54 open=555 high=1 arm=560 from=20000 rate=40000 timeout=4488"
            yield (f"settle {identity} observed=2550 target=500 end=500 edges=19500,19500 reason=0 close=2560 "
                   "fence=256 low=1 waits=50 ticks=1000 ok=1")
            yield (f"outcome {identity} stage=9 stop=0 fault=0 interrupted_travel=0 finished=1 "
                   "decision=3560 latest=356 restored=2075 retired=1")
            return
        for line in terminal(identity, name):
            yield line.replace("session=101 ", f"session={events[0]['session']} ").replace("ms=60500 ", f"ms={request} ")

    return capture(case, emit=emit, ids=ids, sent=sent, duration_ms=duration_ms, boot=boot)
