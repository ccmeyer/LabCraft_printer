"""Synthetic connected checkpoints. No controller, UART, images or timing assumptions."""
from types import SimpleNamespace

import pytest

from test_telemetry_report import _row, _trace
from test_water96_diagnostics import recording
from tools.pressure_performance_log import INTERVALS, TASKS
from tools.qualification.hil import diagnostic_snapshots as diag
from tools.qualification.hil.telemetry_capture import attach_telemetry
from tools.qualification.hil.telemetry_report import summarize


RUN = 0x80000000
PORT = SimpleNamespace(system_device="/dev/ttyUSB1", vid_pid="10c4:ea60")


def snapshot(seq, count=1, *, mode="full", origin=0, start=0, spare=120, trains=1, elapsed=None):
    tasks = sorted(TASKS) if mode == "full" else []
    lines = [
        f"begin v=1 id={RUN} generation=2 boot=75 mode={mode} ms={count*100 if elapsed is None else elapsed} "
        f"window={origin} since={start*100} flags=0",
        f"memory heap=15000 minimum=14000 tasks={len(tasks)} copy_us=2 scan_us={5 if tasks else 0}",
    ]
    pair = f"{count},{count-start}"
    sent = f"{min(6,count)},{min(6,count)-min(6,start)}"
    lines.extend(f"port={i} starts={pair} sent={sent} rejects=0,0 holds=0,0,0,0,0,0,0" for i in range(2))
    for k in INTERVALS:
        def n(v):
            if k.startswith("loop"):
                return min(1, v)
            if k in ("statusTx", "statusGap"):
                return max(0, 2 * min(6, v) - int(k == "statusGap"))
            if k.startswith("pulse"):
                return max(0, v-trains)
            if k in ("dispatch", "ackwait"):
                return min(v, 99)
            return 2*v-trains if k == "phase" and v else v
        high = {"phase": 25000, "pulseP": 50000, "pulseR": 50000}.get(k, 3)
        lines.append(f"{k} n={n(count)},{n(count)-n(start)} max_us={high if n(count) else 0}")
    lines.extend(f"stack {name} words={spare}" for name in tasks)
    lines.append("end line_us=7 elapsed_ms=244")
    return [f"[Diag] {seq} {i} {line}\r\n".encode() for i, line in enumerate(lines)]


def checkpoint(stage, seq, *, ack="accepted", **options):
    rows = [_row("diagnostic_request", 3, epoch=2, sequence=seq, stage=stage, mode=options.get("mode", "full"))]
    export = diag.SessionExport(image=diag.M56_IMAGE, record=lambda k, fields: rows.append(_row(k, 3, **fields)))
    export.opened(PORT)
    if ack == "accepted":
        for line in snapshot(seq, **options):
            export.feed(line)
    rows.append(_row("diagnostic_ack", 3, epoch=2, sequence=seq, result=ack))
    return rows


def replay(tmp_path, events, *, interrupted=False):
    rows, receipt = recording([10])
    receipt["stages"][0].update(artifact_sha256=diag.M56_IMAGE, live_build_stamp=diag.M56_STAMP)
    rows[-2]["image"] = diag.M56_IMAGE
    path = tmp_path / ("trace.partial" if interrupted else "trace.jsonl")
    _trace(path, rows[:3] + events + ([] if interrupted else rows[3:]))
    return summarize(path, session="alpha", roundtrip=receipt)


def test_before_after_and_reset_leave_session_totals_intact(tmp_path):
    events = checkpoint("homed", RUN+1)
    events += checkpoint("held", RUN+2, mode="reset", count=2, origin=RUN+2, start=2)
    events += checkpoint("printed", RUN+3, count=5, origin=RUN+2, start=2, spare=10)
    result = replay(tmp_path, events)
    assert result["coverage"] == result["mcu"]["coverage"] == "complete"
    report = result["diagnostics"]
    assert report["coverage"] == "complete", report
    first, reset, last = report["stages"]
    assert first["starts"] == [1, 1] and reset["window"]["starts"] == [0, 0]
    assert last["starts"] == [5, 5] and last["window"]["starts"] == [3, 3]
    assert last["change"]["since"] == "held" and last["change"]["starts"] == [3, 3]
    assert last["change"]["stack_words"]["Orch"] == -110
    assert last["review"] and last["overhead"]["copy_us"] == 2
    assert last["timing_max_us"]["dispatch"] == 3
    assert result["mcu"]["measured"]["starts"] == [10, 10]


@pytest.mark.parametrize("fault", ["truncated", "duplicate", "reader", "boot", "epoch", "lost_ack", "flags",
                                   "timeout", "busy", "missing", "malformed", "window", "clock", "shutdown"])
