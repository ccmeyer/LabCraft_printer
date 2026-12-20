"""Queue ACK and CLEAR ordering through the real reader callbacks on a fake port."""
import pytest

import Machine_FreeRTOS as mfr
from test_controller_queue_clear_guards import _controller
from test_regulator_motion_recovery import _terminal, machine
from test_transport_recovery_interlocks import hello


@pytest.fixture
def link(machine, request):
    hello(machine)
    machine._start_ack_wait = mfr.Machine._start_ack_wait.__get__(machine)
    request.addfinalizer(machine._cancel_pending_acks)
    machine.reader = mfr.SerialReader(machine.ser)

    def deliver(frame):
        ack = "ack_cmd" in frame
        machine.reader.stamp_frame(frame, "ack" if ack else "status")
        (machine._on_any_ack if ack else machine.update_status)(frame)

    deliver(_terminal(seq=0, completed=0))
    return deliver


def ack(seq, result, **extra):
    return dict(ack_cmd=mfr.CMD_QUEUE_ACK, seq32=seq, seq8=seq, ack_result=result, **extra)


def clear(machine, *, timeout=True):
    ctrl, _ = _controller()
    ctrl.machine = machine
    assert ctrl.clear_command_queue(confirmed=True)
    seq = machine._pending_clear_request["seq32"]
    if timeout:
        machine._ack_timeout_by_key(machine._ack_key(mfr.CLEAR_ACK, seq, None))
    else:
        machine._on_any_ack(dict(ack_cmd=mfr.CLEAR_ACK, seq32=seq))
    machine._write_frame.reset_mock()
    return ctrl


@pytest.mark.parametrize("result", ["accepted", "duplicate"])
@pytest.mark.parametrize("order", ["ack_only", "status_also", "late", "cancelled_wait"])
def test_clear_requires_retirement_through_ack(machine, link, result, order):
    old = machine.wait_ms(5000)
    assert old.command_number == 1 and old.status == "Sent"
    if order in ("ack_only", "status_also"):
        link(ack(1, result))
        assert old.status == "Accepted"
    if order == "status_also":
        link(_terminal(seq=1, completed=0))
    ctrl = clear(machine)
    if order == "cancelled_wait":
        machine._cancel_all_queue_ack_waits()
    if order in ("late", "cancelled_wait"):
        link(ack(1, result))
    link(_terminal(seq=0, completed=0))
    assert machine._waiting_for_post_clear_status and machine._tx_paused
    ctrl.model.machine_model.clear_command_queue.assert_not_called()
    machine._write_frame.assert_not_called()
    link(_terminal(seq=1, completed=0, Last_retired=1))
    ctrl.model.machine_model.clear_command_queue.assert_called_once_with()
    new = machine.wait_ms(10)
    assert new.status == "Sent" and new.command_number == 2
    machine._write_frame.assert_called_once_with(new.frame)


@pytest.mark.parametrize("result, floor", [(None, 2), ("accepted", 3), ("duplicate", 3)])
def test_clear_during_gap_repair_preserves_only_proven_prefix(machine, link, result, floor):
    for _ in range(4):
        assert machine.wait_ms(10).status == "Sent"
    link(ack(4, "gap", expected_seq32=3))
    if result:
        link(ack(3, result))
    ctrl = clear(machine, timeout=False)
    link(_terminal(seq=floor-1, completed=0, Last_retired=floor-1))
    assert machine._tx_paused
    ctrl.model.machine_model.clear_command_queue.assert_not_called()
    link(_terminal(seq=floor, completed=0, Last_retired=floor))
    assert machine.wait_ms(10).command_number == floor + 1


def test_unacknowledged_send_and_stale_callbacks_cannot_claim_new_session(machine, link):
    old = machine.wait_ms(5000)
    key = machine._ack_key(mfr.CMD_QUEUE_ACK, 1, None)
    wait = machine._pending_acks[key]
    stale = ack(1, "accepted")
    machine.reader.stamp_frame(stale, "ack")
    machine._cancel_pending_acks()
    machine.reader = mfr.SerialReader(machine.ser)
    hello(machine)
    link(_terminal(seq=0, completed=0))
    new = machine.wait_ms(10)
    assert new.command_number == old.command_number == 1
    machine._on_any_ack(stale)
    machine._ack_timeout_by_key(key, wait["timer"])
    wait["ok"](stale)
    wait["to"]()
    assert new.status == "Sent" and new.send_attempts == 1
    link(ack(2, "accepted"))
    clear(machine, timeout=False)
    link(_terminal(seq=0, completed=0))
    assert not machine._tx_paused and machine.wait_ms(20).command_number == 1


def test_clear_cannot_outrun_buffered_ack(machine, link):
    machine.wait_ms(5000)
    ctrl = clear(machine)
    idle = _terminal(seq=0, completed=0)
    late = ack(1, "duplicate")
    machine.reader.stamp_frame(idle, "status")
    machine.reader.stamp_frame(late, "ack")
    machine.update_status(idle)
    machine._on_any_ack(late)
    link(_terminal(seq=0, completed=0))
    ctrl.model.machine_model.clear_command_queue.assert_not_called()
    assert machine._tx_paused
    link(_terminal(seq=1, completed=0, Last_retired=1))
    assert machine.wait_ms(10).command_number == 2


def test_timeout_keeps_floor_until_genuine_session_reset(machine, link):
    machine.wait_ms(10)
    link(ack(1, "accepted"))
    ctrl = clear(machine)
    machine._wait_for_clear_status_deadline = 0
    link(_terminal(seq=0, completed=0))
    assert ctrl.get_queue_clear_state()["state"] == "uncertain"
    assert not machine.wait_ms(10)
    hello(machine)
    link(_terminal(seq=0, completed=0))
    assert machine.wait_ms(10).command_number == 1
