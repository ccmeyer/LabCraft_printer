"""Optional diagnostics over the real application control path and memory-only UART."""
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as fw
from test_pickup_transport import pickup, rig, launch, rack_app, machine
from tools.qualification.hil.water96_diagnostics import IMAGE, M56_IMAGE, SessionExport


@pytest.fixture
def session(pickup):
    t = pickup
    t.events = []
    t.b._transport_capabilities |= 1 << 6
    t.b._telemetry_capture = SimpleNamespace(
        record=lambda kind, fields: t.events.append((kind, fields)),
        session_export=SessionExport(image=M56_IMAGE), diagnostics_expired=lambda: t.revoked,
    )
    return t


@pytest.mark.parametrize("options,code,value,mode", [
    ({}, 0x70, 1, "full"), (dict(full=False), 0x70, 0, "light"), (dict(reset=True), 0x71, 0, "reset"),
])
def test_wire_and_ack(session, options, code, value, mode):
    t = session
    b = t.b
    seq = b._next_ctl_seq32
    assert seq >= 0x80000000
    assert b.request_diagnostics("held", **options), (t.events, b.rack_idle_blocker())
    assert t.s.writes[-1] == fw.build_frame(code, seq, p1=b._regulator_session, p2=value)
    assert t.events == [("diagnostic_request", dict(epoch=b._transport_epoch, sequence=seq, stage="held", mode=mode))]
    b._on_any_ack(dict(ack_cmd=0x72, seq32=seq+1, ack_result="accepted"))
    assert len(t.events) == 1
    assert not b.request_diagnostics("held")
    payload = (bytes([0x72, seq & 255, fw.ACK_TLV_SEQ32, 4]) + seq.to_bytes(4, "little")
               + bytes([fw.ACK_TLV_RESULT, 1, fw.ACK_RESULT_ACCEPTED]))
    for malformed in (payload[:-1], payload + payload[-3:], payload[:1] + bytes([(seq+1) & 255]) + payload[2:]):
        assert fw.SerialReader._parse_ack(malformed) is None
    b._on_any_ack(fw.SerialReader._parse_ack(payload))
    assert t.events[-1] == ("diagnostic_ack", dict(epoch=b._transport_epoch, sequence=seq, result="accepted"))
    assert not b._pending_acks and not b.command_queue.queue and not b._pickup_guard.failure
    with pytest.raises(ValueError):
        b._write_frame(t.s.writes[-1])


@pytest.mark.parametrize("reason", ["old", "image", "expired", "busy", "disconnect"])
def test_refused_before_write(session, reason):
    t = session
    b = t.b
    if reason == "old":
        b._transport_capabilities &= ~(1 << 6)
    elif reason == "image":
        b._telemetry_capture.session_export.image = IMAGE
    elif reason == "expired":
        t.revoked = True
    elif reason == "busy":
        b._idle_dispense_frontier = None
    else:
        b._disconnect_in_progress = True
    before = len(t.s.writes)
    seq = b._next_ctl_seq32
    assert not b.request_diagnostics("printed")
    if reason == "busy":
        assert t.events[-1][1]["result"] == "unavailable"
    else:
        assert b._next_ctl_seq32 == seq
    assert len(t.s.writes) == before and not b._pickup_guard.failure


@pytest.mark.parametrize("result", ["busy", "timeout", "unavailable"])
def test_no_retry_or_late_ack(session, result):
    t = session
    b = t.b
    assert b.request_diagnostics("printed")
    before = len(t.s.writes)
    pending = b._diagnostic_pending
    ack = dict(ack_cmd=0x72, seq32=pending[1], ack_result="busy")
    if result == "busy":
        b._on_any_ack(ack)
    elif result == "unavailable":
        b._invalidate_regulator_session()
    b._finish_diagnostic(pending, "timeout")
    b._on_any_ack(dict(ack, ack_result="accepted"))
    assert len(t.events) == 2 and t.events[-1][1]["result"] == result
    assert len(t.s.writes) == before and not b._transport_fault_report and not b._pickup_guard.failure