def test_bad_snapshot_only_affects_diagnostics(tmp_path, fault):
    events = checkpoint("home", RUN+1, ack=fault if fault in ("busy","timeout") else "accepted")
    if fault == "truncated":
        events.pop(-2)
    elif fault == "duplicate":
        events.insert(2, events[1])
    elif fault == "reader":
        events[1]["device"] = "/dev/ttyUSB2"
    elif fault == "epoch":
        events[-1]["epoch"] = 9
    elif fault == "lost_ack":
        events.pop()
    elif fault == "malformed":
        events[1]["text"] = None
    elif fault == "missing":
        events = [events[0], events[-1]]
    elif fault == "shutdown":
        events = checkpoint("home", RUN+1, count=11)
    elif fault not in ("timeout", "busy"):
        old, new = dict(boot=("boot=75","boot=77"), flags=("flags=0","flags=4"),
                        window=("window=0", "window=7"), clock=("ms=100", "ms=-1"))[fault]
        events[1]["text"] = events[1]["text"].replace(old, new)
    result = replay(tmp_path, events)
    assert result["coverage"] == result["mcu"]["coverage"] == "complete"
    assert result["diagnostics"]["coverage"] != "complete"
    assert result["diagnostics"]["issues"]


def test_complete_light_checkpoint_survives_interrupted_trace(tmp_path):
    result = replay(tmp_path, checkpoint("pressure", RUN+1, mode="light"), interrupted=True)
    assert result["coverage"] == "partial" and result["mcu"]["coverage"] == "unavailable"
    assert result["diagnostics"]["coverage"] == "partial"
    row, = result["diagnostics"]["stages"]
    assert row["starts"] == [1, 1] and row["stack_words"] == {}


@pytest.mark.parametrize("lost", ["end", "ack"])
def test_interrupted_reset_preserves_later_totals(tmp_path, lost):
    events = checkpoint("first", RUN+1, mode="reset", origin=RUN+1, start=1)
    events.pop(-2 if lost == "end" else -1)
    events += checkpoint("next", RUN+2, mode="light", origin=RUN+1, count=3, start=1)
    events += checkpoint("again", RUN+3, mode="reset", origin=RUN+3, count=4, start=4)
    events += checkpoint("last", RUN+4, origin=RUN+3, count=5, start=4)
    report = replay(tmp_path, events)["diagnostics"]
    assert report["coverage"] == "partial" and "unverified_reset" in report["issues"]
    first, later, reset, last = report["stages"]
    assert first["issue"] and later["starts"] == [3,3]
    assert later["window"]["issue"] == "unverified_reset" and "starts" not in later["window"]
    assert reset["window"]["starts"] == [0, 0] and last["window"]["starts"] == [1, 1]


@pytest.mark.parametrize("order", ["ack_first", "log_first", "lost", "busy"])
def test_parked_shutdown_allows_bounded_uart_drain(tmp_path, monkeypatch, order):
    from tools.qualification.hil import telemetry_capture, water96_pickup

    now = [5.]
    monkeypatch.setattr(telemetry_capture, "time", SimpleNamespace(
        monotonic=lambda: now[0], monotonic_ns=lambda: int(now[0]*1e9)))
    board = SimpleNamespace()
    events = []
    writer = attach_telemetry(board, tmp_path / "idle.jsonl", "idle")
    session = SimpleNamespace(machine=board, advancing=False, check=lambda: events.append("check"))
    session._diagnostics_pending = lambda: water96_pickup._Pickup._diagnostics_pending(session)

    def steps():
        events.append("disconnect")
        yield

    session.steps = steps()
    seq = RUN+1
    ack = dict(sequence=seq, result="busy" if order == "busy" else "accepted")
    try:
        writer.record("diagnostic_request", dict(sequence=seq))
        if order in ("ack_first", "busy"):
            writer.record("diagnostic_ack", ack)
        now[0] += .1
        water96_pickup._Pickup.tick(session)
        if order == "busy":
            assert events == ["check", "disconnect"]
            return
        assert events == ["check"]
        now[0] += .2
        for line in snapshot(seq):
            writer.record("diagnostic_line", dict(text=line.decode()))
        if order != "ack_first":
            water96_pickup._Pickup.tick(session)
            assert events == ["check", "check"]
            if order == "log_first":
                writer.record("diagnostic_ack", ack)
            else:
                now[0] += .5
        water96_pickup._Pickup.tick(session)
        assert events[-2:] == ["check", "disconnect"]
    finally:
        assert writer.close()


def test_shared_non_water_session_and_absent_authority(tmp_path):
    path = tmp_path / "dry.jsonl"
    board = SimpleNamespace()
    events = []
    board.request_diagnostics = lambda stage, **options: events.append(stage) or True
    writer = attach_telemetry(board, path, "dry", image=diag.M56_IMAGE, expired=lambda: False)
    try:
        assert writer.checkpoint("idle")
        assert writer.record("hello", dict(epoch=2, hello_seq=RUN, regulator_session=5))
        assert writer.record("hello_ack", dict(epoch=2, hello_seq=RUN))
        for event in checkpoint("idle", RUN+1):
            assert writer.record(event["kind"], {k:v for k,v in event.items() if k not in ("kind","t_ns")})
    finally:
        assert writer.close()
    observed = summarize(path, session="dry")["diagnostics"]
    assert observed["stages"][0]["stage"] == "idle" and not observed["physical_qualification"]
    assert not writer.checkpoint("closed")
    other = attach_telemetry(board, tmp_path / "plain.jsonl", "plain", image=diag.M56_IMAGE)
    try:
        assert not other.checkpoint("unauthorized")
    finally:
        assert other.close()
    assert events == ["idle"]
