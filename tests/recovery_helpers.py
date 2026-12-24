"""Real Qt recovery controls and production framing on a memory-only serial port."""
import struct
from functools import partial

import pytest

import ApplicationComposition as composition
import Machine_FreeRTOS as mfr
from hardware.profile import CURRENT_PROFILE
from test_recovery_reader_boundaries import _connect_fake_reader
from test_serial_reader import _frame, _tlv
from tests.fakes.fake_qt import workflow_context
from tools.virtual_workflows.page_drivers import MachineControlsDriver
from View import MainWindow


SESSION = 123
IDLE_REGULATOR = struct.pack("<7B6I", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, SESSION, 0, 0)


@pytest.fixture
def recovery_app(qapp, tmp_path, monkeypatch):
    # Leave operator decisions intact. Suppress informational popups only.
    monkeypatch.setattr(MainWindow, "popup_message", lambda *args, **kwargs: None)
    dependencies = composition.simulation_dependencies(
        tmp_path / "run", machine_factory=partial(mfr.Machine, black_box_log_dir=tmp_path / "logs")
    )
    components = composition.build_application_components(CURRENT_PROFILE, dependencies)
    board = components.machine
    try:
        components.view.show()
        qapp.processEvents()
        feed = _connect_fake_reader(board)
        # Start with an established session. No open, HELLO or reader thread.
        board._transport_ready = True
        board._regulator_session = SESSION
        board._transport_capabilities = (mfr.REQUIRED_TRANSPORT_CAPS
                                         | mfr.TRANSPORT_CAP_REGULATOR_MOTION
                                         | mfr.TRANSPORT_CAP_DISPENSE_RESULT)
        components.model.machine_model.connect_machine()
        yield components, feed, MachineControlsDriver(workflow_context(qapp, components.view))
    finally:
        board._cancel_pending_acks()
        board._regulator_timer.stop()
        board.stop_execution_timer()
        board._stop_mcu_response_watchdog()
        assert components.close()


def check_command(frame, opcode, *params):
    """Check actual bytes independently of build_frame and return the host's sequence."""
    seq, = struct.unpack_from("<I", frame, 6)
    payload = bytes([opcode, seq & 0xFF]) + _tlv(0x10, struct.pack("<I", seq))
    for tag, value in enumerate(params, 1):
        payload += _tlv(tag, struct.pack("<I", value))
    assert frame == _frame(payload)
    return seq


def queue_status(retired, completed, *, paused=False, current=None, motion=IDLE_REGULATOR, position=None):
    """Comm.cpp reports queue depth in chunk 0 and XYZ in chunk 1."""
    current = retired if current is None else current
    if position is None:
        fields = _tlv(0x50, bytes(4))
    else:
        fields = b"".join(_tlv(tag, struct.pack("<i", value))
                          for tag, value in enumerate(position, 0x20))
    counters = (completed, current, current, retired, 0)
    progress = b"".join(_tlv(tag, struct.pack("<I", value))
                        for tag, value in enumerate(counters, 0x51))
    return _frame(bytes([mfr.CMD_STATUS]) + fields + progress + _tlv(0x56, b"\x00")
                  + _tlv(0x57, bytes([paused])) + _tlv(0x58, motion))
