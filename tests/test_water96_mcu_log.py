"""Use the app's actual debug reader with a deterministic serial peer."""
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as machine
from tools.qualification.hil.water96_diagnostics import MAX_EXPORT, SessionExport


def test_debug_reader_finishes_after_bye_done_on_the_same_port(qapp):
    calls = []
    lines = iter([b"[Perf] 0 begin v=5 id=23 generation=2 ms=1 flags=0\r\n",
                  b"[Perf] 1 end id=23 generation=2 flags=0\r\n"])

    def read(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            reader.request_stop()
        return next(lines)

    ser = SimpleNamespace(is_open=True, read_until=read)
    reader = machine.LogReader(log_port="fake", serial_factory=lambda *a, **k: ser)
    reader.session_export = SessionExport()
    reader.session_export.goodbye = True
    reader.run()
    assert len(calls) == 2
    assert reader.session_export.finished and reader.session_export.stopped
    assert reader.session_export.snapshot()["text"].count("\r\n") == 2


@pytest.mark.parametrize("ack,drain", [(None, False), (42, True), (99, False)])
def test_grace_only_after_matching_done(qapp, test_profile, tmp_path, ack, drain):
    board = machine.Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    board._goodbye_seq32 = 42
    board.log_reader = SimpleNamespace(session_export=SessionExport())
    closed = []
    board.disconnect_handler = lambda: closed.append(True)
    board._on_goodbye_done(None if ack is None else dict(ack_cmd=machine.BYE_DONE, seq32=ack))
    assert board.log_reader.session_export.goodbye is drain
    assert closed == [True]


def test_stalled_debug_export_yields_to_reader_shutdown(qapp, monkeypatch):
    now = [5.]
    monkeypatch.setattr(machine, "time", SimpleNamespace(monotonic=lambda: now[0]))
    def read(**kwargs):
        reader.request_stop()
        now[0] += .25
        assert now[0] <= 6.
        return b""
    reader = machine.LogReader(log_port="fake", serial_factory=lambda *a, **k:
                               SimpleNamespace(is_open=True, read_until=read))
    reader.session_export = SessionExport()
    reader.session_export.goodbye = True
    reader.run()
    assert now == [6.] and reader.session_export.stopped
    assert not reader.session_export.finished


@pytest.mark.parametrize("raw", [b"[Perf] 0 bad\xff\n", b"[Perf] 0 partial", b"[Perf] " + b"x" * MAX_EXPORT])
def test_bad_bytes_never_turn_into_valid_ui_text(raw):
    capture = SessionExport()
    capture.feed(raw)
    assert capture.issue and not capture.data