@pytest.mark.parametrize("image", [IMAGE, M56_IMAGE])
def test_stage_hook(qapp, tmp_path, monkeypatch, image):
    from PySide6.QtCore import QObject, Signal
    from tools import operator_print
    from tools.qualification.hil import water96_design, water96_pickup

    class App(QObject):
        aboutToQuit = Signal()

    def owner():
        return False

    owner.trace_path = tmp_path / "water96.jsonl"
    owner.telemetry_session, owner.telemetry_image = "alpha", image
    owner.calibration = False
    owner.dispatch_guard = lambda app: owner
    owner.record_pickup = lambda *args, **kwargs: None
    requests = []
    board = SimpleNamespace(restrict_to_pickup=lambda *a, **k: None, pickup_evidence=lambda: {"failure": None},
                            request_diagnostics=lambda stage, **kwargs: requests.append(stage))
    components = SimpleNamespace(machine=board, view=None)
    monkeypatch.setattr(water96_design, "install_water96", lambda view: None)

    def install(app, components, setup, stop, record, **kwargs):
        for stage in ("homed", "prepared", "pickup_requested", "held", "returned", "complete"):
            record(stage)

    monkeypatch.setattr(water96_pickup, "install_pickup", install)
    app = App()
    operator_print.watch_app_session(app, components, owner)
    app.aboutToQuit.emit()
    assert requests == (["homed", "prepared", "held", "returned"] if image == M56_IMAGE else [])


def test_diagnostic_line_does_not_end_perf_drain(qapp):
    diagnostic = b"[Diag] 0 begin id=23\r\n"
    perf = b"[Perf] 1 end id=23 generation=2 flags=0\r\n"
    lines = iter([diagnostic, perf])
    events = []
    port = SimpleNamespace(is_open=True, read_until=lambda **kwargs: next(lines))
    reader = fw.LogReader(log_port="fake", serial_factory=lambda *args, **kw: port)
    export = reader.session_export = SessionExport(image=M56_IMAGE, record=lambda *args: events.append(args))
    export.goodbye = True
    reader.request_stop()
    reader.run()
    assert export.finished and export.stopped and export.data == perf
    assert events == [("diagnostic_line", dict(image=M56_IMAGE, device=None, vid_pid=None,
                                               text=diagnostic.decode("ascii")))]


def test_connected_intervals_on_app_machine(pickup, tmp_path):
    from test_diagnostic_snapshots import RUN, PORT, snapshot
    from tools.qualification.hil.telemetry_capture import attach_telemetry
    from tools.qualification.hil.telemetry_report import summarize

    board = pickup.b
    path = tmp_path / "connected.jsonl"
    capture = attach_telemetry(board, path, "connected", image=M56_IMAGE, expired=lambda: False)
    board._transport_capabilities |= fw.TRANSPORT_CAP_DIAGNOSTICS
    capture.session_export.opened(PORT)
    epoch, owner = board._transport_epoch, board._regulator_session
    before = len(pickup.s.writes)
    try:
        capture.record("hello", dict(epoch=epoch, hello_seq=RUN, regulator_session=owner))
        capture.record("hello_ack", dict(epoch=epoch, hello_seq=RUN))
        for count, mode in enumerate(("light", "reset", "full"), 1):
            seq = board._next_ctl_seq32
            assert capture.checkpoint(mode, full=mode == "full", reset=mode == "reset")
            assert capture.checkpoint_pending()
            board._on_any_ack(dict(ack_cmd=fw.DIAGNOSTICS_ACK, seq32=seq, ack_result="accepted"))
            if mode == "reset":
                origin = seq
            for line in snapshot(seq, count, mode=mode, origin=0 if count == 1 else origin,
                                 start=0 if count == 1 else 2):
                capture.session_export.feed(line)
            assert not capture.checkpoint_pending()
            assert board._regulator_session == owner and board._transport_epoch == epoch
        assert [frame[2] for frame in pickup.s.writes[before:]] == [0x70, 0x71, 0x70]
        board._transport_capabilities &= ~fw.TRANSPORT_CAP_DIAGNOSTICS
        assert not capture.checkpoint("unsupported")
    finally:
        assert capture.close()
    result = summarize(path, session="connected")
    assert result["diagnostics"]["issues"] == ["skipped unsupported"]
    assert result["diagnostics"]["stages"][-1]["window"]["starts"] == [1, 1]
    assert result["mcu"]["coverage"] == "unavailable"
