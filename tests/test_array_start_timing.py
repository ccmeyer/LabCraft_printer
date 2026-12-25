"""Supervised Start through a real decoder and queued Qt status delivery, without UART."""
from random import Random

import pytest
from PySide6.QtCore import Qt

from Machine_FreeRTOS import CMD_MAP, SerialReader
from hil_6f_receipts import Port, status
from test_array_positioning import launch, machine, writes
from test_array_start_readiness import install_start_guard


@pytest.mark.parametrize("seed", [None, 495, 64747243, 116], ids=["two-byte-header", "495", "64747243", "116"])
def test_queued_start_status_drains_before_one_approach(launch, qtbot, seed):
    ctrl = launch
    board = ctrl.machine
    board.ser = Port()
    board.reader = reader = SerialReader(board.ser)
    reader.status_received.connect(board.update_status, Qt.QueuedConnection)

    def receive(raw):
        board.ser.append_inbound(raw)
        for signal, payload in reader._read_batch():
            signal.emit(payload)
        return reader.receive_snapshot()

    idle = status(40)
    receive(idle)
    qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] == 1)
    guard = install_start_guard(ctrl)
    guard.array.moving = False
    assert ctrl._array_recovery_boundary()

    # The recorded refusal saw two bytes. The split and delays here are synthetic.
    wire = idle if seed is None else status(40, depth=False)
    rng = Random(seed)
    split = 2 if seed is None else rng.randrange(1, len(wire))
    # An idle frame waiting in Qt before the fragment is older evidence even
    # if it gets delivered after the click. Only the next depth report counts.
    queued_idle = seed == 64747243
    if queued_idle:
        assert receive(idle)["processed_count"] == 1
    assert receive(wire[:split])["buffered_bytes"] == split
    ctrl.print_array(evap_plate_dock_confirmed=True)
    guard.starting = False
    assert not guard.start_refusal and ctrl.array_start_pending()
    assert not writes(ctrl) and not board.command_queue.queue

    qtbot.wait(8 if seed is None else rng.randint(1, 60))
    processed = 1 + int(queued_idle)
    qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] == processed)
    ctrl.advance_pending_array_start()
    assert ctrl.array_start_pending() and not writes(ctrl)
    pending = receive(wire[split:])
    assert pending["buffered_bytes"] == 0
    assert pending["processed_count"] == processed and pending["frame_count"] == processed + 1
    ctrl.advance_pending_array_start()
    assert ctrl.array_start_pending() and not writes(ctrl) and not board.command_queue.queue

    qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] == processed + 1)
    if seed is not None:
        # The other status chunk is valid, but cannot prove a fresh empty queue.
        ctrl.advance_pending_array_start()
        assert ctrl.array_start_pending() and not writes(ctrl)
        qtbot.wait(rng.randint(1, 60))
        receive(idle)
        qtbot.waitUntil(lambda: reader.receive_snapshot()["processed_count"] == processed + 2)

    ctrl.advance_pending_array_start()
    assert not ctrl.array_start_pending() and not guard.start_refusal
    assert ctrl.get_array_run_state() == "running"
    # The queue can send approach moves in the same batch as the initial close.
    approach = writes(ctrl)
    assert approach[0] == CMD_MAP["CLOSE_GRIPPER"] and approach.count(CMD_MAP["CLOSE_GRIPPER"]) == 1
    number = board.command_queue.command_number
    ctrl.advance_pending_array_start()
    assert writes(ctrl) == approach and board.command_queue.command_number == number
